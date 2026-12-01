# Raindrops

一个**只做一对一 QQ 私聊**的私人聊天与长期记忆项目。自研核心：**单模型 + 上下文分块 + 工具 + 触发器**。行为细节由模型判断，系统只负责上下文、执行和技术护栏。

## 当前状态

- Windows 11 原生部署：conda 环境 `fatfish`（旧名，可继续使用）或 `raindrops`、WebChat、归档 NapCat v4.18.42 + QQ 9.9.33 私聊。
- 角色由多个提示词模块组成，存在 SQLite `roles` / `role_modules`，不写进仓库；每个用户独立聊天、记忆、关系、角色、音色和功能开关，提示词跟着角色走。
- **多用户 M1/M2**：一个 QQ 号可服务多个白名单私聊用户；管理台可批准/禁用用户，并按用户配置角色、音色、功能开关、插件数值和模型 API；角色提示词不再按用户覆盖；全局默认值仍在概览/插件页维护。
- **用户隔离配置（2026-11-25）**：管理台收敛为 聊天 / 概览 / 用户 / 角色库 / 音色库 / 知识库 / 插件；「用户」页内含配置/记忆/用量子标签；每个用户可用独立 OpenAI 兼容 API，插件也走用户 API；角色由模块组成并分配；共享音色库 + 用户选择；非 owner 用户可连同聊天/记忆/知识/配置/用量一起删除。
- **知识库（2026-11-25）**：用户笔记不分类；全局知识库用标签分类和检索，自习笔记按用户归档并同步一份到全局知识库；用户配置里可从全局知识库挑选条目预设知识；网络梗并入知识库管理。
- **Token 用量（2026-11-25）**：按用户和全局统计今天/近 7 天/近 30 天/全部，不估算费用。
- **人格与数值（2026-11-25，第一阶段）**：十根性格轴（每日限额 + 3 天慢衰减 + 张力叙事）、七档心情 + 特殊情绪（链式/定时/冻结）、MBTI 八维雷达（由性格 + 行为账本 + 心情实时推导，7 天型码）、每日牌灵（只调情绪敏感度）和 `character_events` 行为账本；管理台在「用户 → 记忆 → 人格与心情」查看和调整。
- 聊天体验：连续消息 5–8 秒合并、按字数模拟打字延迟、QQ 表情收发、领域边界与简洁回复。
- 图片/视频理解：图片直接送视觉模型并生成一句描述；视频每秒 1 帧（上限 30）+ 音轨 ASR。
- **联网与记忆**：模型可按需调用 `web_search` / `web_fetch` 查公开资料；每聊几轮自动把新事件整理进长期记忆，关系近况每轮注入。
- **自习**：按用户兴趣和频率自己上网查资料，整理成带来源、带标签的笔记；笔记会按话题进入上下文，在知识库查看/删除，并同步到全局知识库。
- **Web 管理台**：浅色界面，含聊天、概览、用户（配置/记忆/用量）、角色库、音色库、知识库（用户笔记/全局知识库/网络梗/表情包）、插件；配置保存到 `private/settings.json` 并热生效。
- **插件页**：只保留全局开关和配置，不再从这里跳数据页面；记忆、语音、联网、角色、反 AI 腔、主动策略、自主时间、自习、抖音、梗百科的 provider/密钥/限额等在弹窗里编辑，配置写入 `private/plugins/<id>/settings.json`。
- **自主时间**：默认每 30 分钟一段自主时间，结合最近聊天和笔记决定查资料、刷抖音、逛贴吧、画画、做东西、休息或任何想做的事；缺能力时把愿望写进行为账本等批准。
- **抖音学习**：本人 Cookie + 静默 MCP（本机无头 Edge 或远程 HTTP MCP）；先看文案，感兴趣才读视频/评论；短视频直接给千问，长视频先转录再选关键帧；看完即删临时媒体。
- **表情包**：归档图片表情库可搜索、改描述/标签、移出表情库；模型按情绪检索后发送，原图仍留在聊天归档里。
- **用户 → 记忆**分层管理关系、人格与心情、长期事实、标签与话题、待触发和聊天记录；行为账本只记思考、学习和具体行动，可按「重要」筛选，普通消息不写入。
- 153 个测试通过。

