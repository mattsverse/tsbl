"""Compare diagnostics, first-party inputs and compiler output."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

from pins import CORRECTNESS, PROJECTS

BASE = Path(__file__).resolve().parent
CACHE = BASE.parents[1] / ".cache"
HEADER = re.compile(r"^(?:.+\(\d+,\d+\): )?error TS(\d+):")
LOAD_ERRORS = {"18002", "18003", "5023", "5042", "5058", "5083", "5108"}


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


def type_tests(root, pattern, reference_files):
    """A config that silently drops a package's type tests cannot pass."""
    tests = {str(path.relative_to(root)) for path in root.glob(pattern) if path.is_file()}
    if not tests:
        raise ValueError(f"no type tests found for {pattern}")
    missing = tests - reference_files
    if missing:
        raise ValueError(f"reference project excludes {len(missing)} type tests, including {min(missing)}")
    return tests


def check_markers(source, expected):
    """Make sure tsc accepted the valid examples and rejected every marked line."""
    marked = Counter()
    for line, text in enumerate(source.read_text().splitlines(), 1):
        if match := re.search(r"// TS(\d+)$", text):
            marked[line, match[1]] += 1
    reported = Counter()
    for message, count in expected.items():
        match = re.match(rf"{re.escape(source.name)}\((\d+),\d+\): error TS(\d+):", message)
        if not match:
            raise ValueError(f"unexpected reference diagnostic: {message[:200]}")
        reported[int(match[1]), match[2]] += count
    if not marked or marked != reported:
        raise ValueError(f"reference diagnostics changed for {source.name}: expected {marked}, found {reported}")


def declaration(binary, root, config, timeout):
    """Emit one valid consumer in isolation and keep the original bytes."""
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder)
        flags = [*config, "--pretty", "false", "--declaration", "--emitDeclarationOnly", "--outDir", out]
        proc = invoke([binary, *flags], root, timeout)
        if proc.stdout.strip():
            raise ValueError(f"{binary} reported unexpected output: {proc.stdout[:240]}")
        expected = out / Path(config[-1]).with_suffix(".d.ts").name
        files = [p for p in out.rglob("*") if p.is_file()]
        if files != [expected]:
            names = sorted(str(p.relative_to(out)) for p in files)
            raise ValueError(f"{binary} should emit just {expected.name}, found {names}")
        text = expected.read_bytes()
        if not text.strip():
            raise ValueError(f"{binary} emitted an empty {expected.name}")
        return text


def check_exports(root, config, args):
    reference = declaration(args.tsc, root, config, args.timeout)
    actual = declaration(args.tsbl, root, config, args.timeout)
    return compare_bytes(reference, actual)


def compare_bytes(reference, actual):
    result = {
        "passed": reference == actual,
        "reference_bytes": len(reference), "actual_bytes": len(actual),
        "reference_sha256": hashlib.sha256(reference).hexdigest(),
        "actual_sha256": hashlib.sha256(actual).hexdigest(),
    }
    if reference != actual:
        end = min(len(reference), len(actual))
        offset = next((i for i in range(end) if reference[i] != actual[i]), end)
        result["first_difference"] = {
            "offset": offset, "line": reference.count(b"\n", 0, offset) + 1,
            "reference": reference[offset:offset + 120].decode(errors="replace"),
            "actual": actual[offset:offset + 120].decode(errors="replace"),
        }
    return result


def output_kind(name):
    base = name.removesuffix(".map")
    if base.endswith((".d.ts", ".d.cts", ".d.mts")):
        return "declarations" if name == base else "declaration_maps"
    if base.endswith((".js", ".cjs", ".mjs", ".jsx")):
        return "javascript" if name == base else "javascript_maps"
    if name.endswith(".json"):
        return "json"
    return None


