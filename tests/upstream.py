"""Compare TSBL's diagnostics with TypeScript 7.1.2's compiler and conformance error baselines.

    python3 tests/upstream.py [binary] [--filter REGEX] [--jobs N] [--output FILE]

Every configuration that upstream runs is run here. Fixtures are parsed by upstream_cases.py, a port of
upstream's harness: directives, configuration variants, virtual files, symlinks and tsconfigs. An absent
.errors.txt means upstream expects no diagnostics. A configuration is `exact` only if file, line, column,
category, code and complete message chain all equal the baseline. Both sides are sorted, because
upstream sorts before writing a baseline.

Each configuration gets its own process, because TSBL checks the files of one command as one program.
The flags in REQUIRED are always passed as configured. Other options are passed if the binary accepts
them, which is probed at startup. The rest are listed in `ignored_options`: the case still runs and
still has to match. Nothing is excused for being unsupported by TSBL.

Not compared, because TSBL does not print them: diagnostic span lengths and related information. Also
not compared: types, symbols, emit, maps and traces.

Fixtures with content mappers get the real thing: content_mappers.py has upstream's test mappers as
programs, which the compiler starts. A .contentmapper baseline adds its diagnostics to the expected
ones. The mappers log what they return, so that the mapped files and their text are compared too.
Its script kinds and file order are not compared.

Virtual files are written below a temporary directory. Compilers supporting --virtualRoot receive
that directory as their virtual filesystem root. Absolute specifiers remain unchanged in source.
Compilers supporting --useCaseSensitiveFileNames look files up as upstream's virtual file system
does, whatever the disk under the temporary directory does.

The log has one JSON object per fixture. `path`, `status`, `expected` and `actual` keep their earlier
meaning (code lists, concatenated over configurations); `exact` and `configurations` hold the full
comparison. The exit status is nonzero unless every configuration that upstream runs is exact.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
import argparse, collections, json, os, re, shutil, subprocess, sys, tempfile, uuid
import content_mappers
from upstream_cases import (PLAIN, HarnessError, Upstream, check_baseline, clean, compilation, decode,
                            diagnostic, parse, parse_baseline, parse_mapped, rooted, unsupported)

REPO = Path(__file__).resolve().parent.parent
ABSOLUTE = re.compile(r'''(?:\bfrom|\bimport|\brequire\(|\bimport\(|\bpath\s*=)\s*["'](?:/|[A-Za-z]:[/\\])''')
# Use noWrite where supported so emit path conflicts are still diagnosed without writing files.
DEFAULTS = {'noErrorTruncation': 'true', 'skipDefaultLibCheck': 'true', 'noEmit': 'true'}
# These change what is printed, not what is diagnosed. Traces have baselines of their own upstream.
PRINTING = {'pretty', 'traceResolution', 'listFiles', 'listFilesOnly', 'listEmittedFiles', 'explainFiles',
            'diagnostics', 'extendedDiagnostics', 'noEmit'}
REVISION = '715a8bf8d11b6ffac48be74167ea8caefa09e7a7'
REQUIRED = ['strict', 'noImplicitAny', 'strictNullChecks', 'strictPropertyInitialization']
STATUSES = ['harness error', 'execution failure', 'codes differ', 'codes match', 'skipped upstream'] # worst first

@dataclass
class Job:
    """One configuration to compile: where its files are and what upstream expects."""
    record: dict
    root: str
    directory: str # working directory
    files: list
    moved: dict   # disk path -> virtual path
    options: dict # canonical option name -> command line text
    config: str = ""

def materialize(test, lib, root, sensitive=True):
    """Write the virtual file system below root. Return a virtual to disk path function and moved files.

    sensitive is whether the fixture's file system tells names apart by case."""
    moved, taken = {}, {}
    def disk(path): return moved.get(path) or f'{root}{path if path.startswith("/") else "/" + path}'
    units = ([test.config] if test.config else []) + test.units
    for name, content in units:
        path = rooted(name, test.directory)
        # Names differing only in case are distinct upstream, but not on a default macOS volume. That goes
        # for the directories too, unless the fixture wants names without case.
        parts = path.split('/')
        prefixes = ['/'.join(parts[:i]) for i in range(1 if sensitive else len(parts), len(parts) + 1)]
        if any(taken.setdefault(p.lower(), p) != p for p in prefixes): moved[path] = f'{root}/~{len(moved)}{path}'
        target = Path(disk(path))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode('utf-8', 'surrogateescape'))
    for link, target in test.symlinks.items():
        source = Path(disk(rooted(link, test.directory)))
        source.parent.mkdir(parents=True, exist_ok=True)
        source.symlink_to(disk(rooted(target, test.directory)))
    os.makedirs(disk(test.directory), exist_ok=True)
    if not os.path.lexists(f'{root}/.lib'): os.symlink(lib, f'{root}/.lib')
    return disk, moved

