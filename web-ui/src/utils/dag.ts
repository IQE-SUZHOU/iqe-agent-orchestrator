import { NODE_W, type FlowEdge, type FlowNode } from "../data/workflow";

/** DAG 分析：环检测（Tarjan 强连通分量）、可达性、分层自动布局。纯函数，不碰 DOM。 */

export interface FlowIssue {
  level: "error" | "warn";
  /** 关联节点（点击问题可定位） */
  nodeId?: string;
  text: string;
}

function adjacency(ids: string[], edges: FlowEdge[]): Map<string, string[]> {
  const map = new Map<string, string[]>();
  for (const id of ids) map.set(id, []);
  for (const e of edges) {
    const list = map.get(e.from);
    if (list && map.has(e.to)) list.push(e.to);
  }
  return map;
}

/**
 * 返回处在环上的节点（含自环）。
 * 用 Tarjan 求强连通分量：分量内节点数 > 1，或单节点带自环，即为环的一部分。
 */
export function cycleNodes(ids: string[], edges: FlowEdge[]): string[] {
  const adj = adjacency(ids, edges);
  const index = new Map<string, number>();
  const low = new Map<string, number>();
  const onStack = new Set<string>();
  const stack: string[] = [];
  const inCycle = new Set<string>();
  let counter = 0;

  const strongConnect = (v: string) => {
    index.set(v, counter);
    low.set(v, counter);
    counter += 1;
    stack.push(v);
    onStack.add(v);

    for (const w of adj.get(v) ?? []) {
      if (!index.has(w)) {
        strongConnect(w);
        low.set(v, Math.min(low.get(v) ?? 0, low.get(w) ?? 0));
      } else if (onStack.has(w)) {
        low.set(v, Math.min(low.get(v) ?? 0, index.get(w) ?? 0));
      }
    }

    if (low.get(v) === index.get(v)) {
      const comp: string[] = [];
      let w = "";
      do {
        w = stack.pop() ?? "";
        onStack.delete(w);
        if (w) comp.push(w);
      } while (w && w !== v);
      const selfLoop = comp.length === 1 && (adj.get(comp[0]) ?? []).includes(comp[0]);
      if (comp.length > 1 || selfLoop) for (const n of comp) inCycle.add(n);
    }
  };

  for (const id of ids) if (!index.has(id)) strongConnect(id);
  return ids.filter((id) => inCycle.has(id));
}

/** 从起点集合 BFS 能走到的节点（含起点）。 */
export function reachable(roots: string[], edges: FlowEdge[]): Set<string> {
  const next = new Map<string, string[]>();
  for (const e of edges) {
    const list = next.get(e.from);
    if (list) list.push(e.to);
    else next.set(e.from, [e.to]);
  }
  const seen = new Set<string>();
  const queue = [...roots];
  while (queue.length) {
    const id = queue.shift() as string;
    if (seen.has(id)) continue;
    seen.add(id);
    for (const to of next.get(id) ?? []) if (!seen.has(to)) queue.push(to);
  }
  return seen;
}

/** 拓扑序（Kahn）；有环时返回 null。 */
export function topoOrder(ids: string[], edges: FlowEdge[]): string[] | null {
  const indeg = new Map<string, number>(ids.map((id) => [id, 0]));
  const next = new Map<string, string[]>();
  for (const e of edges) {
    if (!indeg.has(e.from) || !indeg.has(e.to)) continue;
    indeg.set(e.to, (indeg.get(e.to) ?? 0) + 1);
    const list = next.get(e.from);
    if (list) list.push(e.to);
    else next.set(e.from, [e.to]);
  }
  const queue = ids.filter((id) => (indeg.get(id) ?? 0) === 0);
  const order: string[] = [];
  while (queue.length) {
    const id = queue.shift() as string;
    order.push(id);
    for (const to of next.get(id) ?? []) {
      const left = (indeg.get(to) ?? 0) - 1;
      indeg.set(to, left);
      if (left === 0) queue.push(to);
    }
  }
  return order.length === ids.length ? order : null;
}

/**
 * 分层自动布局：层号 = 最长路径长度（同层纵向排开）。
 * 有环时原样返回空对象，交给调用方提示先解环。
 */
export function layeredLayout(
  nodes: FlowNode[],
  edges: FlowEdge[],
  heights: Record<string, number>,
): Record<string, { x: number; y: number }> {
  const ids = nodes.map((n) => n.id);
  const order = topoOrder(ids, edges);
  if (!order) return {};

  const layer = new Map<string, number>(ids.map((id) => [id, 0]));
  for (const id of order) {
    for (const e of edges) {
      if (e.from !== id) continue;
      layer.set(e.to, Math.max(layer.get(e.to) ?? 0, (layer.get(id) ?? 0) + 1));
    }
  }

  const columns = new Map<number, string[]>();
  for (const id of ids) {
    const l = layer.get(id) ?? 0;
    const list = columns.get(l);
    if (list) list.push(id);
    else columns.set(l, [id]);
  }

  const pos: Record<string, { x: number; y: number }> = {};
  for (const [l, column] of [...columns.entries()].sort((a, b) => a[0] - b[0])) {
    let y = 48;
    for (const id of column) {
      pos[id] = { x: 48 + l * (NODE_W + 72), y };
      y += (heights[id] ?? 112) + 28;
    }
  }
  return pos;
}
