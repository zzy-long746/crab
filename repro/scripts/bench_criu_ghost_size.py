#!/usr/bin/env python3
"""Microbenchmark: impact of unlinked Ghost File size (0..500 MB) on runc/CRIU C/R.

Creates a temporary runc container from local python:3.11-slim, spawns a process
that opens and unlinks a non-sparse file of size S MB, and measures:
  - CRIU checkpoint dump latency (ms)
  - CRIU image directory total size (MB) & ghost-remap size (MB)
  - CRIU restore latency (ms)
"""
from __future__ import annotations

import json
import os
import shutil
import statistics
import subprocess
import time
from pathlib import Path

WORK = Path("/tmp/crab_ghost_bench")
STATE_ROOT = WORK / "runc-state"
BUNDLE = WORK / "bundle"
ROOTFS = BUNDLE / "rootfs"
CRIU_HOME = WORK / "criu_home"
OUT_DIR = Path("/proj/nfv-measurements-PG0/crab/targeted_experiments/ghost_microbench")

SIZES_MB = [0, 1, 10, 50, 200, 500]
TRIALS = 2


def run(cmd: list[str], *, env: dict[str, str] | None = None, check: bool = True, detached: bool = False) -> subprocess.CompletedProcess:
    if detached:
        proc = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise RuntimeError(f"Command failed ({proc.returncode}): {' '.join(cmd)}\nstdout: {getattr(proc, 'stdout', '')}\nstderr: {getattr(proc, 'stderr', '')}")
    return proc


def dir_size_bytes(path: Path) -> int:
    total = 0
    for p in path.rglob("*"):
        if p.is_file() and not p.is_symlink():
            total += p.stat().st_size
    return total


def ghost_size_bytes(path: Path) -> int:
    total = 0
    for p in path.rglob("*ghost*"):
        if p.is_file():
            total += p.stat().st_size
    return total


def prepare_rootfs() -> None:
    if WORK.exists():
        shutil.rmtree(WORK)
    ROOTFS.mkdir(parents=True, exist_ok=True)
    STATE_ROOT.mkdir(parents=True, exist_ok=True)
    (CRIU_HOME / ".criu").mkdir(parents=True, exist_ok=True)
    (CRIU_HOME / ".criu" / "default.conf").write_text("ghost-limit 1073741824\nfile-locks\n", encoding="utf-8")

    # Export python:3.11-slim rootfs without pulling anything
    cid = run(["docker", "create", "python:3.11-slim", "true"]).stdout.strip()
    try:
        p1 = subprocess.Popen(["docker", "export", cid], stdout=subprocess.PIPE)
        p2 = subprocess.Popen(["tar", "-xf", "-", "-C", str(ROOTFS)], stdin=p1.stdout)
        assert p1.stdout is not None
        p1.stdout.close()
        rc2 = p2.wait()
        rc1 = p1.wait()
        if rc1 != 0 or rc2 != 0:
            raise RuntimeError(f"docker export/tar failed: rc1={rc1} rc2={rc2}")
    finally:
        run(["docker", "rm", "-f", cid], check=False)

    # Generate default OCI spec and customize for headless Python holder
    run(["runc", "spec", "--bundle", str(BUNDLE)])


def write_spec(size_mb: int) -> None:
    spec_path = BUNDLE / "config.json"
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    spec["process"]["terminal"] = False
    spec["root"]["readonly"] = False
    # Python script that creates a non-sparse file of size_mb, unlinks it while open, touches /tmp/ready, and sleeps
    script = f"""
import os, time
size_mb = {size_mb}
f = None
if size_mb > 0:
    p = '/tmp/ghost_payload.bin'
    f = open(p, 'w+b')
    chunk = b'A' * (1024 * 1024)
    for _ in range(size_mb):
        f.write(chunk)
    f.flush()
    os.fsync(f.fileno())
    os.unlink(p)
with open('/tmp/ready', 'w') as rf:
    rf.write('ok\\n')
while True:
    time.sleep(10)
""".strip()
    spec["process"]["args"] = ["python3", "-c", script]
    spec["process"]["cwd"] = "/"
    spec_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")


