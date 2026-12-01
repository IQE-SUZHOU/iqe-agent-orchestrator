#!/usr/bin/env python3
"""契约版本发布器：改完 ``stage-contracts.json`` 后必须跑一次（doc 10 §2）。

三条口径：

1. **版本号系统生成** —— ``YYYY.MM.DD.HHMMSS``（UTC）。人不填版本号，只填变更说明；
2. **变更说明必填** —— 没有 ``--note`` 直接拒绝，禁止 "fix"/"update" 占位；
3. **只给真变了的 mode 发版** —— 指纹只看有效字段契约（类型/枚举/nullable/required），
   ``description``、``title`` 改了不算版本变更。

用法::

    ../.venv/bin/python tools/stamp_contracts.py --check              # CI 门禁：契约改了但没发版 → 退出 1
    ../.venv/bin/python tools/stamp_contracts.py --note "triage 增加 os_stage"
    ../.venv/bin/python tools/stamp_contracts.py --note "..." --actor alice --dry-run
    ../.venv/bin/python tools/stamp_contracts.py --pin-plan workflows/s2_full.yaml --check
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SCHEMAS = ROOT / "orchestrator/src/iqe_orchestrator/common/data/schemas"
CONTRACTS = SCHEMAS / "stage-contracts.json"
LEDGER = SCHEMAS / "contract-versions.json"

sys.path.insert(0, str(ROOT / "orchestrator/src"))

from iqe_orchestrator.common import contract_versions as cv  # noqa: E402


def _contracts() -> dict:
    return json.loads(CONTRACTS.read_text(encoding="utf-8"))


def _previous() -> dict | None:
    if not LEDGER.exists():
        return None
    return json.loads(LEDGER.read_text(encoding="utf-8"))


def cmd_check(args: argparse.Namespace) -> int:
    """账本与契约文档是否对得上：对不上 = 有人改了契约却没发版。"""
    doc, ledger = _contracts(), _previous()
    if ledger is None:
        print(f"[stamp] 缺少账本 {LEDGER.relative_to(ROOT)}，先跑一次 stamp", file=sys.stderr)
        return 1

    modes = ledger.get("modes") or {}
    problems: list[str] = []
    drifted: list[tuple[str, str, str]] = []

    for stage, by_mode in sorted((doc.get("modes_detail") or {}).items()):
        for mode in sorted(by_mode):
            key = f"{stage}.{mode}"
            entry = modes.get(key)
            if not entry:
                problems.append(f"{key}: 账本里没有这个 mode（新增 mode 必须 stamp）")
                continue
            if not cv.VERSION_RE.match(str(entry.get("version") or "")):
                problems.append(f"{key}: 版本号格式非法 {entry.get('version')!r}")
            spec = cv.mode_spec(stage, mode, doc=doc)
            if cv.spec_digest(spec) != entry.get("digest"):
                drifted.append((key, entry.get("version") or "?", entry.get("note") or ""))
            if entry.get("digest") != cv.spec_digest(entry.get("spec") or {}):
                problems.append(f"{key}: 账本自身的 spec 与 digest 不一致（账本被手改过）")

    extra = sorted(
        set(modes) - {f"{s}.{m}" for s, bm in (doc.get("modes_detail") or {}).items() for m in bm}
    )
    for key in extra:
        problems.append(f"{key}: 账本里有、契约里已删（mode 下线也要 stamp 一次）")

    for key, version, note in drifted:
        print(f"[stamp] {key} 的契约已变更，但版本仍停在 {version}（{note}）", file=sys.stderr)
    for p in problems:
        print(f"[stamp] {p}", file=sys.stderr)
    if drifted or problems:
        print(
            "[stamp] 失败：契约变更必须随一次带说明的发布提交 ——\n"
            f'        {sys.executable} tools/stamp_contracts.py --note "这次改了什么、为什么"',
            file=sys.stderr,
        )
        return 1
    print(f"[stamp] ok：{len(modes)} 个 mode 的版本与契约一致")
    return 0


def cmd_stamp(args: argparse.Namespace) -> int:
    doc = _contracts()
    try:
        ledger, report = cv.plan_stamp(doc, _previous(), note=args.note or "", actor=args.actor)
    except ValueError as exc:
        print(f"[stamp] {exc}", file=sys.stderr)
        return 2

    # mode 下线时其余 mode 的指纹可能毫无变化：report 为空，但账本必须重写一次，
    # 把已删除的 mode 从账本里摘掉（否则 --check 会一直报「账本里有、契约里已删」）。
    prev_keys = set((_previous() or {}).get("modes") or {})
    retired = sorted(prev_keys - set(ledger.get("modes") or {}))

    if not report and not retired:
        print("[stamp] 有效字段契约没有变化，不发新版本（改 description 不算）")
        return 0

    for item in report:
        head = f"[stamp] {item['mode']} -> {item['version']} ({item['level']})"
        print(head)
        for ch in item["changes"]:
            print(f"        - {ch['field']} {ch['kind']}: {ch['detail']}")
    for key in retired:
        print(f"[stamp] {key}: mode 已从契约下线，同步移出账本")
    breaking = [i["mode"] for i in report if i["level"] == cv.LEVEL_BREAKING]

    if args.dry_run:
        print("[stamp] dry-run：未写账本")
        return 0
    path = cv.write_ledger(ledger, SCHEMAS)
    print(
        f"[stamp] 已写入 {path.relative_to(ROOT)}（{len(report)} 个 mode，下线 {len(retired)} 个）"
    )
    if breaking:
        print(
            "[stamp] 注意：以下 mode 是 breaking 变更，钉在旧版本的 workflow 会被阻断（output_contract_drift）：\n"
            f"        {', '.join(breaking)}",
            file=sys.stderr,
        )
    return 0


def cmd_pin_plan(args: argparse.Namespace) -> int:
    path = Path(args.pin_plan)
    plan = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(plan, dict) or not plan.get("steps"):
        print(f"[stamp] {path}: 不是一份计划 YAML", file=sys.stderr)
        return 2
    pinned, missing = cv.pin_plan(plan, SCHEMAS)
    for key in missing:
        print(f"[stamp] {key}: 账本里没有版本，先跑 stamp", file=sys.stderr)
    if missing and args.check:
        return 1
    if args.check:
        drift = [
            f"{s['id']}({s['stage']}.{s['mode']})"
            for s, raw in zip(pinned["steps"], plan["steps"], strict=True)
            if (raw.get("contract_pin") or {}).get("version")
            != (s.get("contract_pin") or {}).get("version")
        ]
        print(f"[stamp] {path}: pin 落后于当前契约的步骤 {drift or '无'}")
        return 1 if drift else 0
    path.write_text(yaml.safe_dump(pinned, sort_keys=False, allow_unicode=True), encoding="utf-8")
    print(f"[stamp] {path}: 已钉住 {len(pinned['steps']) - len(missing)} 个 step")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="契约版本发布/校验（时间戳版本 + 变更说明必填）")
    ap.add_argument("--check", action="store_true", help="只校验账本与契约是否一致（CI 用）")
    ap.add_argument("--note", default="", help="变更说明（发布必填）")
    ap.add_argument("--actor", default="cli", help="操作者（写进账本）")
    ap.add_argument("--dry-run", action="store_true", help="只打印变更，不写账本")
    ap.add_argument("--pin-plan", metavar="PLAN_YAML", help="把当前契约版本钉进这份计划")
    args = ap.parse_args(argv)

    if args.pin_plan:
        return cmd_pin_plan(args)
    if args.check:
        return cmd_check(args)
    return cmd_stamp(args)


if __name__ == "__main__":
    raise SystemExit(main())
