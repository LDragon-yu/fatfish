import { ArrowUpRight, Search } from "lucide-react";
import {
  ActivationResult,
  GraphData,
  GraphNode,
  MemoryType,
  STATUS_META,
  TYPE_META,
} from "../graph/types";

export function ListView({
  graph,
  activation,
  activeTypes,
  onSelect,
  query,
}: {
  graph: GraphData;
  activation: ActivationResult;
  activeTypes: Set<MemoryType>;
  onSelect: (id: string) => void;
  query: string;
}) {
  const nodeById = new Map(graph.nodes.map((node) => [node.id, node]));
  const activated = activation.items
    .map((item) => ({ item, node: nodeById.get(item.id) }))
    .filter((entry): entry is { item: ActivationResult["items"][number]; node: GraphNode } =>
      Boolean(entry.node && entry.node.type && activeTypes.has(entry.node.type)),
    );
  const top = [...graph.nodes]
    .filter(
      (node) =>
        node.kind === "memory" &&
        node.type &&
        activeTypes.has(node.type) &&
        !activated.some((entry) => entry.node.id === node.id),
    )
    .sort((a, b) => b.strength - a.strength)
    .slice(0, 80);

  return (
    <div className="list-view">
      <div className="list-head">
        <div>
          <span className="detail-kicker">
            <Search size={13} /> 2D 列表
          </span>
          <h2>记忆索引</h2>
          <p>
            当前查询「{query || "无"}」命中 {activated.length} 条，另有 {top.length} 条强记忆。
          </p>
        </div>
      </div>
      <div className="memory-table">
        {activated.map(({ item, node }) => (
          <MemoryRow
            key={node.id}
            node={node}
            score={item.score}
            reason={item.reason}
            onSelect={onSelect}
          />
        ))}
        {top.map((node) => (
          <MemoryRow key={node.id} node={node} onSelect={onSelect} />
        ))}
      </div>
    </div>
  );
}

function formatDay(ts: number) {
  return new Date(ts).toLocaleDateString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  });
}

function MemoryRow({
  node,
  score,
  reason,
  onSelect,
}: {
  node: GraphNode;
  score?: number;
  reason?: string;
  onSelect: (id: string) => void;
}) {
  const type = node.type ? TYPE_META[node.type] : null;
  const status = STATUS_META[node.status];
  return (
    <button className="memory-row" onClick={() => onSelect(node.id)}>
      <span className="memory-type" style={{ borderColor: type?.color, color: type?.color }}>
        {type?.short || "核心"}
      </span>
      <span className="memory-main">
        <b>{node.label}</b>
        <small>
          {formatDay(node.occurredAt)}
          {node.content ? ` · ${node.content}` : ""}
        </small>
      </span>
      <span className={`status-text ${status.tone}`}>{status.label}</span>
      <span className="memory-score">
        <i style={{ width: `${Math.round(node.strength)}%`, background: type?.color }} />
        <em>{score != null ? score.toFixed(2) : Math.round(node.strength)}</em>
      </span>
      <span className="memory-reason">{reason || "—"}</span>
      <ArrowUpRight size={14} />
    </button>
  );
}
