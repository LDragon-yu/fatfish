import { GraphData, GraphNode, LayoutMap } from "./types";

function mulberry32(seed: number) {
  let a = seed;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const add = (a: [number, number, number], b: [number, number, number]) =>
  [a[0] + b[0], a[1] + b[1], a[2] + b[2]] as [number, number, number];
const scale = (a: [number, number, number], n: number) =>
  [a[0] * n, a[1] * n, a[2] * n] as [number, number, number];
const sub = (a: [number, number, number], b: [number, number, number]) =>
  [a[0] - b[0], a[1] - b[1], a[2] - b[2]] as [number, number, number];
const length = (a: [number, number, number]) =>
  Math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2]);

function randomAround(
  rng: () => number,
  center: [number, number, number],
  radius: number,
): [number, number, number] {
  const u = rng();
  const v = rng();
  const theta = 2 * Math.PI * u;
  const phi = Math.acos(2 * v - 1);
  const r = radius * (0.35 + rng() * 0.65);
  return [
    center[0] + r * Math.sin(phi) * Math.cos(theta),
    center[1] + r * Math.cos(phi),
    center[2] + r * Math.sin(phi) * Math.sin(theta),
  ];
}

export function simulateLayout(graph: GraphData): LayoutMap {
  const rng = mulberry32(20261126);
  const clusterCenter = new Map(
    graph.clusters.map((cluster) => [cluster.id, cluster.position]),
  );
  const positions: Record<string, [number, number, number]> = {};
  const velocities: Record<string, [number, number, number]> = {};
  const nodeById = new Map(graph.nodes.map((node) => [node.id, node]));
  const linkedMemory = new Map<string, GraphNode[]>();

  for (const link of graph.links) {
    if (link.kind !== "keyword") continue;
    const memory =
      nodeById.get(link.source)?.kind === "memory"
        ? nodeById.get(link.source)
        : nodeById.get(link.target)?.kind === "memory"
          ? nodeById.get(link.target)
          : null;
    const keyword =
      nodeById.get(link.source)?.kind === "keyword"
        ? nodeById.get(link.source)
        : nodeById.get(link.target)?.kind === "keyword"
          ? nodeById.get(link.target)
          : null;
    if (!memory || !keyword) continue;
    const list = linkedMemory.get(keyword.id) || [];
    list.push(memory);
    linkedMemory.set(keyword.id, list);
  }

  for (const node of graph.nodes) {
    const center = clusterCenter.get(node.clusterId) || [0, 0, 0];
    if (node.kind === "core") {
      positions[node.id] = [0, 0, 0];
    } else if (node.kind === "keyword") {
      const anchors = linkedMemory.get(node.id) || [];
      const anchor = anchors.length
        ? anchors[0]
        : null;
      const anchorPos = anchor
        ? positions[anchor.id] || center
        : center;
      positions[node.id] = randomAround(rng, anchorPos, 3.0);
    } else {
      positions[node.id] = randomAround(rng, center, 6.0);
    }
    velocities[node.id] = [0, 0, 0];
  }

  const entries = graph.nodes.filter((node) => node.kind !== "core");
  const byCluster = new Map<string, GraphNode[]>();
  for (const node of entries) {
    const list = byCluster.get(node.clusterId) || [];
    list.push(node);
    byCluster.set(node.clusterId, list);
  }
  const iterations = entries.length > 600 ? 70 : entries.length > 300 ? 90 : 120;
  for (let step = 0; step < iterations; step += 1) {
    // 只在同一簇内计算斥力，簇与簇之间由锚点和弹簧分开。
    for (const clusterNodes of byCluster.values()) {
      for (let i = 0; i < clusterNodes.length; i += 1) {
        const a = clusterNodes[i];
        const pa = positions[a.id];
        for (let j = i + 1; j < clusterNodes.length; j += 1) {
          const b = clusterNodes[j];
          const pb = positions[b.id];
          const delta = sub(pa, pb);
          let dist = length(delta);
          if (dist < 0.001) {
            dist = 0.001;
          }
          const minDist = a.kind === "keyword" || b.kind === "keyword" ? 1.4 : 2.0;
          if (dist < minDist) {
            const push = (minDist - dist) / Math.max(0.2, dist);
            const force = scale(delta, push * 0.012);
            velocities[a.id] = add(velocities[a.id], force);
            velocities[b.id] = sub(velocities[b.id], force);
          }
        }
      }
    }

    // 边弹簧
    for (const link of graph.links) {
      const pa = positions[link.source];
      const pb = positions[link.target];
      if (!pa || !pb) continue;
      const delta = sub(pb, pa);
      let dist = length(delta);
      if (dist < 0.001) dist = 0.001;
      const ideal =
        link.kind === "keyword"
          ? 2.2
          : link.kind === "similarity"
            ? 3.0
            : link.kind === "core"
              ? 7.5
              : 3.4;
      const force = scale(delta, ((dist - ideal) / dist) * (link.weight || 0.5) * 0.0018);
      velocities[link.source] = add(velocities[link.source], force);
      velocities[link.target] = sub(velocities[link.target], force);
    }

    // 簇锚点 + 中心弱吸引
    for (const node of entries) {
      const center = clusterCenter.get(node.clusterId) || [0, 0, 0];
      const p = positions[node.id];
      const clusterPull = scale(sub(center, p), node.kind === "keyword" ? 0.0009 : 0.0017);
      const centerPull = scale(p, -0.00035);
      velocities[node.id] = add(add(velocities[node.id], clusterPull), centerPull);
      const v = scale(velocities[node.id], 0.86);
      velocities[node.id] = v;
      const next = add(p, v);
      // 控制范围，避免飞出视野
      positions[node.id] = [
        Math.max(-34, Math.min(34, next[0])),
        Math.max(-26, Math.min(26, next[1])),
        Math.max(-34, Math.min(34, next[2])),
      ];
    }
  }

  return positions;
}
