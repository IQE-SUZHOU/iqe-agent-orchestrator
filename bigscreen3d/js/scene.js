/**
 * 3D 场景：12 座科幻办公室 + 门口一收一发两个快递收发室 + 马路干道 + 快递员投递。
 * Three.js r160：泛光后期、静态阴影、雾、星野、浮尘；几何/材质全复用，单 RAF 驱动。
 */
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { EffectComposer } from "three/addons/postprocessing/EffectComposer.js";
import { RenderPass } from "three/addons/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/addons/postprocessing/UnrealBloomPass.js";
import { OutputPass } from "three/addons/postprocessing/OutputPass.js";
import {
  NODES, BY_ID, EDGES, PATHS, worldPos, ports, DLQ_POS, SCENARIOS, samplePath,
} from "./data.js";
import { t } from "./i18n.js";

const C = {
  cyan: 0x37e6ff, amber: 0xffb347, magenta: 0xff4fd8,
  green: 0x7dff5e, red: 0xff3b5c, violet: 0x8f7bff,
};
const STATUS_COLOR = { idle: C.cyan, processing: C.green, blocked: C.amber, error: C.red };

/* ---------- canvas 贴图工具 ---------- */
function canvasTex(w, h, draw) {
  const cv = document.createElement("canvas");
  cv.width = w; cv.height = h;
  draw(cv.getContext("2d"), w, h);
  const tex = new THREE.CanvasTexture(cv);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 8;
  return tex;
}

function windowTexture(seed) {
  return canvasTex(512, 1024, (g, w, h) => {
    g.fillStyle = "#0a1424"; g.fillRect(0, 0, w, h);
    let s = seed;
    const rnd = () => (s = (s * 16807) % 2147483647) / 2147483647;
    // 楼层横梁 + 竖向窗棂，窗格有亮/暗/暖三种状态；高分辨率保证近景锐利
    for (let r = 0; r < 26; r++) {
      const floorDark = rnd() < 0.16;
      g.fillStyle = "#060d1a"; g.fillRect(0, 12 + r * 38.8, w, 6);
      g.fillStyle = "rgba(70,110,160,0.35)"; g.fillRect(0, 18 + r * 38.8, w, 2);
      for (let c = 0; c < 10; c++) {
        const v = rnd();
        g.fillStyle = floorDark || v < 0.46 ? "#0d1b30"
          : v < 0.78 ? "rgba(90,215,255,0.9)"
          : v < 0.92 ? "rgba(255,196,120,0.92)" : "rgba(230,240,255,0.85)";
        g.fillRect(14 + c * 49.2, 20 + r * 38.8, 34, 24);
        // 窗框 + 中梃 + 玻璃反光斜纹
        g.strokeStyle = "rgba(30,52,84,0.9)"; g.lineWidth = 2;
        g.strokeRect(14 + c * 49.2, 20 + r * 38.8, 34, 24);
        g.fillStyle = "rgba(4,8,16,0.55)"; g.fillRect(29 + c * 49.2, 20 + r * 38.8, 3, 24);
        if (v >= 0.46 && !floorDark) {
          g.fillStyle = "rgba(255,255,255,0.16)";
          g.beginPath();
          g.moveTo(16 + c * 49.2, 44 + r * 38.8);
          g.lineTo(30 + c * 49.2, 20 + r * 38.8);
          g.lineTo(38 + c * 49.2, 20 + r * 38.8);
          g.lineTo(24 + c * 49.2, 44 + r * 38.8);
          g.fill();
        }
      }
    }
  });
}

/** 瓦楞纸箱：胶带 + 场景色面单，队列堆叠一眼就是快递 */
function cardboardTexture(labelColor) {
  return canvasTex(256, 256, (g) => {
    g.fillStyle = "#b98d5f"; g.fillRect(0, 0, 256, 256);
    // 瓦楞纸纹理：细密横纹 + 轻微色斑
    g.strokeStyle = "rgba(90,60,30,0.4)"; g.lineWidth = 2;
    for (let i = 0; i < 14; i++) { g.beginPath(); g.moveTo(0, 18 + i * 18); g.lineTo(256, 20 + i * 18); g.stroke(); }
    g.fillStyle = "rgba(140,95,55,0.25)";
    for (let i = 0; i < 10; i++) g.fillRect((i * 53) % 230, (i * 97) % 230, 26, 14);
    g.fillStyle = "#8a6238"; g.fillRect(0, 120, 256, 7); // 封箱缝
    g.fillStyle = "rgba(226,210,170,0.92)"; g.fillRect(104, 0, 48, 256); // 胶带
    g.fillStyle = "rgba(160,140,100,0.5)"; g.fillRect(104, 0, 4, 256); g.fillRect(148, 0, 4, 256);
    g.fillStyle = labelColor; g.fillRect(158, 158, 84, 84); // 面单
    g.fillStyle = "rgba(255,255,255,0.92)";
    for (let i = 0; i < 5; i++) g.fillRect(166, 170 + i * 13, 66 - (i % 3) * 16, 5);
    g.fillStyle = "rgba(20,20,20,0.85)"; // 条码
    for (let i = 0; i < 12; i++) g.fillRect(166 + i * 5.6, 226, i % 3 ? 2 : 4, 12);
  });
}

/** 门店雨棚条纹 */
function awningTexture(color) {
  return canvasTex(256, 128, (g) => {
    for (let i = 0; i < 8; i++) {
      g.fillStyle = i % 2 ? "#e8eef5" : color;
      g.fillRect(i * 32, 0, 32, 128);
    }
    // 布纹 + 下摆阴影
    g.fillStyle = "rgba(0,0,0,0.06)";
    for (let i = 0; i < 32; i++) g.fillRect(0, i * 4, 256, 1);
    g.fillStyle = "rgba(0,0,0,0.22)"; g.fillRect(0, 104, 256, 24);
  });
}

