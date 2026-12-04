/**
 * 聊天适配器（首页聊天为「预留」：前端契约先定，后端未接入）。
 * 契约全文见 web-ui/docs/chat-contract.md。
 * 默认 mock 适配器（本地演练）；`VITE_CHAT_BACKEND=http` 时切 http 适配器（SSE 流式）。
 */
import { t } from "../i18n";

export interface ChatContext {
  sessionId: string;
  /** 可选上下文：把某个子任务带进对话（mock 阶段仅作提示用） */
  subtaskId?: string | null;
}

export interface ChatDelta {
  text?: string;
  done?: boolean;
  error?: string;
}

export interface ChatAdapter {
  readonly id: "mock" | "http";
  /** 状态行展示用（如「本地演练」/「后端 /api/chat」） */
  readonly label: string;
  /** false → 状态行显示「后端未接入」 */
  readonly live: boolean;
  send(input: string, ctx: ChatContext, signal?: AbortSignal): AsyncIterable<ChatDelta>;
}

/* ------------------------------- mock ------------------------------- */

/** kw = 用户输入里的匹配词（中文也得命中），属于数据不是文案 → 标 i18n-allow 豁免审计；
 *  labelKey 才是界面文案。 */
const ROUTES = [
  { kw: ["任务", "case", "用例", "分诊", "列表", "task"], to: "/tasks", labelKey: "nav.tasks" }, // i18n-allow
  // 「计划」页已下线（featureFlags.ts）：计划类问法走巡检页（含计划列表与执行台账），
  // 步骤链/编排类问法走 Workflow 编排页。
  { kw: ["计划", "plan"], to: "/scans", labelKey: "nav.scans" }, // i18n-allow
  { kw: ["workflow", "编排", "步骤", "画布", "dag"], to: "/workflows", labelKey: "nav.workflows" }, // i18n-allow
  { kw: ["扫描", "巡检", "scan", "触发", "inspect"], to: "/scans", labelKey: "nav.scans" }, // i18n-allow
  { kw: ["日报", "报告", "报表", "report"], to: "/reports", labelKey: "nav.reports" }, // i18n-allow
  {
    kw: ["健康", "运行", "dlq", "计数器", "状态", "health", "ops"], // i18n-allow
    to: "/ops",
    labelKey: "nav.ops",
  },
  { kw: ["设置", "配置", "plan_mode", "setting"], to: "/settings", labelKey: "nav.settings" }, // i18n-allow
  {
    kw: ["总览", "工作台", "指标", "统计", "dashboard", "metric"], // i18n-allow
    to: "/dashboard",
    labelKey: "nav.dashboard",
  },
];

function draftReply(input: string, ctx: ChatContext): string {
  const text = input.toLowerCase();
  const hit = ROUTES.find((r) => r.kw.some((k) => text.includes(k)));
  const lines: string[] = [];

  lines.push(t("chat.draftDisclaimer"));
  lines.push("");

  if (hit) {
    lines.push(t("chat.routeHint", { label: t(hit.labelKey), to: hit.to }));
    lines.push("");
  }

  if (ctx.subtaskId) {
    lines.push(t("chat.subtaskHint", { id: ctx.subtaskId }));
    lines.push("");
  }

  lines.push(t("chat.draftIntro"));
  lines.push("");
  lines.push(t("chat.draftPoint1"));
  lines.push(t("chat.draftPoint2"));
  lines.push(t("chat.draftPoint3"));
  lines.push(t("chat.draftPoint4"));
  lines.push("");
  lines.push(t("chat.draftOutro"));

  return lines.join("\n");
}

const mockAdapter: ChatAdapter = {
  id: "mock",
  // getter：状态行每次渲染都重新求值，切换语言立刻跟着变
  get label() {
    return t("chat.adapterMock");
  },
  live: false,
  async *send(input, ctx, signal) {
    const full = draftReply(input, ctx);
    // 按 24 字符切片模拟流式输出
    for (let i = 0; i < full.length; i += 24) {
      if (signal?.aborted) {
        yield { done: true };
        return;
      }
      yield { text: full.slice(i, i + 24) };
      await new Promise((r) => setTimeout(r, 18));
    }
    yield { done: true };
  },
};

/* ------------------------------- http（待后端实现） ------------------------------- */

const httpAdapter: ChatAdapter = {
  id: "http",
  get label() {
    return t("chat.adapterHttp");
  },
  live: true,
  async *send(input, ctx, signal) {
    let res: Response;
    try {
      res = await fetch("/api/chat", {
        method: "POST",
        headers: { "content-type": "application/json", accept: "text/event-stream" },
        body: JSON.stringify({
          session_id: ctx.sessionId,
          message: input,
          subtask_id: ctx.subtaskId ?? null,
        }),
        signal,
      });
    } catch (e) {
      yield { error: t("chat.netError", { msg: (e as Error).message }), done: true };
      return;
    }
    if (!res.ok || !res.body) {
      yield { error: t("chat.httpError", { status: res.status }), done: true };
      return;
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const events = buf.split("\n\n");
      buf = events.pop() ?? "";
      for (const chunk of events) {
        for (const line of chunk.split("\n")) {
          if (!line.startsWith("data:")) continue;
          const payload = line.slice(5).trim();
          if (!payload || payload === "[DONE]") {
            yield { done: true };
            continue;
          }
          try {
            const obj = JSON.parse(payload) as ChatDelta;
            yield obj;
          } catch {
            yield { error: t("chat.parseError", { payload: payload.slice(0, 80) }) };
          }
        }
      }
    }
    yield { done: true };
  },
};

export const chatAdapter: ChatAdapter =
  import.meta.env.VITE_CHAT_BACKEND === "http" ? httpAdapter : mockAdapter;
