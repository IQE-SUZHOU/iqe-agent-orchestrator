// 写操作闸门：按「爆炸半径」分档拦住 web_fetch 的写调用，并在放行时留下审计行。
// 挂在 ctx.tools.guard()——单调执行门，位于 tools/pre-execute 之后、工具正文之前，
// 后续任何监听都无法把拒绝翻回允许（官方语义）。
//
// 为什么不是「GET 全放、其它全拦」那么粗：
// 一条自然的问答线（「今天跑了多少条？」）全程只读；但「触发一轮巡检」「重放这条任务」
// 是这套控制台真正要支持的动作，一律拦掉就等于助手只能读不能做任何事。
// 也不能反过来按 HTTP 方法判好坏：`PUT /api/agents/contracts/...` 会改掉 12 个 agent 的运行时契约
// （影响后面所有任务），`POST /api/scan` 只是跑一轮巡检（可重复、无破坏）。
// 所以分档的刻度是**改动能影响多远**，不是动词长什么样：
//   G0 只读            —— 默认放行
//   G1 受控写          —— 允许，但每次调用都在 stderr 留一行审计（谁、什么时候、动了什么）
//   G2 永久禁止        —— 无论怎么配、有没有逃生开关都不放行
//
// 诚实说明「闸门管不到什么」：G1 的本意是「先复述影响、等用户确认，再执行」。
// 闸门只能判定**能不能写**，判定不了**有没有确认过**——确认这件事靠技能里的话术纪律
// 与执行后的只读验收，闸门能做的是把每次写都记成可核对的日志。不要把「G1 放行」读成
// 「助手会自己确认过」。
//
// 用法（profile patch）：
//   - insert:
//       - id: siteops-write-guard
//         name: './write-guard.mjs'
//         config:
//           allowWrites:                       # G1
//             - { method: POST, path: '^/api/scan$', reason: 触发一轮巡检 }
//           denyAlways:                        # G2
//             - { method: PUT, path: '^/api/agents/contracts/', reason: 改 agent 运行时契约 }
// 旧的按方法一刀切仍然可用：denyMethods / alwaysDeny（方法名列表）。
// 临时放行写操作：export DSH_SITEOPS_ALLOW_WRITES=1（对 G1 无意义，它本来就放行；
// 它救的是 denyMethods 那套旧口径。G2 连这个开关也不给）。

import z from '@deepseek-ai/schemastery'

export const name = 'siteops-write-guard'
export const inject = ['tools']

/** 默认值只写一处：Config 用它们，apply() 里也按它们兜底。
 *  兜底不是装饰——profile 的 YAML 写漏一个键时，z 会填默认值，但手写 --patch 覆盖或
 *  测试直接喂对象时不会。闸门在「拿不到判据」时的正确行为是按默认档拦，不是放开。 */
const DEFAULT_DENY_METHODS = ['POST', 'PUT', 'PATCH', 'DELETE']
const DEFAULT_ALLOW_TOOLS = ['web_fetch', 'skill']

export const Config = z.object({
  /** 要拦的方法（URL 里 `_method` 的取值）。旧口径，仍然有效。 */
  denyMethods: z.array(z.string()).default(DEFAULT_DENY_METHODS),
  /** 旧口径：即便设置了 DSH_SITEOPS_ALLOW_WRITES 也永不放行的高危方法。 */
  alwaysDeny: z.array(z.string()).default([]),
  /** 除 web_fetch 外，是否要求所有其它工具名都不可见（纵深防御）。 */
  denyOtherTools: z.boolean().default(false),
  /** 允许的工具名白名单（仅在 denyOtherTools 为 true 时生效）。 */
  allowTools: z.array(z.string()).default(DEFAULT_ALLOW_TOOLS),
  /** G1 白名单：`{method, path, reason}`，path 是作用在 URL 路径上的正则。 */
  allowWrites: z.array(z.object({
    method: z.string().required(),
    path: z.string().required(),
    reason: z.string().default(''),
  })).default([]),
  /** G2 黑名单：形状同上，优先级最高，逃生开关也救不了。 */
  denyAlways: z.array(z.object({
    method: z.string().required(),
    path: z.string().required(),
    reason: z.string().default(''),
  })).default([]),
  /** 问数虚拟主机（与 siteops-fetch 的 dbHost 对齐）：这个 host 上只允许 GET/HEAD。 */
  dbHost: z.string().default('db'),
  /** 每次写调用（放行或拒绝）在 stderr 留一行审计。关掉它等于放弃事后核对。 */
  auditWrites: z.boolean().default(true),
})

/** 从 web_fetch 的 url 参数里取出声明的方法。 */
export function methodOf(arguments_) {
  const url = typeof arguments_?.url === 'string' ? arguments_.url : ''
  const match = /[?&]_method=([^&]+)/.exec(url)
  return match ? decodeURIComponent(match[1]).toUpperCase() : 'GET'
}

