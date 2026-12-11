// model-catalog-sync 的纯函数测。跑法：node --test openHarness/tests/model-catalog-sync.test.mjs
//
// 「免重启真点名」由 scripts/test-model-catalog-sync.sh 在真 DSH + 真模型上证明；这里只测纯函数。

import assert from 'node:assert/strict'
import { test } from 'node:test'

import { gatewayBaseFrom, modelsFor, poolFromModels, resolveExpressions } from '../profiles/webfetch-webapi/model-catalog-sync.mjs'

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
