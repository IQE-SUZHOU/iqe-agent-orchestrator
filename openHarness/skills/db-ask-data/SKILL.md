---
name: db-ask-data
description: 用 web_fetch 一个工具对数据库做自然语言问数（schema 先行、只读 SQL、口径写明）。当用户提到"问数""查数据""报表""库里有多少""按周/按机器统计""上个月指标""看某张表""跑个 SQL"时使用。
---

# 数据库问数（走 web_fetch 的虚拟主机 http://db/）

本 profile 只有一个执行型工具 `web_fetch`。问数不额外加工具：数据库被伪装成一个"只能 GET 的主机" `http://db/`，由宿主侧的 fetch provider 直接执行只读 SQL 并以 JSON 返回。

## 三个端点（都是 GET）

| 目的 | URL |
|---|---|
| 列出有哪些库 | `http://db/` |
| 列出某库的表与行数 | `http://db/<alias>/tables` |
| 看表结构 + 3 行样例 | `http://db/<alias>/schema?table=<表名>` |
| 跑 SQL（短） | `http://db/<alias>/query?sql=<URL 编码的 SQL>` |
| 跑 SQL（长/含引号，推荐） | `http://db/<alias>/query?_body_b64=<SQL 的 base64>` |

只有一个库时 `/<alias>` 段可省略。返回统一是 JSON：`{columns, rows, row_count, truncated, elapsed_ms}`；出错是 `400 {"error": "...", "hint": "..."}`。

## 纪律（按顺序，不许跳步）

1. **先探后问**：没看过 `/tables` 和 `/schema` 之前，禁止写任何 SQL。表名、列名、类型只能来自 schema，不能靠猜。
2. **只读**：只允许 `SELECT` / `WITH`，一次一条语句。`INSERT/UPDATE/DELETE/DROP/ALTER/CREATE/PRAGMA/VACUUM` 一律被宿主拒绝——被拒了就改写查询，不要想着绕过。
3. **控制规模**：默认加 `WHERE` 收窄时间/范围，聚合优先（`COUNT/SUM/AVG/GROUP BY`），明细查询带 `LIMIT`。返回被截断（`truncated: true`）说明问法太宽，改成聚合再问一次。
4. **口径写明**：时间边界、去重口径、单位、是否含失败样本，这些在答案里写清楚。含糊时先给出「按最合理口径的答案 + 说明口径」，不要卡住。
5. **数字只来自查询**：不编造、不外推。结果里没有的数字不要出现在答案里。
6. **报错自愈**：读 `error` 与 `hint`——列名错就回 `/schema`，函数不支持就换写法（SQLite 方言：`strftime('%Y-%m', day)`、`DATE()`、`GROUP_CONCAT()`）。最多改两轮，仍失败就把失败原因和已拿到的部分结论报出来。

## 回答格式

- 第一行给结论（一个数或一句话）。
- 再给支撑表格（Markdown 表，超过 20 行只列关键行并说明省略了多少）。
- 最后一行写：`数据源：<库>/<表>，口径：<时间范围与过滤条件>，共 N 行`。

## 例子

问："lab-a 最近三天的平均机器利用率是多少？"

1. `web_fetch("http://db/ops/tables")` → 看到 `machine` / `machine_usage`
2. `web_fetch("http://db/ops/schema?table=machine_usage")` → 列 `day, machine_id, util_pct, hours`
3. `web_fetch("http://db/ops/query?_body_b64=" + base64("SELECT AVG(u.util_pct) AS avg_util FROM machine_usage u JOIN machine m ON m.id=u.machine_id WHERE m.zone='lab-a' AND u.day>='2026-11-27'"))`
4. 回答：`58.7%` + 表格 + `数据源：ops/machine_usage ⋈ machine，口径：zone=lab-a 且 day>=2026-11-27，共 1 行`
