#!/usr/bin/env node
// 精简运行时依赖自检：树里每个包，把它**代码里静态 import 的裸包名**逐个查一遍在不在树里。
//
// 为什么要有这个：这棵树是手工裁剪出来的（只留 profile 真用到的包），而「哪个包会被 import」
// 只有跑到那一行才知道。实测踩过：dsh-hmr 起不来，报的是 `failed to import`，真因是它依赖的
// @babel/code-frame 又依赖 @babel/helper-validator-identifier，而后者没被搬进来——装配日志里
// 一行 `1 entry did not activate` 就把这件事糊过去了。
//
// 为什么不查 package.json 的 dependencies：那种查法会报一堆**只在类型里用到**的包
// （@standard-schema/spec 之类）和 dsh 里那些**根本没启用的可选包**，噪声一多就没人看了。
// 这里只认「代码里写死的 import」：动态 import（拼字符串的）扫不到，那是已知盲区，
// 但静态 import 扫到就一定是加载时会炸的那种。
//
// 用法：node scripts/audit-runtime-deps.mjs [runtime 目录，默认 ./runtime]
// 退出码：0 = 没有缺口；1 = 有缺口（列出来）。CI 里想只警告不拦，就 `|| true`。

import fs from 'node:fs'
import path from 'node:path'

const ROOT = path.resolve(process.argv[2] || 'runtime')
const MODS = path.join(ROOT, 'node_modules')
const BUILTIN = new Set(['assert', 'async_hooks', 'buffer', 'child_process', 'cluster', 'console', 'constants', 'crypto', 'dgram', 'diagnostics_channel', 'dns', 'domain', 'events', 'fs', 'http', 'http2', 'https', 'inspect', 'inspector', 'module', 'net', 'os', 'path', 'perf_hooks', 'process', 'punycode', 'querystring', 'readline', 'repl', 'sea', 'sqlite', 'stream', 'string_decoder', 'sys', 'test_reporter', 'timers', 'tls', 'trace_events', 'tty', 'url', 'util', 'v8', 'vm', 'wasi', 'worker_threads', 'zlib'])

if (!fs.existsSync(MODS)) {
  console.error(`找不到 ${MODS}（先跑 scripts/build-runtime.sh）`)
  process.exit(2)
}

const installed = new Set()
for (const top of fs.readdirSync(MODS)) {
  if (top.startsWith('@')) {
    for (const sub of fs.readdirSync(path.join(MODS, top))) installed.add(`${top}/${sub}`)
  } else installed.add(top)
}

/** 把 import 说明符还原成包名：`@scope/pkg/lib/x` → `@scope/pkg`，`lodash/fp` → `lodash`。 */
function pkgOf(spec) {
  const parts = spec.split('/')
  if (spec.startsWith('@') && parts.length >= 2) return `${parts[0]}/${parts[1]}`
  return parts[0]
}

