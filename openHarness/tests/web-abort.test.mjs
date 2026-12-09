/**
 * web-abort.test.mjs — 钉住「这一轮没人听了就当场停」。
 *
 * 来历：页面上出现「等待模型完成超时（300000ms）」。查的时候发现助手侧一行账都没有，而且
 * 到点只是把错误抛出去，agent 还在跑——本机只有一路并发，于是下一个想问的人只能看见
 * 「并发已满」。这两条都在这个文件里钉成断言。
 *
 * 手法：不联网、不起 dsh 进程。用假的 ctx / req / res 驱动真的 apply() 与真的路由处理函数，
 * 所以测的是路由本身（并发闸、SSE 帧、cancel/finally），不是我自己写的替身。
 */
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { EventEmitter } from 'node:events'
import { Readable } from 'node:stream'

import { apply, Config } from '../profiles/webfetch-webapi/web-integration.mjs'

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

/**
 * 一个「只会跑、不会停」的 agent 替身：whenIdle 永不 settle，等于模型一直吐字。
 * 只有两种东西能让这一轮结束：maxWaitMs 计时器，或者客户端断开。
 */
function harness({ neverIdle, holdIdle = false, maxWaitMs, heartbeatMs = 0 }) {
  const routes = new Map()
  const listeners = new Map()
  const calls = { cancel: [], dispose: 0, followup: 0, agent: null, sessionId: '' }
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
    agents: {
      async create({ sessionId }) {
        calls.sessionId = sessionId
        const agent = {
          session: { id: sessionId },
          status: 'running',
          followup: () => { calls.followup += 1 },
          cancel: (cause) => { calls.cancel.push(cause) },
          whenIdle: () => {
            if (neverIdle) return new Promise(() => {})
            if (holdIdle) return new Promise((resolve) => { releaseIdle = resolve })
            return Promise.resolve()
          },
        }
        calls.agent = agent
        return { agent, dispose: () => { calls.dispose += 1 } }
      },
    },
  }
  apply(ctx, Config({
    provider: 'fake', model: 'fake-model', maxWaitMs, maxConcurrent: 1, heartbeatMs,
    // 与这个档位的真实配置一致：这一代形态里浏览器不直连助手，WS 口不开
    enableWs: false,
  }))

  const streamHandler = routes.get('/ask/stream')
  const healthHandler = routes.get('/health')
  assert.ok(streamHandler && healthHandler, '路由没注册出来，测试接缝失效')
  // session/event 的监听是 (session, event) 两个参数，assistant-stream 是一个对象：照实转发。
  const fire = (event, ...args) => { for (const cb of listeners.get(event) ?? []) cb(...args) }
  return { calls, streamHandler, healthHandler, routes, fire, release: () => releaseIdle?.() }
}

const makeReq = (body) => {
  const req = Readable.from([Buffer.from(JSON.stringify(body))])
  req.method = 'POST'
  req.headers = {}
  req.url = '/ask/stream'
  req.socket = { remoteAddress: '127.0.0.1' }
  return req
}

/** 假的 res：记下每一帧；end() 之后照真 Node 的样子补一次 close。 */
function makeRes() {
  const res = new EventEmitter()
  const frames = []
  res.writeHead = () => {}
  res.write = (text) => { frames.push(String(text)); return true }
  res.end = (text) => { if (text !== undefined) frames.push(String(text)); res.ended = true; res.emit('close') }
  res.ended = false
  return { res, frames }
}

const liveOf = async (healthHandler) => {
  const { res, frames } = makeRes()
  await healthHandler(makeReq({}), res)
  return JSON.parse(frames.at(-1)).live
}

/** 临时接管 stderr，把助手那一行记账拿回来验。 */
async function captureStderr(fn) {
  const real = process.stderr.write.bind(process.stderr)
  const lines = []
  process.stderr.write = (chunk) => { lines.push(String(chunk)); return true }
  try {
    await fn()
  } finally {
    process.stderr.write = real
  }
  return lines.join('')
}

test('客户端断开：这一轮当场停，槽立刻还回来（不再占满 maxWaitMs）', async () => {
  const { calls, streamHandler, healthHandler } = harness({ neverIdle: true, maxWaitMs: 60_000 })
  const { res, frames } = makeRes()
  const running = streamHandler(makeReq({ q: '长活', session_id: 's-gone' }), res)

  await sleep(30)
  assert.equal(await liveOf(healthHandler), 1, '这一轮应当正占着唯一的槽')

  // 页面关掉 / 中继被 Ctrl-C：真 Node 在这里触发 res 的 close。
  res.emit('close')

  const settledAt = Date.now()
  await running
  assert.ok(Date.now() - settledAt < 3_000, `断开后过了 ${Date.now() - settledAt}ms 才 settle，槽没立刻还`)

  const errFrame = frames.find((f) => f.startsWith('event: error'))
  assert.ok(errFrame, '没往流里写错误帧')
  assert.match(errFrame, /客户端已断开/)

  assert.equal(calls.cancel.length, 1, '断开之后必须 cancel 这一轮')
  assert.equal(calls.cancel[0].kind, 'hook')
  assert.equal(calls.cancel[0].reason, 'client-gone')
  // 用 cancel 而不是 dispose：拆的是这一轮，会话与上下文留着，下一次提问接着问。
  assert.equal(calls.dispose, 0, '不该顺手把会话拆掉')

  assert.equal(await liveOf(healthHandler), 0, '槽没还回来')
})

