/**
 * web-integration.mjs — 让"别的应用的 Web 前端"直接调这个最小化 DSH。
 *
 * 只在 dsh-host-webserver 上注册路由与 upgrade，不依赖任何 web-app / client-ui 插件。
 *
 *   GET  /health                 健康检查（也用来探 CORS 头）
 *   POST /ask                    {q, session_id?, model?, instruction?} -> {ok, answer, ...}
 *   POST /ask/stream             同上，SSE：meta / delta / reasoning / tool / usage / done / error
 *
 * model（可选）：本轮点名用 provider 里的哪一份模型（IQE 网关上就是「设置 → 模型」里的池名）。
 *   缺省用启动配置的 config.model。**该名字必须已在该 provider 的 models 清单里声明**
 *   （profile 会在启动期按 DSH_IQE_MODELS 生成清单），否则 DSH 报 UNKNOWN_MODEL——
 *   这里把它翻成一句能操作的话，而不是把内部错误直接丢给页面。
 *   同一个 session_id 换模型 = 服务端上下文重开：旧 agent 绑的是旧模型，留着只会两边不一致。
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
   * 把「模型没声明」翻成能操作的一句话。
   *
   * DSH 的模型目录来自 provider 的 models 清单：名字不在里面，创建会话就直接失败
   * （UNKNOWN_MODEL）。启动期装配一次，之后由 model-catalog-sync 插件按网关实况热更新
   * （同目录 model-catalog-sync.mjs）。这个错对用户毫无意义，对运维却是关键信息，
   * 所以两件事都要说清楚：这个模型没被本助手声明，以及怎么让它出现。
   */
  const modelHint = (wanted, error) => {
    const raw = error?.message ?? String(error)
    if (/UNKNOWN_MODEL|no configured model/i.test(raw)) {
      return `助手没有声明模型「${wanted}」：模型目录由 model-catalog-sync 按 IQE 已发布模型池热同步（每 15 秒一轮），稍等一下再试；迟迟不出现就看助手日志里的 [model-catalog-sync] 同步行（启动期的目录来自 scripts/start-webapi-iqe.sh 的 DSH_IQE_MODELS）。`
    }
    return `无法用模型「${wanted}」建会话：${raw}`
  }

  /**
   * 跑一轮。emit(event, payload) 用来推增量；返回最终结果对象。
   * event 取值：meta / delta / reasoning / tool / usage / done / error
   */
  const runTurn = async (externalId, prompt, emit = () => {}, requestedModel = '', signal = null) => {
    const started = Date.now()
    let sawTextDelta = false
    const wanted = (typeof requestedModel === 'string' ? requestedModel.trim() : '') || config.model
    let rec = sessions.get(externalId)

    // 换模型：旧 agent 绑着旧模型，继续用它等于「界面上选了 A、实际跑的 B」。
    // 直接丢掉重开——代价是这段上下文重开一次，页面靠 meta.new_session 说清楚。
    if (rec !== undefined && rec.model !== wanted) {
      try { rec.off?.() } catch { /* 忽略 */ }
      try { rec.handle?.dispose() } catch { /* 忽略 */ }
      sessions.delete(externalId)
      rec = undefined
    }

    if (rec === undefined) {
      rec = { texts: [], tools: [], turns: 0, usage: null, handle: null, off: null, model: wanted, lastError: null }
      try {
        rec.handle = await ctx.agents.create({
          sessionId: `web-${randomUUID()}`,
          meta: { cwd: config.workspaceRoot },
          agentOptions: { provider: config.provider, model: wanted },
          setup: (agentCtx) => {
            if (config.allowTools?.length > 0) agentCtx.tools.restrict({ allow: config.allowTools })
          },
        })
      } catch (e) {
        // 建不起来就别在半路留一条空记录：下一次请求应当重新试，而不是撞上一条坏的
        throw new Error(modelHint(wanted, e))
      }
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
          // 这一轮**为什么**结束就写在 turn/end 上。kind=error 时里面是失败原文（模型名不在池里、
          // 上游 400……）。这里以前只数轮数，于是这类错传到页面上只剩一片空白。
          const reason = event.data?.reason
          if (reason?.kind === 'error') rec.lastError = String(reason.error?.message ?? reason.error ?? '本轮出错')
        }
      })
      // 逐 token 增量走这个进程内事件（headless 的推理输出用的也是它）
      ctx.on('agent/assistant-stream', ({ agent: subject, frame }) => {
        if (subject !== agent) return
        if (frame.type === 'start' || frame.type === 'end') return
        const chunk = frame.chunk
        if (chunk?.type === 'text-delta') { sawTextDelta = true; emit('delta', { text: chunk.text }) }
        else if (chunk?.type === 'reasoning-delta' && config.includeReasoning) emit('reasoning', { text: chunk.text })
        else if (chunk?.type === 'usage') { rec.usage = chunk.usage; emit('usage', chunk.usage) }
      })
      sessions.set(externalId, rec)
      emit('meta', { session_id: externalId, provider: config.provider, model: rec.model, new_session: true })
    } else {
      emit('meta', { session_id: externalId, provider: config.provider, model: rec.model, new_session: false })
    }

    const agent = rec.handle.agent
    rec.lastError = null // 只看本轮：上一轮的失败不该拖到这一轮来算
    agent.followup(createUserMessage({ content: [{ type: 'text', text: prompt }], source: { kind: 'user' } }))

    let timer
    let onGone = null
    const timeout = new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error(`等待模型完成超时（${config.maxWaitMs}ms）`)), config.maxWaitMs)
    })
    // 第三根线不是计时器，它等的是「对端没了」。为什么要它：这一轮没人听了还会一路跑到
    // maxWaitMs，而本机只有一路并发——于是下一个想问的人只能看见「并发已满」。
    const gone = signal === null ? null : new Promise((_, reject) => {
      onGone = () => reject(new Error('客户端已断开'))
      if (signal.aborted) onGone()
      else signal.addEventListener('abort', onGone, { once: true })
    })
    try {
      await Promise.race([agent.whenIdle(), timeout, ...(gone === null ? [] : [gone])])
    } catch (error) {
      // 超时与断线都当场把这一轮停掉。原来这里只把错误抛出去，agent 还在跑：槽和引擎被一个
      // 没人听的轮次占着，直到它自己跑完——这就是「助手正在处理另一个问题（单路并发）」的来历。
      // cancel 只停这一轮，会话与上下文留着，下一次提问接着问。
      try { agent.cancel({ kind: 'hook', reason: signal !== null && signal.aborted ? 'client-gone' : 'wait-timeout' }) } catch { /* 忽略 */ }
      throw error
    } finally {
      clearTimeout(timer)
      if (onGone !== null) signal.removeEventListener('abort', onGone)
    }

    if (rec.lastError !== null) {
      // 失败原文交回页面。网关本来就写得很可操作（「不在模型池里，可写 iqe-active 或：…」），
      // 吞掉它等于让用户对着一片空白猜——实测就是这个形状：HTTP 200、0.05s、done 里没有答案。
      // 例外：这个名字助手侧没声明时，pi-ai 的原话是英文 jargon
      // （pi-ai provider "iqe-llm" has no configured model "X"），页面上没人能从它推出
      // 「是聊天页选的那一份没同步过来」；这一类换成 modelHint 那句能操作的话。
      if (/UNKNOWN_MODEL|no configured model/i.test(rec.lastError)) {
        throw new Error(modelHint(wanted, new Error(rec.lastError)))
      }
      throw new Error(`本轮出错：${rec.lastError}`)
    }

    const answer = rec.texts.length > 0 ? rec.texts[rec.texts.length - 1] : ''
    // 安全网：整轮没有任何逐字增量到达过（在中止过的会话上实测到过：模型答了、会话日志里有正文，
    // 但 agent/assistant-stream 只发来了 usage/finish）。只回 done 的话页面会一片空白。
    // 把正文补成一帧增量，页面至少能把答案显示出来；正常逐字流不会走到这一支。
    if (answer !== '' && !sawTextDelta) emit('delta', { text: answer })

    return {
      answer,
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

  /**
   * 把「客户端没了」翻译成 AbortController。
   *
   * 为什么挂在 res 的 close 而不是 req 的 error：`res.on('close')` 是 Node 里对「这条响应
   * 不会再被读了」最可靠的信号（浏览器关掉页面、中继被 Ctrl-C、网络半路断，都走它）。
   * 响应正常写完也会触发一次，那时这一轮已经settled，所以这个 signal 只是没人再按它。
   */
  const clientGoneSignal = (res) => {
    const controller = new AbortController()
    res.once('close', () => controller.abort())
    return controller.signal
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
      const model = typeof payload.model === 'string' ? payload.model.trim() : ''
      const clientGone = clientGoneSignal(res)
      const out = await withSlot(async () => {
        try {
          return { status: 200, payload: { ok: true, ...(await runTurn(externalId, instruction === '' ? q : `${instruction}\n\n问题：${q}`, () => {}, model, clientGone)) } }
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
      const model = typeof payload?.model === 'string' ? payload.model.trim() : ''

      if (live >= config.maxConcurrent) return send(res, 429, { ok: false, error: '并发已满' }, req)
      live += 1
      const clientGone = clientGoneSignal(res)
      sseHead(req, res)
      const startedAt = Date.now()
      const heartbeat = config.heartbeatMs > 0
        ? setInterval(() => res.write(': ping\n\n'), config.heartbeatMs)
        : null
      let outcome = '完成'
      try {
        const result = await runTurn(externalId, q, (event, data) => sseWrite(res, event, data), model, clientGone)
        sseWrite(res, 'done', result)
      } catch (e) {
        outcome = `中止：${e?.message ?? String(e)}`
        sseWrite(res, 'error', { error: e?.message ?? String(e), session_id: externalId })
      } finally {
        if (heartbeat) clearInterval(heartbeat)
        live -= 1
        // 每一轮都留一行账。为什么值得：这次「等待模型完成超时」的排查里，助手侧一行都没有，
        // 只能从对面（中继）的记账反推这一轮到底是在跑还是卡着。
        process.stderr.write(`[web-integration] 这一轮结束：会话=${externalId} 结果=${outcome} 用时=${((Date.now() - startedAt) / 1000).toFixed(1)}s 在跑=${live}/${config.maxConcurrent}\n`)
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
        const clientGone = clientGoneSignal(res)
        const out = await withSlot(async () => {
          try { return { ok: true, result: await runTurn(externalId, prompt, () => {}, '', clientGone) } } catch (e) { return { ok: false, error: e?.message ?? String(e) } }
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
      const clientGone = clientGoneSignal(res)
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
        }, '', clientGone)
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
          const model = typeof msg.model === 'string' ? msg.model.trim() : ''
          try {
            const result = await runTurn(externalId, q, (event, data) => {
              if (socket.readyState === 1) socket.send(JSON.stringify({ type: event, ...data, session_id: externalId }))
            }, model)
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
