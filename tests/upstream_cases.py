"""Python port of the parts of TypeScript 7.1.2's compiler test harness that decide what is compiled.

Sources of truth, all under .cache/upstream/tsc/internal:
  testrunner/test_case_parser.go     file directives, virtual files, symlinks
  testrunner/compiler_runner.go      root selection, skipped tests, baseline names
  testutil/harnessutil/harnessutil.go  configuration variants, unsupported options
  tsoptions/tsconfigparsing.go       files/include/exclude/extends of virtual tsconfigs
  testutil/tsbaseline/*.go           baseline layout and path cleanup
Tables (options, enum values, skipped tests) are read from the Go sources rather than copied.
Text uses surrogateescape so that invalid UTF-8 in fixtures survives unchanged.
"""
from dataclasses import dataclass, field
from pathlib import Path
import itertools, json, posixpath, re

SRC = '/.src'

class HarnessError(Exception):
    """The port cannot represent this case. Always reported as a gap, never as a pass."""

# Go's \s and \w are ASCII only, and its \s excludes \v.
OPTION = re.compile(r'^/{2}[\t\n\f\r ]*@([0-9A-Za-z_]+)[\t\n\f\r ]*:[\t\n\f\r ]*([^\r\n]*)', re.M)
LINK = re.compile(r'^/{2}[\t\n\f\r ]*@link[\t\n\f\r ]*:[\t\n\f\r ]*([^\r\n]*)[\t\n\f\r ]*->[\t\n\f\r ]*([^\r\n]*)', re.M)
LINE = re.compile(r'\r?\n')
TS_FILE = re.compile(r'\.tsx?$')

def decode(data):
    """vfs/internal.decodeBytes: honour UTF-16 BOMs, drop a UTF-8 BOM."""
    for bom, codec in ((b'\xff\xfe', 'utf-16-le'), (b'\xfe\xff', 'utf-16-be')):
        if data.startswith(bom): return data[2:].decode(codec, 'replace')
    return data.removeprefix(b'\xef\xbb\xbf').decode('utf-8', 'surrogateescape')

def rooted(name, directory=SRC):
    name = name.replace('\\', '/')
    if not name.startswith('/') and not re.match(r'[A-Za-z]:/', name): name = directory + '/' + name
    drive, path = (name[:2], name[2:]) if name[1:2] == ':' else ('', name)
    return drive + '/' + posixpath.normpath(path).lstrip('/')

PREFIXES = {'/.ts/': '', '/.lib/': '', '/.src/': '', 'bundled:///libs/': '',
            'file:///./ts/': 'file:///', 'file:///./lib/': 'file:///', 'file:///./src/': 'file:///'}
PREFIX = re.compile('|'.join(map(re.escape, PREFIXES)))
def clean(text):
    """tsbaseline.removeTestPathPrefixes"""
    return PREFIX.sub(lambda m: PREFIXES[m[0]], text)

