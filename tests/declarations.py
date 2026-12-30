"""Compare TSBL's declaration files with TypeScript 7.1.2, byte for byte.

Two independent expectations, neither of which is used at run time by TSBL:
  baselines   every .d.ts section of the upstream compiler and conformance .js baselines
  reference   (--reference) `tsc --declaration` from the pinned npm release, over every
              single-file fixture, including those that upstream has no declaration baseline for

Baselines run as whole programs: upstream_cases.py, a port of upstream's harness, lays out every file of
a fixture in a temporary directory, tsbl.modules loads it, and `emit_portable` sees all files at once.
Each expected file is judged once. Where a fixture can't be laid out or an input isn't part of the loaded
program, its source goes to the single-file API instead; the summary says how often. --single sends
everything there, one source at a time. Single-file fixtures of the npm release always go there.

Trailing newlines and CRLF are normalized, because the baseline format does not preserve them, and so
is the sourceMappingURL line, which belongs to declaration maps.

By default a throwaway package holding only the scanner, the module loader and src/declarations*.blood
is built in a temporary directory, so this can run while other work is being built.
Exits nonzero while anything differs.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse, collections, difflib, functools, hashlib, json, os, posixpath, re, shutil, subprocess, sys, tempfile
import content_mappers
from upstream import materialize
from upstream_cases import HarnessError, Upstream, compilation, decode, parse, rooted

ROOT = Path(__file__).resolve().parent.parent
TESTDATA = ROOT / '.cache/upstream/tsc/testdata'
TSC = ROOT / '.cache/reference/node_modules/.bin/tsc'
OPTION = re.compile(r'^//\s*@(\w+)\s*:\s*([^\r\n]*)', re.M)
SECTION = re.compile(r'(?:^|(?<=\.map))//// \[([^\]\n]+)\](?: \*{4})?(?: ////)?\n', re.M)
SOURCE = re.compile(r'(?<!\.d)\.(?:[cm]?tsx?|[cm]?jsx?)$')
LIMIT = 30
MARK = b'\n=== end of file ===\n'
PROGRAM = b'\n=== end of program ===\n'
MAIN = '''namespace declmain

const MARK: str = "\\n=== end of file ===\\n"
const PROGRAM: str = "\\n=== end of program ===\\n"

pub fn main() -> u8 fails { std.sys.IoError, std.Malformed } {
    provide { std.sys.Host } {
        let options = tsbl.declarations.Options { missing_imports: true }
        let joined = false
        let names: Vec<str> = []
        let args = std.os.args()
        if args.len() == 2 && args[0] == "--programs" {
            // One program per paragraph, one argument per line.
            for part in std.sys.Fs.read_text(args[1])?.split("\\n\\n") { program(part.split("\\n"))?; std.sys.Stdio.write_out(PROGRAM)? }
            return 0
        }
        for arg in args {
            if arg == "--no-strict-nulls" { options.strict_nulls = false }
            else if arg == "--exact-optional" { options.exact_optional = true }
            else if arg == "--strip-internal" { options.strip_internal = true }
            else if arg.starts_with("--file=") { names.push(arg[7..arg.len()].clone()) }
            else if arg == "--joined" { joined = true }
            else {
                let text = tsbl.modules.read_source(arg)?
                if !joined { std.sys.Stdio.write_out(alone(names[0], text, options))?; continue }
                let index: u64 = 0
                for part in text.split(MARK) {
                    std.sys.Stdio.write_out(alone(names[index], part, options))?
                    index += 1
                    std.sys.Stdio.write_out(MARK)?
                }
            }
        }
        0
    }
}

/// The declarations of a program that is one source without its imports.
fn alone(path: str, text: str, options: tsbl.declarations.Options) -> str {
    let file = tsbl.modules.File {
        path: path.clone(), text: text.clone(), tokens: tsbl.syntax.tokens(text, path), links: Map.new(), untyped: Map.new(), offset: 0, root: true
    }
    let layout = tsbl.modules.new_layout()
    layout.paths.push(path.clone())
    layout.uses.push([])
    layout.formats.push("")
    tsbl.declarations.emit_portable([file], move layout, options)[0].text.clone()
}

/// Prints the path and the declarations of every file of a program.
fn program(args: Vec<str>) needs { std.sys.Host } fails { std.sys.IoError, std.Malformed } {
    // Upstream's harness emits from a program of its own, before it asks for diagnostics.
    let options = tsbl.declarations.Options { missing_imports: true, unchecked: true }
    let how = tsbl.modules.Resolution { root: "", node: false, allow_js: false, aliases: Map.new(), paths_dir: "", no_resolve: false }
    let paths: Vec<str> = []
    let isolated = false
    let config = ""
    let mapper = ""
    let bom = ""
    let i: u64 = 0
    while i < args.len() {
        let arg = args[i].clone()
        i += 1
        if arg == "--no-strict-nulls" { options.strict_nulls = false }
        else if arg == "--exact-optional" { options.exact_optional = true }
        else if arg == "--strip-internal" { options.strip_internal = true }
        else if arg == "--mapper-config" { config = args[i].clone(); mapper = args[i + 1].clone(); i += 2 }
        else if arg == "--editor-first" { options.editor_first = true }
        else if arg == "--isolated" { isolated = true }
        else if arg == "--bom" { bom = "\\u{FEFF}" }
        else if arg == "--no-lib" { options.library = [] }
        else if arg == "--target" { options.library = [tsbl.libindex.default_library(std.num.parse_u64(args[i]) ?? 0)]; i += 1 }
        else if arg == "--lib" {
            let name = tsbl.libindex.named_library(args[i])
            if !name.is_empty() { options.library.push(name) }
            i += 1
        }
        else if arg == "--implicit-any" { options.implicit_any = true }
        else if arg == "--implicit-this" { options.implicit_this = true }
        else if arg == "--loose-functions" { options.strict_functions = false }
        else if arg == "--remove-comments" { options.remove_comments = true }
        else if arg == "--node" { how.node = true }
        else if arg == "--node-module" { how.node_module = true; options.node_formats = true }
        else if arg == "--commonjs" { how.commonjs = true }
        else if arg == "--arbitrary-extensions" { how.arbitrary_extensions = true }
        else if arg == "--types-first" { how.types_first = true }
        else if arg == "--node16" { how.node16 = true }
        else if arg == "--preserve-jsx" { how.preserve_jsx = true }
        else if arg == "--ts-extensions" { how.allow_ts_extensions = true }
        else if arg == "--no-exports" { how.exports = false }
        else if arg == "--no-imports" { how.imports = false }
        else if arg == "--allow-js" { how.allow_js = true }
        else if arg == "--json" { how.json = true }
        else if arg == "--no-resolve" { how.no_resolve = true }
        else if arg == "--root" { how.root = args[i].clone(); i += 1 }
        else if arg == "--type-root" { how.type_roots.push(args[i].clone()); i += 1 }
        else if arg == "--types" { how.types.push(args[i].clone()); i += 1 }
        else if arg == "--condition" { how.conditions.push(args[i].clone()); i += 1 }
        else if arg == "--suffix" { how.suffixes.push(args[i].clone()); i += 1 }
        else if arg == "--no-suffix" { how.suffixes.push("") }
        else if arg == "--merged-root" { how.root_dirs.push(args[i].clone()); i += 1 }
        else if arg == "--out-dir" { how.out_dir = args[i].clone(); i += 1 }
        else if arg == "--declaration-dir" { how.declaration_dir = args[i].clone(); i += 1 }
        else if arg == "--source-dir" { how.source_dir = args[i].clone(); i += 1 }
        else if arg == "--config-dir" { how.config_dir = args[i].clone(); i += 1 }
        else if arg == "--paths-dir" { how.paths_dir = args[i].clone(); i += 1 }
        else if arg == "--alias" { let list = how.aliases.lookup(args[i]) ?? []; list.push(args[i + 1].clone()); how.aliases.insert(args[i].clone(), list); i += 2 }
        else { paths.push(arg) }
    }
    how.names = true
    how.emit_declarations = true
    let program = if config.is_empty() { tsbl.modules.load_program(paths, how)? } else {
        let project = tsbl.config.load(config, how.config_dir, true)?
        how.mappers = project.mappers.clone()
        how.emit.rewrite_extensions = project.flags.lookup("--rewriteRelativeImportExtensions") ?? false
        // Never start a command from a fixture. Only the local harness mapper may run.
        let allowed = true
        for at in 0..how.mappers.mappers.len() {
            let cmd = how.mappers.mappers[at].exec.clone()
            if cmd.len() != 1 || cmd[0] != "compiler-test-mapper" { allowed = false }
            how.mappers.mappers[at].exec = [mapper.clone()]
        }
        let setting = tsbl.mappers.Setting {
            config, allowed, options: tsbl.config.options_json(project.values, project.flags, project.aliases, how.config_dir)
        }
        let loaded = tsbl.mappers.load_mapped(paths, how, setting)?
        loaded.program
    }
    let files = program.files
    if isolated {
        for at in 0..files.len() {
            options.only_file = files[at].path.clone()
            let output = tsbl.declarations.emit_portable(files, program.layout.clone(), options)
            std.sys.Stdio.write_out("${files[at].path}\n${bom}${output[at].text}$MARK")?
        }
        return
    }
    let made = tsbl.declarations.emit_portable(files, move program.layout, options)
    let at: u64 = 0
    while at < files.len() { std.sys.Stdio.write_out("${files[at].path}\n${bom}${made[at].text}$MARK")?; at += 1 }
}
'''


def needed_sources():
    """The source files of the declarations namespace and of every namespace they mention."""
    files = collections.defaultdict(list)
    for path in sorted((ROOT / 'src').glob('*.blood')):
        text = path.read_text()
        if own := re.search(r'^namespace tsbl\.(\w+)$', text, re.M):
            files[own[1]].append((path, text))
    found, waiting = [], ['declarations', 'config']
    seen = set(waiting)
    while waiting:
        for path, text in files[waiting.pop()]:
            found.append(path)
            mentioned = set(re.findall(r'\btsbl\.(\w+)\.', text)) & files.keys()
            waiting += mentioned - seen
            seen |= mentioned
    return found


def build(package):
    """Builds the driver in `package`, an empty directory."""
    source = package / 'src'
    source.mkdir()
    for path in needed_sources():
        shutil.copy(path, source)
    (source / 'main.blood').write_text(MAIN)
    (package / 'package.blood').write_text('Package { name: "declmain", entry: "declmain.main" }\n')
    subprocess.run(['blood', 'load', '.'], cwd=package, check=True, stdout=subprocess.DEVNULL)
    subprocess.run(['blood', 'build', '--release', '-o', 'declarations'], cwd=package, check=True)
    return package / 'declarations'


def normal(text):
    text = re.sub(r'\n?//# sourceMappingURL=[^\n]*\s*$', '', text.replace('\r\n', '\n'))
    return text.rstrip('\n')


def stem(name):
    name = os.path.basename(name.replace('\\', '/'))
    return re.sub(r'(\.d)?\.[cm]?[tj]sx?$', '', name)


def flags(options):
    off = lambda name: options.get(name, '').lower().strip(' ;') == 'false'
    on = lambda name: options.get(name, '').lower().strip(' ;') == 'true'
    result = []
    if off('strictnullchecks') or off('strict') and not on('strictnullchecks'):
        result.append('--no-strict-nulls')
    if on('exactoptionalpropertytypes'):
        result.append('--exact-optional')
    if on('stripinternal'):
        result.append('--strip-internal')
    return result


def baselines(pattern):
    base = TESTDATA / 'baselines/reference'
    for path in sorted(p for suite in ('compiler', 'conformance') for p in (base / suite).rglob('*.js')):
        label = str(path.relative_to(base))
        if not re.search(pattern, label):
            continue
        text = path.read_bytes().decode('utf-8', 'surrogateescape').replace('\r\n', '\n')
        text = text.split('\n//// [DtsFileErrors]')[0]
        # These lines delimit outputs from the harness's second, noCheck
        # emit. They are neither source text nor part of a declaration.
        text = re.sub(r'^!!!! File [^\n]+ missing from original emit, but present in noCheck emit\n', '', text, flags=re.M)
        marks = list(SECTION.finditer(text))
        sections = [(m[1], text[m.end():(marks[i + 1].start() if i + 1 < len(marks) else len(text))]) for i, m in enumerate(marks)]
        case = sections.pop(0)[0] if sections and sections[0][0].startswith('tests/cases/') else ''
        fixture = TESTDATA / case
        options = {}
        if case and fixture.is_file():
            options = {k.lower(): v for k, v in OPTION.findall(fixture.read_bytes().decode('utf-8', 'replace'))}
        variant = re.search(r'\(([^()]*=[^()]*)\)\.js$', path.name)
        if variant:
            options.update(part.split('=', 1) for part in variant[1].lower().split(',') if '=' in part)
        # Inputs come first. Without the fixture, an emitted .js has the stem of an earlier TypeScript input.
        known = max(1, sum(k.lower() == 'filename' for k, _ in OPTION.findall(fixture.read_bytes().decode('utf-8', 'replace')))) if case and fixture.is_file() else 0
        # TypeScript consumes the project config before printing its input
        # sections. Match the actual virtual files, so the first declaration
        # cannot be mistaken for an input when the config is absent.
        roots = set()
        if known > 1 and any(re.search(r'\.d\.[cm]?ts$', n) for n, _ in sections):
            text = decode(fixture.read_bytes())
            try:
                test = parse(text, fixture.name)
                units = test.units
                if units and len(units) <= len(sections) and all(
                    posixpath.basename(name.replace('\\', '/')) == posixpath.basename(section.replace('\\', '/'))
                    for (name, _), (section, _) in zip(units, sections)
                ):
                    known = len(units)
                    settings = next((s for name, s in upstream().configurations(text)
                                     if name == (variant[1] if variant else '')), None)
                    if settings is not None:
                        roots = {name for name, _ in compilation(upstream(), test, settings).roots}
            except (HarnessError, ValueError):
                pass
        if known > len(sections):
            known = 0
        candidates = sections[:known] if known else sections
        if roots:
            # When only one of several same-named inputs emits a file,
            # pair project roots before their dependencies.
            # A portability diagnostic withholds that file's declaration.
            # The JS baseline drops directory names, but its companion
            # diagnostics retain them. Keep every expected output.
            withheld = set()
            errors = path.with_suffix('.errors.txt')
            if errors.is_file() and len(set(n for n, _ in candidates)) < len(candidates):
                withheld = {posixpath.normpath(n) for n in re.findall(
                    r'^(.+?)\(\d+,\d+\): error TS(?:2742|2883):', errors.read_text(errors='replace'), re.M)}
            def priority(entry):
                name = units[entry[0]][0]
                return posixpath.normpath(name) in withheld, name not in roots
            candidates = [pair for _, pair in sorted(enumerate(candidates), key=priority)]
        inputs = [(n, t) for n, t in candidates if SOURCE.search(n)]
        seen, sources = set(), []
        for name, body in inputs:
            if not known and re.search(r'\.[cm]?jsx?$', name) and stem(name) in seen:
                continue
            seen.add(stem(name))
            sources.append((name, body))
        pending = collections.defaultdict(list)
        for name, body in sections[known:]:
            if re.search(r'\.d\.[cm]?ts$', name) and stem(name) in seen:
                pending[stem(name)].append(body)
        for name, body in sources:
            if pending[stem(name)]:
                yield {'case': label, 'file': name, 'files': len(sources), 'source': body, 'flags': flags(options),
                       'fixture': case if case and fixture.is_file() else None, 'variant': variant[1] if variant else '',
                       'expected': pending[stem(name)].pop(0)}


def references(pattern, jobs):
    base = TESTDATA / 'tests/cases'
    cache = ROOT / '.cache/declarations-reference'

    def one(path):
        label = str(path.relative_to(base))
        text = path.read_bytes().decode('utf-8-sig', 'surrogateescape')
        options = {k.lower(): v for k, v in OPTION.findall(text)}
        if 'filename' in options:
            return None
        entry = cache / (hashlib.sha256((path.name + '\0' + ('exact' if 'exactoptionalpropertytypes' in options else '') + text).encode('utf-8', 'surrogateescape')).hexdigest() + '.json')
        chosen = flags(options)
        if entry.exists():
            expected = json.loads(entry.read_text())
        else:
            with tempfile.TemporaryDirectory() as work:
                target = Path(work, path.name)
                target.write_bytes(text.encode('utf-8', 'surrogateescape'))
                command = [TSC, '--ignoreConfig', '--declaration', '--emitDeclarationOnly', '--module', 'esnext', '--target', 'esnext',
                           '--jsx', 'preserve', '--pretty', 'false', *(['--strictNullChecks', 'false'] if '--no-strict-nulls' in chosen else []),
                           *(['--exactOptionalPropertyTypes'] if '--exact-optional' in chosen else []),
                           *(['--stripInternal'] if '--strip-internal' in chosen else []), './' + path.name]
                try:
                    run = subprocess.run(command, cwd=work, capture_output=True, timeout=60)
                except subprocess.TimeoutExpired:
                    return None
                out = target.with_suffix('.d.ts')
                expected = {'text': out.read_bytes().decode('utf-8', 'surrogateescape') if out.is_file() else None,
                            'syntax': bool(re.search(rb'error TS1\d{3}:', run.stdout))}
            cache.mkdir(parents=True, exist_ok=True)
            partial = entry.with_suffix(f'.{os.getpid()}.tmp')
            partial.write_text(json.dumps(expected))
            partial.replace(entry)
        if expected['text'] is None:
            return None
        return {'case': label, 'file': path.name, 'files': 1, 'source': text, 'flags': chosen, 'expected': expected['text'],
                'syntax': expected['syntax']}

    paths = [p for suite in ('compiler', 'conformance') for p in sorted((base / suite).rglob('*'))
             if p.is_file() and p.suffix in ('.ts', '.tsx') and not p.name.endswith('.d.ts') and re.search(pattern, str(p.relative_to(base)))]
    with ThreadPoolExecutor(jobs) as pool:
        yield from (row for row in pool.map(one, paths) if row)


def command(binary, row):
    return [str(binary), *row['flags']]


def source_name(row):
    # A declaration can name one of its own exports through import("./module").
    return '--file=/' + posixpath.basename(row['file'].replace('\\', '/'))


def judge(row, output):
    actual = output.decode('utf-8', 'surrogateescape')
    return {**row, 'status': 'identical' if normal(actual) == normal(row['expected']) else 'mismatch', 'actual': actual}


def evaluate(binary, row):
    with tempfile.TemporaryDirectory() as work:
        path = Path(work, 'input')
        path.write_bytes(row['source'].encode('utf-8', 'surrogateescape'))
        try:
            run = subprocess.run([*command(binary, row), source_name(row), path], capture_output=True, timeout=LIMIT)
        except subprocess.TimeoutExpired:
            return {**row, 'status': 'timeout'}
    if run.returncode:
        return {**row, 'status': 'crash', 'actual': run.stderr.decode(errors='replace')[-400:]}
    return judge(row, run.stdout)


def evaluate_all(binary, rows, pool):
    """Gives the driver many sources at a time, joined in one file. When a batch fails in any way,
    each source is run again in a process of its own, so a crash or timeout counts for one file."""
    alike = collections.defaultdict(list)
    for i, row in enumerate(rows):
        alike[tuple(command(binary, row))].append(i)

    def batch(job):
        head, group = job
        sources = [rows[i]['source'].encode('utf-8', 'surrogateescape') for i in group]
        # The driver decodes a physical file before splitting it. Keep
        # byte-order marks at offset zero and delimiters out of the input.
        if any(data.startswith((b'\xff\xfe', b'\xfe\xff', b'\xef\xbb\xbf')) or MARK in data for data in sources):
            return [(i, evaluate(binary, rows[i])) for i in group]
        with tempfile.NamedTemporaryFile() as joined:
            joined.write(MARK.join(sources))
            joined.flush()
            try:
                run = subprocess.run([*head, '--joined', *(source_name(rows[i]) for i in group), joined.name], capture_output=True, timeout=LIMIT)
                outputs = run.stdout.split(MARK)
                if run.returncode == 0 and len(outputs) == len(group) + 1:
                    return [(i, judge(rows[i], output)) for i, output in zip(group, outputs)]
            except subprocess.TimeoutExpired:
                pass
        return [(i, evaluate(binary, rows[i])) for i in group]

    batches = [(head, group[k:k + 25]) for head, group in alike.items() for k in range(0, len(group), 25)]
    done = dict(pair for part in pool.map(batch, batches) for pair in part)
    return [done[i] for i in range(len(rows))]


@functools.cache
def upstream():
    return Upstream(TESTDATA.parent)


def program_flags(test, options, disk):
    """The driver's arguments for a configuration of upstream's harness."""
    result = []
    if options.get('emitBOM') is True:
        result.append('--bom')
    if options.get('noLib') is True or 'lib' in options:
        result.append('--no-lib')
        if options.get('noLib') is not True:
            libraries = options['lib']
            for name in libraries.split(',') if isinstance(libraries, str) else libraries or []:
                if name.strip():
                    result += ['--lib', name.strip()]
    elif target := re.fullmatch(r'core.ScriptTargetES(\d+)', str(options.get('target'))):
        result += ['--target', target[1]]
    if options.get('strictNullChecks', options.get('strict')) is False:
        result.append('--no-strict-nulls')
    for key, option in [('noImplicitAny', '--implicit-any'), ('noImplicitThis', '--implicit-this'), ('strictFunctionTypes', '--loose-functions')]:
        if options.get(key, options.get('strict')) is False:
            result.append(option)
    if options.get('exactOptionalPropertyTypes') is True:
        result.append('--exact-optional')
    if options.get('stripInternal') is True:
        result.append('--strip-internal')
    if options.get('removeComments') is True:
        result.append('--remove-comments')
    # Values are names from upstream's Go sources, such as core.ModuleKindNode16.
    kind = lambda name: re.sub(r'^core\.(?:ModuleResolutionKind|ModuleKind)', '', str(options.get(name) or ''))
    node = ('node16', 'node18', 'node20', 'nodenext')
    module = kind('module').lower()
    resolution = kind('moduleResolution').lower() or module
    if resolution in node:
        result.append('--node')
        if resolution != 'nodenext':
            result.append('--node16')
    if module in node:
        result.append('--node-module')
    if module == 'commonjs':
        result.append('--commonjs')
    if options.get('allowArbitraryExtensions') is True:
        result.append('--arbitrary-extensions')
    if str(options.get('checkOrder', '')).lower().endswith('typesfirst'):
        result.append('--types-first')
    if str(options.get('jsx') or '').lower().endswith('preserve'):
        result.append('--preserve-jsx')
    if options.get('allowImportingTsExtensions') is True or options.get('rewriteRelativeImportExtensions') is True:
        result.append('--ts-extensions')
    if options.get('resolvePackageJsonExports') is False:
        result.append('--no-exports')
    if options.get('resolvePackageJsonImports') is False:
        result.append('--no-imports')
    if options.get('allowJs', options.get('checkJs')) is True:
        result.append('--allow-js')
    if options.get('resolveJsonModule') is not False:
        result.append('--json')
    if options.get('noResolve') is True:
        result.append('--no-resolve')
    base = posixpath.dirname(rooted(test.config[0], test.directory)) if test.config else test.directory
    for name in options.get('typeRoots') or []:
        result += ['--type-root', disk(rooted(name, base))]
    for name in options.get('types') or []:
        result += ['--types', name]
    for name in options.get('customConditions') or []:
        result += ['--condition', name]
    for name in options.get('moduleSuffixes') or []:
        # An argument can't be empty.
        result += ['--suffix', name] if name else ['--no-suffix']
    for name in options.get('rootDirs') or []:
        result += ['--merged-root', disk(rooted(name, base))]
    # These let a package import itself through the output that its package.json names.
    for option, flag in (('outDir', '--out-dir'), ('declarationDir', '--declaration-dir'), ('rootDir', '--source-dir')):
        if options.get(option):
            result += [flag, disk(rooted(options[option], base))]
    if test.config or options.get('types'):
        result += ['--config-dir', disk(base)]
    paths = options.get('paths')
    if isinstance(paths, dict):
        result += ['--paths-dir', disk(base)]
        for pattern, targets in paths.items():
            for target in targets if isinstance(targets, list) else []:
                result += ['--alias', pattern, target]
    return result


def lay_out(rows, work):
    """Writes the files of one configuration below `work`. Returns the driver's arguments and, for each
    row, the path of its input, or None if the harness port can't represent the fixture."""
    fixture = rows[0]['fixture']
    if not fixture:
        return None
    try:
        text = decode((TESTDATA / fixture).read_bytes())
        test = parse(text, os.path.basename(fixture))
        settings = next((s for name, s in upstream().configurations(text) if name == rows[0]['variant']), None)
        if settings is None:
            return None
        compiled = compilation(upstream(), test, settings)
        disk, _ = materialize(test, TESTDATA / 'tests/lib', work)
    except (HarnessError, OSError, ValueError):
        return None
    roots = [rooted(name, test.directory) for name, _ in compiled.roots] + ['/.lib/' + f for f in compiled.lib_files]
    roots = [disk(r) for r in dict.fromkeys(roots) if re.search(r'\.[cm]?[tj]sx?$', r)]
    arguments = ['--root', work, *program_flags(test, compiled.options, disk), *roots]
    if test.config and '"contentMappers"' in test.config[1] and str(settings.get('runexternalcode', '')).lower() == 'true':
        commands = content_mappers.install(Path(work) / '.harness-mappers')
        arguments += ['--mapper-config', disk(rooted(test.config[0], test.directory)), str(Path(commands, 'compiler-test-mapper'))]
    if str(settings.get('checkorder', '')).lower() == 'isolated':
        arguments.insert(0, '--isolated')
    elif str(settings.get('checkorder', '')).lower() == 'editorfirst':
        arguments.insert(0, '--editor-first')
    if not roots or any('\n' in a or not a for a in arguments):
        return None
    units = [(os.path.basename(name.replace('\\', '/')), content.replace('\r\n', '\n').strip(), disk(rooted(name, test.directory)))
             for name, content in test.units]
    inputs = []
    for row in rows:
        name = os.path.basename(row['file'].replace('\\', '/'))
        hit = next((u for u in units if u[:2] == (name, row['source'].strip())), None)
        if hit:
            units.remove(hit)
        inputs.append(hit and hit[2])
    return arguments, inputs


