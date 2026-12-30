"""Compare TSBL's emitted JavaScript with the pinned native tsc, byte for byte.

Covers the examples in src/emit_tests.blood and every upstream 7.1.2 compiler and
conformance fixture. Exits nonzero while anything differs.

Both sides use one fixed configuration (FLAGS), and the options a fixture asks for are
ignored. Both compile all of a fixture's virtual files as one program.
"""
from pathlib import Path, PurePosixPath
from concurrent.futures import ThreadPoolExecutor
import argparse, collections, hashlib, json, os, re, shutil, subprocess, sys, tempfile, threading

ROOT = Path(__file__).resolve().parent.parent
TSC = ROOT / '.cache/reference/node_modules/.bin/tsc'
UPSTREAM = ROOT / '.cache/upstream'
REVISION = '715a8bf8d11b6ffac48be74167ea8caefa09e7a7'
# These cases supply explicit roots, even when a fixture includes tsconfig.json.
SOURCE_FLAGS = ['--ignoreConfig', '--module', 'esnext', '--target', 'esnext', '--jsx', 'preserve', '--noCheck']
FLAGS = [*SOURCE_FLAGS, '--pretty', 'false']
CACHE_FORMAT = '1'
OUTPUTS = {'.ts': '.js', '.tsx': '.jsx', '.mts': '.mjs', '.cts': '.cjs'}
OPTION = re.compile(r'^//\s*@(\w+)\s*:\s*([^\r\n]*)')
LINK = re.compile(r'^//\s*@link\s*:\s*[^\r\n]*->')


def decode(data):
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        return data.decode('utf-16', 'surrogatepass')
    return data.decode('utf-8-sig', 'replace')


def units(path):
    """Split a fixture as upstream's ParseTestFilesAndSymlinks does."""
    found, name, lines = [], None, []
    for line in re.split(r'\r?\n', decode(path.read_bytes())):
        if LINK.match(line):
            continue
        option = OPTION.match(line)
        if not option:
            if lines or line:
                lines.append(line)
        elif option[1].lower() == 'filename':
            if name is not None:
                found.append((name, '\n'.join(lines)))
            name, lines = option[2].strip(), []
    found.append((name or path.name, '\n'.join(lines)))
    # A later unit of the same name replaces an earlier one on disk.
    return dict((local(n), text) for n, text in found)


def local(name):
    """Map a virtual path into the scratch directory without escaping it."""
    parts = [p for p in PurePosixPath(re.sub(r'^[A-Za-z]:', '', name.replace('\\', '/'))).parts if p not in ('/', '.', '..')]
    return '/'.join(parts) or 'unnamed.ts'


def output(name):
    if re.search(r'\.d(\.[^./]+)?\.[cm]?ts$', name):
        return None
    stem, ext = os.path.splitext(name)
    return stem + OUTPUTS[ext] if ext in OUTPUTS else None


def write(work, files):
    for name, text in files.items():
        target = Path(work, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode('utf-8', 'surrogatepass'))


