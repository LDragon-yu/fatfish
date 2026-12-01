from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlparse

from .config import Settings

logger = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
)
MAX_VIDEO_BYTES = 80 * 1024 * 1024
MAX_VIDEO_FRAMES = 6
SHORT_VIDEO_SECONDS = 120
MAX_TRANSCRIBE_SECONDS = 1800
ASR_CHUNK_SECONDS = 240
MAX_ASR_CHUNKS = 8


class DouyinBrowserError(RuntimeError):
    pass


def parse_cookie(raw: str) -> list[dict[str, Any]]:
    text = str(raw or "").strip()
    if text.lower().startswith("cookie:"):
        text = text.split(":", 1)[1].strip()
    if not text:
        return []
    # 有些导出工具把 Netscape cookies.txt 的换行折叠成空格；在域名字段前补回来。
    if "\t" in text:
        text = re.sub(
            r" (?=(?:#HttpOnly_)?[A-Za-z0-9.-]+\.[A-Za-z]{2,}\t(?:TRUE|FALSE)\t)",
            "\n",
            text,
        )
    # 支持 Netscape cookies.txt（浏览器扩展/curl 常见导出格式）。
    lines = [line.rstrip("\r") for line in text.splitlines() if line.strip()]
    netscape = any("\t" in line for line in lines) and any(
        line.count("\t") >= 6 for line in lines
    )
    cookies: list[dict[str, Any]] = []
    if netscape:
        for line in lines:
            if line.startswith("#") and not line.startswith("#HttpOnly_"):
                continue
            if line.startswith("#HttpOnly_"):
                line = line[len("#HttpOnly_") :]
            parts = line.split("\t")
            if len(parts) < 7:
                continue
            domain, _flag, path, secure, expires, name, value = (
                parts[0],
                parts[1],
                parts[2] or "/",
                parts[3],
                parts[4],
                parts[5],
                "\t".join(parts[6:]),
            )
            name, value = name.strip(), value.strip()
            if not domain or not name:
                continue
            try:
                expires_at = float(expires)
            except (TypeError, ValueError):
                expires_at = -1
            cookies.append(
                {
                    "name": name,
                    "value": value,
                    "domain": domain,
                    "path": path,
                    "secure": str(secure).upper() == "TRUE",
                    "expires": expires_at,
                }
            )
    elif text.lstrip().startswith(("{", "[")):
        try:
            payload = json.loads(text)
        except ValueError:
            payload = None
        rows = (
            payload.get("cookies")
            if isinstance(payload, dict)
            else payload
        )
        if isinstance(rows, list):
            for item in rows:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "").strip()
                value = str(item.get("value") or "").strip()
                if not name:
                    continue
                cookie = {
                    "name": name,
                    "value": value,
                    "domain": str(item.get("domain") or ".douyin.com").strip(),
                    "path": str(item.get("path") or "/").strip() or "/",
                }
                if item.get("expires") is not None:
                    try:
                        cookie["expires"] = float(item["expires"])
                    except (TypeError, ValueError):
                        pass
                if item.get("secure") is not None:
                    cookie["secure"] = bool(item["secure"])
                if item.get("httpOnly") is not None:
                    cookie["httpOnly"] = bool(item["httpOnly"])
                cookies.append(cookie)
    else:
        text = " ".join(text.split())
        for part in text.split(";"):
            part = part.strip()
            if not part or "=" not in part:
                continue
            name, value = part.split("=", 1)
            name, value = name.strip(), value.strip()
            if not name:
                continue
            cookies.append(
                {
                    "name": name,
                    "value": value,
                    "domain": ".douyin.com",
                    "path": "/",
                }
            )
    # Playwright 对 cookie 字段很严格，过滤控制字符/非法名。
    seen: set[tuple[str, str, str]] = set()
    result: list[dict[str, Any]] = []
    valid_name = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
    for cookie in cookies:
        name = str(cookie.get("name") or "").strip()
        value = re.sub(r"[\x00-\x1f\x7f]", "", str(cookie.get("value") or ""))
        domain = str(cookie.get("domain") or ".douyin.com").strip()
        path = str(cookie.get("path") or "/").strip() or "/"
        if not name or not valid_name.fullmatch(name):
            continue
        key = (name, domain, path)
        if key in seen:
            continue
        seen.add(key)
        item = {
            "name": name,
            "value": value,
            "domain": domain,
            "path": path,
        }
        if cookie.get("secure"):
            item["secure"] = True
        if cookie.get("httpOnly"):
            item["httpOnly"] = True
        if cookie.get("expires") is not None:
            try:
                expires = float(cookie["expires"])
                if expires > 0:
                    item["expires"] = expires
            except (TypeError, ValueError):
                pass
        result.append(item)
    return result