/** 拆出 host 与路径：闸门判的是「 provider 实际会请求哪个路径」，不是模型嘴上说的意图。 */
export function targetOf(arguments_) {
  const raw = typeof arguments_?.url === 'string' ? arguments_.url : ''
  try {
    const url = new URL(raw)
    return {
      host: url.port ? `${url.hostname}:${url.port}` : url.hostname,
      path: url.pathname || '/',
      ok: true,
    }
  } catch {
    return { host: '', path: '', ok: false }
  }
}

/** 规则命中判定：方法精确匹配（大小写不敏感），path 作为正则 test 在路径上。 */
function matchRule(rules, method, path) {
  return rules.find(rule => {
    if (String(rule.method).toUpperCase() !== method) return false
    try {
      return new RegExp(rule.path).test(path)
    } catch {
      return false // 正则写错不算命中：宁可放行到下一步判定，也不因配置笔误全拦
    }
  })
}

const BYPASS_HINT = '不要换写法绕过（换大小写、把路径藏进 query、先 GET 再 PUT 都不会改变判定）。'

export function apply(ctx, config) {
  const writesOpen = !!process.env.DSH_SITEOPS_ALLOW_WRITES
  const denyMethods = config.denyMethods ?? DEFAULT_DENY_METHODS
  const allowTools = config.allowTools ?? DEFAULT_ALLOW_TOOLS
  const allowWrites = config.allowWrites ?? []
  const denyAlways = config.denyAlways ?? []
  const dbHost = config.dbHost ?? 'db'
  const auditWrites = config.auditWrites ?? true
  const alwaysDeny = config.alwaysDeny ?? []

  const audit = (verdict, method, target, note) => {
    if (!auditWrites) return
    // 走 stderr：容器里它就是日志，能被采集，也不会混进给模型的回复里。
    process.stderr.write(
      `[siteops-guard] ${verdict} ${method} ${target.host}${target.path}${note ? ` (${note})` : ''}\n`,
    )
  }

  // ctx.effect：注册随插件生命周期自动卸载（guard() 返回精确 disposer）。
  ctx.effect(() => ctx.tools.guard(execution => {
    if (execution.name !== 'web_fetch') {
      if (!config.denyOtherTools) return undefined
      return allowTools.includes(execution.name)
        ? undefined
        : `siteops-write-guard: tool "${execution.name}" is not allowed in this profile`
    }

    const method = methodOf(execution.arguments)
    const target = targetOf(execution.arguments)
    if (!target.ok) {
      // 解析不出 URL 就直接拒：闸门连判据都没有，而 siteops provider 也会拒这种 URL。
      return 'siteops-write-guard: url 参数不是合法 URL，无法判定该不该放行。'
    }

    const isWrite = method !== 'GET' && method !== 'HEAD'
    if (!isWrite) return undefined

    // 问数通道：虚拟主机上任何写都不给。问数的全部价值就是「它只能读」。
    if (target.host === dbHost) {
      audit('DENY', method, target, '问数通道只读')
      return `siteops-write-guard: 问数通道（http://${config.dbHost}/）只允许只读查询，${method} 被拒绝。`
    }

    const denied = matchRule(denyAlways, method, target.path)
    if (denied) {
      audit('DENY', method, target, `G2${denied.reason ? ` ${denied.reason}` : ''}`)
      return [
        `siteops-write-guard: ${method} ${target.path} 被策略永久禁止。`,
        denied.reason ? `原因：${denied.reason}。` : '',
        BYPASS_HINT,
        '要做的不是找别的写法，而是把这个动作交回人：告诉用户这条被策略禁止、以及人可以怎么做。',
      ].join(' ')
    }

    const allowed = matchRule(allowWrites, method, target.path)
    if (allowed) {
      audit('ALLOW', method, target, `G1${allowed.reason ? ` ${allowed.reason}` : ''}`)
      return undefined
    }

    if (alwaysDeny.includes(method)) {
      audit('DENY', method, target, '旧口径 alwaysDeny')
      return `siteops-write-guard: ${method} 永久拒绝（旧口径 alwaysDeny）。`
    }
    if (!denyMethods.includes(method)) return undefined

    if (writesOpen) {
      audit('ALLOW', method, target, 'DSH_SITEOPS_ALLOW_WRITES=1 逃生开关')
      return undefined
    }

    audit('DENY', method, target, '不在 G1 白名单')
    return [
      `siteops-write-guard: 拒绝 ${method} ${target.path}——它不在允许的写操作清单里。`,
      '需要写操作时，先在回复里写出完整 URL、关键参数与预期影响，由用户确认后再由人执行；',
      '或在 profile 里放行（export DSH_SITEOPS_ALLOW_WRITES=1，或把这条加进 allowWrites）。',
      BYPASS_HINT,
    ].join(' ')
  }))
}
