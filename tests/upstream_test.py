"""Tests of the upstream comparison harness itself. They need the pinned checkout but no TSBL binary."""
from pathlib import Path
import json, re, subprocess, sys, tempfile, unittest
import content_mappers
import skipped_cli
import upstream as runner
from upstream_cases import (HarnessError, Upstream, check_baseline, clean, compilation, decode, parse,
                            parse_baseline, parse_mapped, rooted, unsupported)

TSC = Path(__file__).resolve().parent.parent/'.cache/upstream/tsc'
UPSTREAM = Upstream(TSC)

def build(text, settings=None):
    test = parse(text, 'case.ts')
    return test, compilation(UPSTREAM, test, UPSTREAM.configurations(text)[0][1] if settings is None else settings)

def names(units): return [name for name, _ in units]

class SkippedCli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cli = skipped_cli.CliCases(TSC)

    def test_removed_enum_keeps_other_variations(self):
        text = '// @module: none\n// @target: es5, es2015'
        values = self.cli.configurations(text)
        self.assertEqual([opt['module'] for _, opt in values], ['none', 'none'])
        self.assertEqual([name for name, _ in values], ['target=es5', 'target=es2015'])
        with self.assertRaises(HarnessError):
            self.cli.configurations('// @module: none,commonjs')

    def test_removed_flags_and_root_selection(self):
        text = '// @preserveValueImports: true\n// @filename: lib.ts\nexport {};\n// @filename: a.ts\nrequire("./lib");'
        test = parse(text, 'input.ts')
        flags = skipped_cli.arguments(self.cli, test, self.cli.configurations(text)[0][1],
                                      {'preservevalueimports': 'preserveValueImports'}, lambda p: p)
        self.assertEqual(flags[-4:], ['--preserveValueImports', 'true', '--ignoreConfig', rooted('a.ts', test.directory)])

    def test_pinned_cli_selection(self):
        commands = list(skipped_cli.cases(self.cli, re.compile('')))
        self.assertEqual(len(commands), 1773)
        self.assertEqual(len({case[0] for case in commands}), 1528)
        listed = [case[0] for case in commands if case[2] == 'listed in skippedTests']
        self.assertEqual((len(set(listed)), len(listed)), (42, 52))
        self.assertEqual(len({(case[0], case[1]) for case in commands}), len(commands))


