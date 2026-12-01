export type MemoryType =
  | "episodic"
  | "semantic"
  | "preference"
  | "relationship"
  | "intention"
  | "procedural"
  | "emotion";

export type NodeKind = "memory" | "keyword" | "core";
export type MemoryStatus = "active" | "dormant" | "archived" | "superseded" | "pinned";

export type TypeMeta = {
  label: string;
  short: string;
  color: string;
  description: string;
};

export const TYPE_META: Record<MemoryType, TypeMeta> = {
  episodic: {
    label: "事件记忆",
    short: "事件",
    color: "#6ee7ff",
    description: "发生过的事、时间、地点与经过",
  },
  semantic: {
    label: "事实与知识",
    short: "事实",
    color: "#8af0b0",
    description: "人、地点、世界知识与稳定事实",
  },
  preference: {
    label: "偏好与态度",
    short: "偏好",
    color: "#ffd166",
    description: "喜欢、不喜欢、态度与边界",
  },
  relationship: {
    label: "关系记忆",
    short: "关系",
    color: "#ff8fd1",
    description: "对某人的印象、关系变化与互动",
  },
  intention: {
    label: "目标与约定",
    short: "目标",
    color: "#ffa86b",
    description: "待办、承诺、计划与想做的事",
  },
  procedural: {
    label: "经验与做法",
    short: "经验",
    color: "#b69cff",
    description: "遇到某类事该怎么做、有效的方法",
  },
  emotion: {
    label: "情绪记忆",
    short: "情绪",
    color: "#ff7b7b",
    description: "某次情绪、被安慰/被刺到的感觉",
  },
};

export const TYPE_ORDER: MemoryType[] = [
  "episodic",
  "semantic",
  "preference",
  "relationship",
  "intention",
  "procedural",
  "emotion",
];

export const STATUS_META: Record<MemoryStatus, { label: string; tone: string }> = {
  active: { label: "活跃", tone: "ok" },
  dormant: { label: "沉睡", tone: "dim" },
  archived: { label: "归档", tone: "dim" },
  superseded: { label: "已取代", tone: "dim" },
  pinned: { label: "置顶", tone: "accent" },
};

export type GraphNode = {
  id: string;
  kind: NodeKind;
  type?: MemoryType;
  label: string;
  title?: string;
  content?: string;
  strength: number;
  importance: number;
  confidence: number;
  status: MemoryStatus;
  occurredAt: number;
  createdAt?: number;
  updatedAt?: number;
  clusterId: string;
  keywords: string[];
  source?: string;
  evidence?: string;
  degree?: number;
  versionCount?: number;
};

export type GraphLink = {
  id: string;
  source: string;
  target: string;
  kind: "keyword" | "relation" | "similarity" | "core";
  weight: number;
  label?: string;
};

export type GraphCluster = {
  id: string;
  type: MemoryType;
  label: string;
  color: string;
  position: [number, number, number];
  count: number;
};

export type GraphData = {
  nodes: GraphNode[];
  links: GraphLink[];
  clusters: GraphCluster[];
  core: GraphNode;
};

export type ActivationItem = {
  id: string;
  score: number;
  direct: boolean;
  path: string[];
  reason: string;
  sourceLabel?: string;
};

export type ActivationResult = {
  query: string;
  items: ActivationItem[];
  scores: Record<string, number>;
  directIds: string[];
  linkedIds: string[];
  seeds: string[];
};

export type LayoutMap = Record<string, [number, number, number]>;
