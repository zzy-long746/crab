#!/usr/bin/env python3
"""Run the remaining Terminus replay+fault batches overnight.

Each batch is executed by run_terminus_batch.py, which writes:
  - replay.csv / fault_normal.csv / fault_short.csv
  - summary.json (replay failures, actual fault injections, skipped rows)
  - logs and telemetry

This driver:
  - runs batches sequentially;
  - copies every batch's output directory into /proj/.../campaign/records/;
  - writes /proj/.../campaign/campaign_summary.json after each batch;
  - stops if free disk is too low or the runner crashes before writing summary;
  - cleans only that batch's crab-termnius-* images when a batch fails, so the
    next batch has disk headroom (never touches other users' images).
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / "repro" / "scripts" / "run_terminus_batch.py"
BATCH_ROOT = Path("/proj/nfv-measurements-PG0/crab/batches")
OUT = Path("/proj/nfv-measurements-PG0/crab/campaign")
DATASETS = ROOT / "results" / "datasets"
DOCKER_PREFIX = "crab-termnius-"


def log(msg: str) -> None:
    line = f"[{datetime.now(timezone.utc).isoformat()}] {msg}"
    print(line, flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "campaign.log").open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def free_gb() -> float:
    return shutil.disk_usage("/").free / 1e9


def zpool_free_gb() -> float | None:
    proc = subprocess.run(
        ["sudo", "zpool", "list", "-Hp", "-o", "free", "crab"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return None
    try:
        return int(proc.stdout.strip()) / 1e9
    except ValueError:
        return None


def batch_tasks(batch: str) -> list[str]:
    path = DATASETS / f"terminus_replay_batch{batch}.jsonl"
    if not path.is_file():
        return []
    tasks: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            tasks.add(str(json.loads(line)["task_id"]))
    return sorted(tasks)


def clean_batch_images(batch: str) -> dict[str, object]:
    removed: list[str] = []
    errors: list[dict[str, str]] = []
    for task in batch_tasks(batch):
        image = DOCKER_PREFIX + task
        proc = subprocess.run(
            ["sudo", "docker", "image", "rm", "-f", image],
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0:
            removed.append(image)
        else:
            errors.append({"image": image, "error": (proc.stderr or proc.stdout).strip()[:200]})
    return {"removed": removed, "errors": errors}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--batches", default="02,03,04,05,06,07")
    parser.add_argument("--min-free-gb", type=float, default=8.0)
    parser.add_argument("--min-zpool-free-gb", type=float, default=2.0)
    args = parser.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "records").mkdir(parents=True, exist_ok=True)
    batches = [f"{int(x):02d}" for x in args.batches.split(",") if x.strip()]
    campaign: dict[str, object] = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "batches_requested": batches,
        "batches": [],
        "status": "running",
    }
    def write_summary() -> None:
        (OUT / "campaign_summary.json").write_text(
            json.dumps(campaign, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )

    write_summary()
    log(f"campaign start batches={batches} free_gb={free_gb():.1f}")

    for batch in batches:
        if free_gb() < args.min_free_gb:
            campaign["status"] = "stopped_low_disk"
            campaign["stop_reason"] = f"free_gb={free_gb():.1f} < {args.min_free_gb}"
            write_summary()
            log(campaign["stop_reason"])
            return 1
        zf = zpool_free_gb()
        if zf is not None and zf < args.min_zpool_free_gb:
            campaign["status"] = "stopped_low_zpool"
            campaign["stop_reason"] = f"zpool_free_gb={zf:.1f} < {args.min_zpool_free_gb}"
            write_summary()
            log(campaign["stop_reason"])
            return 1

        batch_dir = BATCH_ROOT / f"batch{batch}"
        batch_dir.mkdir(parents=True, exist_ok=True)
        driver_log = batch_dir / "campaign_driver.log"
        started = datetime.now(timezone.utc)
        free_before = free_gb()
        log(f"batch {batch} start free_gb={free_before:.1f}")
        with driver_log.open("w", encoding="utf-8") as fh:
            proc = subprocess.run(
                [sys.executable, str(RUNNER), "--batch", batch],
                cwd=str(ROOT),
                stdout=fh,
                stderr=subprocess.STDOUT,
            )
        finished = datetime.now(timezone.utc)
        summary_path = batch_dir / "summary.json"
        record: dict[str, object] = {
            "batch": batch,
            "exit": proc.returncode,
            "started_at": started.isoformat(),
            "finished_at": finished.isoformat(),
            "duration_s": round((finished - started).total_seconds(), 1),
            "free_gb_before": round(free_before, 2),
            "free_gb_after": round(free_gb(), 2),
            "driver_log": str(driver_log),
            "summary_path": str(summary_path),
        }
        if not summary_path.is_file():
            # Runner crashed before writing any summary; don't fan out the same
            # failure into every remaining batch.
            campaign["batches"].append(record)
            campaign["status"] = "stopped_runner_error"
            campaign["stop_reason"] = f"batch {batch} produced no summary.json"
            write_summary()
            log(campaign["stop_reason"])
            return 1

        try:
            record["summary"] = json.loads(summary_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            record["summary_error"] = str(exc)
        if proc.returncode != 0:
            record["cleanup_on_failure"] = clean_batch_images(batch)
            log(f"batch {batch} failed exit={proc.returncode}; cleaned images")

        rec_dir = OUT / "records" / f"batch{batch}"
        if rec_dir.exists():
            shutil.rmtree(rec_dir)
        shutil.copytree(batch_dir, rec_dir, dirs_exist_ok=True)
        campaign["batches"].append(record)
        write_summary()
        log(
            f"batch {batch} end exit={proc.returncode} duration_s={record['duration_s']} "
            f"free_gb_after={record['free_gb_after']} records={rec_dir}"
        )
        if record["free_gb_after"] < args.min_free_gb:
            campaign["status"] = "stopped_low_disk"
            campaign["stop_reason"] = f"free_gb={record['free_gb_after']} < {args.min_free_gb}"
            write_summary()
            log(campaign["stop_reason"])
            return 1

    campaign["status"] = "completed"
    campaign["finished_at"] = datetime.now(timezone.utc).isoformat()
    write_summary()
    log(f"campaign completed batches={len(campaign['batches'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())