import { ExternalLink, Pin, RotateCcw, Sparkles, Trash2, X } from "lucide-react";
import {
  ActivationResult,
  GraphData,
  GraphNode,
  MemoryStatus,
  STATUS_META,
  TYPE_META,
} from "../graph/types";

function formatTime(ts: number) {
  return new Date(ts).toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function DetailPanel({
  node,
  graph,
  activation,
  onSelect,
  onClose,
  onStatus,
}: {
  node: GraphNode | null;
  graph: GraphData;
  activation: ActivationResult;
  onSelect: (id: string) => void;
  onClose: () => void;
  onStatus: (status: MemoryStatus) => void;
}) {
  if (!node) {
    return (
      <div className="empty-detail">
        <div className="empty-orbit">
          <span />
          <span />
          <span />
        </div>
        <h3>选择一颗记忆星</h3>
        <p>拖动旋转星云，滚轮缩放。点击节点查看正文、证据和关联。</p>
      </div>
    );
  }

  const type = node.type ? TYPE_META[node.type] : null;
  const status = STATUS_META[node.status];
  const activationItem = activation.items.find((item) => item.id === node.id);
  const related = graph.links
    .filter((link) => link.source === node.id || link.target === node.id)
    .map((link) => {
      const otherId = link.source === node.id ? link.target : link.source;
      return {
        link,
        node: graph.nodes.find((entry) => entry.id === otherId),
      };
    })
    .filter((entry) => entry.node)
    .slice(0, 8);

  return (
    <div className="detail-panel-inner">
      <div className="detail-head">
        <div className="detail-kicker">
          <span className="detail-dot" style={{ background: type?.color || "#fff" }} />
          {type?.label || "记忆"}
          {node.kind === "keyword" && <span className="muted-chip">关键词</span>}
          {node.kind === "core" && <span className="muted-chip">核心锚点</span>}
        </div>
        <button className="icon-button" onClick={onClose} aria-label="关闭详情">
          <X size={16} />
        </button>
      </div>

      <h2>{node.label}</h2>
      <p className="detail-content">{node.content}</p>

      <div className="metric-row">
        <div className="metric">
          <span>记忆强度</span>
          <strong>{Math.round(node.strength)}</strong>
          <div className="meter">
            <i style={{ width: `${Math.min(100, node.strength)}%`, background: type?.color }} />
          </div>
        </div>
        <div className="metric">
          <span>置信度</span>
          <strong>{Math.round(node.confidence * 100)}%</strong>
          <div className="meter">
            <i style={{ width: `${Math.round(node.confidence * 100)}%`, background: "#8af0b0" }} />
          </div>
        </div>
      </div>

      <div className="fact-grid">
        <div><span>状态</span><b className={`status-text ${status.tone}`}>{status.label}</b></div>
        <div><span>重要度</span><b>{node.importance} / 5</b></div>
        <div><span>来源</span><b>{node.source || "—"}</b></div>
        <div><span>发生时间</span><b>{formatTime(node.occurredAt)}</b></div>
        <div><span>写入时间</span><b>{node.createdAt ? formatTime(node.createdAt) : "—"}</b></div>
        <div><span>关联数</span><b>{node.degree || 0}</b></div>
        <div><span>历史版本</span><b>{node.versionCount || 0}</b></div>
      </div>

      {node.evidence && node.kind === "memory" && (
        <div className="evidence-block">
          <span>证据</span>
          <p>「{node.evidence}」</p>
        </div>
      )}

      {node.keywords.length > 0 && (
        <div className="chip-row">
          {node.keywords.map((keyword) => (
            <button
              className="chip"
              key={keyword}
              onClick={() => {
                const keywordNode = graph.nodes.find(
                  (entry) => entry.kind === "keyword" && entry.label === keyword,
                );
                if (keywordNode) onSelect(keywordNode.id);
              }}
            >
              #{keyword}
            </button>
          ))}
        </div>
      )}

      {activationItem && (
        <div className={`activation-note ${activationItem.direct ? "direct" : "linked"}`}>
          <Sparkles size={14} />
          <span>
            {activationItem.direct ? "直接匹配" : "关联传播"} · 得分{" "}
            {activationItem.score.toFixed(2)}
          </span>
          <small>{activationItem.reason}</small>
        </div>
      )}

      {node.kind === "memory" && (
        <div className="detail-actions">
          <button className="soft-button" onClick={() => onStatus("pinned")}>
            <Pin size={14} /> 置顶
          </button>
          <button className="soft-button" onClick={() => onStatus("archived")}>
            <Trash2 size={14} /> 归档
          </button>
          <button className="soft-button" onClick={() => onStatus("active")}>
            <RotateCcw size={14} /> 恢复
          </button>
        </div>
      )}

      <div className="related-block">
        <div className="section-label">
          <span>关联记忆</span>
          <span>{related.length}</span>
        </div>
        <div className="related-list">
          {related.map(({ node: other, link }) => (
            <button className="related-item" key={link.id} onClick={() => onSelect(other!.id)}>
              <span
                className="related-dot"
                style={{
                  background: other!.type ? TYPE_META[other!.type].color : "#7ed7df",
                }}
              />
              <span className="related-copy">
                <b>{other!.label}</b>
                <small>{link.label || link.kind}</small>
              </span>
              <ExternalLink size={13} />
            </button>
          ))}
          {related.length === 0 && <p className="relaxed-hint">还没有关联记忆。</p>}
        </div>
      </div>
    </div>
  );
}
