#!/usr/bin/env python3
"""Analyze Crab fault-run telemetry across the 67 valid Terminus2 trajectories.

Valid scope (67 trajectories):
  - 64 fault-passed trajectories
  - 3 confirmed Crab/CRIU/replay failures:
      sqlite-with-gcov__uxijX92 (batch 213)
      build-pov-ray__oqNZo8y    (batch 220)
      build-pmars__oUXMKkP      (batch 225)

Excluded (3 invalid trajectories from the 70 replay-passed pool):
  - regex-log__AEanV5S (batch 01): verification uv timeout
  - regex-log__tXcS3om (batch 01): verification uv timeout
  - constraints-scheduling__qymhLz4 (batch 208): fault injection skipped

Outputs (written to /proj/nfv-measurements-PG0/crab/campaign/):
  - telemetry_analysis_67.json
  - telemetry_analysis_67.md
  - plots/fig13_checkpoint_sparsity.png (if matplotlib available)
  - plots/fig17_checkpoint_latency.png  (if matplotlib available)
"""
from __future__ import annotations

import csv
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

csv.field_size_limit(sys.maxsize)

REPO_ROOT = Path(__file__).resolve().parents[2]
BATCHES_ROOT = Path("/proj/nfv-measurements-PG0/crab/batches")
CAMPAIGN_ROOT = Path("/proj/nfv-measurements-PG0/crab/campaign")

EXCLUDED_TRIALS = {
    "regex-log__AEanV5S",
    "regex-log__tXcS3om",
    "constraints-scheduling__qymhLz4",
}

REAL_FAILURE_TRIALS = {
    "sqlite-with-gcov__uxijX92",
    "build-pov-ray__oqNZo8y",
    "build-pmars__oUXMKkP",
}


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    xs = sorted(values)
    if len(xs) == 1:
        return float(xs[0])
    k = (len(xs) - 1) * (p / 100.0)
    lo = math.floor(k)
    hi = math.ceil(k)
    if lo == hi:
        return float(xs[int(k)])
    return float(xs[lo] + (xs[hi] - xs[lo]) * (k - lo))


def stats_summary(values: list[float]) -> dict[str, float | int]:
    if not values:
        return {"count": 0, "mean": 0.0, "min": 0.0, "p50": 0.0, "p75": 0.0, "p90": 0.0, "p95": 0.0, "p99": 0.0, "max": 0.0}
    return {
        "count": len(values),
        "mean": round(statistics.fmean(values), 3),
        "min": round(min(values), 3),
        "p50": round(percentile(values, 50), 3),
        "p75": round(percentile(values, 75), 3),
        "p90": round(percentile(values, 90), 3),
        "p95": round(percentile(values, 95), 3),
        "p99": round(percentile(values, 99), 3),
        "max": round(max(values), 3),
    }


