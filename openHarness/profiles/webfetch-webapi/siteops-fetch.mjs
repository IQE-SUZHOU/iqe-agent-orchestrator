// SiteOps fetch provider：把 web_fetch 这一个工具变成「站点操作 + 数据库问数」通道。
//
// 数据库部分（虚拟主机，默认 http://db/）：
//   GET http://db/<alias>/tables                        列出表与视图
//   GET http://db/<alias>/schema?table=machine          列定义 + 行数 + 3 行样例
//   GET http://db/<alias>/query?sql=<URL 编码 SQL>      执行只读 SQL
//   GET http://db/<alias>/query?_body_b64=<base64 SQL>  同上（SQL 较长时用，免转义）
// 只配了一个库时可省略 /<alias> 段。SQLite 走 node:sqlite（零 npm 依赖），
// 三重执法：只读打开 + 仅 SELECT/WITH + 行数上限。
// 仍然只有一个面向模型的工具、一个 {url} 参数；方法 / 请求体 / 凭据全部编码进 URL 查询参数，
// 由本 provider 在宿主侧还原并按 host 注入凭据（密钥不进 prompt、不进会话日志）。
//
// URL 约定（skill 里教给模型）：
//   _method=GET|POST|PUT|PATCH|DELETE        默认 GET
//   _body=<string>                           请求体（URL 编码）
//   _body_b64=<base64>                       请求体（优先于 _body，适合 JSON/二进制文本）
//   _ctype=<mime>                            Content-Type，默认 application/json
//   _raw=1                                   跳过 HTML→Markdown（直接返回原始文本）
// 例：POST 触发 Jenkins 构建
//   web_fetch("https://jenkins/job/demo/buildWithParameters?_method=POST&_body=BRANCH%3Dmain")

import z from '@deepseek-ai/schemastery'

export const name = 'siteops-fetch'
export const inject = ['web']

export const LOCAL_FETCH_PROVIDER_ID = 'siteops'

/** 控制参数前缀：这些查询参数不会被转发给目标站点。 */
const CONTROL = new Set(['_method', '_body', '_body_b64', '_ctype', '_raw'])

/** 允许的方法集合。 */
const METHODS = new Set(['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD'])

export const Config = z.object({
  /** 允许访问的 host（可含端口）：精确匹配或作为前缀匹配 host:port。空数组 = 拒绝所有。 */
  allowHosts: z.array(z.string()).default([]),
  /** 按 host 注入的凭据头：{ host, headers: { Name: Value } }。 */
  credentials: z.array(z.object({ host: z.string().required(), headers: z.dict(z.string()) })).default([]),
  /** 最大响应字节。 */
  maxResponseBytes: z.number().default(2_000_000),
  /** 最大返回给模型的字符数。 */
  maxBodyChars: z.number().default(120_000),
  /** 单次请求超时（ms）。 */
  timeoutMs: z.number().default(20_000),
  /** User-Agent。 */
  userAgent: z.string().default('dsh-siteops/1.0'),
  /** 问数虚拟主机名（不需要网络可达）。 */
  dbHost: z.string().default('db'),
  /** 单条问数 SQL 的服务器端超时（ms，目前用于 postgres 的 statement_timeout）。 */
  dbTimeoutMs: z.number().default(15000),
  /** 可问数的库：{ alias, kind, file, readOnly, maxRows, tableDeny }。 */
  databases: z.array(z.object({
    alias: z.string().required(),
    /** 目前支持 sqlite（node:sqlite，零依赖）与 postgres（需 `dsh plugin --profile <p> add pg`）。 */
    kind: z.string().default('sqlite'),
    /** sqlite 库文件绝对路径。 */
    file: z.string().default(''),
    /** postgres/mysql 连接串（写在 profile 配置里，不进 prompt、不进会话日志）。 */
    dsn: z.string().default(''),
    /** postgres 的 schema 名。 */
    schema: z.string().default('public'),
    /** 只读执法（默认 true：只允许 SELECT/WITH + 只读打开）。 */
    readOnly: z.boolean().default(true),
    /** 单次查询返回行数上限。 */
    maxRows: z.number().default(200),
    /** 禁止出现在 schema/查询里的表（黑名单）。 */
    tableDeny: z.array(z.string()).default([]),
    /** 显式打开 DEFAULT_TABLE_DENY 里的表。默认 false：宁可问不到，也不把凭据面敞开。 */
    allowSecretTables: z.boolean().default(false),
  })).default([]),
})