class Cases(unittest.TestCase):
    def variants(self, text): return [name for name, _ in UPSTREAM.configurations(text)]

    def test_variants(self):
        self.assertEqual(self.variants('// @strict: true, false\n// @Target: ES2015,es6'), ['strict=true', 'strict=false'])
        self.assertEqual(self.variants('// @strict: *, -true'), [''])
        self.assertEqual(self.variants('// @module: esnext,commonjs\n// @strict: *'),
                         [f'module={m},strict={s}' for m in ('esnext', 'commonjs') for s in ('true', 'false')])
        self.assertEqual(self.variants('// @lib: es5,dom'), ['']) # Lists do not vary.
        self.assertEqual(UPSTREAM.configurations('// @strict: false;')[0][1], {'strict': 'false'})
        with self.assertRaises(HarnessError): self.variants('// @target: es3, es5')

    def test_virtual_files(self):
        test, compiled = build('// @filename: a.ts\r\n\r\nlet a;\r\n// @filename: /lib/b.ts\r\n// @link: /lib -> /other\r\nlet b;')
        self.assertEqual(test.units, [('a.ts', 'let a;'), ('/lib/b.ts', 'let b;')])
        self.assertEqual(test.symlinks, {'/other': '/lib'})
        self.assertEqual(names(compiled.roots), ['a.ts', '/lib/b.ts'])
        self.assertEqual(rooted('../x/./a.ts', '/.src'), '/x/a.ts')
        self.assertEqual(rooted(r'C:\a\b.ts'), 'C:/a/b.ts')

    def test_only_last_file_is_a_root_when_it_has_references(self):
        _, compiled = build('// @filename: a.ts\nlet a;\n// @filename: b.ts\nrequire("./a")')
        self.assertEqual((names(compiled.roots), names(compiled.others)), (['b.ts'], ['a.ts']))

    def test_tsconfig(self):
        config = '''// @filename: /base.json
{ "compilerOptions": { "strict": false, "outDir": "out" }, "include": ["src"] }
// @filename: /tsconfig.json
{ /* comment */ "extends": "./base.json", "compilerOptions": { "strictNullChecks": true, }, }
// @filename: /src/a.ts
// @filename: /src/a.d.ts
// @filename: /src/b.js
// @filename: /src/node_modules/c.ts
// @filename: /out/d.ts
'''
        _, compiled = build(config)
        self.assertEqual(names(compiled.roots), ['/src/a.ts'])
        self.assertEqual({k: compiled.options[k] for k in ('strict', 'strictNullChecks')}, {'strict': False, 'strictNullChecks': True})
        _, compiled = build(config, {'strict': 'true'}) # Directives override the config.
        self.assertIs(compiled.options['strict'], True)

    def test_upstream_skips(self):
        for text in ('// @target: es5', '// @module: system', '// @moduleResolution: node', '// @alwaysStrict: false'):
            self.assertTrue(unsupported(build(text)[1].options), text)
        self.assertIsNone(unsupported(build('// @target: es2015\n// @strict: false')[1].options))

    def test_text(self):
        self.assertEqual(decode(b'\xff\xfea\0'), 'a')
        self.assertEqual(decode(b'\xef\xbb\xbfa\xff').encode('utf-8', 'surrogateescape'), b'a\xff')
        self.assertEqual(clean('/.src/a.ts bundled:///libs/lib.d.ts'), 'a.ts lib.d.ts')

    MAPPED = '''// @filename: /base/base.json
{ "contentMappers": [{ "package": "m", "extensions": [".box", ".ts", "bad"], "include": ["../src/*.box"] }] }
// @filename: /tsconfig.json
{ "extends": "./base/base.json" }
// @filename: /src/a.box
// @filename: /src/deep/b.box
// @filename: /src/c.vue
// @filename: /src/d.ts
'''
    def test_content_mappers_choose_roots(self):
        self.assertEqual(names(build(self.MAPPED)[1].roots), ['/src/a.box', '/src/d.ts'])
        everything = self.MAPPED.replace(', "include": ["../src/*.box"]', '')
        self.assertEqual(names(build(everything)[1].roots), ['/src/a.box', '/src/deep/b.box', '/src/d.ts'])
        manifest = everything.replace('"extensions": [".box", ".ts", "bad"]', '"options": {}')
        manifest += '// @filename: /base/node_modules/m/package.json\n{ "typescript": { "contentMapper": { "extensions": [".vue"] } } }'
        self.assertEqual(names(build(manifest)[1].roots), ['/src/c.vue', '/src/d.ts'])

    def test_directories_that_differ_in_case(self):
        test = parse('// @filename: A:/foo/bar.ts\nlet a;\n// @filename: a:/foo/baz.ts\nlet b;\n// @filename: A:/foo/c.ts\nlet c;', 'case.ts')
        for sensitive, count in ((True, 1), (False, 0)):
            with tempfile.TemporaryDirectory() as root:
                disk, moved = runner.materialize(test, TSC/'testdata/tests/lib', root, sensitive)
                self.assertEqual(len(moved), count)
                for name, content in test.units: self.assertEqual(Path(disk(name)).read_text(), content)
                self.assertEqual(Path(disk('A:/foo/bar.ts')).parent, Path(disk('A:/foo/c.ts')).parent)
                self.assertEqual(Path(disk('A:/foo/bar.ts')).parent == Path(disk('a:/foo/baz.ts')).parent, False)