## 快速开始

```bash
cd /d/fatfish

# 继续使用已有的 fatfish conda 环境，或新建 raindrops 环境
conda activate fatfish

# WebChat + 管理台（默认 127.0.0.1:8080）
python -m raindrops

# Windows 一键启动（自动启动/复用 NapCat 和 core，并打开 WebChat）
start.cmd

# CLI
python -m raindrops.cli

# 测试
pytest -q
```

WebChat 打开 <http://127.0.0.1:8080>。远程访问用 SSH 隧道，不要把端口开到公网。

### mock 模式

没有 `DEEPSEEK_API_KEY` 时自动使用 mock：

- 普通消息 → “嗯嗯，我在听。”
- “明天要面试/考试” → 发文字 + 语音、开话题“面试”、存记忆、更新情绪；
- “语音/晚安” → 发语音；
- 主动触发 → `no_op`，并安排下次思考。

这能验证完整的上下文、工具、落库、话题、语音消息展示链路。

## Web 管理台

首页 <http://127.0.0.1:8080> 现在是一个浅色管理台，包含：

- **聊天**：WebChat 测试台，语音可播放，可切换身份用户；
- **概览**：模型、TTS/ASR、OneBot 登录号、用户数、消息量、媒体占用、最近日志；
- **用户**：添加/批准/禁用私聊用户；每行有「配置」和「删除用户」入口；未登记的 QQ 只记为 pending，不会自动回复；
- **用户 → 配置**：给单个用户分配角色、音色、功能开关、插件数值、OpenAI 兼容 API 与生成/拆分/媒体参数，并从全局知识库预设知识；角色名和提示词由角色决定；可删除非 owner 用户；
- **角色库**：新建/复制/编辑/删除角色；角色编辑器按模块组织提示词，可新增模块、调整顺序和删除模块；用户只分配角色；
- **知识库**：用户笔记（查看/删除，不分类）、全局知识库（标签筛选、搜索、删除、复制到用户）、网络梗、表情包（搜索/改描述/移出库）；
- **记忆**：按用户查看和编辑关系/情绪、长期事实、标签、话题、待触发，搜索/删除聊天记录；
- **概览**：服务状态、QQ/OneBot、其他服务参数、全局模型/API 默认值、全局 token 用量和日志；
- **插件**：列表只保留全局开关和数值默认值；点「配置」在弹窗里编辑 provider/密钥/参数；角色库、音色库、知识库在左侧独立入口；左上角固定显示产品名 Raindrops，角色名跟着角色走。
- **知识库 · 网络梗**：搜索、新增、编辑、删除本地梗词条；支持改名、别名/标签/用法/出处，保存后下一轮查梗生效；可从 cnmeme.wiki 公开接口增量同步，同步前自动备份，手工修改默认不被覆盖；
- **梗百科**：本地 6792 条网络梗/黑话词库；消息像在问梗时只注入命中的那一条，也有 `search_meme_wiki` 工具可主动查；管理台「知识库 → 网络梗」可搜索/新增/编辑/删除词条，并支持「同步词库」。
- **音色库**：只保留共享音色列表，新建音色改为按钮弹窗；支持 SiliconFlow references/upload、Breeze Blue 克隆、MiMo preset，试听、归档与分配人数；在「用户 → 配置」里给用户选择音色。

配置优先级：`private/settings.json` > `.env` > 默认值；保存后立即热重载。API key 只显示掩码，留空表示不修改。管理接口仅接受本机访问，写操作要求 `X-Raindrops-Admin` 头并校验 Origin，**不要把 8080 暴露到公网**。