const IMPORT_RE = /(?:import\s+(?:[\w*{}\n\r\t, ]+?\s+from\s+)?|import\s*\(|require\s*\(|export\s+(?:[\w*{}\n\r\t, ]+?\s+)?from\s+)['"]([^'"\n]+)['"]/g

// 这些包被静态 import 但**在本 profile 走不到**（可选 provider、原生 peer、测试依赖、
// 关掉的那一行）。列在这里是为了：下次真出现新缺口时能一眼看见，而不是淹没在噪声里。
// 判断依据是「装配干净 + 服务跑得起来」，不是「import 语句存在」。
const OPTIONAL_OK = new Map([
  ['@anthropic-ai/sdk', 'pi-ai 的可选 provider，profile 没启用'],
  ['@aws-sdk/client-bedrock-runtime', '同上'],
  ['@google/genai', '同上'],
  ['@smithy/node-http-handler', '同上'],
  ['http-proxy-agent', 'got/pi-ai 的可选代理支持'],
  ['https-proxy-agent', '同上'],
  ['agentkeepalive', 'got 的可选 keep-alive 支持'],
  ['typebox', 'pi-ai 里没走到的分支'],
  ['ajv', 'app-boot 里没走到的分支'],
  ['koffi', '可选原生 FFI（本树没装也能跑）'],
  ['@vscode/ripgrep', 'dsh-tool-fs-search 这一行 profile 里是关掉的'],
  ['@opentelemetry/api', 'otel 这一路 profile 里没启用'],
  ['@opentelemetry/sdk-metrics', '同上'],
  ['@opentelemetry/semantic-conventions', '同上'],
  ['@deepseek-ai/dsh-agent-preset-registry', 'package-inventory 的可选登记包'],
  ['@mixmark-io/domino', 'domino 自己的测试夹具'],
  ['@hapi/bourne', 'got 里没走到的缓存兼容分支'],
  ['clipanion', 'domino 测试夹具'],
  ['@yarnpkg/cli', 'domino 测试夹具'],
  ['@yarnpkg/core', 'domino 测试夹具'],
  ['@yarnpkg/fslib', 'domino 测试夹具'],
  ['@yarnpkg/parsers', 'domino 测试夹具'],
  ['@yarnpkg/plugin-git', 'domino 测试夹具'],
  ['react-dom', 'domino 测试夹具'],
  ['react-test-renderer', 'domino 测试夹具'],
  ['scheduler', 'domino 测试夹具'],
  ['domino', 'domino 包名自引用（老别名）'],
  ['bufferutil', 'ws 的原生可选 peer'],
  ['utf-8-validate', 'ws 的原生可选 peer'],
  ['node-fetch', 'form-data-encoder 的环境垫片'],
  ['fetch-blob', '同上'],
  ['formdata-node', '同上'],
  ['formdata-polyfill', '同上'],
  ['@eslint-community/regexpp', 'diff 包里的 lint 配置'],
  ['@eslint/js', '同上'],
  ['globals', '同上'],
  ['typescript-eslint', '同上'],
])

const missing = new Map() // 包名 -> Set<谁在 import 它>
let files = 0

function walk(dir) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) {
      if (entry.name === 'node_modules' || entry.name === 'test' || entry.name === 'tests') continue
      walk(full)
      continue
    }
    if (!/\.(mjs|cjs|js)$/.test(entry.name)) continue
    let src
    try {
      src = fs.readFileSync(full, 'utf8')
    } catch {
      continue
    }
    files += 1
    const relParts = path.relative(MODS, full).split(path.sep)
    const owner = relParts[0].startsWith('@') ? `${relParts[0]}/${relParts[1]}` : relParts[0]
    for (const match of src.matchAll(IMPORT_RE)) {
      const spec = match[1]
      if (!spec || spec.startsWith('.') || spec.startsWith('/')) continue
      if (spec.startsWith('node:')) continue // 内置模块，永远不用装
      if (BUILTIN.has(pkgOf(spec))) continue // 老写法：不带 node: 前缀的内置模块
      const name = pkgOf(spec)
      if (installed.has(name) || OPTIONAL_OK.has(name)) continue
      if (!missing.has(name)) missing.set(name, new Set())
      missing.get(name).add(owner)
    }
  }
}

walk(MODS)

console.log(`扫了 ${MODS} 下 ${files} 个 js 文件；树里 ${installed.size} 个包。`)
if (missing.size === 0) {
  console.log('✅ 没有「代码里写了 import、但包不在树里」的缺口')
  process.exit(0)
}
console.log(`❌ 有 ${missing.size} 个包被静态 import 却不在树里（装配时多半就是 failed to import / did not activate）：`)
for (const [name, owners] of [...missing].sort()) {
  console.log(`  ${name}  ←  ${[...owners].slice(0, 4).join(', ')}${owners.size > 4 ? ` 等 ${owners.size} 处` : ''}`)
}
console.log('处理：从完整 DSH 安装里把缺的包（含它自己的依赖）拷进 runtime/node_modules，重跑本脚本。')
console.log('确认过的「走不到」的包写在脚本里的 OPTIONAL_OK，每条都要写清为什么走不到。')
process.exit(1)