class Upstream:
    def __init__(self, tsc):
        source = tsc/'internal'
        self.data = tsc/'testdata'
        read = lambda path: (source/path).read_text()
        runner = read('testrunner/compiler_runner.go')
        self.skipped = set(re.findall(r'^\t"([^"]+)",$', re.search(r'var skippedTests = .*?\n}', runner, re.S)[0], re.M))
        self.vary = set(re.findall(r'^\t"(\w+)",$', read('testrunner/options_generated.go'), re.M))
        self.vary |= set(re.findall(r's\.Add\("(\w+)"\)', runner))
        declarations = read('tsoptions/declarations_generated.go')
        maps = {name: dict(re.findall(r'\{Key: "([^"]+)", Value: ([^}]+)\}', body)) for name, body in
                re.findall(r'^var (\w+) = collections\.NewOrderedMapFromList(.*?)^}\)', declarations, re.M | re.S)}
        enums = {option: maps[name] for option, name in re.findall(
            r'"(\w+)":\s+(\w+),', re.search(r'var commandLineOptionEnumMap = .*?\n}', declarations, re.S)[0])}
        harness = read('testutil/harnessutil/harnessutil.go')
        option = re.compile(r'\bName:\s+"(\w+)",\s+Kind:\s+(?:tsoptions\.)?CommandLineOptionType(\w+)')
        self.compiler, self.harness = {}, {}
        extra, only = harness.split('var harnessCommandLineOptions', 1)
        start = declarations.index('var commonOptionsWithBuild')
        end = declarations.index('var commandLineOptionElements')
        for table, text in ((self.compiler, declarations[start:end] + extra), (self.harness, only)):
            for name, kind in option.findall(text):
                values = {'true': True, 'false': False} if kind == 'Boolean' else enums[name] if kind == 'Enum' else None
                table.setdefault(name.lower(), (name, kind, values))
        self.paths = set(re.findall(r'\bName:\s+"(\w+)",(?:(?!\bName:).)*?PathKind:\s+CommandLineOptionPathKind(?:File|Directory),', declarations, re.S))
        assert {'outDir', 'baseUrl', 'typeRoots'} <= self.paths
        assert len(self.skipped) > 40 and len(self.vary) > 90 and len(self.compiler) > 100 and len(self.harness) > 10
        assert self.compiler['target'][2]['es6'] == self.compiler['target'][2]['es2015']

    def enumerate(self, suite):
        return sorted(p for p in (self.data/'tests/cases'/suite).rglob('*') if p.is_file() and TS_FILE.search(p.name))

    def value(self, option, text):
        entry = self.compiler.get(option) or self.harness.get(option)
        if not entry: raise HarnessError(f"unknown option '{option}'")
        if entry[2] is None: return text
        if text.lower() not in entry[2]: raise HarnessError(f"unknown value '{text}' for option '{option}'")
        return entry[2][text.lower()]

    def arguments(self, options, disk):
        """Command line text of each option, or None if it has none. disk maps virtual paths."""
        result = {'noErrorTruncation': 'true', 'skipDefaultLibCheck': 'true'}
        for name, value in options.items():
            _, kind, values = self.compiler[name.lower()]
            if kind == 'Enum': value = next(text for text, v in values.items() if v == value)
            elif kind == 'Object': value = None
            elif isinstance(value, bool): value = str(value).lower()
            elif name in self.paths: value = ','.join(map(disk, value)) if isinstance(value, list) else disk(value)
            elif isinstance(value, list): value = ','.join(map(str, value))
            result[name] = value if value is None else str(value)
        return result

    def split_values(self, option, text):
        """harnessutil.splitOptionValues"""
        entries = [s.strip() for s in text.split(',') if s.strip()]
        if not entries: return []
        variations = {}
        for entry in entries:
            if entry != '*' and entry[0] not in '-!': variations.setdefault(self.value(option, entry), entry)
        if '*' in entries:
            for entry in self.compiler.get(option, (0, 0, None))[2] or (): variations.setdefault(self.value(option, entry), entry)
        for entry in entries:
            if entry[0] in '-!':
                try: variations.pop(self.value(option, entry[1:]), None)
                except HarnessError: pass # Upstream ignores exclusions of removed values.
        if not variations: raise HarnessError(f"option '{option}' has no variations")
        return list(variations.values())

    def configurations(self, text):
        """Return [(baseline description, {option: value})]."""
        settings = {m[1].lower(): m[2].strip().removesuffix(';') for m in OPTION.finditer(text)}
        fixed, varying = {}, []
        for option, value in sorted(settings.items()):
            if option not in self.vary:
                fixed[option] = value
                continue
            values = self.split_values(option, value)
            if len(values) == 1: fixed[option] = values[0]
            elif values: varying.append([(option, v) for v in values])
        if not varying: return [('', fixed)]
        return [(','.join(f'{k}={v.lower()}' for k, v in combo), {**fixed, **dict(combo)})
                for combo in itertools.product(*varying)]

@dataclass
class Test:
    """One fixture's virtual file system. Files are (name as written, content)."""
    units: list
    symlinks: dict
    directory: str
    config: tuple = None

@dataclass
class Compilation:
    roots: list
    others: list
    config: tuple
    options: dict          # merged tsconfig and directive options, canonical name -> value
    lib_files: list = field(default_factory=list)

