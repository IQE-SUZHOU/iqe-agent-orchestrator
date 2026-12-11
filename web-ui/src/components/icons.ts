/**
 * 内联图标表（规范 §2.2.4：除图标块内的品牌图标外，全站图标一律单色）。
 * 不引入图标库：每项是 24×24 viewBox 的 SVG 内部标记，stroke 由 Icon.vue 统一给。
 * 需要实心（如状态点、更多按钮）的图标自行写 fill="currentColor" stroke="none"。
 */
export const ICONS = {
  /* 导航 */
  chat: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
  dashboard:
    '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/>',
  tasks:
    '<path d="M10 6h11M10 12h11M10 18h11"/><path d="m4 6.5 1.5 1.5L8 5"/><path d="m4 12.5 1.5 1.5L8 11"/><path d="m4 18.5 1.5 1.5L8 17"/>',
  plans:
    '<rect x="3" y="3" width="6" height="6" rx="1.5"/><rect x="15" y="15" width="6" height="6" rx="1.5"/><path d="M9 6h4a3 3 0 0 1 3 3v6"/>',
  scans: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4"/><path d="M12 12 19 5"/>',
  report:
    '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7z"/><path d="M14 3v4h4"/><path d="M8 13h8M8 17h5"/>',
  ops: '<path d="M3 12h4l3 8 4-16 3 8h4"/>',
  settings:
    '<circle cx="12" cy="12" r="3.25"/><path d="M12 2.5V5M12 19v2.5M4.3 4.3 6.1 6.1M17.9 17.9l1.8 1.8M2.5 12H5M19 12h2.5M4.3 19.7l1.8-1.8M17.9 6.1l1.8-1.8"/>',
  logo: '<path d="M12 3l8 4.5v9L12 21 4 16.5v-9z"/><path d="M12 8v8"/>',

  /* 外壳与通用控件 */
  panelLeft: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  minus: '<path d="M5 12h14"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.6-3.6"/>',
  filter: '<path d="M4 5h16l-6.5 7.5V19L10.5 21v-8.5z"/>',
  refresh: '<path d="M20 11a8 8 0 1 0-2.3-5.7"/><path d="M20 4v6h-6"/>',
  send: '<path d="M12 19V5"/><path d="m6 11 6-6 6 6"/>',
  /* 停止生成：实心方块是「中止」的通用形状，与发送的箭头一眼能分。 */
  stop: '<rect x="7.5" y="7.5" width="9" height="9" rx="2" fill="currentColor" stroke="none"/>',
  chevronRight: '<path d="m9 6 6 6-6 6"/>',
  chevronDown: '<path d="m6 9 6 6 6-6"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.5 2"/>',
  external:
    '<path d="M14 4h6v6"/><path d="m20 4-8 8"/><path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
  download: '<path d="M12 4v11"/><path d="m7 11 5 5 5-5"/><path d="M4 20h16"/>',
  replay: '<path d="M4 11a8 8 0 1 1 2.3-5.7"/><path d="M4 4v6h6"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5"/><path d="M12 8h.01"/>',
  check: '<path d="m5 13 4.5 4.5L19 8"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  dots:
    '<circle cx="5" cy="12" r="1.5" fill="currentColor" stroke="none"/><circle cx="12" cy="12" r="1.5" fill="currentColor" stroke="none"/><circle cx="19" cy="12" r="1.5" fill="currentColor" stroke="none"/>',
  folder:
    '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  inbox:
    '<path d="M4 13h4l1.5 3h5L16 13h4"/><path d="M4 13 6 5h12l2 8v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1z"/>',
  pause: '<path d="M9 5v14M15 5v14"/>',
  bolt: '<path d="M13 3 5 14h6l-1 7 8-11h-6z"/>',
  file: '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7z"/><path d="M14 3v4h4"/>',
  gauge: '<path d="M4 18a8 8 0 1 1 16 0"/><path d="m12 18 4.5-6.5"/>',
  flask:
    '<path d="M9 4h6"/><path d="M10 4v6l-4.4 7.4A2 2 0 0 0 7.3 21h9.4a2 2 0 0 0 1.7-3.6L14 10V4"/><path d="M8.4 14h7.2"/>',
  sparkles:
    '<path d="M12 4l1.8 4.2L18 10l-4.2 1.8L12 16l-1.8-4.2L6 10l4.2-1.8z"/><path d="m18 16 .9 2.1L21 19l-2.1.9L18 22l-.9-2.1L15 19l2.1-.9z"/>',
  warning: '<path d="M12 4 2.8 19.5h18.4z"/><path d="M12 10v4"/><path d="M12 17h.01"/>',
  link: '<path d="M10 13a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-1.5 1.5"/><path d="M14 11a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6L12.5 18.5"/>',
  layers:
    '<path d="M12 3l9 5-9 5-9-5z"/><path d="m3 13 9 5 9-5"/><path d="m3 17 9 5 9-5"/>',
  flow:
    '<rect x="2.5" y="3.5" width="6" height="5" rx="1.5"/><rect x="15.5" y="3.5" width="6" height="5" rx="1.5"/><rect x="9" y="15.5" width="6" height="5" rx="1.5"/><path d="M8.5 6h7M18.5 8.5v3a2 2 0 0 1-2 2h-2.5M5.5 8.5v3a2 2 0 0 0 2 2h2.5"/>',
} as const;

export type IconName = keyof typeof ICONS;
