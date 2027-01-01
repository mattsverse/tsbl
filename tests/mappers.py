"""Run projects with content mappers end to end. The mappers are the programs of content_mappers.py.

    python3 tests/mappers.py [binary]

What the compiler has to print comes from the contentMapper* baselines of TypeScript 7.1.2's tsc tests.
"""
from pathlib import Path
import json, os, re, subprocess, sys, tempfile, unittest
import content_mappers

EXE = Path(sys.argv.pop(1) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') else '.cache/tsbl').resolve()
PROCESS = 'The content mapper process failed while handling the transform request.'

def manifest(exec, name='mapper', **fields):
    return json.dumps(dict(name=name, version='1.0.0', typescript=dict(contentMapper=dict(exec=[exec], **fields))))

def config(mapper=None, options=None, **fields):
    return json.dumps(dict(compilerOptions=options or {}, contentMappers=[dict(package='mapper', **(mapper or dict(extensions=['.vue'])))], **fields))

class Projects(unittest.TestCase):
    def setUp(self):
        self.enterContext(directory := tempfile.TemporaryDirectory())
        self.root = Path(os.path.realpath(directory.name))
        self.path = content_mappers.install(self.root/'commands')
        self.project = self.root/'project'

    def compile(self, files, *arguments, trusted=True):
        """Write the files, run the compiler, and return its status and its errors as lines."""
        for name, text in files.items():
            path = self.project/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        environment = {**os.environ, 'PATH': self.path + os.pathsep + os.environ['PATH']}
        proc = subprocess.run([EXE, *(['--runExternalCode'] if trusted else []), *arguments], cwd=self.project,
                              capture_output=True, text=True, timeout=20, env=environment)
        self.assertGreaterEqual(proc.returncode, 0, proc)
        return proc.returncode, proc.stderr.splitlines()

    def output(self, name): return (self.project/name).read_text()

    def test_positions_lead_to_the_original(self):
        files = {'tsconfig.json': config(dict(extensions=['.box'])), 'node_modules/mapper/package.json': manifest('compiler-test-mapper'),
                 'a.box': '\nexport const n: number = "";', 'main.ts': 'import { n } from "./a.box";\nconst s: string = n;'}
        self.assertEqual(self.compile(files, '--noEmit'), (2, [
            "a.box(2,14): error TS2322: Type 'string' is not assignable to type 'number'.",
            "main.ts(2,7): error TS2322: Type 'number' is not assignable to type 'string'."]))

    def test_mappers_need_permission(self):
        files = {'tsconfig.json': config(), 'node_modules/mapper/package.json': manifest('verbatim-mapper'), 'a.vue': 'export const n = 1;'}
        status, errors = self.compile(files, '--noEmit', trusted=False)
        self.assertEqual(status, 2)
        self.assertIn('runExternalCode', errors[0])
        self.assertEqual(self.compile({}, '--noEmit'), (0, []))

    def test_synthesized_code(self):
        files = {'tsconfig.json': config(), 'node_modules/mapper/package.json': manifest('synthesizing-mapper'),
                 'app.vue': '<template>\n    <Widget />\n</template>\n', 'index.ts': 'import "./app.vue";'}
        note = "  This location is in virtual code produced by the content mapper 'mapper@1.0.0' and has no corresponding location in the original file."
        self.assertEqual(self.compile(files, '--noEmit'), (2, [
            "app.vue(1,19): error TS2304: Cannot find name 'jsxRuntime'.", note, "app.vue(1,30): error TS2304: Cannot find name 'Widget'.", note]))

    def test_failures(self):
        files = {'tsconfig.json': config(), 'node_modules/mapper/package.json': manifest('failing-mapper'), 'a.vue': ''}
        failure = lambda name: [f"{name}(1,1): error TS18069: The content mapper 'mapper' failed to transform this file.", '  ' + PROCESS]
        self.assertEqual(self.compile(files, '--noEmit'), (2, failure('a.vue')))
        # The fifth failure ends the use of the mapper. The files after it are silent.
        _, errors = self.compile({f'{name}.vue': '' for name in 'bcdefg'}, '--noEmit')
        self.assertEqual(errors[0], "error TS18070: The content mapper 'mapper' failed 5 times and will not be used.")
        self.assertEqual(len([line for line in errors if 'TS18069' in line]), 5)
        self.assertEqual(len(errors), 11)

    def test_missing_command(self):
        files = {'tsconfig.json': config(), 'node_modules/mapper/package.json': manifest('missing-mapper'), 'a.vue': '', 'b.vue': ''}
        status, errors = self.compile(files, '--noEmit')
        self.assertEqual((status, errors[0], len(errors)), (2, "error TS18099: The content mapper 'mapper' could not be initialized.", 2))
        self.assertTrue(errors[1].startswith("  The content mapper command 'missing-mapper' could not be started: "), errors)

    def test_option_diagnostics(self):
        base = '{\n    "contentMappers": [\n        {\n            "package": "mapper",\n            "extensions": [".vue"],\n            "options": { "plugins": [{ "name": 1 }] }\n        }\n    ]\n}\n'
        files = {'tsconfig.json': base, 'node_modules/mapper/package.json': manifest('dynamic-verbatim-mapper', dynamicConfig=True), 'app.vue': 'export const value = 1;'}
        message = "error mapper123: Option 'name' requires a string."
        self.assertEqual(self.compile(files, '--noEmit'), (2, ['tsconfig.json(6,48): ' + message]))
        # Without a place in the configuration of the project, the error has none.
        self.assertEqual(self.compile({'base/tsconfig.json': base, 'tsconfig.json': '{ "extends": "./base/tsconfig.json" }'}, '--noEmit'), (2, [message]))

    FILES = {'ambient.d.ts': 'declare module "*.toml" { export const ambient: string; }', 'ambient.toml': 'not TypeScript', 'blob.toml': 'export const value = 1;',
             'other.d.toml.ts': 'export declare const other: "declaration";', 'other.toml': 'not TypeScript',
             'index.ts': 'export { value } from "./blob.toml";\nexport { other } from "./other.toml";\nexport { ambient } from "./ambient.toml";\n'}

    def test_include(self):
        """Only claimed files change their name. Others keep declarations of their own."""
        options = dict(outDir='./dist', declaration=True, rewriteRelativeImportExtensions=True, module='preserve', allowArbitraryExtensions=True)
        files = {**self.FILES, 'tsconfig.json': config(dict(include=['**/blob.toml']), options),
                 'node_modules/mapper/package.json': manifest('verbatim-mapper', extensions=['.toml'], outputExtensions={'.toml': '.js'})}
        self.assertEqual(self.compile(files), (0, []))
        expected = self.FILES['index.ts'].replace('./blob.toml', './blob.js')
        self.assertEqual(self.output('dist/index.js'), expected)
        self.assertEqual(self.output('dist/index.d.ts'), expected)
        self.assertEqual(self.output('dist/blob.d.ts'), 'export declare const value = 1;\n')
        self.assertEqual(sorted(p.name for p in (self.project/'dist').iterdir()), ['blob.d.ts', 'index.d.ts', 'index.js'])
        _, errors = self.compile({'index.ts': 'export const load = (path: string) => import(path);'})
        self.assertRegex(errors[0], r'^index\.ts\(1,39\): error TS18133: ')
        self.assertEqual(self.compile({}, '--disableDynamicImportExtensionRewriting'), (0, []))

    def test_unchanged_extension(self):
        options = dict(outDir='./dist', declaration=True, module='preserve', allowArbitraryExtensions=True)
        files = {**self.FILES, 'tsconfig.json': config(dict(include=['**/blob.toml']), options),
                 'node_modules/mapper/package.json': manifest('verbatim-mapper', extensions=['.toml'])}
        self.assertEqual(self.compile(files), (0, []))
        self.assertEqual(self.output('dist/index.js'), self.FILES['index.ts'])
        self.assertTrue((self.project/'dist/blob.d.toml.ts').exists())

    def test_helper_knows_the_extensions(self):
        options = dict(outDir='./dist', rewriteRelativeImportExtensions=True, module='preserve')
        files = {'tsconfig.json': config(dict(extensions=['.vue'], outputExtensions={'.vue': '.js'}), options), 'a.vue': 'export const n = 1;',
                 'node_modules/mapper/package.json': manifest('verbatim-mapper'), 'index.ts': 'export const load = (path: string) => import(path);'}
        self.assertEqual(self.compile(files, '--useCaseSensitiveFileNames'), (0, []))
        self.assertIn('import(__rewriteRelativeImportExtension(path, false, { ".vue": ".js" }))', self.output('dist/index.js'))
        self.assertFalse((self.project/'dist/a.js').exists())
        self.assertEqual(self.compile({'a.ts': ''}), (1, [f"error TS5056: Cannot write file '{self.project}/dist/a.js' because it would be overwritten by multiple input files."]))

    def test_declarations_of_added_files(self):
        files = {'tsconfig.json': config(options=dict(declaration=True, declarationMap=True)), 'node_modules/mapper/package.json': manifest('supplemental-module-mapper'), 'a.vue': ''}
        status, errors = self.compile(files)
        self.assertEqual((status, errors[:1], len(errors)), (2, ["a.vue(1,14): error TS2322: Type 'string' is not assignable to type 'number'."], 2))
        self.assertTrue(self.output('a.d.vue.ts').startswith('/// <reference path="./a.vue.0.d.ts" />\n'))
        self.assertTrue(self.output('a.vue.0.d.ts').startswith('export declare const privateValue: number;\n'))
        # All of the text is synthesized, so that the map has places but no source for them.
        mappings = json.loads(self.output('a.d.vue.ts.map'))['mappings']
        self.assertTrue(mappings.startswith(';'), mappings)
        self.assertEqual({len(re.findall('[g-z0-9+/]*[A-Za-f]', item)) for item in re.split('[,;]+', mappings) if item}, {1})

    def test_project_references(self):
        library = dict(composite=True, module='preserve', outDir='dist', paths={'inner': ['./inner']})
        files = {'lib/tsconfig.json': config(dict(extensions=['.part.toml']), library, include=['*.part.toml']),
                 'node_modules/mapper/package.json': manifest('verbatim-mapper'), 'lib/a.part.toml': 'export { n } from "inner";',
                 'lib/inner.d.ts': 'export declare const n: number;',
                 'blob.part.toml': 'export const platform = "default";', 'blob.part.native.toml': 'export const platform = "native";',
                 'main.ts': 'import { platform } from "./blob.part.toml";\nimport { n } from "./lib/a.part.toml";\nexport const check: ["native", number] = [platform, n];',
                 'tsconfig.json': config(dict(extensions=['.toml']), dict(module='preserve', moduleSuffixes=['.native', '']), files=['main.ts'], references=[{'path': './lib'}])}
        status, errors = self.compile(files, '--noEmit')
        self.assertEqual((status, len(errors)), (2, 1), errors)
        self.assertRegex(errors[0], r"^main\.ts\(2,19\): error TS6305: Output file '.*lib/dist/a\.d\.part\.toml\.ts' has not been built from source file '.*lib/a\.part\.toml'\.$")
        # The declarations resolve their imports with the options of their own project.
        self.assertEqual(self.compile({'lib/dist/a.d.part.toml.ts': 'export { n } from "inner";'}, '--noEmit'), (0, []))

if __name__ == '__main__': unittest.main()
