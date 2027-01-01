"""Measure four native CLIs in separate processes, from each project's own root."""

import argparse
import collections
import json
import os
import re
import signal
import statistics
import subprocess
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parent
TOOLS = BASE.parent.parent
BIN = {
    "tsc": TOOLS / "node_modules/@typescript/typescript-linux-x64/lib/tsc",
    "tsrs": TOOLS / "node_modules/@tsrs/linux-x64-gnu/tsrs",
    "tsc-rs": TOOLS / "node_modules/@tsc-rs/linux-x64/lib/tsc",
    "tsbl": TOOLS / "tsbl",
}
MEASURE = BASE.parent / "measure"
ITEMS = json.loads((BASE / "repos.json").read_text())


def measure(tool, root, config, incremental, headers=None, *, timeout=180):
    cmd = [str(MEASURE), str(BIN[tool]), "--noEmit", "-p", config, "--pretty", "false"]
    if incremental and tool != "tsbl":
        info = BASE / ".bench.tsbuildinfo"
        info.unlink(missing_ok=True)
        cmd.extend(["--tsBuildInfoFile", str(info)])
    with tempfile.TemporaryFile() as output:
        with subprocess.Popen(
            cmd, cwd=root, stdout=output, stderr=subprocess.PIPE, start_new_session=True
        ) as child:
            try:
                _, metrics = child.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()
                return {"failure": f"{timeout} second timeout", "exit": 124, "errors": 0}
        wall, cpu, rss = metrics.split()
        output.seek(0)
        data = output.read()
    lines = [line for line in data.splitlines() if re.search(rb"error TS\d+:", line)]
    if headers is not None:
        headers.update(lines)
    sample = {
        "wall_ms": float(wall),
        "cpu_ms": float(cpu),
        "rss_kib": int(rss),
        "exit": child.returncode,
        "errors": len(lines),
    }
    if headers is not None:
        (BASE / (root.name + "." + tool + ".log")).write_bytes(data[:50000])
    if any(re.search(rb"error TS(1800[23]|5058|5083|5023):", line) for line in lines):
        sample["failure"] = "project could not be loaded"
    if child.returncode not in (0, 1, 2) or (child.returncode and not lines):
        sample["failure"] = (
            "signal " + str(child.returncode - 128)
            if child.returncode >= 128
            else (data[:150].decode(errors="replace") or "invalid exit")
        )
    return sample


