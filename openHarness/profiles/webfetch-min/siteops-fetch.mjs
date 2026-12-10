// SiteOps fetch provider：把 web_fetch 这一个工具变成「站点操作」通道。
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
})

/** 带 machine code 的错误（对齐 dsh-web 的 WebError 形状）。 */
function siteError(message, code, cause) {
  const error = new Error(message, cause ? { cause } : undefined)
  error.name = 'WebError'
  error.code = code
  return error
}

export class SiteOpsFetchProvider {
  id = LOCAL_FETCH_PROVIDER_ID
  title = 'SiteOps (内网可达 / 方法可指定 / 凭据宿主侧注入)'
  description = {
    zh: '面向内部站点运维的抓取通道：可访问内网与 loopback，URL 里指定方法与请求体，凭据由配置按主机注入。',
    en: 'Internal-site operations channel: loopback and private hosts allowed, HTTP method and body carried in the URL, credentials injected host-side from config.',
  }

  constructor(config) {
    this.config = config
  }

  available() {
    return this.config.allowHosts.length > 0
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
    if (!this.allowed(url)) {
      throw siteError(`host "${url.hostname}" is not in siteops allowHosts`, 'WEB_BLOCKED_URL')
    }

    const params = url.searchParams
    const method = (params.get('_method') ?? 'GET').toUpperCase()
    if (!METHODS.has(method)) throw siteError(`method "${method}" is not allowed`, 'WEB_INVALID_URL')

    const raw = params.get('_body_b64')
    const body = raw !== null ? Buffer.from(raw, 'base64').toString('utf8') : params.get('_body')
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
}

export function apply(ctx, config) {
  ctx.web.registerFetchProvider(new SiteOpsFetchProvider(config))
}
