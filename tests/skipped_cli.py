"""Run the upstream skips as CLI comparisons against the pinned TypeScript release.

The Go compiler runner doesn't produce error baselines for these configurations.
Most exercise removed options. Compare the diagnostics and exit code of a normal
--noEmit invocation, independently of tests/upstream.py's baseline results.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse, collections, json, os, re, subprocess, sys, tempfile

from upstream import REPO, REVISION, materialize, case_sensitive
from upstream_cases import OPTION, PLAIN, HarnessError, Upstream, compilation, decode, parse, rooted, unsupported


class CliCases(Upstream):
    def split_values(self, option, text):
        # A removed enum value can prevent even variation of the *other*
        # options. Keep that value and pass it to both CLIs verbatim.
        try:
            return super().split_values(option, text)
        except HarnessError:
            if ',' in text or text.startswith(('!', '-', '*')):
                raise
            return [text]


def cases(upstream, pattern):
    for suite in ('compiler', 'conformance'):
        for path in upstream.enumerate(suite):
            label = str(path.relative_to(upstream.data/'tests/cases'))
            if not pattern.search(label):
                continue
            text = decode(path.read_bytes())
            names = {m[1].lower(): m[1] for m in OPTION.finditer(text)}
            test = parse(text, path.name)
            for name, settings in upstream.configurations(text):
                if path.name in upstream.skipped:
                    why = 'listed in skippedTests'
                else:
                    why = unsupported(compilation(upstream, test, settings).options)
                    if not why:
                        continue
                yield label, name, why, test, settings, names


def arguments(upstream, test, settings, names, disk):
    # Apply the fixture's command-line directives over its actual tsconfig.
    # Trace output is not part of a diagnostic. Both CLIs get the same inputs.
    flags = ['--pretty', 'false', '--noEmit', '--noErrorTruncation', '--skipDefaultLibCheck']
    for key, value in settings.items():
        if key in upstream.harness or key in ('typescriptversion', 'noemit', 'pretty', 'traceresolution'):
            continue
        name = upstream.compiler[key][0] if key in upstream.compiler else names[key]
        if name in upstream.paths:
            value = ','.join(disk(rooted(v.strip(), test.directory)) for v in value.split(','))
        flags += ['--' + name, value]
    if test.config:
        return flags + ['-p', disk(rooted(test.config[0], test.directory))]
    # A fixture whose options don't parse in this release still has a set of
    # input files. Only the harness directives are needed for root selection.
    harness = {k: v for k, v in settings.items() if k in upstream.harness or k == 'nolib'}
    compiled = compilation(upstream, test, harness)
    files = [disk(rooted(n, test.directory)) for n, _ in compiled.roots]
    files += [disk('/.lib/' + name) for name in compiled.lib_files]
    return flags + ['--ignoreConfig'] + [p for p in files if not p.endswith(('.json', '.tsbuildinfo'))]


def run(binary, flags, cwd, timeout):
    result = subprocess.run([binary, *flags], cwd=cwd, timeout=timeout, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    text = result.stdout.decode('utf-8', 'surrogateescape').replace('\r\n', '\n')
    return {'exit': result.returncode, 'diagnostics': text}


def compare(upstream, case, tsc, tsbl, timeout):
    path, name, why, test, settings, names = case
    record = dict(path=path, name=name, reason=why, exact=False)
    try:
        with tempfile.TemporaryDirectory() as work:
            tmp = os.path.realpath(work)
            disk, moved = materialize(test, upstream.data/'tests/lib', tmp, case_sensitive(settings))
            if moved:
                raise HarnessError(f'file name collisions: {sorted(moved)}')
            cwd = disk(test.directory)
            flags = arguments(upstream, test, settings, names, lambda path: os.path.relpath(disk(path), cwd))
            record['flags'] = flags
            expected = record['expected'] = run(tsc, ['--traceResolution', 'false', *flags], cwd, timeout)
            actual = record['actual'] = run(tsbl, flags, cwd, timeout)
            if expected['exit'] not in (0, 1, 2):
                raise HarnessError(f"unexpected tsc exit {expected['exit']}")
            if expected['exit'] and not PLAIN.fullmatch(expected['diagnostics'].partition('\n')[0]):
                raise HarnessError('tsc failed without a plain diagnostic')
            record['exact'] = expected == actual
            for result in (expected, actual):
                result['diagnostics'] = result['diagnostics'].replace(tmp, '<tmp>')
    except (OSError, ValueError, subprocess.TimeoutExpired, HarnessError) as error:
        record['failure'] = str(error)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binary', nargs='?', default=REPO/'.cache/tsbl', type=Path)
    parser.add_argument('--tsc', type=Path, default=REPO/'.cache/reference/node_modules/.bin/tsc')
    parser.add_argument('--filter', type=re.compile, default=re.compile(''))
    parser.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument('--output', type=Path, default=REPO/'.cache/skipped-cli.jsonl')
    parser.add_argument('--timeout', type=float, default=30)
    args = parser.parse_args()
    if args.jobs < 1 or args.timeout <= 0:
        parser.error('jobs and timeout must be positive')
    checkout = REPO/'.cache/upstream'
    revision = subprocess.check_output(['git', '-C', checkout, 'rev-parse', 'HEAD'], text=True).strip()
    if revision != REVISION:
        parser.error(f'expected upstream {REVISION}, found {revision}')
    if subprocess.check_output([args.tsc, '--version'], text=True).strip() != 'Version 7.1.2':
        parser.error('expected TypeScript 7.1.2')
    upstream = CliCases(checkout/'tsc')
    counts = collections.Counter()
    fixtures = set()
    commands = list(cases(upstream, args.filter))
    if not commands:
        parser.error('no skipped fixtures selected')
    tsc, tsbl = args.tsc.absolute(), args.binary.absolute()
    args.output.parent.mkdir(exist_ok=True, parents=True)

    def process(case):
        return compare(upstream, case, tsc, tsbl, args.timeout)

    with ThreadPoolExecutor(args.jobs) as pool, args.output.open('w') as log:
        for record in pool.map(process, commands):
            print(json.dumps(record), file=log)
            counts['exact' if record['exact'] else 'failed'] += 1
            fixtures.add(record['path'])
            if not record['exact'] and counts['failed'] <= 10:
                print(record['path'], record['name'], record.get('failure', 'CLI mismatch'), file=sys.stderr)
    print(f"{counts['exact']}/{len(commands)} CLI comparisons matched across {len(fixtures)} fixtures")
    if counts['failed']:
        sys.exit(f"{counts['failed']} failed, see {args.output}")


if __name__ == '__main__':
    main()
