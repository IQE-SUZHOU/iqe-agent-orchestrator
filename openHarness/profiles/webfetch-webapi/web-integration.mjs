/**
 * web-integration.mjs — 让"别的应用的 Web 前端"直接调这个最小化 DSH。
 *
 * 只在 dsh-host-webserver 上注册路由与 upgrade，不依赖任何 web-app / client-ui 插件。
 *
 *   GET  /health                 健康检查（也用来探 CORS 头）
 *   POST /ask                    {q, session_id?, instruction?} -> {ok, answer, ...}
 *   POST /ask/stream             同上，SSE：meta / delta / reasoning / tool / usage / done / error
 *   POST /v1/chat/completions    OpenAI 兼容（stream true/false），给 Dify / Open WebUI / 任意 SDK 当模型用
 *   GET  /v1/models              OpenAI 兼容的模型清单（很多前端接供应商时会先调这个）
 *   WS   /ws                     {"type":"ask","q":"...","session_id":"..."} -> 同上事件流
 *   OPTIONS <以上>               CORS 预检
 *
 * 鉴权：Bearer token（或 x-api-key / OpenAI SDK 的 apiKey）；tokens 为空时退化为"仅 loopback 免鉴权"。
 * 跨源：allowOrigins 必须是显式白名单；命中才回 Access-Control-Allow-Origin。
 *       预检不带 Authorization 头，所以 OPTIONS 必须在鉴权之前放行。
 *
 * 注意：SSE 与 gzip 不兼容（webserver 的 compression 会缓冲），本 profile 要设 compression: none。
 */
import { randomUUID } from 'node:crypto'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import z from '@deepseek-ai/schemastery'

export const name = 'web-integration'
export const inject = ['webServer', 'agents']

export const Config = z.object({
  askPath: z.string().default('/ask'),
  streamPath: z.string().default('/ask/stream'),
  completionsPath: z.string().default('/v1/chat/completions'),
  modelsPath: z.string().default('/v1/models'),
  healthPath: z.string().default('/health'),
  wsPath: z.string().default('/ws'),
  /** 是否启用 WebSocket 路由（关掉就纯 HTTP） */
  enableWs: z.boolean().default(true),
  /** Bearer token 白名单；为空 = 只允许 loopback 且免鉴权 */
  tokens: z.array(z.string()).default([]),
  /** 允许跨源的前端 Origin，精确匹配（scheme://host:port）。空数组 = 禁止一切跨源 */
  allowOrigins: z.array(z.string()).default([]),
  provider: z.string().default('local-jsd-flash-next'),
  model: z.string().default('qwen3.8-flash-next-iq3_xxs'),
  /** 新建 session 的工作目录（决定项目级 skills 的发现根） */
  workspaceRoot: z.string().default(process.cwd()),
  maxWaitMs: z.number().default(300000),
  maxConcurrent: z.number().default(2),
  /** 对外暴露的"模型名"清单（OpenAI /v1/models 用；实际路由仍用 provider/model） */
  servedModels: z.array(z.string()).default([]),
  /** 工具白名单；空数组 = 沿用 profile 的工具面 */
  allowTools: z.array(z.string()).default([]),
  /** 是否在 SSE 里推 reasoning 增量 */
  includeReasoning: z.boolean().default(true),
  /** SSE 心跳间隔（毫秒），0 = 关闭 */
  heartbeatMs: z.number().default(10000),
})

