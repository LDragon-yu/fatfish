# 记忆图谱与呈现（调研 / 设计稿）

> 状态（2026-11-25）：P0/P1/P2 已实现——`memories` 主存储、关键词/关系边/证据链、聊天抽取、2 跳激活召回、
> 强度衰减与休眠、有意召回强化、版本/取代/合并、`/api/admin/users/{id}/graph` 与 3D 页面接真实数据；P3 起待做。

## 0.1 当前实现（P0/P1）

- **存储**：`memories`、`memory_keywords`、`memory_keyword_links`、`memory_edges`、`memory_evidence`、`memory_layout`，DB 版本 5；
  旧 `facts` 迁移为 `memories`（`legacy_fact_id` 关联），迁移前写 `private/backup/facts-before-memories-时间戳.json`，旧表保留只读兼容。
- **抽取**：`MemoryCurator` 每 N 轮调用一次模型，输出 7 类记忆、关键词、关联编号和原话证据；校验/去重/近似合并后写入图谱，
  关系近况仍写 `state.relationship_notes`；没有 topic 的旧事实会用高频二字词补关键词。
- **召回**：`memory_graph.activate` 做关键词/文本直接匹配 + 记忆边与关键词桥的 2 跳扩散；沉睡降权、归档不参与；
  每轮注入核心记忆、最近事件和激活结果，每条都带发生/记录日期；`facts` 只在没有 memories 时作为旧库兜底。
- **接口**：`GET /graph`、`POST /graph/query`、`GET /graph/node/{id}`、`POST /graph/memories/{id}/status`；
  admin 记忆页的 facts 读写已映射到 memories，旧前端不用改。
- **3D 页面**：`/app` 与 `/static/app/index.html` 读取真实用户/图谱/激活结果，支持用户切换、类型筛选、搜索、
  详情、证据、激活轨迹、置顶/归档/恢复和 2D 列表；无数据/接口失败时可切演示数据。
- **P2 生命周期**：按类型半衰期（事件 45 天、情绪 30 天、约定 60 天、经验 120 天、事实 180 天、关系 240 天、
  偏好 365 天，按重要度加权）每 6 小时最多衰减一次；低于 22 转 dormant，重要/核心类型有强度地板。
  当前话题直接唤起的记忆会在真实用户回合小幅强化（+1.2，最多 3 条），沉睡记忆回到 30 以上会重新活跃；
  置顶不衰减。编辑、合并、取代都会写入 `memory_versions`，取代的旧记忆状态为 `superseded`，默认不出现在图谱和召回里。
- **未做（P3/P4）**：dormant 的定时清理策略细化、记忆合并的图形化操作、布局保存、时间轴、社区聚类、embedding。

## 0. 截图在展示什么

你发的那张图不是普通的“聊天记录列表”，而是一套 **图记忆（graph memory）** 的调试/可视化界面：

- 中间是力导向/星云式记忆网络，节点是记忆或关键词，线是关系；
- 顶部左侧写“每一个点，都是一段可以被唤起的记忆”，强调“点 = 可召回单元”，不是文件夹；
- 右侧详情卡包含：记忆正文、类型（偏好态度）、记忆强度 86.0、当前状态、证据类型、来源编号、写入时间、“追溯这段记忆”；
- 右下 `ACTIVATION TRACE / 被唤起的记忆` 把一次召回拆成“直接匹配”和“关联传播”，并给每条命中打分；
- 节点按类型/簇分色，大小/亮度通常对应重要度、强度或激活值。

从字段和交互看，它属于 DSH 的“记忆星图/记忆星云”这一族：`dsh-memory-nebula`、`Memory Lattice`、`dsh-neuron-memory` 都有类似设计。其中 `dsh-memory-nebula` 的 recall 文档与截图里的“why / chain”最接近：种子按覆盖率打分、沿边扩散每跳衰减、最多两跳、每条命中带证据链；`Memory Lattice` 则把“记忆强度 × 相关性 × 到期加权”直接写进召回公式。截图不一定是其中某一个的同一版本，但它的信息架构属于同一类。

## 1. 这类系统的共同骨架

### 1.1 五层记忆