def case_sensitive(settings): return str(settings.get('usecasesensitivefilenames', 'true')).lower() == 'true'

def key(entry):
    number = lambda n: n if isinstance(n, int) else 0
    return (entry['file'] or '', number(entry['line']), number(entry['column']), entry['code'],
            entry['category'], entry['source'], entry['message'])

def prepare(upstream, suite, path, scratch):
    """Return the fixture's configuration records and the jobs that still need a compiler run."""
    if path.name in upstream.skipped:
        return [dict(name='', status='skipped upstream', detail='listed in skippedTests', expected=[], flags=[])], [], set()
    records, jobs, baselines = [], [], set()
    try:
        text = decode(path.read_bytes())
        variants = upstream.configurations(text)
        test = parse(text, path.name)
        disk, moved = materialize(test, upstream.data/'tests/lib', scratch, case_sensitive(variants[0][1]))
    except (HarnessError, OSError, ValueError) as error:
        return [dict(name='', status='harness error', detail=f'{type(error).__name__}: {error}', expected=[], flags=[])], [], set()
    for name, settings in variants:
        record = dict(name=name, status=None, expected=[], flags=[])
        records.append(record)
        stem = re.sub(r'\.tsx?$', '', path.name) + (f'({name})' if name else '')
        baseline = upstream.data/'baselines/reference'/suite/f'{stem}.errors.txt'
        try:
            compiled = compilation(upstream, test, settings)
            if reason := unsupported(compiled.options):
                record.update(status='skipped upstream', detail=reason)
                if baseline.exists(): raise HarnessError('skipped configuration has a baseline')
                continue
            if baseline.exists():
                baselines.add(baseline.name)
                record['baseline'] = os.path.relpath(baseline, REPO)
                record['expected'], sections = parse_baseline(baseline)
            mapped = {}
            if (mapping := baseline.with_name(f'{stem}.contentmapper')).exists():
                found, mapped = parse_mapped(mapping)
                record['mapped_baseline'] = os.path.relpath(mapping, REPO)
                record['mapped'] = dict(expected=mapped)
            if baseline.exists(): check_baseline(sections, record['expected'], compiled, test.directory, mapped)
            if mapped: record['expected'] += found
        except HarnessError as error:
            record.update(status='harness error', detail=str(error))
            continue
        record['ignored_options'] = [o for o in ('checkorder', 'usecasesensitivefilenames') if o in settings]
        order = str(settings.get('checkorder', '')).lower()
        # Upstream's file system tells names apart by case, unless a fixture asks otherwise.
        casing = {'useCaseSensitiveFileNames': str(case_sensitive(settings)).lower()}
        check_order = {}
        if order in ('default', 'reverse', 'isolated', 'editorfirst', 'typesfirst'):
            record['ignored_options'].remove('checkorder')
            check_order['checkOrder'] = order
        if any(ABSOLUTE.search(content) for _, content in test.units): record['absolute_paths'] = True
        roots = [rooted(n, test.directory) for n, _ in compiled.roots] + ['/.lib/' + f for f in compiled.lib_files]
        roots = [r for r in dict.fromkeys(roots) if not r.endswith(('.json', '.tsbuildinfo'))]
        record['roots'] = [clean(r) for r in roots]
        if moved: record['moved_for_case_collision'] = sorted(moved)
        jobs.append(Job(record, scratch, disk(test.directory), [disk(r) for r in roots], {v: k for k, v in moved.items()},
                        {**upstream.arguments(compiled.options, disk), **check_order, **casing,
                         **({'captureSuggestions': 'true'} if str(settings.get('capturesuggestions')).lower() == 'true' else {})},
                        disk(rooted(compiled.config[0], test.directory)) if compiled.config else ""))
    return records, jobs, baselines