class Mappers(unittest.TestCase):
    """The port of upstream's test mappers and of its baselines for them."""
    def transform(self, name, content, options=None):
        projects, params = {}, dict(projectHandle='1')
        content_mappers.answer(name, projects, 'openProject', dict(params, compilerOptions=options or {}))
        return content_mappers.answer(name, projects, 'transform', dict(params, fileName='/a.box', content=content))

    def test_box(self):
        result = self.transform('compiler-test-mapper', 'let é = #{target};\n#{open', {'target': 99})
        self.assertEqual(result['text'], 'const __VERSION = "1.0.0";\nlet é = 99;\nundefined')
        self.assertEqual(result['mappings'], [[27, 9, 0, 9, 0], [36, 2, 9, 9, 1], [38, 2, 18, 2, 0], [40, 9, 20, 6, 1]])
        self.assertEqual(result['diagnostics'], [dict(messageText='Unclosed interpolation.', start=20, length=6, code=1000)])

    def test_baselines(self):
        """The mappers return exactly what upstream's did, wherever the options don't matter."""
        reference, compared = TSC/'testdata/baselines/reference/compiler', 0
        for path in sorted(reference.glob('contentMapper*.contentmapper')):
            found, files = parse_mapped(path)
            self.assertTrue(files, path)
            for original, transformed in files.values():
                if '#{' in original or not transformed.startswith(text := content_mappers.text(content_mappers.PREAMBLE)): continue
                self.assertEqual(self.transform('compiler-test-mapper', original)['text'].rstrip('\n'), transformed.rstrip('\n'))
                compared += 1
        self.assertGreater(compared, 40)

    def test_mapped_baseline(self):
        with tempfile.NamedTemporaryFile('w') as file:
            file.write('//// [/a.box] (ScriptKind: ScriptKindTS, ContentMapper: [.box])\n--- Original ---\nx\n--- Transformed ---\nlet x\n\n'
                       '=== Diagnostics ===\n\n/a.box:1:2 - error box7: First.\n  Chain.\n\n1 x: 1:1 - odd\n  ~\n\n/a.box:3:4 - error TS8: Second.\n\n1 y\n')
            file.flush()
            found, files = parse_mapped(Path(file.name))
        self.assertEqual(files, {'/a.box': ('x\n', 'let x\n')})
        self.assertEqual([(d['line'], d['column'], d['source'], d['code'], d['message']) for d in found],
                         [(1, 2, 'box', 7, 'First.\n  Chain.'), (3, 4, 'TS', 8, 'Second.')])

    def test_transforms_have_to_match(self):
        expected = {'/a.box': ('a\n', 'b\n'), '/bad.box': ('c\n', '')}
        same = lambda actual: runner.same_transforms(dict(expected=expected, actual=actual))
        self.assertTrue(same({'/a.box': ('a\n', 'b\n'), '/bad.box': ('c\n', 'refused\n')}))
        self.assertTrue(same({'/a.box': ('a\n', 'b\n')}))
        for actual in ({}, {'/a.box': ('a\n', 'x\n')}, {'/a.box': ('x\n', 'b\n')}, {**expected, '/more.box': ('', '')},
                       {**expected, '/bad.box': ('x\n', '')}): self.assertFalse(same(actual), actual)

class Baselines(unittest.TestCase):
    def baseline(self, text):
        with tempfile.NamedTemporaryFile('w', newline='') as file:
            file.write(text.replace('\n', '\r\n'))
            file.flush()
            return parse_baseline(Path(file.name))

    TEXT = ("error TS5107: Global.\na.ts(1,2): error TS1: First.\n  Chain.\n    Deeper.\n"
            "lib.es5.d.ts(--,--): error TS2: Lib.\n\n\n!!! error TS5107: Global.\n"
            "==== a.ts (1 errors) ====\n    let a;\n     ~~\n!!! error TS1: First.")

    def test_plain(self):
        found, sections = self.baseline(self.TEXT)
        self.assertEqual([(d['file'], d['line'], d['column'], d['code']) for d in found],
                         [(None, None, None, 5107), ('a.ts', 1, 2, 1), ('lib.es5.d.ts', '--', '--', 2)])
        self.assertEqual(found[1]['message'], 'First.\n  Chain.\n    Deeper.')
        test, compiled = build('// @filename: ./a.ts\nlet a;')
        check_baseline(sections, found, compiled, test.directory)
        for text in ('// @filename: b.ts\nlet a;', '// @filename: a.ts\nlet b;'):
            test, compiled = build(text)
            with self.assertRaises(HarnessError): check_baseline(sections, found, compiled, test.directory)

    def test_pretty(self):
        found, _ = parse_baseline(TSC/'testdata/baselines/reference/compiler/duplicateIdentifierRelatedSpans2.errors.txt')
        self.assertTrue(len(found) > 1)
        self.assertEqual((found[0]['file'], found[0]['line'], found[0]['column'], found[0]['code'], found[0]['message']),
                         ('file1.ts', 1, 7, 2300, "Duplicate identifier 'A'."))

