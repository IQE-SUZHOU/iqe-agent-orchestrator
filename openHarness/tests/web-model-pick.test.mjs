/**
 * web-model-pick.test.mjs — 钉住「聊天页点名的那一份，助手真的跑那一份」。
 *
 * 来历：聊天页新增了模型选择器（`POST /api/chat` 多一个可选 `model`）。这条链有三层，
 * 每层各自成立不代表串起来成立：编排层转发了、网关认了，但助手侧建会话时拿到的
 * 可能仍是它自己的启动配置（`DSH_LLM_MODEL`）——那样界面上选 A、实际跑 B，
 * 比不选更糟。这里只测助手侧那一环（不联网、不起 dsh 进程，用假 ctx 驱动真的路由）：
 *   1. `model` 落到 `agentOptions.model`，`meta` 帧里回报的也是它；
 *   2. 不点名 / 点名为 `null` → 用启动配置，不掺猜测；
 *   3. 同一会话换模型 → 旧 agent 被 dispose（旧 agent 绑着旧模型，接着用等于骗界面），
 *      并且靠 `meta.new_session` 把「上下文重开了」告诉页面；
 *   4. 名字助手侧没声明时，页面上看到的是那句能操作的话，不是 pi-ai 的英文 jargon；
 *      而别的失败（上游 400 之类）**保留原话**——这条是上一轮的教训，不能反过来吞掉。
 */
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { EventEmitter } from 'node:events'
import { Readable } from 'node:stream'

import { apply, Config } from '../profiles/webfetch-webapi/web-integration.mjs'

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

/**
 * 假网关。助手「现问一次网关」用的就是 globalThis.fetch——测试必须把它掐在本地，
 * 不然这条测试会真去打本机 8080 上那个编排层，测的就不是这一件事了。
 * state.models = null 表示「这个实例还没发布过任何一代模型池」（网关回 503）。
 */
function stubGateway(state) {
  globalThis.fetch = async () => {
    state.calls += 1
    if (state.models === null) {
      return { ok: false, status: 503, json: async () => ({ detail: '还没发布过任何一代 LLM 配置：网关没有目录' }) }
    }
    return { ok: true, status: 200, json: async () => ({ data: state.models.map((id) => ({ id })) }) }
  }
  return state
}

/** 会跑、会停、并把「这一轮为什么结束」交出来的 agent 替身。 */
function harness(opts = { gateway: null, refresh: true }) {
  const gateway = stubGateway({ models: opts.gateway, calls: 0 })
  const rowUpdates = []
  const row = {
    options: { id: 'llm-pi-ai', config: { providers: { 'iqe-llm': { models: [{ id: 'iqe-active' }] } } } },
    async update(patch) { rowUpdates.push(patch); row.options.config = patch.config },
  }
  const routes = new Map()
  const listeners = new Map()
  const created = []
  let releaseIdle = null
  const ctx = {
    effect: (fn) => fn(),
    on: (event, cb) => {
      listeners.set(event, [...(listeners.get(event) ?? []), cb])
      return () => {}
    },
    logger: { info: () => {}, warn: () => {}, error: () => {} },
    webServer: {
      register: (route) => {
        routes.set(route.path, route.handler)
        return { close() {} }
      },
      registerUpgrade: (route) => {
        routes.set(route.path ?? 'upgrade', route)
        return { close() {} }
      },
    },
    loader: { entries: () => [row] },
    agents: {
      async create({ sessionId, agentOptions }) {
        const calls = { cancel: [], dispose: 0 }
        const agent = {
          session: { id: sessionId },
          status: 'running',
          followup: () => {},
          cancel: (cause) => { calls.cancel.push(cause) },
          // 这一轮结束由测试说了算：先让我把 turn/end 发出去，再放行。
          whenIdle: () => new Promise((resolve) => { releaseIdle = resolve }),
        }
        created.push({ sessionId, model: agentOptions?.model, provider: agentOptions?.provider, agent, calls })
        return { agent, dispose: () => { calls.dispose += 1 } }
      },
    },
  }
  apply(ctx, Config({
    provider: 'iqe-llm',
    model: 'iqe-active',
    maxWaitMs: 8_000,
    maxConcurrent: 1,
    heartbeatMs: 0,
    enableWs: false,
    modelCatalog: { gatewayBase: 'http://gateway.test/api/llm/gateway/v1' },
    ...(opts.refresh === false ? { refreshModelCatalog: false } : {}),
  }))

  const streamHandler = routes.get('/ask/stream')
  assert.ok(streamHandler, '/ask/stream 没注册出来，测试接缝失效了')
  const fire = (event, ...args) => { for (const cb of listeners.get(event) ?? []) cb(...args) }
  return { created, streamHandler, fire, gateway, rowUpdates, release: () => releaseIdle?.() }
}