def virtual(job, text):
    """Undo materialize's paths in compiler output, then apply upstream's own path cleanup."""
    # Upstream strips its bundled library directory. TSBL's own library location is equally irrelevant.
    text = re.sub(rf'^(?!{re.escape(job.root)}/).*?/(?=lib\.[^/()]*d\.ts\()', '', text, flags=re.M)
    for real, path in job.moved.items(): text = text.replace(real, path)
    text = re.sub(re.escape(job.root) + r'/(?=[A-Za-z]:/)', '', text)
    return clean(text.replace(job.root, ''))

def supported(binary, options, scratch):
    """Return the option names the binary knows. Diagnostics about an accepted option do not matter here."""
    probe = Path(scratch)/'probe.ts'
    probe.touch()
    def accepts(item, mode=('--noEmit',)):
        try: proc = subprocess.run([binary, *mode, f'--{item[0]}', item[1], probe], capture_output=True, timeout=10, cwd=scratch)
        except (OSError, subprocess.TimeoutExpired): return False
        text = (proc.stdout + proc.stderr).decode(errors='replace')
        return proc.returncode >= 0 and not re.search(r'unknown|unsupported|not found|can only be specified|usage:', text, re.I)
    # Probe configuration-only options in the same mode as the fixture.
    # A CLI rejection need not apply to a program with parsed options.
    controls = {'virtualRoot', 'noWrite'}
    accepted = {name for name in controls if name in options and accepts((name, options[name]))}
    mode = ('--noWrite', '--virtualRoot', scratch) if controls <= accepted else ('--noEmit',)
    return accepted | {name for name, value in options.items() if name not in controls and accepts((name, value), mode)}

def transforms(job, log):
    """What the mappers answered: {file name: (original, transformed)}, with the texts as a baseline has them."""
    ended = lambda text: text + '\n' if text and not text.endswith('\n') else text
    result = {}
    for line in log.read_text().splitlines() if log.exists() else []:
        name, original, transformed = json.loads(line)
        result[virtual(job, name)] = (ended(original), ended(transformed))
    return result

def execute(binary, accepted, timeout, mappers, job):
    record, flags = job.record, []
    dry_run = "noWrite" in accepted
    if job.config and "configDiagnostics" in accepted: flags.extend(["--configDiagnostics", job.config])
    if "virtualRoot" in accepted: flags.extend(["--virtualRoot", job.root])
    for option, value in sorted(job.options.items()):
        if dry_run and option == 'noEmit' and value is not None:
            flags += ['--noEmit', value]
        elif option == 'useCaseSensitiveFileNames':
            if option in accepted:
                flags += [f'--{option}', value]
                if option.lower() in record['ignored_options']: record['ignored_options'].remove(option.lower())
        elif value is not None and option not in PRINTING and (option in REQUIRED or option in accepted): flags += [f'--{option}', value]
        elif DEFAULTS.get(option) != value and (option == 'noEmit' or option not in PRINTING): record['ignored_options'].append(option)
    record['flags'] = [flag.replace(job.root, '') for flag in flags] # Virtual paths keep logs comparable.
    result, detail = [], None
    # The mapper opens its log in append mode. Give every invocation a
    # private path outside the source tree and create it only on first use.
    log = Path(mappers).parent / f'mapper-{uuid.uuid4().hex}.jsonl'
    environment = {**os.environ, 'PATH': f'{mappers}{os.pathsep}{os.environ.get("PATH", os.defpath)}', content_mappers.LOG: str(log)}
    try:
        proc = subprocess.run([binary, '--noWrite' if dry_run else '--noEmit', *flags, *job.files], capture_output=True, timeout=timeout,
                              cwd=job.directory, env=environment)
        if found := transforms(job, log): record.setdefault('mapped', dict(expected={}))['actual'] = found
        text = virtual(job, proc.stderr.decode('utf-8', 'surrogateescape'))
        for line in text.removesuffix('\n').split('\n') if text else []:
            line = line.removesuffix('\r')
            if match := PLAIN.fullmatch(line): result.append(diagnostic(match))
            elif result: result[-1]['message'] += '\n' + line
            else:
                detail = f'unexpected output: {text[:500]}'
                break
        if not detail and proc.returncode != int(bool(result)): detail = f'exit status {proc.returncode}: {text[-500:]}'
        if not detail and proc.stdout: detail = f'unexpected standard output: {proc.stdout[:500]!r}'
    except subprocess.TimeoutExpired: detail = f'timed out after {timeout} seconds'
    except (OSError, ValueError) as error: detail = str(error)
    if detail: record.update(status='execution failure', detail=detail)
    else: record['actual'] = result