/**
 * 每个库都默认deny的表（不用 profile 写、也不用记）：
 * - `jenkins_envs`：里面有 `token` **明文列**，`/schema?table=` 还会顺手给 3 行样例，
 *   等于把凭据直接喂进会话。要读它请在 profile 里显式写 `allowSecretTables: true`。
 * - `pg_stat_activity`：显示的是**别的客户端**正在跑的 SQL 与连接信息。这个通道是聊天页
 *   能驱动的，不该让它看见别人的语句。
 */
const DEFAULT_TABLE_DENY = ['jenkins_envs', 'pg_stat_activity']

/** 带 machine code 的错误（对齐 dsh-web 的 WebError 形状）。 */
function siteError(message, code, cause) {
  const error = new Error(message, cause ? { cause } : undefined)
  error.name = 'WebError'
  error.code = code
  return error
}

/**
 * 解 `_body_b64`（SQL 与 HTTP 请求体共用）。
 *
 * 为什么要先把空格换回 `+`：query string 里 `+` 表示空格，而 base64 的字母表里就有 `+`。
 * skill 教的用法是「长句用 _body_b64，免转义」，于是模型照原样发；到了宿主手里，凡是含 `+`
 * 的 base64 都已经被改写过一次——SQL 变成乱码（实测报 syntax error at or near \u000f），
 * POST 的 JSON 体同样会断。base64 里不可能出现空格，所以这个还原是无歧义的。
 */
function decodeB64(value) {
  return Buffer.from(String(value).replace(/ /g, '+'), 'base64').toString('utf8')
}

export class SiteOpsFetchProvider {
  id = LOCAL_FETCH_PROVIDER_ID
  title = 'SiteOps (内网可达 / 方法可指定 / 凭据宿主侧注入)'
  description = {
    zh: '面向内部站点运维的抓取通道：可访问内网与 loopback，URL 里指定方法与请求体，凭据由配置按主机注入。',
    en: 'Internal-site operations channel: loopback and private hosts allowed, HTTP method and body carried in the URL, credentials injected host-side from config.',
  }

  constructor(config) {
    // 把默认 deny 合进每个库的黑名单。为什么在构造期做而不是在读取处做：配置里没写
    // tableDeny 的库（现在这个档位就是）也必须「不认识」那张明文表，缺省即安全。
    this.config = {
      ...config,
      databases: (config.databases ?? []).map(entry => ({
        ...entry,
        tableDeny: entry.allowSecretTables === true
          ? [...(entry.tableDeny ?? [])]
          : [...new Set([...DEFAULT_TABLE_DENY, ...(entry.tableDeny ?? [])])],
      })),
    }
  }

  available() {
    return this.config.allowHosts.length > 0 || this.config.databases.length > 0
  }

  /** host 是否在允许列表内（精确匹配 host，或 host:port 前缀匹配；`"*"` = 允许全部）。 */
  allowed(url) {
    const withPort = url.port ? `${url.hostname}:${url.port}` : url.hostname
    return this.config.allowHosts.some(entry => {
      const host = entry.trim()
      if (!host) return false
      if (host === '*') return true
      if (host === url.hostname || host === withPort) return true
      // 允许 "*.example.com" 形式的后缀匹配
      if (host.startsWith('*.')) return url.hostname.endsWith(host.slice(1))
      return false
    })
  }

  headersFor(url) {
    const withPort = url.port ? `${url.hostname}:${url.port}` : url.hostname
    const headers = { 'user-agent': this.config.userAgent, accept: '*/*' }
    for (const entry of this.config.credentials) {
      if (entry.host === url.hostname || entry.host === withPort) Object.assign(headers, entry.headers)
    }
    return headers
  }