def sandbox_index(row: dict[str, str]) -> int:
    raw = str(row.get("sandbox_id", "")).strip()
    for prefix in ("fault-", "sandbox-"):
        if raw.startswith(prefix):
            try:
                return int(raw.rsplit("-", 1)[-1])
            except ValueError:
                return -1
    return -1


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def discover_valid_trajectories() -> tuple[list[dict[str, Any]], dict[Path, dict[str, dict[str, Any]]]]:
    """Map every valid trajectory to its (telemetry_path, sandbox_id)."""
    sub_path = CAMPAIGN_ROOT / "sub_batches.json"
    batch_ids = ["01"]
    if sub_path.is_file():
        sub_manifest = json.loads(sub_path.read_text(encoding="utf-8"))["sub_batches"]
        batch_ids.extend(sorted((m["id"] for m in sub_manifest), key=lambda x: int(x)))

    selected: list[dict[str, Any]] = []
    # telemetry_path -> {sandbox_id -> traj_meta}
    by_tel_file: dict[Path, dict[str, dict[str, Any]]] = defaultdict(dict)

    for bid in batch_ids:
        bdir = BATCHES_ROOT / f"batch{bid}"
        spath = bdir / "summary.json"
        if not spath.is_file():
            continue
        summary = json.loads(spath.read_text(encoding="utf-8"))
        fault = summary.get("fault") or {}
        groups = fault.get("groups") or {}

        # Normalize batch01 (legacy top-level fault.csv or groups) vs batch201+ (groups)
        group_entries: list[tuple[str, dict[str, Any]]] = []
        if groups:
            for label, g in groups.items():
                if g.get("status") == "completed" and g.get("csv"):
                    group_entries.append((label, g))
        elif fault.get("status") == "completed" and fault.get("csv"):
            group_entries.append(("default", fault))

        for label, g in group_entries:
            csv_path = Path(g["csv"])
            input_path = Path(g["input"])
            if not input_path.is_absolute():
                input_path = REPO_ROOT / input_path
            tel_path = csv_path.with_suffix(".telemetry.jsonl")
            if not csv_path.is_file() or not input_path.is_file() or not tel_path.is_file():
                raise FileNotFoundError(
                    f"Missing fault artifact for batch {bid} group {label}: "
                    f"csv={csv_path.is_file()} input={input_path.is_file()} tel={tel_path.is_file()}"
                )
            input_rows = load_jsonl(input_path)
            with csv_path.open(encoding="utf-8", newline="") as fh:
                csv_rows = list(csv.DictReader(fh))
            by_idx = {sandbox_index(r): r for r in csv_rows if sandbox_index(r) >= 0}

            for idx, inp in enumerate(input_rows):
                trial = str(inp["trace_trial_dir"])
                task_id = str(inp["task_id"])
                if trial in EXCLUDED_TRIALS:
                    continue
                crow = by_idx.get(idx)
                if crow is None:
                    raise RuntimeError(f"Missing CSV row for {bid}/{label}/idx={idx} ({trial})")
                sid = str(crow["sandbox_id"]).strip()
                outcome = "real_failure" if trial in REAL_FAILURE_TRIALS else "passed"
                meta = {
                    "batch": bid,
                    "group": label,
                    "sandbox_id": sid,
                    "task_id": task_id,
                    "trial": trial,
                    "outcome": outcome,
                    "trace_response_count": int(inp.get("trace_response_count", 0)),
                    "fault_chunk": inp.get("trace_fault_chunk"),
                    "verification_status": crow.get("verification_status"),
                    "recovery_ms_avg": float(crow.get("recovery_ms_avg") or 0.0),
                    "readiness_ms_avg": float(crow.get("readiness_ms_avg") or 0.0),
                    "end_to_end_recovery_ms_avg": float(crow.get("end_to_end_recovery_ms_avg") or 0.0),
                    "telemetry_path": str(tel_path),
                }
                selected.append(meta)
                by_tel_file[tel_path][sid] = meta

    return selected, by_tel_file


def classify_decision(attrs: dict[str, Any]) -> str:
    if not attrs.get("should_checkpoint", False):
        return "skip"
    cp = bool(attrs.get("checkpoint_process", False))
    cf = bool(attrs.get("checkpoint_filesystem", False))
    if cp and cf:
        return "full"
    if cf and not cp:
        return "filesystem_only"
    if cp and not cf:
        return "process_only"
    return "skip"


