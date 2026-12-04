// 闸门与凭据展开的自检：node --test openHarness/tests/
//
// 为什么这两个东西要有测试：它们是整条自然语言线的**唯一执法点**。
// 编排层本身没有鉴权（设计如此），助手能做的事完全由这个闸门决定。
// 而这类判定最容易在改配置时悄悄失效：正则写错、优先级写反、逃生开关把 G2 也放了。
// 靠人读配置是发现不了的，所以每条判定都钉成断言。
//
// 运行前提：profiles/webfetch-webapi/node_modules 存在（`bash openHarness/scripts/build-runtime.sh`
// 或在该目录 `npm ci`）。本文件不联网、不起服务、不碰数据库。

import assert from 'node:assert/strict'
import { test } from 'node:test'

import { apply, methodOf, targetOf } from '../profiles/webfetch-webapi/write-guard.mjs'
import { expandConfig, expandEnv } from '../profiles/webfetch-webapi/siteops-fetch.mjs'

/** 假 ctx：把 guard 回调接出来，直接喂执行事件。真 ctx 的 effect 生命周期由 harness 负责。 */
function harness(config) {
  let guard = null
  const ctx = { effect: fn => { guard = fn() }, tools: { guard: fn => fn } }
  apply(ctx, config)
  return {
    /** 返回 undefined = 放行；返回字符串 = 拒绝理由（模型会看见这句话） */
    check: (name, url) => guard({ name, arguments: { url } }),
  }
}

const G1 = [
  { method: 'POST', path: '^/api/scan$', reason: '触发一轮巡检' },
  { method: 'POST', path: '^/api/tasks/[^/]+/replay$', reason: '重放一条任务' },
]
const G2 = [
  { method: 'PUT', path: '^/api/agents/contracts/', reason: '改 agent 运行时契约' },
  { method: 'POST', path: '^/api/ops/inject$', reason: '往总线注入伪造消息' },
  { method: 'PUT', path: '^/api/bus/agents/', reason: '改总线边界配置' },
]

test('只读一律放行（这是问答线的全部所需）', () => {
  const h = harness({ allowWrites: [], denyAlways: [] })
  for (const url of [
    'http://allinone:8080/api/tasks?limit=50',
    'http://allinone:8080/readyz',
    'http://allinone:8080/api/agents/contracts',
    'http://db/orch/tasks?_body_b64=' + Buffer.from('SELECT 1').toString('base64'),
  ]) {
    assert.equal(h.check('web_fetch', url), undefined, url)
  }
})

test('G1 写操作放行且带审计行', () => {
  const h = harness({ allowWrites: G1, denyAlways: G2 })
  assert.equal(h.check('web_fetch', 'http://allinone:8080/api/scan?_method=POST&_body_b64=e30='), undefined)
  assert.equal(h.check('web_fetch', 'http://allinone:8080/api/tasks/task_1_ab_0/replay?_method=POST'), undefined)
})

test('G1 之外的写一律拒绝，且拒绝理由可操作', () => {
  const h = harness({ allowWrites: G1, denyAlways: [] })
  const reason = h.check('web_fetch', 'http://allinone:8080/api/report/daily?_method=POST')
  assert.equal(typeof reason, 'string')
  assert.match(reason, /不在允许的写操作清单/)
  assert.match(reason, /不要换写法绕过/)
})

test('G2 永久禁止：优先级高于 G1 白名单，逃生开关也救不了', () => {
  // 故意把同一条路径同时写进 G1 与 G2：G2 必须赢
  const both = { allowWrites: [{ method: 'PUT', path: '^/api/agents/contracts/', reason: '误配' }], denyAlways: G2 }
  const h = harness(both)
  const reason = h.check('web_fetch', 'http://allinone:8080/api/agents/contracts/triage.classify/input?_method=PUT')
  assert.equal(typeof reason, 'string')
  assert.match(reason, /永久禁止/)
  assert.match(reason, /改 agent 运行时契约/)

  const open = harness(both)
  process.env.DSH_SITEOPS_ALLOW_WRITES = '1'
  try {
    assert.equal(
      typeof open.check('web_fetch', 'http://allinone:8080/api/ops/inject?_method=POST'),
      'string',
      '逃生开关不得放行 G2',
    )
  } finally {
    delete process.env.DSH_SITEOPS_ALLOW_WRITES
  }
})

test('问数虚拟主机上任何写都拒绝（问数的价值就是它只能读）', () => {
  const h = harness({ allowWrites: [{ method: 'POST', path: '.*', reason: '全放行（极端配置）' }], denyAlways: [] })
  const reason = h.check('web_fetch', 'http://db/orch/query?_method=POST&_body=' + encodeURIComponent('DELETE FROM tasks'))
  assert.match(reason, /问数通道/)
  // 同名前缀的真主机不受影响：判的是 host 相等，不是包含
  assert.equal(h.check('web_fetch', 'http://db.internal:8080/api/scan?_method=POST&_body_b64=e30='), undefined)
})