def _walk_dicts(value: Any):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_dicts(child)


_MUSIC_URL_HINTS = (
    "music",
    "ies-music",
    ".mp3",
    ".m4a",
    ".aac",
    ".wav",
    "audio",
)
_VIDEO_PATH_HINTS = ("/video/tos/", "/aweme/v1/play/", ".mp4", ".m3u8")


def _find_ffmpeg(settings: Settings) -> str:
    configured = str(getattr(settings, "ffmpeg_path", "") or "ffmpeg")
    if Path(configured).is_file():
        return configured
    found = shutil.which(configured)
    if found:
        return found
    # Windows conda 环境常常没有把 Library\bin 放进当前 PATH。
    candidates = []
    if sys.platform == "win32":
        env_root = Path(sys.executable).resolve().parent
        candidates.extend(
            [
                env_root / "Library" / "bin" / "ffmpeg.exe",
                env_root / "Scripts" / "ffmpeg.exe",
                env_root / "ffmpeg.exe",
            ]
        )
    else:
        env_root = Path(sys.executable).resolve().parent.parent
        candidates.append(env_root / "bin" / "ffmpeg")
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return ""


def is_video_url(url: str) -> bool:
    """过滤抖音把图文/音乐地址混进 video 字段的情况。"""
    value = str(url or "").strip()
    if not value.startswith(("http://", "https://")):
        return False
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").lower()
    haystack = f"{host}{path}"
    if any(hint in haystack for hint in _MUSIC_URL_HINTS):
        return False
    if "douyinvod.com" in host:
        return True
    if any(hint in path for hint in _VIDEO_PATH_HINTS):
        return True
    return False


def _first_url(
    value: Any, *, valid: Callable[[str], bool] | None = None
) -> str:
    def ok(url: str) -> bool:
        return bool(url) and (valid is None or valid(url))

    if isinstance(value, str):
        return value if ok(value) else ""
    if isinstance(value, dict):
        for key in ("url_list", "urlList", "compressed_url_list"):
            urls = value.get(key) or []
            if isinstance(urls, list):
                for item in urls:
                    if isinstance(item, str) and ok(item):
                        return item
        for key in (
            "url",
            "src",
            "play_addr",
            "download_addr",
            "play_addr_h264",
            "play_addr_265",
        ):
            found = _first_url(value.get(key), valid=valid)
            if found:
                return found
    if isinstance(value, list):
        for item in value:
            found = _first_url(item, valid=valid)
            if found:
                return found
    return ""


def _video_url(aweme: dict[str, Any]) -> str:
    video = aweme.get("video") if isinstance(aweme.get("video"), dict) else {}
    # H264 兼容性最好；逐级回退，绝不把音乐/图文音频当成视频。
    for key in (
        "play_addr_h264",
        "play_addr",
        "download_addr",
        "bit_rate",
        "play_addr_265",
        "play_addr_lowbr",
        "new_download_addr",
        "caption_download_addr",
    ):
        found = _first_url(video.get(key), valid=is_video_url)
        if found:
            return found
    return _first_url(video, valid=is_video_url)


def _aweme_info(aweme: dict[str, Any]) -> dict[str, Any] | None:
    aweme_id = str(aweme.get("aweme_id") or aweme.get("awemeId") or "").strip()
    if not aweme_id.isdigit():
        return None
    author = aweme.get("author") if isinstance(aweme.get("author"), dict) else {}
    video = aweme.get("video") if isinstance(aweme.get("video"), dict) else {}
    stats = (
        aweme.get("statistics")
        if isinstance(aweme.get("statistics"), dict)
        else {}
    )
    desc = str(aweme.get("desc") or aweme.get("title") or "").strip()
    duration_ms = 0
    for key in ("duration", "long_video_real_duration"):
        try:
            duration_ms = max(duration_ms, int(video.get(key) or 0))
        except (TypeError, ValueError):
            continue
    return {
        "id": aweme_id,
        "title": desc[:200],
        "description": desc[:500],
        "author": str(author.get("nickname") or "").strip()[:80],
        "video_url": _video_url(aweme),
        "aweme_type": int(aweme.get("aweme_type") or 0),
        "media_type": int(aweme.get("media_type") or 0),
        "duration_ms": duration_ms,
        "comment_count": int(stats.get("comment_count") or 0),
        "digg_count": int(stats.get("digg_count") or 0),
        "source_url": f"https://www.douyin.com/video/{aweme_id}",
    }