角色模块存在 SQLite `role_modules`（标题、内容、顺序）；旧 `private/users/<id>/prompts/` 仅作历史保留，运行时不再读取。
音色档案存在 SQLite `voice_profiles` 表（共享库，`users.voice_profile_id` 记录分配），参考音频在 `private/voice/profiles/`。

预览界面（不碰正式数据）：双击 `scripts/preview_web.cmd`，打开 <http://127.0.0.1:8081>。

## 配置 API key

推荐用交互脚本，输入不会回显、不经过 shell history，写入后 `.env` 权限强制 600：

```bash
. .venv/bin/activate
python scripts/setup_secrets.py
```

它会依次询问：

- `DEEPSEEK_API_KEY`：聊天模型；
- `MIMO_API_KEY`：MiMo 预置音色 / 克隆 TTS；
- `SILICONFLOW_API_KEY`：SenseVoice ASR；
- `BREEZE_API_KEY`：可选 Breeze Blue 克隆/合成 TTS。

直接回车保留当前值；输入 `clear` 清空。也可以手动编辑：

```bash
cp .env.example .env
chmod 600 .env
# 填入 DeepSeek / MiMo / SiliconFlow 的 key
```

| 变量 | 用途 |
|---|---|
| `DEEPSEEK_API_KEY` | 聊天模型；不填则 mock |
| `DEEPSEEK_MODEL` | 默认 `deepseek-flash` |
| `MIMO_API_KEY` | 语音插件首次默认值（MiMo 预置/克隆） |
| `BREEZE_API_KEY` | 语音插件首次默认值（Breeze 克隆/合成） |
| `SILICONFLOW_API_KEY` | 语音插件首次默认值（TTS 与 ASR） |
| `RAINDROPS_MOCK_LLM` | 强制 mock（`1`/`0`） |
| `RAINDROPS_PORT` | WebChat 端口，默认 8080 |
| `RAINDROPS_PROACTIVE` | 主动策略插件首次默认值；之后在「插件」页配置 |
| `RAINDROPS_WEB_SEARCH` | 联网插件首次默认值；之后在「插件」页配置 |
| `RAINDROPS_WEB_SEARCH_RESULTS` | 联网插件首次默认条数 |
| `RAINDROPS_WEB_FETCH_CHARS` | 联网插件首次默认正文上限 |
| `RAINDROPS_MEMORY_AUTO_EXTRACT` | 记忆插件首次默认值；之后在「插件」页配置 |
| `OWNER_QQ` | 只接受这个 QQ 小号的私聊 |
| `ONEBOT_ACCESS_TOKEN` | 与 NapCat 反向 WS 的 token 一致 |
| `ONEBOT_ENABLED` | 是否启用 `/onebot/ws`，默认 1 |
| `FFMPEG_PATH` | Windows 未加 PATH 时填 ffmpeg 绝对路径 |
| `TTS_MAX_CHARS` | 语音插件首次默认值；之后在「插件」页配置 |
| `RAINDROPS_VOICE_PROBABILITY` | 语音插件首次默认值；之后在「插件」页配置 |

完整配置见 `.env.example`。

### QQ 私聊接入（Windows 原生）

NapCat 反向 WS 地址：

```text
ws://127.0.0.1:8080/onebot/ws
```

在 `.env` 里设置 `OWNER_QQ` 和 `ONEBOT_ACCESS_TOKEN`，NapCat 网络配置填同一个 token。
Windows 部署步骤见 [scripts/windows/README.md](scripts/windows/README.md)。

## TTS 手动测试

### 预置音色

```bash
python scripts/tts_mimo.py --dry-run
python scripts/tts_mimo.py --text "今天真的好累啊，你陪我说会儿话嘛。"
```

输出：`private/voice/out/mimo_moli_test.wav`

### 克隆声