def parse(text, filename):
    """ParseTestFilesAndSymlinks, without the fourslash-only paths."""
    units, symlinks, directory = [], {}, ''
    current, content = '', ''
    for line in LINE.split(text):
        if m := LINK.search(line):
            symlinks[m[2].strip()] = m[1].strip()
            continue
        m = OPTION.search(line)
        if not m:
            content += ('\n' if content else '') + line
            continue
        name, value = m[1].lower(), m[2].strip()
        if name == 'currentdirectory': directory = value
        if name == 'symlink' and current:
            symlinks.update({link.strip(): current for link in value.split(',') if link.strip()})
        if name == 'filename':
            if current: units.append((current, content))
            current, content = value, ''
    if not units and not current: current = filename
    units.append((current, content))
    test = Test(units, symlinks, rooted(directory) if directory else SRC)
    for i, (name, _) in enumerate(units):
        if posixpath.basename(name.replace('\\', '/')).lower() in ('tsconfig.json', 'jsconfig.json'):
            test.config = units.pop(i)
            break
    return test

def parse_jsonc(text):
    """Parse a config like the compiler does: comments, trailing commas and recoverable syntax errors."""
    tokens = re.findall(r'//[^\r\n]*|/\*.*?(?:\*/|\Z)|("(?:[^"\\\r\n]|\\.)*"|[{}\[\],:]|[^\s{}\[\],:"/]+)', text, re.S)
    tokens = [t for t in tokens if t]
    i = 0
    def peek(): return tokens[i] if i < len(tokens) else None
    def value():
        nonlocal i
        token = peek()
        i += 1
        if token == '{':
            result = {}
            while peek() not in ('}', None):
                if peek() == ',': i += 1; continue
                key = value()
                if peek() == ':':
                    i += 1
                    if isinstance(key, str): result[key] = value()
            i += 1
            return result
        if token == '[':
            result = []
            while peek() not in (']', None):
                if peek() == ',': i += 1; continue
                result.append(value())
            i += 1
            return result
        try: return json.loads(token, strict=False)
        except (TypeError, ValueError): return None
    result = value() if tokens else {}
    return result if isinstance(result, dict) else {}

TS_GROUPS = [['.ts', '.tsx', '.d.ts'], ['.cts', '.d.cts'], ['.mts', '.d.mts']]
JS_GROUPS = [['.ts', '.tsx', '.d.ts', '.js', '.jsx'], ['.cts', '.d.cts', '.cjs'], ['.mts', '.d.mts', '.mjs']]
PACKAGES = r'(?!(?:node_modules|bower_components|jspm_packages)(?:/|$))'

def spec_pattern(spec, base, usage):
    """vfsmatch: translate an include or exclude glob to a regular expression over absolute paths."""
    drive, parts = re.match(r'(?:[A-Za-z]:)?', rooted(spec, base))[0], rooted(spec, base).split('/')[1:]
    if usage != 'exclude' and parts[-1] == '**': return None
    if not re.search(r'[.*?]', parts[-1]): parts += ['**', '*']
    pattern = re.escape(drive)
    for part in parts:
        if part == '**':
            pattern += '(?:/.+?)?' if usage == 'exclude' else f'(?:/{PACKAGES}[^/.][^/]*)*?'
            continue
        pattern += '/'
        if usage != 'exclude' and part[0] in '*?': pattern += PACKAGES + r'(?!\.)'
        star = '[^/]*' if usage == 'exclude' else r'(?:[^./]|\.(?!min\.js$))*'
        pattern += ''.join({'*': star, '?': '[^/]'}.get(c, re.escape(c)) for c in part)
    return re.compile(pattern + ('(?:$|/)' if usage == 'exclude' else '$'))