function isLoopback(addr) {
  if (!addr) return false
  const a = String(addr).replace(/^::ffff:/i, '')
  return a === '::1' || a.startsWith('127.')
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

export function apply(ctx, config) {
  /** 对外 session id -> { handle, texts, tools, turns, off, agent } */
  const sessions = new Map()
  let live = 0

  const models = config.servedModels.length > 0 ? config.servedModels : [config.model]

  const authorized = (req) => {
    if (config.tokens.length === 0) return isLoopback(req.socket?.remoteAddress)
    const header = String(req.headers['authorization'] ?? '')
    const bearer = header.startsWith('Bearer ') ? header.slice(7).trim() : ''
    return config.tokens.includes(bearer) || config.tokens.includes(String(req.headers['x-api-key'] ?? '').trim())
  }

  /**
   * WebSocket 升级专用鉴权：浏览器原生 WebSocket 无法携带 Authorization 头，
   * 因此升级请求额外接受 `?token=xxx`（只放开给 upgrade，HTTP 接口不变，避免 token 出现在普通访问日志里）。
   * 浏览器场景下真正的第一道防线仍是 Origin 白名单。
   */
  const authorizedUpgrade = (req) => {
    if (authorized(req)) return true
    if (config.tokens.length === 0) return false
    try {
      const q = new URL(String(req.url ?? ''), 'http://placeholder').searchParams.get('token') ?? ''
      return config.tokens.includes(q.trim())
    } catch {
      return false
    }
  }

  /** 命中白名单才发 CORS 头；同时永远 Vary: Origin */
  const corsOrigin = (req) => {
    const origin = String(req.headers.origin ?? '')
    if (origin === '') return null
    if (!config.allowOrigins.includes(origin)) return null
    const headers = {
      'access-control-allow-origin': origin,
      'access-control-allow-credentials': 'false',
      vary: 'Origin',
    }
    if (String(req.headers['access-control-request-private-network'] ?? '') === 'true') {
      headers['access-control-allow-private-network'] = 'true'
    }
    return headers
  }

  const send = (res, status, body, req) => {
    const text = JSON.stringify(body)
    const headers = { 'content-type': 'application/json; charset=utf-8', 'content-length': Buffer.byteLength(text), 'cache-control': 'no-store' }
    const cors = corsOrigin(req)
    res.writeHead(status, { ...headers, ...(cors ?? {}) })
    res.end(text)
  }

  /** 预检：不带凭据，必须在鉴权之前处理 */
  const preflight = (req, res) => {
    if (req.method !== 'OPTIONS') return false
    const cors = corsOrigin(req)
    if (cors === null) {
      res.writeHead(403, { 'content-length': '0', vary: 'Origin', 'cache-control': 'no-store' })
      res.end()
      return true
    }
    res.writeHead(204, {
      ...cors,
      'access-control-allow-methods': 'POST, GET, OPTIONS',
      'access-control-allow-headers': 'authorization, content-type, x-api-key, x-session-id',
      'access-control-max-age': '600',
      'cache-control': 'no-store',
    })
    res.end()
    return true
  }

  const sseHead = (req, res) => {
    res.writeHead(200, {
      'content-type': 'text/event-stream; charset=utf-8',
      'cache-control': 'no-cache, no-transform',
      connection: 'keep-alive',
      'x-accel-buffering': 'no',
      ...(corsOrigin(req) ?? {}),
    })
    res.flushHeaders?.()
  }

  const sseWrite = (res, event, data) => {
    res.write(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`)
  }

  /**
   * 跑一轮。emit(event, payload) 用来推增量；返回最终结果对象。
   * event 取值：meta / delta / reasoning / tool / usage / done / error
   */
  const runTurn = async (externalId, prompt, emit = () => {}) => {
    const started = Date.now()
    let rec = sessions.get(externalId)
    if (rec === undefined) {
      rec = { texts: [], tools: [], turns: 0, usage: null, handle: null, off: null }
      rec.handle = await ctx.agents.create({
        sessionId: `web-${randomUUID()}`,
        meta: { cwd: config.workspaceRoot },
        agentOptions: { provider: config.provider, model: config.model },
        setup: (agentCtx) => {
          if (config.allowTools?.length > 0) agentCtx.tools.restrict({ allow: config.allowTools })
        },
      })
      const agent = rec.handle.agent
      rec.off = ctx.on('session/event', (session, event) => {
        if (session.id !== agent.session.id) return
        if (event.type === 'assistant/message') {
          const text = (event.data.message.content ?? []).filter((b) => b.type === 'text').map((b) => b.text).join('')
          if (text.trim() !== '') rec.texts.push(text)
        } else if (event.type === 'tool/call') {
          rec.tools.push(event.data.name)
          emit('tool', { name: event.data.name })
        } else if (event.type === 'turn/end') {
          rec.turns += 1
        }
      })
      // 逐 token 增量走这个进程内事件（headless 的推理输出用的也是它）
      ctx.on('agent/assistant-stream', ({ agent: subject, frame }) => {
        if (subject !== agent) return
        if (frame.type === 'start' || frame.type === 'end') return
        const chunk = frame.chunk
        if (chunk?.type === 'text-delta') emit('delta', { text: chunk.text })
        else if (chunk?.type === 'reasoning-delta' && config.includeReasoning) emit('reasoning', { text: chunk.text })
        else if (chunk?.type === 'usage') { rec.usage = chunk.usage; emit('usage', chunk.usage) }
      })
      sessions.set(externalId, rec)
      emit('meta', { session_id: externalId, provider: config.provider, model: config.model, new_session: true })
    } else {
      emit('meta', { session_id: externalId, provider: config.provider, model: config.model, new_session: false })
    }

    const agent = rec.handle.agent
    agent.followup(createUserMessage({ content: [{ type: 'text', text: prompt }], source: { kind: 'user' } }))

    let timer
    const timeout = new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error(`等待模型完成超时（${config.maxWaitMs}ms）`)), config.maxWaitMs)
    })
    try {
      await Promise.race([agent.whenIdle(), timeout])
    } finally {
      clearTimeout(timer)
    }

    return {
      answer: rec.texts.length > 0 ? rec.texts[rec.texts.length - 1] : '',
      session_id: externalId,
      turns: rec.turns,
      elapsed_ms: Date.now() - started,
      tools: rec.tools,
      usage: rec.usage,
    }
  }

  /** 包一层并发闸 */
  const withSlot = async (fn) => {
    if (live >= config.maxConcurrent) {
      return { ok: false, status: 429, error: '并发已满', payload: { ok: false, error: '并发已满' } }
    }
    live += 1
    try {
      return await fn()
    } finally {
      live -= 1
    }
  }

  // ── 路由 ────────────────────────────────────────────────────────────
  const guard = (req, res) => {
    if (preflight(req, res)) return false
    if (!authorized(req)) {
      send(res, 401, { ok: false, error: 'unauthorized' }, req)
      return false
    }
    return true
  }

  ctx.effect(() => ctx.webServer.register({
    kind: 'exact', path: config.healthPath, auth: 'anonymous',
    handler: async (req, res) => {
      if (!guard(req, res)) return
      send(res, 200, {
        ok: true, provider: config.provider, model: config.model, models,
        sessions: sessions.size, live, maxConcurrent: config.maxConcurrent,
        endpoints: [config.askPath, config.streamPath, config.completionsPath, config.modelsPath, ...(config.enableWs ? [config.wsPath] : [])],
        allow_origins: config.allowOrigins,
      }, req)
    },
  }))

  ctx.effect(() => ctx.webServer.register({
    kind: 'exact', path: config.askPath, auth: 'anonymous',
    handler: async (req, res) => {
      if (!guard(req, res)) return
      if (req.method !== 'POST') return send(res, 405, { ok: false, error: '只用 POST' }, req)
      let payload
      try { payload = JSON.parse(await readBody(req, 64 * 1024)) } catch (e) {
        return send(res, 400, { ok: false, error: `请求体不是合法 JSON：${e.message}` }, req)
      }
      const q = typeof payload.q === 'string' ? payload.q.trim() : ''
      if (q === '') return send(res, 400, { ok: false, error: '缺少 q' }, req)
      const externalId = typeof payload.session_id === 'string' && payload.session_id !== '' ? payload.session_id : randomUUID()
      const instruction = typeof payload.instruction === 'string' ? payload.instruction.trim() : ''
      const out = await withSlot(async () => {
        try {
          return { status: 200, payload: { ok: true, ...(await runTurn(externalId, instruction === '' ? q : `${instruction}\n\n问题：${q}`)) } }
        } catch (e) {
          return { status: 500, payload: { ok: false, error: e?.message ?? String(e), session_id: externalId } }
        }
      })
      send(res, out.status, out.payload, req)
    },
  }))

  ctx.effect(() => ctx.webServer.register({
    kind: 'exact', path: config.streamPath, auth: 'anonymous',
    handler: async (req, res) => {
      if (!guard(req, res)) return
      if (req.method !== 'POST') {
        res.writeHead(405, { 'content-length': '0', ...(corsOrigin(req) ?? {}) })
        return res.end()
      }
      let payload
      try { payload = JSON.parse(await readBody(req, 64 * 1024)) } catch { payload = null }
      const q = typeof payload?.q === 'string' ? payload.q.trim() : ''
      if (q === '') return send(res, 400, { ok: false, error: '缺少 q' }, req)
      const externalId = typeof payload.session_id === 'string' && payload.session_id !== '' ? payload.session_id : randomUUID()

      if (live >= config.maxConcurrent) return send(res, 429, { ok: false, error: '并发已满' }, req)
      live += 1
      sseHead(req, res)
      const heartbeat = config.heartbeatMs > 0
        ? setInterval(() => res.write(': ping\n\n'), config.heartbeatMs)
        : null
      try {
        const result = await runTurn(externalId, q, (event, data) => sseWrite(res, event, data))
        sseWrite(res, 'done', result)
      } catch (e) {
        sseWrite(res, 'error', { error: e?.message ?? String(e), session_id: externalId })
      } finally {
        if (heartbeat) clearInterval(heartbeat)
        live -= 1
        res.end()
      }
    },
  }))

  /** dsh 的 usage → OpenAI 的 usage（Dify / Open WebUI 会显示这个） */
  const openaiUsage = (u) => ({
    prompt_tokens: u?.inputTokens ?? 0,
    completion_tokens: u?.outputTokens ?? 0,
    total_tokens: u?.totalTokens ?? 0,
    prompt_tokens_details: { cached_tokens: u?.cacheReadTokens ?? 0 },
  })

  /** OpenAI 兼容的分片信封 */
  const openaiChunk = (id, created, model, delta, finish = null) => ({
    id, object: 'chat.completion.chunk', created, model,
    choices: [{ index: 0, delta, finish_reason: finish }],
  })

  ctx.effect(() => ctx.webServer.register({
    kind: 'exact', path: config.completionsPath, auth: 'anonymous',
    handler: async (request, res) => {
      if (!guard(request, res)) return
      if (request.method !== 'POST') return send(res, 405, { error: { message: '只用 POST', type: 'invalid_request_error' } }, request)
      let body
      try { body = JSON.parse(await readBody(request, 256 * 1024)) } catch (e) {
        return send(res, 400, { error: { message: `请求体不是合法 JSON：${e.message}`, type: 'invalid_request_error' } }, request)
      }
      const messages = Array.isArray(body.messages) ? body.messages : []
      const lastUser = [...messages].reverse().find((m) => m?.role === 'user')
      const text = typeof lastUser?.content === 'string'
        ? lastUser.content
        : Array.isArray(lastUser?.content)
          ? lastUser.content.filter((p) => p?.type === 'text').map((p) => p.text).join('')
          : ''
      const system = messages.filter((m) => m?.role === 'system' || m?.role === 'developer')
        .map((m) => (typeof m.content === 'string' ? m.content : '')).filter(Boolean).join('\n')
      const q = text.trim()
      if (q === '') return send(res, 400, { error: { message: 'messages 里没有 user 内容', type: 'invalid_request_error' } }, request)
      const externalId = String(body.user ?? request.headers['x-session-id'] ?? '').trim() || randomUUID()
      const prompt = system === '' ? q : `${system}\n\n问题：${q}`
      const id = `chatcmpl-${randomUUID()}`
      const created = Math.floor(Date.now() / 1000)
      const modelName = typeof body.model === 'string' && body.model !== '' ? body.model : config.model

      if (body.stream !== true) {
        const out = await withSlot(async () => {
          try { return { ok: true, result: await runTurn(externalId, prompt) } } catch (e) { return { ok: false, error: e?.message ?? String(e) } }
        })
        if (!out.ok) return send(res, 500, { error: { message: out.error, type: 'server_error' } }, request)
        return send(res, 200, {
          id, object: 'chat.completion', created, model: modelName,
          choices: [{ index: 0, message: { role: 'assistant', content: out.result.answer }, logprobs: null, finish_reason: 'stop' }],
          usage: openaiUsage(out.result.usage),
          dsh: { session_id: out.result.session_id, turns: out.result.turns, tools: out.result.tools, elapsed_ms: out.result.elapsed_ms },
        }, request)
      }

      if (live >= config.maxConcurrent) return send(res, 429, { error: { message: '并发已满', type: 'rate_limit_error' } }, request)
      live += 1
      sseHead(request, res)
      const heartbeat = config.heartbeatMs > 0 ? setInterval(() => res.write(': ping\n\n'), config.heartbeatMs) : null
      try {
        res.write(`data: ${JSON.stringify(openaiChunk(id, created, modelName, { role: 'assistant', content: '' }))}\n\n`)
        let lastUsage = null
        const wantUsage = body?.stream_options?.include_usage === true
        const result = await runTurn(externalId, prompt, (event, data) => {
          if (event === 'delta') res.write(`data: ${JSON.stringify(openaiChunk(id, created, modelName, { content: data.text }))}\n\n`)
          else if (event === 'tool') res.write(`: tool ${data.name}\n\n`)
          else if (event === 'usage') lastUsage = data
        })
        res.write(`data: ${JSON.stringify(openaiChunk(id, created, modelName, {}, 'stop'))}\n\n`)
        if (wantUsage) res.write(`data: ${JSON.stringify({ id, object: 'chat.completion.chunk', created, model: modelName, choices: [], usage: openaiUsage(lastUsage) })}\n\n`)
        res.write('data: [DONE]\n\n')
      } catch (e) {
        res.write(`data: ${JSON.stringify({ error: { message: e?.message ?? String(e) } })}\n\n`)
        res.write('data: [DONE]\n\n')
      } finally {
        if (heartbeat) clearInterval(heartbeat)
        live -= 1
        res.end()
      }
    },
  }))

  ctx.effect(() => ctx.webServer.register({
    kind: 'exact', path: config.modelsPath, auth: 'anonymous',
    handler: async (request, res) => {
      if (!guard(request, res)) return
      send(res, 200, {
        object: 'list',
        data: models.map((m) => ({ id: m, object: 'model', created: 0, owned_by: `dsh:${config.provider}` })),
      }, request)
    },
  }))

  // ── WebSocket ───────────────────────────────────────────────────────
  if (config.enableWs) {
    let wss = null
    import('ws').then(({ WebSocketServer }) => {
      wss = new WebSocketServer({ noServer: true, maxPayload: 256 * 1024 })
      wss.on('connection', (socket, request) => {
        socket.send(JSON.stringify({ type: 'hello', endpoints: [config.askPath, config.streamPath, config.completionsPath], provider: config.provider, model: config.model }))
        socket.on('message', async (raw) => {
          let msg
          try { msg = JSON.parse(String(raw)) } catch { return socket.send(JSON.stringify({ type: 'error', error: '不是合法 JSON' })) }
          if (msg?.type !== 'ask') return socket.send(JSON.stringify({ type: 'error', error: '只用 {"type":"ask", ...}' }))
          const q = typeof msg.q === 'string' ? msg.q.trim() : ''
          if (q === '') return socket.send(JSON.stringify({ type: 'error', error: '缺少 q' }))
          if (live >= config.maxConcurrent) return socket.send(JSON.stringify({ type: 'error', error: '并发已满' }))
          live += 1
          const externalId = typeof msg.session_id === 'string' && msg.session_id !== '' ? msg.session_id : randomUUID()
          try {
            const result = await runTurn(externalId, q, (event, data) => {
              if (socket.readyState === 1) socket.send(JSON.stringify({ type: event, ...data, session_id: externalId }))
            })
            if (socket.readyState === 1) socket.send(JSON.stringify({ type: 'done', ...result }))
          } catch (e) {
            if (socket.readyState === 1) socket.send(JSON.stringify({ type: 'error', error: e?.message ?? String(e), session_id: externalId }))
          } finally {
            live -= 1
          }
        })
      })
      ctx.effect(() => ctx.webServer.registerUpgrade({
        path: config.wsPath,
        auth: 'anonymous',
        handler: async (request, socket, head) => {
          if (!authorizedUpgrade(request)) {
            socket.write('HTTP/1.1 401 Unauthorized\r\n\r\n')
            return socket.destroy()
          }
          const origin = String(request.headers.origin ?? '')
          if (origin !== '' && !config.allowOrigins.includes(origin)) {
            socket.write('HTTP/1.1 403 Forbidden\r\n\r\n')
            return socket.destroy()
          }
          wss.handleUpgrade(request, socket, head, (ws) => wss.emit('connection', ws, request))
        },
      }))
      ctx.logger.info(`web-integration: HTTP ${config.askPath} ${config.streamPath} ${config.completionsPath} ${config.modelsPath} + WS ${config.wsPath}（allowOrigins=${config.allowOrigins.join(',') || '（禁止跨源）'}）`)
    }).catch((error) => ctx.logger.warn(`web-integration: WebSocket 未启用（ws 不可用：${error.message}）`))
  }

  ctx.effect(() => () => {
    for (const rec of sessions.values()) {
      try { rec.off?.() } catch { /* 忽略 */ }
      try { rec.handle?.dispose() } catch { /* 忽略 */ }
    }
    sessions.clear()
  })

  if (!config.enableWs) {
    ctx.logger.info(`web-integration: HTTP ${config.askPath} ${config.streamPath} ${config.completionsPath} ${config.modelsPath}（allowOrigins=${config.allowOrigins.join(',') || '（禁止跨源）'}）`)
  }
}