| 层 | 内容 | 生命周期 |
|---|---|---|
| 原始事件 | 消息、图片、语音转写、网页、笔记原文 | 保留，作为证据 |
| 原子记忆 | 一条可独立召回的事实/事件/偏好/关系/目标 | 可强化、衰减、合并、归档 |
| 关键词/实体层 | 人物、地点、主题、动作、情绪、时间、属性 | 作为图节点或高权重标签，连接不同记忆 |
| 主题/社区层 | 围绕“宠物”“面试”“部署”等形成的簇 | 可自动聚类，也可人工命名 |
| 核心/自我层 | 人格、价值观、长期关系、稳定偏好 | 不衰减或极慢衰减，作为召回锚点 |

关键点：**类别不是唯一的文件夹**。一条“我不想再养宠物，因为小白走丢”的记忆同时是：

- 事件（小白走丢）
- 偏好/态度（不想再养宠物）
- 关系（和主人聊到失去）
- 情绪（难过、回避）
- 主题（宠物、失去）

如果只塞进一个“偏好态度”分类，就会丢掉其他召回入口。正确做法是：**一个主类型用于展示，多个关键词/实体用于检索，多个关系边用于扩散**。

### 1.2 关键词不是标签，而是图节点

“多层关键词”可以落成四层：

```text
领域/主题     宠物、工作、学业、关系、健康、兴趣、计划
实体          小白、猫、狗、主人、朋友、公司、项目
动作/事件     走丢、面试、加班、搬家、吵架、道歉
属性/情绪     难过、委屈、信任、害怕、不想再养
```

记忆 ↔ 关键词是多对多、带权重的边；关键词 ↔ 关键词有父子、别名、共现关系。这样：

- 搜“小白”能直接命中实体；
- 搜“宠物”能通过父级/主题扩散到相关记忆；
- 搜“难过”能命中情绪层，再连到事件；
- 同一段记忆可以同时从事件、偏好、关系三个入口被唤起。

关键词表要半受控：模型可以建议新词，但必须做规范化（大小写、别名、单复数/中英、同义词合并），重要词由管理员合并/禁用；不能让每次抽取自由生成一套新标签。

### 1.3 记忆强度、置信度、重要性必须分开

这是最容易做错的地方。截图里的“记忆强度 86.0”不应该等同于“这条记忆有多真”。

- **relevance**：这次查询和这条记忆有多相关，查询级，不持久；
- **strength / accessibility**：这条记忆有多容易被想起，随时间和强化变化；
- **importance**：这条记忆对关系/人格有多重要，写时评估，低频调整；
- **confidence**：这条记忆有多可信，来源、证据数、是否被确认；
- **status**：active / dormant / archived / superseded / forgotten。

召回分数应是 `relevance × strength × confidence × type_prior` 的组合；强度低但置信度高的核心事实仍应保留，不能因为“很久没提”就丢掉。

### 1.4 激活式召回（activation spreading）

不是简单 top-k 向量检索，而是：

1. 当前消息 + 最近对话 + 人格/关系状态 → 种子关键词/实体；
2. FTS/BM25/关键词匹配 → 直接命中记忆；
3. 沿记忆↔关键词、记忆↔记忆的边扩散 1–2 跳，每跳衰减；
4. 高分节点进入候选池，做去重、多样性、预算截断；
5. 记录“为什么被唤起”：种子、路径、每跳分数；
6. 只注入 top N 条，其余留作“另有 N 条未展开”。

`dsh-memory-nebula` 的公开文档给了一个可参考的工程参数：种子按覆盖率打分（coverage^1.35），沿边扩散每跳 ×0.58，最多 2 跳，前沿宽度 110，命中带 why/chain。`Memory Lattice` 则用 BM25 + 记忆强度 × 到期加权，并设置“相对证据门槛”防止泛词沾边。两者都强调：**检索不是一次向量相似度，而是证据链 + 扩散**。

### 1.5 遗忘与强化

- 按类型设半衰期：核心/人格/偏好长期不衰减；事实/决策较长；事件/情绪较短；
- 被“有意想起/使用”才强化，单纯展示不强化，避免回声室；
- 衰减到阈值进入沉睡/归档，不删除；可被再次唤起或手动恢复；
- 强化有软上限（例如 strength > 2.5 后增益递减），防止少数记忆占满召回位；
- 置信度与强度分开变化，记忆被纠正时更新置信度/版本，而不是简单重写。

