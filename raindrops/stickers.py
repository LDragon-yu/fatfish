from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import Settings


@dataclass(slots=True)
class Sticker:
    id: str
    path: str
    description: str
    tags: str = ""


class StickerDescriptionCache:
    """实时表情包识别缓存，避免同一张图反复调用视觉模型。"""

    MAX_ITEMS = 2000

    def __init__(self, settings: Settings):
        self.path = settings.data_dir / "stickers" / "live_descriptions.json"
        self._items: dict[str, str] | None = None

    def _load(self) -> dict[str, str]:
        if self._items is not None:
            return self._items
        items: dict[str, str] = {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key, value in raw.items():
                    if str(key) and str(value):
                        items[str(key)] = str(value)
        except (OSError, ValueError):
            pass
        self._items = items
        return items

    def get(self, key: str) -> str:
        return self._load().get(str(key or ""), "")

    def put(self, key: str, description: str) -> None:
        key = str(key or "").strip()
        description = str(description or "").strip()
        if not key or not description:
            return
        items = self._load()
        items[key] = description
        while len(items) > self.MAX_ITEMS:
            items.pop(next(iter(items)), None)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(self.path.parent, 0o700)
            except OSError:
                pass
            temp = self.path.with_suffix(".tmp")
            temp.write_text(
                json.dumps(items, ensure_ascii=False, indent=0),
                encoding="utf-8",
            )
            try:
                os.chmod(temp, 0o600)
            except OSError:
                pass
            os.replace(temp, self.path)
        except OSError:
            pass

    @staticmethod
    def meta_key(data: dict[str, Any], mode: str = "") -> str:
        package = str(data.get("emoji_package_id") or "").strip()
        emoji = str(data.get("emoji_id") or "").strip()
        if not package and not emoji:
            return ""
        base = f"mface:{package}:{emoji}"
        return f"{base}:{mode}" if mode else base

    @staticmethod
    def file_key(path: Path) -> str:
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()[:24]
        except OSError:
            return ""
        return f"sha256:{digest}"

    def key_for(self, path: Path, data: dict[str, Any]) -> str:
        return self.meta_key(data) or self.file_key(path)


class StickerLibrary:
    """聊天归档里的图片表情包索引。

    文件本身留在归档目录，不复制；索引只保存相对路径和表情描述。
    这样不会把几百 MB 的表情包再复制一份，也方便删除/重建索引。
    """

    def __init__(self, settings: Settings):
        self.settings = settings
        self.root = Path(settings.root).resolve()
        self.index_path = settings.data_dir / "stickers" / "index.json"
        self.cache_path = settings.data_dir / "archive" / "media_cache.json"
        self._items: list[Sticker] | None = None

    def _load_or_build(self) -> list[Sticker]:
        if self._items is not None:
            return self._items
        items: list[Sticker] = []
        loaded = False
        if self._index_fresh():
            try:
                raw = json.loads(self.index_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    raw = raw.get("items") or []
                if isinstance(raw, list):
                    loaded = True
                    for row in raw:
                        if not isinstance(row, dict):
                            continue
                        item = Sticker(
                            id=str(row.get("id") or ""),
                            path=str(row.get("path") or ""),
                            description=str(row.get("description") or ""),
                            tags=str(row.get("tags") or ""),
                        )
                        if item.id and item.path and item.description:
                            items.append(item)
            except (OSError, ValueError):
                items = []
                loaded = False
        if not loaded:
            items = self._build_index()
        self._items = items
        return items

    def _index_fresh(self) -> bool:
        try:
            return (
                self.index_path.is_file()
                and (
                    not self.cache_path.is_file()
                    or self.index_path.stat().st_mtime
                    >= self.cache_path.stat().st_mtime
                )
            )
        except OSError:
            return False

    def _resolve_archive_path(self, relative: str) -> Path | None:
        relative = str(relative or "").strip().replace("\\", "/")
        if not relative:
            return None
        candidates = [self.root / relative]
        try:
            for child in self.root.iterdir():
                if child.is_dir():
                    candidates.append(child / relative)
        except OSError:
            pass
        for candidate in candidates:
            try:
                resolved = candidate.resolve()
                if not resolved.is_file():
                    continue
                if resolved != self.root and self.root not in resolved.parents:
                    continue
                return resolved
            except OSError:
                continue
        return None

    def _build_index(self) -> list[Sticker]:
        items: list[Sticker] = []
        if not self.cache_path.is_file():
            return items
        try:
            cache = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return items
        if not isinstance(cache, dict):
            return items
        seen_paths: set[str] = set()
        for key, payload in cache.items():
            if not isinstance(payload, dict) or payload.get("kind") != "emoji":
                continue
            if payload.get("status") != "ok":
                continue
            description = " ".join(str(payload.get("text") or "").split()).strip()
            if not description:
                continue
            key_text = str(key or "")
            if key_text.startswith("rel:"):
                key_text = key_text[4:]
            path = self._resolve_archive_path(key_text)
            if path is None:
                continue
            relative = path.relative_to(self.root).as_posix()
            if relative in seen_paths:
                continue
            seen_paths.add(relative)
            sticker_id = hashlib.sha1(relative.encode("utf-8")).hexdigest()[:12]
            items.append(
                Sticker(
                    id=sticker_id,
                    path=relative,
                    description=description,
                    tags="",
                )
            )
        items.sort(key=lambda item: (item.description, item.id))
        self._write_index(items)
        return items

    def _write_index(self, items: list[Sticker]) -> None:
        try:
            self.index_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(self.index_path.parent, 0o700)
            except OSError:
                pass
            payload = {
                "version": 1,
                "items": [
                    {
                        "id": item.id,
                        "path": item.path,
                        "description": item.description,
                        "tags": item.tags,
                    }
                    for item in items
                ],
            }
            temp = self.index_path.with_suffix(".tmp")
            temp.write_text(
                json.dumps(payload, ensure_ascii=False, indent=1),
                encoding="utf-8",
            )
            try:
                os.chmod(temp, 0o600)
            except OSError:
                pass
            os.replace(temp, self.index_path)
        except OSError:
            pass

    @staticmethod
    def _normalize(text: str) -> str:
        return "".join(str(text or "").split()).lower()

    def search(self, query: str, limit: int = 5) -> list[Sticker]:
        query = self._normalize(query)
        limit = max(1, min(20, int(limit or 5)))
        if not query:
            return []
        scored: list[tuple[int, Sticker]] = []
        for item in self._load_or_build():
            description = self._normalize(item.description + " " + item.tags)
            if query in description:
                score = 1000 - min(200, len(description))
            else:
                chars = set(query)
                overlap = sum(1 for char in chars if char in description)
                if not chars or overlap / len(chars) < 0.5:
                    continue
                score = int(100 * overlap / len(chars)) - min(
                    50, len(description) // 10
                )
            scored.append((score, item))
        scored.sort(key=lambda pair: (-pair[0], pair[1].id))
        return [item for _, item in scored[:limit]]

    def get(self, sticker_id: str) -> Sticker | None:
        sticker_id = str(sticker_id or "").strip()
        if not sticker_id:
            return None
        for item in self._load_or_build():
            if item.id == sticker_id:
                return item
        return None

    def file_path(self, sticker: Sticker) -> Path | None:
        path = self._resolve_archive_path(sticker.path)
        return path

    def count(self) -> int:
        return len(self._load_or_build())

    def list_items(
        self,
        query: str = "",
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        items = self._load_or_build()
        needle = self._normalize(query)
        if needle:
            items = [
                item
                for item in items
                if needle
                in self._normalize(
                    f"{item.description} {item.tags} {item.path}"
                )
            ]
        total = len(items)
        limit = max(1, min(500, int(limit or 100)))
        offset = max(0, int(offset or 0))
        page = items[offset : offset + limit]
        rows = []
        for item in page:
            path = self.file_path(item)
            rows.append(
                {
                    "id": item.id,
                    "description": item.description,
                    "tags": item.tags,
                    "path": item.path,
                    "exists": path is not None,
                    "size": path.stat().st_size if path is not None else 0,
                }
            )
        return {"items": rows, "total": total}

    def update_item(
        self,
        sticker_id: str,
        *,
        description: str,
        tags: str = "",
    ) -> Sticker:
        sticker_id = str(sticker_id or "").strip()
        description = " ".join(str(description or "").split()).strip()[:300]
        tags = " ".join(str(tags or "").split()).strip()[:120]
        if not sticker_id:
            raise KeyError("表情包不存在")
        if not description:
            raise ValueError("表情描述不能为空")
        items = self._load_or_build()
        target = next(
            (item for item in items if item.id == sticker_id), None
        )
        if target is None:
            raise KeyError("表情包不存在")
        target.description = description
        target.tags = tags
        self._write_index(items)
        return target

    def remove_item(self, sticker_id: str) -> bool:
        sticker_id = str(sticker_id or "").strip()
        if not sticker_id:
            return False
        items = self._load_or_build()
        kept = [item for item in items if item.id != sticker_id]
        if len(kept) == len(items):
            return False
        self._items = kept
        self._write_index(kept)
        return True

    def examples(self, limit: int = 8) -> list[dict[str, Any]]:
        items = self._load_or_build()
        if not items:
            return []
        step = max(1, len(items) // max(1, limit))
        return [
            {"id": item.id, "description": item.description}
            for item in items[::step][:limit]
        ]
