# config.py — 全局配置（env 单一真源）

`Config` 在 import 时读一次环境变量定型（`cfg = Config()` 单例），没有热更新：
改 env 必须重启进程。本文件是 `common/config.py` 的旁路文档（AGENTS.md Companion 规则），
完整旋钮清单见仓库根 AGENTS.md §4 的表，这里只记两张副本都关心、或容易踩坑的字段。

## 崩溃注入点（L4 故障注入，doc 16 §5）

| 字段 | env | 默认 | 语义 |
|---|---|---|---|
| `crash_point` | `CRASH_POINT` | `""` | 命中 `config.CRASH_POINTS` 词表之一即 SIGKILL 自杀；空 = 关闭（钩子点零开销） |

- 词表 `CRASH_POINTS`（frozenset）与开关同住本文件（2026-12-11 F5 从 graph.py 迁入）：
  `after_dispatch` / `after_decision` / `before_artifacts` / `before_finish_pause`，
  位置与恢复语义见 `graph.md`「崩溃注入钩子」节。
- **fail-fast**：非空且不在词表内的值在 `Config()` 构造时抛 ValueError——拼错的点
  会让故障注入静默不命中，宁可启动即炸。
- 只该出现在演练实例：`/api/config` 暴露该值，运维可确认进程是否武装。
- 重启恢复时必须清掉，否则同一点会再次命中（一次性由重启方控制）。
- agents 副本经 `make sync-common` 同步（同一字段、同一默认值），agent 侧无人消费它——
  崩溃点只存在于编排内核 `_step`。

## 注意

- 本文件改动必须 `make sync-common`：`tests/contract/test_common_parity.py` 按 sha256
  逐字节比对两份副本。
- 新旋钮优先加在 `Config` dataclass 里（`_s/_i/_f/_b` 帮手选对类型），需要暴露给
  前端/运维的另行挂 `/api/config`（走 docs/api/CHANGELOG.md 登记流程）。