脚本优先用 `.env` 里的 `MIMO_VOICE_SAMPLE` 指定的文件；没有时自动找
`private/voice/` 下的第一个音频。也可以用 `--voice-file` 指定任意 mp3/wav；
非 mp3/wav 会用 ffmpeg 自动转成单声道 24k wav。

参考音频的底噪会被一起克隆。当前 `simple.mp3` 底噪约 -33 dB，清理版
`simple_clean.wav` 约 -66 dB，克隆结果明显更干净：

```bash
# 温和降噪（默认 nr=12）
./scripts/clean_voice_sample.sh private/voice/simple.mp3 private/voice/simple_clean.wav

# 更强降噪（nr=18，可能略微影响音色）
./scripts/clean_voice_sample.sh private/voice/simple.mp3 private/voice/simple_clean_strong.wav 18

python scripts/inspect_voice_sample.py --file private/voice/simple_clean.wav
python scripts/tts_mimo_clone.py --dry-run
python scripts/tts_mimo_clone.py --text "今天真的好累啊，你陪我说会儿话嘛。"
```

输出：`private/voice/out/mimo_clone_clean.wav`（`MIMO_VOICE_SAMPLE` 指向清理版时）。

### SiliconFlow CosyVoice2 克隆

当前选定音色：**references 模式 + `simple.mp3`/`simple.txt` + `speed 0.8`**，
参考输出 `private/voice/out/siliconflow_refs_tail_phrase_norm.wav`。
（upload 版的延迟感问题暂不修，频繁出现再处理。）

两种模式：

- `references`（默认优先）：每次请求带参考音频 + 文字稿，零样本克隆；
- `upload`：先上传为自定义音色，拿 `voice URI`，后续复用；
- `auto`：先试 references，失败再 upload。

```bash
python scripts/tts_siliconflow_clone.py --dry-run

# references 零样本
python scripts/tts_siliconflow_clone.py \
  --reference-audio private/voice/simple.mp3 \
  --reference-text-file private/voice/simple.txt \
  --output private/voice/out/siliconflow_clone_test.wav

# upload：保存自定义音色 URI 到 private/voice/siliconflow_voice.json（600）
python scripts/tts_siliconflow_clone.py --mode upload \
  --reference-audio private/voice/simple.mp3 \
  --reference-text-file private/voice/simple.txt \
  --output private/voice/out/siliconflow_clone_test.wav

# 复用已上传的 voice URI
URI=$(.venv/bin/python -c "import json;print(json.load(open('private/voice/siliconflow_voice.json'))['uri'])")
python scripts/tts_siliconflow_clone.py --voice-uri "$URI" \
  --text "今天真的好累啊，你陪我说会儿话嘛。"
```

- `--speed 0.8` 可以放慢；CosyVoice2 默认 1.0 偏快；
- `references` 不需要上传，适合快速测试；
- `upload` 的 voice URI 稳定，适合接入核心；
- 参考音频文字稿必须和音频逐字一致。

### 语音识别（ASR）

```bash
python scripts/asr_siliconflow.py --file private/voice/out/mimo_moli_test.wav
```

输出是转写文字，用来验证 TTS 内容和 SiliconFlow key。

### 上传参考音频（SCP）

在本地电脑执行，把 `<服务器地址>` 换成运行 raindrops 的机器：

```bash
scp <本地音频文件> <本地文案文件> ubuntu@<服务器地址>:/home/ubuntu/raindrops/private/voice/
```

- 非默认端口：`scp -P 2222 ...`
- 使用私钥：`scp -i ~/.ssh/id_ed25519 ...`
- Windows PowerShell 同样可用 `scp`，本地路径写成 `C:\Users\...\simple.mp3`；
- 文件名不必是 `sample.*`：脚本优先用 `MIMO_VOICE_SAMPLE`，未设置时自动识别 `private/voice/` 下的第一个音频；
- 文案必须与音频逐字一致，UTF-8 编码；MiMo 克隆不强制要文案，以后切 SiliconFlow 自定义音色会用到。

上传后检查：

