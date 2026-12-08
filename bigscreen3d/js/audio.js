/**
 * 音效：WebAudio 合成，全部绑定可见事件（注入 / 送达 / 闸门 / 回炉 / 死信 / 归档）。
 * 默认开启；顶栏 ♪ 一键静音。浏览器自动播放策略：首次交互时 resume。
 */
export class SoundKit {
  constructor() {
    this.enabled = true;
    this.ctx = null;
    this.master = null;
    this.lastPlay = 0;
    this.budget = 0;
    const resume = () => {
      this.ensure();
      if (this.ctx && this.ctx.state === "suspended") this.ctx.resume();
    };
    window.addEventListener("pointerdown", resume, { once: false });
    window.addEventListener("keydown", resume, { once: false });
  }

  ensure() {
    if (this.ctx) return;
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) { this.enabled = false; return; }
    this.ctx = new AC();
    this.master = this.ctx.createGain();
    this.master.gain.value = 0.16;
    this.master.connect(this.ctx.destination);
  }

  setEnabled(on) {
    this.enabled = on;
    if (on) this.ensure();
  }

  /** 限流：每秒最多 8 声，避免密集投递时成噪声 */
  allow() {
    const now = performance.now();
    if (now - this.lastPlay > 1000) { this.budget = 0; this.lastPlay = now; }
    if (this.budget >= 8) return false;
    this.budget++;
    return true;
  }

  tone(freq, dur, type = "sine", vol = 1, delay = 0, slide = 0) {
    if (!this.enabled || !this.ctx || this.ctx.state !== "running") return;
    const t0 = this.ctx.currentTime + delay;
    const osc = this.ctx.createOscillator();
    const g = this.ctx.createGain();
    osc.type = type;
    osc.frequency.setValueAtTime(freq, t0);
    if (slide) osc.frequency.exponentialRampToValueAtTime(Math.max(30, freq + slide), t0 + dur);
    g.gain.setValueAtTime(0.0001, t0);
    g.gain.exponentialRampToValueAtTime(vol, t0 + 0.012);
    g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
    osc.connect(g).connect(this.master);
    osc.start(t0);
    osc.stop(t0 + dur + 0.05);
  }

  play(kind) {
    if (!this.enabled || !this.allow()) return;
    switch (kind) {
      case "spawn":   this.tone(620, 0.12, "sine", 0.5); this.tone(930, 0.1, "sine", 0.3, 0.06); break;
      case "deliver": this.tone(880, 0.09, "triangle", 0.45); break;
      case "process": this.tone(320, 0.07, "sine", 0.25); break;
      case "gate":    this.tone(523, 0.1, "sine", 0.4); this.tone(784, 0.14, "sine", 0.4, 0.09); break;
      case "warn":    this.tone(440, 0.16, "sawtooth", 0.22, 0, -180); break;
      case "dlq":     this.tone(180, 0.3, "sawtooth", 0.35, 0, -90); this.tone(92, 0.34, "square", 0.2, 0.04); break;
      case "done":    this.tone(523, 0.1, "sine", 0.4); this.tone(659, 0.1, "sine", 0.4, 0.09); this.tone(1046, 0.2, "sine", 0.45, 0.18); break;
      default: break;
    }
  }
}