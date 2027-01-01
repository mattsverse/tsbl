"""Run a committed TSBL revision on a fresh machine restored from a private Boat snapshot."""

import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import tempfile

from pins import CORRECTNESS, PROJECTS, TIMED

ROOT = Path(__file__).resolve().parents[2]


def boat(*args, capture=False):
    return subprocess.run(["boat", *args], check=True, text=True, stdout=subprocess.PIPE if capture else None).stdout


@contextlib.contextmanager
def stream(*args):
    with subprocess.Popen(["boat", *args], stdout=subprocess.PIPE, text=True) as child:
        try:
            yield child
        except BaseException:
            # The remote job can outlive an interrupted CLI. Release the pipe
            # immediately so the sandbox cleanup below can cancel the job.
            if child.poll() is None:
                child.terminate()
            raise


@contextlib.contextmanager
def sandbox(snapshot, ttl, output, *, prepared=None):
    machine = None
    try:
        # A restore may print several progress frames before becoming ready.
        source = ("fork", prepared, "--type", "default", "--wait") if prepared else ("new", "--from", snapshot)
        with stream(*source, "--no-env", "--no-snapshots", "--ttl", str(ttl), "--json") as child:
            for line in child.stdout:
                event = json.loads(line)
                restored = event.get("id") or (event.get("sandbox") or {}).get("id")
                if machine is None and restored:
                    if restored == prepared:
                        raise RuntimeError("The Boat fork did not return a new sandbox ID")
                    machine = restored
                    print(f"Using {machine}, results in {output}", flush=True)
                    (output / "sandbox.txt").write_text(machine + "\n")
            if child.wait() or not machine:
                raise RuntimeError("Could not restore the Boat sandbox")
        yield machine
    finally:
        # Delete before printing anything. A closed output pipe must not keep
        # a paid instance alive. Only the newly allocated ID is disposable.
        if machine:
            try:
                boat("delete", machine, "--yes", "--json", capture=True)
            except subprocess.CalledProcessError:
                # With --no-snapshots, stopping also discards the machine.
                boat("stop", machine, "--json", capture=True)
            with contextlib.suppress(BrokenPipeError):
                print(f"Deleted {machine}", flush=True)


def suite(mode):
    if mode in ("consumers", "exports", "declarations", "emit", "checked-emit"):
        return CORRECTNESS
    return {"bench": TIMED, "compare": PROJECTS}[mode]


def job(mode, projects, timeout, digest, *, prepared=False):
    prepare = f"""set -eu
echo '{digest}  source.tar.gz' | sha256sum -c -
export PATH="$HOME/.local/bin:$PATH"
export BLOOD_TOOLCHAIN=local
# Keep the staged compiler sources available across the separate Blood
# invocations on forks with an existing build cache.
export BLOOD_CACHE_MAX_GB=32
./verify-blood.sh
mkdir compiler
tar -C compiler -xzf source.tar.gz
cd compiler
mkdir .cache
ln -s "$HOME/reference/upstream" .cache/upstream
ln -s "$HOME/project" .cache/reference
blood --version
printf 'Node '
node --version
grep '^PRETTY_NAME=' /etc/os-release
uname -a
grep -m1 '^model name' /proc/cpuinfo || true
printf 'Available CPUs '
nproc
head -2 /proc/meminfo
printf 'Stack limit in KiB '
ulimit -s
blood load --stage-only . --json
"""
    if mode == "check":
        return prepare + "blood check --json\nbash scripts/check.sh\n"
    args = shlex.join(projects or suite(mode))
    # Build directly from the staged sources. On prepared forks Blood 0.0.28
    # can report "source is corrupt" when a separate check runs in between.
    # Both steps must succeed before installing dependencies or taking samples.
    prepare += """blood build --json --release -o .cache/tsbl
sha256sum .cache/tsbl
blood check --json
"""
    if mode in ("consumers", "exports"):
        return prepare + f"""cd bench/projects
npm ci --prefix consumers --ignore-scripts --no-audit --no-fund
python3 -u compare.py --{mode} --timeout {timeout} --output "$HOME/result.json" {args}
"""
    prepare += """\
ln -s .cache/tsbl tsbl
ln -s "$HOME/project/node_modules" node_modules
cc -O2 -Wall -o bench/measure bench/measure.c
cd bench/projects
"""
    if prepared:
        prepare += 'ln -s "$HOME/project/bench/projects/inputs" inputs\n'
    prepare += f"python3 setup.py {'--reuse ' if prepared else ''}{args}\npython3 configure.py {args}\n"
    script = {
        "compare": "compare.py",
        "declarations": "compare.py --project-declarations",
        "emit": "compare.py --project-emit",
        "checked-emit": "compare.py --project-checked-emit",
        "bench": "run.py",
    }[mode]
    return prepare + f'python3 -u {script} --timeout {timeout} --output "$HOME/result.json" {args}\n'