def same_transforms(mapped):
    """Whether the compiler had exactly the baseline's files transformed, with the same text before and after.

    Without a usable answer of the mapper, upstream has an empty text for the file. The log has the answer
    that the compiler refused, if there was one. Its error is among the diagnostics, so only the original counts."""
    expected, actual = mapped.get('expected', {}), mapped.get('actual', {})
    refused = {name for name, (_, transformed) in expected.items() if not transformed}
    return (expected.keys() - refused == actual.keys() - refused and
            all(actual[name][:1 if name in refused else 2] == expected[name][:1 if name in refused else 2] for name in actual))

def judge(record):
    """Set status and exact. The status compares ordered codes, as earlier versions of this probe did."""
    record['expected'].sort(key=key)
    actual = record.get('actual')
    if actual is not None:
        actual.sort(key=key)
        same = [d['code'] for d in actual] == [d['code'] for d in record['expected']]
        record['status'] = 'codes match' if same else 'codes differ'
        record['exact'] = actual == record['expected'] and same_transforms(record.get('mapped', {}))
    else: record['exact'] = False

def failure_example(path, record):
    """Keep the first difference in the run log even after a temporary checkout is gone."""
    example = dict(path=path, configuration=record['name'], status=record['status'])
    if 'actual' not in record:
        example['detail'] = record.get('detail', '')[:500]
        return example
    expected, actual = record['expected'], record['actual']
    for i in range(max(len(expected), len(actual))):
        want = expected[i] if i < len(expected) else None
        got = actual[i] if i < len(actual) else None
        if want != got:
            for label, item in [('expected', want), ('actual', got)]:
                example[label] = None if item is None else dict(item, message=item['message'][:300])
            break
    else:
        example['detail'] = 'mapped files differ'
    return example

