/**
 * 模型目录同步：让「设置 → 模型」里新增或改名的模型，不用重启助手就能点名。
 *
 * ## 问题出在哪
 *
 * profile 的 `iqe-llm` 用 `!!js ... process.env.DSH_IQE_MODELS ...` 生成模型清单（表达式，不是清单）。两层原因叠在一起：
 *
 *   1. `!!js` 每次 config 解析都会重算（`cordis-plugin-loader/lib/index.js:233-244、604-609`），但它读的是
 *      **当前进程**的 `process.env`，而分层 env 只在 CLI 启动灌一次（`dsh/lib/bin.js:216` 是 `loadLayeredEnv`
 *      全库唯一调用点）→ env 冻在启动那一刻。
 *   2. 那一行的值没变，loader 就不认为它需要更新（`cordis-plugin-loader:376-383`）→ 不重解析 → 不重算。
 *      所以只改 env、只 touch 文件、只改注释都不管用（各实测过）。
 *
 * ## 试过的四条路，以及为什么只有这一条通
 *
 *   - **hmr 的文件监听**（`dsh-hmr/lib/index.js:349-351`）：本机不成立。启动后手工改 `$DSH_HOME/cordis.patch.yml`
 *     （合法 YAML、同一进程），9 秒后点名新名字仍是本地 `no configured model`，旧名字还在目录里。
 *     这棵精简树里 hmr 起初还 import 失败（缺 `@babel/helper-validator-identifier`，`@babel/code-frame` 的依赖，
 *     已补进 runtime/node_modules）；补齐后监听仍不可靠。
 *   - **插件自己 `reconcileProfilePatches`**：调用成功、零告警，但那一行没动、`loader/volatile-update` 没发过。
 *   - **`ctx.settings.update()`**（`dsh-settings/lib/index.js:470-537`）：`settings.write` 拿 `entry.options.config`
 *     做 schema 校验（同文件 :503-508）→ 拒绝。
 *   - **`ctx.configEditor.edit()`**（`dsh-config-editor/lib/index.js:69-135`）：同样拒绝。
 *
 * 后两条报的是同一句话，而它同时也是第三条 silently 失败的原因（`_commitVolatile` 只 warn，见
 * `cordis-plugin-loader:400-404`）：
 *
 *     $.providers.local-jsd-flash-next.baseURL expected string but got [object Object]
 *
 * 意思是：**带 `!!js` 的行不能被重新解析**——校验看到的是表达式节点而不是值。四条路都要重解析这一行，所以四条路
 * 都断在这同一处。结论：想让这一行换个清单，就不能再拿那份表达式去解析。
 *
 * ## 这一版怎么做
 *
 * `row.update({ config })`，config 从 `row.fiber.config`（**已解析过**的那份）出发，只替换
 * `providers.iqe-llm.models` 为新池。值合法，`_commitVolatile` 就过得去；`providers` 整段是 volatile
 * （`dsh-llm-pi-ai/lib/index.js:1051`），于是走 `Entry._commitVolatile`（`cordis-plugin-loader:393-425`）→
 * `loader/volatile-update`（同文件 :420）→ `registration.replace()` + 模型目录重建
 * （`dsh-llm-pi-ai:2628-2634`，在跑的 turn 持旧快照不动）→ 不重启助手、不断会话。
 * 顺带把新池写进当前进程的 env，这样文件里那份表达式在**下次解析**（重启）时看到的也是同一份池。
 *
 * 仓库里那个 profile 文件一个字都不改：清单不进 git，内网地址与密钥也不进。代价是运行时那份是**解析后的值**——
 * 本轮之后 env 里改了 `DSH_MODEL_BASE_URL` 之类不会立刻跟上来，要等下次重启（文件里的表达式下次解析自然生效）。
 *
 * ## 两条踩过的坑，留给后面改这个文件的人
 *
 *   - `!!js` 的值在 YAML 里是**双引号标量**：往它内部塞带 `"`、`'` 或 `\` 的文本会把整份 patch 弄坏，
 *     症状是「写了却没生效」，实际是 `dsh: failed to parse patches … bad indentation of a mapping entry`。
 *   - `$DSH_HOME/cordis.patch.yml` 里**不要**放 `llm-pi-ai` 这一行：它整行替换 profile 层，还会让
 *     `configEditor` 直接拒绝（`dsh-config-editor:122`）。这一层留给插件以外的手工临时实验，用完删掉。
 */

import z from '@deepseek-ai/schemastery'

