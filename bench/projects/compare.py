"""Compare complete diagnostics and first-party inputs on the pinned projects."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import subprocess
import tempfile

BASE = Path(__file__).resolve().parent
CACHE = BASE.parents[1] / ".cache"
ITEMS = json.loads((BASE / "repos.json").read_text())
HEADER = re.compile(r"^(?:.+\(\d+,\d+\): )?error TS(\d+):")
LOAD_ERRORS = {"18002", "18003", "5023", "5042", "5058", "5083"}


def diagnostics(text, status):
    """Preserve duplicate diagnostics, including all lines of the explanation."""
    result = []
    for line in text.splitlines():
        header = HEADER.match(line)
        if header:
            if header.group(1) in LOAD_ERRORS:
                raise ValueError(f"project could not be loaded: {line}")
            result.append(line)
        elif result and line.startswith((" ", "\t")):
            result[-1] += "\n" + line
        elif line:
            raise ValueError(f"unexpected compiler output: {line[:240]}")
    if status != (2 if result else 0):
        raise ValueError(f"exit {status} with {len(result)} diagnostics")
    return Counter(result)


def difference(expected, actual):
    def headers(items):
        counts = Counter()
        for message, count in items.items():
            counts[message.partition("\n")[0]] += count
        return counts

    return {
        "expected": sum(expected.values()),
        "reported": sum(actual.values()),
        "matching_headers": sum((headers(expected) & headers(actual)).values()),
        "matching_diagnostics": sum((expected & actual).values()),
        "missing": sorted((expected - actual).elements()),
        "extra": sorted((actual - expected).elements()),
    }


def invoke(command, root, timeout, *, checked=True):
    try:
        proc = subprocess.run(
            command, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"{command[0]} timed out after {timeout}s") from exc
    if proc.returncode < 0 or checked and proc.returncode:
        raise ValueError(f"{command[0]} exited {proc.returncode}: {proc.stdout[:240]}")
    return proc


def project_files(command, root, timeout):
    output = invoke([*command, "--listFilesOnly"], root, timeout).stdout
    paths = set()
    for line in output.splitlines():
        path = Path(line)
        if not path.is_absolute() or not path.is_file():
            raise ValueError(f"invalid --listFilesOnly entry: {line[:240]}")
        if path.is_relative_to(root) and "node_modules" not in path.relative_to(root).parts:
            paths.add(str(path.resolve().relative_to(root)))
    if not paths:
        raise ValueError("no first-party files listed")
    return paths


def compare(item, args):
    slug = item["name"].split("/")[-1]
    root = next((base / slug for base in args.inputs if (base / slug).is_dir()), None)
    if root is None:
        raise ValueError(f"no checkout for {slug}")
    root = root.resolve()
    rev = invoke(["git", "rev-parse", "HEAD"], root, args.timeout).stdout.strip()
    if rev != item["sha"]:
        raise ValueError(f"expected revision {item['sha']}, found {rev}")
    config = ["-p", item["config"]]
    shown = invoke([args.tsc, *config, "--showConfig"], root, args.timeout)
    options = json.loads(shown.stdout)["compilerOptions"]
    tsc = [args.tsc, "--noEmit", *config, "--pretty", "false"]
    tsbl = [args.tsbl, "--noEmit", *config]
    reference_files = project_files(tsc, root, args.timeout)
    actual_files = project_files(tsbl, root, args.timeout)
    with tempfile.TemporaryDirectory() as tmp:
        if options.get("incremental", options.get("composite", False)):
            tsc += ["--tsBuildInfoFile", Path(tmp) / "check.tsbuildinfo"]
        expected = invoke(tsc, root, args.timeout, checked=False)
        actual = invoke(tsbl, root, args.timeout, checked=False)
    result = difference(
        diagnostics(expected.stdout, expected.returncode),
        diagnostics(actual.stdout, actual.returncode),
    )
    result["project_files"] = len(reference_files)
    result["missing_files"] = sorted(reference_files - actual_files)
    result["extra_files"] = sorted(actual_files - reference_files)
    result["passed"] = not (result["missing"] or result["extra"] or reference_files != actual_files)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, action="append", help="prepared checkout directory, repeatable")
    parser.add_argument("--tsc", type=Path, default=CACHE / "reference/node_modules/.bin/tsc")
    parser.add_argument("--tsbl", type=Path, default=CACHE / "tsbl")
    parser.add_argument("--timeout", type=int, default=1200, help="seconds per process")
    parser.add_argument("--output", type=Path, help="write all missing and extra diagnostics as JSON")
    parser.add_argument("projects", nargs="*", help="project slugs, e.g. date-fns vitest")
    args = parser.parse_args()
    args.tsc = args.tsc.absolute()
    args.tsbl = args.tsbl.absolute()
    args.inputs = args.inputs or [BASE / "inputs"]
    projects = {item["name"].split("/")[-1]: item for item in ITEMS}
    if set(args.projects) - set(projects):
        parser.error("available projects: " + ", ".join(projects))
    if args.timeout <= 0:
        parser.error("timeout must be positive")
    results = {}
    for slug in args.projects or projects:
        item = projects[slug]
        try:
            row = compare(item, args)
        except (OSError, ValueError, KeyError) as exc:
            row = {"passed": False, "failure": str(exc)}
            print(f"FAIL {slug}  {exc}", flush=True)
        else:
            status = "PASS" if row["passed"] else "FAIL"
            print(
                f"{status} {slug}  {row['matching_diagnostics']}/{row['expected']} complete, "
                f"{row['matching_headers']} headers, {len(row['extra'])} extra, "
                f"{len(row['missing_files'])} missing files, {len(row['extra_files'])} extra files",
                flush=True,
            )
        results[slug] = {"project": item["name"], "sha": item["sha"], "config": item["config"], **row}
        if args.output:
            args.output.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n")
    return 0 if all(row["passed"] for row in results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