const makeReq = (body) => {
  const req = Readable.from([Buffer.from(JSON.stringify(body))])
  req.method = 'POST'
  req.headers = {}
  req.url = '/ask/stream'
  req.socket = { remoteAddress: '127.0.0.1' }
  return req
}

function makeRes() {
  const res = new EventEmitter()
  const frames = []
  res.writeHead = () => {}
  res.write = (text) => { frames.push(String(text)); return true }
  res.end = (text) => { if (text !== undefined) frames.push(String(text)); res.ended = true }
  res.ended = false
  return { res, frames }
}

/** 把 SSE 文本解成 `{event, data}` 对：助手侧的帧类型在 `event:` 行，载荷在 `data:` 行
 *  （编排层中继才把它翻成页面看到的 `{"meta":{…}}` 那种形状）。注释行不是帧。 */
function parseFrames(chunks) {
  const out = []
  let event = null
  for (const chunk of chunks) {
    for (const line of chunk.split('\n')) {
      const l = line.trim()
      if (l.startsWith('event:')) { event = l.slice(6).trim(); continue }
      if (!l.startsWith('data:')) continue
      const raw = l.slice(5).trim()
      if (!raw || raw === '[DONE]') continue
      out.push({ event: event ?? 'data', data: JSON.parse(raw) })
    }
  }
  return out
}

/** 某一类帧的载荷；错误帧的载荷形状两种都见过（字符串与 `{error:"…"}`），都收成人话。 */
const dataOf = (frames, event) => frames.find((f) => f.event === event)?.data
const textOf = (frames, event) => {
  const d = dataOf(frames, event)
  if (d === undefined) return undefined
  return typeof d === 'string' ? d : (d.error ?? JSON.stringify(d))
}

/** 跑一轮：发请求 → 让 turn/end 决定这一轮怎么结束 → 放行 → 收帧。 */
async function oneTurn(h, body, endReason) {
  const { res, frames } = makeRes()
  const running = h.streamHandler(makeReq(body), res)
  await sleep(30)
  const last = h.created.at(-1)
  assert.ok(last, '助手侧没被建起 agent')
  h.fire('session/event', last.agent.session, { type: 'turn/end', data: { reason: endReason } })
  h.fire('agent/assistant-stream', { agent: last.agent, frame: { type: 'text-delta', chunk: { type: 'text-delta', text: '答案' } } })
  h.release()
  await running
  return { frames, events: parseFrames(frames), agent: last }
}

test('点名模型：agentOptions.model 就是那个名字，meta 回报的也是它', async () => {
  const h = harness()
  const { events, agent } = await oneTurn(h, { q: '查一下', session_id: 's-pick', model: '本机Qwen-高温' }, { kind: 'end' })
  assert.equal(agent.model, '本机Qwen-高温', '点名了却没送到 agentOptions.model')
  assert.equal(agent.provider, 'iqe-llm')
  const meta = dataOf(events, 'meta')
  assert.ok(meta, '没有 meta 帧')
  assert.equal(meta.model, '本机Qwen-高温', 'meta 报的模型与用户选的不是同一份')
})

test('不点名与点名 null：都用启动配置那一份，不替服务端写死', async () => {
  const h = harness()
  const a = await oneTurn(h, { q: '查一下', session_id: 's-a' }, { kind: 'end' })
  assert.equal(a.agent.model, 'iqe-active')
  const b = await oneTurn(h, { q: '再查', session_id: 's-b', model: null }, { kind: 'end' })
  assert.equal(b.agent.model, 'iqe-active', 'null 被当成了模型名去建会话')
})

test('同一会话换模型：旧的 dispose，新的用新名字，并告诉页面上下文重开了', async () => {
  const h = harness()
  const first = await oneTurn(h, { q: '第一轮', session_id: 's-same', model: '本机Qwen-低温' }, { kind: 'end' })
  assert.equal(first.agent.model, '本机Qwen-低温')
  const second = await oneTurn(h, { q: '第二轮', session_id: 's-same', model: '本机Qwen-高温' }, { kind: 'end' })
  assert.notEqual(second.agent.sessionId, first.agent.sessionId, '换模型却复用了旧 agent（旧 agent 绑着旧模型）')
  assert.equal(first.agent.calls.dispose, 1, '旧 agent 没被 dispose：槽与上下文都还挂着')
  assert.equal(second.agent.model, '本机Qwen-高温')
  const meta = dataOf(second.events, 'meta')
  assert.ok(meta, '第二轮没有 meta 帧')
  assert.equal(meta.new_session, true, '上下文重开了必须在 meta 里说清')
})

