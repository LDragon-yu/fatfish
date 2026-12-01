import {
  useCallback,
  useDeferredValue,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  ArrowLeft,
  Box,
  BrainCircuit,
  Layers3,
  List,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Sparkles,
} from "lucide-react";
import {
  ApiUser,
  fetchGraph,
  fetchUsers,
  queryGraph,
  updateMemoryStatus,
} from "./api";
import { makeDemoGraph } from "./graph/demo";
import { simulateLayout } from "./graph/layout";
import { activateGraph } from "./graph/activation";
import {
  ActivationResult,
  GraphData,
  GraphNode,
  MemoryStatus,
  MemoryType,
  TYPE_META,
  TYPE_ORDER,
} from "./graph/types";
import { MemoryGraph } from "./components/GraphScene";
import { DetailPanel } from "./components/DetailPanel";
import { TracePanel } from "./components/TracePanel";
import { ListView } from "./components/ListView";

type ViewMode = "3d" | "list";
type PanelTab = "detail" | "trace";

const EMPTY_ACTIVATION: ActivationResult = {
  query: "",
  items: [],
  scores: {},
  directIds: [],
  linkedIds: [],
  seeds: [],
};

export default function App() {
  const [users, setUsers] = useState<ApiUser[]>([]);
  const [userId, setUserId] = useState<number | null>(null);
  const [graph, setGraph] = useState<GraphData | null>(null);
  const [demo, setDemo] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [reloadKey, setReloadKey] = useState(0);
  const [query, setQuery] = useState("");
  const deferredQuery = useDeferredValue(query);
  const [activation, setActivation] =
    useState<ActivationResult>(EMPTY_ACTIVATION);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [focusId, setFocusId] = useState<string | null>(null);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [activeTypes, setActiveTypes] = useState<Set<MemoryType>>(
    () => new Set(TYPE_ORDER),
  );
  const [showKeywords, setShowKeywords] = useState(true);
  const [view, setView] = useState<ViewMode>("3d");
  const [tab, setTab] = useState<PanelTab>("detail");
  const [toast, setToast] = useState("");
  const labelLayerRef = useRef<HTMLDivElement>(null);

  const loadUsers = useCallback(async () => {
    setLoading(true);
    setLoadError("");
    try {
      const list = await fetchUsers();
      setUsers(list);
      if (!list.length) {
        setLoadError("还没有用户，先在管理台添加一个白名单用户。");
        setLoading(false);
        return;
      }
      const preferred =
        list.find((item) => item.role === "owner" && item.status === "active") ||
        list.find((item) => item.status === "active") ||
        list[0];
      setUserId((current) => current ?? preferred.id);
    } catch (error) {
      setLoadError(
        `连接不上管理接口：${String(error)}。确认 Raindrops 正在运行。`,
      );
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadUsers();
  }, [loadUsers]);

  useEffect(() => {
    if (demo || !userId) return;
    let cancelled = false;
    setLoading(true);
    setLoadError("");
    fetchGraph(userId)
      .then((data) => {
        if (cancelled) return;
        setGraph(data);
        const strongest = [...data.nodes]
          .filter((node) => node.kind === "memory")
          .sort((a, b) => b.strength - a.strength)[0];
        setSelectedId(strongest?.id ?? null);
        setFocusId(null);
        setActivation(EMPTY_ACTIVATION);
        setLoading(false);
      })
      .catch((error) => {
        if (cancelled) return;
        setGraph(null);
        setLoadError(`读取记忆图谱失败：${String(error)}`);
        setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [userId, demo, reloadKey]);

  useEffect(() => {
    if (!graph) return;
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      if (demo || !userId) {
        setActivation(activateGraph(graph, deferredQuery));
        return;
      }
      try {
        const result = await queryGraph(userId, deferredQuery);
        if (!cancelled) setActivation(result);
      } catch {
        if (!cancelled) setActivation(activateGraph(graph, deferredQuery));
      }
    }, 220);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [graph, deferredQuery, userId, demo]);

  const layout = useMemo(
    () => (graph ? simulateLayout(graph) : {}),
    [graph],
  );

  const selectedNode =
    graph?.nodes.find((node) => node.id === selectedId) || null;
  const memoryCount =
    graph?.nodes.filter((node) => node.kind === "memory").length ?? 0;
  const keywordCount =
    graph?.nodes.filter((node) => node.kind === "keyword").length ?? 0;
  const typeCounts = useMemo(() => {
    const counts = Object.fromEntries(
      TYPE_ORDER.map((type) => [type, 0]),
    ) as Record<MemoryType, number>;
    for (const node of graph?.nodes || []) {
      if (node.kind === "memory" && node.type) counts[node.type] += 1;
    }
    return counts;
  }, [graph?.nodes]);
  const visibleCount = (graph?.nodes || []).filter(
    (node) =>
      node.kind !== "keyword" &&
      (node.kind === "core" || (node.type && activeTypes.has(node.type))),
  ).length;

  const selectNode = (id: string | null) => {
    setSelectedId(id);
    setFocusId(id);
    if (id) setTab("detail");
  };

  const toggleType = (type: MemoryType) => {
    setActiveTypes((current) => {
      const next = new Set(current);
      if (next.has(type)) next.delete(type);
      else next.add(type);
      return next;
    });
  };

  const showToast = (message: string) => {
    setToast(message);
    window.setTimeout(() => setToast(""), 2400);
  };

  const useDemo = () => {
    setDemo(true);
    setUsers([]);
    setUserId(null);
    setGraph(makeDemoGraph());
    setLoading(false);
    setLoadError("");
    setSelectedId("m-special-pet-pref");
    setFocusId(null);
    setQuery("");
  };

  const exitDemo = () => {
    setDemo(false);
    setGraph(null);
    setSelectedId(null);
    setFocusId(null);
    setQuery("");
    void loadUsers();
  };

  const retry = () => {
    if (userId) {
      setReloadKey((key) => key + 1);
    } else {
      void loadUsers();
    }
  };

  const changeUser = (nextId: number) => {
    if (nextId === userId) return;
    setUserId(nextId);
    setGraph(null);
    setQuery("");
    setSelectedId(null);
    setFocusId(null);
    setTab("detail");
  };

  const applyStatus = async (node: GraphNode, status: MemoryStatus) => {
    if (demo || !userId || !node.id.startsWith("m:")) {
      showToast("演示数据：这次操作没有写库");
      return;
    }
    const labels: Record<string, string> = {
      pinned: "已置顶",
      archived: "已归档",
      active: "已恢复",
    };
    try {
      await updateMemoryStatus(userId, node, status);
      showToast(`「${node.label}」${labels[status] || "已更新"}`);
      const data = await fetchGraph(userId);
      setGraph(data);
      if (status === "archived") {
        setSelectedId(null);
        setFocusId(null);
      }
    } catch (error) {
      showToast(`操作失败：${String(error)}`);
    }
  };

  const projectLabels = (
    points: { id: string; x: number; y: number; visible: boolean }[],
  ) => {
    const layer = labelLayerRef.current;
    if (!layer) return;
    const occluders = [".left-rail", ".right-rail", ".topbar"]
      .map((selector) => document.querySelector(selector))
      .filter((element): element is Element => Boolean(element))
      .map((element) => element.getBoundingClientRect());
    for (const point of points) {
      const element = layer.querySelector<HTMLElement>(
        `[data-label-id="${point.id}"]`,
      );
      if (!element) continue;
      element.style.transform = `translate(${point.x}px, ${point.y}px) translate(-50%, -50%)`;
      const covered = occluders.some(
        (rect) =>
          point.x > rect.left - 14 &&
          point.x < rect.right + 14 &&
          point.y > rect.top - 14 &&
          point.y < rect.bottom + 14,
      );
      element.style.opacity = point.visible && !covered ? "1" : "0";
    }
  };

  return (
    <div className="star-shell">
      <div className="canvas-layer">
        {graph && view === "3d" ? (
          <MemoryGraph
            graph={graph}
            layout={layout}
            activation={activation}
            selectedId={selectedId}
            focusId={focusId}
            hoveredId={hoveredId}
            activeTypes={activeTypes}
            showKeywords={showKeywords}
            onSelect={selectNode}
            onHover={setHoveredId}
            onLabelProject={projectLabels}
          />
        ) : graph ? (
          <div className="list-layer">
            <ListView
              graph={graph}
              activation={activation}
              activeTypes={activeTypes}
              onSelect={selectNode}
              query={deferredQuery}
            />
          </div>
        ) : null}
      </div>

      {graph && view === "3d" && (
        <div className="label-layer" ref={labelLayerRef}>
          {graph.clusters.map((cluster) => (
            <span
              className="cluster-label"
              key={cluster.id}
              data-label-id={`cluster:${cluster.id}`}
            >
              <span>
                <i style={{ background: cluster.color }} />
                {cluster.label}
              </span>
            </span>
          ))}
          {selectedNode && (
            <span className="node-label" data-label-id="selected">
              <span
                style={{
                  color: selectedNode.type
                    ? TYPE_META[selectedNode.type].color
                    : "#ffffff",
                }}
              >
                {selectedNode.label}
              </span>
            </span>
          )}
        </div>
      )}

      <header className="topbar">
        <a className="brand-lockup" href="/">
          <span className="brand-orb">
            <BrainCircuit size={20} />
          </span>
          <span>
            <strong>Raindrops</strong>
            <small>记忆星云</small>
          </span>
        </a>
        <div className="topbar-copy">
          <span className="eyebrow">MEMORY CONSTELLATION</span>
          <p>每一个点，都是一段可以被唤起的记忆。</p>
        </div>
        <div className="topbar-actions">
          <label className="user-picker">
            <span>查看</span>
            <select
              value={userId ?? ""}
              onChange={(event) => changeUser(Number(event.target.value))}
              disabled={demo || users.length === 0}
            >
              {users.length === 0 && <option value="">演示数据</option>}
              {users.map((user) => (
                <option key={user.id} value={user.id}>
                  {user.display_name || user.platform_id}
                  {user.effective_bot_name ? ` · ${user.effective_bot_name}` : ""}
                </option>
              ))}
            </select>
          </label>
          <span className={`demo-badge ${demo ? "demo" : "live"}`}>
            {demo ? "演示数据" : loading ? "加载中" : "真实记忆"}
          </span>
          {demo && (
            <button className="quiet-link demo-exit" onClick={exitDemo}>
              返回真实数据
            </button>
          )}
          <div className="segmented">
            <button
              className={view === "3d" ? "active" : ""}
              onClick={() => setView("3d")}
              title="3D 星云"
            >
              <Box size={14} /> 3D
            </button>
            <button
              className={view === "list" ? "active" : ""}
              onClick={() => setView("list")}
              title="列表"
            >
              <List size={14} /> 列表
            </button>
          </div>
          <a className="quiet-link" href="/">
            <ArrowLeft size={14} /> 返回管理台
          </a>
        </div>
      </header>

      {graph && (
        <>
          <aside className="left-rail panel">
            <div className="panel-section search-section">
              <div className="panel-label">
                <Search size={14} />
                唤起记忆
              </div>
              <form
                className="search-box"
                onSubmit={(event) => event.preventDefault()}
              >
                <Search size={15} />
                <input
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder="试试：小白、宠物、面试、难过…"
                />
                <kbd>↵</kbd>
              </form>
              <p className="panel-hint">
                输入关键词，星云会沿着关键词和关系链亮起。
              </p>
            </div>

            <div className="panel-section">
              <div className="panel-label">
                <SlidersHorizontal size={14} />
                记忆类型
                <button
                  className="text-action"
                  onClick={() => setActiveTypes(new Set(TYPE_ORDER))}
                >
                  全选
                </button>
              </div>
              <div className="type-list">
                {TYPE_ORDER.map((type) => {
                  const meta = TYPE_META[type];
                  const active = activeTypes.has(type);
                  return (
                    <button
                      key={type}
                      className={`type-row ${active ? "active" : ""}`}
                      onClick={() => toggleType(type)}
                    >
                      <span
                        className="type-swatch"
                        style={{ background: meta.color }}
                      />
                      <span className="type-copy">
                        <b>{meta.label}</b>
                        <small>{meta.description}</small>
                      </span>
                      <span className="type-count">{typeCounts[type]}</span>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="panel-section">
              <div className="panel-label">
                <Layers3 size={14} />
                图层
              </div>
              <label className="toggle-row">
                <span>
                  <b>关键词层</b>
                  <small>显示连接记忆的实体与主题</small>
                </span>
                <input
                  type="checkbox"
                  checked={showKeywords}
                  onChange={(event) => setShowKeywords(event.target.checked)}
                />
                <i />
              </label>
              <button className="reset-button" onClick={() => setFocusId(null)}>
                <RotateCcw size={14} /> 重置视角
              </button>
            </div>

            <div className="panel-section stats-section">
              <div className="stat-pair">
                <strong>{memoryCount}</strong>
                <span>记忆</span>
              </div>
              <div className="stat-pair">
                <strong>{keywordCount}</strong>
                <span>关键词</span>
              </div>
              <div className="stat-pair">
                <strong>{visibleCount}</strong>
                <span>当前可见</span>
              </div>
              <div className="stat-pair">
                <strong>{activation.items.length}</strong>
                <span>本次唤起</span>
              </div>
            </div>

            <div className="panel-section legend-section">
              <div className="panel-label">图例</div>
              <div className="legend-row">
                <i className="legend-dot active" /> 激活强
              </div>
              <div className="legend-row">
                <i className="legend-dot dim" /> 沉睡/归档
              </div>
              <div className="legend-row">
                <i className="legend-line" /> 直接关系
              </div>
              <div className="legend-row">
                <i className="legend-line dashed" /> 关键词连接
              </div>
            </div>
          </aside>

          <aside className="right-rail panel">
            <div className="panel-tabs">
              <button
                className={tab === "detail" ? "active" : ""}
                onClick={() => setTab("detail")}
              >
                <Sparkles size={14} /> 详情
              </button>
              <button
                className={tab === "trace" ? "active" : ""}
                onClick={() => setTab("trace")}
              >
                <BrainCircuit size={14} /> 激活轨迹
                <span>{activation.items.length}</span>
              </button>
            </div>
            {tab === "detail" ? (
              <DetailPanel
                node={selectedNode}
                graph={graph}
                activation={activation}
                onSelect={selectNode}
                onClose={() => setSelectedId(null)}
                onStatus={(status) =>
                  selectedNode && applyStatus(selectedNode, status)
                }
              />
            ) : (
              <TracePanel
                activation={activation}
                graph={graph}
                onSelect={selectNode}
              />
            )}
          </aside>

          <div className="bottom-hud">
            <span>
              <i />
              拖动旋转 · 滚轮缩放 · 点击查看
            </span>
            <span className="hud-query">
              <Search size={12} />
              {deferredQuery || "最近最强记忆"}
            </span>
            <span>{graph.links.length} 条关系</span>
          </div>
        </>
      )}

      {!graph && (
        <div className="state-layer">
          <div className="state-card">
            <span className="state-orb">
              <Sparkles size={22} />
            </span>
            <h2>{loading ? "正在展开记忆星云" : "还没有可显示的记忆"}</h2>
            <p>
              {loadError ||
                (loading
                  ? "读取记忆图谱…"
                  : "先聊几轮，或者把旧聊天导入后再来看。")}
            </p>
            <div className="state-actions">
              {!loading && <button onClick={retry}>重试</button>}
              <button className="ghost" onClick={useDemo}>
                查看演示数据
              </button>
            </div>
          </div>
        </div>
      )}

      {graph && memoryCount === 0 && (
        <div className="state-layer compact">
          <div className="state-card">
            <span className="state-orb">
              <Sparkles size={20} />
            </span>
            <h2>这个用户还没有记忆</h2>
            <p>
              记忆插件会在聊天几轮后自动整理。也可以先把旧聊天导入，再回来刷新。
            </p>
            <div className="state-actions">
              <button onClick={retry}>刷新</button>
              <button className="ghost" onClick={useDemo}>
                查看演示数据
              </button>
            </div>
          </div>
        </div>
      )}

      {toast && <div className="toast">{toast}</div>}
    </div>
  );
}
