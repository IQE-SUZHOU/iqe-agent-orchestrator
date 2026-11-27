import { marked } from "marked";
import DOMPurify from "dompurify";

/** Markdown → 安全 HTML（聊天正文 / 日报正文 / Case 详情共用 `.md-body` 样式，规范 §5.10）。 */
marked.setOptions({ gfm: true, breaks: false });

export function renderMarkdown(src: string | null | undefined): string {
  if (!src) return "";
  const html = marked.parse(src, { async: false, gfm: true, breaks: false });
  return DOMPurify.sanitize(html, {
    USE_PROFILES: { html: true },
    ADD_ATTR: ["target", "rel"],
    FORBID_TAGS: ["script", "style", "iframe", "form"],
  });
}

/** 纯文本预览（列表行描述用：去掉 markdown 标记，单行）。 */
export function plainPreview(src: string | null | undefined, max = 120): string {
  if (!src) return "";
  const s = src
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/`([^`]*)`/g, "$1")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, " ")
    .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/[#>*_|-]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  return s.length > max ? `${s.slice(0, max)}…` : s;
}