export const name = 'model-catalog-sync'
export const inject = ['loader']

/** 运维行统一走 stderr：这个 headless 装配里 `ctx.logger.info` 不落文件（同目录的
 * web-integration.mjs 也是这么做的），写成 logger 就等于没有——排查时会以为没跑。
 * @param {string} line
 */
function emit(line) {
  process.stderr.write(`[model-catalog-sync] ${line}\n`)
}

/** 纯函数：网关的 /v1/models 响应 → 池。
 * @param {*} body 网关响应体
 * @param {string} alias 目录里永远存在的那个别名（`iqe-active`），不用同步
 * @returns {{id: string, name: string}[]} 保序去重
 */
export function poolFromModels(body, alias = 'iqe-active') {
  const rows = Array.isArray(body?.data) ? body.data : []
  const seen = new Set()
  const pool = []
  for (const row of rows) {
    const id = typeof row?.id === 'string' ? row.id.trim() : ''
    if (!id || id === alias || seen.has(id)) continue
    seen.add(id)
    pool.push({ id, name: id })
  }
  return pool
}

/** 纯函数：拼那一行的 models 清单。
 * 共用字段（contextWindow / maxTokens / input 那些）从目录里现有的别名那一份抄，不写死数字——
 * 抄来的就是 profile 层给的那套，改了 profile 层这里自然跟着。
 * @param {{id: string, name: string}[]} pool 网关池
 * @param {*} liveModels 目录里现在的清单（已解析过的值）
 * @param {string} alias 别名字
 * @returns {*[]} 别名那一份永远在第一位
 */
export function modelsFor(pool, liveModels, alias) {
  const list = Array.isArray(liveModels) ? liveModels.filter((m) => m && typeof m.id === 'string') : []
  const aliasEntry = list.find((m) => m.id === alias) ?? { id: alias, name: 'IQE 默认那一份（active）' }
  const shared = { ...aliasEntry }
  delete shared.id
  delete shared.name
  return [aliasEntry, ...pool.map((m) => ({ ...shared, id: m.id, name: m.name }))]
}

/** 纯函数：把 raw 配置里的 `!!js` 表达式节点换成**当场求出的值**。
 * 为什么需要：带表达式节点的配置不能被重新解析（见文件头那句 measured 报错），
 * 而 `Entry.evaluate` 就是 cordis 自己在用 `!!js` 时调的那个求值器（cordis-plugin-loader:350-352）。
 * @param {{evaluate: (expr: string) => unknown}} entry 那一行（loader 的 Entry）
 * @param {*} value raw 配置
 * @returns {*} 全是普通值的配置
 */
export function resolveExpressions(entry, value) {
  if (Array.isArray(value)) return value.map((item) => resolveExpressions(entry, item))
  if (value && typeof value === 'object') {
    const keys = Object.keys(value)
    if (keys.length === 1 && typeof value.__jsExpr === 'string') return entry.evaluate(value.__jsExpr)
    const out = {}
    for (const key of keys) out[key] = resolveExpressions(entry, value[key])
    return out
  }
  return value
}

/** 写哪一行、哪一路 provider、目录里常驻的别名：助手侧（web-integration）现问网关时用的是同一套。
 *  两处都从这里取，不各写一份——各写一份迟早漂。 */
export const CATALOG_KEYS = {
  modelsEnv: 'DSH_IQE_MODELS',
  rowId: 'llm-pi-ai',
  providerKey: 'iqe-llm',
  alias: 'iqe-active',
}

export const Config = z.object({
  /** 网关基址。留空 = 跟着 profile 那一行同样的口径从环境推（IQE_GATEWAY_BASE / IQE_ORCH_HOST）。 */
  gatewayBase: z.string().default(''),
  /** 轮询间隔（毫秒）。发布是低频动作，15 秒够快又不扰人。下限在 apply 里兜。 */
  everyMs: z.number().default(15_000),
  /** 启动后第一轮的延迟：让启动脚本先把 env 灌好、网关先起来。 */
  firstDelayMs: z.number().default(3000),
  /** 写哪个环境变量给那一行的 `!!js` 读（下次解析用）。名字要和 profile 层一致。 */
  modelsEnv: z.string().default(CATALOG_KEYS.modelsEnv),
  /** 动哪一行、哪一路 provider（与 profile 层一致）。 */
  rowId: z.string().default(CATALOG_KEYS.rowId),
  providerKey: z.string().default(CATALOG_KEYS.providerKey),
  /** 目录里常驻的别名，不参与同步，但永远保留在清单第一位。 */
  alias: z.string().default(CATALOG_KEYS.alias),
  /** 要不要把新池写进运行中的那一行（免重启点名）。关掉就只同步 env，等于退回「发布新增模型要重启助手」。 */
  applyModels: z.boolean().default(true),
  /** 一轮失败（网关还没起来 / 还没发布过模型池）之后，隔多久再问一次：比正常轮询快。 */
  retryMs: z.number().default(3000),
  /** 单次请求上限。网关就在本机，超过这个数说明它有问题，别把一轮拖成阻塞。 */
  timeoutMs: z.number().default(5000),
})