def main():
    parser = argparse.ArgumentParser(description='Compare TSBL with the TypeScript 7.1.2 diagnostic baselines.')
    parser.add_argument('binary', nargs='?', default=str(REPO/'.cache/tsbl'))
    parser.add_argument('--filter', type=re.compile, default=re.compile(''), help='only fixture paths matching this regular expression')
    parser.add_argument('--jobs', type=int, default=os.cpu_count())
    parser.add_argument('--timeout', type=float, default=10, help='seconds per process')
    parser.add_argument('--output', help='defaults to .cache/diagnostics.jsonl, or diagnostics-filtered.jsonl with --filter')
    args = parser.parse_args()
    if args.jobs < 1: parser.error('--jobs must be positive')
    binary = str(Path(args.binary).resolve())
    if not os.access(binary, os.X_OK): parser.error(f'{binary} is not executable')
    output = Path(args.output or REPO/'.cache'/('diagnostics-filtered.jsonl' if args.filter.pattern else 'diagnostics.jsonl'))
    checkout = REPO/'.cache/upstream'
    revision = subprocess.check_output(['git', '-C', checkout, 'rev-parse', 'HEAD'], text=True).strip()
    if revision != REVISION: sys.exit(f'expected upstream {REVISION}, found {revision}')
    upstream = Upstream(checkout/'tsc')

    files, configurations = collections.Counter(), collections.Counter()
    unclaimed, stale = [], []
    with tempfile.TemporaryDirectory(prefix='tsbl-') as scratch, ThreadPoolExecutor(args.jobs) as pool:
        scratch = os.path.realpath(scratch)
        binary = shutil.copy2(binary, f'{scratch}/compiler') # A rebuild during the run must not mix versions.
        fixtures = [(suite, p) for suite in ('compiler', 'conformance') for p in upstream.enumerate(suite)
                    if args.filter.search(str(p.relative_to(upstream.data)))]
        if not fixtures: sys.exit('no fixtures selected')
        prepared = list(pool.map(lambda item: prepare(upstream, *item[1], f'{scratch}/case-{item[0]}-'), enumerate(fixtures)))
        jobs = [job for _, jobs, _ in prepared for job in jobs]
        samples = {option: value for job in jobs for option, value in job.options.items() if value is not None and option not in PRINTING}
        accepted = supported(binary, {**samples, "configDiagnostics": scratch, "virtualRoot": scratch, "noWrite": "true"}, scratch)
        mappers = content_mappers.install(f'{scratch}/mappers')
        list(pool.map(lambda job: execute(binary, accepted, args.timeout, mappers, job), jobs))
        # The fixture trees are independent, but configurations of one fixture
        # share a root. Remove them only after the last compiler has exited.
        trees = [entry for entry in Path(scratch).glob('case-*-') if entry.is_dir() and not entry.is_symlink()]
        list(pool.map(shutil.rmtree, trees))

    output.parent.mkdir(parents=True, exist_ok=True)
    claimed = collections.defaultdict(set)
    examples = []
    with output.open('w') as log:
        for (suite, path), (records, _, baselines) in zip(fixtures, prepared):
            claimed[suite] |= baselines
            for record in records:
                judge(record)
                if len(examples) < 10 and not record['exact'] and record['status'] != 'skipped upstream':
                    examples.append(failure_example(os.path.relpath(path, REPO), record))
                configurations[record['status']] += 1
                configurations['exact match'] += record['exact']
                configurations['exact match with ignored options'] += record['exact'] and bool(record['ignored_options'])
                configurations['inexact with absolute virtual paths'] += not record['exact'] and 'absolute_paths' in record
            status = min((r['status'] for r in records), key=STATUSES.index)
            ran = [r for r in records if r['status'] != 'skipped upstream']
            exact = bool(ran) and all(r['exact'] for r in ran)
            files[status] += 1
            files['exact match'] += exact
            failed = any('actual' not in r for r in ran)
            print(json.dumps(dict(
                path=os.path.relpath(path, REPO), status=status, exact=exact,
                expected=[d['code'] for r in ran for d in r['expected']],
                actual=None if failed or not ran else [d['code'] for r in ran for d in r['actual']],
                configurations=records)), file=log)
    if not args.filter.pattern:
        for suite, names in claimed.items():
            reference = upstream.data/'baselines/reference'/suite
            stems = {re.sub(r'\.tsx?$', '', p.name) for s, p in fixtures if s == suite and p.name not in upstream.skipped}
            for p in sorted(reference.glob('*.errors.txt')):
                if p.name in names: continue
                # Upstream left old baselines behind when a fixture gained variants. Nothing generates them.
                known = re.sub(r'(\([^()]*=[^()]*\))?\.errors\.txt$', '', p.name) in stems
                (stale if known else unclaimed).append(f'{suite}/{p.name}')
    summary = dict(files, forwarded_options=sorted(accepted | set(REQUIRED)), configurations=dict(configurations), fixtures=len(fixtures),
                   unclaimed_baselines=unclaimed, stale_upstream_baselines=stale)
    if examples:
        summary['first_differences'] = examples
    print(json.dumps(summary, indent=2))
    done = configurations['exact match'] + configurations['skipped upstream']
    sys.exit(int(bool(unclaimed) or done != sum(configurations[s] for s in STATUSES)))

if __name__ == '__main__': main()
