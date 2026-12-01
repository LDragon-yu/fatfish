import type {
  ActivationResult,
  GraphData,
  GraphNode,
  MemoryStatus,
} from "./graph/types";

export type ApiUser = {
  id: number;
  platform_id: string;
  display_name: string;
  role: string;
  status: string;
  effective_bot_name?: string;
};

export type GraphResponse = GraphData & {
  user_id: number;
  stats: { nodes: number; links: number; keywords: number };
  layout?: Record<string, [number, number, number]>;
};

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.method && init.method !== "GET"
        ? { "X-Raindrops-Admin": "1" }
        : {}),
      ...(init?.headers || {}),
    },
  });
  if (!response.ok) {
    const text = await response.text().catch(() => "");
    throw new Error(text || `HTTP ${response.status}`);
  }
  return (await response.json()) as T;
}

export async function fetchUsers(): Promise<ApiUser[]> {
  const data = await request<{ items: ApiUser[] }>("/api/admin/users");
  return data.items || [];
}

export async function fetchGraph(userId: number): Promise<GraphResponse> {
  return request<GraphResponse>(`/api/admin/users/${userId}/graph`);
}

export async function queryGraph(
  userId: number,
  query: string,
  limit = 36,
): Promise<ActivationResult> {
  return request<ActivationResult>(`/api/admin/users/${userId}/graph/query`, {
    method: "POST",
    body: JSON.stringify({ query, limit }),
  });
}

export async function updateMemoryStatus(
  userId: number,
  node: GraphNode,
  status: MemoryStatus,
): Promise<void> {
  if (!node.id.startsWith("m:")) return;
  const memoryId = node.id.slice(2);
  await request(`/api/admin/users/${userId}/graph/memories/${memoryId}/status`, {
    method: "POST",
    body: JSON.stringify({ status }),
  });
}