def try_generate_plots(report: dict[str, Any], out_dir: Path) -> list[str]:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:
        return []

    out_dir.mkdir(parents=True, exist_ok=True)
    generated: list[str] = []

    # Figure 13: Checkpoint sparsity stacked horizontal bar
    fig, ax = plt.subplots(figsize=(8.0, 2.8), dpi=150)
    sp_all = report["fig13_sparsity"]["all_turns"]
    sp_post = report["fig13_sparsity"]["excluding_initial_bootstrap"]
    labels = ["All Turns (67 tasks)", "Excl. Turn-0 Bootstrap"]
    cats = ["skip", "filesystem_only", "full"]
    cat_labels = ["Skip Checkpoint", "Filesystem Only", "Full Checkpoint"]
    colors = ["#4c78a8", "#f58518", "#e45756"]

    y_pos = [0, 1]
    lefts = [0.0, 0.0]
    for cat, clabel, color in zip(cats, cat_labels, colors):
        vals = [sp_all["pct"][cat], sp_post["pct"][cat]]
        counts = [sp_all["counts"][cat], sp_post["counts"][cat]]
        bars = ax.barh(y_pos, vals, left=lefts, height=0.48, label=clabel, color=color)
        for i, (b, v, c) in enumerate(zip(bars, vals, counts)):
            if v >= 5.0:
                ax.text(
                    lefts[i] + v / 2.0,
                    y_pos[i],
                    f"{v:.1f}%\n({c})",
                    ha="center",
                    va="center",
                    color="white",
                    fontsize=8.5,
                    fontweight="bold",
                )
        lefts = [l + v for l, v in zip(lefts, vals)]

    ax.set_yticks(y_pos)
    ax.set_yticklabels(labels)
    ax.set_xlim(0, 100)
    ax.set_xlabel("Percentage of Agent Turns (%)")
    ax.set_title("Crab Checkpoint Sparsity on Terminus2 (67 Valid Trajectories)")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.22), ncol=3, frameon=False)
    plt.tight_layout()
    p13 = out_dir / "fig13_checkpoint_sparsity.png"
    fig.savefig(p13, bbox_inches="tight")
    plt.close(fig)
    generated.append(str(p13))

    # Figure 17: Checkpoint latency breakdown (left: log histogram + CDF; right: quantile composition)
    ckpts = report["_raw_checkpoint_records"]
    if ckpts:
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.5, 3.8), dpi=150)
        totals = sorted(c["total_ms"] for c in ckpts if c["total_ms"] > 0)
        fs_totals = [c["total_ms"] for c in ckpts if c["scope"] in ("filesystem", "filesystem_only") and c["total_ms"] > 0]
        full_totals = [c["total_ms"] for c in ckpts if c["scope"] == "full" and c["total_ms"] > 0]

        import numpy as np
        lo = max(1.0, min(totals) * 0.8)
        hi = max(totals) * 1.2
        bins = np.logspace(math.log10(lo), math.log10(hi), 30)
        ax1.hist(fs_totals, bins=bins, alpha=0.75, label="Filesystem-only", color="#4c78a8")
        ax1.hist(full_totals, bins=bins, alpha=0.75, label="Full (FS+Proc)", color="#e45756")
        ax1.set_xscale("log")
        ax1.set_xlabel("Checkpoint Dump Time (ms)")
        ax1.set_ylabel("Count")
        ax1.set_title("Overall Dump-Time Distribution")
        ax1.legend(loc="upper left", fontsize=8)
        ax1_r = ax1.twinx()
        cdf_y = [(i + 1) / len(totals) for i in range(len(totals))]
        ax1_r.plot(totals, cdf_y, color="black", linewidth=1.5, label="CDF")
        ax1_r.set_ylabel("CDF")
        ax1_r.set_ylim(0, 1.05)

        buckets = report["fig17_checkpoint_latency"]["quantile_buckets"]
        bx = list(range(len(buckets)))
        blabels = [b["bucket"] for b in buckets]
        b_fs = [b["filesystem_mean_ms"] for b in buckets]
        b_proc = [b["process_mean_ms"] for b in buckets]
        b_meta = [b["metadata_mean_ms"] for b in buckets]
        b_tot = [b["total_mean_ms"] for b in buckets]

        ax2.bar(bx, b_fs, label="Filesystem", color="#4c78a8")
        ax2.bar(bx, b_proc, bottom=b_fs, label="Process", color="#54a24b")
        b_fs_proc = [a + b for a, b in zip(b_fs, b_proc)]
        ax2.bar(bx, b_meta, bottom=b_fs_proc, label="Metadata", color="#f58518")
        ax2.plot(bx, b_tot, color="black", marker="o", markersize=3.5, linewidth=1.2, label="Total (wall)")
        ax2.set_xticks(bx)
        ax2.set_xticklabels(blabels, rotation=45, fontsize=7.5)
        ax2.set_xlabel("Total-Time Percentile Bucket")
        ax2.set_ylabel("Bucket Mean (ms)")
        ax2.set_title("Quantile Composition")
        ax2.legend(loc="upper left", fontsize=8)

        plt.tight_layout()
        p17 = out_dir / "fig17_checkpoint_latency.png"
        fig.savefig(p17, bbox_inches="tight")
        plt.close(fig)
        generated.append(str(p17))

    return generated