test('名字助手侧没声明：页面看到的是那句能操作的话', async () => {
  const h = harness()
  const { events } = await oneTurn(
    h,
    { q: '用一份不存在的', session_id: 's-bad', model: '不存在的那份' },
    { kind: 'error', error: { message: 'pi-ai provider "iqe-llm" has no configured model "不存在的那份"' } },
  )
  const err = textOf(events, 'error')
  assert.ok(err, '这一轮失败了却没往流里写错误帧')
  assert.match(err, /助手没有声明模型「不存在的那份」/)
  assert.match(err, /刚问过编排层的模型网关/)
  assert.match(err, /没有可用的模型池/)
  assert.match(err, /发布/)
  assert.equal(h.gateway.calls, 1, '没有现问过网关就下了结论')
  assert.ok(!err.includes('pi-ai'), '把 pi-ai 的英文 jargon 直接甩给页面，用户无法从中推出下一步做什么')
})

test('别的失败保留原话：不吞原文也不改写成语焉不详的一句', async () => {
  const h = harness()
  const { events } = await oneTurn(
    h,
    { q: '上游出问题', session_id: 's-up' },
    { kind: 'error', error: { message: '上游 400：model="iqe-active" 不在模型池里。可写 iqe-active 或：本机Qwen-低温' } },
  )
  const err = textOf(events, 'error')
  assert.ok(err, '没写错误帧')
  assert.match(err, /本轮出错：上游 400/)
  assert.ok(err.includes('可写 iqe-active'), '网关写的可操作清单被吞掉了')
})

test('现问网关关掉时，退回那句老话（它指着 model-catalog-sync 与启动脚本）', async () => {
  const h = harness({ refresh: false })
  const { events } = await oneTurn(
    h,
    { q: '用一份不存在的', session_id: 's-off', model: '不存在的那份' },
    { kind: 'error', error: { message: 'pi-ai provider "iqe-llm" has no configured model "不存在的那份"' } },
  )
  const err = textOf(events, 'error')
  assert.match(err, /助手没有声明模型「不存在的那份」/)
  assert.match(err, /model-catalog-sync/)
  assert.equal(h.gateway.calls, 0, 'refreshModelCatalog=false 却还是去问了网关')
})

test('网关刚发布的那一份：这一句当场认得，重跑一次，页面看不到错误帧', async () => {
  const h = harness({ gateway: ['刚发布的那一份'] }) // 就在刚才发布了，助手这边还没同步到
  const { res, frames } = makeRes()
  const running = h.streamHandler(makeReq({ q: '查一下', session_id: 's-late', model: '刚发布的那一份' }), res)
  await sleep(30)
  const first = h.created.at(-1)
  assert.equal(first.model, '刚发布的那一份')
  h.fire('session/event', first.agent.session, {
    type: 'turn/end',
    data: { reason: { kind: 'error', error: { message: 'pi-ai provider "iqe-llm" has no configured model "刚发布的那一份"' } } },
  })
  h.release() // 让这一轮走到「看失败原文」那一步
  await sleep(60) // 现问网关 + 重建会话 + 重跑这一句
  const second = h.created.at(-1)
  assert.equal(h.created.length, 2, '认下来了却没有重跑这一句')
  assert.notEqual(second.sessionId, first.sessionId, '重跑却复用了绑着旧目录的那个 agent')
  assert.equal(first.calls.dispose, 1, '旧 agent 没被 dispose')
  assert.ok(h.rowUpdates.length >= 1, '没把网关刚发布的池写进运行中那一行')
  const written = h.rowUpdates.at(-1).config.providers['iqe-llm'].models.map((m) => m.id)
  assert.ok(written.includes('刚发布的那一份'), `那一行的 models 里没有它：${written.join('、')}`)
  h.fire('session/event', second.agent.session, { type: 'turn/end', data: { reason: { kind: 'end' } } })
  h.fire('agent/assistant-stream', { agent: second.agent, frame: { type: 'text-delta', chunk: { type: 'text-delta', text: '查完了' } } })
  h.release()
  await running
  const events = parseFrames(frames)
  assert.equal(textOf(events, 'error'), undefined, '当场认下来了还往流里写错误帧')
  assert.equal(dataOf(events, 'delta')?.text, '查完了', '重跑的这一句没有把答案逐字推出去')
  assert.ok(h.gateway.calls >= 1, '没有现问过网关')
})

test('网关发布的不是这一份：说的是「发布的是哪几份」，不是含糊的稍等', async () => {
  const h = harness({ gateway: ['本机Qwen-高温', '另一份'] })
  const { events } = await oneTurn(
    h,
    { q: '用一份没发布的', session_id: 's-notpublished', model: '存了没发布的那份' },
    { kind: 'error', error: { message: 'pi-ai provider "iqe-llm" has no configured model "存了没发布的那份"' } },
  )
  const err = textOf(events, 'error')
  assert.match(err, /助手没有声明模型「存了没发布的那份」/)
  assert.match(err, /本机Qwen-高温/)
  assert.match(err, /存了还没发布/)
  assert.equal(h.created.length, 1, '网关那边也没有这一份，却还是重跑了这一句')
})
