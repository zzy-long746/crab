#!/usr/bin/env python3
"""Run one Terminus replay batch: replay -> filter -> fault -> summary -> cleanup.

This is a thin operational wrapper around ``benchmarks.run``. It intentionally
keeps all large outputs on the project NFS share and only writes tiny batch
datasets/configs inside the repository (so relative trace paths stay valid).
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VENV_PY = Path("/opt/crab/venv/bin/python")
OUT_ROOT = Path("/proj/nfv-measurements-PG0/crab/batches")
DATASETS = ROOT / "results" / "datasets"
CONFIGS = ROOT / "repro" / "configs" / "batches"
DOCKER_PREFIX = "crab-termnius-"


def log(msg: str) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[{stamp}] {msg}", flush=True)


def run(cmd: list[str], *, cwd: Path | None = None, stdout_path: Path | None = None) -> int:
    if stdout_path is not None:
        stdout_path.parent.mkdir(parents=True, exist_ok=True)
        with stdout_path.open("w", encoding="utf-8") as fh:
            proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, stdout=fh, stderr=subprocess.STDOUT)
    else:
        proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None)
    return proc.returncode


def write_yaml(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_rows(path: Path) -> list[dict]:
    rows: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def read_csv(path: Path) -> list[dict[str, str]]:
    csv.field_size_limit(sys.maxsize)
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def as_int(value: object, default: int = -1) -> int:
    try:
        return int(float(str(value)))
    except (TypeError, ValueError):
        return default


def as_float(value: object, default: float = 0.0) -> float:
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return default


def sandbox_index(row: dict[str, str]) -> int:
    raw = str(row.get("sandbox_id", "")).strip()
    for prefix in ("sandbox-", "fault-"):
        if raw.startswith(prefix):
            try:
                return int(raw.rsplit("-", 1)[-1])
            except ValueError:
                return -1
    return -1


def replay_passed(row: dict[str, str]) -> bool:
    return (
        str(row.get("verification_status", "")).strip() == "passed"
        and not str(row.get("task_error", "")).strip()
        and as_int(row.get("replay_final_trace_cursor")) == as_int(row.get("trace_response_count"))
    )


def replay_reason(row: dict[str, str]) -> str:
    parts: list[str] = []
    status = str(row.get("verification_status", "")).strip()
    err = str(row.get("task_error", "")).strip()
    if status and status != "passed":
        parts.append(f"verification={status}")
    if err:
        parts.append(f"task_error={err[:120]}")
    if as_int(row.get("replay_final_trace_cursor")) != as_int(row.get("trace_response_count")):
        parts.append(
            f"cursor={row.get('replay_final_trace_cursor')}/{row.get('trace_response_count')}"
        )
    return "; ".join(parts) or "unknown"


def fault_passed(row: dict[str, str], actual_injected: bool) -> bool:
    return (
        actual_injected
        and str(row.get("verification_status", "")).strip() == "passed"
        and not str(row.get("task_error", "")).strip()
        and as_int(row.get("events_injected")) == 1
        and as_int(row.get("recoveries_succeeded")) >= 1
    )


def fault_reason(row: dict[str, str], actual_injected: bool) -> str:
    parts: list[str] = []
    status = str(row.get("verification_status", "")).strip()
    err = str(row.get("task_error", "")).strip()
    if not actual_injected:
        parts.append("fault_injection_skipped")
    if status and status != "passed":
        parts.append(f"verification={status}")
    if err:
        parts.append(f"task_error={err[:120]}")
    if as_int(row.get("events_injected")) != 1:
        parts.append(f"events_injected={row.get('events_injected')}")
    if as_int(row.get("recoveries_succeeded")) < 1:
        parts.append(f"recoveries_succeeded={row.get('recoveries_succeeded')}")
    return "; ".join(parts) or "unknown"


def run_fault_group(
    *,
    label: str,
    rows: list[dict],
    batch: str,
    chunk: int,
    out_dir: Path,
    note,
) -> dict[str, object]:
    """Run one fault group with a fixed forced chunk (1=1/3, 2=2/3)."""
    marker = "early_1_3" if chunk == 1 else "mid_2_3"
    marked: list[dict] = []
    for row in rows:
        copy = dict(row)
        copy["trace_fault_injection"] = marker
        copy["trace_fault_chunk"] = chunk
        marked.append(copy)

    fault_rows_path = DATASETS / f"terminus_replay_batch{batch}_fault_{label}.jsonl"
    fault_rows_path.write_text(
        "\n".join(json.dumps(r, sort_keys=True) for r in marked) + "\n",
        encoding="utf-8",
    )
    fault_cfg = CONFIGS / f"fault.batch{batch}.{label}.yaml"
    write_yaml(
        fault_cfg,
        [
            "scenario: fault",
            "mode: auto",
            "provider: openai",
            "agent: terminus",
            "llm_service: terminus_trace_replay",
            f"task_dataset: {fault_rows_path}",
            f"sandboxes: {len(marked)}",
            "iterations: 3",
            "phase_workers:",
            # Short traces may need to build an image here; keep setup serial.
            f"  setup: {1 if chunk == 1 else 4}",
            "  run: 4",
            "  verification: 2",
            f"output: {out_dir / f'fault_{label}.csv'}",
            f"log_file: {out_dir / f'fault_{label}.log'}",
            "log_level: info",
            "scenario_options:",
            "  injection_rate: 0.0",
            f"  first_forced_event_chunk: {chunk}",
        ],
    )
    shutil.copy2(fault_cfg, out_dir / fault_cfg.name)
    note(f"wrote fault group {label}: rows={len(marked)} chunk={chunk} marker={marker}")
    fault_csv = out_dir / f"fault_{label}.csv"
    fault_log = out_dir / f"fault_{label}.log"
    rc = run(
        ["sudo", str(VENV_PY), "-m", "benchmarks.run", "--config", str(fault_cfg)],
        cwd=ROOT,
        stdout_path=out_dir / f"console_fault_{label}.log",
    )
    note(f"fault group {label} exit={rc}")
    if rc != 0 or not fault_csv.is_file():
        return {
            "label": label,
            "status": "setup_failed" if rc != 0 else "missing_csv",
            "exit": rc,
            "rows": len(marked),
            "injection_chunk": chunk,
            "marker": marker,
            "input": str(fault_rows_path),
        }

    frows = read_csv(fault_csv)
    fault_text = fault_log.read_text(encoding="utf-8", errors="replace") if fault_log.is_file() else ""
    injected_sbx = set(re.findall(r"Injected fault into sandbox=(fault-\d+)", fault_text))
    skipped_sbx = set(re.findall(r"Skipping fault injection for sandbox=(fault-\d+)", fault_text))
    by_fidx: dict[int, dict[str, str]] = {}
    for c in frows:
        idx = sandbox_index(c)
        if idx >= 0:
            by_fidx[idx] = c
    failures: list[dict[str, object]] = []
    skipped: list[dict[str, object]] = []
    passed = 0
    verification_passed = 0
    actual_injected = 0
    for idx, batch_row in enumerate(marked):
        c = by_fidx.get(idx)
        if c is None:
            failures.append(
                {
                    "group": label,
                    "index": idx,
                    "task_id": batch_row["task_id"],
                    "trial": batch_row["trace_trial_dir"],
                    "reason": "missing_csv_row",
                }
            )
            continue
        sid = str(c.get("sandbox_id", "")).strip()
        actual = sid in injected_sbx
        if str(c.get("verification_status", "")).strip() == "passed":
            verification_passed += 1
        if actual:
            actual_injected += 1
        else:
            skipped.append(
                {
                    "group": label,
                    "sandbox_id": sid,
                    "task_id": batch_row["task_id"],
                    "trial": batch_row["trace_trial_dir"],
                    "injection_chunk": chunk,
                    "marker": marker,
                    "verification_status": c.get("verification_status"),
                }
            )
        if fault_passed(c, actual):
            passed += 1
        else:
            failures.append(
                {
                    "group": label,
                    "index": idx,
                    "task_id": batch_row["task_id"],
                    "trial": batch_row["trace_trial_dir"],
                    "sandbox_id": sid,
                    "actual_injected": actual,
                    "reason": fault_reason(c, actual),
                    "events_injected": c.get("events_injected"),
                    "recoveries_succeeded": c.get("recoveries_succeeded"),
                    "verification_status": c.get("verification_status"),
                    "task_error": c.get("task_error"),
                }
            )
    note(
        f"fault group {label}: rows={len(frows)} actual_injected={actual_injected} "
        f"verification_passed={verification_passed} passed={passed} failed={len(failures)}"
    )
    return {
        "label": label,
        "status": "completed",
        "exit": rc,
        "csv": str(fault_csv),
        "log": str(fault_log),
        "input": str(fault_rows_path),
        "rows": len(frows),
        "injection_chunk": chunk,
        "marker": marker,
        "passed": passed,
        "failed": len(failures),
        "verification_passed": verification_passed,
        "actual_fault_injected": actual_injected,
        "fault_injection_skipped_count": len(skipped),
        "fault_injection_skipped": skipped,
        "failures": failures,
        "events_injected_counts": dict(collections.Counter(r.get("events_injected", "") for r in frows)),
        "recoveries_succeeded_counts": dict(collections.Counter(r.get("recoveries_succeeded", "") for r in frows)),
        "verification_counts": dict(collections.Counter(r.get("verification_status", "") for r in frows)),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch", required=True, help="batch id, e.g. 01")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--keep-images", action="store_true")
    parser.add_argument(
        "--short-max-turns",
        type=int,
        default=3,
        help="traces with trace_response_count <= this inject at chunk 1 (1/3)",
    )
    args = parser.parse_args()

    batch = f"{int(args.batch):02d}"
    batch_path = DATASETS / f"terminus_replay_batch{batch}.jsonl"
    if not batch_path.is_file():
        raise SystemExit(f"batch dataset not found: {batch_path}")
    rows = load_rows(batch_path)
    tasks = sorted({str(r["task_id"]) for r in rows})

    out_dir = OUT_ROOT / f"batch{batch}"
    out_dir.mkdir(parents=True, exist_ok=True)
    runner_log = out_dir / "runner.log"

    def note(msg: str) -> None:
        log(msg)
        with runner_log.open("a", encoding="utf-8") as fh:
            fh.write(msg + "\n")

    note(f"===== batch {batch} start rows={len(rows)} tasks={len(tasks)} =====")
    note(f"tasks: {', '.join(tasks)}")

    disk_before = shutil.disk_usage("/")
    zpool_before = subprocess.run(
        ["sudo", "zpool", "list"], capture_output=True, text=True
    ).stdout.strip()
    note(f"disk before: total={disk_before.total / 1e9:.1f}G used={disk_before.used / 1e9:.1f}G free={disk_before.free / 1e9:.1f}G")
    note(f"zpool before: {zpool_before.splitlines()[0] if zpool_before else 'n/a'}")

    replay_cfg = CONFIGS / f"e2e.batch{batch}.yaml"
    write_yaml(
        replay_cfg,
        [
            "scenario: e2e",
            "mode: manual",
            "provider: openai",
            "agent: terminus",
            "llm_service: terminus_trace_replay",
            f"task_dataset: {batch_path}",
            f"sandboxes: {len(rows)}",
            "iterations: 1",
            "phase_workers:",
            "  setup: 1",
            "  run: 4",
            "  verification: 2",
            f"output: {out_dir / 'replay.csv'}",
            f"log_file: {out_dir / 'replay.log'}",
            "log_level: info",
        ],
    )
    shutil.copy2(replay_cfg, out_dir / replay_cfg.name)
    note(f"wrote replay config: {replay_cfg}")

    if args.prepare_only:
        note("prepare-only: stopping before replay")
        return 0

    replay_rc = run(
        ["sudo", str(VENV_PY), "-m", "benchmarks.run", "--config", str(replay_cfg)],
        cwd=ROOT,
        stdout_path=out_dir / "console_replay.log",
    )
    note(f"replay exit={replay_rc}")

    summary: dict[str, object] = {
        "batch": batch,
        "rows": len(rows),
        "tasks": tasks,
        "disk_before": {
            "total_gb": round(disk_before.total / 1e9, 2),
            "used_gb": round(disk_before.used / 1e9, 2),
            "free_gb": round(disk_before.free / 1e9, 2),
        },
        "replay": {"exit": replay_rc},
        "fault": {"status": "not_run"},
        "cleanup": {"keep_images": args.keep_images, "removed": [], "errors": [], "skipped_reason": None},
    }

    replay_csv = out_dir / "replay.csv"
    passed_rows: list[dict] = []
    if replay_rc != 0 or not replay_csv.is_file():
        summary["replay"].update(
            {
                "status": "setup_failed" if replay_rc != 0 else "missing_csv",
                "passed": 0,
                "failed": len(rows),
            }
        )
        note("replay did not produce a CSV; skipping fault")
    else:
        csv_rows = read_csv(replay_csv)
        failures: list[dict[str, object]] = []
        by_index: dict[int, dict[str, str]] = {}
        for c in csv_rows:
            idx = sandbox_index(c)
            if idx >= 0:
                by_index[idx] = c
        for idx, batch_row in enumerate(rows):
            c = by_index.get(idx)
            if c is None:
                failures.append({"index": idx, "task_id": batch_row["task_id"], "trial": batch_row["trace_trial_dir"], "reason": "missing_csv_row"})
                continue
            if replay_passed(c):
                passed_rows.append(batch_row)
            else:
                failures.append(
                    {
                        "index": idx,
                        "task_id": batch_row["task_id"],
                        "trial": batch_row["trace_trial_dir"],
                        "reason": replay_reason(c),
                        "verification_status": c.get("verification_status"),
                        "task_error": c.get("task_error"),
                    }
                )
        summary["replay"].update(
            {
                "status": "completed",
                "csv": str(replay_csv),
                "rows": len(csv_rows),
                "passed": len(passed_rows),
                "failed": len(failures),
                "failures": failures,
            }
        )
        note(f"replay rows={len(csv_rows)} passed={len(passed_rows)} failed={len(failures)}")

        if passed_rows:
            short_max = max(1, int(args.short_max_turns))
            short_rows = [
                r for r in passed_rows
                if as_int(r.get("trace_response_count"), 0) <= short_max
            ]
            normal_rows = [
                r for r in passed_rows
                if as_int(r.get("trace_response_count"), 0) > short_max
            ]
            groups: dict[str, object] = {}
            if short_rows:
                groups["short"] = run_fault_group(
                    label="short",
                    rows=short_rows,
                    batch=batch,
                    chunk=1,
                    out_dir=out_dir,
                    note=note,
                )
            else:
                groups["short"] = {
                    "label": "short",
                    "status": "skipped_empty",
                    "rows": 0,
                    "injection_chunk": 1,
                    "marker": "early_1_3",
                }
            if normal_rows:
                groups["normal"] = run_fault_group(
                    label="normal",
                    rows=normal_rows,
                    batch=batch,
                    chunk=2,
                    out_dir=out_dir,
                    note=note,
                )
            else:
                groups["normal"] = {
                    "label": "normal",
                    "status": "skipped_empty",
                    "rows": 0,
                    "injection_chunk": 2,
                    "marker": "mid_2_3",
                }
            statuses = [str(g.get("status")) for g in groups.values()]
            overall = (
                "completed"
                if all(status in {"completed", "skipped_empty"} for status in statuses)
                else "failed"
            )
            group_failures: list[dict[str, object]] = []
            group_skipped: list[dict[str, object]] = []
            for group in groups.values():
                group_failures.extend(group.get("failures") or [])
                group_skipped.extend(group.get("fault_injection_skipped") or [])
            summary["fault"] = {
                "status": overall,
                "groups": groups,
                "short_max_turns": short_max,
                "rows": sum(int(g.get("rows", 0)) for g in groups.values()),
                "passed": sum(int(g.get("passed", 0)) for g in groups.values()),
                "failed": sum(int(g.get("failed", 0)) for g in groups.values()),
                "verification_passed": sum(
                    int(g.get("verification_passed", 0)) for g in groups.values()
                ),
                "actual_fault_injected": sum(
                    int(g.get("actual_fault_injected", 0)) for g in groups.values()
                ),
                "fault_injection_skipped_count": len(group_skipped),
                "fault_injection_skipped": group_skipped,
                "failures": group_failures,
            }
            note(
                f"fault groups: short={len(short_rows)} normal={len(normal_rows)} "
                f"status={overall} actual={summary['fault']['actual_fault_injected']}"
            )
        else:
            summary["fault"] = {"status": "skipped_no_passed_replay"}
            note("no replay-passed rows; skipping fault")

    # Targeted image cleanup only. Never prune global/base images.
    # Keep images when a stage failed so the batch can be retried cheaply.
    replay_completed = summary["replay"].get("status") == "completed"
    fault_status = str(summary["fault"].get("status"))
    should_cleanup = replay_completed and fault_status in {
        "completed",
        "skipped_no_passed_replay",
    }
    if args.keep_images:
        note("keep-images set; skipping image cleanup")
        summary["cleanup"]["skipped_reason"] = "keep_images"
    elif not should_cleanup:
        reason = f"failure: replay={summary['replay'].get('status')} fault={fault_status}"
        note(f"keeping images for retry ({reason})")
        summary["cleanup"]["skipped_reason"] = reason
    else:
        for task in tasks:
            image = DOCKER_PREFIX + task
            proc = subprocess.run(
                ["sudo", "docker", "image", "rm", "-f", image],
                capture_output=True,
                text=True,
            )
            if proc.returncode == 0:
                summary["cleanup"]["removed"].append(image)
                note(f"removed image {image}")
            else:
                summary["cleanup"]["errors"].append(
                    {"image": image, "error": (proc.stderr or proc.stdout).strip()[:200]}
                )

    disk_after = shutil.disk_usage("/")
    zpool_after = subprocess.run(
        ["sudo", "zpool", "list"], capture_output=True, text=True
    ).stdout.strip()
    summary["disk_after"] = {
        "total_gb": round(disk_after.total / 1e9, 2),
        "used_gb": round(disk_after.used / 1e9, 2),
        "free_gb": round(disk_after.free / 1e9, 2),
    }
    summary["zpool_before"] = zpool_before
    summary["zpool_after"] = zpool_after
    (out_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    note(f"summary written: {out_dir / 'summary.json'}")
    note(f"disk after: free={disk_after.free / 1e9:.1f}G")
    note(f"===== batch {batch} end =====")

    replay_ok = summary["replay"].get("status") == "completed"
    fault_status = summary["fault"].get("status")
    fault_ok = fault_status in {"completed", "skipped_no_passed_replay"}
    return 0 if (replay_ok and fault_ok) else 1


if __name__ == "__main__":
    raise SystemExit(main())