ACT-R 的基础激活 `B_i = ln(Σ t_j^-d)`、扩散激活 `S_i = Σ W_j S_ji`、fan effect 都是可借鉴的数学基础；工程上可以用更简单的半衰期公式，但要把“最近一次/历史多次/被使用次数”分开计。

## 2. 代表方案对比

| 方案 | 组织方式 | 强项 | 局限 / 可借鉴点 |
|---|---|---|---|
| MemGPT / Letta | 主上下文、recall、archival 三层；core memory blocks | 上下文管理清晰；显式可编辑块 | 不是图记忆；块会膨胀/漂移；适合做“核心层” |
| A-MEM | Zettelkasten 原子笔记 + 关键词/标签 + LLM 自动链接 + 记忆演化 | 最接近“多层关键词 + 图”；链接和演化机制完整 | 原地改写旧记忆，缺少版本/审计；链接可能幻觉 |
| Mem0 | 向量 + KV + 属性图；抽取/去重/更新 | 生产化、提取管线成熟 | 图较浅；可解释性和可视化弱 |
| Zep / Graphiti | 双时态知识图谱（实体/关系/事实，带有效时间） | 事实更新、历史追溯强 | 基础设施重；不适合直接复刻到 SQLite |
| GraphRAG | 实体/关系图 + 层次社区 + 社区摘要 | 主题/全局问题强；层次聚类成熟 | 索引重、成本高；更适合文档库而非私人聊天 |
| MemOS | Memory OS、TreeTextMemory、标签/图/向量混合 | 记忆类型和标签体系完整；可调度 | 体系庞大；可借鉴分层和标签邻域 |
| Nowledge Mem | 7 类节点、11 类边、渐进披露、EVOLVES 版本链 | 类型/边/证据链/可视化都成熟 | 产品化重；适合借鉴 schema |
| Memory Lattice | STM/LTM/沉睡/人格；BM25 + 记忆强度 + SM-2 | 检索公式和遗忘曲线落地；3D 星云 | 类型/池较多；可作为强度模型参考 |
| dsh-memory-nebula | 只读聚合多来源；6/7 类边；扩散激活 + 证据链 + 三视图 | 最接近截图；why/chain 机制清晰 | 偏可视化/只读聚合；需要自己实现写入 |
| dsh-neuron-memory | 海马体缓冲 → 夜巡 → 关键词池 → 半衰期 + 间隔重复 | 分层和记忆池简单实用 | 池较固定；语义召回弱 |
| ACT-R / NOOA | 基础激活 + 扩散 + fan effect + 惰性衰减 | 数学解释力强 | 参数多；需按产品调参 |

## 3. Raindrops 的方案建议

### 3.1 记忆类型（固定，用于展示和先验）

建议内部固定 7 类，UI 上可合并成 5 个簇：

```text
episodic     事件/经历（今天面试、周日搬家）
semantic     事实/知识（他在南京读书、公司名）
preference   偏好/态度（不喜欢被叫小名、不想养宠物）
relationship 关系/人物（对某人的印象、关系变化）
intention    目标/承诺/待办（下周去面试、答应提醒关灯）
procedural   做法/经验（遇到 X 先做 Y）
emotion      情绪记忆（某次吵架的难受、被安慰的安心）
```

主类型只决定颜色/默认衰减曲线；检索时仍通过关键词和边跨类型召回。

### 3.2 SQLite schema（建议）

```sql
memories(
  id, user_id, type, title, content, summary,
  occurred_at, created_at, updated_at,
  importance, strength, confidence,
  status, source_kind, source_message_id, source_url,
  privacy_scope, version
)

memory_keywords(
  id, user_id, name, normalized, kind,
  parent_id, aliases, weight, created_at
)

memory_keyword_links(
  memory_id, keyword_id, weight, role
)

memory_edges(
  id, user_id, from_memory_id, to_memory_id,
  type, weight, evidence, created_at
)

memory_traces(
  id, user_id, query, seed_json, activated_json,
  path_json, used, created_at
)
```

`memories_fts` 用 FTS5 trigram 索引 title/content/summary，保留现有 SQLite 技术栈；先不引入向量库。以后需要语义召回，可以用模型扩写查询，或可选本地 embedding（不作为第一阶段依赖）。

### 3.3 多层关键词

