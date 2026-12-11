/**
 * web-session-slots.test.mjs — 钉住「每个会话一条槽：并行、排队、互不影响」。
 *
 * 来历：聊天页要「每个会话独立 session、独立槽位，切换 session 互相不影响」。查下来会话身份
 * 本来就独立（不同 session_id → 各自 agent、各自上下文），卡脖子的是闸：原来只有一个全局计数
 * （DSH 缺省 2 被我们压成 1），任何第二个请求——哪怕问的是另一个会话——当场 429「并发已满」，
 * 会话之间在「能不能同时跑」上完全互相阻塞。现在：按 DSH 缺省放行，满了排队，同一会话串行。
 *
 * 顺带钉住三条同源的坑（都是「切换会话后内容不对」的直接来源）：
 *   · 逐字增量原来只推给该会话的**第一路**请求（监听闭包绑死了首次 emit）；
 *   · 被丢弃会话的 assistant-stream 监听没有 disposer，永久留在进程里；
 *   · OpenAI 兼容面把模型名传成空，会被判成「换模型」而把点名建起来的会话拆掉。
 *
 * 手法与 web-abort / web-model-pick 一致：不联网、不起 dsh 进程，用假 ctx 驱动真的 apply()
 * 与真的路由处理函数，所以测的是路由与槽位本身，不是替身。
 */
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { EventEmitter } from 'node:events'
import { Readable } from 'node:stream'

import { apply, Config } from '../profiles/webfetch-webapi/web-integration.mjs'

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

/**
 * 每个 agent 自己有一条「这一轮结束」的引线：settle() 只放行它自己。
 * 这样测试能决定谁先结束——排队公平性与同会话串行全靠这个来证。
 */
function harness({ maxConcurrent = 2, maxQueue = 8, maxQueueWaitMs = 120_000, heartbeatMs = 0 } = {}) {
  const routes = new Map()
  const listeners = new Map()
  const created = []
  const counters = { on: 0, off: 0 }

  const ctx = {
    effect: (fn) => fn(),
    on: (event, cb) => {
      listeners.set(event, [...(listeners.get(event) ?? []), cb])
      counters.on += 1
      return () => { counters.off += 1 }
    },
    logger: { info: () => {}, warn: () => {}, error: () => {} },
    webServer: {
      register: (route) => { routes.set(route.path, route.handler); return { close() {} } },
      registerUpgrade: (route) => { routes.set(route.path ?? 'upgrade', route); return { close() {} } },
    },
    agents: {
      async create({ sessionId, agentOptions }) {
        let settle = null
        const entry = { sessionId, model: agentOptions?.model, disposed: 0, followupAt: [], settledAt: 0 }
        const agent = {
          session: { id: sessionId },
          status: 'running',
          followup: () => { entry.followupAt.push(Date.now()) },
          cancel: () => {},
          whenIdle: () => new Promise((resolve) => {
            entry.settle = () => { entry.settledAt = Date.now(); resolve() }
          }),
        }
        entry.agent = agent
        created.push(entry)
        return { agent, dispose: () => { entry.disposed += 1 } }
      },
    },
  }

  apply(ctx, Config({
    provider: 'iqe-llm', model: 'iqe-active', maxWaitMs: 8_000,
    maxConcurrent, maxQueue, maxQueueWaitMs, heartbeatMs, enableWs: false,
  }))

  const streamHandler = routes.get('/ask/stream')
  const askHandler = routes.get('/ask')
  const completionsHandler = routes.get('/v1/chat/completions')
  const healthHandler = routes.get('/health')
  assert.ok(streamHandler && askHandler && completionsHandler && healthHandler, '路由没注册出来，测试接缝失效')

  const fire = (event, ...args) => { for (const cb of listeners.get(event) ?? []) cb(...args) }
  const health = () => {
    let body = null
    const res = { writeHead: () => {}, write: () => {}, end: (b) => { body = b } }
    healthHandler(makeReq({}), res)
    return JSON.parse(body)
  }
  return { created, counters, streamHandler, askHandler, completionsHandler, health, fire }
}

