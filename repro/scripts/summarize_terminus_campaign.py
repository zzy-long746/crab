#!/usr/bin/env python3
"""Aggregate all Terminus replay/fault batch summaries into one report."""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CAMPAIGN = Path("/proj/nfv-measurements-PG0/crab/campaign")
BATCHES = Path("/proj/nfv-measurements-PG0/crab/batches")


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load_summary(batch: str) -> dict | None:
    path = BATCHES / f"batch{batch}" / "summary.json"
    if not path.is_file():
        return None
    try:
        return load_json(path)
    except Exception:
        return None


def fault_group_stats(summary: dict) -> dict:
    """Normalize fault stats across runner-native and hand-updated summaries."""
    fault = summary.get("fault") or {}
    groups = fault.get("groups") or {}
    rows = passed = failed = verification = actual = skipped = 0
    if groups:
        for group in groups.values():
            rows += int(group.get("rows", 0) or 0)
            passed += int(group.get("passed", 0) or 0)
            failed += int(group.get("failed", 0) or 0)
            verification += int(group.get("verification_passed", 0) or 0)
            actual += int(group.get("actual_fault_injected", 0) or 0)
            skipped += int(group.get("fault_injection_skipped_count", 0) or 0)
    else:
        rows = int(fault.get("rows", 0) or 0)
        passed = int(fault.get("passed", 0) or 0)
        failed = int(fault.get("failed", 0) or 0)
        verification = int(fault.get("verification_passed", 0) or 0)
        actual = int(fault.get("actual_fault_injected", 0) or 0)
        skipped = int(fault.get("fault_injection_skipped_count", 0) or 0)
    return {
        "status": fault.get("status", "unknown"),
        "rows": rows,
        "passed": passed,
        "failed": failed,
        "verification_passed": verification,
        "actual_fault_injected": actual,
        "fault_injection_skipped": skipped,
    }