- L1 领域/主题：宠物、工作、学业、关系、健康、兴趣、计划；
- L2 实体：人物、动物、地点、组织、项目；
- L3 动作/事件：走丢、面试、加班、道歉、搬家；
- L4 属性/情绪：难过、委屈、信任、害怕、不想再养。

每条记忆写入时让模型返回 `keywords: [{name, kind, role}]`，但必须：

- 统一小写/去空白/别名归一；
- 复用已有 keyword，不轻易新建同义词；
- 对高频新词由管理员审核合并；
- 限制每条记忆 3–8 个关键词，避免“标签爆炸”。

### 3.4 召回公式（初始版本）

```text
seed_score = 0.45*coverage^1.35 + 0.20*entity_match
           + 0.15*recency + 0.10*strength + 0.10*core_prior

spread(hop) = parent * 0.58 / log(2 + degree)

final = relevance * (0.6 + 0.4*strength)
      * (0.7 + 0.3*recency)
      * confidence
      * type_prior
```

然后做 MMR/相似去重，最多注入 6–8 条或 900–1200 字；保留“另有 N 条未展开”。公式参数先做成配置，观察真实聊天后再调。

### 3.5 强度与衰减

- 核心/人格/稳定偏好：不衰减或 365 天以上；
- 关系/事实：180–365 天；
- 事件/情境：30–90 天；
- 情绪：7–14 天；
- 衰减用指数或 ACT-R 基础激活；被有意召回/使用时 +strength，并重置该条的衰减计时；
- 进入 dormant/archived 不删除，UI 可恢复；
- 每条记忆保留 `confidence` 和来源证据，不因强度低就删。

### 3.6 呈现方式：3D 优先（已确认）

你明确喜欢截图那种界面，所以第一版直接做 **3D 记忆星云**，但保留 2D 列表/时间轴作为可用性兜底。设计目标不是“炫”，而是让 3D 真正帮助理解记忆结构。

#### 视觉

- 深色星空底（近 `#05070d`），轻微径向渐变和星尘，不铺满高亮；
- 中心是“自我/关系”核心星，周围按主类型形成 5–7 个星座簇；
- 记忆节点：柔和发光的小球/光点，颜色 = 主类型，大小 = 重要度/强度，亮度 = 本次激活；
- 核心/置顶节点有细环；dormant/archived 节点降饱和、降透明度；
- 边：记忆–关键词为细淡线，记忆–记忆明确关系为稍亮线，语义相似为虚线/低透明度；激活路径高亮并带流动粒子；
- 标签：簇标签常显，单条记忆标签只在悬停/选中时显示，避免文字糊成一团。

#### 初始布局

- 前端自写 3D 力导向布局（斥力 + 边弹簧 + 簇锚点 + 中心弱吸引），带固定种子，刷新后位置稳定；
  不引入 d3-force-3d，布局逻辑在 `frontend/src/graph/layout.ts`；
- 手动拖动节点后写入 `memory_layout`，下次保持；
- 默认只显示记忆节点和强关系边；关键词节点作为“第二层”默认弱化/可开关，放大或聚焦时出现，避免一层就变成毛线球。

#### 交互

- 轨道旋转、滚轮缩放、双击聚焦节点、拖节点固定；
- 搜索/筛选后相机飞向匹配簇，匹配节点依次亮起；
- 点击节点打开右侧详情：正文、类型、强度、置信度、状态、证据类型、来源、写入时间、关联记忆；
- `ACTIVATION TRACE`：种子 → 直接匹配 → 关联传播；点击每一步聚焦路径，节点/边同步高亮；
- “走这段记忆”按钮：以当前节点为中心展开 1–2 跳，其他节点变暗；
- 支持置顶、遗忘/恢复、合并、拆分、改类型、合并关键词；
- 2D 视图切换：列表/时间轴/簇列表，保证低性能设备和阅读场景可用。

#### 性能

- 默认加载最强/最近的 800–1500 个节点，关键词层按需展开；数据库可以存 5k–10k 条；
- 使用低面数球体/精灵，标签只对选中/悬停节点渲染；边用线段/批量线；
- 模拟冷却后暂停渲染循环；设备像素比上限 2；移动端默认 2D；
- 5k 节点以上优先显示簇聚合，点簇展开，不做“一次画完”。

#### 3D 的边界