```bash
ssh ubuntu@<服务器地址>
cd /home/ubuntu/raindrops
chmod 600 private/voice/simple.*
. .venv/bin/activate
python scripts/inspect_voice_sample.py --file private/voice/simple.mp3
python scripts/tts_mimo_clone.py --dry-run
```

## 目录

```text
raindrops/
├── raindrops/
│   ├── config.py      # 配置
│   ├── db.py          # SQLite + FTS5
│   ├── models.py      # 数据模型
│   ├── prompts.py     # 人设 / 行为原则 / 工具协议
│   ├── context.py     # 上下文分块
│   ├── state.py       # 情绪 / 关系 / 统计
│   ├── llm.py         # DeepSeek + mock
│   ├── websearch.py   # 联网搜索 / 网页抓取
│   ├── memory_curator.py # 兼容导入路径（实现已迁入记忆插件）
│   ├── memory_recall.py # 记忆召回块（插件与回退共用）
│   ├── plugins/       # 插件协议、注册表、内置记忆插件
│   ├── tools.py       # 工具定义与执行
│   ├── engine.py      # 一轮对话 / 主动消息
│   ├── scheduler.py   # 定时触发器
│   ├── tts.py         # SiliconFlow / MiMo / Breeze TTS
│   ├── asr.py         # SiliconFlow SenseVoice ASR
│   ├── onebot.py      # OneBot 11 私聊反向 WS
│   ├── web.py         # WebChat + OneBot 测试台
│   └── cli.py         # CLI 测试台
├── scripts/           # TTS / ASR / 音频检查 / Windows 启动脚本
├── docs/              # PRD / 架构 / 上下文与工具
├── vendor/            # NapCat / LLBot 等本地运行时（git 忽略）
├── tests/
└── private/           # 数据、密钥、语音样本（git 忽略）
```

## 设计文档

- [PRD](docs/PRD.md)
- [架构](docs/ARCHITECTURE.md)
- [上下文与工具](docs/CONTEXT_AND_TOOLS.md)
- [插件化架构（草案）](docs/plugin-architecture.md)
- [抖音学习插件（静默 MCP）](docs/douyin-plugin.md)
- [自主时间插件](docs/autonomy-plugin.md)
- [图片表情包](docs/stickers.md)
- [梗百科插件与词库](docs/memewiki.md)
- [用户隔离配置](docs/user-configuration.md)
- [一对多私聊多租户设计](docs/multi-user-design.md)（M1/M2 已实施；用户分配层见用户隔离配置）

## 安全与隐私

- `.env`、`private/`、所有音频都被 `.gitignore` 忽略；
- 聊天记录、记忆、语音样本、网络梗词库本地存储；云端只发必要文本/音频；
- 长期记忆、证据和关系近况统一用“我/对方”，两位主角的姓名只保留在角色提示词中；其他人物信息不脱敏；
- 网络梗数据来自 cnmeme.wiki / `dsh-memewiki`（MIT 代码，数据版权归原项目与站点），只放在 `private/plugins/memewiki/`，不提交；
- 网络梗词库里有冒犯性词条，默认只用于理解，不主动使用；玩梗尺度会避免黑称、外貌/家人攻击；
- 参考音频属于生物特征数据，不要公开或提交；
- 只克隆本人或已获得明确同意的声音，不得用于冒充；
- 后台只监听 `127.0.0.1`；远程用 Tailscale/SSH 隧道。

## 下一步

1. 观察联网查资料在真实聊天里的使用频率，调工具描述和返回长度。
2. 优化自习的选题质量、来源筛选和笔记衰减。
3. 真实使用 2–4 周后，根据反馈迭代提示词、标签和主动策略。
4. 插件化已完成；后续可迭代网络梗同步后的词条质量、cnmeme.wiki 反馈/上传和图片卡片。
5. 后续：用户侧自助配置；表情包、更多 TTS 音色；视频理解继续扩展。
