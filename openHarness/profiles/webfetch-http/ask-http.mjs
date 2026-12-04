/**
 * ask-http.mjs — 把最小化 DSH 暴露成一个 HTTP 问数/操作接口。
 *
 * 路由（挂在 dsh-host-webserver 上，auth:'anonymous' + 自带 Bearer token 校验）：
 *   GET  /health   -> { ok, tools, provider, model }
 *   POST /ask      -> body {q, session_id?, instruction?} => { answer, session_id, turns, elapsed_ms }
 *
 * 每次 /ask 创建一个普通 root session（ctx.agents.create + followup），等 agent idle，
 * 取最后一条非空 assistant 文本作为答案。同一 session_id 复用同一 agent，可多轮追问。
 *
 * 设计约束：不注册任何模型可见工具；能力面完全由 profile 里已有的 skill/web_fetch 决定。
 */
import { randomUUID } from 'node:crypto'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import z from '@deepseek-ai/schemastery'

export const name = 'ask-http'
export const inject = ['webServer', 'agents']

export const Config = z.object({
  /** /ask 路径 */
  path: z.string().default('/ask'),
  /** /health 路径 */
  healthPath: z.string().default('/health'),
  /** 允许的 Bearer token；为空表示只允许 loopback 且不带鉴权 */
  tokens: z.array(z.string()).default([]),
  /** 模型路由 */
  provider: z.string().default('local-jsd-flash-next'),
  model: z.string().default('qwen3.8-flash-next-iq3_xxs'),
  /** 新建 session 的工作目录（决定 skills 的项目级发现根） */
  workspaceRoot: z.string().default(process.cwd()),
  /** 单次请求等待 agent idle 的上限（毫秒） */
  maxWaitMs: z.number().default(240000),
  /** 并发上限 */
  maxConcurrent: z.number().default(2),
  /** 每个 service agent 的工具白名单；空数组表示沿用 profile 的工具面 */
  allowTools: z.array(z.string()).default([]),
  /** 是否在响应里带上工具调用轨迹 */
  includeTrace: z.boolean().default(true),
})

function json(res, status, body) {
  const text = JSON.stringify(body, null, 0)
  res.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'content-length': Buffer.byteLength(text),
    'cache-control': 'no-store',
  })
  res.end(text)
}

async function readBody(req, limitBytes) {
  const chunks = []
  let size = 0
  for await (const chunk of req) {
    size += chunk.length
    if (size > limitBytes) throw new Error('请求体过大')
    chunks.push(chunk)
  }
  return Buffer.concat(chunks).toString('utf8')
}

function isLoopback(addr) {
  if (!addr) return false
  const a = addr.replace(/^::ffff:/i, '')
  return a === '::1' || a.startsWith('127.')
}

export function apply(ctx, config) {
  /** sessionId(对外) -> { handle, texts, turns, off } */
  const sessions = new Map()
  let live = 0

  const authorized = (req) => {
    if (config.tokens.length === 0) return isLoopback(req.socket?.remoteAddress)
    const header = req.headers['authorization'] ?? ''
    const bearer = String(header).startsWith('Bearer ') ? String(header).slice(7).trim() : ''
    const xApiKey = String(req.headers['x-api-key'] ?? '').trim()
    return config.tokens.includes(bearer) || config.tokens.includes(xApiKey)
  }

  const runTurn = async (externalId, prompt) => {
    const started = Date.now()
    let rec = sessions.get(externalId)
    if (rec === undefined) {
      const sessionId = `http-${randomUUID()}`
      rec = { texts: [], turns: 0, tools: [], handle: null }
      rec.handle = await ctx.agents.create({
        sessionId,
        meta: { cwd: config.workspaceRoot },
        agentOptions: { provider: config.provider, model: config.model },
        setup: config.allowTools.length > 0
          ? async (agentCtx) => { agentCtx.tools.restrict({ allow: config.allowTools }) }
          : undefined,
      })
      rec.off = ctx.on('session/event', (session, event) => {
        if (session.id !== rec.handle.agent.session.id) return
        if (event.type === 'assistant/message') {
          const text = (event.data.message.content ?? [])
            .filter((b) => b.type === 'text')
            .map((b) => b.text)
            .join('')
          if (text.trim() !== '') rec.texts.push(text)
        } else if (event.type === 'tool/call') {
          rec.tools.push(event.data.name)
        } else if (event.type === 'turn/end') {
          rec.turns += 1
        }
      })
      sessions.set(externalId, rec)
    }

    const agent = rec.handle.agent
    agent.followup(createUserMessage({
      content: [{ type: 'text', text: prompt }],
      source: { kind: 'user' },
    }))

    let timer
    const timeout = new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error(`等待模型完成超时（${config.maxWaitMs}ms）`)), config.maxWaitMs)
    })
    try {
      await Promise.race([agent.whenIdle(), timeout])
    } finally {
      clearTimeout(timer)
    }

    const answer = rec.texts.length > 0 ? rec.texts[rec.texts.length - 1] : ''
    return {
      answer,
      session_id: externalId,
      turns: rec.turns,
      elapsed_ms: Date.now() - started,
      ...(config.includeTrace ? { tools: rec.tools } : {}),
    }
  }

  ctx.effect(() => ctx.webServer.register({
    kind: 'exact',
    path: config.healthPath,
    auth: 'anonymous',
    handler: async (req, res) => {
      if (!authorized(req)) return json(res, 401, { ok: false, error: 'unauthorized' })
      return json(res, 200, {
        ok: true,
        provider: config.provider,
        model: config.model,
        sessions: sessions.size,
        live,
        maxConcurrent: config.maxConcurrent,
      })
    },
  }))

  ctx.effect(() => ctx.webServer.register({
    kind: 'exact',
    path: config.path,
    auth: 'anonymous',
    handler: async (req, res) => {
      if (!authorized(req)) return json(res, 401, { ok: false, error: 'unauthorized' })
      if (req.method !== 'POST') return json(res, 405, { ok: false, error: '只用 POST' })
      if (live >= config.maxConcurrent) return json(res, 429, { ok: false, error: '并发已满' })
      let payload
      try {
        payload = JSON.parse(await readBody(req, 64 * 1024))
      } catch (error) {
        return json(res, 400, { ok: false, error: `请求体不是合法 JSON：${error.message}` })
      }
      const q = typeof payload.q === 'string' ? payload.q.trim() : ''
      if (q === '') return json(res, 400, { ok: false, error: '缺少 q' })
      const instruction = typeof payload.instruction === 'string' ? payload.instruction.trim() : ''
      const externalId = typeof payload.session_id === 'string' && payload.session_id !== ''
        ? payload.session_id
        : randomUUID()

      live += 1
      try {
        const result = await runTurn(externalId, instruction === '' ? q : `${instruction}\n\n问题：${q}`)
        return json(res, 200, { ok: true, ...result })
      } catch (error) {
        return json(res, 500, { ok: false, error: error?.message ?? String(error), session_id: externalId })
      } finally {
        live -= 1
      }
    },
  }))

  ctx.effect(() => () => {
    for (const rec of sessions.values()) {
      try { rec.off?.() } catch { /* 忽略 */ }
      try { rec.handle?.dispose() } catch { /* 忽略 */ }
    }
    sessions.clear()
  })

  ctx.logger.info(`ask-http: ${config.path} 已注册（provider=${config.provider} model=${config.model} workspace=${config.workspaceRoot}）`)
}
