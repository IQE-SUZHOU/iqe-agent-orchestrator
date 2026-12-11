// model-catalog-sync 的纯函数测。跑法：node --test openHarness/tests/model-catalog-sync.test.mjs
//
// 「免重启真点名」由 scripts/test-model-catalog-sync.sh 在真 DSH + 真模型上证明；这里只测纯函数。

import assert from 'node:assert/strict'
import { test } from 'node:test'

import { CATALOG_KEYS, Config, gatewayBaseFrom, modelsFor, poolFromModels, refreshFromGateway, resolveExpressions } from '../profiles/webfetch-webapi/model-catalog-sync.mjs'

test('网关的 /v1/models 变成池：保序、去重、跳过 iqe-active', () => {
  const pool = poolFromModels(
    { data: [{ id: '本机 Qwen（低温精简）' }, { id: 'qwen3.8' }, { id: 'iqe-active' }, { id: 'qwen3.8' }] },
    'iqe-active',
  )
  assert.deepEqual(pool.map((m) => m.id), ['本机 Qwen（低温精简）', 'qwen3.8'])
})

test('脏响应不炸：形状不对就得到空池（调用处据此保留上一次目录）', () => {
  assert.deepEqual(poolFromModels(undefined), [])
  assert.deepEqual(poolFromModels({}), [])
  assert.deepEqual(poolFromModels({ data: null }), [])
  assert.deepEqual(poolFromModels({ data: [null, {}, { id: '' }, { id: '   ' }, { id: 42 }] }), [])
})

test('名字带空格会被 trim 掉：目录里的 id 必须能原样点名', () => {
  assert.deepEqual(poolFromModels({ data: [{ id: '  qwen3.8  ' }] }).map((m) => m.id), ['qwen3.8'])
})

test('modelsFor：别名那一份永远在第一位，共用字段从它身上抄', () => {
  const live = [{ id: 'iqe-active', name: 'IQE 默认那一份（active）', contextWindow: 131072, maxTokens: 16384, input: ['text'] }]
  const models = modelsFor([{ id: 'qwen3.8', name: 'qwen3.8' }], live, 'iqe-active')
  assert.deepEqual(models.map((m) => m.id), ['iqe-active', 'qwen3.8'])
  assert.deepEqual(models[1], {
    contextWindow: 131072,
    maxTokens: 16384,
    input: ['text'],
    id: 'qwen3.8',
    name: 'qwen3.8',
  })
})

test('modelsFor：池里没有的旧名字就没了（删模型也要免重启生效）', () => {
  const live = [
    { id: 'iqe-active', name: 'active', contextWindow: 131072 },
    { id: 'qwen3.8', name: 'qwen3.8', contextWindow: 131072 },
    { id: '同步自检', name: '同步自检', contextWindow: 131072 },
  ]
  const models = modelsFor([{ id: 'qwen3.8', name: 'qwen3.8' }], live, 'iqe-active')
  assert.deepEqual(models.map((m) => m.id), ['iqe-active', 'qwen3.8'])
})

test('modelsFor：目录里根本没有别名那一份时也要造一个，别让目录变成空（空清单会被判 invalid）', () => {
  const models = modelsFor([{ id: 'a', name: 'a' }], [], 'iqe-active')
  assert.deepEqual(models.map((m) => m.id), ['iqe-active', 'a'])
  assert.equal(models[0].name, 'IQE 默认那一份（active）')
  assert.deepEqual(modelsFor([], undefined, 'iqe-active').map((m) => m.id), ['iqe-active'])
})

test('modelsFor：脏的现有清单不炸', () => {
  const models = modelsFor([{ id: 'a', name: 'a' }], [null, 7, { id: 'iqe-active', name: 'active' }], 'iqe-active')
  assert.deepEqual(models.map((m) => m.id), ['iqe-active', 'a'])
})

test('resolveExpressions：`!!js` 节点被换成本行自己的求值器算出的值，别的一个字不改', () => {
  const entry = { evaluate: (expr) => (expr === '1 + 1' ? 2 : `eval:${expr}`) }
  const raw = {
    providers: {
      'iqe-llm': { api: 'openai-completions', baseURL: { __jsExpr: '1 + 1' }, models: { __jsExpr: 'pool' } },
      local: { headers: { Authorization: 'Bearer x' } },
    },
  }
  const out = resolveExpressions(entry, raw)
  assert.equal(out.providers['iqe-llm'].baseURL, 2)
  assert.equal(out.providers['iqe-llm'].models, 'eval:pool')
  assert.equal(out.providers['iqe-llm'].api, 'openai-completions')
  assert.equal(out.providers.local.headers.Authorization, 'Bearer x')
  assert.equal(raw.providers['iqe-llm'].baseURL.__jsExpr, '1 + 1', '不能就地改 raw')
})

