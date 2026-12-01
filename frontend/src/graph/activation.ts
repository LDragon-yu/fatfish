import {
  ActivationItem,
  ActivationResult,
  GraphData,
  GraphNode,
} from "./types";

const STOP_WORDS = new Set([
  "的", "了", "是", "在", "我", "你", "他", "她", "它", "们",
  "和", "与", "就", "都", "也", "还", "很", "不", "有", "没",
  "这", "那", "一个", "什么", "怎么", "为什么", "因为", "所以",
  "然后", "可以", "现在", "今天", "昨天", "明天", "吗", "呢",
  "吧", "啊", "呀", "哦", "嗯",
]);

function tokenize(query: string): string[] {
  const raw = query
    .toLowerCase()
    .replace(/[，。！？、,.!?;；:：()[\]{}"'“”‘’《》\-_/\\|]/g, " ")
    .split(/\s+/)
    .map((part) => part.trim())
    .filter(Boolean);
  const tokens = new Set<string>();
  for (const part of raw) {
    if (part.length >= 2 && !STOP_WORDS.has(part)) {
      tokens.add(part);
      // 中文长句拆 2-gram，便于“小白走丢”命中“小白”和“走丢”
      if (/[一-鿿]/.test(part) && part.length > 3) {
        for (let i = 0; i < part.length - 1; i += 1) {
          const gram = part.slice(i, i + 2);
          if (!STOP_WORDS.has(gram)) tokens.add(gram);
        }
      }
    }
  }
  return [...tokens];
}

function textOf(node: GraphNode): string {
  return `${node.label} ${node.title || ""} ${node.content || ""} ${node.keywords.join(" ")}`.toLowerCase();
}

function coverage(node: GraphNode, tokens: string[]): number {
  if (!tokens.length) return 0;
  const text = textOf(node);
  const hits = tokens.filter((token) => text.includes(token)).length;
  return hits / tokens.length;
}

function adjacencyOf(graph: GraphData) {
  const adjacency = new Map<string, Array<{ id: string; weight: number; linkId: string }>>();
  for (const link of graph.links) {
    (adjacency.get(link.source) || adjacency.set(link.source, []).get(link.source)!).push({
      id: link.target,
      weight: link.weight,
      linkId: link.id,
    });
    (adjacency.get(link.target) || adjacency.set(link.target, []).get(link.target)!).push({
      id: link.source,
      weight: link.weight,
      linkId: link.id,
    });
  }
  return adjacency;
}

export function activateGraph(
  graph: GraphData,
  query: string,
  limit = 36,
): ActivationResult {
  const tokens = tokenize(query);
  const nodeById = new Map(graph.nodes.map((node) => [node.id, node]));
  const adjacency = adjacencyOf(graph);
  const scores: Record<string, number> = {};
  const directIds = new Set<string>();
  const linkedIds = new Set<string>();
  const items = new Map<string, ActivationItem>();
  const seeds: string[] = [];
  const queue: Array<{
    id: string;
    score: number;
    path: string[];
    depth: number;
    direct: boolean;
  }> = [];

  const addScore = (id: string, score: number) => {
    scores[id] = Math.max(scores[id] || 0, score);
  };

  if (tokens.length) {
    for (const node of graph.nodes) {
      if (node.kind === "keyword") {
        const hit = tokens.some((token) => node.label.toLowerCase().includes(token));
        if (hit) {
          const strength = node.strength || 40;
          const score = 0.45 + strength / 220;
          addScore(node.id, score);
          seeds.push(node.id);
          queue.push({
            id: node.id,
            score,
            path: [node.id],
            depth: 0,
            direct: false,
          });
        }
        continue;
      }
      if (node.kind === "core") continue;
      const cov = coverage(node, tokens);
      if (cov <= 0) continue;
      const strengthPart = (node.strength || 0) / 100;
      const importancePart = (node.importance || 0) / 5;
      const score = Math.pow(cov, 1.35) + strengthPart * 0.16 + importancePart * 0.08;
      addScore(node.id, score);
      directIds.add(node.id);
      seeds.push(...tokens.filter((token) => textOf(node).includes(token)));
      queue.push({
        id: node.id,
        score,
        path: [node.id],
        depth: 0,
        direct: true,
      });
      items.set(node.id, {
        id: node.id,
        score,
        direct: true,
        path: [node.id],
        reason: `直接匹配：${tokens.filter((token) => textOf(node).includes(token)).join("、")}`,
      });
    }
  } else {
    // 空查询时展示最近的强记忆，不做扩散。
    const top = [...graph.nodes]
      .filter((node) => node.kind === "memory")
      .sort((a, b) => b.strength - a.strength)
      .slice(0, 18);
    for (const node of top) {
      const score = 0.3 + node.strength / 200;
      addScore(node.id, score);
      items.set(node.id, {
        id: node.id,
        score,
        direct: true,
        path: [node.id],
        reason: "当前最强记忆",
      });
    }
  }

  // 扩散：最多 2 跳，keyword 节点只作中转，不占最终结果。
  const visitedDepth = new Map<string, number>();
  while (queue.length) {
    const current = queue.shift()!;
    if (current.depth >= 2) continue;
    const lastDepth = visitedDepth.get(current.id) ?? -1;
    if (lastDepth >= current.depth) continue;
    visitedDepth.set(current.id, current.depth);
    const neighbors = adjacency.get(current.id) || [];
    const degree = Math.max(1, neighbors.length);
    for (const neighbor of neighbors) {
      const nextNode = nodeById.get(neighbor.id);
      if (!nextNode) continue;
      const decay = 0.58 / Math.log2(2 + degree);
      const nextScore = current.score * decay * (0.65 + neighbor.weight * 0.5);
      if (nextScore < 0.035) continue;
      addScore(neighbor.id, nextScore);
      if (nextNode.kind === "memory") {
        if (!directIds.has(nextNode.id)) linkedIds.add(nextNode.id);
        const existing = items.get(nextNode.id);
        const path = [...current.path, nextNode.id];
        if (!existing || nextScore > existing.score) {
          items.set(nextNode.id, {
            id: nextNode.id,
            score: nextScore,
            direct: directIds.has(nextNode.id),
            path,
            reason: `关联传播：${current.path
              .map((id) => nodeById.get(id)?.label || id)
              .join(" → ")}`,
          });
        }
      }
      if (current.depth + 1 < 2) {
        queue.push({
          id: nextNode.id,
          score: nextScore,
          path: [...current.path, nextNode.id],
          depth: current.depth + 1,
          direct: false,
        });
      }
    }
  }

  const all = [...items.values()].sort((a, b) => b.score - a.score);
  const maxScore = all[0]?.score || 1;
  const normalized = all.slice(0, limit).map((item) => ({
    ...item,
    score: Math.min(1, item.score / maxScore),
  }));
  const normalizedScores: Record<string, number> = {};
  for (const [id, score] of Object.entries(scores)) {
    normalizedScores[id] = Math.min(1, score / maxScore);
  }

  return {
    query,
    items: normalized,
    scores: normalizedScores,
    directIds: [...directIds],
    linkedIds: [...linkedIds],
    seeds: [...new Set(seeds)].slice(0, 16),
  };
}