- 3D 只用于管理台“记忆图谱”，不进入聊天页，不影响聊天性能；
- 默认不自动旋转，减少眩晕；
- 任何时候都可以切到 2D 列表；3D 不是唯一入口；
- 先做视觉原型验证手感，再接真实数据；避免“壳很漂亮、记忆是错的”。

### 3.7 3D 技术栈与接口

前端已重构为现代构建链（原型在 `frontend/`）：

- Vite 8 + React 19 + TypeScript 5.9；Three.js 由 `@react-three/fiber` 9 驱动，`@react-three/drei` 提供轨道控制与星空，
  `@react-three/postprocessing` 做轻量 Bloom；
- 依赖全部本地安装，不依赖 CDN，离线可用；
- 3D 页面独立于现有浅色管理台，全屏深色画布；顶部有返回管理台链接；
- 布局、激活、demo 数据都是纯 TS 模块（`graph/layout.ts`、`graph/activation.ts`、`graph/demo.ts`），
  接真实数据时只替换数据源；
- 簇标签与选中节点标签用 DOM 覆盖层投影定位（相机投影到屏幕坐标），不把 React 根嵌进 Canvas；
- 构建输出到 `raindrops/webui/app/`，生产由 FastAPI 一起服务：`/app`（需重启后生效）或
  `/static/app/index.html`；管理台导航「记忆星云」已加入口；
- 开发：`cd frontend && npm run dev`，访问 `http://127.0.0.1:5173/static/app/`，API 代理到 8080；
- 2D 列表继续在同一个前端里切换，不做第二套页面。

后端接口（均已实现）：

```text
GET  /api/admin/users/{id}/graph?types=&include_archived=&limit=
POST /api/admin/users/{id}/graph/query          # {query, limit} -> activation + trace
GET  /api/admin/users/{id}/graph/node/{node_id} # m:12 / k:3 详情、证据、邻居、版本
POST /api/admin/users/{id}/graph/memories/{memory_id}/status  # active|pinned|dormant|archived
GET  /api/admin/users/{id}/graph/memories/{memory_id}/versions
POST /api/admin/users/{id}/graph/memories/{target_id}/merge   # {source_id} 合并并保留版本
POST /api/admin/users/{id}/graph/memories/{old_id}/supersede # {new_id} 标记旧记忆被取代
POST /api/admin/users/{id}/graph/decay          # 手动触发一次衰减（管理/测试）
```

`/graph` 返回：

```json
{
  "nodes": [
    {"id":"m:12","kind":"memory","type":"preference","label":"不想再养宠物",
     "strength":86,"importance":5,"confidence":0.92,"status":"active",
     "clusterId":"preference","keywords":["小白","宠物"],"evidence":"小白走丢以后…"}
  ],
  "links": [
    {"id":"keyword:m:12->k:3","source":"m:12","target":"k:3","kind":"keyword","weight":0.8}
  ],
  "clusters": [
    {"id":"preference","type":"preference","label":"偏好与态度","color":"#ffd166",
     "position":[1.2,8.4,-3.1],"count":42}
  ],
  "core": {"id":"core:self","kind":"core","label":"doki"},
  "layout": {"m:12": [1.2, 3.4, 5.6]},
  "stats": {"nodes": 842, "links": 3100, "keywords": 96}
}
```

`/graph/query` 返回 `activated` 和 `trace`：种子、直接匹配、每跳路径、分数、命中理由；前端用它做光脉冲和右侧 `ACTIVATION TRACE`。坐标只在管理员拖动后落库，其余由前端确定性布局生成。

### 3.9 从原始聊天归档重建

原始 QQ 归档（`高雨潇聊天归档.zip`，WEFLOW HTML）可以通过 `scripts/rebuild_memory_from_archive.py` 全量重建：

```bash
python scripts/rebuild_memory_from_archive.py \
  --stage all --workers 4 \
  --db private/archive/rebuild.db \
  --backup-memories --reset-extract
```

- `media` 阶段按 SHA/路径去重，对图片做视觉描述、语音做 ASR、视频抽 3 帧 + 音轨 ASR，结果缓存到
  `private/archive/media_cache.json`，可重跑续传；
- `import` 阶段把 6 万余条消息渲染成带时间、角色、`[图片:描述]`/`[语音:转写]`/`[视频:描述]` 的文本，
  写入 staging 数据库的 `messages`，不碰生产库；