def main() -> int:
    selected, by_tel_file = discover_valid_trajectories()
    n_passed = sum(1 for s in selected if s["outcome"] == "passed")
    n_real_fail = sum(1 for s in selected if s["outcome"] == "real_failure")
    unique_tasks = sorted({s["task_id"] for s in selected})
    assert len(selected) == 67, f"Expected 67 valid trajectories, got {len(selected)}"
    assert n_passed == 64 and n_real_fail == 3, f"Unexpected split: passed={n_passed}, real_fail={n_real_fail}"

    # Accumulators
    eval_all = Counter()
    eval_post = Counter()
    eval_by_outcome: dict[str, Counter] = {"passed": Counter(), "real_failure": Counter()}
    eval_reasons = Counter()
    flow_status = Counter()
    flow_status_by_outcome: dict[str, Counter] = {"passed": Counter(), "real_failure": Counter()}

    # Component latencies (ms)
    coord_forward_ms: list[float] = []
    coord_gate_wait_ms: list[float] = []
    sched_eval_ms: list[float] = []
    inspect_ms: list[float] = []

    # Checkpoint records keyed by (tel_path, sandbox_id, checkpoint_id)
    ckpt_records: dict[tuple[str, str, str], dict[str, Any]] = defaultdict(
        lambda: {
            "scope": "unknown",
            "outcome": "passed",
            "total_ms": 0.0,
            "filesystem_ms": 0.0,
            "process_ms": 0.0,
            "metadata_ms": 0.0,
            "process_size_bytes": 0.0,
            "fs_written_bytes": 0.0,
            "estimated_io_bytes": 0.0,
        }
    )

    # Restore / recovery metrics
    restore_total_ms: list[float] = []
    restore_fs_ms: list[float] = []
    restore_proc_ms: list[float] = []
    restore_manifest_ms: list[float] = []
    recovery_total_ms: list[float] = []
    restore_mixed_count = 0
    restore_total_count = 0
    restore_gap_turns: list[float] = []

    for tel_path, sbx_map in sorted(by_tel_file.items()):
        tel_key = str(tel_path)
        with tel_path.open(encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                ev = json.loads(line)
                attrs = ev.get("attributes") or {}
                sid = str(attrs.get("sandbox_id", "")).strip()
                if sid not in sbx_map:
                    continue
                meta = sbx_map[sid]
                outcome = meta["outcome"]
                name = ev.get("name") or ""
                val = ev.get("value")

                if name == "scheduler.evaluate":
                    cat = classify_decision(attrs)
                    reason = str(attrs.get("reason", ""))
                    eval_all[cat] += 1
                    eval_by_outcome[outcome][cat] += 1
                    eval_reasons[reason] += 1
                    if reason != "no_previous_checkpoint":
                        eval_post[cat] += 1
                elif name == "scheduler.evaluate.duration_ms" and val is not None:
                    sched_eval_ms.append(float(val))
                elif "inspect" in name and name.endswith(".duration_ms") and val is not None:
                    inspect_ms.append(float(val))
                elif name == "checkpoint.flow.duration_ms":
                    st = str(attrs.get("status", "unknown"))
                    scope = str(attrs.get("checkpoint_scope", "none"))
                    flow_status[f"{st}:{scope}"] += 1
                    flow_status_by_outcome[outcome][f"{st}:{scope}"] += 1
                elif name == "interceptor.request.forward.duration_ms" and val is not None:
                    coord_forward_ms.append(float(val))
                elif name == "interceptor.response_gate.wait.duration_ms" and val is not None:
                    coord_gate_wait_ms.append(float(val))
                elif name == "checkpoint.total_ms" and val is not None:
                    cid = str(attrs.get("checkpoint_id", ""))
                    rec = ckpt_records[(tel_key, sid, cid)]
                    rec["scope"] = str(attrs.get("checkpoint_scope", rec["scope"]))
                    rec["outcome"] = outcome
                    rec["total_ms"] = float(val)
                elif name == "checkpoint.filesystem_ms" and val is not None:
                    cid = str(attrs.get("checkpoint_id", ""))
                    rec = ckpt_records[(tel_key, sid, cid)]
                    rec["scope"] = str(attrs.get("checkpoint_scope", rec["scope"]))
                    rec["outcome"] = outcome
                    rec["filesystem_ms"] = float(val)
                elif name == "checkpoint.process_ms" and val is not None:
                    cid = str(attrs.get("checkpoint_id", ""))
                    rec = ckpt_records[(tel_key, sid, cid)]
                    rec["scope"] = str(attrs.get("checkpoint_scope", rec["scope"]))
                    rec["outcome"] = outcome
                    rec["process_ms"] = float(val)
                elif name in (
                    "checkpoint.persist_artifacts_ms",
                    "checkpoint.persist_manifest_ms",
                    "checkpoint.write_manifest_ms",
                    "checkpoint.retention_policy_ms",
                ) and val is not None:
                    cid = str(attrs.get("checkpoint_id", ""))
                    rec = ckpt_records[(tel_key, sid, cid)]
                    rec["metadata_ms"] += float(val)
                elif name == "checkpoint.process.size_bytes" and val is not None:
                    cid = str(attrs.get("checkpoint_id", ""))
                    ckpt_records[(tel_key, sid, cid)]["process_size_bytes"] = float(val)
                elif name == "checkpoint.filesystem.written_bytes" and val is not None:
                    cid = str(attrs.get("checkpoint_id", ""))
                    ckpt_records[(tel_key, sid, cid)]["fs_written_bytes"] = float(val)
                elif name == "checkpoint.estimated_io_bytes" and val is not None:
                    cid = str(attrs.get("checkpoint_id", ""))
                    ckpt_records[(tel_key, sid, cid)]["estimated_io_bytes"] = float(val)
                elif name == "restore.total_ms" and val is not None:
                    restore_total_ms.append(float(val))
                    restore_total_count += 1
                    if attrs.get("restore.mixed_sources") is True:
                        restore_mixed_count += 1
                elif name == "restore.filesystem_ms" and val is not None:
                    restore_fs_ms.append(float(val))
                elif name == "restore.process_ms" and val is not None:
                    restore_proc_ms.append(float(val))
                elif name == "restore.resolve_manifest_ms" and val is not None:
                    restore_manifest_ms.append(float(val))
                elif name == "restore.source_gap.turns" and val is not None:
                    restore_gap_turns.append(float(val))
                elif name == "recovery.total.duration_ms" and val is not None:
                    recovery_total_ms.append(float(val))

    def build_sparsity(counter: Counter) -> dict[str, Any]:
        total = sum(counter.values())
        cats = ["skip", "filesystem_only", "process_only", "full"]
        counts = {c: int(counter.get(c, 0)) for c in cats}
        pct = {c: round((counts[c] / total * 100.0) if total else 0.0, 2) for c in cats}
        return {"total_turns": total, "counts": counts, "pct": pct}

    valid_ckpts = [r for r in ckpt_records.values() if r["total_ms"] > 0]
    fs_only_ckpts = [r for r in valid_ckpts if r["scope"] in ("filesystem", "filesystem_only")]
    full_ckpts = [r for r in valid_ckpts if r["scope"] == "full"]

    # Quantile buckets (10 deciles, like Paper Fig. 17 right)
    sorted_ckpts = sorted(valid_ckpts, key=lambda r: r["total_ms"])
    quantile_buckets: list[dict[str, Any]] = []
    if sorted_ckpts:
        n = len(sorted_ckpts)
        for b in range(10):
            lo = int(b * n / 10)
            hi = int((b + 1) * n / 10)
            chunk = sorted_ckpts[lo:hi]
            if not chunk:
                continue
            quantile_buckets.append(
                {
                    "bucket": f"{b*10:02d}-{(b+1)*10:02d}",
                    "count": len(chunk),
                    "total_mean_ms": round(statistics.fmean(r["total_ms"] for r in chunk), 2),
                    "filesystem_mean_ms": round(statistics.fmean(r["filesystem_ms"] for r in chunk), 2),
                    "process_mean_ms": round(statistics.fmean(r["process_ms"] for r in chunk), 2),
                    "metadata_mean_ms": round(statistics.fmean(r["metadata_ms"] for r in chunk), 2),
                    "full_ratio_pct": round(
                        sum(1 for r in chunk if r["scope"] == "full") / len(chunk) * 100.0, 1
                    ),
                }
            )

    csv_recovery_ms = [s["recovery_ms_avg"] for s in selected if s["recovery_ms_avg"] > 0]
    csv_readiness_ms = [s["readiness_ms_avg"] for s in selected if s["readiness_ms_avg"] > 0]
    csv_e2e_recovery_ms = [s["end_to_end_recovery_ms_avg"] for s in selected if s["end_to_end_recovery_ms_avg"] > 0]

    report: dict[str, Any] = {
        "scope": {
            "total_trajectories": len(selected),
            "passed_trajectories": n_passed,
            "real_failure_trajectories": n_real_fail,
            "unique_tasks": len(unique_tasks),
            "excluded_trials": sorted(EXCLUDED_TRIALS),
            "real_failure_trials": sorted(REAL_FAILURE_TRIALS),
            "effective_recovery_rate_pct": round(n_passed / len(selected) * 100.0, 2),
        },
        "fig13_sparsity": {
            "all_turns": build_sparsity(eval_all),
            "excluding_initial_bootstrap": build_sparsity(eval_post),
            "by_outcome": {
                "passed_64": build_sparsity(eval_by_outcome["passed"]),
                "real_failure_3": build_sparsity(eval_by_outcome["real_failure"]),
            },
            "reasons": dict(eval_reasons),
            "checkpoint_flow_outcomes": dict(flow_status),
            "checkpoint_flow_outcomes_by_outcome": {
                "passed_64": dict(flow_status_by_outcome["passed"]),
                "real_failure_3": dict(flow_status_by_outcome["real_failure"]),
            },
        },
        "fig14_16_component_overhead_ms": {
            "coordinator_forward_ms": stats_summary(coord_forward_ms),
            "coordinator_response_gate_wait_ms": stats_summary(coord_gate_wait_ms),
            "scheduler_evaluate_ms": stats_summary(sched_eval_ms),
            "inspector_query_ms": stats_summary(inspect_ms),
        },
        "fig17_checkpoint_latency": {
            "overall_total_ms": stats_summary([r["total_ms"] for r in valid_ckpts]),
            "filesystem_only_total_ms": stats_summary([r["total_ms"] for r in fs_only_ckpts]),
            "full_total_ms": stats_summary([r["total_ms"] for r in full_ckpts]),
            "filesystem_worker_ms": stats_summary([r["filesystem_ms"] for r in valid_ckpts if r["filesystem_ms"] > 0]),
            "process_worker_ms": stats_summary([r["process_ms"] for r in valid_ckpts if r["process_ms"] > 0]),
            "metadata_ms": stats_summary([r["metadata_ms"] for r in valid_ckpts if r["metadata_ms"] > 0]),
            "process_size_mb": stats_summary([r["process_size_bytes"] / (1024 * 1024) for r in valid_ckpts if r["process_size_bytes"] > 0]),
            "fs_written_mb": stats_summary([r["fs_written_bytes"] / (1024 * 1024) for r in valid_ckpts if r["fs_written_bytes"] > 0]),
            "quantile_buckets": quantile_buckets,
        },
        "recovery_and_restore": {
            "restore_total_ms": stats_summary(restore_total_ms),
            "restore_filesystem_ms": stats_summary(restore_fs_ms),
            "restore_process_ms": stats_summary(restore_proc_ms),
            "restore_resolve_manifest_ms": stats_summary(restore_manifest_ms),
            "recovery_total_ms": stats_summary(recovery_total_ms),
            "benchmark_recovery_ms": stats_summary(csv_recovery_ms),
            "benchmark_readiness_ms": stats_summary(csv_readiness_ms),
            "benchmark_e2e_recovery_ms": stats_summary(csv_e2e_recovery_ms),
            "mixed_source_restores": {
                "mixed_count": restore_mixed_count,
                "total_restores": restore_total_count,
                "mixed_pct": round((restore_mixed_count / restore_total_count * 100.0) if restore_total_count else 0.0, 2),
                "source_gap_turns": stats_summary(restore_gap_turns),
            },
        },
        "_raw_checkpoint_records": valid_ckpts,
    }

    plots = try_generate_plots(report, CAMPAIGN_ROOT / "plots")
    report.pop("_raw_checkpoint_records", None)
    report["plots"] = plots

    json_out = CAMPAIGN_ROOT / "telemetry_analysis_67.json"
    json_out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    # Markdown report
    sp_all = report["fig13_sparsity"]["all_turns"]
    sp_post = report["fig13_sparsity"]["excluding_initial_bootstrap"]
    sp_64 = report["fig13_sparsity"]["by_outcome"]["passed_64"]
    sp_3 = report["fig13_sparsity"]["by_outcome"]["real_failure_3"]
    c17 = report["fig17_checkpoint_latency"]
    comp = report["fig14_16_component_overhead_ms"]
    rec = report["recovery_and_restore"]

    md_lines = [
        "# Crab Telemetry 分析报告（67 条有效 Terminus2 轨迹）",
        "",
        "## 1. 样本口径",
        f"- **有效轨迹数**：`{len(selected)}` 条（覆盖 `{len(unique_tasks)}` 个独立任务）",
        f"  - Fault 恢复通过：`{n_passed}` 条",
        f"  - 确认的真实失败：`{n_real_fail}` 条（`sqlite-with-gcov__uxijX92`、`build-pov-ray__oqNZo8y`、`build-pmars__oUXMKkP`）",
        f"  - 有效恢复率：`{report['scope']['effective_recovery_rate_pct']}%`（`64/67`）",
        f"- **已排除（3 条无效环境/未注入样本）**：`{', '.join(sorted(EXCLUDED_TRIALS))}`",
        "",
        "## 2. Figure 13：Checkpoint 稀疏性",
        "",
        "| 统计范围 | 总评估轮次 | Skip | Filesystem Only | Process Only | Full (FS+Proc) |",
        "|---|---:|---:|---:|---:|---:|",
        f"| 全部轮次（67 条） | {sp_all['total_turns']} | {sp_all['pct']['skip']}% ({sp_all['counts']['skip']}) | {sp_all['pct']['filesystem_only']}% ({sp_all['counts']['filesystem_only']}) | {sp_all['pct']['process_only']}% ({sp_all['counts']['process_only']}) | {sp_all['pct']['full']}% ({sp_all['counts']['full']}) |",
        f"| 剔除 Turn-0 初始基线 | {sp_post['total_turns']} | {sp_post['pct']['skip']}% ({sp_post['counts']['skip']}) | {sp_post['pct']['filesystem_only']}% ({sp_post['counts']['filesystem_only']}) | {sp_post['pct']['process_only']}% ({sp_post['counts']['process_only']}) | {sp_post['pct']['full']}% ({sp_post['counts']['full']}) |",
        f"| 仅 64 条通过轨迹 | {sp_64['total_turns']} | {sp_64['pct']['skip']}% ({sp_64['counts']['skip']}) | {sp_64['pct']['filesystem_only']}% ({sp_64['counts']['filesystem_only']}) | {sp_64['pct']['process_only']}% ({sp_64['counts']['process_only']}) | {sp_64['pct']['full']}% ({sp_64['counts']['full']}) |",
        f"| 仅 3 条 build 失败轨迹 | {sp_3['total_turns']} | {sp_3['pct']['skip']}% ({sp_3['counts']['skip']}) | {sp_3['pct']['filesystem_only']}% ({sp_3['counts']['filesystem_only']}) | {sp_3['pct']['process_only']}% ({sp_3['counts']['process_only']}) | {sp_3['pct']['full']}% ({sp_3['counts']['full']}) |",
        "",
        f"- Checkpoint 执行结果统计（67 条）：`{json.dumps(report['fig13_sparsity']['checkpoint_flow_outcomes'], sort_keys=True)}`",
        f"  - 仅 64 条通过轨迹：`{json.dumps(report['fig13_sparsity']['checkpoint_flow_outcomes_by_outcome']['passed_64'], sort_keys=True)}`",
        f"  - 仅 3 条 build 失败轨迹：`{json.dumps(report['fig13_sparsity']['checkpoint_flow_outcomes_by_outcome']['real_failure_3'], sort_keys=True)}`",
        "",
        "## 3. Figure 17：Checkpoint 延迟分解（仅成功 Checkpoint）",
        "",
        "| 指标 (ms) | Count | Mean | P50 | P75 | P90 | P95 | P99 | Max |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for label, s in [
        ("Overall `checkpoint.total_ms`", c17["overall_total_ms"]),
        ("Filesystem-only `total_ms`", c17["filesystem_only_total_ms"]),
        ("Full (FS+Proc) `total_ms`", c17["full_total_ms"]),
        ("Filesystem worker (`zfs snapshot`)", c17["filesystem_worker_ms"]),
        ("Process worker (`runc/CRIU dump`)", c17["process_worker_ms"]),
        ("Metadata (`artifacts+manifest+retention`)", c17["metadata_ms"]),
    ]:
        md_lines.append(
            f"| {label} | {s['count']} | {s['mean']} | {s['p50']} | {s['p75']} | {s['p90']} | {s['p95']} | {s['p99']} | {s['max']} |"
        )

    md_lines.extend(
        [
            "",
            "### 分位桶分解（对应论文 Fig. 17 右图）",
            "",
            "| 分位桶 | Count | Total Mean (ms) | FS Mean (ms) | Process Mean (ms) | Metadata Mean (ms) | Full 占比 |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for b in c17["quantile_buckets"]:
        md_lines.append(
            f"| {b['bucket']}% | {b['count']} | {b['total_mean_ms']} | {b['filesystem_mean_ms']} | {b['process_mean_ms']} | {b['metadata_mean_ms']} | {b['full_ratio_pct']}% |"
        )

    md_lines.extend(
        [
            "",
            "## 4. Figure 14 / 16 与恢复开销",
            "",
            "| 指标 (ms) | Count | Mean | P50 | P95 | P99 | Max |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for label, s in [
        ("Coordinator forward (`interceptor.request.forward`)", comp["coordinator_forward_ms"]),
        ("Scheduler evaluate (`scheduler.evaluate`)", comp["scheduler_evaluate_ms"]),
        ("Restore total (`restore.total_ms`)", rec["restore_total_ms"]),
        ("Restore filesystem (`restore.filesystem_ms`)", rec["restore_filesystem_ms"]),
        ("Restore process (`restore.process_ms`)", rec["restore_process_ms"]),
        ("End-to-end recovery (`benchmark.end_to_end_recovery_ms`)", rec["benchmark_e2e_recovery_ms"]),
    ]:
        md_lines.append(
            f"| {label} | {s['count']} | {s['mean']} | {s['p50']} | {s['p95']} | {s['p99']} | {s['max']} |"
        )

    ms = rec["mixed_source_restores"]
    md_lines.extend(
        [
            "",
            f"- **混合版本恢复（`C_i = (P_j, F_k), j != k`）**：`{ms['mixed_count']}/{ms['total_restores']}`（`{ms['mixed_pct']}%`），平均/P50 进程-文件间隔轮数：`{ms['source_gap_turns']['mean']}` / `{ms['source_gap_turns']['p50']}` turns。",
            f"- **Checkpoint 体积**：Process dump P50/P95 = `{c17['process_size_mb']['p50']}` / `{c17['process_size_mb']['p95']}` MB；ZFS written P50/P95 = `{c17['fs_written_mb']['p50']}` / `{c17['fs_written_mb']['p95']}` MB。",
        ]
    )
    if plots:
        md_lines.append("")
        md_lines.append("## 5. 生成图表")
        for p in plots:
            md_lines.append(f"- `{p}`")

    md_out = CAMPAIGN_ROOT / "telemetry_analysis_67.md"
    md_out.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    print(md_out.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