def run_programs(binary, programs, work):
    """The driver's output for each program as {path: text}, or a status where it failed."""
    listing = Path(work, 'programs')
    listing.write_bytes('\n\n'.join('\n'.join(p) for p in programs).encode('utf-8', 'surrogateescape'))
    try:
        run = subprocess.run([str(binary), '--programs', listing], capture_output=True, timeout=LIMIT, cwd=work)
    except subprocess.TimeoutExpired:
        run = None
    parts = run.stdout.split(PROGRAM) if run else []
    if run and run.returncode == 0 and len(parts) == len(programs) + 1:
        files = [[part.partition(b'\n') for part in text.split(MARK)[:-1]] for text in parts[:-1]]
        return [{path.decode('utf-8', 'surrogateescape'): text for path, _, text in program} for program in files]
    if len(programs) > 1:
        # A crash or timeout counts for one program.
        return [result for p in programs for result in run_programs(binary, [p], work)]
    return [{'status': 'crash', 'actual': run.stderr.decode(errors='replace')[-400:]} if run else {'status': 'timeout'}]


def evaluate_programs(binary, rows, pool):
    groups = collections.defaultdict(list)
    for i, row in enumerate(rows):
        groups[row['case']].append(i)
    groups = list(groups.values())
    upstream()

    def batch(some):
        done = {}
        with tempfile.TemporaryDirectory() as work:
            # The loader resolves symbolic links, so the root must not contain any.
            work = os.path.realpath(work)
            made = []
            for k, group in enumerate(some):
                root = Path(work, str(k))
                root.mkdir()
                plan = lay_out([rows[i] for i in group], str(root))
                if plan:
                    made.append((group, *plan))
            results = run_programs(binary, [arguments for _, arguments, _ in made], work) if made else []
            for (group, _, inputs), result in zip(made, results):
                for i, path in zip(group, inputs):
                    if 'status' in result:
                        done[i] = {**rows[i], **result, 'mode': 'program'}
                    elif path in result:
                        done[i] = {**judge(rows[i], result[path]), 'mode': 'program'}
        return done

    done = {}
    for part in pool.map(batch, [groups[k:k + 25] for k in range(0, len(groups), 25)]):
        done.update(part)
    rest = [i for i in range(len(rows)) if i not in done]
    done.update(zip(rest, evaluate_all(binary, [rows[i] for i in rest], pool)))
    print(f'{len(rows) - len(rest)} files checked as part of their program, {len(rest)} alone')
    return [done[i] for i in range(len(rows))]