  async fetch(request, signal) {
    let url
    try {
      url = new URL(request.url)
    } catch (cause) {
      throw siteError(`invalid URL: ${request.url}`, 'WEB_INVALID_URL', cause)
    }
    if (url.protocol !== 'http:' && url.protocol !== 'https:') {
      throw siteError(`unsupported URL scheme "${url.protocol}"`, 'WEB_INVALID_URL')
    }
    // 问数虚拟主机：不走网络，直接打到本地/内网数据库。
    if (url.hostname === this.config.dbHost) return await this.runDb(url)
    if (!this.allowed(url)) {
      // 光说「不在白名单里」等于把一次死路留给模型自己猜：实测它就是这么撞的——
      // 猜了 orchestrator:8080，被拒之后没有任何信息告诉它哪个名字才是对的。
      // 列出放行的主机不算泄露：它本来就只能打到这些上；列出来是把死路改成一次纠正。
      const listed = this.config.allowHosts.map((h) => String(h).trim()).filter((h) => h !== "" && h !== "*")
      const hint = listed.length > 0
        ? `。这一运行时只放行 ${listed.map((h) => `http://${h}`).join(' / ')} —— 主机串由宿主注入，照它写，别自己拼服务名、别猜端口。`
        : `。这一运行时没有放行任何 HTTP 主机，只有问数虚拟主机 http://${this.config.dbHost}/ 可用。`
      throw siteError(`host "${url.hostname}" is not in siteops allowHosts${hint}`, 'WEB_BLOCKED_URL')
    }

    const params = url.searchParams
    const method = (params.get('_method') ?? 'GET').toUpperCase()
    if (!METHODS.has(method)) throw siteError(`method "${method}" is not allowed`, 'WEB_INVALID_URL')

    const raw = params.get('_body_b64')
    const body = raw !== null ? decodeB64(raw) : params.get('_body')
    const requestContentType = params.get('_ctype') ?? 'application/json'

    // 剥掉控制参数，目标站点看到的就是 skill 里写的真实 API URL。
    for (const key of [...params.keys()]) if (CONTROL.has(key)) params.delete(key)
    const cleanUrl = url.toString()

    const headers = this.headersFor(url)
    // GET/HEAD 不携带请求体：控制参数只是声明方式，剥离后不应残留 body。
    const sendBody = body !== null && body !== undefined && method !== 'GET' && method !== 'HEAD'
    if (sendBody) headers['content-type'] = requestContentType

    const controller = new AbortController()
    const deadline = setTimeout(() => controller.abort(), this.config.timeoutMs)
    const onAbort = () => controller.abort()
    signal?.addEventListener('abort', onAbort)

    let response
    try {
      const { fetch } = await import('undici')
      response = await fetch(cleanUrl, {
        method,
        headers,
        body: sendBody ? body : undefined,
        redirect: 'manual',
        signal: controller.signal,
      })
    } catch (cause) {
      throw siteError(`request failed: ${cause?.message ?? cause}`, 'WEB_PROVIDER_ERROR', cause)
    } finally {
      clearTimeout(deadline)
      signal?.removeEventListener('abort', onAbort)
    }

    const chunks = []
    let bytes = 0
    let truncatedByBytes = false
    for await (const chunk of response.body) {
      bytes += chunk.length
      if (bytes <= this.config.maxResponseBytes) chunks.push(chunk)
      else { truncatedByBytes = true; await response.body.cancel?.(); break }
    }
    const text = Buffer.concat(chunks).toString('utf8')
    const contentType = (response.headers.get('content-type') ?? '').replace(/;.*$/s, '').trim().toLowerCase()
    const kind = contentType === 'text/html' || contentType === 'application/xhtml+xml' ? 'html' : 'text'
    const truncated = truncatedByBytes || text.length > this.config.maxBodyChars
    const content = truncated ? text.slice(0, this.config.maxBodyChars) : text

    return { url: cleanUrl, statusCode: response.status, body: { kind, content }, truncated }
  }

  // ==== 数据库问数（虚拟主机）====

  /** 供 available() 使用：是否配置了库。 */
  get hasDatabases() {
    return this.config.databases.length > 0
  }

  /** 按别名找库配置。 */
  dbByAlias(alias) {
    return this.config.databases.find(entry => entry.alias === alias)
  }

  /** 把 path 切成 { alias, action, rest }；只有一个库时允许省略 alias。 */
  parseDbPath(url) {
    const parts = url.pathname.split('/').filter(part => part !== '')
    const solo = this.config.databases.length === 1
    const known = new Set(['tables', 'schema', 'query'])
    if (parts.length === 0) return { alias: null, action: 'index' }
    if (known.has(parts[0]) && solo) return { alias: this.config.databases[0].alias, action: parts[0] }
    const entry = this.dbByAlias(parts[0])
    if (entry === undefined) return { alias: parts[0], action: 'unknown-alias' }
    return { alias: entry.alias, action: parts[1] ?? 'index' }
  }

  /** 表名白/黑名单判定。 */
  tableVisible(entry, table) {
    return !entry.tableDeny.some(deny => deny === table)
  }

