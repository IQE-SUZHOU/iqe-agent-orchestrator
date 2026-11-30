import type { GlobalThemeOverrides } from "naive-ui";

/**
 * 与 src/styles/tokens.css 同源的一组 hex（规范 §2.1）。
 * 两处必须保持一致：页面自定义样式取 CSS 变量，Naive UI 组件（仅 message / dialog）取这里。
 */
export const palette = {
  bg: "#ffffff",
  surfaceRail: "#f9fafb",
  surfaceSubtle: "#fafafa",
  accentBg: "#ecf1fc",
  surfaceSelected: "#eceef0",

  borderRail: "#dbdcdd",
  border: "#e0e0e0",
  borderField: "#e6e8eb",
  borderSubtle: "#f0f0f0",

  text: "#0f1115",
  textSecondary: "#61666b",
  textMuted: "#81858c",
  textFaint: "#adb2b8",

  accent: "#4176e6",
  accentStrong: "#2f63d9",
  accentWeak: "#b3c8f5",
  actionPrimary: "#0f1115",
  actionPrimaryHover: "#2a2f36",
  actionDisabled: "#c9cacc",

  success: "#2f9e6f",
  warning: "#b8721f",
  danger: "#cf4a4a",
} as const;

/** 浅色主题覆盖（Naive 默认 light + 下列差值）：无卡片填充、无阴影、描边单档。 */
export const themeOverrides: GlobalThemeOverrides = {
  common: {
    primaryColor: palette.accent,
    primaryColorHover: palette.accentStrong,
    primaryColorPressed: palette.accentStrong,
    primaryColorSuppl: palette.accent,
    infoColor: palette.accent,
    successColor: palette.success,
    warningColor: palette.warning,
    errorColor: palette.danger,
    textColorBase: palette.text,
    textColor1: palette.text,
    textColor2: palette.textSecondary,
    textColor3: palette.textMuted,
    textColorDisabled: palette.textFaint,
    fontWeight: "400",
    borderRadius: "12px",
    fontFamily:
      '-apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif',
    fontFamilyMono: "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace",
    placeholderColor: palette.textMuted,
    borderColor: palette.border,
  },
  Dialog: {
    titleFontSize: "16px",
    contentFontSize: "15px",
  },
  Message: {
    fontSize: "14px",
  },
};