/** 收发室临街门面：灯箱大字招 + 玻璃门 + 橱窗货架 + 卷帘 + 踢脚瓷砖，高清贴图 */
function storefrontTexture(glyph, sub, color) {
  return canvasTex(1024, 896, (g) => {
    g.fillStyle = "#101d33"; g.fillRect(0, 0, 1024, 896);
    // 墙板拼缝
    g.strokeStyle = "rgba(60,90,130,0.5)"; g.lineWidth = 3;
    for (let i = 1; i < 4; i++) { g.beginPath(); g.moveTo(i * 256, 0); g.lineTo(i * 256, 896); g.stroke(); }
    // 踢脚瓷砖
    g.fillStyle = "#0a1322"; g.fillRect(0, 830, 1024, 66);
    g.strokeStyle = "rgba(80,120,170,0.4)"; g.lineWidth = 2;
    for (let i = 0; i < 16; i++) { g.beginPath(); g.moveTo(i * 64, 830); g.lineTo(i * 64, 896); g.stroke(); }
    // 左侧灯箱大字招（内透发光 + 边框）
    g.fillStyle = "rgba(6,12,24,0.92)"; g.fillRect(36, 80, 280, 740);
    g.strokeStyle = color; g.lineWidth = 10; g.strokeRect(36, 80, 280, 740);
    g.strokeStyle = "rgba(255,255,255,0.18)"; g.lineWidth = 3; g.strokeRect(52, 96, 248, 708);
    g.fillStyle = color; g.textAlign = "center";
    g.font = "bold 250px 'Noto Sans CJK SC', sans-serif"; g.fillText(glyph, 176, 420);
    g.font = "bold 84px 'JetBrains Mono', monospace"; g.fillText(sub, 176, 580);
    g.font = "34px 'Noto Sans CJK SC', sans-serif"; g.fillStyle = "rgba(217,236,255,0.8)";
    g.fillText(t("scene.kiosk"), 176, 700);
    // 卷帘（顶部）
    g.fillStyle = "#22344f"; g.fillRect(360, 80, 320, 132);
    g.strokeStyle = "rgba(10,18,32,0.8)"; g.lineWidth = 3;
    for (let i = 0; i < 6; i++) { g.beginPath(); g.moveTo(360, 96 + i * 22); g.lineTo(680, 96 + i * 22); g.stroke(); }
    // 玻璃门：暖光内透 + 斜向反光 + 门框 + 拉手 + 推字
    const door = g.createLinearGradient(360, 220, 680, 830);
    door.addColorStop(0, "rgba(255,214,150,0.55)"); door.addColorStop(1, "rgba(120,180,230,0.35)");
    g.fillStyle = door; g.fillRect(372, 224, 296, 606);
    g.fillStyle = "rgba(255,255,255,0.14)";
    g.beginPath(); g.moveTo(400, 830); g.lineTo(560, 224); g.lineTo(620, 224); g.lineTo(460, 830); g.fill();
    g.strokeStyle = "#3a5a86"; g.lineWidth = 14; g.strokeRect(372, 224, 296, 606);
    g.fillStyle = "#d9ecff"; g.fillRect(632, 490, 14, 92); // 拉手
    g.fillStyle = "rgba(255,255,255,0.8)"; g.font = "52px 'Noto Sans CJK SC', sans-serif";
    g.fillText(t("scene.push"), 500, 540);
    // 营业时间牌
    g.fillStyle = "rgba(8,14,26,0.9)"; g.fillRect(392, 660, 180, 70);
    g.strokeStyle = "rgba(140,180,220,0.6)"; g.lineWidth = 3; g.strokeRect(392, 660, 180, 70);
    g.fillStyle = "#cfe6ff"; g.font = "30px 'Noto Sans CJK SC', sans-serif";
    g.fillText(t("scene.hours"), 482, 706);
    // 右侧橱窗：货架 + 包裹剪影 + 玻璃反光
    g.fillStyle = "rgba(90,160,220,0.3)"; g.fillRect(732, 224, 256, 400);
    g.fillStyle = "rgba(8,14,26,0.85)";
    for (let r = 0; r < 3; r++) {
      g.fillRect(744, 320 + r * 104, 232, 10);
      for (let b = 0; b < 3; b++) g.fillRect(756 + b * 76, 264 + r * 104, 52, 52);
    }
    g.fillStyle = "rgba(255,255,255,0.12)";
    g.beginPath(); g.moveTo(760, 624); g.lineTo(880, 224); g.lineTo(930, 224); g.lineTo(810, 624); g.fill();
    g.strokeStyle = "#3a5a86"; g.lineWidth = 12; g.strokeRect(732, 224, 256, 400);
    // 橱窗下墙裙海报
    g.fillStyle = "rgba(16,29,51,0.95)"; g.fillRect(732, 648, 256, 182);
    g.strokeStyle = color; g.lineWidth = 4; g.strokeRect(748, 664, 224, 150);
    g.fillStyle = color; g.font = "bold 44px 'Noto Sans CJK SC', sans-serif";
    g.fillText(t("scene.motto"), 860, 730);
    g.fillStyle = "rgba(217,236,255,0.7)"; g.font = "26px 'JetBrains Mono', monospace";
    g.fillText("CI EXPRESS", 860, 782);
    // 门牌灯
    g.fillStyle = color; g.beginPath(); g.arc(520, 44, 14, 0, 7); g.fill();
  });
}

/** 收发室侧墙海报：快递品牌 + 包裹图标 */
function posterTexture(color) {
  return canvasTex(256, 384, (g) => {
    g.fillStyle = "#0c1729"; g.fillRect(0, 0, 256, 384);
    g.strokeStyle = color; g.lineWidth = 8; g.strokeRect(10, 10, 236, 364);
    // 包裹图标
    g.fillStyle = "#b98d5f"; g.fillRect(78, 60, 100, 84);
    g.fillStyle = "rgba(226,210,170,0.92)"; g.fillRect(118, 60, 20, 84);
    g.strokeStyle = "rgba(90,60,30,0.6)"; g.lineWidth = 3; g.strokeRect(78, 60, 100, 84);
    g.fillStyle = color; g.textAlign = "center";
    g.font = "bold 56px 'Noto Sans CJK SC', sans-serif";
    g.fillText(t("scene.station"), 128, 226);
    g.font = "bold 30px 'JetBrains Mono', monospace";
    g.fillText("CI EXPRESS", 128, 280);
    g.fillStyle = "rgba(217,236,255,0.75)"; g.font = "26px 'Noto Sans CJK SC', sans-serif";
    g.fillText(t("scene.stationSub"), 128, 336);
  });
}

/** 地面排队区标线 */
function queueFloorTexture(color) {
  return canvasTex(256, 192, (g) => {
    g.strokeStyle = color; g.lineWidth = 6; g.setLineDash([20, 12]);
    g.strokeRect(10, 10, 236, 172);
    g.setLineDash([]);
    g.fillStyle = color; g.textAlign = "center";
    g.font = "bold 40px 'Noto Sans CJK SC', sans-serif";
    g.fillText(t("scene.queueArea"), 128, 108);
  });
}

function officeSignTexture(n) {
  return canvasTex(1024, 296, (g) => {
    g.fillStyle = "rgba(6,14,28,0.78)";
    g.beginPath(); g.roundRect(8, 8, 1008, 280, 24); g.fill();
    g.strokeStyle = "rgba(84,200,255,0.65)"; g.lineWidth = 5; g.stroke();
    g.fillStyle = "#8f7bff"; g.font = "bold 116px 'JetBrains Mono', monospace";
    g.fillText(n.order, 52, 192);
    g.fillStyle = "#eaf7ff"; g.font = "bold 92px 'Noto Sans CJK SC', sans-serif";
    g.fillText(n.label, 260, 144);
    g.fillStyle = "#6fd7ff"; g.font = "52px 'JetBrains Mono', monospace";
    g.fillText(`${n.agent}.${n.mode}`, 264, 232);
  });
}

function kioskSignTexture(text, color) {
  return canvasTex(1024, 352, (g) => {
    g.fillStyle = "rgba(6,14,28,0.82)";
    g.beginPath(); g.roundRect(8, 8, 1008, 336, 28); g.fill();
    g.strokeStyle = color; g.lineWidth = 10; g.stroke();
    g.fillStyle = color; g.font = "bold 168px 'Noto Sans CJK SC', sans-serif";
    g.textAlign = "center"; g.fillText(text, 512, 236);
  });
}

/** 队列实时件数徽章：数字变化才重绘贴图 */
function makeCountBadge() {
  const cv = document.createElement("canvas");
  cv.width = 256; cv.height = 256;
  const g = cv.getContext("2d");
  const tex = new THREE.CanvasTexture(cv);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 8;
  const sprite = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, transparent: true, depthWrite: false }));
  const set = (n, color) => {
    g.clearRect(0, 0, 256, 256);
    g.fillStyle = "rgba(5,12,24,0.88)";
    g.beginPath(); g.roundRect(12, 12, 232, 232, 34); g.fill();
    g.strokeStyle = color; g.lineWidth = 9; g.stroke();
    g.fillStyle = color; g.textAlign = "center";
    g.font = "bold 128px 'JetBrains Mono', monospace";
    g.fillText(String(n), 128, 162);
    g.font = "40px 'Noto Sans CJK SC', sans-serif";
    g.fillText(t("scene.pcs"), 128, 222);
    tex.needsUpdate = true;
  };
  set(0, "#37e6ff");
  return { sprite, set };
}

