import type { MeshEdge, MeshNode, TopologyModel } from "./types";

/**
 * 无依赖的 3D 投影引擎（不用 three.js：这台机器要能离线跑，且 12 节点/13 边的规模
 * 自己写投影更可控）。相机绕 Y 轴自动旋转 + 鼠标拖拽，透视投影，按深度画家算法排序。
 * 颜色全部从 theme.css 的变量读进来，引擎里不写死色值。
 */

interface Vec3 {
  x: number;
  y: number;
  z: number;
}

interface Projected {
  x: number;
  y: number;
  scale: number;
  depth: number;
}

export interface Palette {
  accent: string;
  flow: string;
  warn: string;
  danger: string;
  idle: string;
  ink: string;
  inkDim: string;
  inkFaint: string;
  line: string;
  deep: string;
}

export interface NodeVisual {
  /** 0..1，最近有数据进出就抬高，随时间衰减 */
  activity: number;
  dlq: number;
  ratePerMin: number | null;
  queueDepth: number | null;
  depthDemo: boolean;
}

function parseColor(raw: string): [number, number, number] {
  const s = raw.trim();
  const hex = /^#([0-9a-f]{3,8})$/i.exec(s);
  if (hex) {
    const h = hex[1];
    const n = h.length >= 6 ? h.slice(0, 6) : h.slice(0, 3).split("").map((c) => c + c).join("");
    return [parseInt(n.slice(0, 2), 16), parseInt(n.slice(2, 4), 16), parseInt(n.slice(4, 6), 16)];
  }
  const rgb = /rgba?\(([^)]+)\)/i.exec(s);
  if (rgb) {
    const parts = rgb[1].split(",").map((p) => Number.parseFloat(p.trim()));
    return [parts[0] ?? 0, parts[1] ?? 0, parts[2] ?? 0];
  }
  return [128, 128, 128];
}

export function paletteFromCss(): Palette {
  const cs = getComputedStyle(document.documentElement);
  const read = (name: string) => cs.getPropertyValue(name);
  return {
    accent: read("--bs-accent"),
    flow: read("--bs-flow"),
    warn: read("--bs-warn"),
    danger: read("--bs-danger"),
    idle: read("--bs-idle"),
    ink: read("--bs-ink"),
    inkDim: read("--bs-ink-dim"),
    inkFaint: read("--bs-ink-faint"),
    line: read("--bs-line"),
    deep: read("--bs-deep"),
  };
}