def emit_tree(binary, root, config, source_root, timeout, *, incremental, full=False, rewrite=False, check_types=False):
    """Collect outputs and diagnostics from the same invocation in a fresh directory."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out"
        flags = [*config, "--pretty", "false", "--noCheck", "false" if check_types else "true",
                 "--noEmit", "false", "--declaration",
                 "--rootDir", source_root, "--outDir", out]
        if full:
            flags += ["--emitDeclarationOnly", "false", "--sourceMap", "--declarationMap"]
            if rewrite:
                flags.append("--rewriteRelativeImportExtensions")
        else:
            flags.append("--emitDeclarationOnly")
        if incremental:
            flags += ["--tsBuildInfoFile", Path(tmp) / "project.tsbuildinfo"]
        proc = invoke([binary, *flags], root, timeout, checked=not check_types)
        messages = diagnostics(proc.stdout, proc.returncode) if check_types else None
        if not check_types and proc.stdout.strip():
            raise ValueError(f"{binary} reported unexpected output: {proc.stdout[:240]}")
        if out.is_symlink():
            raise ValueError(f"{binary} replaced the output directory with a symlink")
        files = {}
        for path in out.rglob("*"):
            if path.is_dir() and not path.is_symlink():
                continue
            kind = output_kind(path.name)
            if path.is_symlink() or not path.is_file() or not kind or (not full and kind != "declarations"):
                raise ValueError(f"{binary} emitted unexpected file {path.relative_to(out)}")
            files[path.relative_to(out).as_posix()] = path.read_bytes()
        required = ("javascript", "javascript_maps", "declarations", "declaration_maps") if full else ("declarations",)
        populated = {output_kind(name) for name, data in files.items() if data.strip()}
        for kind in required:
            if kind not in populated:
                raise ValueError(f"{binary} produced no {kind}")
        return files, messages


def check_outputs(root, config, args, item, *, incremental, full=False, rewrite=False, check_types=False):
    """Compare every relative path, then every byte including line endings."""
    source_root = item["declaration_root"]
    options = dict(incremental=incremental, full=full, rewrite=rewrite, check_types=check_types)
    reference, expected = emit_tree(args.tsc, root, config, source_root, args.timeout, **options)
    actual, reported = emit_tree(args.tsbl, root, config, source_root, args.timeout, **options)
    shared = reference.keys() & actual.keys()
    changed = {
        path: compare_bytes(reference[path], actual[path])
        for path in sorted(shared) if reference[path] != actual[path]
    }
    result = {
        "passed": reference == actual and expected == reported,
        "root_dir": source_root,
        "expected": len(reference),
        "reported": len(actual),
        "missing_files": sorted(reference.keys() - actual.keys()),
        "extra_files": sorted(actual.keys() - reference.keys()),
        "changed_files": changed,
    }
    if check_types:
        result["diagnostics"] = difference(expected, reported)
    if full:
        result["rewrite_extensions_added"] = rewrite
        result["matching_files"] = len(shared) - len(changed)
        result["expected_by_kind"] = Counter(map(output_kind, reference))
        result["matching_by_kind"] = Counter(map(output_kind, shared - changed.keys()))
    else:
        result["matching_declarations"] = len(shared) - len(changed)
    return result


def export_modes(root, config, args):
    strict = check_exports(root, config, args)
    exact = check_exports(root, ["--exactOptionalPropertyTypes", *config], args)
    return {"passed": strict["passed"] and exact["passed"], "strict": strict, "exact_optional": exact}


def consumer(slug, args):
    root = BASE / "consumers"
    requested = json.loads((root / "package.json").read_text())["dependencies"][slug]
    installed = json.loads((root / "node_modules" / slug / "package.json").read_text())["version"]
    if installed != requested:
        raise ValueError(f"expected {slug}@{requested}, found {installed}")
    if args.exports:
        root = root / "exports"
    source = root / f"{slug}.ts"
    config = ["--ignoreConfig", "--strict", "--target", "esnext", "--module", "nodenext",
              "--skipLibCheck", source.name]
    row = export_modes(root, config, args) if args.exports else check_program(root, config, args, source=source)
    return {"package": slug, "version": installed, **row}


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
    incremental = options.get("incremental", options.get("composite", False))
    if args.project_declarations or args.project_emit:
        # TypeScript requires rewriting relative TS imports when emitting JS.
        rewrite = args.project_emit and options.get("allowImportingTsExtensions", False) and not options.get("rewriteRelativeImportExtensions")
        return check_outputs(root, config, args, item, incremental=incremental, full=bool(args.project_emit),
                             rewrite=rewrite, check_types=args.project_emit == "checked")
    return check_program(root, config, args, incremental=incremental, pattern=item.get("type_tests"))


def check_program(root, config, args, *, incremental=False, pattern=None, source=None):
    flags = ["--noEmit", *config, "--pretty", "false"]
    tsc = [args.tsc, *flags]
    tsbl = [args.tsbl, *flags]
    reference_files = project_files(tsc, root, args.timeout)
    tests = type_tests(root, pattern, reference_files) if pattern else set()
    actual_files = project_files(tsbl, root, args.timeout)
    with tempfile.TemporaryDirectory() as tmp:
        if incremental:
            tsc += ["--tsBuildInfoFile", Path(tmp) / "check.tsbuildinfo"]
        expected = invoke(tsc, root, args.timeout, checked=False)
        reference = diagnostics(expected.stdout, expected.returncode)
        if source:
            check_markers(source, reference)
        actual = invoke(tsbl, root, args.timeout, checked=False)
    result = difference(reference, diagnostics(actual.stdout, actual.returncode))
    result["project_files"] = len(reference_files)
    if tests:
        result["type_test_files"] = len(tests)
        result["loaded_type_test_files"] = len(tests & actual_files)
    result["missing_files"] = sorted(reference_files - actual_files)
    result["extra_files"] = sorted(actual_files - reference_files)
    result["passed"] = not (result["missing"] or result["extra"] or reference_files != actual_files)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, action="append", help="prepared checkout directory, repeatable")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--consumers", action="store_true", help="check examples against pinned npm packages")
    mode.add_argument("--exports", action="store_true", help="compare declarations emitted by valid package consumers")
    mode.add_argument("--project-declarations", action="store_true", help="compare declarations for pinned schema projects")
    mode.add_argument("--project-emit", action="store_const", const="unchecked",
                      help="compare JS, declarations, maps and JSON with --noCheck")
    mode.add_argument("--project-checked-emit", dest="project_emit", action="store_const", const="checked",
                      help="compare all emitted files and diagnostics with type checking enabled")
    parser.add_argument("--tsc", type=Path, default=CACHE / "reference/node_modules/.bin/tsc")
    parser.add_argument("--tsbl", type=Path, default=CACHE / "tsbl")
    parser.add_argument("--timeout", type=int, default=1200, help="seconds per process")
    parser.add_argument("--output", type=Path, help="write detailed comparison results as JSON")
    parser.add_argument("projects", nargs="*", help="project slugs, e.g. date-fns vitest")
    args = parser.parse_args()
    args.tsc = args.tsc.absolute()
    args.tsbl = args.tsbl.absolute()
    args.inputs = args.inputs or [BASE / "inputs"]
    packages = args.consumers or args.exports
    available = CORRECTNESS if packages or args.project_declarations or args.project_emit else PROJECTS
    if set(args.projects) - available.keys():
        parser.error("available projects: " + ", ".join(available))
    if args.timeout <= 0:
        parser.error("timeout must be positive")
    results = {}
    for slug in args.projects or available:
        item = available[slug]
        try:
            row = consumer(slug, args) if packages else compare(item, args)
        except (OSError, ValueError, KeyError) as exc:
            row = {"passed": False, "failure": str(exc)}
            print(f"FAIL {slug}  {exc}", flush=True)
        else:
            status = "PASS" if row["passed"] else "FAIL"
            if args.project_declarations or args.project_emit:
                kind = "files" if args.project_emit else "declarations"
                coverage = ""
                if "diagnostics" in row:
                    d = row["diagnostics"]
                    coverage = (f", {d['matching_diagnostics']}/{d['expected']} complete diagnostics, "
                                f"{len(d['extra'])} extra diagnostics")
                print(
                    f"{status} {slug}  {row['matching_' + kind]}/{row['expected']} {kind} identical, "
                    f"{len(row['changed_files'])} changed, {len(row['missing_files'])} missing, "
                    f"{len(row['extra_files'])} extra{coverage}", flush=True,
                )
            elif args.exports:
                details = []
                for mode in ("strict", "exact_optional"):
                    result = row[mode]
                    text = f"{mode} {result['actual_bytes']}/{result['reference_bytes']} declaration bytes"
                    if not result["passed"]:
                        text += f", first difference on line {result['first_difference']['line']}"
                    details.append(text)
                print(f"{status} {slug}  " + ", ".join(details), flush=True)
            else:
                coverage = ""
                if "type_test_files" in row:
                    coverage = f", {row['loaded_type_test_files']}/{row['type_test_files']} type test files"
                print(
                    f"{status} {slug}  {row['matching_diagnostics']}/{row['expected']} complete, "
                    f"{row['matching_headers']} headers, {len(row['extra'])} extra, "
                    f"{len(row['missing_files'])} missing files, {len(row['extra_files'])} extra files{coverage}",
                    flush=True,
                )
        results[slug] = row if packages else {
            "project": item["name"], "sha": item["sha"], "config": item["config"], **row,
        }
        if args.output:
            args.output.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n")
    return 0 if all(row["passed"] for row in results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
