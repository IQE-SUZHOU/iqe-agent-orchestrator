// 写操作护栏：拦住 web_fetch 的非 GET 调用。
// 挂在 ctx.tools.guard()——单调执行门，位于 tools/pre-execute 之后、工具正文之前，
// 后续任何监听都无法把拒绝翻回允许（官方语义）。
//
// 用法（profile patch）：
//   - insert:
//       - id: siteops-write-guard
//         name: './write-guard.mjs'
//         config:
//           denyMethods: [POST, PUT, PATCH, DELETE]
//           allowMethods: [GET, HEAD]
// 临时放行写操作：export DSH_SITEOPS_ALLOW_WRITES=1（或删掉本行）。

import z from '@deepseek-ai/schemastery'

export const name = 'siteops-write-guard'
export const inject = ['tools']

export const Config = z.object({
  /** 要拦的方法（URL 里 `_method` 的取值）。 */
  denyMethods: z.array(z.string()).default(['POST', 'PUT', 'PATCH', 'DELETE']),
  /** 即便设置了 DSH_SITEOPS_ALLOW_WRITES 也永不放行的高危方法。 */
  alwaysDeny: z.array(z.string()).default([]),
  /** 除 web_fetch 外，是否要求所有其它工具名都不可见（纵深防御）。 */
  denyOtherTools: z.boolean().default(false),
  /** 允许的工具名白名单（仅在 denyOtherTools 为 true 时生效）。 */
  allowTools: z.array(z.string()).default(['web_fetch', 'skill']),
})

/** 从 web_fetch 的 url 参数里取出声明的方法。 */
function methodOf(arguments_) {
  const url = typeof arguments_?.url === 'string' ? arguments_.url : ''
  const match = /[?&]_method=([^&]+)/.exec(url)
  return match ? decodeURIComponent(match[1]).toUpperCase() : 'GET'
}

export function apply(ctx, config) {
  const writesOpen = !!process.env.DSH_SITEOPS_ALLOW_WRITES

  // ctx.effect：注册随插件生命周期自动卸载（guard() 返回精确 disposer）。
  ctx.effect(() => ctx.tools.guard(execution => {
    if (execution.name !== 'web_fetch') {
      if (!config.denyOtherTools) return undefined
      return config.allowTools.includes(execution.name)
        ? undefined
        : `siteops-write-guard: tool "${execution.name}" is not allowed in this profile`
    }

    const method = methodOf(execution.arguments)
    if (config.alwaysDeny.includes(method)) return `siteops-write-guard: ${method} is permanently denied`
    if (!config.denyMethods.includes(method)) return undefined
    if (writesOpen) return undefined

    return [
      `siteops-write-guard: 拒绝 ${method} 写操作。`,
      '这是只读档：需要写操作时，请先在回复里写出完整 URL 与预期影响，',
      '由用户在 profile 里放行（export DSH_SITEOPS_ALLOW_WRITES=1 或移除 siteops-write-guard 行）。',
    ].join(' ')
  }))
}
