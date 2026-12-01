# Raindrops 记忆星云（3D 前端）

管理台的 3D 记忆图谱界面，独立于浅色管理台，构建后由 FastAPI 一起服务。

## 开发

```bash
cd frontend
npm install
npm run dev
```

访问 `http://127.0.0.1:5173/static/app/`（注意路径前缀）。开发服务器把 `/api` 代理到 `127.0.0.1:8080`。

## 构建

```bash
npm run build
```

输出到 `../raindrops/webui/app/`，由后端静态服务：

- `http://127.0.0.1:8080/app`（路由需重启后生效）
- `http://127.0.0.1:8080/static/app/index.html`（始终可用）

管理台左侧导航「记忆星云」已指向该页面。

## 结构

- `src/graph/types.ts`：记忆类型、图数据、激活结果类型
- `src/graph/demo.ts`：演示图数据（接入真实图谱时替换）
- `src/graph/layout.ts`：带固定种子的 3D 力导向布局
- `src/graph/activation.ts`：关键词匹配 + 2 跳激活扩散与路径
- `src/components/GraphScene.tsx`：R3F 画布、节点/边、相机与标签投影
- `src/components/DetailPanel.tsx` / `TracePanel.tsx` / `ListView.tsx`：详情、激活轨迹、2D 兜底
- `src/App.tsx`：页面状态与左右栏

设计文档见 `../docs/memory-graph.md`。页面默认读取 `/api/admin/users/{id}/graph` 与 `/graph/query`，
支持用户切换、类型筛选、搜索激活、详情、证据、激活轨迹和置顶/归档/恢复；接口不可用时可切演示数据。
