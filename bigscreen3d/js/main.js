/**
 * 主控：单 RAF 循环驱动 模拟引擎 → 3D 场景 → HUD；控制台全部即时生效。
 */
import { World } from "./scene.js";
import { Sim } from "./sim.js";
import { Hud } from "./hud.js";
import { SoundKit } from "./audio.js";

const $ = (id) => document.getElementById(id);

function fatal(msg) {
  const el = $("fatal");
  el.classList.remove("hidden");
  if (msg) el.querySelector("p").textContent = msg;
}

let world;
try {
  world = new World($("stage"));
} catch (err) {
  fatal(`WebGL 初始化失败：${err.message}`);
  throw err;
}

const sound = new SoundKit();
const hud = new Hud((id) => selectNode(id));
const sim = new Sim((ev) => {
  hud.log(ev);
  world.onEvent(ev);
  if (ev.type !== "arrive" && ev.type !== "dlq-arrive" && ev.type !== "reset") sound.play(ev.type);
});

function selectNode(id) {
  hud.openDrawer(id);
  if (world.mode !== "orbit") {
    world.setMode("orbit");
    $("ctl-camera").value = "orbit";
  }
  world.focusNode(id);
}

/* ---------- 预热：开局即有在途案件与队列深度 ---------- */
for (let i = 0; i < 3; i++) sim.inject();
for (let i = 0; i < 150; i++) sim.tick(0.1);
hud.update(sim, "--");

/* ---------- 深链：?focus=a1 直达某办公室近景，?quality=high 指定画质 ---------- */
const qs = new URLSearchParams(location.search);
if (qs.get("quality")) {
  const q = qs.get("quality");
  if (["high", "medium", "low"].includes(q)) {
    world.setQuality(q);
    $("ctl-quality").value = q;
  }
}
if (qs.get("focus")) {
  selectNode(qs.get("focus"));
  world.controls.autoRotate = false;
}
if (qs.get("view")) {
  const v = qs.get("view");
  if (["orbit", "top", "follow", "cine"].includes(v)) {
    world.setMode(v);
    $("ctl-camera").value = v;
  }
}

/* ---------- 控制台 ---------- */
$("btn-play").addEventListener("click", () => {
  sim.running = !sim.running;
  $("btn-play").textContent = sim.running ? "⏸ 暂停" : "▶ 继续";
  $("btn-play").classList.toggle("primary", sim.running);
});
$("btn-inject").addEventListener("click", () => sim.inject());
$("btn-poison").addEventListener("click", () => sim.injectPoison());

$("ctl-speed").addEventListener("input", (e) => {
  sim.speed = Number(e.target.value);
  $("out-speed").textContent = `${sim.speed}×`;
});
$("ctl-spawn").addEventListener("input", (e) => {
  sim.spawnRate = Number(e.target.value);
  $("out-spawn").textContent = `${sim.spawnRate} /分`;
});
$("ctl-bloom").addEventListener("input", (e) => {
  const v = Number(e.target.value);
  world.setBloom(v);
  $("out-bloom").textContent = v.toFixed(1);
});
$("ctl-scenario").addEventListener("change", (e) => { sim.scenarioMode = e.target.value; });
$("ctl-camera").addEventListener("change", (e) => world.setMode(e.target.value));
$("ctl-quality").addEventListener("change", (e) => world.setQuality(e.target.value));
$("ctl-labels").addEventListener("change", (e) => world.setLabels(e.target.checked));
$("ctl-roads").addEventListener("change", (e) => world.setRoads(e.target.checked));
$("ctl-grid").addEventListener("change", (e) => world.setGrid(e.target.checked));

$("btn-reset").addEventListener("click", () => {
  sim.reset();
  for (let i = 0; i < 2; i++) sim.inject();
  hud.update(sim, "--");
});
$("btn-shot").addEventListener("click", () => {
  const a = document.createElement("a");
  a.href = world.screenshot();
  a.download = `bigscreen-${Date.now()}.png`;
  a.click();
});

$("btn-sound").addEventListener("click", () => {
  const on = !sound.enabled;
  sound.setEnabled(on);
  $("btn-sound").setAttribute("aria-pressed", String(on));
  $("btn-sound").textContent = on ? "♪" : "♪̸";
});
$("btn-fullscreen").addEventListener("click", () => {
  if (document.fullscreenElement) document.exitFullscreen();
  else document.documentElement.requestFullscreen().catch(() => {});
});

const panelToggle = (btn, panel) => {
  $(btn).addEventListener("click", () => {
    const el = $(panel);
    if (innerWidth <= 980) el.classList.toggle("open");
    else el.classList.toggle("collapsed");
  });
};
panelToggle("btn-rail-toggle", "rail");
panelToggle("btn-side-toggle", "side");

/* ---------- 拾取：点击选中 / 悬停高亮 ---------- */
let downPos = null;
$("stage").addEventListener("pointerdown", (e) => { downPos = [e.clientX, e.clientY]; });
$("stage").addEventListener("pointerup", (e) => {
  if (!downPos) return;
  const moved = Math.hypot(e.clientX - downPos[0], e.clientY - downPos[1]);
  downPos = null;
  if (moved > 5) return;
  const id = world.pick(e.clientX, e.clientY);
  if (id) selectNode(id);
  else hud.closeDrawer();
});
let hoverLast = 0;
$("stage").addEventListener("pointermove", (e) => {
  const now = performance.now();
  if (now - hoverLast < 70) return;
  hoverLast = now;
  const id = world.pick(e.clientX, e.clientY);
  world.hovered = id;
  $("stage").style.cursor = id ? "pointer" : "";
});

/* ---------- 键盘 ---------- */
window.addEventListener("keydown", (e) => {
  if (e.target.tagName === "INPUT" || e.target.tagName === "SELECT") return;
  if (e.code === "Space") { e.preventDefault(); $("btn-play").click(); }
  else if (e.key === "n" || e.key === "N") sim.inject();
  else if (e.key === "x" || e.key === "X") sim.injectPoison();
  else if (e.key === "m" || e.key === "M") $("btn-sound").click();
  else if (e.key === "f" || e.key === "F") $("btn-fullscreen").click();
  else if (e.key === "Escape") hud.closeDrawer();
});

window.addEventListener("resize", () => world.resize());

/* ---------- 主循环 ---------- */
let last = performance.now();
let fpsAcc = 0, fpsN = 0, fps = 60, hudAcc = 0;
function loop(now) {
  requestAnimationFrame(loop);
  const raw = (now - last) / 1000;
  const dt = Math.min(0.1, raw);
  last = now;
  sim.tick(dt);
  world.update(dt, sim, Math.min(0.25, raw));
  fpsAcc += raw; fpsN++;
  hudAcc += dt;
  if (hudAcc >= 0.2) {
    hudAcc = 0;
    if (fpsAcc > 0) { fps = Math.round(fpsN / fpsAcc); fpsAcc = 0; fpsN = 0; }
    hud.update(sim, fps);
  }
}
requestAnimationFrame(loop);
window.__bigscreenBooted = true;
window.__world = world; // 调试钩子：控制台/自动化可查相机与场景状态
window.__sim = sim;