export class World {
  constructor(canvas) {
    this.canvas = canvas;
    this.time = 0;
    this.mode = "orbit";
    this.camTween = null;
    this.followId = null;

    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true, preserveDrawingBuffer: true });
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.05;
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    this.renderer.shadowMap.autoUpdate = false; // 建筑静态，阴影只烘一次

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x04070f);
    this.scene.fog = new THREE.FogExp2(0x04070f, 0.0026);

    this.camera = new THREE.PerspectiveCamera(50, 1, 0.1, 600);
    this.camera.position.set(-2, 30, 54);

    this.controls = new OrbitControls(this.camera, canvas);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.06;
    this.controls.maxPolarAngle = Math.PI * 0.47;
    this.controls.minDistance = 8;
    this.controls.maxDistance = 220;
    this.controls.target.set(0, 2, 0);
    this.controls.autoRotate = true;
    this.controls.autoRotateSpeed = 0.28;
    this.controls.addEventListener("start", () => { this.camTween = null; });

    this.buildLights();
    this.buildGround();
    this.buildSky();
    this.buildRoads();
    this.buildOffices();
    this.buildDlq();
    this.buildCourierPool();
    this.buildPulsePool();

    this.composer = new EffectComposer(this.renderer);
    this.composer.addPass(new RenderPass(this.scene, this.camera));
    // 泛光只提亮真正的高光（阈值 0.72），不再把小物件晕成光斑
    this.bloom = new UnrealBloomPass(new THREE.Vector2(innerWidth, innerHeight), 0.35, 0.3, 0.72);
    this.composer.addPass(this.bloom);
    this.composer.addPass(new OutputPass());

    this.raycaster = new THREE.Raycaster();
    this.pointer = new THREE.Vector2();
    this.hovered = null;
    this.setQuality("medium");
    this.renderer.shadowMap.needsUpdate = true;
  }

  /* ---------- 灯光 ---------- */
  buildLights() {
    this.scene.add(new THREE.AmbientLight(0x223a5c, 0.55));
    const hemi = new THREE.HemisphereLight(0x3a6a9f, 0x0a0f1c, 0.5);
    this.scene.add(hemi);
    const key = new THREE.DirectionalLight(0xbfe6ff, 1.35);
    key.position.set(-48, 78, 42);
    key.castShadow = true;
    key.shadow.mapSize.set(2048, 2048);
    Object.assign(key.shadow.camera, { left: -75, right: 75, top: 55, bottom: -55, near: 10, far: 220 });
    key.shadow.bias = -0.0015;
    this.scene.add(key);
    const rim = new THREE.PointLight(C.magenta, 220, 160, 1.8);
    rim.position.set(52, 26, -46);
    this.scene.add(rim);
    const fill = new THREE.PointLight(C.amber, 150, 150, 1.8);
    fill.position.set(-56, 18, 44);
    this.scene.add(fill);
  }

  /* ---------- 地面 / 地网 ---------- */
  buildGround() {
    const ground = new THREE.Mesh(
      new THREE.PlaneGeometry(280, 170),
      new THREE.MeshStandardMaterial({ color: 0x050a14, metalness: 0.82, roughness: 0.42 })
    );
    ground.rotation.x = -Math.PI / 2;
    ground.receiveShadow = true;
    this.scene.add(ground);
    this.grid = new THREE.GridHelper(280, 70, 0x1c4468, 0x0c2036);
    this.grid.position.y = 0.02;
    this.grid.material.transparent = true;
    this.grid.material.opacity = 0.32;
    this.scene.add(this.grid);
  }

  /* ---------- 星野 / 浮尘 ---------- */
  buildSky() {
    const starPos = new Float32Array(1400 * 3);
    for (let i = 0; i < 1400; i++) {
      const r = 200 + Math.random() * 160;
      const th = Math.random() * Math.PI * 2;
      const ph = Math.random() * Math.PI * 0.46;
      starPos[i * 3] = r * Math.sin(ph) * Math.cos(th);
      starPos[i * 3 + 1] = r * Math.cos(ph) + 6;
      starPos[i * 3 + 2] = r * Math.sin(ph) * Math.sin(th);
    }
    const starGeo = new THREE.BufferGeometry();
    starGeo.setAttribute("position", new THREE.BufferAttribute(starPos, 3));
    this.stars = new THREE.Points(starGeo, new THREE.PointsMaterial({
      color: 0x9fd8ff, size: 0.9, transparent: true, opacity: 0.75, sizeAttenuation: true, fog: false,
    }));
    this.scene.add(this.stars);

    const dustPos = new Float32Array(260 * 3);
    for (let i = 0; i < 260; i++) {
      dustPos[i * 3] = (Math.random() - 0.5) * 130;
      dustPos[i * 3 + 1] = Math.random() * 16 + 0.5;
      dustPos[i * 3 + 2] = (Math.random() - 0.5) * 80;
    }
    const dustGeo = new THREE.BufferGeometry();
    dustGeo.setAttribute("position", new THREE.BufferAttribute(dustPos, 3));
    this.dust = new THREE.Points(dustGeo, new THREE.PointsMaterial({
      color: 0x57c8ff, size: 0.22, transparent: true, opacity: 0.5,
      blending: THREE.AdditiveBlending, depthWrite: false,
    }));
    this.scene.add(this.dust);
  }

  /* ---------- 马路 ---------- */
  buildRoads() {
    this.roads = new THREE.Group();
    const asphalt = new THREE.MeshStandardMaterial({ color: 0x0b1526, metalness: 0.25, roughness: 0.85 });
    const curbMat = new THREE.MeshStandardMaterial({ color: 0x1d3450, metalness: 0.3, roughness: 0.8 });
    const dashMat = new THREE.MeshBasicMaterial({ color: C.cyan, transparent: true, opacity: 0.42 });
    const unit = new THREE.BoxGeometry(1, 1, 1);
    const dashGeo = new THREE.BoxGeometry(0.14, 0.07, 0.95);
    for (const e of EDGES) {
      const path = PATHS[e.id];
      if (e.rework) {
        // 回炉高架：琥珀发光滑索
        const curve = new THREE.CatmullRomCurve3(path.pts.map((p) => new THREE.Vector3(p.x, p.y, p.z)));
        const tube = new THREE.Mesh(
          new THREE.TubeGeometry(curve, 40, 0.085, 6, false),
          new THREE.MeshBasicMaterial({ color: C.amber, transparent: true, opacity: 0.6 })
        );
        this.roads.add(tube);
        continue;
      }
      for (let i = 1; i < path.pts.length; i++) {
        const a = path.pts[i - 1], b = path.pts[i];
        const dx = b.x - a.x, dz = b.z - a.z;
        const len = Math.hypot(dx, dz);
        if (len < 0.01) continue;
        const seg = new THREE.Mesh(unit, asphalt);
        seg.scale.set(2.5, 0.07, len + 2.5);
        seg.position.set((a.x + b.x) / 2, 0.035, (a.z + b.z) / 2);
        seg.rotation.y = Math.atan2(dx, dz);
        seg.receiveShadow = true;
        this.roads.add(seg);
        // 路缘石：两条浅色边带，马路更有实体感
        const px = (dz / len) * 1.32, pz = (-dx / len) * 1.32;
        for (const sgn of [1, -1]) {
          const curb = new THREE.Mesh(unit, curbMat);
          curb.scale.set(0.16, 0.1, len + 2.5);
          curb.position.set((a.x + b.x) / 2 + px * sgn, 0.05, (a.z + b.z) / 2 + pz * sgn);
          curb.rotation.y = Math.atan2(dx, dz);
          this.roads.add(curb);
        }
        const nDash = Math.floor(len / 2.4);
        for (let d = 1; d <= nDash; d++) {
          const t = d / (nDash + 1);
          const dash = new THREE.Mesh(dashGeo, dashMat);
          dash.position.set(a.x + dx * t, 0.08, a.z + dz * t);
          dash.rotation.y = Math.atan2(dx, dz);
          this.roads.add(dash);
        }
      }
    }
    this.scene.add(this.roads);
  }

  /* ---------- 12 座办公室 ---------- */
  buildOffices() {
    this.offices = new Map();
    this.hitboxes = [];
    const winTex = [windowTexture(1234), windowTexture(9876), windowTexture(5555)];
    const platGeo = new THREE.BoxGeometry(10.6, 0.5, 9.6);
    const skirtGeo = new THREE.BoxGeometry(10.9, 0.12, 9.9);
    const platMat = new THREE.MeshStandardMaterial({ color: 0x0a1424, metalness: 0.7, roughness: 0.4 });
    const podiumGeo = new THREE.BoxGeometry(8.8, 1.8, 7.8);
    const podiumMat = new THREE.MeshStandardMaterial({ color: 0x16233a, metalness: 0.35, roughness: 0.8 });
    const cornerMat = new THREE.MeshStandardMaterial({ color: 0x06121f, emissive: C.cyan, emissiveIntensity: 0.6 });
    const cornerGeo = new THREE.BoxGeometry(0.12, 1, 0.12);
    const railMat = new THREE.MeshStandardMaterial({ color: 0x2a4a6f, metalness: 0.7, roughness: 0.4 });
    const acGeo = new THREE.BoxGeometry(1.1, 0.6, 0.8);
    const kioskGeo = new THREE.BoxGeometry(3.0, 3.2, 2.4);
    const kioskMat = new THREE.MeshStandardMaterial({ color: 0x101f36, metalness: 0.6, roughness: 0.35 });
    const roofGeo = new THREE.BoxGeometry(3.3, 0.16, 2.7);
    const faceGeo = new THREE.PlaneGeometry(3.0, 2.62);
    const awningGeo = new THREE.BoxGeometry(3.5, 0.08, 1.15);
    const floorGeo = new THREE.PlaneGeometry(3.6, 2.7);
    const parcelGeo = new THREE.BoxGeometry(0.7, 0.7, 0.7);
    const miniGeo = new THREE.BoxGeometry(0.42, 0.42, 0.42);
    // 队列包裹 = 瓦楞纸箱 + 场景色面单
    this.parcelMats = Object.fromEntries(
      Object.entries(SCENARIOS).map(([k, v]) => [k, new THREE.MeshStandardMaterial({
        map: cardboardTexture(`#${v.color.toString(16).padStart(6, "0")}`), roughness: 0.85, metalness: 0.05,
      })])
    );
    const inRoofMat = new THREE.MeshStandardMaterial({ color: 0x06121f, emissive: C.cyan, emissiveIntensity: 0.35 });
    const outRoofMat = new THREE.MeshStandardMaterial({ color: 0x1f1406, emissive: C.amber, emissiveIntensity: 0.35 });
    const inTrimMat = new THREE.MeshStandardMaterial({ color: 0x06121f, emissive: C.cyan, emissiveIntensity: 1.2 });
    const outTrimMat = new THREE.MeshStandardMaterial({ color: 0x1f1406, emissive: C.amber, emissiveIntensity: 1.2 });
    const inSignTex = kioskSignTexture(t("scene.inSign"), "#37e6ff");
    const outSignTex = kioskSignTexture(t("scene.outSign"), "#ffb347");
    const inStoreTex = storefrontTexture(t("scene.inStore"), t("scene.inSub"), "#37e6ff");
    const outStoreTex = storefrontTexture(t("scene.outStore"), t("scene.outSub"), "#ffb347");
    const inAwnTex = awningTexture("#37e6ff");
    const outAwnTex = awningTexture("#ffb347");
    const inFloorTex = queueFloorTexture("rgba(55,230,255,0.75)");
    const outFloorTex = queueFloorTexture("rgba(255,179,71,0.75)");
    const signSpriteMat = (tex) => new THREE.SpriteMaterial({ map: tex, transparent: true, depthWrite: false });
    const shelfGeo = new THREE.BoxGeometry(2.6, 0.08, 0.9);
    const postGeo = new THREE.BoxGeometry(0.1, 2.2, 0.1);
    // 门店立体配件：门框 / 玻璃 / 壁灯 / 门垫 / 侧墙海报
    const doorFrameMat = new THREE.MeshStandardMaterial({ color: 0x3a5a86, metalness: 0.75, roughness: 0.3 });
    const doorGlassMat = new THREE.MeshStandardMaterial({
      color: 0x9fd4ee, transparent: true, opacity: 0.16, metalness: 0.1, roughness: 0.05,
      emissive: 0xffc478, emissiveIntensity: 0.28, side: THREE.DoubleSide, depthWrite: false,
    });
    const lampMat = new THREE.MeshStandardMaterial({ color: 0x241a06, emissive: 0xffd9a0, emissiveIntensity: 1.6 });
    const lampGeo = new THREE.SphereGeometry(0.09, 10, 10);
    const shadeGeo = new THREE.ConeGeometry(0.16, 0.14, 10, 1, true);
    const shadeMat = new THREE.MeshStandardMaterial({ color: 0x2a4a6f, metalness: 0.7, roughness: 0.4, side: THREE.DoubleSide });
    const matGeo = new THREE.PlaneGeometry(1.1, 0.55);
    const matMat = new THREE.MeshStandardMaterial({ color: 0x14202f, roughness: 0.95 });
    const posterGeo = new THREE.PlaneGeometry(1.5, 2.25);
    const inPosterMat = new THREE.MeshStandardMaterial({ map: posterTexture("#37e6ff"), roughness: 0.7 });
    const outPosterMat = new THREE.MeshStandardMaterial({ map: posterTexture("#ffb347"), roughness: 0.7 });
    const jambGeo = new THREE.BoxGeometry(0.1, 1.86, 0.1);
    const doorLintelGeo = new THREE.BoxGeometry(1.06, 0.1, 0.12);
    const doorGlassGeo = new THREE.PlaneGeometry(0.86, 1.72);
    const roofTrimGeo = new THREE.BoxGeometry(3.3, 0.06, 0.06);

    NODES.forEach((n, idx) => {
      const p = worldPos(n);
      const dir = n.lane === "external" ? -1 : 1;
      const pt = ports(n);
      const g = new THREE.Group();
      g.position.set(p.x, 0, p.z);

      const plat = new THREE.Mesh(platGeo, platMat);
      plat.position.y = 0.25; plat.receiveShadow = true;
      g.add(plat);
      const skirt = new THREE.Mesh(skirtGeo, new THREE.MeshStandardMaterial({
        color: 0x06121f, emissive: C.cyan, emissiveIntensity: 0.55,
      }));
      skirt.position.y = 0.07;
      g.add(skirt);

      const isGate = n.mode.startsWith("gate");
      const h = 7 + (idx % 4) * 1.7 + (isGate ? 2.2 : 0);
      // 裙楼 + 入口雨棚
      const podium = new THREE.Mesh(podiumGeo, podiumMat);
      podium.position.y = 1.4; podium.castShadow = true; podium.receiveShadow = true;
      g.add(podium);
      const entrance = new THREE.Mesh(
        new THREE.PlaneGeometry(2.2, 1.3),
        new THREE.MeshStandardMaterial({ color: 0x1a1206, emissive: 0xffc478, emissiveIntensity: 0.7 })
      );
      entrance.position.set(0, 1.25, dir * 3.92);
      if (dir < 0) entrance.rotation.y = Math.PI;
      g.add(entrance);
      // 入口门框 + 台阶：真实建筑入口层次
      const frameMat = new THREE.MeshStandardMaterial({ color: 0x2a4a6f, metalness: 0.7, roughness: 0.35 });
      for (const sx of [-1.16, 1.16]) {
        const jamb = new THREE.Mesh(new THREE.BoxGeometry(0.14, 1.44, 0.14), frameMat);
        jamb.position.set(sx, 1.24, dir * 3.95);
        g.add(jamb);
      }
      const lintel = new THREE.Mesh(new THREE.BoxGeometry(2.5, 0.14, 0.16), frameMat);
      lintel.position.set(0, 1.98, dir * 3.95);
      g.add(lintel);
      const step = new THREE.Mesh(new THREE.BoxGeometry(3.6, 0.26, 0.9), platMat);
      step.position.set(0, 0.13, dir * 4.55);
      step.receiveShadow = true;
      g.add(step);
      const canopy = new THREE.Mesh(new THREE.BoxGeometry(3.2, 0.12, 1.3), railMat);
      canopy.position.set(0, 2.35, dir * 4.5);
      g.add(canopy);

      // 塔楼两段退台 + 角部灯带
      const base = 2.3, h1 = h * 0.62, h2 = h * 0.38;
      const towerMat = new THREE.MeshStandardMaterial({
        color: 0x16283f, map: winTex[idx % 3], emissive: 0xffffff,
        emissiveMap: winTex[idx % 3], emissiveIntensity: 0.38,
        metalness: 0.72, roughness: 0.3,
      });
      const towerGeo = new THREE.BoxGeometry(6.2, h1, 5.4);
      const tower = new THREE.Mesh(towerGeo, towerMat);
      tower.position.y = base + h1 / 2;
      tower.castShadow = true;
      g.add(tower);
      const upper = new THREE.Mesh(new THREE.BoxGeometry(4.6, h2, 4.0), towerMat);
      upper.position.y = base + h1 + h2 / 2;
      upper.castShadow = true;
      g.add(upper);
      // 退台楼板 + 裙楼压顶：两段塔楼之间有实体楼板，不是悬空拼接
      const ledge = new THREE.Mesh(new THREE.BoxGeometry(6.7, 0.24, 5.9), platMat);
      ledge.position.y = base + h1;
      ledge.castShadow = true;
      g.add(ledge);
      const podiumCap = new THREE.Mesh(new THREE.BoxGeometry(9.2, 0.18, 8.2), platMat);
      podiumCap.position.y = 2.36;
      g.add(podiumCap);
      const edges = new THREE.LineSegments(
        new THREE.EdgesGeometry(towerGeo),
        new THREE.LineBasicMaterial({ color: C.cyan, transparent: true, opacity: 0.32 })
      );
      edges.position.copy(tower.position);
      g.add(edges);
      for (const sx of [-3.06, 3.06]) for (const sz of [-2.66, 2.66]) {
        const strip = new THREE.Mesh(cornerGeo, cornerMat);
        strip.scale.y = h1;
        strip.position.set(sx, base + h1 / 2, sz);
        g.add(strip);
      }
      const roofY = base + h;
      // 屋顶设备：空调机组 + 护栏
      for (const sx of [-1.2, 1.2]) {
        const ac = new THREE.Mesh(acGeo, railMat);
        ac.position.set(sx, roofY + 0.3, 0.8);
        g.add(ac);
      }
      for (const sz of [-1.95, 1.95]) {
        const rail = new THREE.Mesh(new THREE.BoxGeometry(4.7, 0.06, 0.06), railMat);
        rail.position.set(0, roofY + 0.5, sz);
        g.add(rail);
      }
      for (const sx of [-2.3, 2.3]) {
        const rail = new THREE.Mesh(new THREE.BoxGeometry(0.06, 0.06, 4.0), railMat);
        rail.position.set(sx, roofY + 0.5, 0);
        g.add(rail);
      }

      // 塔顶天线 + 呼吸信标
      const antenna = new THREE.Mesh(
        new THREE.CylinderGeometry(0.05, 0.09, 2.2, 6),
        new THREE.MeshStandardMaterial({ color: 0x2a4a6f, metalness: 0.8, roughness: 0.3 })
      );
      antenna.position.set(1.2, roofY + 1.1, -0.9);
      g.add(antenna);
      const beaconMat = new THREE.MeshStandardMaterial({ color: 0x1f0a10, emissive: C.red, emissiveIntensity: 2 });
      const beacon = new THREE.Mesh(new THREE.SphereGeometry(0.19, 10, 10), beaconMat);
      beacon.position.set(1.2, roofY + 2.3, -0.9);
      g.add(beacon);

      // 闸门办公室头顶全息环
      let ring = null;
      if (isGate) {
        ring = new THREE.Mesh(
          new THREE.TorusGeometry(2.5, 0.06, 8, 48),
          new THREE.MeshBasicMaterial({ color: C.violet, transparent: true, opacity: 0.75 })
        );
        ring.rotation.x = Math.PI / 2;
        ring.position.y = roofY + 1.7;
        g.add(ring);
      }

      // 状态灯带（裙楼朝向马路一侧）
      const stripMat = new THREE.MeshStandardMaterial({ color: 0x06121f, emissive: C.cyan, emissiveIntensity: 0.5 });
      const strip = new THREE.Mesh(new THREE.BoxGeometry(8.9, 0.24, 0.12), stripMat);
      strip.position.set(0, 1.5, dir * 3.96);
      g.add(strip);

      // 处理进度光柱
      const progMat = new THREE.MeshStandardMaterial({ color: 0x061f10, emissive: C.green, emissiveIntensity: 1.0 });
      const prog = new THREE.Mesh(new THREE.BoxGeometry(0.3, 1, 0.3), progMat);
      prog.position.set(-4.0, 0.5, dir * 4.0);
      prog.scale.y = 0.001;
      g.add(prog);

      // 门牌
      const sign = new THREE.Sprite(signSpriteMat(officeSignTexture(n)));
      sign.scale.set(7.6, 2.2, 1);
      sign.position.set(0, roofY + (isGate ? 4.4 : 3.1), 0);
      g.add(sign);

      // 两个收发室：门店门面 + 雨棚 + 排队标线 + 件数徽章 + 立体门框/壁灯/海报
      const mkKiosk = (lx, roofMat, trimMat, tex, storeTex, awnTex, floorTex, badgeColor, sideSign, posterMat) => {
        const k = new THREE.Mesh(kioskGeo, kioskMat);
        k.position.set(lx, 1.6, dir * 7);
        k.castShadow = true;
        g.add(k);
        const roof = new THREE.Mesh(roofGeo, roofMat);
        roof.position.set(lx, 3.3, dir * 7);
        g.add(roof);
        const trim = new THREE.Mesh(roofTrimGeo, trimMat);
        trim.position.set(lx, 3.42, dir * 8.32);
        g.add(trim);
        const face = new THREE.Mesh(faceGeo, new THREE.MeshBasicMaterial({ map: storeTex }));
        face.position.set(lx, 1.62, dir * 8.22);
        if (dir < 0) face.rotation.y = Math.PI;
        g.add(face);
        // 立体门框 + 玻璃门（与门面贴图的门位对齐）
        for (const sx of [-0.45, 0.49]) {
          const jamb = new THREE.Mesh(jambGeo, doorFrameMat);
          jamb.position.set(lx + sx, 1.39, dir * 8.26);
          g.add(jamb);
        }
        const dLintel = new THREE.Mesh(doorLintelGeo, doorFrameMat);
        dLintel.position.set(lx + 0.02, 2.32, dir * 8.26);
        g.add(dLintel);
        const glass = new THREE.Mesh(doorGlassGeo, doorGlassMat);
        glass.position.set(lx + 0.02, 1.39, dir * 8.245);
        if (dir < 0) glass.rotation.y = Math.PI;
        g.add(glass);
        // 门楣壁灯 ×2
        for (const sx of [-1.25, 1.25]) {
          const shade = new THREE.Mesh(shadeGeo, shadeMat);
          shade.position.set(lx + sx, 3.0, dir * 8.24);
          g.add(shade);
          const lamp = new THREE.Mesh(lampGeo, lampMat);
          lamp.position.set(lx + sx, 2.92, dir * 8.24);
          g.add(lamp);
        }
        // 门口门垫
        const doormat = new THREE.Mesh(matGeo, matMat);
        doormat.rotation.x = -Math.PI / 2;
        doormat.position.set(lx + 0.02, 0.05, dir * 8.62);
        g.add(doormat);
        // 外侧墙海报
        const poster = new THREE.Mesh(posterGeo, posterMat);
        poster.position.set(lx + sideSign * 1.52, 1.7, dir * 7);
        poster.rotation.y = sideSign * Math.PI / 2;
        g.add(poster);
        const awn = new THREE.Mesh(awningGeo, new THREE.MeshStandardMaterial({ map: awnTex, roughness: 0.7, side: THREE.DoubleSide }));
        // 雨棚抬高收短：俯视时不遮住门面大字招
        awn.position.set(lx, 3.18, dir * 8.72);
        awn.rotation.x = dir * 0.22;
        g.add(awn);
        const floor = new THREE.Mesh(floorGeo, new THREE.MeshBasicMaterial({ map: floorTex, transparent: true, opacity: 0.8, depthWrite: false }));
        floor.rotation.x = -Math.PI / 2;
        floor.rotation.z = dir > 0 ? 0 : Math.PI;
        floor.position.set(lx, 0.045, dir * 9.1);
        g.add(floor);
        const s = new THREE.Sprite(signSpriteMat(tex));
        s.scale.set(3.6, 1.24, 1);
        s.position.set(lx, 4.35, dir * 7);
        g.add(s);
        const badge = makeCountBadge();
        badge.sprite.scale.set(1.7, 1.7, 1);
        badge.sprite.position.set(lx, 5.7, dir * 7);
        badge.set(0, badgeColor);
        g.add(badge.sprite);
        return badge;
      };
      const inBadge = mkKiosk(-3.4, inRoofMat, inTrimMat, inSignTex, inStoreTex, inAwnTex, inFloorTex, "#37e6ff", -1, inPosterMat);
      const outBadge = mkKiosk(3.4, outRoofMat, outTrimMat, outSignTex, outStoreTex, outAwnTex, outFloorTex, "#ffb347", 1, outPosterMat);

      // 两店之间的货架：三层隔板 + 待处理包裹
      for (const sx of [-1.25, 1.25]) {
        const post = new THREE.Mesh(postGeo, railMat);
        post.position.set(sx, 1.1, dir * 7.3);
        g.add(post);
      }
      for (let r = 0; r < 3; r++) {
        const shelf = new THREE.Mesh(shelfGeo, railMat);
        shelf.position.set(0, 0.5 + r * 0.7, dir * 7.3);
        g.add(shelf);
        for (const sx of [-0.6, 0.6]) {
          const mini = new THREE.Mesh(miniGeo, this.parcelMats[(r + (sx > 0 ? 1 : 0)) % 2 ? "external" : "internal"]);
          mini.position.set(sx, 0.76 + r * 0.7, dir * 7.3);
          mini.rotation.y = sx * 0.3;
          g.add(mini);
        }
      }

      // 收件队列堆叠（最多 10 件可见，颜色 = 案件场景色）
      const inStack = [];
      for (let i = 0; i < 10; i++) {
        const col = i % 2, row = Math.floor(i / 2);
        const box = new THREE.Mesh(parcelGeo, this.parcelMats.external);
        box.position.set(-3.8 + col * 0.8, 0.36 + row * 0.72, dir * 9.1);
        box.visible = false;
        g.add(box);
        inStack.push(box);
      }
      // 发件暂存堆（最多 4 件）
      const outStack = [];
      for (let i = 0; i < 4; i++) {
        const box = new THREE.Mesh(parcelGeo, this.parcelMats.internal);
        box.position.set(3.0 + (i % 2) * 0.8, 0.36 + Math.floor(i / 2) * 0.72, dir * 9.1);
        box.visible = false;
        g.add(box);
        outStack.push(box);
      }

      // 拾取热区
      const hit = new THREE.Mesh(
        new THREE.BoxGeometry(11.4, h + 7, 12),
        new THREE.MeshBasicMaterial({ transparent: true, opacity: 0, depthWrite: false })
      );
      hit.position.y = (h + 7) / 2;
      hit.userData.nodeId = n.id;
      g.add(hit);
      this.hitboxes.push(hit);

      this.scene.add(g);
      this.offices.set(n.id, {
        group: g, h, dir, stripMat, prog, progMat, beaconMat, ring, sign,
        edges, inStack, outStack, skirtMat: skirt.material,
        inPort: pt.in, outPort: pt.out,
        inBadge, outBadge, lastIn: -1, lastOut: -1,
      });
    });
  }

  /* ---------- 死信回收井 ---------- */
  buildDlq() {
    const g = new THREE.Group();
    g.position.set(DLQ_POS.x, 0, DLQ_POS.z);
    const pit = new THREE.Mesh(
      new THREE.CylinderGeometry(2.3, 2.6, 0.5, 24),
      new THREE.MeshStandardMaterial({ color: 0x0a0510, metalness: 0.6, roughness: 0.5 })
    );
    pit.position.y = 0.25;
    g.add(pit);
    this.dlqRingMat = new THREE.MeshBasicMaterial({ color: C.red, transparent: true, opacity: 0.85 });
    const ring = new THREE.Mesh(new THREE.TorusGeometry(2.5, 0.09, 8, 40), this.dlqRingMat);
    ring.rotation.x = Math.PI / 2;
    ring.position.y = 0.55;
    g.add(ring);
    this.dlqRing = ring;
    const glow = new THREE.Mesh(
      new THREE.CircleGeometry(2.1, 24),
      new THREE.MeshBasicMaterial({ color: C.red, transparent: true, opacity: 0.28, blending: THREE.AdditiveBlending, depthWrite: false })
    );
    glow.rotation.x = -Math.PI / 2;
    glow.position.y = 0.52;
    g.add(glow);
    const tex = canvasTex(384, 96, (ctx) => {
      ctx.fillStyle = "#ff3b5c"; ctx.font = "bold 38px 'Noto Sans CJK SC', sans-serif";
      ctx.textAlign = "center"; ctx.fillText(t("scene.dlqWell"), 192, 42);
      ctx.fillStyle = "rgba(255,120,140,0.85)"; ctx.font = "24px 'JetBrains Mono', monospace";
      ctx.fillText("ci.dlx → q.dlq", 192, 80);
    });
    const label = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, transparent: true, depthWrite: false }));
    label.scale.set(6.4, 1.6, 1);
    label.position.y = 3.4;
    g.add(label);
    this.scene.add(g);
  }

  /* ---------- 快递员（对象池）：制服 + 反光背心 + 工帽 + 纸箱背包 ---------- */
  buildCourierPool() {
    this.courierPool = [];
    this.courierMap = new Map();
    const bodyGeo = new THREE.CapsuleGeometry(0.28, 0.5, 4, 10);
    const headGeo = new THREE.SphereGeometry(0.21, 12, 12);
    const legGeo = new THREE.BoxGeometry(0.14, 0.52, 0.16);
    const shoeGeo = new THREE.BoxGeometry(0.16, 0.1, 0.28);
    const armGeo = new THREE.BoxGeometry(0.11, 0.46, 0.13);
    const handGeo = new THREE.SphereGeometry(0.075, 8, 8);
    const capGeo = new THREE.CylinderGeometry(0.235, 0.235, 0.11, 12);
    const brimGeo = new THREE.BoxGeometry(0.22, 0.035, 0.18);
    const vestGeo = new THREE.BoxGeometry(0.6, 0.09, 0.58);
    const packGeo = new THREE.BoxGeometry(0.56, 0.62, 0.36);
    const strapGeo = new THREE.BoxGeometry(0.07, 0.5, 0.05);
    const shadowGeo = new THREE.CircleGeometry(0.5, 14);
    const jacketMat = new THREE.MeshStandardMaterial({ color: 0x2e4a70, metalness: 0.2, roughness: 0.6 });
    const trouserMat = new THREE.MeshStandardMaterial({ color: 0x1a2438, metalness: 0.2, roughness: 0.7 });
    const skinMat = new THREE.MeshStandardMaterial({ color: 0xd9a066, metalness: 0.05, roughness: 0.7 });
    const vestMat = new THREE.MeshStandardMaterial({ color: 0x3a2a06, emissive: C.amber, emissiveIntensity: 1.1 });
    const packMat = new THREE.MeshStandardMaterial({ map: cardboardTexture("#ff4fd8"), roughness: 0.85, metalness: 0.05 });
    const shadowMat = new THREE.MeshBasicMaterial({ color: 0x000000, transparent: true, opacity: 0.32, depthWrite: false });
    const outlineMat = new THREE.MeshBasicMaterial({ color: 0x020610, side: THREE.BackSide });
    const markerGeo = new THREE.OctahedronGeometry(0.2);
    const footGeo = new THREE.RingGeometry(0.5, 0.66, 24);
    // 面部 / 工牌 / 扫描枪：近景可辨的真实细节
    const eyeGeo = new THREE.SphereGeometry(0.032, 8, 8);
    const eyeMat = new THREE.MeshStandardMaterial({ color: 0x101418, roughness: 0.3 });
    const badgeGeo = new THREE.BoxGeometry(0.15, 0.19, 0.02);
    const badgeMat = new THREE.MeshStandardMaterial({ color: 0xe8f2ff, emissive: 0xbfe6ff, emissiveIntensity: 0.35, roughness: 0.4 });
    const scanGeo = new THREE.BoxGeometry(0.1, 0.19, 0.07);
    const scanMat = new THREE.MeshStandardMaterial({ color: 0x1a2438, metalness: 0.5, roughness: 0.4 });
    const scanScreenGeo = new THREE.PlaneGeometry(0.07, 0.1);
    const scanScreenMat = new THREE.MeshStandardMaterial({ color: 0x06121f, emissive: C.cyan, emissiveIntensity: 1.4 });
    for (let i = 0; i < 40; i++) {
      const g = new THREE.Group();
      const body = new THREE.Mesh(bodyGeo, jacketMat);
      body.position.y = 1.06;
      g.add(body);
      // 反向壳描边：远景下保持清晰剪影，不被泛光吞掉
      const bodyOut = new THREE.Mesh(bodyGeo, outlineMat);
      bodyOut.position.y = 1.06;
      bodyOut.scale.setScalar(1.14);
      g.add(bodyOut);
      // 反光背心两道横条
      for (const vy of [1.02, 1.22]) {
        const vest = new THREE.Mesh(vestGeo, vestMat);
        vest.position.y = vy;
        g.add(vest);
      }
      const head = new THREE.Mesh(headGeo, skinMat);
      head.position.y = 1.78;
      g.add(head);
      const headOut = new THREE.Mesh(headGeo, outlineMat);
      headOut.position.y = 1.78;
      headOut.scale.setScalar(1.18);
      g.add(headOut);
      // 双眼：面向行进方向（+z）
      for (const sx of [-0.075, 0.075]) {
        const eye = new THREE.Mesh(eyeGeo, eyeMat);
        eye.position.set(sx, 1.81, 0.185);
        g.add(eye);
      }
      // 胸前工牌
      const badge = new THREE.Mesh(badgeGeo, badgeMat);
      badge.position.set(0.14, 1.26, 0.29);
      g.add(badge);
      // 工帽：帽色 = 案件场景色
      const capMat = new THREE.MeshStandardMaterial({ color: C.magenta, metalness: 0.15, roughness: 0.55 });
      const cap = new THREE.Mesh(capGeo, capMat);
      cap.position.y = 1.93;
      g.add(cap);
      const brim = new THREE.Mesh(brimGeo, capMat);
      brim.position.set(0, 1.89, 0.24);
      g.add(brim);
      const legs = [];
      for (const sx of [-0.13, 0.13]) {
        const pivot = new THREE.Group();
        pivot.position.set(sx, 0.66, 0);
        const leg = new THREE.Mesh(legGeo, trouserMat);
        leg.position.y = -0.26;
        pivot.add(leg);
        const shoe = new THREE.Mesh(shoeGeo, trouserMat);
        shoe.position.set(0, -0.56, 0.04);
        pivot.add(shoe);
        g.add(pivot);
        legs.push(pivot);
      }
      const arms = [];
      for (const sx of [-0.36, 0.36]) {
        const pivot = new THREE.Group();
        pivot.position.set(sx, 1.34, 0);
        const arm = new THREE.Mesh(armGeo, jacketMat);
        arm.position.y = -0.23;
        pivot.add(arm);
        const hand = new THREE.Mesh(handGeo, skinMat);
        hand.position.y = -0.48;
        pivot.add(hand);
        if (sx > 0) {
          // 右手持扫描枪，随手臂摆动
          const scan = new THREE.Mesh(scanGeo, scanMat);
          scan.position.set(0, -0.52, 0.1);
          pivot.add(scan);
          const screen = new THREE.Mesh(scanScreenGeo, scanScreenMat);
          screen.position.set(0, -0.5, 0.137);
          pivot.add(screen);
        }
        g.add(pivot);
        arms.push(pivot);
      }
      // 纸箱背包 + 双肩背带
      const pack = new THREE.Mesh(packGeo, packMat);
      pack.position.set(0, 1.12, -0.36);
      g.add(pack);
      for (const sx of [-0.16, 0.16]) {
        const strap = new THREE.Mesh(strapGeo, trouserMat);
        strap.position.set(sx, 1.15, 0.27);
        g.add(strap);
      }
      const shadow = new THREE.Mesh(shadowGeo, shadowMat);
      shadow.rotation.x = -Math.PI / 2;
      shadow.position.y = 0.03;
      g.add(shadow);
      // 头顶场景色信标 + 脚下光环：全景距离也能认出驿使与案件类型
      const markerMat = new THREE.MeshBasicMaterial({ color: C.magenta });
      const marker = new THREE.Mesh(markerGeo, markerMat);
      marker.position.y = 2.7;
      g.add(marker);
      const footMat = new THREE.MeshBasicMaterial({ color: C.magenta, transparent: true, opacity: 0.5, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide });
      const footRing = new THREE.Mesh(footGeo, footMat);
      footRing.rotation.x = -Math.PI / 2;
      footRing.position.y = 0.05;
      g.add(footRing);
      g.scale.setScalar(2.0);
      g.visible = false;
      this.scene.add(g);
      this.courierPool.push({ group: g, legs, arms, capMat, shadow, marker, markerMat, footMat, phase: Math.random() * 6, free: true });
    }
  }

  /* ---------- 送达脉冲环（对象池） ---------- */
  buildPulsePool() {
    this.pulses = [];
    const geo = new THREE.RingGeometry(0.5, 0.68, 32);
    for (let i = 0; i < 14; i++) {
      const mat = new THREE.MeshBasicMaterial({ color: C.cyan, transparent: true, opacity: 0, side: THREE.DoubleSide, depthWrite: false, blending: THREE.AdditiveBlending });
      const m = new THREE.Mesh(geo, mat);
      m.rotation.x = -Math.PI / 2;
      m.visible = false;
      this.scene.add(m);
      this.pulses.push({ mesh: m, mat, t: 1 });
    }
  }

  pulse(x, z, color) {
    const p = this.pulses.find((q) => q.t >= 1) || this.pulses[0];
    p.t = 0;
    p.mesh.visible = true;
    p.mesh.position.set(x, 0.12, z);
    p.mat.color.setHex(color);
  }

  /* ---------- 事件入口 ---------- */
  onEvent(ev) {
    if (ev.type === "arrive") {
      const o = this.offices.get(ev.node);
      if (o) this.pulse(o.inPort.x, o.inPort.z, SCENARIOS[ev.scenario]?.color ?? C.cyan);
    } else if (ev.type === "dlq-arrive") {
      this.pulse(DLQ_POS.x, DLQ_POS.z, C.red);
    } else if (ev.type === "reset") {
      for (const c of this.courierPool) { c.free = true; c.group.visible = false; }
      this.courierMap.clear();
      for (const p of this.pulses) { p.t = 1; p.mesh.visible = false; }
    }
  }

  /* ---------- 相机 ---------- */
  setMode(mode) {
    this.mode = mode;
    this.controls.enabled = mode === "orbit";
    this.controls.autoRotate = mode === "orbit";
    if (mode === "top") this.tweenCam(new THREE.Vector3(0, 112, 0.5), new THREE.Vector3(0, 0, 0));
    if (mode === "orbit") this.tweenCam(new THREE.Vector3(-2, 30, 54), new THREE.Vector3(0, 2, 0));
  }

  tweenCam(pos, target) {
    this.camTween = {
      p0: this.camera.position.clone(), p1: pos,
      t0: this.controls.target.clone(), t1: target, t: 0,
    };
  }

  focusNode(id) {
    const o = this.offices.get(id);
    if (!o) return;
    const p = o.group.position;
    this.tweenCam(
      new THREE.Vector3(p.x + 9, 13, p.z + o.dir * 17),
      new THREE.Vector3(p.x, 3, p.z)
    );
  }

  pick(clientX, clientY) {
    const r = this.canvas.getBoundingClientRect();
    this.pointer.set(((clientX - r.left) / r.width) * 2 - 1, -((clientY - r.top) / r.height) * 2 + 1);
    this.raycaster.setFromCamera(this.pointer, this.camera);
    const hits = this.raycaster.intersectObjects(this.hitboxes, false);
    return hits.length ? hits[0].object.userData.nodeId : null;
  }

  /* ---------- 画质 / 泛光 / 开关 ---------- */
  setQuality(q) {
    this.quality = q;
    const dpr = window.devicePixelRatio || 1;
    // 设备 dpr=1 时用超采样保证锐度；低档降回原生分辨率
    const ratio = q === "high" ? Math.min(2, Math.max(dpr, 2)) : q === "medium" ? Math.min(1.75, Math.max(dpr, 1.5)) : 1;
    this.renderer.setPixelRatio(ratio);
    // 关键：后期合成器的渲染目标必须同步 pixelRatio，否则永远按 1× 渲染再放大，全屏发糊
    this.composer.setPixelRatio(ratio);
    this.renderer.shadowMap.enabled = q !== "low";
    this.renderer.shadowMap.needsUpdate = true;
    this.dust.visible = q !== "low";
    this.bloom.resolution.set(
      q === "low" ? innerWidth / 2 : innerWidth,
      q === "low" ? innerHeight / 2 : innerHeight
    );
    this.resize();
  }

  setBloom(v) { this.bloom.strength = v; }
  setLabels(on) { for (const o of this.offices.values()) o.sign.visible = on; }
  setRoads(on) { this.roads.visible = on; }
  setGrid(on) { this.grid.visible = on; }

  resize() {
    const w = this.canvas.clientWidth || innerWidth;
    const h = this.canvas.clientHeight || innerHeight;
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h, false);
    this.composer.setSize(w, h);
  }

  screenshot() {
    this.composer.render();
    return this.canvas.toDataURL("image/png");
  }

  /* ---------- 每帧 ---------- */
  update(dt, sim, rawDt = dt) {
    this.time += dt;
    const t = this.time;

    // 办公室状态同步
    for (const n of NODES) {
      const o = this.offices.get(n.id);
      const st = sim.nodes[n.id];
      const col = STATUS_COLOR[st.status] ?? C.cyan;
      o.stripMat.emissive.setHex(col);
      o.stripMat.emissiveIntensity = st.status === "processing" ? 1.5 + Math.sin(t * 7) * 0.7 : st.status === "idle" ? 0.45 : 1.8;
      o.beaconMat.emissiveIntensity = 1.4 + Math.sin(t * 2.6 + o.group.position.x) * 1.1;
      if (o.ring) o.ring.rotation.z = t * 0.7;
      const ph = Math.max(0.001, st.progress * o.h);
      o.prog.scale.y = ph;
      o.prog.position.y = 0.5 + ph / 2;
      o.prog.visible = st.status === "processing";
      const depth = st.inQueue.length;
      for (let i = 0; i < 10; i++) {
        const box = o.inStack[i];
        box.visible = i < depth;
        if (i < depth) box.material = this.parcelMats[st.inQueue[i].scenario] || this.parcelMats.external;
      }
      const outN = Math.min(st.outCount, 4);
      for (let i = 0; i < 4; i++) o.outStack[i].visible = i < outN;
      if (depth !== o.lastIn) {
        o.lastIn = depth;
        o.inBadge.set(depth, depth >= 6 ? "#ffb347" : "#37e6ff");
      }
      if (st.outCount !== o.lastOut) {
        o.lastOut = st.outCount;
        o.outBadge.set(st.outCount, "#ffb347");
      }
      const hov = this.hovered === n.id;
      o.edges.material.opacity = hov ? 0.9 : 0.32;
      o.skirtMat.emissiveIntensity = hov ? 1.4 : 0.55;
    }

    // 驿使同步
    const seen = new Set();
    for (const c of sim.couriers) {
      seen.add(c.id);
      let v = this.courierMap.get(c.id);
      if (!v) {
        v = this.courierPool.find((q) => q.free);
        if (!v) continue;
        v.free = false;
        this.courierMap.set(c.id, v);
      }
      const s = samplePath(c.path, c.dist);
      v.group.visible = true;
      v.group.position.set(s.x, s.y, s.z);
      if (Math.hypot(s.dx, s.dz) > 0.001) v.group.rotation.y = Math.atan2(s.dx, s.dz);
      v.phase += dt * 11;
      const swing = Math.sin(v.phase);
      v.legs[0].rotation.x = swing * 0.7;
      v.legs[1].rotation.x = -swing * 0.7;
      v.arms[0].rotation.x = -swing * 0.55;
      v.arms[1].rotation.x = swing * 0.55;
      v.group.position.y = s.y + Math.abs(swing) * 0.06;
      v.shadow.position.y = (-s.y + 0.03) / 2.0; // 组缩放 2.0，阴影保持贴地
      const color = c.kind === "dlq" ? C.red : SCENARIOS[c.msg.scenario]?.color ?? C.cyan;
      v.capMat.color.setHex(color);
      v.markerMat.color.setHex(color);
      v.marker.rotation.y = t * 2.4;
      v.marker.position.y = 2.7 + Math.sin(t * 3 + v.phase) * 0.12;
      v.footMat.color.setHex(color);
    }
    for (const [id, v] of this.courierMap) {
      if (!seen.has(id)) {
        v.free = true;
        v.group.visible = false;
        this.courierMap.delete(id);
      }
    }

    // 脉冲环
    for (const p of this.pulses) {
      if (p.t >= 1) continue;
      p.t = Math.min(1, p.t + dt / 0.7);
      const s = 1 + p.t * 5.5;
      p.mesh.scale.set(s, s, 1);
      p.mat.opacity = 0.85 * (1 - p.t);
      if (p.t >= 1) p.mesh.visible = false;
    }

    // 死信井呼吸
    const ds = 1 + Math.sin(t * 2.4) * 0.05;
    this.dlqRing.scale.set(ds, ds, 1);
    this.dlqRingMat.opacity = 0.6 + Math.sin(t * 2.4) * 0.25;

    // 星野缓转 / 浮尘
    this.stars.rotation.y = t * 0.004;
    if (this.dust.visible) {
      const arr = this.dust.geometry.attributes.position.array;
      for (let i = 0; i < arr.length; i += 3) {
        arr[i] += Math.sin(t * 0.3 + i) * 0.004;
        arr[i + 1] += 0.006;
        if (arr[i + 1] > 17) arr[i + 1] = 0.4;
      }
      this.dust.geometry.attributes.position.needsUpdate = true;
    }

    // 相机
    if (this.camTween) {
      const tw = this.camTween;
      // 用真实耗时推进：低帧率机器上聚焦转场也不会变慢动作
      tw.t = Math.min(1, tw.t + rawDt / 1.1);
      const k = tw.t * tw.t * (3 - 2 * tw.t);
      this.camera.position.lerpVectors(tw.p0, tw.p1, k);
      this.controls.target.lerpVectors(tw.t0, tw.t1, k);
      if (tw.t >= 1) this.camTween = null;
    } else if (this.mode === "follow") {
      const last = sim.couriers[sim.couriers.length - 1];
      if (last) {
        const s = samplePath(last.path, last.dist);
        // 指数平滑：收敛速度与实际耗时挂钩，低帧率下也能跟上驿使
        const kp = 1 - Math.exp(-2.2 * rawDt);
        const kt = 1 - Math.exp(-3.0 * rawDt);
        this.camera.position.lerp(new THREE.Vector3(s.x + 7, s.y + 4.5, s.z + 10), kp);
        this.controls.target.lerp(new THREE.Vector3(s.x, s.y + 2.2, s.z), kt);
      }
    } else if (this.mode === "cine") {
      const a = t * 0.055;
      const kc = 1 - Math.exp(-1.2 * rawDt);
      this.camera.position.lerp(new THREE.Vector3(Math.sin(a) * 92, 32 + Math.sin(t * 0.11) * 9, Math.cos(a) * 92), kc);
      this.controls.target.lerp(new THREE.Vector3(Math.sin(a * 0.4) * 12, 3, 0), kc);
    }
    if (this.controls.enabled) this.controls.update();
    else this.camera.lookAt(this.controls.target);

    this.composer.render();
  }
}