class ConfigParser:
    ORIGIN = object() # The key of the directory that inherited content mappers come from.

    def __init__(self, upstream, files):
        self.upstream, self.files = upstream, files

    def options(self, raw, base):
        result = {}
        raw = raw.get('compilerOptions')
        for key, value in (raw if isinstance(raw, dict) else {}).items():
            entry = self.upstream.compiler.get(key.lower())
            if not entry or value is None: continue
            name, kind, values = entry
            if kind == 'Boolean' and not isinstance(value, bool): continue
            if kind == 'Enum':
                if not isinstance(value, str) or value.lower() not in values: continue
                value = values[value.lower()]
            if name in self.upstream.paths:
                resolve = lambda v: v if v.startswith('${configDir}') else rooted(v, base)
                if isinstance(value, list): value = [resolve(v) for v in value if isinstance(v, str)]
                elif isinstance(value, str) and value: value = resolve(value)
                else: continue
            result[name] = value
        return result

    def extended(self, name, base):
        if name.startswith(('/', './', '../')):
            path = rooted(name, base)
            return next((p for p in (path, path + '.json') if p in self.files), None)
        while True:
            path = rooted('node_modules/' + name, base)
            candidates = [path, path + '.json', path + '/tsconfig.json']
            package = parse_jsonc(self.files.get(path + '/package.json', ''))
            scope = re.match(r'(?:@[^/]+/)?[^/]+', name)[0]
            exports = parse_jsonc(self.files.get(rooted('node_modules/' + scope, base) + '/package.json', '')).get('exports')
            for pattern, target in exports.items() if isinstance(exports, dict) else []:
                head, star, tail = pattern.partition('*')
                subpath = '.' + name[len(scope):]
                if isinstance(target, str) and (subpath == pattern or star and subpath.startswith(head) and subpath.endswith(tail)):
                    target = target.replace('*', subpath[len(head):len(subpath) - len(tail)])
                    candidates.insert(0, rooted(target, rooted('node_modules/' + scope, base)))
            if isinstance(package.get('tsconfig'), str): candidates.insert(0, rooted(package['tsconfig'], path))
            for p in candidates:
                if p in self.files: return p
            if base == '/': return None
            base = posixpath.dirname(base)

    def load(self, path, stack=()):
        raw = parse_jsonc(self.files[path])
        base = posixpath.dirname(path)
        own = self.options(raw, base)
        if path in stack: return raw, {}
        extends = raw.get('extends') or []
        inherited, options = {}, {}
        for name in [extends] if isinstance(extends, str) else extends:
            parent = self.extended(name, base) if isinstance(name, str) else None
            if not parent: continue
            parent_raw, parent_options = self.load(parent, (*stack, path))
            parent_base = posixpath.dirname(parent)
            for key in ('files', 'include', 'exclude'):
                if key not in raw and isinstance(parent_raw.get(key), list):
                    inherited[key] = [s if not isinstance(s, str) or s.startswith('${configDir}') else rooted(s, parent_base)
                                      for s in parent_raw[key]]
            if 'contentMappers' in parent_raw and 'contentMappers' not in raw:
                rebase = lambda s: s if not isinstance(s, str) or s.startswith('${configDir}') else rooted(s, parent_base)
                mappers = parent_raw['contentMappers']
                # The package is found from the config that names it. The key cannot come from a config.
                inherited[self.ORIGIN] = parent_raw.get(self.ORIGIN, parent_base)
                inherited['contentMappers'] = [
                    {**m, 'include': list(map(rebase, m['include']))} if isinstance(m, dict) and isinstance(m.get('include'), list) else m
                    for m in (mappers if isinstance(mappers, list) else [])]
            options.update(parent_options)
        return {**raw, **inherited}, {**options, **own}

    def parse(self, path):
        """Return (root file names, compiler options)."""
        raw, options = self.load(path)
        base = posixpath.dirname(path)
        substitute = lambda s: base + '/' + s[len('${configDir}'):].lstrip('/') if s.startswith('${configDir}') else s
        for name in self.upstream.paths & options.keys():
            value = options[name]
            options[name] = [rooted(substitute(v), base) for v in value] if isinstance(value, list) else rooted(substitute(value), base)
        specs = {}
        for key in ('files', 'include', 'exclude'):
            if isinstance(raw.get(key), list): specs[key] = [substitute(s) for s in raw[key] if isinstance(s, str)]
        if not isinstance(raw.get('exclude'), list):
            specs['exclude'] = [options[k] for k in ('outDir', 'declarationDir') if options.get(k)]
        if 'files' not in specs and 'include' not in specs: specs['include'] = ['**/*']
        groups = JS_GROUPS if options.get('allowJs', options.get('checkJs', False)) else TS_GROUPS
        mappers = raw.get('contentMappers')
        claims = {} # extension -> include patterns of its mappers, or None if one takes every file
        for mapper in mappers if isinstance(mappers, list) else []:
            if not isinstance(mapper, dict): continue
            extensions = mapper.get('extensions')
            if extensions is None:
                manifest = self.extended(str(mapper.get('package')) + '/package.json', raw.get(self.ORIGIN, base))
                package = parse_jsonc(self.files[manifest]) if manifest else {}
                for name in ('typescript', 'contentMapper', 'extensions'):
                    package = package.get(name) if isinstance(package, dict) else None
                extensions = package if isinstance(package, list) else None
            include = mapper.get('include')
            patterns = [p for s in include if isinstance(s, str) and (p := spec_pattern(substitute(s), base, 'include'))] if isinstance(include, list) else None
            for extension in extensions or []:
                if not isinstance(extension, str) or not extension.startswith('.') or re.search(r'[/\\]', extension): continue
                if re.search(r'\.(?:[cm]?[jt]s|[jt]sx|json)$', extension.lower()): continue # Built-in, so not registered.
                known = claims.get(extension, [])
                claims[extension] = None if patterns is None or known is None else known + patterns
        groups = groups + [[e] for e in claims]
        def claimed(file):
            """Whether a mapper takes the file, or it needs none."""
            found = [claims[e] for e in claims if file.endswith(e)]
            return not found or any(patterns is None or any(p.match(file) for p in patterns) for patterns in found)
        literal = [rooted(s, base) for s in specs.get('files', [])]
        includes = [p for s in specs.get('include', []) if (p := spec_pattern(s, base, 'include'))]
        excludes = [p for s in specs['exclude'] if (p := spec_pattern(s, base, 'exclude'))]
        matched = [f for f in self.files if any(p.match(f) for p in includes) and not any(p.match(f) for p in excludes)]
        flat = [e for group in groups for e in group]
        wild = {f for f in matched if f.endswith(tuple(flat)) and claimed(f)}
        def shadowed(file):
            for group in groups:
                extension = max((e for e in group if file.endswith(e)), key=len, default=None)
                if not extension: continue
                for higher in group[:group.index(extension)]:
                    if higher == '.d.ts' and extension in ('.js', '.jsx'): continue
                    if file[:-len(extension)] + higher in wild.union(literal): return True
            return False
        json_specs = [p for s in specs.get('include', []) if s.endswith('.json') and (p := spec_pattern(s, base, 'include'))]
        jsons = {f for f in matched if f.endswith('.json') and any(p.match(f) for p in json_specs)}
        return {*literal, *(f for f in wild if not shadowed(f)), *jsons}, options