def is_video_aweme(info: dict[str, Any]) -> bool:
    """抖音图文（aweme_type=68 / media_type=2）不算视频，跳过。"""
    if not info.get("video_url"):
        return False
    aweme_type = info.get("aweme_type")
    media_type = info.get("media_type")
    if aweme_type not in (None, 0):
        return False
    if media_type not in (None, 0, 4):
        return False
    return True


def _comment_texts(value: Any, limit: int) -> list[dict[str, str]]:
    comments: list[dict[str, str]] = []
    seen: set[str] = set()

    def add(item: dict[str, Any]) -> None:
        if len(comments) >= limit:
            return
        text = " ".join(str(item.get("text") or "").split()).strip()
        if not text or text in seen:
            return
        seen.add(text)
        user = item.get("user") if isinstance(item.get("user"), dict) else {}
        comments.append(
            {
                "text": text[:240],
                "author": str(
                    user.get("nickname") or user.get("unique_id") or ""
                ).strip()[:60],
                "likes": str(item.get("digg_count") or item.get("like_count") or ""),
            }
        )

    if isinstance(value, dict):
        raw = value.get("comments") or value.get("comment_list") or []
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict):
                    add(item)
                    replies = item.get("reply_comment") or []
                    if isinstance(replies, list):
                        for reply in replies:
                            if isinstance(reply, dict):
                                add(reply)
    if not comments:
        for item in _walk_dicts(value):
            if len(comments) >= limit:
                break
            if isinstance(item.get("text"), str) and (
                isinstance(item.get("user"), dict)
                or item.get("digg_count") is not None
            ):
                add(item)
    return comments[:limit]