def reference(files):
    """Emit a program with tsc. Returns outputs by source name, and its syntax error codes."""
    roots = [n for n in files if os.path.splitext(n)[1] in OUTPUTS]
    if not any(output(n) for n in roots):
        return {'js': {}, 'syntax': [], 'failure': None}
    with tempfile.TemporaryDirectory() as work:
        write(work, files)
        try:
            proc = subprocess.run([TSC, *FLAGS, *('./' + n for n in roots)], cwd=work, capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            return {'js': {}, 'syntax': [], 'failure': 'timeout'}
        log = proc.stdout.decode(errors='replace')
        js = {}
        for name in roots:
            out = output(name)
            if out and Path(work, out).is_file():
                text = Path(work, out).read_bytes().decode('utf-8', 'surrogateescape')
                if text != files.get(out):  # otherwise it is the fixture's own input
                    js[name] = text
        syntax = sorted(set(int(c) for c in re.findall(r'error TS(1\d{3}|17\d{3}):', log)))
        failure = None if proc.returncode in (0, 1, 2) else f'exit {proc.returncode}'
        return {'js': js, 'syntax': syntax, 'failure': failure}


def emitted(binary, work, roots):
    """Emit a program with TSBL. Returns outputs by source name, and why any are missing."""
    with tempfile.TemporaryDirectory() as out:
        try:
            proc = subprocess.run([binary, *SOURCE_FLAGS, '--rootDir', '.', '--outDir', out, *('./' + n for n in roots)],
                                  cwd=work, capture_output=True, timeout=20)
        except subprocess.TimeoutExpired:
            return {}, 'timeout'
        js = {}
        for name in filter(output, roots):
            path = Path(out, output(name))
            if path.is_file():
                js[name] = path.read_bytes().decode('utf-8', 'surrogateescape')
        return js, f'exit {proc.returncode}: {proc.stderr.decode(errors="replace").strip().splitlines()[-1:]}'


def compare(binary, label, files, ref):
    rows = []
    roots = [n for n in files if os.path.splitext(n)[1] in OUTPUTS]
    emitting = [n for n in roots if output(n)]
    if not emitting:
        return rows
    with tempfile.TemporaryDirectory() as work:
        write(work, files)
        js, failure = emitted(binary, work, roots)
    for name in emitting:
        row = {'case': label, 'file': name, 'files': len(emitting), 'syntax': ref['syntax']}
        expected = ref['js'].get(name)
        if expected is None:
            row.update(status='no reference output', detail=ref['failure'])
        elif name not in js:
            row.update(status='execution failure', detail=failure)
        elif js[name] == expected:
            row['status'] = 'identical'
        else:
            row.update(status='mismatch', expected=expected, actual=js[name])
        rows.append(row)
    return rows


def examples():
    """The sources asserted in the unit tests, so their expectations cannot drift."""
    text = (ROOT / 'src/emit_tests.blood').read_text()
    for i, (kind, case) in enumerate(re.findall(r'\b(js|jsx)\(("(?:[^"\\]|\\.)*")\)', text)):
        source = json.loads(re.sub(r'\\u\{([0-9a-f]+)\}', lambda m: json.dumps(chr(int(m[1], 16)))[1:-1], case))
        yield f'example {i + 1}', {'main.tsx' if kind == 'jsx' else 'main.ts': source}


def fixtures(pattern):
    revision = subprocess.check_output(['git', '-C', UPSTREAM, 'rev-parse', 'HEAD'], text=True).strip()
    assert revision == REVISION, revision
    base = UPSTREAM / 'tsc/testdata/tests/cases'
    for suite in ['compiler', 'conformance']:
        for path in sorted(p for p in (base / suite).rglob('*') if p.is_file()):
            label = str(path.relative_to(base))
            if re.search(pattern, label):
                yield label, units(path)


def cached_reference(cache, files):
    key = hashlib.sha256(json.dumps([CACHE_FORMAT, FLAGS, REVISION, files]).encode('utf-8', 'surrogatepass')).hexdigest()
    entry = cache / key[:2] / (key + '.json')
    if entry.exists():
        return json.loads(entry.read_text())
    ref = reference(files)
    if not ref['failure']:
        entry.parent.mkdir(parents=True, exist_ok=True)
        partial = entry.with_suffix(f'.{os.getpid()}-{threading.get_ident()}.tmp')
        partial.write_text(json.dumps(ref))
        partial.replace(entry)
    return ref


def summarize(title, rows):
    counts = collections.Counter(r['status'] for r in rows)
    compared = len(rows) - counts['no reference output']
    print(f"{title}: {counts['identical']}/{compared} emissions identical", end='')
    rest = {k: v for k, v in counts.items() if k != 'identical'}
    print(f' {json.dumps(rest)}' if rest else '')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('binary', nargs='?', default='.cache/tsbl')
    parser.add_argument('--only', default='', help='regular expression selecting fixtures by path')
    parser.add_argument('--examples', action='store_true', help='skip the upstream fixtures')
    parser.add_argument('--jobs', type=int, default=os.cpu_count())
    parser.add_argument('--log', type=Path, default=ROOT / '.cache/emit.jsonl')
    args = parser.parse_args()
    binary = Path(args.binary).resolve()
    assert subprocess.check_output([TSC, '--version']).strip() == b'Version 7.1.2'
    cache = ROOT / '.cache/emit-reference'

    def run(case):
        label, files = case
        return compare(binary, label, files, cached_reference(cache, files))

    local_cases = list(examples())
    assert local_cases
    upstream_cases = [] if args.examples else list(fixtures(args.only))
    # All fixtures must see the same binary even during a local rebuild.
    with tempfile.TemporaryDirectory() as scratch, ThreadPoolExecutor(args.jobs) as pool:
        binary = shutil.copy2(binary, Path(scratch, 'tsbl'))
        local_rows = [r for rows in pool.map(run, local_cases) for r in rows]
        rows = [r for rows in pool.map(run, upstream_cases) for r in rows]
    with args.log.open('w') as log:
        for row in local_rows + rows:
            print(json.dumps(row), file=log)
    for row in local_rows:
        if row['status'] != 'identical':
            print(row['case'], row['status'], repr(row.get('expected')), repr(row.get('actual')))
    summarize('Examples', local_rows)
    if upstream_cases:
        summarize(f'Upstream ({len(upstream_cases)} fixtures)', rows)
        # The groups overlap. They locate gaps and exclude nothing from the total.
        summarize('  valid syntax, one file', [r for r in rows if not r['syntax'] and r['files'] == 1])
        summarize('  valid syntax, several files', [r for r in rows if not r['syntax'] and r['files'] > 1])
        summarize('  syntax errors in fixture', [r for r in rows if r['syntax']])
        summarize('  JSX', [r for r in rows if r['file'].endswith('.tsx')])
    sys.exit(any(r['status'] != 'identical' for r in local_rows + rows if r['status'] != 'no reference output'))


if __name__ == '__main__':
    main()