def run(args, output):
    revision = subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", args.ref + "^{commit}"], cwd=ROOT, text=True
    ).strip()
    (output / "revision.txt").write_text(revision + "\n")
    source = output / "source.tar.gz"
    subprocess.run(
        ["git", "archive", "-o", str(source), revision, "package.blood", "src", "tests", "scripts",
         "bench/measure.c", "bench/projects/*.py", "bench/projects/*.json",
         *(["bench/projects/consumers"] if args.mode in ("consumers", "exports") else [])],
        cwd=ROOT, check=True
    )
    script = output / "run.sh"
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    script.write_text(job(args.mode, args.projects, args.timeout, digest, prepared=bool(args.prepared_sandbox)))
    with sandbox(args.snapshot, args.ttl, output, prepared=args.prepared_sandbox) as machine:
        for path in (source, script):
            boat("scp", str(path), f"{machine}:/home/user/{path.name}")
        status = None
        # Preserve the log and the exit code, including a failed comparison.
        with (output / "run.log").open("w", buffering=1) as log, stream(
            "exec", "--timeout", "0", "--json", machine, "bash run.sh"
        ) as child:
            for line in child.stdout:
                event = json.loads(line)
                data = event.get("data", "") + event.get("stdout", "") + event.get("stderr", "")
                log.write(data)
                print(data, end="", flush=True)
                if event.get("exitCode") is not None:
                    status = event["exitCode"]
            if (child.wait() and status == 0) or status is None:
                raise RuntimeError("Boat connection ended without a reliable exit status")
        if args.mode != "check":
            result = output / "result.json"
            try:
                boat("scp", f"{machine}:/home/user/result.json", str(result))
            except subprocess.CalledProcessError:
                if status == 0:
                    raise
                print("No project results retrieved. See run.log for the failure.", file=sys.stderr)
            else:
                rows = json.loads(result.read_text())
                seen = {row["name"].split("/")[-1] for row in rows} if args.mode == "bench" else set(rows)
                expected = args.projects or suite(args.mode)
                if not seen or (status == 0 and seen != set(expected)):
                    raise RuntimeError("Boat returned incomplete project results")
        return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--snapshot", default=os.environ.get("TSBL_BOAT_SNAPSHOT"), help="private toolchain snapshot")
    source.add_argument("--prepared-sandbox", help="fork an installed project sandbox and verify its checkouts")
    parser.add_argument("--ref", default="HEAD", help="committed source to test (default HEAD)")
    parser.add_argument("--ttl", type=int, default=18000, help="sandbox lifetime limit in seconds")
    parser.add_argument("--timeout", type=int, default=1200, help="per project process, in seconds")
    parser.add_argument("mode", choices=["check", "compare", "bench", "consumers", "exports", "declarations", "emit", "checked-emit"])
    parser.add_argument("projects", nargs="*", help="project slugs, default all projects in the selected suite")
    args = parser.parse_args()
    if not args.snapshot and not args.prepared_sandbox:
        parser.error("set TSBL_BOAT_SNAPSHOT, pass --snapshot, or pass --prepared-sandbox")
    if args.prepared_sandbox and args.mode not in ("bench", "compare", "declarations", "emit", "checked-emit"):
        parser.error("--prepared-sandbox is for the bench, compare, declarations, emit and checked-emit suites")
    if args.ttl <= 0 or args.timeout <= 0:
        parser.error("time limits must be positive")
    if args.mode == "check" and args.projects:
        parser.error("check runs the entire release suite and takes no project names")
    available = {} if args.mode == "check" else suite(args.mode)
    unknown = set(args.projects) - available.keys()
    if unknown:
        parser.error(f"unknown projects for {args.mode}: {sorted(unknown)}")
    cache = ROOT / ".cache"
    cache.mkdir(exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix=f"boat-{args.mode}-", dir=cache))
    return run(args, output)


if __name__ == "__main__":
    def interrupt(signum, frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)
    sys.exit(main())