class Runner(unittest.TestCase):
    """Drive the whole program with fake compilers."""
    FIXTURE = 'compiler/ClassDeclaration1[01]\\.ts'

    def run_with(self, body, *arguments):
        with tempfile.TemporaryDirectory() as directory:
            binary, output = Path(directory)/'fake', Path(directory)/'log'
            binary.write_text(f'#!{sys.executable}\nimport os, sys, time\nfiles = [a for a in sys.argv if a.endswith(".ts")]\n{body}')
            binary.chmod(0o755)
            proc = subprocess.run([sys.executable, runner.__file__, binary, '--filter', self.FIXTURE, '--output', output, *arguments],
                                  capture_output=True, text=True)
            self.assertIn(proc.returncode, (0, 1), proc.stderr)
            self.summary = json.loads(proc.stdout)
            return proc.returncode, [json.loads(line) for line in output.read_text().splitlines()]

    def replay(self, change=''):
        """A compiler that prints exactly what the baselines say, in reverse order."""
        expected = {}
        for name in ('ClassDeclaration10', 'ClassDeclaration11'):
            found, _ = parse_baseline(TSC/f'testdata/baselines/reference/compiler/{name}.errors.txt')
            expected[f'{name}.ts'] = [(d['line'], d['column'], d['code'], d['message']) for d in found]
        return self.run_with(f'''
for f in files:
    for line, column, code, message in reversed({expected!r}[os.path.basename(f)]):
        {change or 'pass'}
        print(f"{{f}}({{line}},{{column}}): error TS{{code}}: {{message}}", file=sys.stderr)
sys.exit(1)''')

    def test_perfect_compiler_passes(self):
        status, records = self.replay()
        self.assertEqual(status, 0)
        self.assertEqual([r['exact'] for r in records], [True, True])
        self.assertNotIn('first_differences', self.summary)

    def test_summary_keeps_the_first_difference_per_configuration(self):
        status, records = self.replay('code += 1')
        self.assertEqual(status, 1)
        examples = self.summary['first_differences']
        self.assertEqual([e['path'] for e in examples], [r['path'] for r in records])
        for example in examples:
            self.assertEqual(example['status'], 'codes differ')
            self.assertEqual(example['actual']['code'], example['expected']['code'] + 1)

    def test_wrong_position_or_message_is_a_gap(self):
        for change in ('column += 1', 'line += 1', 'message += "."'):
            status, records = self.replay(change)
            self.assertEqual((status, {r['status'] for r in records}, {r['exact'] for r in records}), (1, {'codes match'}, {False}))

    def test_supported_options_are_forwarded(self):
        reject = 'if "--target" in sys.argv: print("Unknown option", file=sys.stderr); sys.exit(1)\n'
        for body, field in (('', 'flags'), (reject, 'ignored_options')):
            _, records = self.run_with(body)
            self.assertTrue(all(any('target' in o for o in r['configurations'][0][field]) for r in records), records)

    def test_missing_diagnostics_are_a_gap(self):
        status, records = self.run_with('')
        self.assertEqual((status, {r['status'] for r in records}), (1, {'codes differ'}))

    def test_execution_failures(self):
        for body, detail in (('os._exit(70)', 'exit status 70'), ('print("panic", file=sys.stderr)', 'unexpected output'),
                             ('time.sleep(30)', 'timed out')):
            status, records = self.run_with(f'if any("10.ts" in f for f in files): {body}', '--timeout', '2')
            self.assertEqual((status, [r['status'] for r in records]), (1, ['execution failure', 'codes differ']))
            self.assertIn(detail, records[0]['configurations'][0]['detail'])
            self.assertIsNone(records[0]['actual'])

if __name__ == '__main__': unittest.main()