def run(item, preflight, *, timeout=180):
    # A prepared fork links inputs to its installed workspaces. Compilers
    # list absolute paths under the physical working directory.
    root = (BASE / "inputs" / item["name"].split("/")[-1]).resolve()
    config = item["config"]
    assert (
        subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=root, text=True
        ).strip()
        == item["sha"]
    )
    options = json.loads(
        subprocess.check_output([BIN["tsc"], "-p", config, "--showConfig"], cwd=root)
    )["compilerOptions"]
    incremental = options.get("incremental", options.get("composite", False))
    cmd = [BIN["tsc"], "-p", config, "--noEmit", "--pretty", "false", "--listFilesOnly"]
    listing = subprocess.run(
        cmd, cwd=root, capture_output=True, timeout=100, check=True
    )
    files = [
        Path(n)
        for n in listing.stdout.decode().splitlines()
        if n.startswith("/") and Path(n).is_file()
    ]
    own = [p for p in files if "node_modules" not in p.parts and p.is_relative_to(root)]
    assert own, (item, listing.stdout[:200])
    # Resolve symlinks before comparing project inputs in pnpm workspaces.
    # Record missing and extra files separately so identical counts aren't enough.
    reference = {p.resolve() for p in own}
    coverage = {}
    for tool, exe in BIN.items():
        probe = subprocess.run(
            [exe, "-p", config, "--noEmit", "--pretty", "false", "--listFilesOnly"],
            cwd=root,
            capture_output=True,
            check=False,
            timeout=180,
        )
        paths = [
            Path(line)
            for line in probe.stdout.decode(errors="replace").splitlines()
            if line.startswith("/") and Path(line).is_file()
        ]
        actual = {
            p.resolve()
            for p in paths
            if "node_modules" not in p.parts and p.is_relative_to(root)
        }
        if not actual or probe.returncode != 0:
            coverage[tool] = {"unavailable": True, "exit": probe.returncode}
        else:
            coverage[tool] = {
                "project": len(actual),
                "shared": len(reference & actual),
                "missing": len(reference - actual),
                "extra": len(actual - reference),
                "total": len(paths),
            }
            diff = ["- " + os.path.relpath(f, root) for f in sorted(reference - actual)]
            diff.extend(
                "+ " + os.path.relpath(f, root) for f in sorted(actual - reference)
            )
            (BASE / (root.name + "." + tool + ".files.log")).write_text("\n".join(diff))
    diagnostics = {key: collections.Counter() for key in BIN}
    warm = {}
    for key in BIN:
        warm[key] = measure(key, root, config, incremental, diagnostics[key], timeout=timeout)
        print(root.name, key, warm[key], flush=True)
    shared = {
        key: sum((counter & diagnostics["tsc"]).values())
        for key, counter in diagnostics.items()
    }
    row = dict(
        **item,
        coverage=coverage,
        files=len(own),
        program_files=len(files),
        bytes=sum(p.stat().st_size for p in own),
        preflight=warm,
        shared_error_headers=shared,
    )
    if preflight:
        return row
    runs = {key: [] for key in BIN}
    keys = list(BIN)
    orders = [[keys[(i + j) % 4] for j in (0, 1, 3, 2)] for i in range(4)]
    for order in orders:
        for key in order:
            if "failure" in warm[key]:
                continue
            verified = collections.Counter()
            result = measure(key, root, config, incremental, verified, timeout=timeout)
            if (
                verified != diagnostics[key]
                or "failure" in result
                or result["exit"] != warm[key]["exit"]
                or result["errors"] != warm[key]["errors"]
            ):
                raise RuntimeError((root.name, key, warm[key], result))
            runs[key].append(result)
    row["runs"] = runs
    row["medians"] = {
        k: {m: statistics.median(s[m] for s in samples) for m in samples[0]}
        for k, samples in runs.items()
        if samples
    }
    return row


def retry_timeouts(rows, timeout):
    """Keep the original order and replace whole projects, never individual samples."""
    if len(rows) != len(ITEMS) or any(
        any(row.get(k) != v for k, v in pin.items()) or "runs" not in row
        for row, pin in zip(rows, ITEMS)
    ):
        raise ValueError("expected a full run with the pinned projects in order")
    for row, pin in zip(rows, ITEMS):
        if any("timeout" in sample.get("failure", "") for sample in row["preflight"].values()):
            if timeout <= row["timeout_seconds"]:
                raise ValueError(f"increase the timeout for {pin['name']}")
            row = run(pin, False, timeout=timeout)
            row["timeout_seconds"] = timeout
        yield row


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--timeout", type=int, default=180, help="seconds per measured process")
    parser.add_argument("--output", type=Path, help="write this run separately from the published results")
    parser.add_argument("--retry-from", type=Path, help="repeat timed-out projects from a complete run")
    parser.add_argument("projects", nargs="*", metavar="PROJECT")
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    unknown = set(args.projects) - {item["name"].split("/")[-1] for item in ITEMS}
    if unknown:
        parser.error(f"unknown projects: {sorted(unknown)}")
    output = args.output or BASE / ("preflight.json" if args.preflight else "results.json")
    if args.retry_from:
        if args.preflight or args.projects or args.retry_from.resolve() == output.resolve():
            parser.error("--retry-from needs a separate output and no project or preflight filters")
        retries = list(retry_timeouts(json.loads(args.retry_from.read_text()), args.timeout))
        output.write_text(json.dumps(retries, indent=2) + "\n")
        raise SystemExit
    results = []
    for item in ITEMS:
        if args.projects and item["name"].split("/")[-1] not in args.projects:
            continue
        row = run(item, args.preflight, timeout=args.timeout)
        row["timeout_seconds"] = args.timeout
        results.append(row)
        output.write_text(json.dumps(results, indent=2) + "\n")
