// 问数这条路的执法自检：node --test openHarness/tests/siteops-db.test.mjs
//
// 为什么要单独一个文件，而且为什么现在必须写：`http://db/…` 是助手唯一能直接读库的口子。
// profile 里那个 `alias: orch` 的 postgres 目标本来因为没有 pg 驱动而一直是死的（配了但
// 静默不可用）；驱动装上之后它活了。口子活着之前，执法写在注释里无害；口子活着之后，
// 每条执法都得钉成断言，否则「只读」与「黑名单」就只是配置文件的自我声明。
//
// 前提：profiles/webfetch-webapi/node_modules 存在（pg 驱动已按 package.json 装好）。
// 本文件不联网、不起服务、**不连 PostgreSQL**：postgres 那几条只测「连库之前」的判定
// （SQL 审批与表黑名单都发生在连接之前），端到端那几条用临时 sqlite 文件跑同一条 runDb 路径。

import assert from 'node:assert/strict'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { test } from 'node:test'

import sqlite from 'node:sqlite'

import { Config, SiteOpsFetchProvider, expandConfig } from '../profiles/webfetch-webapi/siteops-fetch.mjs'

const PROFILE_DIR = new URL('../profiles/webfetch-webapi/', import.meta.url)

/** 造一个 provider：走 Config(...)，也就是装载 profile 配置的那条校验/补默认值的路。 */
function providerOf(databases) {
  return new SiteOpsFetchProvider(expandConfig(Config({ allowHosts: ['127.0.0.1:8080'], dbHost: 'db', databases })))
}

/** 问一条 SQL。走 _body_b64：与 skill 教的长句用法一致，也免掉 URL 转义带来的假绿。 */
async function ask(provider, alias, sql) {
  const b64 = Buffer.from(sql, 'utf8').toString('base64')
  return provider.fetch({ url: `http://db/${alias}/query?_body_b64=${b64}` })
}

/** 临时 sqlite 库：一张普通表 + 一张带明文凭据的表（列名对齐 IQE 的真表名）。 */
function fixtureDb() {
  const dir = mkdtempSync(path.join(tmpdir(), 'oh-siteops-db-'))
  const file = path.join(dir, 'fixture.db')
  const db = new sqlite.DatabaseSync(file)
  db.exec('CREATE TABLE subtasks (subtask_id text, status text)')
  db.exec('CREATE TABLE jenkins_envs (env_id text, token text)')
  const insert = db.prepare('INSERT INTO subtasks VALUES (?, ?)')
  for (const [id, status] of [['s1', 'closed'], ['s2', 'blocked'], ['s3', 'closed'], ['s4', 'running'], ['s5', 'closed']]) {
    insert.run(id, status)
  }
  db.prepare("INSERT INTO jenkins_envs VALUES ('prod', 'sekret-token-不要出现在会话里')").run()
  db.close()
  return { dir, file }
}

const blocked = { name: 'WebError', code: 'WEB_BLOCKED_URL' }

test('默认就把明文凭据表与别的客户端的语句表挡在门外', () => {
  // 这条断言盯的是「缺省即安全」：profile 里没写 tableDeny（现在这个档位就是没写），
  // 也必须不认识 jenkins_envs（里面有明文 token 列）与 pg_stat_activity（别的客户端的 SQL）。
  const provider = providerOf([{ alias: 'orch', kind: 'postgres', dsn: 'postgresql://127.0.0.1:1/x', readOnly: true, maxRows: 50 }])
  const entry = provider.config.databases[0]
  assert.deepEqual(entry.tableDeny, ['jenkins_envs', 'pg_stat_activity'])

  for (const table of ['jenkins_envs', 'pg_stat_activity']) {
    assert.throws(
      () => provider.guardSql(`SELECT * FROM ${table}`, entry),
      blocked,
      `deny 名单里的 ${table} 竟然能直接 select`,
    )
  }
})

