import { ArrowDownRight, ArrowUpRight, Search, Sparkles } from "lucide-react";
import {
  ActivationResult,
  GraphData,
  TYPE_META,
} from "../graph/types";

export function TracePanel({
  activation,
  graph,
  onSelect,
}: {
  activation: ActivationResult;
  graph: GraphData;
  onSelect: (id: string) => void;
}) {
  const nodeById = new Map(graph.nodes.map((node) => [node.id, node]));
  const direct = activation.items.filter((item) => item.direct);
  const linked = activation.items.filter((item) => !item.direct);

  return (
    <div className="trace-panel-inner">
      <div className="trace-head">
        <div>
          <div className="detail-kicker">
            <Sparkles size={13} />
            ACTIVATION TRACE
          </div>
          <h2>被唤起的记忆</h2>
        </div>
        <span className="trace-query">
          <Search size={13} />
          {activation.query || "最近最强记忆"}
        </span>
      </div>

      <div className="trace-summary">
        <span><b>{direct.length}</b> 直接匹配</span>
        <span><b>{linked.length}</b> 关联传播</span>
        <span><b>{activation.seeds.length}</b> 种子</span>
      </div>

      <section className="trace-section">
        <div className="section-label">
          <span>直接匹配</span>
          <span>{direct.length}</span>
        </div>
        {direct.map((item) => {
          const node = nodeById.get(item.id);
          if (!node) return null;
          return (
            <TraceRow
              key={item.id}
              node={node}
              item={item}
              onSelect={onSelect}
              icon={<ArrowUpRight size={14} />}
            />
          );
        })}
      </section>

      <section className="trace-section">
        <div className="section-label">
          <span>关联传播</span>
          <span>{linked.length}</span>
        </div>
        {linked.map((item) => {
          const node = nodeById.get(item.id);
          if (!node) return null;
          return (
            <TraceRow
              key={item.id}
              node={node}
              item={item}
              onSelect={onSelect}
              icon={<ArrowDownRight size={14} />}
            />
          );
        })}
        {linked.length === 0 && (
          <p className="relaxed-hint">这次没有沿关系扩散到其他记忆。</p>
        )}
      </section>
    </div>
  );
}

function TraceRow({
  node,
  item,
  onSelect,
  icon,
}: {
  node: ReturnType<GraphData["nodes"]["find"]>;
  item: ActivationResult["items"][number];
  onSelect: (id: string) => void;
  icon: React.ReactNode;
}) {
  if (!node) return null;
  const type = node.type ? TYPE_META[node.type] : null;
  return (
    <button className="trace-row" onClick={() => onSelect(node.id)}>
      <span className="trace-icon" style={{ color: type?.color || "#9fefff" }}>
        {icon}
      </span>
      <span className="trace-copy">
        <b>{node.label}</b>
        <small>{item.reason}</small>
      </span>
      <span className="trace-score">
        <i style={{ width: `${Math.max(8, item.score * 100)}%` }} />
        <em>{item.score.toFixed(2)}</em>
      </span>
    </button>
  );
}