  /** 打开 sqlite（只读），返回 DatabaseSync。 */
  async openSqlite(entry) {
    if (entry.kind !== 'sqlite') {
      throw siteError(`数据库 kind "${entry.kind}" 暂不支持（当前实现：sqlite）`, 'WEB_INVALID_URL')
    }
    if (entry.file === '') throw siteError(`库 "${entry.alias}" 未配置 file 路径`, 'WEB_INVALID_URL')
    let sqlite
    try {
      sqlite = await import('node:sqlite')
    } catch (cause) {
      throw siteError('node:sqlite 不可用（需 Node >= 22.5）', 'WEB_PROVIDER_ERROR', cause)
    }
    try {
      return new sqlite.DatabaseSync(entry.file, { readOnly: true })
    } catch (cause) {
      throw siteError(`打开库 "${entry.alias}" 失败：${cause?.message ?? cause}`, 'WEB_PROVIDER_ERROR', cause)
    }
  }

  /** 只读 SQL 执法：单语句 + 仅 SELECT/WITH + 无 DML/DDL 关键字。 */
  guardSql(raw, entry) {
    let sql = String(raw ?? '').replace(/^﻿/, '').trim().replace(/;\s*$/, '')
    if (sql === '') throw siteError('缺少 SQL：用 ?sql= 或 ?_body_b64=', 'WEB_INVALID_URL')
    if (sql.includes(';')) throw siteError('一次只允许一条语句', 'WEB_INVALID_URL')
    const first = sql.split(/\s+/)[0].toUpperCase()
    if (entry.readOnly && first !== 'SELECT' && first !== 'WITH') {
      throw siteError(`只读库只允许 SELECT/WITH，收到 "${first}"`, 'WEB_BLOCKED_URL')
    }
    const stripped = sql.replace(/'(?:[^']|'')*'/g, "''").replace(/"(?:[^"]|"")*"/g, '""')
    if (entry.readOnly && /\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|ATTACH|DETACH|VACUUM|REPLACE|PRAGMA)\b/i.test(stripped)) {
      throw siteError('SQL 含写操作或 PRAGMA，只读库拒绝', 'WEB_BLOCKED_URL')
    }
    // 黑名单必须也管住 query 这条路。原来只有 tables/schema 两个动作查 tableVisible，
    // 于是 `select token from jenkins_envs` 一路绿灯——而配置注释承诺的是「禁止出现在
    // schema/查询里」。这里把承诺补齐：先把字符串字面量摘掉（stripped）再按标识符边界匹配，
    // 所以 `where job = 'jenkins_envs'` 这种巧合不会误伤。
    for (const deny of entry.tableDeny) {
      const pattern = new RegExp(`\\b${deny.replace(/[^\w]/g, '_')}\\b`, 'i')
      if (pattern.test(stripped)) {
        throw siteError(
          `表 "${deny}" 不可问（在 deny 名单里；确实需要就在 profile 里显式写 allowSecretTables: true）`,
          'WEB_BLOCKED_URL',
        )
      }
    }
    return sql
  }

  /** 从 URL 里取 SQL：`?sql=` / `?q=` / 长句用 `?_body_b64=`。 */
  readSql(url) {
    const encoded = url.searchParams.get('_body_b64')
    if (encoded !== null) return decodeB64(encoded)
    return url.searchParams.get('sql') ?? url.searchParams.get('q') ?? ''
  }

  /** 执行一次问数请求。 */
  async runDb(url) {
    const started = Date.now()
    const { alias, action } = this.parseDbPath(url)
    const render = (statusCode, payload, displayPath) => ({
      url: `http://${this.config.dbHost}${displayPath}`,
      statusCode,
      body: { kind: 'text', content: JSON.stringify(payload) },
      truncated: false,
    })

    if (action === 'index') {
      const listing = this.config.databases.map(entry => ({ alias: entry.alias, kind: entry.kind, read_only: entry.readOnly }))
      return render(200, { databases: listing, usage: 'GET /<alias>/tables | /<alias>/schema?table=T | /<alias>/query?sql=SELECT...' }, url.pathname)
    }
    const entry = this.dbByAlias(alias)
    if (entry === undefined) {
      return render(400, { error: `未知数据库 "${alias}"`, available: this.config.databases.map(e => e.alias) }, url.pathname)
    }
    if (entry.kind === 'postgres') return await this.runPg(url, entry, action, started)

    const db = await this.openSqlite(entry)
    try {
      if (action === 'tables') {
        const rows = db.prepare(
          "SELECT type, name FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name",
        ).all().filter(row => this.tableVisible(entry, row.name))
        const withCounts = rows.map(row => {
          let count = null
          try {
            count = db.prepare(`SELECT COUNT(*) AS c FROM "${row.name.replaceAll('"', '""')}"`).get().c
          } catch { /* 视图计数失败不影响列表 */ }
          return { type: row.type, name: row.name, row_count: count }
        })
        return render(200, { database: alias, tables: withCounts, elapsed_ms: Date.now() - started }, url.pathname)
      }

      if (action === 'schema') {
        const table = url.searchParams.get('table') ?? ''
        const known = db.prepare(
          "SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%'",
        ).all().map(row => row.name)
        if (table === '' || !known.includes(table) || !this.tableVisible(entry, table)) {
          return render(400, { error: `表 "${table}" 不存在或不可见`, tables: known.filter(t => this.tableVisible(entry, t)) }, url.pathname)
        }
        const quoted = table.replaceAll('"', '""')
        const columns = db.prepare('SELECT name, type, "notnull", dflt_value, pk FROM pragma_table_info(?)').all(table)
        const rowTotal = db.prepare(`SELECT COUNT(*) AS c FROM "${quoted}"`).get().c
        const samples = db.prepare(`SELECT * FROM "${quoted}" LIMIT 3`).all()
        return render(200, { database: alias, table, columns, row_count: rowTotal, samples, elapsed_ms: Date.now() - started }, url.pathname)
      }

      if (action === 'query') {
        const sql = this.guardSql(this.readSql(url), entry)
        const cap = entry.maxRows
        const wrapped = `SELECT * FROM ( ${sql} ) LIMIT ${cap + 1}`
        const statement = db.prepare(wrapped)
        const rows = statement.all()
        const truncated = rows.length > cap
        const kept = truncated ? rows.slice(0, cap) : rows
        const columns = kept.length > 0 ? Object.keys(kept[0]) : []
        return render(200, {
          database: alias,
          sql,
          columns,
          rows: kept,
          row_count: kept.length,
          truncated,
          ...(truncated ? { hint: `结果被截断到 ${cap} 行，请补聚合或 WHERE` } : {}),
          elapsed_ms: Date.now() - started,
        }, `/${alias}/query`)
      }

      return render(400, { error: `未知动作 "${action}"`, usage: 'tables | schema?table=T | query?sql=...' }, url.pathname)
    } catch (error) {
      if (error?.name === 'WebError') throw error
      return render(400, { error: `SQL 执行失败：${error?.message ?? error}`, hint: '先 /schema 看清列名再改写 SQL' }, url.pathname)
    } finally {
      try { db.close() } catch { /* 忽略 */ }
    }
  }

  /** postgres 问数：pg 驱动 + 会话级只读 + 行数上限。 */
  async runPg(url, entry, action, started) {
    const render = (statusCode, payload, displayPath) => ({
      url: `http://${this.config.dbHost}/${entry.alias}/${displayPath}`,
      statusCode,
      body: { kind: 'text', content: JSON.stringify(payload) },
      truncated: false,
    })
    // 先审 SQL 再连库：被拒的语句不该花一次连接，也不该让「连不上」这种错误盖掉真正的
    // 拒绝原因——不然模型会照着错误去改连接串，而问题其实在 SQL 上。
    const sql = action === 'query' ? this.guardSql(this.readSql(url), entry) : ''
    let pg
    try {
      const loaded = await import('pg')
      pg = loaded.default ?? loaded
    } catch (cause) {
      throw siteError('缺少 pg 驱动，安装：dsh plugin --profile <profile> add pg', 'WEB_PROVIDER_ERROR', cause)
    }
    if (entry.dsn === '') throw siteError(`库 "${entry.alias}" 未配置 dsn`, 'WEB_INVALID_URL')

    const client = new pg.Client({ connectionString: entry.dsn, connectionTimeoutMillis: 8000 })
    try {
      await client.connect()
      await client.query(`SET statement_timeout = ${Math.max(1, Math.round(this.config.dbTimeoutMs))}`)
      if (entry.readOnly) await client.query('SET default_transaction_read_only = on')
      const schemaName = entry.schema

      if (action === 'tables') {
        const { rows } = await client.query(
          `SELECT table_name AS name,
                  CASE WHEN table_type = 'VIEW' THEN 'view' ELSE 'table' END AS type,
                  c.reltuples::bigint AS approx_rows
             FROM information_schema.tables t
        LEFT JOIN pg_class c ON c.relname = t.table_name
        LEFT JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = t.table_schema
            WHERE t.table_schema = $1
            ORDER BY 1`,
          [schemaName],
        )
        const tables = rows.filter(row => this.tableVisible(entry, row.name))
        return render(200, { database: entry.alias, schema: schemaName, tables, elapsed_ms: Date.now() - started }, 'tables')
      }

      if (action === 'schema') {
        const table = url.searchParams.get('table') ?? ''
        if (table === '' || !this.tableVisible(entry, table)) {
          return render(400, { error: `表 "${table}" 不可见` }, 'schema')
        }
        const cols = await client.query(
          `SELECT column_name AS name, data_type AS type, is_nullable = 'YES' AS nullable, column_default AS dflt
             FROM information_schema.columns WHERE table_schema = $1 AND table_name = $2 ORDER BY ordinal_position`,
          [schemaName, table],
        )
        if (cols.rows.length === 0) return render(400, { error: `表 "${table}" 不存在于 schema "${schemaName}"` }, 'schema')
        const samples = await client.query(`SELECT * FROM "${schemaName}"."${table.replaceAll('"', '""')}" LIMIT 3`)
        return render(200, {
          database: entry.alias, table, columns: cols.rows, samples: samples.rows, elapsed_ms: Date.now() - started,
        }, 'schema')
      }

      if (action === 'query') {
        const cap = entry.maxRows
        const result = await client.query(`SELECT * FROM ( ${sql} ) AS _dsh_q LIMIT ${cap + 1}`)
        const truncated = result.rows.length > cap
        const rows = truncated ? result.rows.slice(0, cap) : result.rows
        return render(200, {
          database: entry.alias, sql, columns: result.fields.map(f => f.name), rows,
          row_count: rows.length, truncated,
          ...(truncated ? { hint: `结果被截断到 ${cap} 行，请补聚合或 WHERE` } : {}),
          elapsed_ms: Date.now() - started,
        }, 'query')
      }

      return render(400, { error: `未知动作 "${action}"`, usage: 'tables | schema?table=T | query?sql=...' }, 'index')
    } catch (error) {
      if (error?.name === 'WebError') throw error
      return render(400, { error: `SQL 执行失败：${error?.message ?? error}`, hint: '先 /schema 看清列名再改写 SQL' }, 'query')
    } finally {
      try { await client.end() } catch { /* 忽略 */ }
    }
  }
}

