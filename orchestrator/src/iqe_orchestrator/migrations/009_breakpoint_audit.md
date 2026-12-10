# 009_breakpoint_audit.md — review_breakpoints 软删除审计

## 为什么

效能口径「断点命中率 = 实际暂停次数 ÷ 设岗次数」（doc 16 §5.3）。此前「命中即拆」是硬
DELETE（engine 命中拆 + `DELETE /api/review-breakpoints` 手工拆），表里只剩在岗行，
分母无法回溯——stats 端点的 `hit_rate` 只能恒 null。

## 改动

- `status`：`standing`（在岗）/ `removed`（已拆，含命中拆与手工拆）。默认 `standing`。
- `removed_at` / `removed_reason`：拆除时间与原因；`reason` 取值 `hit`（流程命中，
  graph 元循环）或 `manual`（人工经 DELETE API 拆除）。
- 主键仍为 `(task_id, step_id)`：同一 (task, step) 拆后**可再设岗**——`add_breakpoint`
  的 upsert 在冲突时把行复活（status 回 standing、created_at 重置为本次设岗时间）。

## 兼容性

- 对外 API 形状零变化：`GET /api/review-breakpoints` 只回 `standing` 行（与原硬删后的
  可见集一致）；`DELETE` 返回值与 404 语义不变。
- 重入守卫（graph 元循环的 `get_breakpoint`）只认 `standing` 行——命中拆后同 attempt
  重入不会再次暂停，语义与硬删等价。
- 声明式岗哨（nodes.json `dispatch.review_pause`）不落 `review_breakpoints` 表，不计入
  命中率分母；口径只覆盖 API 一次性断点。
