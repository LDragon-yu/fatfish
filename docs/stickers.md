# 图片表情包

## 数据来源

- 聊天归档里的 `<img class="emoji">`：重建时按 1,057 个 emoji 处理，971 个文件可访问，
  视觉模型生成不超过 12 字的描述，存为 `media_cache.json` 的 `kind=emoji`；
- 实时 QQ `mface`：入站下载/转码后调用视觉模型，消息文本写成 `[表情包:描述]`；
  失败才回退 `[表情包:摘要]`；
- 实时识别结果缓存在 `private/stickers/live_descriptions.json`：
  优先用 `emoji_package_id + emoji_id` 作为 key；没有元数据时用预览 JPEG 的 SHA-256；
  命中缓存时连下载都可以跳过，不再调用视觉模型。
- 动图（GIF/WebP）：用 ffmpeg 抽最多 6 帧，以 Qwen `video` 帧数组交给千问 `qwen3-vl-plus`
  描述动作和情绪；千问不可用或失败时回退 DeepSeek 看首帧。
- 视频：≤20 MB 的本地视频优先用 `video_url` 直接交给千问，由服务端抽帧；超限或失败时
  回退关键帧，再失败回退 DeepSeek。
- 归档里的 GIF 表情仍使用重建时的首帧描述；没有自动重跑 971 张表情的识别。

## 索引

`raindrops/stickers.py` 在首次需要时扫描 `private/archive/media_cache.json`，
把可访问的 emoji 写进 `private/stickers/index.json`（默认 600 权限、`private/` 不入库）。
索引只保存相对路径和描述，不复制原文件；归档移动或删除时发送会返回文件不存在。

## 管理

管理台「知识库 → 表情包」可以搜索、改描述/标签、从表情库移出：

- 编辑会直接写 `private/stickers/index.json`，下一轮对话生效；
- 「移出表情库」只从索引移除，原图仍留在聊天归档里，不会删除文件；
- 如果索引被全部移空，不会在下次启动时自动从归档重建；需要恢复时可以手动删除
  `private/stickers/index.json` 后重启，让归档重新生成索引。

## 发送

模型先调用 `search_stickers(query, limit)`（按情绪/画面检索，返回 id 和描述），
再调用 `send_sticker(sticker_id, delay)`。发送时：

- QQ：`send_private_msg` 的 `image` 段，优先 `file://`，失败再尝试 ≤8 MB 的 `base64://`，
  仍失败则回退文字「（表情包）描述」；
- WebChat：`kind=sticker`，显示为文字占位；
- 写入 `messages` 的 `channel=sticker`，供历史、记忆和管理台查看。

## 边界

- 只索引用户自己聊天归档里的表情包，不联网收集；
- 表情包文件属于隐私数据，不打印、不提交；
- 搜索/发送都是普通工具调用，行为账本会记录工具名，但不复制文件内容。