const makeReq = (body, url = '/ask/stream') => {
  const req = Readable.from([Buffer.from(JSON.stringify(body))])
  req.method = 'POST'
  req.headers = {}
  req.url = url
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

/** SSE 文本 → `{event, data}` 对；注释行（`: ping`）不是帧。 */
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

const framesOf = (frames, event) => parseFrames(frames).filter((f) => f.event === event)
const metaOf = (frames) => parseFrames(frames).find((f) => f.event === 'meta')?.data

/** 结束一轮：把 turn/end 与逐字增量发出去，再放行这一轮的 agent。 */
async function finishTurn(h, entry, text) {
  h.fire('session/event', entry.agent.session, { type: 'turn/end', data: { reason: { kind: 'stop' } } })
  h.fire('session/event', entry.agent.session, {
    type: 'assistant/message', data: { message: { content: [{ type: 'text', text }] } },
  })
  entry.settle()
}

test('并发按 DSH 缺省（2）放行：两个不同会话同时在跑，各自收自己的字', async () => {
  const h = harness()
  const a = makeRes(); const b = makeRes()
  const pa = h.streamHandler(makeReq({ q: '问 A', session_id: 's-a' }), a.res)
  const pb = h.streamHandler(makeReq({ q: '问 B', session_id: 's-b' }), b.res)
  await sleep(30)

  assert.equal(h.created.length, 2, '两个会话应当各建一个 agent')
  assert.notEqual(h.created[0].sessionId, h.created[1].sessionId, '两个会话共用了同一个 DSH 会话')
  const mid = h.health()
  assert.equal(mid.live, 2, '两条轮应当同时在跑')
  assert.equal(mid.maxConcurrent, 2, '并发没按 DSH 缺省放行')
  assert.equal(mid.queued, 0, '没有人在排队却报了排队数')

  // 内容不串：每一路只收自己那个会话的增量
  h.fire('agent/assistant-stream', { agent: h.created[0].agent, frame: { type: 'text-delta', chunk: { type: 'text-delta', text: 'A的答案' } } })
  h.fire('agent/assistant-stream', { agent: h.created[1].agent, frame: { type: 'text-delta', chunk: { type: 'text-delta', text: 'B的答案' } } })
  assert.deepEqual(framesOf(a.frames, 'delta').map((f) => f.data.text), ['A的答案'])
  assert.deepEqual(framesOf(b.frames, 'delta').map((f) => f.data.text), ['B的答案'])

  await finishTurn(h, h.created[0], 'A的答案')
  await finishTurn(h, h.created[1], 'B的答案')
  await Promise.all([pa, pb])
  assert.equal(h.health().live, 0, '两轮都结束了，槽没还回来')
})

test('并发满了不赶人：第三个人排队，排到之后 meta 说清等了多久、排在第几位', async () => {
  // 心跳开着：排队的人也要能看见「还在等」，不然对面只看到一个没有字节的连接
  const h = harness({ heartbeatMs: 30 })
  const a = makeRes(); const b = makeRes(); const c = makeRes()
  const pa = h.streamHandler(makeReq({ q: 'A', session_id: 's-a' }), a.res)
  const pb = h.streamHandler(makeReq({ q: 'B', session_id: 's-b' }), b.res)
  await sleep(20)
  const pc = h.streamHandler(makeReq({ q: 'C', session_id: 's-c' }), c.res)
  await sleep(40)

  assert.equal(h.created.length, 2, '排队的请求不该已经建起会话')
  assert.equal(h.health().queued, 1, '排队的人数没报出来')
  assert.ok(c.frames.some((f) => f.startsWith(': ping')), '排队的人连心跳都没有——对面看着像卡死')

  await finishTurn(h, h.created[0], 'A')
  await sleep(30)
  assert.equal(h.created.length, 3, '空出一个槽却没放行排队的人')

  const metaC = metaOf(c.frames)
  assert.ok(metaC, 'C 没有 meta 帧')
  assert.equal(metaC.session_id, 's-c')
  assert.ok(metaC.queued_ms >= 0, '排过队却没在 meta 里说等了多久')
  assert.equal(metaC.ahead_turns, 2, '前面有几轮没说清（两条正在跑的都算在前面）')

  await finishTurn(h, h.created[1], 'B')
  await finishTurn(h, h.created[2], 'C')
  await Promise.all([pa, pb, pc])
})

test('同一会话串行：第二条提问等第一条跑完才进这个会话，不合并进同一段对话', async () => {
  const h = harness()
  const first = makeRes(); const second = makeRes()
  const p1 = h.streamHandler(makeReq({ q: '第一问', session_id: 's-one' }), first.res)
  await sleep(20)
  const p2 = h.streamHandler(makeReq({ q: '第二问', session_id: 's-one' }), second.res)
  await sleep(30)

  assert.equal(h.created.length, 1, '同一会话第二条提问另建了一个 agent')
  assert.equal(h.health().queued, 1, '同一会话的提问没有排成串行')
  assert.equal(h.created[0].followupAt.length, 1, '第一条还没跑完就追进了第二条提问（会合并成一段对话）')

  const settledBefore = Date.now()
  await finishTurn(h, h.created[0], '第一答')
  assert.ok(h.created[0].settledAt >= settledBefore)
  await sleep(30)
  assert.equal(h.created[0].followupAt.length, 2, '第一条结束后第二条没接上')
  assert.ok(h.created[0].followupAt[1] >= h.created[0].settledAt, '第二条提问在第一条结束之前就塞进了同一个 agent')

  const meta2 = metaOf(second.frames)
  assert.ok(meta2, '第二条没有 meta 帧')
  assert.equal(meta2.new_session, false, '复用同一会话却报成上下文重开了')

  h.fire('agent/assistant-stream', { agent: h.created[0].agent, frame: { type: 'text-delta', chunk: { type: 'text-delta', text: '第二答' } } })
  await finishTurn(h, h.created[0], '第二答')
  await Promise.all([p1, p2])
  assert.deepEqual(framesOf(second.frames, 'delta').map((f) => f.data.text), ['第二答'])
})

test('排队有上限：等太久就说「助手在跑 n/max 轮」，不含糊成模型出错', async () => {
  const h = harness({ maxConcurrent: 1, maxQueueWaitMs: 120 })
  const a = makeRes()
  const pa = h.streamHandler(makeReq({ q: 'A', session_id: 's-a' }), a.res)
  await sleep(20)
  const b = makeRes()
  const pb = h.streamHandler(makeReq({ q: 'B', session_id: 's-b' }), b.res)
  await sleep(300)

  const err = parseFrames(b.frames).find((f) => f.event === 'error')?.data?.error
  assert.ok(err, '排队失败却没往流里写错误帧')
  assert.match(err, /排队超过 0\.12 秒还没轮到/)
  assert.match(err, /助手在跑 1\/1 轮/)
  assert.equal(h.created.length, 1, '排队的请求超时了却还是建起了会话')

  await finishTurn(h, h.created[0], 'A')
  await Promise.all([pa, pb])
})

test('排队也会满：队满直接回一句「太多人在等」，不无上限收人', async () => {
  const h = harness({ maxConcurrent: 1, maxQueue: 1, maxQueueWaitMs: 5_000 })
  const a = makeRes()
  const pa = h.streamHandler(makeReq({ q: 'A', session_id: 's-a' }), a.res)
  await sleep(20)
  const b = makeRes()
  const c = makeRes()
  const pb = h.streamHandler(makeReq({ q: 'B', session_id: 's-b' }), b.res)
  await sleep(10)
  const pc = h.streamHandler(makeReq({ q: 'C', session_id: 's-c' }), c.res)
  await sleep(60)

  const errC = parseFrames(c.frames).find((f) => f.event === 'error')?.data?.error
  assert.match(errC ?? '', /同时在等问题的人太多（1 个都在排队）/)
  assert.equal(h.health().queued, 1, '被拒的人不该留在队列里')

  await finishTurn(h, h.created[0], 'A')
  await sleep(20)
  await finishTurn(h, h.created[1], 'B')
  await Promise.all([pa, pb, pc])
})

test('第二路也有逐字增量：同一会话第二轮不是「整段答案补一帧」', async () => {
  const h = harness({ maxConcurrent: 1 })
  const first = makeRes()
  const p1 = h.streamHandler(makeReq({ q: '第一问', session_id: 's-stream' }), first.res)
  await sleep(20)
  h.fire('agent/assistant-stream', { agent: h.created[0].agent, frame: { type: 'text-delta', chunk: { type: 'text-delta', text: '第一' } } })
  await finishTurn(h, h.created[0], '第一答')
  await p1

  const second = makeRes()
  const p2 = h.streamHandler(makeReq({ q: '第二问', session_id: 's-stream' }), second.res)
  await sleep(20)
  const agent = h.created[0].agent
  h.fire('agent/assistant-stream', { agent, frame: { type: 'text-delta', chunk: { type: 'text-delta', text: '逐字' } } })
  h.fire('agent/assistant-stream', { agent, frame: { type: 'text-delta', chunk: { type: 'text-delta', text: '增量' } } })
  await finishTurn(h, h.created[0], '逐字增量')
  await p2

  const deltas = framesOf(second.frames, 'delta').map((f) => f.data.text)
  assert.deepEqual(deltas, ['逐字', '增量'], '第二轮不是逐字流（整段补成一帧就是监听还绑在第一路上）')
})

test('换模型时两条监听都断掉：被丢弃会话的 assistant-stream 监听不留在进程里', async () => {
  const h = harness({ maxConcurrent: 1 })
  const first = makeRes()
  const p1 = h.streamHandler(makeReq({ q: 'A', session_id: 's-swap', model: '低温那份' }), first.res)
  await sleep(20)
  await finishTurn(h, h.created[0], '答A')
  await p1

  const before = h.counters.off
  assert.equal(h.created.length, 1)
  const second = makeRes()
  const p2 = h.streamHandler(makeReq({ q: 'B', session_id: 's-swap', model: '高温那份' }), second.res)
  await sleep(20)

  assert.equal(h.created[0].disposed, 1, '换模型却没 dispose 旧 agent')
  assert.equal(h.counters.off - before, 2, '换模型只断了一条监听（assistant-stream 那份没存 disposer）')
  assert.equal(h.created[1].model, '高温那份')
  assert.equal(metaOf(second.frames).new_session, true, '上下文重开了必须在 meta 里说清')

  await finishTurn(h, h.created[1], '答B')
  await p2
  assert.equal(h.counters.on, h.counters.off + 2, '监听数与 disposer 数对不上：有泄漏或有多余注销')
})

test('OpenAI 兼容面不拆会话：模型名传空 = 沿用这一会话已有的那一份', async () => {
  const h = harness({ maxConcurrent: 1 })
  const first = makeRes()
  const p1 = h.streamHandler(makeReq({ q: '聊天页点的模型', session_id: 's-openai', model: '点名那份' }), first.res)
  await sleep(20)
  await finishTurn(h, h.created[0], '答1')
  await p1

  const o = makeRes()
  const p2 = h.completionsHandler(
    makeReq({ model: 'dsh-webops-别名', user: 's-openai', messages: [{ role: 'user', content: '接着问' }] }, '/v1/chat/completions'),
    o.res,
  )
  await sleep(20)
  assert.equal(h.created.length, 1, '换一个入口问同一会话，助手把它当成换模型拆了')
  assert.equal(h.created[0].disposed, 0, '会话被 dispose 了：上下文全丢')
  assert.equal(h.created[0].model, '点名那份', '沿用会话模型这句话没成立')
  assert.equal(h.created[0].followupAt.length, 2, '第二个入口的问题没进同一个会话')

  await finishTurn(h, h.created[0], '接着答')
  await p2
  assert.equal(JSON.parse(o.frames.at(-1)).choices[0].message.content, '接着答')
})

test('HTTP 面（非流）也走同一套槽：满了排队而不是当场 429', async () => {
  const h = harness({ maxConcurrent: 1 })
  const a = makeRes(); const b = makeRes()
  const pa = h.askHandler(makeReq({ q: 'A', session_id: 's-ask-1' }, '/ask'), a.res)
  await sleep(20)
  const pb = h.askHandler(makeReq({ q: 'B', session_id: 's-ask-2' }, '/ask'), b.res)
  await sleep(30)
  assert.equal(h.created.length, 1, '第二个会话不该已经建起会话')
  assert.equal(h.health().queued, 1, '非流入口没有排队')

  await finishTurn(h, h.created[0], '答A')
  await sleep(30)
  assert.equal(h.created.length, 2, '空出槽却没放行排队的人（非流入口）')
  await finishTurn(h, h.created[1], '答B')
  await Promise.all([pa, pb])

  assert.equal(JSON.parse(a.frames.at(-1)).ok, true)
  const done = JSON.parse(b.frames.at(-1))
  assert.equal(done.ok, true)
  assert.equal(done.session_id, 's-ask-2')
  assert.ok(done.elapsed_ms >= 0)
})