def main() -> None:
    sub_path = CAMPAIGN / "sub_batches.json"
    sub_manifest = load_json(sub_path)["sub_batches"] if sub_path.is_file() else []
    sub_by_id = {m["id"]: m for m in sub_manifest}

    entries: list[dict] = []
    # batch01 is the original first batch and is already complete.
    b1 = load_summary("01")
    if b1 is not None:
        entries.append(
            {
                "batch": "01",
                "source": "01",
                "tasks": b1.get("tasks", []),
                "rows": int(b1.get("rows", 0) or 0),
                "summary": b1,
            }
        )
    for nid in sorted(sub_by_id, key=lambda x: int(x)):
        meta = sub_by_id[nid]
        s = load_summary(nid)
        if s is None:
            entries.append(
                {
                    "batch": nid,
                    "source": meta["source_batch"],
                    "tasks": meta.get("tasks", []),
                    "rows": int(meta.get("rows", 0) or 0),
                    "summary": None,
                }
            )
            continue
        entries.append(
            {
                "batch": nid,
                "source": meta["source_batch"],
                "tasks": s.get("tasks", meta.get("tasks", [])),
                "rows": int(s.get("rows", meta.get("rows", 0)) or 0),
                "summary": s,
            }
        )

    by_source: dict[str, dict] = defaultdict(
        lambda: {
            "rows": 0,
            "replay_passed": 0,
            "replay_failed": 0,
            "fault_rows": 0,
            "actual": 0,
            "verification": 0,
            "fault_passed": 0,
            "fault_failed": 0,
            "skipped": 0,
        }
    )
    total = {
        "rows": 0,
        "replay_passed": 0,
        "replay_failed": 0,
        "fault_rows": 0,
        "actual": 0,
        "verification": 0,
        "fault_passed": 0,
        "fault_failed": 0,
        "skipped": 0,
    }
    sub_rows = []
    replay_failures: list[dict] = []
    setup_failures: list[dict] = []
    fault_failures: list[dict] = []
    missing: list[str] = []

    for e in entries:
        s = e["summary"]
        if s is None:
            missing.append(e["batch"])
            continue
        replay = s.get("replay") or {}
        fg = fault_group_stats(s)
        rp = int(replay.get("passed", 0) or 0)
        rf = int(replay.get("failed", 0) or 0)
        row = {
            "batch": e["batch"],
            "source": e["source"],
            "tasks": e["tasks"],
            "rows": e["rows"],
            "replay_status": replay.get("status", "unknown"),
            "replay_passed": rp,
            "replay_failed": rf,
            "fault": fg,
        }
        sub_rows.append(row)
        for key, value in (
            ("rows", e["rows"]),
            ("replay_passed", rp),
            ("replay_failed", rf),
            ("fault_rows", fg["rows"]),
            ("actual", fg["actual_fault_injected"]),
            ("verification", fg["verification_passed"]),
            ("fault_passed", fg["passed"]),
            ("fault_failed", fg["failed"]),
            ("skipped", fg["fault_injection_skipped"]),
        ):
            by_source[e["source"]][key] += value
            total[key] += value
        if replay.get("status") != "completed":
            setup_failures.append(
                {
                    "batch": e["batch"],
                    "source": e["source"],
                    "tasks": e["tasks"],
                    "replay_status": replay.get("status"),
                    "rows_failed": rf,
                }
            )
        for f in replay.get("failures") or []:
            replay_failures.append({"batch": e["batch"], "source": e["source"], **f})
        fault = s.get("fault") or {}
        for f in fault.get("failures") or []:
            fault_failures.append({"batch": e["batch"], "source": e["source"], **f})
        for group in (fault.get("groups") or {}).values():
            for f in group.get("failures") or []:
                item = {"batch": e["batch"], "source": e["source"], **f}
                if item not in fault_failures:
                    fault_failures.append(item)

    report = {
        "overall": total,
        "by_source_batch": dict(sorted(by_source.items())),
        "sub_batches": sub_rows,
        "missing_summaries": missing,
        "setup_failures": setup_failures,
        "replay_failures": replay_failures,
        "fault_failures": fault_failures,
    }
    (CAMPAIGN / "final_summary.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    lines: list[str] = []
    lines.append("# Terminus Replay + Fault 全批次汇总\n")
    lines.append("## Overall\n")
    lines.append(
        f"- rows: {total['rows']}\n"
        f"- replay passed: {total['replay_passed']}\n"
        f"- replay failed: {total['replay_failed']}\n"
        f"- fault input rows: {total['fault_rows']}\n"
        f"- actual fault injected: {total['actual']}\n"
        f"- fault verification passed: {total['verification']}\n"
        f"- fault passed (actual+verify): {total['fault_passed']}\n"
        f"- fault failed: {total['fault_failed']}\n"
        f"- fault injection skipped: {total['skipped']}\n"
    )
    lines.append("## By source batch\n")
    lines.append("| source | rows | replay P/F | fault rows | actual injected | verification passed | fault P/F | skipped |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for source, v in sorted(by_source.items()):
        lines.append(
            f"| {source} | {v['rows']} | {v['replay_passed']}/{v['replay_failed']} | "
            f"{v['fault_rows']} | {v['actual']} | {v['verification']} | "
            f"{v['fault_passed']}/{v['fault_failed']} | {v['skipped']} |"
        )
    lines.append("\n## By sub-batch\n")
    lines.append("| batch | source | rows | replay P/F | fault rows | actual | verification | fault P/F | skipped |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for r in sub_rows:
        f = r["fault"]
        lines.append(
            f"| {r['batch']} | {r['source']} | {r['rows']} | "
            f"{r['replay_passed']}/{r['replay_failed']} | {f['rows']} | "
            f"{f['actual_fault_injected']} | {f['verification_passed']} | "
            f"{f['passed']}/{f['failed']} | {f['fault_injection_skipped']} |"
        )
    if missing:
        lines.append("\n## Missing summaries\n")
        lines.append(", ".join(missing))
    lines.append("\n## Setup failures (no replay CSV)\n")
    if setup_failures:
        for f in setup_failures:
            lines.append(
                f"- batch {f['batch']} ({f['source']}): {', '.join(f['tasks'])} "
                f"status={f['replay_status']} rows_failed={f['rows_failed']}"
            )
    else:
        lines.append("- none")
    lines.append("\n## Replay failures\n")
    if replay_failures:
        for f in replay_failures:
            lines.append(
                f"- batch {f['batch']} {f.get('task_id')} {f.get('trial')}: {f.get('reason')}"
            )
    else:
        lines.append("- none")
    lines.append("\n## Fault failures\n")
    if fault_failures:
        for f in fault_failures:
            lines.append(
                f"- batch {f['batch']} {f.get('task_id')} {f.get('trial')}: {f.get('reason')}"
            )
    else:
        lines.append("- none")
    (CAMPAIGN / "final_summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()