def pair(rows):
    """Outputs of same-named files in different directories are listed in program order, not input
    order, and without their directory. Such a group is compared as a set of files."""
    groups = collections.defaultdict(list)
    for row in rows:
        groups[row['case'], stem(row['file'])].append(row)
    for group in groups.values():
        for row in group:
            if row['status'] == 'mismatch':
                other = next((o for o in group if o['status'] == 'mismatch' and normal(o['expected']) == normal(row['actual'])), None)
                if other:
                    row['expected'], other['expected'] = other['expected'], row['expected']
                    row['status'] = 'identical'
    return rows


def statements(text):
    return re.split(r'\n(?=\S)', normal(text))


def percent(matched, total):
    value = f'{100 * matched / total:.1f}%'
    return '<100%' if matched < total and value == '100.0%' else value


def summarize(title, rows):
    if not rows:
        return
    counts = collections.Counter(r['status'] for r in rows)
    matched = total = 0
    for row in rows:
        want = collections.Counter(statements(row['expected']))
        total += want.total()
        if row['status'] in ('identical', 'mismatch'):
            matched += (want & collections.Counter(statements(row['actual']))).total()
    rest = {k: v for k, v in counts.items() if k != 'identical'}
    print(f"{title}: {counts['identical']}/{len(rows)} files identical ({percent(counts['identical'], len(rows))}), "
          f'{matched}/{total} top-level lines or blocks present ({percent(matched, total)}) {json.dumps(rest)}')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--binary', type=Path, help='use this driver instead of building one')
    parser.add_argument('--only', default='', help='regular expression selecting cases by path')
    parser.add_argument('--reference', action='store_true', help='also compare with the npm release')
    parser.add_argument('--skip-baselines', action='store_true', help='with --reference: only the npm release')
    parser.add_argument('--show', type=int, default=0, help='print this many diffs')
    parser.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument('--single', action='store_true', help='give baselines to the single-file API too')
    parser.add_argument('--log', type=Path, help='write one JSON record per file here')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as package:
        run(args, (args.binary or build(Path(package))).resolve())