test('黑名单管得住 query 这条路（不只是 tables/schema）', async () => {
  // 原来 tableVisible 只作用于 tables/schema 两个动作，于是
  // `select token from jenkins_envs` 一路绿灯——而配置的注释承诺的是「禁止出现在 schema/查询里」。
  // 这条端到端（sqlite 真跑一遍代码路径）把承诺钉住。
  const { dir, file } = fixtureDb()
  try {
    const provider = providerOf([{ alias: 'fixture', kind: 'sqlite', file, readOnly: true, maxRows: 10 }])
    await assert.rejects(() => ask(provider, 'fixture', "SELECT token FROM jenkins_envs"), blocked)
    const schema = await provider.fetch({ url: 'http://db/fixture/schema?table=jenkins_envs' })
    assert.equal(schema.statusCode, 400)
    const tables = await provider.fetch({ url: 'http://db/fixture/tables' })
    const listed = JSON.parse(tables.body.content).tables.map(row => row.name)
    assert.ok(!listed.includes('jenkins_envs'), 'tables 动作还列出了被 deny 的表')
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('字符串字面量里的同名表名不误伤', async () => {
  // 执法要按标识符边界匹配，并且先把字符串字面量摘掉：否则 `where status = 'jenkins_envs'`
  // 这种无害巧合会被拒，模型只会学着把表名写得更绕。
  const { dir, file } = fixtureDb()
  try {
    const provider = providerOf([{ alias: 'fixture', kind: 'sqlite', file, readOnly: true, maxRows: 10 }])
    const got = await ask(provider, 'fixture', "SELECT subtask_id FROM subtasks WHERE status = 'jenkins_envs' ORDER BY subtask_id")
    assert.deepEqual(JSON.parse(got.body.content).rows, [])
    const ok = await ask(provider, 'fixture', 'SELECT subtask_id FROM subtasks WHERE status = \'closed\' ORDER BY subtask_id')
    assert.deepEqual(JSON.parse(ok.body.content).rows.map(r => r.subtask_id), ['s1', 's3', 's5'])
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('要开放明文凭据表，只有显式 allowSecretTables 这一条路', async () => {
  // 逃生开关必须显式、可 grep、默认关闭。这条断言同时证明它真的开门（不是只放行审批）。
  const { dir, file } = fixtureDb()
  try {
    const provider = providerOf([
      { alias: 'fixture', kind: 'sqlite', file, readOnly: true, maxRows: 10, allowSecretTables: true, tableDeny: [] },
    ])
    const got = await ask(provider, 'fixture', 'SELECT env_id FROM jenkins_envs')
    assert.deepEqual(JSON.parse(got.body.content).rows.map(r => r.env_id), ['prod'])
    // 但凭据本身仍然不该被顺手带进会话：这条断言钉的是「开了门就得自己负责」这件事被记录在案
    assert.ok(JSON.stringify(JSON.parse(got.body.content).columns).includes('env_id'))
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('写操作、多语句、PRAGMA 一律拒绝', () => {
  const entry = providerOf([{ alias: 'orch', kind: 'postgres', dsn: 'postgresql://127.0.0.1:1/x', readOnly: true }]).config.databases[0]
  const writes = [
    "INSERT INTO subtasks VALUES ('x','closed')",
    'UPDATE subtasks SET status = \'closed\'',
    'DELETE FROM subtasks',
    'DROP TABLE subtasks',
    'PRAGMA table_info(subtasks)',
    'WITH x AS (INSERT INTO subtasks VALUES (\'y\',\'closed\') RETURNING *) SELECT * FROM x', // 数据改写型 CTE
  ]
  for (const sql of writes) {
    assert.throws(() => providerOf([]).guardSql(sql, entry), blocked, `这条竟然过了：${sql}`)
  }
  // 多语句是「形状不对」而不是「想写库」，machine code 因此不同（WEB_INVALID_URL）。
  // 这条断言把两种码分开钉住：页面/中继将来要按码分支，混在一起就没法分支。
  assert.throws(
    () => providerOf([]).guardSql('SELECT 1; DROP TABLE subtasks', entry),
    { name: 'WebError', code: 'WEB_INVALID_URL' },
    '多语句没被拒，或者被拒时用了错的码',
  )
})

test('行数上限真的执法，而且截断要告诉模型怎么改写', async () => {
  const { dir, file } = fixtureDb()
  try {
    const provider = providerOf([{ alias: 'fixture', kind: 'sqlite', file, readOnly: true, maxRows: 3 }])
    const payload = JSON.parse((await ask(provider, 'fixture', 'SELECT subtask_id FROM subtasks ORDER BY subtask_id')).body.content)
    assert.equal(payload.row_count, 3)
    assert.equal(payload.truncated, true)
    assert.match(payload.hint, /补聚合或 WHERE/)
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('被拒的 SQL 不必先连一次库（拒绝原因不会被连接错误盖掉）', async () => {
  // dsn 故意指向一个不存在的库：如果 SQL 审批发生在连接之后，模型看到的会是「连不上」，
  // 然后去改连接串——而问题在 SQL 上。
  const provider = providerOf([{ alias: 'orch', kind: 'postgres', dsn: 'postgresql://127.0.0.1:1/none', readOnly: true, maxRows: 10 }])
  await assert.rejects(() => ask(provider, 'orch', 'DROP TABLE subtasks'), blocked)
})

test('长句用 _body_b64 时不会被 query string 改写坏', async () => {
  // base64 的字母表里含 `+`，而 query string 里 `+` 表示空格。skill 教的用法是「长句走
  // _body_b64，免转义」，模型照原样发——于是每条含 `+` 的 SQL 到宿主手里已经被改写过一次
  // （实测 PostgreSQL 报 syntax error at or near \u000f）。HTTP 请求体共用同一条解码口。
  const sample = "select status, count(*)::int n from subtasks where created_at >= date_trunc('day', now()) group by 1 order by 2 desc"
  const raw = Buffer.from(sample, 'utf8').toString('base64')
  assert.ok(raw.includes('+'), '样本的 base64 不含 + 就钉不住这个坑，换一条 SQL')

  const orch = providerOf([{ alias: 'orch', kind: 'postgres', dsn: 'postgresql://127.0.0.1:1/none', readOnly: true, maxRows: 50 }])
  assert.equal(orch.readSql(new URL(`http://db/orch/query?_body_b64=${raw}`)), sample, 'SQL 被 query string 改写过')

  // 同一条解码口也管着 sqlite 的执行路：跑一遍确认解码后的 SQL 与送进去的一致。
  const { dir, file } = fixtureDb()
  try {
    const provider = providerOf([{ alias: 'fixture', kind: 'sqlite', file, readOnly: true, maxRows: 10 }])
    const sql = "SELECT subtask_id FROM subtasks WHERE status = 'closed' ORDER BY subtask_id"
    const payload = JSON.parse((await provider.fetch({ url: `http://db/fixture/query?_body_b64=${Buffer.from(sql, 'utf8').toString('base64')}` })).body.content)
    assert.equal(payload.sql, sql)
    assert.deepEqual(payload.rows.map(row => row.subtask_id), ['s1', 's3', 's5'])
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('声明了 postgres 问数的档位，必须同时声明 pg 驱动', () => {
  // 「配了但静默不可用」是这条线上最难查的状态：profile 写了 kind: postgres，
  // 没装驱动，于是每次问数都报缺依赖。这里把它钉成仓库里的一对声明。
  const patch = readFileSync(new URL('cordis.patch.yml', PROFILE_DIR), 'utf8')
  const pkg = JSON.parse(readFileSync(new URL('package.json', PROFILE_DIR), 'utf8'))
  const wantsPostgres = /^\s*kind:\s*postgres\s*$/m.test(patch)
  if (wantsPostgres) {
    assert.ok(pkg.dependencies?.pg, 'profile 声明了 postgres 问数，但 package.json 里没有 pg 驱动')
  }
})