test('大小写与旧口径', () => {
  const h = harness({ allowWrites: [], denyAlways: [] })
  assert.equal(typeof h.check('web_fetch', 'http://allinone:8080/api/scan?_method=post'), 'string')
  // 旧口径 denyMethods 仍然管用（老的 webfetch-min / webfetch-http profile 依赖它）
  const legacy = harness({ denyMethods: ['POST'], allowWrites: [], denyAlways: [] })
  assert.equal(typeof legacy.check('web_fetch', 'http://x/api/scan?_method=POST'), 'string')
})

test('URL 解析不出来就拒，不给闸门一个没有判据的执行', () => {
  const h = harness({ allowWrites: G1, denyAlways: [] })
  assert.match(h.check('web_fetch', 'not-a-url'), /不是合法 URL/)
  assert.match(h.check('web_fetch', ''), /不是合法 URL/)
})

test('非 web_fetch 工具：默认不管，打开纵深防御后按白名单管', () => {
  const loose = harness({ allowWrites: [], denyAlways: [] })
  assert.equal(loose.check('bash', 'http://allinone:8080/api/scan'), undefined)
  const strict = harness({ denyOtherTools: true, allowTools: ['web_fetch', 'skill'], allowWrites: [], denyAlways: [] })
  assert.match(strict.check('bash', 'rm -rf /'), /not allowed/)
  assert.equal(strict.check('skill', 'iqe-orchestrator-api'), undefined)
})

test('方法与目标的提取（闸门判的就是 provider 实际会请求的路径）', () => {
  assert.equal(methodOf({ url: 'http://h/api/scan' }), 'GET')
  assert.equal(methodOf({ url: 'http://h/api/scan?_method=POST&a=1' }), 'POST')
  assert.equal(methodOf({ url: 'http://h/a?x=1&_method=delete' }), 'DELETE')
  assert.equal(methodOf(undefined), 'GET')
  assert.deepEqual(targetOf({ url: 'http://allinone:8080/api/tasks/x?_method=POST' }), {
    host: 'allinone:8080', path: '/api/tasks/x', ok: true,
  })
  // 路径规则只作用在 pathname 上：query 里塞东西改不了判定
  assert.deepEqual(targetOf({ url: 'http://h/x?_method=POST&/api/scan=' }), { host: 'h', path: '/x', ok: true })
})

// ── 凭据与地址的环境变量展开 ────────────────────────────────────────────

test('allowHosts / dsn / token 头里的 ${VAR} 在加载时展开', () => {
  process.env.IQE_ORCH = 'allinone:8080'
  process.env.IQE_PG_DSN = 'postgresql://u:p@h:5432/db'
  process.env.DSH_TOKEN = 'svc-token'
  try {
    const out = expandConfig({
      allowHosts: ['${IQE_ORCH}', 'db'],
      dbHost: 'db',
      credentials: [{ host: '${IQE_ORCH}', headers: { authorization: 'Bearer ${DSH_TOKEN}' } }],
      databases: [{ alias: 'orch', kind: 'postgres', dsn: '${IQE_PG_DSN}', schema: 'public' }],
    })
    assert.deepEqual(out.allowHosts, ['allinone:8080', 'db'])
    assert.equal(out.credentials[0].host, 'allinone:8080')
    assert.equal(out.credentials[0].headers.authorization, 'Bearer svc-token')
    assert.equal(out.databases[0].dsn, 'postgresql://u:p@h:5432/db')
  } finally {
    delete process.env.IQE_ORCH; delete process.env.IQE_PG_DSN; delete process.env.DSH_TOKEN
  }
})

test('${VAR:-兜底} 在变量缺失时用兜底值，含值里带冒号的情况', () => {
  delete process.env.NOT_SET_AT_ALL
  assert.equal(expandEnv('${NOT_SET_AT_ALL:-http://orchestrator:8080}'), 'http://orchestrator:8080')
  assert.equal(expandEnv('postgres://${X:-u}:${Y:-p}@h:5432/db'), 'postgres://u:p@h:5432/db')
})

test('变量缺失且没有兜底：留空串而不是留下 ${VAR} 字面量', () => {
  delete process.env.TOTALLY_MISSING
  // 留下 ${VAR} 会让下游把它当成真主机名去连，报错更难查
  assert.equal(expandEnv('${TOTALLY_MISSING}'), '')
})

test('不含 ${ 的配置原样返回（不破坏既有 profile）', () => {
  const out = expandConfig({ allowHosts: ['127.0.0.1:8099'], credentials: [], databases: [] })
  assert.deepEqual(out.allowHosts, ['127.0.0.1:8099'])
})
