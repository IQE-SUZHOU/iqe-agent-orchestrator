/**
 * 聊天适配器（首页聊天为「预留」：前端契约先定，后端未接入）。
 * 契约全文见 web-ui/docs/chat-contract.md。
 * 默认 mock 适配器（本地演练）；`VITE_CHAT_BACKEND=http` 时切 http 适配器（SSE 流式）。
 */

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

const ROUTES = [
  { kw: ["任务", "case", "用例", "分诊", "列表"], to: "/tasks", label: "任务" },
  { kw: ["计划", "workflow", "编排", "步骤"], to: "/plans", label: "计划" },
  { kw: ["扫描", "巡检", "scan", "触发"], to: "/scans", label: "巡检" },
  { kw: ["日报", "报告", "报表"], to: "/reports", label: "日报" },
  { kw: ["健康", "运行", "dlq", "计数器", "状态"], to: "/ops", label: "运行状态" },
  { kw: ["设置", "配置", "plan_mode"], to: "/settings", label: "设置" },
  { kw: ["总览", "工作台", "指标", "统计"], to: "/dashboard", label: "工作台" },
];

function draftReply(input: string, ctx: ChatContext): string {
  const text = input.toLowerCase();
  const hit = ROUTES.find((r) => r.kw.some((k) => text.includes(k)));
  const lines: string[] = [];

  lines.push("（本地演练：这个回复由前端 mock 适配器生成，**未接入模型与后端 `/api/chat`**。）");
  lines.push("");

  if (hit) {
    lines.push(`你想看的应该是 **${hit.label}** 页：[${hit.label} 页 →](${hit.to})`);
    lines.push("");
  }

  if (ctx.subtaskId) {
    lines.push(
      `当前会话绑定了子任务 \`${ctx.subtaskId}\`，可直接查看 [子任务详情](/subtasks/${ctx.subtaskId})。`,
    );
    lines.push("");
  }

  lines.push("我在这个控制台里可以帮你做这些事（都只读，不会改动数据）：");
  lines.push("");
  lines.push("1. 按子任务汇总分诊进展——状态、信号、计划来源与步骤链。");
  lines.push("2. 解释编排计划：Workflow 注册表命中了哪条规则、步骤如何串。");
  lines.push("3. 找出异常线索：DLQ 条目、`blocked` 的子任务、超时与重试。");
  lines.push("4. 给出下一步动作建议：重放某个子任务、触发一轮扫描、查看某天日报。");
  lines.push("");
  lines.push("接入后端后（`POST /api/chat`，SSE 流式），这里会换成真实模型回答，并把结论落到具体子任务 / 计划上。");

  return lines.join("\n");
}

const mockAdapter: ChatAdapter = {
  id: "mock",
  label: "本地演练",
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
  label: "后端 /api/chat",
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
      yield { error: `网络错误：${(e as Error).message}`, done: true };
      return;
    }
    if (!res.ok || !res.body) {
      yield { error: `HTTP ${res.status}（/api/chat 是否已实现？）`, done: true };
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
            yield { error: `无法解析事件：${payload.slice(0, 80)}` };
          }
        }
      }
    }
    yield { done: true };
  },
};

export const chatAdapter: ChatAdapter =
  import.meta.env.VITE_CHAT_BACKEND === "http" ? httpAdapter : mockAdapter;