/** 与 profile 那一行同一口径推网关基址（两处口径不一致迟早咬人）。
 * @param {Config} config
 * @returns {string}
 */
export function gatewayBaseFrom(config) {
  const explicit = String(config.gatewayBase || '').trim()
  if (explicit) return explicit.replace(/\/+$/, '')
  const fromEnv = String(process.env.IQE_GATEWAY_BASE || '').trim()
  if (fromEnv) return fromEnv.replace(/\/+$/, '')
  return `http://${process.env.IQE_ORCH_HOST || '127.0.0.1:8080'}/api/llm/gateway/v1`
}

/** 问一次网关，换回一份池；不写任何东西。 */
export async function fetchPool(config) {
  const base = gatewayBaseFrom(config)
  const timeoutMs = clamp(Number(config.timeoutMs), 500, 30_000, 5000)
  return poolFromModels(await fetchModels(`${base}/models`, timeoutMs), config.alias)
}

/**
 * 把一份池落下去：写 env（重启后那份 `!!js` 表达式读的就是它），
 * 以及——applyModels 时——写进运行中那一行的 models（免重启点名靠这一步）。
 */
export async function writePool(ctx, config, pool) {
  process.env[config.modelsEnv] = JSON.stringify(pool)
  const row = [...ctx.loader.entries()].find((entry) => entry.options.id === config.rowId)
  if (row === undefined) return { rowFound: false }
  if (!config.applyModels) return { rowFound: true, envOnly: true }
  // 把 raw 里的表达式解成值（fiber.config 克隆不动：volatile 引用是函数），只换 models。
  const live = resolveExpressions(row, structuredClone(row.options.config ?? {}))
  const providers = live.providers ?? {}
  const one = providers[config.providerKey] ?? {}
  const models = modelsFor(pool, one.models, config.alias)
  await row.update({ config: { ...live, providers: { ...providers, [config.providerKey]: { ...one, models } } } }, false, false)
  return { rowFound: true }
}

/**
 * 现问一次网关并落地。给本插件的轮询用，也给 web-integration 用：
 * 界面上能选的模型来自编排层的配置文档，助手认得的模型来自这份池，两边最多差一个轮询间隔。
 * 用户「刚发布就点名」不该撞在缝里。
 * @returns {{ok:boolean, ids:string[], reason:string}}
 */
export async function refreshFromGateway(ctx, config) {
  let pool
  try {
    pool = await fetchPool(config)
  } catch (error) {
    return { ok: false, ids: [], reason: String(error?.message ?? error) }
  }
  if (pool.length === 0) return { ok: false, ids: [], reason: '网关返回的模型池是空的' }
  const ids = pool.map((m) => m.id)
  const wrote = await writePool(ctx, config, pool)
  if (!wrote.rowFound) return { ok: false, ids, reason: `loader 里找不到 ${config.rowId} 这一行` }
  return { ok: true, ids, reason: '' }
}