test('到点超时也 cancel：不再留下一个没人听的轮次在跑', async () => {
  const { calls, streamHandler, healthHandler } = harness({ neverIdle: true, maxWaitMs: 120 })
  const { res, frames } = makeRes()
  await streamHandler(makeReq({ q: '比上限还长', session_id: 's-timeout' }), res)

  const errFrame = frames.find((f) => f.startsWith('event: error'))
  assert.ok(errFrame, '没往流里写错误帧')
  // 上限是从配置来的，不是写死的 300000：这句话里的数字跟着 config.maxWaitMs 走。
  assert.match(errFrame, /等待模型完成超时（120ms）/)

  assert.equal(calls.cancel.length, 1, '超时之后 agent 还在跑 = 僵尸轮的来历')
  assert.equal(calls.cancel[0].reason, 'wait-timeout')
  assert.equal(calls.dispose, 0)
  assert.equal(await liveOf(healthHandler), 0, '超时后槽必须为空')
})

test('正常结束不会被误 cancel（end 之后那次 close 不算断线）', async () => {
  const { calls, streamHandler, healthHandler } = harness({ neverIdle: false, maxWaitMs: 60_000 })
  const { res, frames } = makeRes()
  await streamHandler(makeReq({ q: '短活', session_id: 's-ok' }), res)

  assert.ok(frames.some((f) => f.startsWith('event: done')), '正常这一轮应当写 done 帧')
  assert.equal(calls.cancel.length, 0, '正常结束不该 cancel——res.end() 补发的那次 close 不能算断线')
  assert.equal(calls.followup, 1)
  assert.equal(await liveOf(healthHandler), 0)
})

test('每一轮都留一行账（这次排查缺的就是它）', async () => {
  const { streamHandler } = harness({ neverIdle: true, maxWaitMs: 60_000, heartbeatMs: 20 })
  const { res } = makeRes()
  const running = streamHandler(makeReq({ q: '长活', session_id: 's-log' }), res)
  await sleep(20)
  res.emit('close')

  const log = await captureStderr(() => running)
  assert.match(log, /这一轮结束：会话=s-log 结果=中止：客户端已断开/)
  assert.match(log, /在跑=0\/1/)
  // 心跳定时器必须在 finally 里清掉，否则进程挂着不退（这里靠测试自己能否结束来兜底）
  assert.ok(!log.includes('NaN'), '用时算出 NaN 说明计时器记账写坏了')
})

test('整轮没有逐字增量时把正文补成一帧（否则页面一片空白）', async () => {  // 实测过的形状：会话日志里有正文（text 块），但 agent/assistant-stream 只发来了 usage/finish。
  const h = harness({ neverIdle: false, holdIdle: true, maxWaitMs: 60_000 })
  const { res, frames } = makeRes()
  const running = h.streamHandler(makeReq({ q: '答一句', session_id: 's-nodelta' }), res)
  await sleep(20)

  h.fire('session/event', { id: h.calls.sessionId }, { type: 'assistant/message', data: { message: { content: [{ type: 'text', text: '整块答案' }] } } })
  h.release()
  await running

  const deltaAt = frames.findIndex((f) => f.startsWith('event: delta'))
  const doneAt = frames.findIndex((f) => f.startsWith('event: done'))
  assert.ok(deltaAt >= 0, '一个增量帧都没有，页面只能空着')
  assert.match(frames[deltaAt], /整块答案/)
  assert.ok(deltaAt < doneAt, '补的这帧应当在 done 之前')
})

test('逐字流正常时不多补一帧（不然答案会重复一遍）', async () => {
  const h = harness({ neverIdle: false, holdIdle: true, maxWaitMs: 60_000 })
  const { res, frames } = makeRes()
  const running = h.streamHandler(makeReq({ q: '答一句', session_id: 's-delta' }), res)
  await sleep(20)

  h.fire('agent/assistant-stream', { agent: h.calls.agent, frame: { chunk: { type: 'text-delta', text: '逐字' } } })
  h.fire('session/event', { id: h.calls.sessionId }, { type: 'assistant/message', data: { message: { content: [{ type: 'text', text: '逐字' }] } } })
  h.release()
  await running

  const deltas = frames.filter((f) => f.startsWith('event: delta'))
  assert.equal(deltas.length, 1, `补帧把正常逐字流重复成了 ${deltas.length} 帧`)
})

test('这一轮出错时把失败原文交给页面，不许变成空白答案', async () => {
  // 实测过的形状：选了已经从池里删掉的模型 → 网关 400 → DSH 记 turn/end reason=error，
  // 而页面收到的是 HTTP 200 + 空 done（0.05s）。修完必须看见那句可操作的原文。
  const h = harness({ neverIdle: false, holdIdle: true, maxWaitMs: 60_000 })
  const { res, frames } = makeRes()
  const running = h.streamHandler(makeReq({ q: '答一句', session_id: 's-err', model: '本机 Qwen' }), res)
  await sleep(20)

  h.fire('session/event', { id: h.calls.sessionId }, {
    type: 'turn/end',
    data: { reason: { kind: 'error', error: { message: "400: model='本机 Qwen' 不在模型池里。可写 iqe-active（默认那一份）或：本机 Qwen（低温精简）" } } },
  })
  h.release()
  await running

  const errAt = frames.findIndex((f) => f.startsWith('event: error'))
  assert.ok(errAt >= 0, '没有 error 帧：错误被吞成了空答案')
  assert.match(frames[errAt], /不在模型池里/)
  assert.ok(frames.every((f) => !f.startsWith('event: delta')), '出错这一轮不该补出正文')
  assert.ok(!frames.some((f) => f.startsWith('event: done')), '已经报错了，别再发一个看着像成功的 done')
})
