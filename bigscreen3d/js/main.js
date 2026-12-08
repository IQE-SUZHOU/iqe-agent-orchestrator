/**
 * 主控：单 RAF 循环驱动 **数据源** → 3D 场景 → HUD；控制台全部即时生效。
 *
 * 数据源两条，共用同一条 RAF：
 *   live.js —— 本机后端真接口（同源 /api + WS /ws/bigscreen）；连上后它是唯一的 feed
 *   sim.js  —— 演示模拟，只在后端连不上时驱动画面，徽章写「演示模拟」
 * 两者不会同时驱动画面：切到实时层之后 sim 就此停摆，免得真假混在一屏里。
 */
import { World } from "./scene.js";
import { Sim } from "./sim.js";
import { Live } from "./live.js";
import { Hud } from "./hud.js";
import { SoundKit } from "./audio.js";
import { applyStatic, t, watchLangReload } from "./i18n.js";

const $ = (id) => document.getElementById(id);

/* 先把静态文案按当前语言铺一遍，再挂上「语言变了就整页重载」 */
applyStatic();
watchLangReload();

function fatal(msg) {
  const el = $("fatal");
  el.classList.remove("hidden");
  if (msg) el.querySelector("p").textContent = msg;
}

let world;
try {
  world = new World($("stage"));
} catch (err) {
  fatal(t("fatal.webgl", { err: err.message }));
  throw err;
}

const sound = new SoundKit();
const hud = new Hud((id) => selectNode(id));

/** 两条数据源共用同一个出口：HUD 日志 / 场景脉冲 / 音效 */
function onEvent(ev) {
  hud.log(ev);
  world.onEvent(ev);
  if (ev.type !== "arrive" && ev.type !== "dlq-arrive" && ev.type !== "reset") sound.play(ev.type);
}

const sim = new Sim(onEvent);
const liveSrc = new Live(onEvent);
let feed = sim; // 开局先让画面有东西；后端连上后切成实时层，模拟引擎就此停摆

function selectNode(id) {
  // 抽屉不能只靠动画帧喂：标签页被遮挡／演示机停在别的应用上时 rAF 会停摆，
  // 这一句保证「点开的抽屉」读的是当前数据源，而不是停在模拟引擎那一份旧账本
  hud.update(feed, $("tm-fps").textContent || "--");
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
hud.setSource({ source: "sim", badge: t("src.sim"), note: "", realCounts: false, detail: t("src.simDetail") });

/* ---------- 数据源切换：连上就换 feed；断了就保留最后一次真值并标出「多久前」 ---------- */
liveSrc.onSource = (state) => {
  if (state.source === "live" || state.source === "mirror") {
    if (feed !== liveSrc) {
      feed = liveSrc;
      liveSrc.reset(); // 发 reset：把模拟引擎留下的假驿使从场景里清干净
    }
  }
  const displayed = feed === liveSrc
    ? state
    : {
        ...state,
        source: "sim",
        realCounts: false,
        badge: t(state.source === "connecting" ? "src.simConnecting" : "src.simOffline"),
      };
  hud.setSource(displayed);
  lockLiveOnlyControls();
};
liveSrc.start();

/** 实时层不造案件：注入 / 毒消息 / 注入率 / 场景选择 一律灰掉，并说明去哪儿做真注入 */
const LIVE_ONLY_LOCKED = ["btn-inject", "btn-poison", "ctl-spawn", "ctl-scenario"];
function lockLiveOnlyControls() {
  const live = feed === liveSrc;
  for (const id of LIVE_ONLY_LOCKED) {
    const el = $(id);
    if (!el) continue;
    el.disabled = live;
    el.title = live ? t("dock.lockTitleLive") : "";
  }
  $("out-spawn").textContent = live ? t("dock.noInject") : t("dock.perMin", { n: sim.spawnRate });
  $("btn-reset").title = t(live ? "dock.resetTitleLive" : "dock.resetTitleSim");
  $("btn-play").title = t(live ? "dock.pauseTitleLive" : "dock.pauseTitleSim");
}
lockLiveOnlyControls();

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
  feed.running = !feed.running;
  $("btn-play").textContent = t(feed.running ? "dock.pause" : "dock.resume");
  $("btn-play").classList.toggle("primary", feed.running);
});
$("btn-inject").addEventListener("click", () => (feed === liveSrc ? liveSrc.inject() : sim.inject()));
$("btn-poison").addEventListener("click", () => (feed === liveSrc ? liveSrc.injectPoison() : sim.injectPoison()));

$("ctl-speed").addEventListener("input", (e) => {
  // 速度滑块作用在当前 feed 上：实时模式下只改驿使动画速度，不改数据节奏
  feed.speed = Number(e.target.value);
  sim.speed = feed.speed;
  $("out-speed").textContent = feed === liveSrc ? t("dock.speedAnimOnly", { x: feed.speed }) : `${feed.speed}×`;
});
$("ctl-spawn").addEventListener("input", (e) => {
  sim.spawnRate = Number(e.target.value);
  $("out-spawn").textContent = feed === liveSrc ? t("dock.noInject") : t("dock.perMin", { n: sim.spawnRate });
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
  if (feed === liveSrc) {
    liveSrc.reset();
    hud.update(liveSrc, "--");
    return;
  }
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
  else if (e.key === "n" || e.key === "N") (feed === liveSrc ? liveSrc.inject() : sim.inject());
  else if (e.key === "x" || e.key === "X") (feed === liveSrc ? liveSrc.injectPoison() : sim.injectPoison());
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
  feed.tick(dt);
  world.update(dt, feed, Math.min(0.25, raw));
  fpsAcc += raw; fpsN++;
  hudAcc += dt;
  if (hudAcc >= 0.2) {
    hudAcc = 0;
    if (fpsAcc > 0) { fps = Math.round(fpsN / fpsAcc); fpsAcc = 0; fpsN = 0; }
    hud.update(feed, fps);
  }
}
requestAnimationFrame(loop);
window.__bigscreenBooted = true;
window.__world = world; // 调试钩子：控制台/自动化可查相机与场景状态
window.__sim = sim;
window.__live = liveSrc;      // 调试钩子：数据源状态、totals、拓扑差异都在这儿看
window.__feed = () => feed;   // 当前驱动画面的到底是实时层还是模拟引擎