- `extract` 阶段按活跃日/字符预算分块抽取记忆，默认写 staging；`--reset-extract` 清除旧记忆并保留备份；
- 确认 `private/archive/rebuild_report.json` 后，用 `scripts/apply_memory_rebuild.py`（由
  `scripts/windows/apply_rebuild.ps1` 调用）停 core、备份生产库、只合并消息/记忆表并重启；
- 本次重建结果：64,239 条消息、1,859 个唯一媒体，生成 2,559 条记忆、4,108 条证据、3,517 个关键词、
  2,505 条关系边；用户、角色、音色和设置保持原样。

### 3.8 与现有数据的迁移

- `facts`：每条转为 `memories`，`kind` 映射 type，`topic` 转为关键词，`source_message_id` 保留；
- `knowledge_notes`：转为 `semantic` 或 `procedural`，`tags` 转为关键词，`source_url` 保留；
- `topics`：保留为“主题关键词/未完成话题”，不直接当记忆节点；
- `messages`：原始证据，不复制成记忆节点；
- `character` 的人格/关系：作为 core anchors / seed prior，不进入普通记忆图。

## 4. 第二阶段路线（已确认 3D 优先）

1. **P0（已完成）**：schema + 关键词规范化 + facts 迁移（带 JSON 备份，不删旧表）+ 记忆抽取 JSON 校验；
2. **P0.5（已完成）**：现代前端 3D 视觉原型（React + R3F + 自写布局 + 虚拟数据），验证手感、性能和视觉；
3. **P1（已完成）**：memories + 关键词/实体 + 2 跳激活 + 证据链 + 注入预算，接真实图谱数据；
   `memories_fts` 已维护，当前规模用内存匹配，5k+ 时改为 FTS 预筛；
4. **P2（已完成）**：强度/衰减/唤醒 + dormant 自动转换 + 版本/取代/合并；
5. **P3（部分完成）**：详情、activation trace、置顶/归档/恢复、版本计数已做；合并的图形化操作、布局保存、时间轴待做；
6. **P4**：社区聚类、可选本地 embedding、导入压缩包聊天记录重建。

## 5. 已确认的取舍

1. 主类型用 7 类，UI 合并成 5 簇；
2. 关键词层级控制在 3 层（领域/实体/事件-情绪），不做无限深树；
3. 第一版直接做 3D，2D 列表/时间轴作为兜底；
4. 记忆强度按类型半衰期 + 有意召回强化，不把“展示过”算强化；
5. `facts` 迁移到 `memories`，旧表保留为只读兼容视图；
6. 当前记忆数据可以清空，后续用压缩包聊天记录重建。

## 参考

- [dsh-memory-nebula recall-and-tools](https://github.com/hanhan9999999999999999999/dsh-memory-nebula/blob/main/docs/recall-and-tools.md)
- [dsh-memory-nebula 插件页](https://dshpluginhub.ai/zh/plugins/dsh-memory-nebula)
- [Memory Lattice 插件页](https://dshpluginhub.ai/zh/plugins/memory-lattice)
- [dsh-neuron-memory 介绍](https://blog.yeyupiaoling.cn/article/1793773969499)
- [A-MEM 论文](https://arxiv.org/abs/2502.12110)
- [MemGPT 论文](https://arxiv.org/abs/2310.08560)
- [MemOS 论文](https://arxiv.org/abs/2507.03724)
- [MemOS TreeTextMemory 文档](https://github.com/MemTensor/MemOS/blob/main/docs/en/open_source/modules/memories/tree_textual_memory.md)
- [Nowledge Mem 知识图谱文档](https://mem.nowledge.co/docs/knowledge-graph)
- [GraphRAG 层次社区资料](https://github.com/TerrenceMcGuinness-NOAA/global-workflow/wiki/GraphRAG-Hierarchical-Community-Materialization)
- [ACT-R 基础激活与扩散](https://www.ai.rug.nl/~katja/thesis/assets/Chapter5_Mehlhorn.pdf)
- [NOOA Memory 的 ACT-R 工程实现](https://github.com/neoneye/agent-memory-atlas/blob/38dfb2986e9814533e21a8fb5936b852db3db70b/content/systems/nooa-memory.md)
- [Spector Cortex 3D 记忆可视化](https://spectrayan.com/blog/spector-cortex-watching-ai-neurons-in-3d)