export function apply(ctx, config) {
  const base = gatewayBaseFrom(config)
  // schemastery 没有 integer/gte/lte 这类约束，范围在这里兜住：把间隔配成 1ms 会把网关问爆。
  const everyMs = clamp(Number(config.everyMs), 3000, 600_000, 15_000)
  const timeoutMs = clamp(Number(config.timeoutMs), 500, 30_000, 5000)
  const firstDelayMs = clamp(Number(config.firstDelayMs), 0, 60_000, 3000)
  const retryMs = clamp(Number(config.retryMs), 1000, 60_000, 3000)
  const envName = config.modelsEnv

  emit(
    `轮询 ${base}/models（每 ${everyMs}ms）→ env ${envName}${config.applyModels ? ` + 运行时 ${config.rowId} 那一行的 models` : '（不改运行时配置）'}`,
  )

  let current = safeParse(process.env[envName])
  let warned = 0
  let timer = null
  let busy = false

  let fastRetry = null
  const clearFastRetry = () => {
    if (fastRetry !== null) { clearTimeout(fastRetry); fastRetry = null }
  }
  // 网关还没起来、或还没发布过任何一代模型池：这时候按 15 秒等下一轮太慢，3 秒后再问一次。
  const scheduleFastRetry = () => {
    if (fastRetry !== null) return
    fastRetry = setTimeout(() => { fastRetry = null; kick() }, retryMs)
    fastRetry.unref?.()
  }

  const tick = async () => {
    if (busy) return
    busy = true
    try {
      let pool
      try {
        pool = await fetchPool(config)
      } catch (error) {
        warnNow(() => warned, (v) => { warned = v }, `本轮没做成（${error?.message || error}），保留上一次目录`)
        scheduleFastRetry()
        return
      }
      if (pool.length === 0) {
        // 网关活着但池是空的：多半是网关出问题，不是模型被删光了。不清空已有目录。
        warnNow(() => warned, (v) => { warned = v }, `${base} 返回的池是空的，保留上一次目录（${current.length} 份）`)
        scheduleFastRetry()
        return
      }
      clearFastRetry()
      const before = current.map((m) => m.id)
      if (sameIds(pool, current)) return

      // env（重启后那份表达式读它）+ 运行中那一行的 models：与 web-integration 现问网关同一条路
      current = pool
      if (!config.applyModels) {
        await writePool(ctx, config, pool)
        emit(`只同步了 env（${before.length} 份 → ${pool.length} 份）；applyModels=false，点名新模型要重启助手`)
        return
      }
      const wrote = await writePool(ctx, config, pool)
      if (!wrote.rowFound) {
        warnNow(() => warned, (v) => { warned = v }, `loader 里找不到 ${config.rowId} 这一行，没法免重启点名新模型`)
        return
      }
      emit(
        `模型目录同步：${before.length} 份 → ${pool.length} 份` +
          `（新增 ${addedIds(before, pool).join('、') || '无'}，移除 ${droppedIds(before, pool).join('、') || '无'}）` +
          `已写进运行中的 ${config.rowId}，免重启即可点名`,
      )
    } catch (error) {
      warnNow(() => warned, (v) => { warned = v }, `本轮没做成（${error?.message || error}），保留上一次目录`)
    } finally {
      busy = false
    }
  }

  const kick = () => {
    void tick()
  }
  const first = setTimeout(kick, firstDelayMs)
  timer = setInterval(kick, everyMs)
  first.unref?.()
  timer.unref?.()

  // 别人也改了模型（设置页改了 profile 层、或助手重启过）→ 下一轮按实况重算
  ctx.on('app-boot/config-reload', () => {
    current = []
  })

  ctx.effect(() => () => {
    clearTimeout(first)
    clearFastRetry()
    if (timer !== null) clearInterval(timer)
  })
}

/** 每分钟最多念叨一次，别让故障变成刷屏。
 * @param {() => number} get @param {(v: number) => void} set @param {string} line
 */
function warnNow(get, set, line) {
  const now = Date.now()
  if (now - get() > 60_000) {
    set(now)
    emit(line)
  }
}

/** 数值范围兜底（schemastery 那边没有约束）。
 * @param {number} value @param {number} lo @param {number} hi @param {number} fallback
 */
function clamp(value, lo, hi, fallback) {
  const n = Number(value)
  if (!Number.isFinite(n)) return fallback
  return Math.min(hi, Math.max(lo, Math.trunc(n)))
}

/** @param {string} raw env 里的 JSON */
function safeParse(raw) {
  try {
    const parsed = JSON.parse(String(raw || '[]'))
    return Array.isArray(parsed) ? parsed.filter((m) => m && typeof m.id === 'string') : []
  } catch {
    return []
  }
}

/** @param {string} url @param {number} timeoutMs @returns {Promise<*>} */
async function fetchModels(url, timeoutMs) {
  const ac = new AbortController()
  const timer = setTimeout(() => ac.abort(), timeoutMs)
  try {
    const res = await fetch(url, { signal: ac.signal })
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    return await res.json()
  } finally {
    clearTimeout(timer)
  }
}

/** @param {Array<{id:string}>} a @param {Array<{id:string}>} b */
function sameIds(a, b) {
  return a.length === b.length && a.every((m, i) => m.id === b[i]?.id)
}
const addedIds = (before, pool) => pool.map((m) => m.id).filter((id) => !before.includes(id))
const droppedIds = (before, pool) => before.filter((id) => !pool.some((m) => m.id === id))
