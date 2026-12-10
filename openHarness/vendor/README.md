# openHarness 运行时离线包 · dsh 0.2.0-rc.2（**这份入库**）

`runtime/node_modules` 本身不入库（87 MB 散文件对 git 是最差的形态），入库的是**这一份 tar**：
`scripts/build-runtime.sh` 裁出来的那棵自足依赖树，11.6 MB 一个不可变 blob。有了它，
`git clone` 之后**不联网、不装全局 dsh、不需要本机那份 518 MB 的完整安装**，也能把三档 profile 跑起来。

## 目录里有什么

| 文件 | 大小 | 说明 |
|---|---|---|
| `openHarness-runtime-0.2.0-rc.2.tar.gz` | 11 574 264 字节 | 归档内容正好是 `node_modules/` 与 `bin/` 两项，解到 `runtime/` 下即成树 |
| `runtime-manifest.json` | 27 192 字节 | 236 个顶层包的 name/version/license + 这棵树的身份 + profile 启用的 6 条插件 |
| `SHA256SUMS` | 100 字节 | `restore-runtime.sh` 解包前就是拿它对 |
| `README.md` | — | 本文件 |

```
sha256 = 081167d1b318fef7011bc4ff992c9ee88866f89490c62788be1d295a3615e11e
```

## 这棵树的事实

- dsh **0.2.0-rc.2**（与本机在跑的一致；registry 上已有 `0.2.2-rc.5`，**这份没有升代**——升代要重装配并重跑全部验收）。
- **236 个顶层包**：153 个 `@deepseek-ai/*` + 83 个第三方；解出来 `runtime/` 约 87 MB。
- 布局主体平铺，顶层只有 1 条符号链接（`node_modules/pg → .pnpm/pg@8.23.1/node_modules/pg`，后补的**问数用 postgres 驱动**）。全树 29 条链接**全是树内相对链接，没有一条出树** → tar 保链接、解包即用。
- `bin/dsh` 是四行 sh 入口（相对路径），解到哪儿都能跑。只需要 **Node ≥ 22**。
- 许可证：MIT 218 · Apache-2.0 8 · ISC 4 · BSD-3-Clause 3 · BSD-2-Clause 2 · Python-2.0 1 —— **全宽松，无 copyleft**，各包自带 LICENSE 文件都在树里。
- profile 实际启用的 6 条插件（见 `runtime-manifest.json` 的 `plugins_activated_by_profile`）：`webserver`、`web-integration`、`siteops-fetch`、`siteops-write-guard`、`model-catalog-sync`、`qwen3.8-flash-next-iq3_xxs`。

## 怎么用

**正常路径**——什么都不用记，`install.sh` 第 0 步会自动解：

```bash
cd openHarness && ./install.sh              # 检测到缺 runtime/node_modules → 解 vendor 包 → 自检
set -a; . .dsh/env.sh; set +a               # 没有这一步，profile 里的环境变量读不到
```

想单独控制：

```bash
bash scripts/restore-runtime.sh              # 缺了才解；已在就跳过
bash scripts/restore-runtime.sh --force      # 删掉现有 runtime/node_modules 重解
bash scripts/restore-runtime.sh --verify-only  # 只核对 sha256
```

问数要另外给两个环境变量（在 `profiles/webfetch-webapi/cordis.patch.yml` 里只以**变量名**出现，配置本身不含口令）：

```bash
export IQE_PG_DSN='postgresql://<用户>:<口令>@127.0.0.1:5543/ci_triage'   # 别名 orch，readOnly: true，maxRows: 50
export IQE_ORCH_HOST='127.0.0.1:8081'                                     # 助手只允许打这一个 host
```

之后模型侧看到的就是一条虚拟主机 `http://db/`（`siteops-fetch.mjs` 翻译成只读查询）：
`GET http://db/`（有哪些别名，现在配的是 `orch`）→ `…/orch/tables` → `…/orch/schema?table=subtasks`
→ `…/orch/query?sql=<单行 SQL>` 或 `…/query?_body_b64=<SQL 的 base64>`。

## 怎么重打这份包

```bash
bash scripts/build-runtime.sh webfetch-min runtime          # 从本机那份完整 DSH 安装裁出精简树
tar -czf vendor/openHarness-runtime-<版本>.tar.gz -C runtime node_modules bin
( cd vendor && sha256sum openHarness-runtime-*.tar.gz > SHA256SUMS )
node scripts/audit-runtime-deps.mjs runtime                 # 静态 import 视角：应报「没有缺口」
bash scripts/restore-runtime.sh --force                     # 用新包重解一遍，确认自带 CLI 起得来
```

⚠ **别用 `tar --exclude=dist`**：它顺手把 `node_modules/js-yaml/dist/js-yaml.mjs` 也挡掉，解包后
`dsh-app-boot` 直接 `ERR_MODULE_NOT_FOUND`。这条我 2026-12-10 真撞上过，是自带 CLI 起不来才发现的，
第二版 tar 才是好的。`-C runtime node_modules bin` 只归档这两项，`runtime/.dsh/` 天然不在里面，不需要任何排除。

## 这份包跑过的验收（2026-12-10，模拟「clone 后的 openHarness + 解这份 tar」）

`cp -a` 一份 develop 的 `openHarness/`（`runtime/` 里只有 `bin/dsh`）→ 跑 `scripts/oh-selfcontained-check.sh`
（干净 PATH、`DSH_HOME` 指包内、`~/.dsh` 与全局 dsh 都不参与）：

- `install.sh`：三档 `--dump-config` **98 / 98 / 99 行全 ok**；
- provider 凭据来源：**6 路里缺 0 路**；
- 插件与第三方解析**全部落在 runtime/ 里**（`dsh-base`、`dsh-host-webserver`、`@earendil-works/pi-ai`、
  `compression`、`negotiator`、`undici`），`require(compression)/require(undici)` 可加载；
- 干净 PATH 下一次性 CLI **真问模型** → 答 `OK`，退出码 0；
- 干净 PATH 下起 API 服务 → `/health` ok、端点 `[ /ask, /ask/stream, /v1/chat/completions, /v1/models ]`、
  `/ask` 真问一次 `ok:true`、日志里没有导入失败；
- gzip 档真加载 `compression` 依赖链（响应带 `Content-Encoding: gzip`），**缺包计数 0**；
- 静态 import 视角自检（`scripts/audit-runtime-deps.mjs`）对解包后的树：**0 缺口**；
- 收尾「清理后监听数：0」✅