def cleanup_container(cid: str) -> None:
    run(["runc", "--root", str(STATE_ROOT), "delete", "-f", cid], check=False)


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    prepare_rootfs()
    criu_env = dict(os.environ)
    criu_env["HOME"] = str(CRIU_HOME)

    results = []
    try:
        for size_mb in SIZES_MB:
            dump_ms_list = []
            restore_ms_list = []
            img_mb_list = []
            ghost_mb_list = []

            for trial in range(1, TRIALS + 1):
                cid = f"ghost-bench-{size_mb}m-t{trial}"
                cleanup_container(cid)
                ready_host = ROOTFS / "tmp" / "ready"
                if ready_host.exists():
                    ready_host.unlink()
                write_spec(size_mb)

                img_dir = WORK / f"img_{size_mb}_{trial}"
                work_dir = WORK / f"work_{size_mb}_{trial}"
                if img_dir.exists():
                    shutil.rmtree(img_dir)
                if work_dir.exists():
                    shutil.rmtree(work_dir)
                img_dir.mkdir(parents=True)
                work_dir.mkdir(parents=True)

                run(["runc", "--root", str(STATE_ROOT), "run", "-d", "--bundle", str(BUNDLE), cid], detached=True)
                deadline = time.monotonic() + 60.0
                while not ready_host.exists():
                    if time.monotonic() > deadline:
                        raise RuntimeError(f"Timed out waiting for ready file for {cid}")
                    time.sleep(0.05)

                t0 = time.perf_counter()
                run(
                    [
                        "runc",
                        "--root",
                        str(STATE_ROOT),
                        "checkpoint",
                        "--image-path",
                        str(img_dir),
                        "--work-path",
                        str(work_dir),
                        "--shell-job",
                        cid,
                    ],
                    env=criu_env,
                )
                dump_ms = (time.perf_counter() - t0) * 1000.0
                img_mb = dir_size_bytes(img_dir) / (1024 * 1024)
                ghost_mb = ghost_size_bytes(img_dir) / (1024 * 1024)

                # Restore
                t1 = time.perf_counter()
                run(
                    [
                        "runc",
                        "--root",
                        str(STATE_ROOT),
                        "restore",
                        "-d",
                        "--bundle",
                        str(BUNDLE),
                        "--image-path",
                        str(img_dir),
                        "--work-path",
                        str(work_dir),
                        "--shell-job",
                        cid,
                    ],
                    env=criu_env,
                    detached=True,
                )
                restore_ms = (time.perf_counter() - t1) * 1000.0

                cleanup_container(cid)
                shutil.rmtree(img_dir, ignore_errors=True)
                shutil.rmtree(work_dir, ignore_errors=True)

                dump_ms_list.append(dump_ms)
                restore_ms_list.append(restore_ms)
                img_mb_list.append(img_mb)
                ghost_mb_list.append(ghost_mb)
                print(
                    f"size={size_mb:3d} MB trial={trial}: dump={dump_ms:7.1f} ms | "
                    f"restore={restore_ms:7.1f} ms | img={img_mb:6.2f} MB | ghost={ghost_mb:6.2f} MB",
                    flush=True,
                )

            results.append(
                {
                    "ghost_size_mb": size_mb,
                    "dump_ms_mean": round(statistics.fmean(dump_ms_list), 2),
                    "restore_ms_mean": round(statistics.fmean(restore_ms_list), 2),
                    "total_image_mb": round(statistics.fmean(img_mb_list), 2),
                    "ghost_img_mb": round(statistics.fmean(ghost_mb_list), 2),
                    "trials": [
                        {
                            "dump_ms": round(d, 2),
                            "restore_ms": round(r, 2),
                            "img_mb": round(im, 2),
                            "ghost_mb": round(gm, 2),
                        }
                        for d, r, im, gm in zip(dump_ms_list, restore_ms_list, img_mb_list, ghost_mb_list)
                    ],
                }
            )
    finally:
        if WORK.exists():
            shutil.rmtree(WORK, ignore_errors=True)

    out_json = OUT_DIR / "ghost_size_microbench.json"
    out_json.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print("\n=== SUMMARY ===")
    print("| Ghost File (MB) | Dump Latency (ms) | Restore Latency (ms) | Total CRIU Image (MB) | Ghost File Image (MB) |")
    print("|---:|---:|---:|---:|---:|")
    for r in results:
        print(
            f"| {r['ghost_size_mb']} | {r['dump_ms_mean']:.1f} | {r['restore_ms_mean']:.1f} | "
            f"{r['total_image_mb']:.2f} | {r['ghost_img_mb']:.2f} |"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