class DouyinBrowser:
    """只用真实 Edge 读取公开/本人可见内容；不点赞、不评论、不发布。"""

    def __init__(
        self,
        settings: Settings,
        cookie: str,
        *,
        headless: bool = True,
        max_comments: int = 20,
    ):
        self.settings = settings
        self.cookie = str(cookie or "").strip()
        self.headless = bool(headless)
        self.max_comments = max(0, min(50, int(max_comments or 20)))

    async def _open_session(self):
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise DouyinBrowserError(
                "缺少 playwright；请在 fatfish/raindrops 环境执行 pip install playwright"
            ) from exc
        if not self.cookie:
            raise DouyinBrowserError("抖音 Cookie 为空")
        cookies = parse_cookie(self.cookie)
        if not cookies:
            raise DouyinBrowserError("抖音 Cookie 格式无法解析")
        playwright = await async_playwright().start()
        try:
            browser = await playwright.chromium.launch(
                channel="msedge",
                headless=self.headless,
                args=["--lang=zh-CN"],
            )
        except Exception as exc:  # noqa: BLE001
            await playwright.stop()
            raise DouyinBrowserError(
                "无法启动 Edge，请确认已安装 Microsoft Edge"
            ) from exc
        try:
            context = await browser.new_context(
                locale="zh-CN",
                user_agent=USER_AGENT,
                viewport={"width": 1440, "height": 900},
            )
            await context.add_cookies(cookies)
            page = await context.new_page()
        except Exception:
            await browser.close()
            await playwright.stop()
            raise
        captured: list[dict[str, Any]] = []
        tasks: set[asyncio.Task] = set()

        def on_response(response) -> None:
            url = str(getattr(response, "url", "") or "")
            if "douyin.com" not in url:
                return
            if not any(
                key in url for key in ("/aweme/", "/search/", "/comment/")
            ):
                return
            task = asyncio.create_task(
                self._capture_response(response, captured)
            )
            tasks.add(task)
            task.add_done_callback(tasks.discard)

        page.on("response", on_response)
        return playwright, browser, context, page, captured

    @staticmethod
    async def _close_session(playwright, browser, context) -> None:
        try:
            await context.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            await browser.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            await playwright.stop()
        except Exception:  # noqa: BLE001
            pass

    async def discover(
        self, keywords: list[str], limit: int = 8
    ) -> list[dict[str, Any]]:
        """只读取推荐流里的标题/作者等文案，不打开视频。"""
        limit = max(1, min(20, int(limit or 8)))
        playwright, browser, context, page, captured = await self._open_session()
        try:
            return await self._discover_page(page, captured, keywords, limit)
        finally:
            await self._close_session(playwright, browser, context)

    async def read(
        self,
        items: list[dict[str, Any]],
        *,
        max_comments: int | None = None,
        pause_seconds: float = 0.0,
    ) -> list[dict[str, Any]]:
        """打开已经选中的视频，读评论并截一小段给千问看。"""
        if max_comments is not None:
            self.max_comments = max(0, min(50, int(max_comments)))
        playwright, browser, context, page, captured = await self._open_session()
        results: list[dict[str, Any]] = []
        try:
            for index, item in enumerate(items):
                if index and pause_seconds > 0:
                    await asyncio.sleep(pause_seconds)
                try:
                    result = await self._read_video(
                        page, context, item, captured
                    )
                except Exception as exc:  # noqa: BLE001
                    # 异常可能带请求头，只记录类型。
                    logger.warning(
                        "抖音视频读取失败：%s", type(exc).__name__
                    )
                    continue
                if result:
                    results.append(result)
            return results
        finally:
            await self._close_session(playwright, browser, context)

    async def collect(
        self,
        keywords: list[str],
        max_videos: int = 2,
        *,
        chooser=None,
    ) -> list[dict[str, Any]]:
        """兼容旧调用：先发现候选，可选地让回调挑，再读取选中的。"""
        max_videos = max(1, min(5, int(max_videos or 2)))
        candidates = await self.discover(
            keywords, limit=max_videos * 4
        )
        selected = candidates[:max_videos]
        if chooser is not None:
            chosen = await chooser(candidates)
            if chosen:
                if isinstance(chosen[0], str):
                    by_id = {str(item.get("id")): item for item in candidates}
                    selected = [
                        by_id[str(item_id)]
                        for item_id in chosen
                        if str(item_id) in by_id
                    ]
                else:
                    selected = list(chosen)
            else:
                selected = []
        selected = self._dedupe(
            [item for item in selected if isinstance(item, dict)]
        )[:max_videos]
        if not selected:
            return []
        return await self.read(selected, max_comments=self.max_comments)

    async def _discover_page(
        self,
        page,
        captured: list[dict[str, Any]],
        keywords: list[str],
        limit: int,
    ) -> list[dict[str, Any]]:
        await page.goto(
            "https://www.douyin.com/jingxuan",
            wait_until="domcontentloaded",
            timeout=30000,
        )
        await page.wait_for_timeout(7000)
        title = await page.title()
        if "登录" in title or "验证" in title or "验证码" in title:
            raise DouyinBrowserError(
                f"抖音页面未登录或触发验证（title={title[:60]}），请更新 Cookie；"
                "headless 模式更容易触发验证"
            )

        # 首页推荐流比搜索更稳：搜索页经常弹验证码，而推荐流能正常加载。
        candidates = await self._extract_search_videos(
            page, captured, "推荐", limit
        )
        candidates = self._dedupe(candidates)
        if not candidates:
            # 有时首屏加载慢，滚一下再等一会儿。
            try:
                await page.mouse.wheel(0, 700)
            except Exception:  # noqa: BLE001
                pass
            await page.wait_for_timeout(3000)
            candidates = self._dedupe(
                await self._extract_search_videos(
                    page, captured, "推荐", limit
                )
            )
        if candidates:
            logger.info("抖音首页推荐捕获 %s 个候选", len(candidates))
            return candidates[:limit]
        # 推荐流没捕获到时才回退到关键词搜索。
        for keyword in keywords:
            captured.clear()
            search_url = (
                "https://www.douyin.com/search/"
                + quote(str(keyword or "").strip())
                + "?type=video"
            )
            try:
                await page.goto(
                    search_url,
                    wait_until="domcontentloaded",
                    timeout=30000,
                )
                await page.wait_for_timeout(6000)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "抖音搜索页打开失败：%s", type(exc).__name__
                )
                continue
            search_title = await page.title()
            if "验证" in search_title or "登录" in search_title:
                logger.info("抖音搜索触发验证，改用推荐流结果")
                break
            candidates.extend(
                await self._extract_search_videos(
                    page, captured, keyword, limit
                )
            )
            candidates = self._dedupe(candidates)
            if candidates:
                break
            logger.info("抖音搜索没有捕获到视频：%s", keyword)
        return candidates[:limit]

    @staticmethod
    def _dedupe(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen: set[str] = set()
        result: list[dict[str, Any]] = []
        for item in items:
            item_id = str(item.get("id") or "")
            if not item_id or item_id in seen:
                continue
            seen.add(item_id)
            result.append(item)
        return result

    async def _capture_response(
        self, response, captured: list[dict[str, Any]]
    ) -> None:
        try:
            content_type = str(response.headers.get("content-type") or "")
            if "json" not in content_type and "text" not in content_type:
                return
            data = await response.json()
            if isinstance(data, (dict, list)):
                captured.append({"url": response.url, "json": data})
                if len(captured) > 80:
                    del captured[:20]
        except Exception:  # noqa: BLE001 - response bodies are best effort
            return

    async def _extract_search_videos(
        self,
        page,
        captured: list[dict[str, Any]],
        keyword: str,
        limit: int,
    ) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for payload in captured:
            url = str(payload.get("url") or "")
            if "/search/" not in url and "/aweme/" not in url:
                continue
            for aweme in _walk_dicts(payload.get("json")):
                info = _aweme_info(aweme)
                if info is None or not is_video_aweme(info):
                    continue
                info["keyword"] = keyword
                found.append(info)
                if len(found) >= limit * 4:
                    break
        # 搜索接口没被捕获时，从页面里的 /video/ 链接兜底。
        try:
            hrefs = await page.eval_on_selector_all(
                'a[href*="/video/"]',
                "els => els.map(e => e.href)",
            )
            for href in hrefs:
                match = re.search(r"/video/(\d+)", str(href))
                if not match:
                    continue
                video_id = match.group(1)
                found.append(
                    {
                        "id": video_id,
                        "title": "",
                        "author": "",
                        "video_url": "",
                        "comment_count": 0,
                        "digg_count": 0,
                        "source_url": f"https://www.douyin.com/video/{video_id}",
                        "keyword": keyword,
                    }
                )
        except Exception:  # noqa: BLE001
            pass
        return self._dedupe(found)

    async def _read_video(
        self,
        page,
        context,
        item: dict[str, Any],
        captured: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        source_url = str(item.get("source_url") or "")
        if not source_url:
            return None
        captured.clear()
        try:
            await page.goto(
                source_url,
                wait_until="domcontentloaded",
                timeout=30000,
            )
            await page.wait_for_timeout(5500)
        except Exception:  # noqa: BLE001
            return None

        # 视频页通常会自动展开评论；只有评论列表还没出现时才点开，
        # 否则会把已展开的面板重新关掉。
        if self.max_comments:
            try:
                opened = await page.locator('[data-e2e="comment-list"]').count()
            except Exception:  # noqa: BLE001
                opened = 0
            if not opened:
                for selector in (
                    '[data-e2e="feed-comment-icon"]',
                    '[data-e2e="comment-icon"]',
                    'button:has-text("评论")',
                ):
                    try:
                        locator = page.locator(selector).first
                        if await locator.count():
                            await locator.click(timeout=1500)
                            break
                    except Exception:  # noqa: BLE001 - comments are best effort
                        continue
            try:
                await page.wait_for_selector(
                    '[data-e2e="comment-item"]', timeout=8000
                )
            except Exception:  # noqa: BLE001 - a video can have no comments
                pass
            await page.wait_for_timeout(1500)

        video = dict(item)
        comments: list[dict[str, str]] = []
        for payload in captured:
            url = str(payload.get("url") or "")
            data = payload.get("json")
            if "/aweme/detail/" in url:
                for aweme in _walk_dicts(data):
                    info = _aweme_info(aweme)
                    if info and info["id"] == item.get("id"):
                        video.update(
                            {k: v for k, v in info.items() if v not in ("", 0)}
                        )
            if "/comment/" in url:
                comments.extend(_comment_texts(data, self.max_comments))
        # 去重评论
        seen: set[str] = set()
        unique_comments = []
        for comment in comments:
            text = comment.get("text") or ""
            if not text or text in seen:
                continue
            seen.add(text)
            unique_comments.append(comment)
            if len(unique_comments) >= self.max_comments:
                break
        if not unique_comments and self.max_comments:
            try:
                dom_texts = await page.eval_on_selector_all(
                    '[data-e2e="comment-item"], [data-e2e="comment-item-content"]',
                    "els => els.map(e => e.innerText)",
                )
                for raw in dom_texts:
                    text = " ".join(str(raw or "").split()).strip()
                    if not text or text in seen:
                        continue
                    seen.add(text)
                    unique_comments.append({"text": text[:240], "author": "", "likes": ""})
                    if len(unique_comments) >= self.max_comments:
                        break
            except Exception:  # noqa: BLE001 - comments are best effort
                pass
        video["comments"] = unique_comments

        video_url = str(video.get("video_url") or "")
        if not is_video_url(video_url):
            try:
                src = await page.locator("video").first.get_attribute("src")
                if is_video_url(str(src or "")):
                    video_url = str(src)
            except Exception:  # noqa: BLE001
                pass
        if not is_video_url(video_url):
            logger.info("跳过非视频内容 id=%s", item.get("id"))
            return None
        video["video_url"] = video_url
        video["file_path"] = await self._download_video(
            context, video_url, str(item.get("id") or "")
        )
        return video

    async def _download_video(self, context, url: str, video_id: str) -> str:
        # 不用 Playwright 的 request 缓冲大文件：它会进入 Node 驱动内存，
        # 几十 MB 的视频容易把驱动打爆。直接用 httpx 下载。
        return await download_video_http(
            self.settings, url, video_id, self.cookie
        )


def _find_ffprobe(settings: Settings) -> str:
    ffmpeg = _find_ffmpeg(settings)
    if ffmpeg:
        candidate = Path(ffmpeg).with_name(
            "ffprobe.exe" if sys.platform == "win32" else "ffprobe"
        )
        if candidate.is_file():
            return str(candidate)
    return shutil.which("ffprobe") or ""


def _ffmpeg_input_args() -> list[str]:
    args = ["-user_agent", USER_AGENT, "-referer", "https://www.douyin.com/"]
    try:
        import certifi

        ca_file = Path(certifi.where())
        if ca_file.is_file():
            args[:0] = ["-ca_file", str(ca_file)]
    except Exception:  # noqa: BLE001 - certifi is optional
        pass
    return args


async def _run_ffmpeg(
    settings: Settings, args: list[str], *, timeout: float = 300.0
) -> tuple[int, str]:
    ffmpeg = _find_ffmpeg(settings)
    if not ffmpeg:
        return -1, "ffmpeg not found"
    command = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", *args]
    process = None
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(
            process.communicate(), timeout=timeout
        )
    except Exception as exc:  # noqa: BLE001
        if process is not None and process.returncode is None:
            try:
                process.kill()
                await process.wait()
            except Exception:  # noqa: BLE001
                pass
        return -1, type(exc).__name__
    return process.returncode or 0, stderr.decode("utf-8", "replace")[-500:]


async def probe_duration(settings: Settings, url: str) -> float:
    ffprobe = _find_ffprobe(settings)
    if not ffprobe or not is_video_url(url):
        return 0.0
    command = [
        ffprobe,
        "-v",
        "error",
        *_ffmpeg_input_args(),
        "-show_entries",
        "format=duration",
        "-of",
        "default=nw=1:nk=1",
        url,
    ]
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        stdout, _ = await asyncio.wait_for(
            process.communicate(), timeout=45
        )
    except Exception:  # noqa: BLE001
        return 0.0
    try:
        return max(0.0, float(stdout.decode("ascii", "replace").strip()))
    except ValueError:
        return 0.0


async def download_video_full(
    settings: Settings, url: str, video_id: str
) -> str:
    """短视频：截取完整时长并转成较小文件，交给千问直接看。"""
    if not str(video_id or "").isdigit() or not is_video_url(url):
        return ""
    target_dir = settings.data_dir / "media" / "douyin"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{video_id}_full.mp4"
    if target.exists() and target.stat().st_size > 1024:
        return str(target)
    args = [
        *_ffmpeg_input_args(),
        "-i",
        url,
        "-t",
        str(SHORT_VIDEO_SECONDS),
        "-vf",
        "scale=w=min(960\\,iw):h=-2",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "28",
        "-c:a",
        "aac",
        "-b:a",
        "64k",
        "-movflags",
        "+faststart",
        str(target),
    ]
    rc, _ = await _run_ffmpeg(settings, args, timeout=360)
    if rc != 0 or not target.is_file():
        # 有些视频编码不适合重编码，退回复制流。
        target.unlink(missing_ok=True)
        rc, _ = await _run_ffmpeg(
            settings,
            [
                *_ffmpeg_input_args(),
                "-i",
                url,
                "-t",
                str(SHORT_VIDEO_SECONDS),
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                str(target),
            ],
            timeout=360,
        )
    if (
        rc != 0
        or not target.is_file()
        or target.stat().st_size < 10 * 1024
        or target.stat().st_size > MAX_VIDEO_BYTES
    ):
        target.unlink(missing_ok=True)
        return ""
    return str(target)


async def download_video_audio(
    settings: Settings, url: str, video_id: str
) -> str:
    """长视频只抽音频做转录，不下载整段视频。"""
    if not str(video_id or "").isdigit() or not is_video_url(url):
        return ""
    target_dir = settings.data_dir / "media" / "douyin_audio"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{video_id}.mp3"
    rc, _ = await _run_ffmpeg(
        settings,
        [
            *_ffmpeg_input_args(),
            "-i",
            url,
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-b:a",
            "32k",
            "-t",
            str(MAX_TRANSCRIBE_SECONDS),
            str(target),
        ],
        timeout=420,
    )
    if rc != 0 or not target.is_file() or target.stat().st_size < 1024:
        target.unlink(missing_ok=True)
        return ""
    return str(target)


async def extract_frames_at(
    settings: Settings,
    url: str,
    video_id: str,
    timestamps: list[float],
) -> list[Path]:
    """按转录选出的时间点抽帧；只取关键画面，不下载整段长视频。"""
    out_dir = settings.data_dir / "media" / "douyin_frames"
    out_dir.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex[:10]
    frames: list[Path] = []
    for index, seconds in enumerate(timestamps[:6]):
        target = out_dir / f"{token}_{index:02d}.jpg"
        rc, _ = await _run_ffmpeg(
            settings,
            [
                *_ffmpeg_input_args(),
                "-ss",
                f"{max(0.0, float(seconds)):.3f}",
                "-i",
                url,
                "-frames:v",
                "1",
                "-vf",
                "scale=w=min(960\\,iw):h=-2",
                "-q:v",
                "3",
                str(target),
            ],
            timeout=60,
        )
        if rc == 0 and target.is_file() and target.stat().st_size > 1024:
            frames.append(target)
        else:
            target.unlink(missing_ok=True)
    return frames


async def transcribe_video(
    settings: Settings, url: str, video_id: str
) -> str:
    """长视频：音频分块转录，返回带时间戳的文本。"""
    from .asr import ASRError, SiliconFlowASR

    asr = SiliconFlowASR(settings)
    if not asr.available():
        return ""
    audio = Path(await download_video_audio(settings, url, video_id))
    if not audio.is_file():
        return ""
    chunk_dir = audio.with_name(f"{audio.stem}_chunks")
    chunk_dir.mkdir(parents=True, exist_ok=True)
    chunks: list[Path] = []
    try:
        rc, _ = await _run_ffmpeg(
            settings,
            [
                "-i",
                str(audio),
                "-f",
                "segment",
                "-segment_time",
                str(ASR_CHUNK_SECONDS),
                "-reset_timestamps",
                "1",
                "-c",
                "copy",
                str(chunk_dir / "chunk_%03d.mp3"),
            ],
            timeout=120,
        )
        if rc == 0:
            chunks = sorted(chunk_dir.glob("chunk_*.mp3"))
        if not chunks:
            chunks = [audio]
        lines: list[str] = []
        for index, chunk in enumerate(chunks[:MAX_ASR_CHUNKS]):
            try:
                text = await asr.transcribe(chunk)
            except ASRError as exc:
                logger.warning("抖音长视频 ASR 失败：%s", type(exc).__name__)
                continue
            text = " ".join(str(text or "").split()).strip()
            if not text:
                continue
            start = index * ASR_CHUNK_SECONDS
            lines.append(
                f"[{start // 60:02d}:{start % 60:02d}] {text}"
            )
        return "\n".join(lines)[:12000]
    finally:
        for chunk in chunks:
            if chunk != audio:
                chunk.unlink(missing_ok=True)
        audio.unlink(missing_ok=True)
        try:
            chunk_dir.rmdir()
        except OSError:
            pass


def cleanup_media_paths(settings: Settings, paths: list[str | Path]) -> None:
    """只删除 Raindrops 抖音媒体目录里的临时文件。"""
    roots = [
        (settings.data_dir / "media" / name).resolve()
        for name in ("douyin", "douyin_frames", "douyin_audio")
    ]
    for raw in paths:
        if not raw:
            continue
        try:
            path = Path(raw).resolve()
            if not any(path.is_relative_to(root) for root in roots):
                continue
            if path.is_file():
                path.unlink(missing_ok=True)
        except OSError:
            continue


def cleanup_stale_media(settings: Settings, max_age_seconds: float = 86400) -> int:
    """清理上次崩溃/中断留下的抖音临时文件。"""
    removed = 0
    cutoff = time.time() - max_age_seconds
    for name in ("douyin", "douyin_frames", "douyin_audio"):
        directory = settings.data_dir / "media" / name
        if not directory.is_dir():
            continue
        for path in directory.iterdir():
            try:
                if path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink(missing_ok=True)
                    removed += 1
            except OSError:
                continue
    return removed


async def download_video_http(
    settings: Settings,
    url: str,
    video_id: str,
    cookie: str,
) -> str:
    """不启动浏览器，用 ffmpeg 从抖音 CDN 截取一小段视频。

    抖音原始文件经常有几百 MB，完整下载既慢又没必要；千问看 20 秒
    足够判断内容，标题和评论会补足上下文。Cookie 不放进命令行。
    """
    if not str(video_id or "").isdigit() or not is_video_url(url):
        return ""
    target_dir = settings.data_dir / "media" / "douyin"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{video_id}.mp4"
    if target.exists() and target.stat().st_size > 1024:
        return str(target)

    ffmpeg_exe = _find_ffmpeg(settings)
    if not ffmpeg_exe:
        logger.warning("找不到 ffmpeg，跳过抖音视频截取")
        return ""
    command = [
        ffmpeg_exe,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
    ]
    try:
        import certifi

        ca_file = Path(certifi.where())
        if ca_file.is_file():
            command.extend(["-ca_file", str(ca_file)])
    except Exception:  # noqa: BLE001 - certifi is optional
        pass
    command.extend(
        [
            "-user_agent",
            USER_AGENT,
            "-referer",
            "https://www.douyin.com/",
            "-i",
            url,
            "-t",
            "20",
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(target),
        ]
    )
    try:
        proc = await asyncio.create_subprocess_exec(
            *command,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)
    except Exception as exc:  # noqa: BLE001
        logger.warning("抖音视频截取失败：%s", type(exc).__name__)
        return ""
    if proc.returncode != 0 or not target.is_file() or target.stat().st_size < 10 * 1024:
        detail = stderr.decode("utf-8", "replace").strip().splitlines()
        logger.warning(
            "抖音视频截取失败 rc=%s %s",
            proc.returncode,
            (detail[-1] if detail else "")[:160],
        )
        target.unlink(missing_ok=True)
        return ""
    return str(target)


async def describe_video_with_qwen(
    settings: Settings, video_path: Path, prompt: str
) -> str:
    from .qwen_vision import QwenVision

    qwen = QwenVision(settings)
    if not qwen.available or not video_path.is_file():
        return ""
    try:
        if video_path.stat().st_size <= 20 * 1024 * 1024:
            return await qwen.describe_video_file(video_path, prompt)
        frames = await extract_frames(settings, video_path, MAX_VIDEO_FRAMES)
        if frames:
            try:
                return await qwen.describe_frames(
                    frames, prompt, max_frames=MAX_VIDEO_FRAMES
                )
            finally:
                for frame in frames:
                    frame.unlink(missing_ok=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("千问抖音视频描述失败：%s", exc)
    return ""


async def extract_frames(
    settings: Settings, video_path: Path, max_frames: int = 6
) -> list[Path]:
    out_dir = settings.data_dir / "media" / "douyin_frames"
    out_dir.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex[:10]
    pattern = out_dir / f"{token}_%02d.jpg"
    try:
        proc = await asyncio.create_subprocess_exec(
            settings.ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-i",
            str(video_path),
            "-vf",
            "fps=1,scale=w=min(960\\,iw):h=-2",
            "-frames:v",
            str(max_frames),
            str(pattern),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _, _ = await proc.communicate()
    except Exception as exc:  # noqa: BLE001
        logger.warning("抖音视频抽帧失败：%s", exc)
    return sorted(out_dir.glob(f"{token}_*.jpg"))