/**
 * `${VAR}` / `${VAR:-兜底值}` 展开。
 *
 * 为什么需要它：容器里「编排层在哪」「问数用哪个库」「token 是什么」都由部署清单注入环境变量。
 * 把这三样写死进 cordis.patch.yml 会有两个后果——配置文件是要进仓库的，而连接串里带着口令；
 * 同一份 profile 也没法在本机与集群之间复用。所以仓库里只写变量名，值留在环境里。
 *
 * 展开只发生在插件加载时，模型看不到这些值、也没有任何工具能读它们；
 * 缺变量时保留空串并往 stderr 提示一次，避免「配了但静默不可用」这种最难查的状态。
 */
const ENV_REF = /\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}/g

export function expandEnv(text) {
  if (typeof text !== 'string' || !text.includes('${')) return text
  return text.replace(ENV_REF, (_all, name, fallback) => {
    const value = process.env[name]
    if (value !== undefined) return value
    if (fallback !== undefined) return fallback
    if (!missingWarned.has(name)) {
      missingWarned.add(name)
      process.stderr.write(`[siteops-fetch] 配置引用的环境变量 ${name} 未设置（该能力会不可用，不是配错了）\n`)
    }
    return ''
  })
}
const missingWarned = new Set()

/** 只在「会泄露凭据或决定能不能连上」的几处字段做展开，其余配置保持原样。 */
export function expandConfig(config) {
  const out = { ...config }
  out.allowHosts = (config.allowHosts ?? []).map(expandEnv)
  out.dbHost = expandEnv(config.dbHost ?? 'db')
  out.credentials = (config.credentials ?? []).map(entry => ({
    host: expandEnv(entry.host),
    headers: Object.fromEntries(Object.entries(entry.headers ?? {}).map(([k, v]) => [expandEnv(k), expandEnv(v)])),
  }))
  out.databases = (config.databases ?? []).map(entry => ({
    ...entry,
    file: expandEnv(entry.file ?? ''),
    dsn: expandEnv(entry.dsn ?? ''),
    schema: expandEnv(entry.schema ?? 'public'),
  }))
  return out
}

export function apply(ctx, config) {
  ctx.web.registerFetchProvider(new SiteOpsFetchProvider(expandConfig(config)))
}