def compilation(upstream, test, settings):
    """newCompilerTest and CompileFilesEx: choose roots and merge options."""
    files = {rooted(name, test.directory): content for name, content in test.units}
    options = {}
    if test.config:
        path = rooted(test.config[0], test.directory)
        names, options = ConfigParser(upstream, {path: test.config[1], **files}).parse(path)
        roots = [u for u in test.units if rooted(u[0], test.directory) in names]
        others = [u for u in test.units if rooted(u[0], test.directory) not in names]
    else:
        last = test.units[-1]
        if settings.get('noimplicitreferences') or 'require(' in last[1] or re.search(r'reference[\t\n\f\r ]path', last[1]):
            roots, others = [last], test.units[:-1]
        else: roots, others = list(test.units), []
    result = Compilation(roots, others, test.config, options)
    for key, text in settings.items():
        if key == 'typescriptversion': continue
        entry = upstream.compiler.get(key)
        value = upstream.value(key, text)
        if entry and entry[0] in upstream.paths:
            value = [rooted(v.strip(), test.directory) for v in text.split(',')] if entry[1] == 'List' else rooted(text, test.directory)
        if entry: options[entry[0]] = value
        elif key == 'libfiles': result.lib_files = [s.strip() for s in text.split(',') if s.strip()]
    if options.get('noLib') is not True: result.lib_files = [f for f in result.lib_files if f != 'lib.d.ts']
    return result

def unsupported(options):
    """SkipUnsupportedCompilerOptions: why upstream itself does not run a configuration."""
    for name, values in (('module', ('UMD', 'System', 'AMD')), ('moduleResolution', ('Node10', 'Classic')), ('target', ('ES5',))):
        value = str(options.get(name))
        if re.sub(r'^core\.(ModuleResolutionKind|ModuleKind|ScriptTarget)', '', value) in values: return f'{name} {value}'
    for name in ('esModuleInterop', 'allowSyntheticDefaultImports', 'alwaysStrict'):
        if options.get(name) is False: return f'{name}=false'
    for name in ('baseUrl', 'outFile'):
        if options.get(name): return name

CATEGORY = r'(error|warning|suggestion|message)'
PLAIN = re.compile(rf'(?:(.+?)\((\d+|--),(\d+|--)\): )?{CATEGORY} ([^\s\d:]*?)(-?\d+): (.*)', re.S)
PRETTY = re.compile(rf'(?:\x1b\[96m(.+?)\x1b\[0m:\x1b\[93m(\d+)\x1b\[0m:\x1b\[93m(\d+)\x1b\[0m - )?'
                    rf'\x1b\[9\dm{CATEGORY}\x1b\[0m\x1b\[90m ([^\s\d:]*?)(-?\d+): \x1b\[0m(.*)', re.S)