function rgba(color: string, alpha: number): string {
  const [r, g, b] = parseColor(color);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

const FLOOR_Y = -240;
const FOCAL = 820;

export class MeshEngine {
  private yaw = -0.62;
  private pitch = 0.34;
  private dist = 1020;
  private autoRotate = true;
  private dragging = false;
  private lastPointer: { x: number; y: number } | null = null;
  private time = 0;

  private model: TopologyModel | null = null;
  private visuals = new Map<string, NodeVisual>();
  private edgeHeat = new Map<string, number>();
  private particles: { edge: string; t: number; speed: number }[] = [];
  private hovered: string | null = null;
  private focused: string | null = null;

  setModel(model: TopologyModel) {
    this.model = model;
    for (const n of model.nodes) {
      if (!this.visuals.has(n.modeKey)) {
        this.visuals.set(n.modeKey, { activity: 0, dlq: 0, ratePerMin: null, queueDepth: null, depthDemo: false });
      }
    }
    for (const e of model.edges) if (!this.edgeHeat.has(e.id)) this.edgeHeat.set(e.id, 0);
    this.particles = [];
  }

  setAutoRotate(on: boolean) {
    this.autoRotate = on;
  }

  resetView() {
    this.yaw = -0.62;
    this.pitch = 0.34;
    this.dist = 1020;
  }

  setHover(id: string | null) {
    this.hovered = id;
  }

  setFocused(modeKey: string | null) {
    this.focused = modeKey;
  }

  /** 观测到某条边有数据流过：点亮边并撒粒子 */
  pulseEdge(edgeId: string, weight = 1) {
    const prev = this.edgeHeat.get(edgeId) ?? 0;
    this.edgeHeat.set(edgeId, Math.min(1.6, prev + 0.55 * weight));
    const count = Math.min(6, Math.max(1, Math.round(weight)));
    for (let i = 0; i < count; i += 1) {
      this.particles.push({ edge: edgeId, t: -i * 0.08, speed: 0.34 + Math.random() * 0.26 });
    }
  }

  pulseNode(modeKey: string, weight = 1) {
    const v = this.visuals.get(modeKey);
    if (!v) return;
    v.activity = Math.min(1.6, v.activity + 0.6 * weight);
  }

  setNodeReadings(modeKey: string, patch: Partial<NodeVisual>) {
    const v = this.visuals.get(modeKey);
    if (!v) return;
    Object.assign(v, patch);
  }

  pointerDown(x: number, y: number) {
    this.dragging = true;
    this.lastPointer = { x, y };
  }

  pointerMove(x: number, y: number) {
    if (!this.dragging || !this.lastPointer) return;
    this.yaw += (x - this.lastPointer.x) * 0.006;
    this.pitch = Math.max(-0.35, Math.min(0.95, this.pitch + (y - this.lastPointer.y) * 0.004));
    this.lastPointer = { x, y };
  }

  pointerUp() {
    this.dragging = false;
    this.lastPointer = null;
  }

  zoomBy(delta: number) {
    this.dist = Math.max(560, Math.min(1700, this.dist + delta));
  }

  /** 命中测试：屏幕坐标 → 最近的节点 id */
  hitTest(px: number, py: number, w: number, h: number): string | null {
    if (!this.model) return null;
    let best: string | null = null;
    let bestDist = 34;
    for (const n of this.model.nodes) {
      const p = this.project(n, w, h);
      const r = 26 * p.scale;
      const d = Math.hypot(p.x - px, p.y - py);
      if (d < Math.max(bestDist, r)) {
        bestDist = d;
        best = n.id;
      }
    }
    return best;
  }

  private project(p: Vec3, w: number, h: number): Projected {
    const cy = Math.cos(this.yaw);
    const sy = Math.sin(this.yaw);
    const x1 = p.x * cy - p.z * sy;
    const z1 = p.x * sy + p.z * cy;
    const cp = Math.cos(this.pitch);
    const sp = Math.sin(this.pitch);
    const y2 = p.y * cp - z1 * sp;
    const z2 = p.y * sp + z1 * cp;
    const depth = Math.max(90, this.dist - z2);
    const scale = FOCAL / depth;
    return { x: w / 2 + x1 * scale, y: h / 2 + y2 * scale, scale, depth };
  }

  private bezier(a: Projected, b: Projected, bow: number): Projected[] {
    // 控制点：中点沿径向外推 + 抬升，让连线看起来是空间里的弧线而不是平面直线
    const mx = (a.x + b.x) / 2;
    const my = (a.y + b.y) / 2;
    const cx = mx * (1 + 0.16 * bow);
    const cy2 = my - 46 * bow;
    const out: Projected[] = [];
    const steps = 20;
    for (let i = 0; i <= steps; i += 1) {
      const t = i / steps;
      const u = 1 - t;
      out.push({
        x: u * u * a.x + 2 * u * t * cx + t * t * b.x,
        y: u * u * a.y + 2 * u * t * cy2 + t * t * b.y,
        scale: u * a.scale + t * b.scale,
        depth: u * a.depth + t * b.depth,
      });
    }
    return out;
  }

  draw(ctx: CanvasRenderingContext2D, w: number, h: number, dt: number, palette: Palette) {
    this.time += dt;
    if (this.autoRotate && !this.dragging) this.yaw += dt * 0.13;

    for (const [id, v] of this.edgeHeat) {
      const next = Math.max(0, v - dt * 0.42);
      if (next === 0) this.edgeHeat.delete(id);
      else this.edgeHeat.set(id, next);
    }
    for (const v of this.visuals.values()) {
      v.activity = Math.max(0, v.activity - dt * 0.34);
    }

    ctx.clearRect(0, 0, w, h);
    this.drawFloor(ctx, w, h, palette);
    if (!this.model) return;

    const nodes = this.model.nodes
      .map((n) => ({ n, p: this.project(n, w, h) }))
      .sort((a, b) => b.p.depth - a.p.depth);
    const proj = new Map<string, Projected>();
    for (const item of nodes) proj.set(item.n.id, item.p);

    const edges = this.model.edges
      .map((e) => {
        const a = proj.get(this.nodeId(e.from));
        const b = proj.get(this.nodeId(e.to));
        if (!a || !b) return null;
        return { e, curve: this.bezier(a, b, 1), heat: this.edgeHeat.get(e.id) ?? 0 };
      })
      .filter((x): x is { e: MeshEdge; curve: Projected[]; heat: number } => x !== null)
      .sort((a, b) => (b.curve[10]?.depth ?? 0) - (a.curve[10]?.depth ?? 0));

    for (const item of edges) this.drawEdge(ctx, item.e, item.curve, item.heat, palette);
    for (const n of nodes) this.drawNode(ctx, n.n, n.p, palette, w, h);
    this.drawParticles(ctx, edges, palette, dt);
    this.drawSweep(ctx, w, h, palette);
  }

  private nodeId(modeKey: string): string {
    return this.model?.modeToNode[modeKey] ?? "";
  }

  private drawFloor(ctx: CanvasRenderingContext2D, w: number, h: number, palette: Palette) {
    for (let r = 120; r <= 460; r += 85) {
      ctx.beginPath();
      for (let i = 0; i <= 48; i += 1) {
        const a = (i / 48) * Math.PI * 2;
        const p = this.project({ x: Math.cos(a) * r, y: FLOOR_Y, z: Math.sin(a) * r }, w, h);
        if (i === 0) ctx.moveTo(p.x, p.y);
        else ctx.lineTo(p.x, p.y);
      }
      ctx.strokeStyle = rgba(palette.idle, r === 460 ? 0.5 : 0.24);
      ctx.lineWidth = r === 460 ? 1.4 : 1;
      ctx.stroke();
    }
    for (let a = 0; a < 360; a += 30) {
      const rad = (a * Math.PI) / 180;
      const p1 = this.project({ x: Math.cos(rad) * 120, y: FLOOR_Y, z: Math.sin(rad) * 120 }, w, h);
      const p2 = this.project({ x: Math.cos(rad) * 460, y: FLOOR_Y, z: Math.sin(rad) * 460 }, w, h);
      ctx.beginPath();
      ctx.moveTo(p1.x, p1.y);
      ctx.lineTo(p2.x, p2.y);
      ctx.strokeStyle = rgba(palette.idle, 0.18);
      ctx.lineWidth = 1;
      ctx.stroke();
    }
  }

  private drawEdge(ctx: CanvasRenderingContext2D, e: MeshEdge, curve: Projected[], heat: number, palette: Palette) {
    const hot = heat > 0.02;
    const color = hot ? palette.flow : palette.accent;
    ctx.beginPath();
    curve.forEach((p, i) => (i === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y)));
    const alpha = hot ? 0.34 + Math.min(0.5, heat * 0.4) : 0.16;
    ctx.strokeStyle = rgba(color, alpha);
    ctx.lineWidth = hot ? 1.6 + heat * 1.8 : 1.1;
    ctx.setLineDash(hot ? [] : [5, 6]);
    ctx.stroke();
    ctx.setLineDash([]);

    const end = curve[curve.length - 1];
    const before = curve[curve.length - 4] ?? curve[0];
    const ang = Math.atan2(end.y - before.y, end.x - before.x);
    ctx.beginPath();
    ctx.moveTo(end.x, end.y);
    ctx.lineTo(end.x - Math.cos(ang - 0.4) * 9, end.y - Math.sin(ang - 0.4) * 9);
    ctx.lineTo(end.x - Math.cos(ang + 0.4) * 9, end.y - Math.sin(ang + 0.4) * 9);
    ctx.closePath();
    ctx.fillStyle = rgba(color, hot ? 0.85 : 0.4);
    ctx.fill();

    if (e.tag) {
      const mid = curve[10];
      ctx.font = "10px var(--bs-mono), monospace";
      ctx.fillStyle = rgba(palette.inkFaint, 0.9);
      ctx.fillText(edgeTagText(e.tag), mid.x + 6, mid.y - 6);
    }
  }

  private drawNode(
    ctx: CanvasRenderingContext2D,
    n: MeshNode,
    p: Projected,
    palette: Palette,
    w: number,
    h: number,
  ) {
    const v = this.visuals.get(n.modeKey) ?? { activity: 0, dlq: 0, ratePerMin: null, queueDepth: null, depthDemo: false };
    const hot = v.activity > 0.05;
    const base = v.dlq > 0 ? palette.danger : hot ? palette.flow : palette.accent;
    const r = (20 + v.activity * 9) * p.scale;
    const active = this.hovered === n.id || this.focused === n.modeKey;

    const stalk = this.project({ x: n.x, y: FLOOR_Y, z: n.z }, w, h);
    ctx.beginPath();
    ctx.moveTo(p.x, p.y);
    ctx.lineTo(stalk.x, stalk.y);
    ctx.strokeStyle = rgba(base, 0.22);
    ctx.lineWidth = 1;
    ctx.stroke();

    const grad = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, Math.max(6, r * 1.9));
    grad.addColorStop(0, rgba(base, active ? 0.75 : 0.5));
    grad.addColorStop(0.55, rgba(base, 0.16));
    grad.addColorStop(1, rgba(base, 0));
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.arc(p.x, p.y, Math.max(8, r * 1.9), 0, Math.PI * 2);
    ctx.fill();

    ctx.beginPath();
    ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
    ctx.strokeStyle = rgba(base, active ? 0.95 : 0.6);
    ctx.lineWidth = active ? 2 : 1.3;
    ctx.stroke();

    if (hot) {
      const ringR = r + (6 + (1 - Math.min(1, v.activity)) * 14) * p.scale;
      ctx.beginPath();
      ctx.arc(p.x, p.y, ringR, 0, Math.PI * 2);
      ctx.strokeStyle = rgba(base, 0.24);
      ctx.lineWidth = 1;
      ctx.stroke();
    }

    ctx.beginPath();
    ctx.arc(p.x, p.y, Math.max(2, r * 0.34), 0, Math.PI * 2);
    ctx.fillStyle = rgba(base, 0.9);
    ctx.fill();

    if (v.dlq > 0) {
      ctx.beginPath();
      ctx.arc(p.x + r * 0.75, p.y - r * 0.75, 3.4, 0, Math.PI * 2);
      ctx.fillStyle = rgba(palette.danger, 0.95);
      ctx.fill();
    }

    const label = p.scale > 0.62 || active;
    if (label) {
      ctx.font = `600 ${Math.round(12 * Math.min(1.15, p.scale + 0.3))}px var(--bs-sans), sans-serif`;
      ctx.textAlign = "center";
      ctx.fillStyle = rgba(palette.ink, active ? 1 : 0.86);
      ctx.fillText(n.label, p.x, p.y + r + 16);
      ctx.font = `${Math.round(10 * Math.min(1.1, p.scale + 0.25))}px var(--bs-mono), monospace`;
      ctx.fillStyle = rgba(palette.inkFaint, 0.9);
      ctx.fillText(`${n.order} · ${n.modeKey}`, p.x, p.y + r + 30);
      if (v.ratePerMin !== null) {
        ctx.fillStyle = rgba(hot ? palette.flow : palette.inkDim, 0.95);
        ctx.fillText(`${v.ratePerMin.toFixed(1)}/min`, p.x, p.y - r - 10);
      }
      ctx.textAlign = "left";
    }
  }

  private drawParticles(
    ctx: CanvasRenderingContext2D,
    edges: { e: MeshEdge; curve: Projected[]; heat: number }[],
    palette: Palette,
    dt: number,
  ) {
    const byEdge = new Map(edges.map((x) => [x.e.id, x.curve]));
    this.particles = this.particles.filter((pt) => {
      pt.t += pt.speed * dt;
      if (pt.t > 1) return false;
      const curve = byEdge.get(pt.edge);
      if (!curve || pt.t < 0) return true;
      const i = Math.min(curve.length - 1, Math.max(0, Math.round(pt.t * (curve.length - 1))));
      const p = curve[i];
      const glow = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, 7 * p.scale + 3);
      glow.addColorStop(0, rgba(palette.flow, 0.95));
      glow.addColorStop(1, rgba(palette.flow, 0));
      ctx.fillStyle = glow;
      ctx.beginPath();
      ctx.arc(p.x, p.y, 7 * p.scale + 3, 0, Math.PI * 2);
      ctx.fill();
      ctx.beginPath();
      ctx.arc(p.x, p.y, Math.max(1.4, 2.4 * p.scale), 0, Math.PI * 2);
      ctx.fillStyle = rgba(palette.ink, 0.92);
      ctx.fill();
      return true;
    });
  }

  private drawSweep(ctx: CanvasRenderingContext2D, w: number, h: number, palette: Palette) {
    const a = this.time * 0.5;
    const inner = this.project({ x: Math.cos(a) * 120, y: FLOOR_Y, z: Math.sin(a) * 120 }, w, h);
    const outer = this.project({ x: Math.cos(a) * 460, y: FLOOR_Y, z: Math.sin(a) * 460 }, w, h);
    ctx.beginPath();
    ctx.moveTo(inner.x, inner.y);
    ctx.lineTo(outer.x, outer.y);
    ctx.strokeStyle = rgba(palette.accent, 0.4);
    ctx.lineWidth = 1.6;
    ctx.stroke();
  }
}

function edgeTagText(tag: string): string {
  return tag.replace("==", "=").slice(0, 22);
}
