/**
 * siteops-allow-hosts.test.mjs — 钉住「主机白名单拒绝时必须自证」。
 *
 * 来历（2026-12-10 线上实测，助手回答「总共处理了多少 task」那一轮）：
 *   web_fetch http://orchestrator:8080/readyz
 *     → Error: host "orchestrator" is not in siteops allowHosts
 * 模型不是乱猜：技能原文写着「唯一可用主机由宿主注入：形如 `http://<编排层服务名>:8080`」，
 * 它照形状拼了一个服务名。而在助手与编排层合并进同一个 pod 之后，放行的恰恰是
 * `127.0.0.1:8080`（最短路径），技能原文还写着「别试 localhost/127.0.0.1」。
 * 于是这一轮丢了 API 侧的自证，只剩问数那条路能走。
 *
 * 这条链上有两处要钉：
 *   1. fence 本身没错：`127.0.0.1:8080` 这种 host:port 条目就是应该匹配通过（不匹配才是真 bug）；
 *   2. 被拒时的报错必须把放行的主机列出来——否则模型手里没有信息，只能再猜一次。
 * 本文件不联网、不发任何真实请求：被拒的分支在网络之前，通过的分支直接用 allowed() 判。
 */
import assert from 'node:assert/strict'
import { test } from 'node:test'

import { Config, SiteOpsFetchProvider, expandConfig } from '../profiles/webfetch-webapi/siteops-fetch.mjs'

function providerOf(allowHosts) {
  return new SiteOpsFetchProvider(expandConfig(Config({ allowHosts, dbHost: 'db', databases: [] })))
}

test('被 fence 拒了要说清允许哪些主机：光说"不在名单里"就是把死路留给模型猜', async () => {
  const provider = providerOf(['127.0.0.1:8080'])
  let error = null
  try {
    await provider.fetch({ url: 'http://orchestrator:8080/readyz' })
  } catch (e) {
    error = e
  }
  assert.ok(error, '猜出来的服务名应当被 fence 拒掉')
  assert.equal(error.code, 'WEB_BLOCKED_URL')
  assert.match(error.message, /host "orchestrator" is not in siteops allowHosts/)
  // 关键断言：错误里必须出现真正放行那份，模型读一次就能改对。
  assert.match(error.message, /127\.0\.0\.1:8080/)
  assert.match(error.message, /别自己拼服务名/)
})

test('最短路径本来就通：同一个 pod 里 127.0.0.1:8080 必须过 fence（host:port 精确匹配）', () => {
  const provider = providerOf(['127.0.0.1:8080'])
  assert.equal(provider.allowed(new URL('http://127.0.0.1:8080/readyz')), true, '同 pod 的最短路径被自己的 fence 拦了')
  assert.equal(provider.allowed(new URL('http://127.0.0.1:8081/readyz')), false, '端口不对也放行，这道 fence 等于没有')
  assert.equal(provider.allowed(new URL('http://127.0.0.2:8080/readyz')), false)
})

test('一条都不放行时也要给出去路：只有问数虚拟主机', async () => {
  const provider = providerOf([])
  let error = null
  try {
    await provider.fetch({ url: 'http://127.0.0.1:8080/api/tasks' })
  } catch (e) {
    error = e
  }
  assert.ok(error, '没有放行任何 host 却放行了，是放开而不是收紧')
  assert.equal(error.code, 'WEB_BLOCKED_URL')
  assert.match(error.message, /只有问数虚拟主机 http:\/\/db\//)
})

test('fence 的两种写法都要认：条目带端口按 host:port，条目只写 host 按 hostname', () => {
  const provider = providerOf(['example.com', '10.0.0.5:8443', '*.internal.example.com'])
  assert.equal(provider.allowed(new URL('http://example.com:8443/x')), true, '条目不带端口时端口不该成为门槛')
  assert.equal(provider.allowed(new URL('http://10.0.0.5:8443/x')), true)
  assert.equal(provider.allowed(new URL('http://a.internal.example.com/x')), true, '*.前缀写法失效')
  assert.equal(provider.allowed(new URL('http://evilexample.com/x')), false, '后缀匹配把相邻域名也放开了')
})

test('allowHosts: ["*"] 是显式全放行，别被自证话术改写掉', () => {
  const provider = providerOf(['*'])
  assert.equal(provider.allowed(new URL('http://anything.invalid/')), true)
})