def run(args, binary):
    groups = {} if args.skip_baselines else {'Upstream baselines': list(baselines(args.only))}
    if args.reference:
        assert subprocess.check_output([TSC, '--version']).strip() == b'Version 7.1.2'
        groups['Reference compiler, single-file fixtures'] = list(references(args.only, args.jobs))
    everything = []
    with ThreadPoolExecutor(args.jobs) as pool:
        for title, rows in groups.items():
            whole = title == 'Upstream baselines' and not args.single
            rows = pair((evaluate_programs if whole else evaluate_all)(binary, rows, pool))
            summarize(title, rows)
            script = [r for r in rows if re.search(r'jsx?$', r['file'])]
            typed = [r for r in rows if r not in script] if script else rows
            summarize('  TypeScript, one file', [r for r in typed if r['files'] == 1])
            summarize('  TypeScript, several files', [r for r in typed if r['files'] > 1])
            summarize('  JavaScript', script)
            everything += [{**r, 'group': title} for r in rows]
    if args.log:
        args.log.write_text(''.join(json.dumps(r) + '\n' for r in everything))
    failed = [r for r in everything if r['status'] != 'identical']
    for row in failed[:args.show]:
        print(f"\n=== {row['case']} {row['file']} {row['status']}")
        print('\n'.join(difflib.unified_diff(normal(row['expected']).split('\n'), normal(row.get('actual', '')).split('\n'), 'expected', 'actual', lineterm='')))
    sys.exit(bool(failed) or not everything)


if __name__ == '__main__':
    main()