test('网关基址：显式配置 > IQE_GATEWAY_BASE > IQE_ORCH_HOST，且都去掉尾斜杠', () => {
  const saved = { gateway: process.env.IQE_GATEWAY_BASE, host: process.env.IQE_ORCH_HOST }
  try {
    delete process.env.IQE_GATEWAY_BASE
    delete process.env.IQE_ORCH_HOST
    assert.equal(gatewayBaseFrom({ gatewayBase: 'http://x:1/y/' }), 'http://x:1/y')
    process.env.IQE_GATEWAY_BASE = 'http://gw:8081/api/llm/gateway/v1/'
    assert.equal(gatewayBaseFrom({ gatewayBase: '' }), 'http://gw:8081/api/llm/gateway/v1')
    delete process.env.IQE_GATEWAY_BASE
    process.env.IQE_ORCH_HOST = '127.0.0.1:8081'
    assert.equal(gatewayBaseFrom({ gatewayBase: '' }), 'http://127.0.0.1:8081/api/llm/gateway/v1')
    delete process.env.IQE_ORCH_HOST
    assert.equal(gatewayBaseFrom({ gatewayBase: '' }), 'http://127.0.0.1:8080/api/llm/gateway/v1')
  } finally {
    for (const [key, value] of Object.entries({ IQE_GATEWAY_BASE: saved.gateway, IQE_ORCH_HOST: saved.host })) {
      if (value === undefined) delete process.env[key]
      else process.env[key] = value
    }
  }
})

// 现问网关这一段：助手侧（web-integration）点名一份还没同步到的模型时走的就是它。
function fakeLoader(models = [{ id: 'iqe-active' }]) {
  const updates = []
  const row = {
    options: { id: CATALOG_KEYS.rowId, config: { providers: { [CATALOG_KEYS.providerKey]: { models } } } },
    async update(patch) { updates.push(patch); row.options.config = patch.config },
  }
  return { ctx: { loader: { entries: () => [row] } }, row, updates }
}
function stubFetch(state) {
  const prev = globalThis.fetch
  globalThis.fetch = async () => {
    state.calls += 1
    if (state.models === null) return { ok: false, status: 503, json: async () => ({ detail: '还没发布过任何一代 LLM 配置' }) }
    return { ok: true, status: 200, json: async () => ({ data: state.models.map((id) => ({ id })) }) }
  }
  return { restore: () => { globalThis.fetch = prev }, state }
}

test('refreshFromGateway：网关 503（这个实例还没发布过模型池）时如实带回落原因，不动目录', async () => {
  const { ctx } = fakeLoader()
  const f = stubFetch({ models: null, calls: 0 })
  process.env[CATALOG_KEYS.modelsEnv] = JSON.stringify([{ id: 'iqe-active' }])
  const res = await refreshFromGateway(ctx, Config({ gatewayBase: 'http://gateway.test/api/llm/gateway/v1' }))
  f.restore()
  assert.equal(res.ok, false)
  assert.equal(res.ids.length, 0)
  assert.match(res.reason, /503/)
  assert.deepEqual(JSON.parse(process.env[CATALOG_KEYS.modelsEnv]).map((m) => m.id), ['iqe-active'], '网关没答上却把目录改了')
})

test('refreshFromGateway：网关发布了就两头都落地——env 与运行中那一行的 models', async () => {
  const { ctx, updates } = fakeLoader()
  const f = stubFetch({ models: ['刚发布的那一份'], calls: 0 })
  const res = await refreshFromGateway(ctx, Config({ gatewayBase: 'http://gateway.test/api/llm/gateway/v1' }))
  f.restore()
  assert.equal(res.ok, true)
  assert.deepEqual(res.ids, ['刚发布的那一份'])
  assert.deepEqual(JSON.parse(process.env[CATALOG_KEYS.modelsEnv]).map((m) => m.id), ['刚发布的那一份'])
  assert.equal(updates.length, 1, '没写进运行中那一行：免重启点名就是空话')
  assert.deepEqual(updates[0].config.providers[CATALOG_KEYS.providerKey].models.map((m) => m.id), ['iqe-active', '刚发布的那一份'])
})

test('loader 里那一行没了：说清楚，别假装同步成功', async () => {
  const f = stubFetch({ models: ['一份'], calls: 0 })
  const res = await refreshFromGateway({ loader: { entries: () => [] } }, Config({ gatewayBase: 'http://gateway.test/x' }))
  f.restore()
  assert.equal(res.ok, false)
  assert.match(res.reason, /找不到/)
})

test('CATALOG_KEYS：助手侧现问网关用的就是这一套口径（缺省漂移会咬人）', () => {
  const c = Config({})
  for (const k of Object.keys(CATALOG_KEYS)) assert.equal(c[k], CATALOG_KEYS[k], `${k} 与 CATALOG_KEYS 不一致`)
  assert.equal(c.retryMs, 3000, '一轮失败后没有快一轮的缺省')
  assert.ok(c.retryMs < c.everyMs, '快重试比正常轮询还慢')
})