def diagnostic(match):
    file, line, column, category, source, code, message = match.groups()
    if file and re.match(r'lib[^/]*\.d\.ts$', file, re.I): line = column = '--' # Baselines mask library positions.
    number = lambda n: int(n) if n and n != '--' else n
    return dict(file=file, line=number(line), column=number(column), category=category,
                code=int(code), source=source, message=message)

def parse_baseline(path):
    """Return (diagnostics, [(file name, error count, body lines)]) from an .errors.txt baseline."""
    text = path.read_bytes().decode('utf-8', 'surrogateescape')
    pretty = '\x1b[' in text.split('\n', 1)[0]
    split = re.search(r'\r\n\r\n\r\n(?=!!! |==== )', text)
    if not split: raise HarnessError('baseline has no summary')
    result = []
    lines = text[:split.start()].split('\r\n')
    if pretty:
        for i, line in enumerate(lines):
            if not (m := PRETTY.fullmatch(line)): continue
            entry = diagnostic(m)
            for more in lines[i+1:]: # The message chain ends at the blank line before the code frame.
                if not more or PRETTY.fullmatch(more): break
                entry['message'] += '\n' + more
            result.append(entry)
    else:
        for line in lines:
            if m := PLAIN.fullmatch(line): result.append(diagnostic(m))
            elif result: result[-1]['message'] += '\n' + line
            else: raise HarnessError(f'unparsed baseline line {line!r}')
    sections = []
    for line in text[split.end():].split('\r\n'):
        if m := re.fullmatch(r'==== (?:\./)?(.*) \((\d+) errors\) ====', line): sections.append((m[1], int(m[2]), []))
        elif sections: sections[-1][2].append(line)
    return result, sections

MAPPED = re.compile(rf'(?:(\S.*?):(\d+):(\d+) - ){CATEGORY} ([^\s\d:]*?)(-?\d+): (.*)', re.S)

def parse_mapped(path):
    """Return (diagnostics, {file name: (original, transformed)}) from a .contentmapper baseline."""
    text = path.read_bytes().decode('utf-8', 'surrogateescape')
    body, heading, report = text.rpartition('=== Diagnostics ===\n\n')
    files, result = {}, []
    if not heading: raise HarnessError('content mapper baseline has no diagnostics section')
    for section in re.split(r'^(?=//// \[)', body, flags=re.M)[1:]:
        m = re.fullmatch(r'//// \[(.*?)\] \(ScriptKind: .*?\)\n--- Original ---\n(.*)--- Transformed ---\n(.*)\n', section, re.S)
        if not m: raise HarnessError(f'unparsed content mapper section {section[:80]!r}')
        files[clean(m[1])] = (m[2], m[3])
    # A code frame follows the blank line after a message chain. Its lines start with a number or a space.
    for block in re.split(r'\n(?=\S.*?:\d+:\d+ - )', '\n' + report) if report != '<no content>\n' else []:
        if not block: continue
        if not (m := MAPPED.fullmatch(block.split('\n\n', 1)[0])): raise HarnessError(f'unparsed content mapper diagnostic {block!r}')
        result.append(diagnostic(m))
    return result, files

def check_baseline(sections, diagnostics, compiled, directory, mapped=()):
    """Prove from the baseline body that this port saw the same files, order and text as upstream.

    Upstream leaves out the mapped files, which have a baseline of their own."""
    units = ([compiled.config] if compiled.config else []) + compiled.roots + compiled.others
    units = [u for u in units if clean(rooted(u[0], directory)) not in mapped]
    names = [clean(rooted(name, directory)) for name, _ in units]
    if [name for name, _, _ in sections] != names:
        raise HarnessError(f'baseline lists files {[s[0] for s in sections]}, harness has {names}')
    for (name, count, body), (_, content) in zip(sections, units):
        lines = iter(body)
        for line in LINE.split(content):
            if '    ' + line not in lines: raise HarnessError(f'baseline text of {name} differs at {line!r}')
        found = sum((d['file'] or '').lower() == name.lower() for d in diagnostics)
        if found != count: raise HarnessError(f'baseline reports {count} errors in {name}, parsed {found}')
