"""Compare --showConfig with TypeScript 7.1.2: the same text, exit status and files on disk.

Usage: show_config.py [TSBL [TSC]]
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json, os, subprocess, sys, tempfile

exe = Path(sys.argv[1] if len(sys.argv) > 1 else '.cache/tsbl').resolve()
tsc = Path(sys.argv[2] if len(sys.argv) > 2 else '.cache/reference/node_modules/.bin/tsc').absolute()
SOURCES = ['app/main.ts', 'app/src/a.ts', 'app/src/b.tsx', 'app/src/c.js', 'app/src/data.json', 'app/src/deep/d.ts',
           'app/dist/e.ts', 'app/types/f.d.ts', 'shared/g.ts', 'base/src/h.ts']
BOOLEANS = """allowJs allowArbitraryExtensions allowImportingTsExtensions allowUmdGlobalAccess allowUnreachableCode allowUnusedLabels
    assumeChangesOnlyAffectDirectDependencies checkJs composite emitDeclarationOnly emitBOM emitDecoratorMetadata declaration declarationMap
    deduplicatePackages disableSizeLimit disableSourceOfProjectReferenceRedirect disableSolutionSearching disableReferencedProjectLoad
    erasableSyntaxOnly exactOptionalPropertyTypes experimentalDecorators forceConsistentCasingInFileNames isolatedModules isolatedDeclarations
    importHelpers inlineSourceMap inlineSources incremental libReplacement noEmit noCheck noFallthroughCasesInSwitch noImplicitAny noImplicitThis
    noImplicitReturns noEmitHelpers noLib noPropertyAccessFromIndexSignature noUncheckedIndexedAccess noEmitOnError noUnusedLocals
    noUnusedParameters noResolve noImplicitOverride noUncheckedSideEffectImports preserveConstEnums preserveSymlinks resolveJsonModule
    resolvePackageJsonExports resolvePackageJsonImports removeComments disableDynamicImportExtensionRewriting rewriteRelativeImportExtensions
    skipLibCheck stableTypeOrdering strict strictBindCallApply strictBuiltinIteratorReturn strictFunctionTypes strictNullChecks
    strictPropertyInitialization stripInternal skipDefaultLibCheck sourceMap traceResolution useDefineForClassFields useUnknownInCatchVariables
    verbatimModuleSyntax allowSyntheticDefaultImports alwaysStrict downlevelIteration esModuleInterop diagnostics extendedDiagnostics
    explainFiles listFiles listEmittedFiles noErrorTruncation pretty preserveWatchOutput singleThreaded""".split()
CASES = []


def case(config, *args, base=None, other=None, cwd='app'):
    """A project in `app`, which can extend files in `base` and `app`. `config` is JSON, text or None."""
    CASES.append((config, args, base, other, cwd))


def options(*args, **values):
    case({'compilerOptions': values}, *args)


# Every option, and those that follow from others.
for value in (True, False):
    options(**{name: value for name in BOOLEANS})
    for name in ('composite', 'checkJs', 'isolatedModules', 'verbatimModuleSyntax', 'rewriteRelativeImportExtensions', 'declaration'):
        options(**{name: value})
for target in 'es5 es6 ES2015 es2016 es2017 es2018 es2019 es2020 es2021 es2022 es2023 es2024 es2025 es2026 ESNext'.split():
    options(target=target)
for module in 'commonjs amd umd system es6 es2015 ES2020 es2022 esnext node16 node18 node20 NodeNext preserve'.split():
    options(module=module)
    options(module=module, target='es2017', moduleResolution='node10')
for resolution in 'node node10 classic node16 nodenext Bundler'.split():
    options(moduleResolution=resolution)
for jsx in 'preserve react react-native react-jsx react-jsxdev'.split():
    options(jsx=jsx)
for detection in 'auto legacy force'.split():
    options(moduleDetection=detection, module='nodenext', newLine='CRLF')
options(newLine='lf', lib=['ES2015', 'es2016', 'es7', 'DOM', 'esnext.disposable', 'es2015.core'])
options(outDir='out', declarationDir='./types/', rootDir='..', baseUrl='.', tsBuildInfoFile='../x/info', outFile='o.js',
        rootDirs=['src', '../shared', '${configDir}/types'], typeRoots=['./types', '/abs/types'], types=['node', '', 'a,b'],
        mapRoot='maps', sourceRoot='http://x/<&>', jsxFactory='h', jsxFragmentFactory='F', jsxImportSource='p', reactNamespace='R',
        ignoreDeprecations='6.0', customConditions=['x'], moduleSuffixes=['.ios', ''], maxNodeModuleJsDepth=2,
        plugins=[{'name': 'p', 'x': 1}, {}], generateTrace='trace', generateCpuProfile='p.cpuprofile')
options(lib=[], types=[], rootDirs=[], typeRoots=[], customConditions=[], moduleSuffixes=[], plugins=[], paths={})
options(outDir='', rootDir='', rootDirs=['', '.'], jsxFactory='', sourceRoot='', mapRoot='')
options(paths={'@/*': ['./src/*', '../shared/*'], 'é"\\\n': ['${configDir}/src'], 'empty': [], 'wrong': 'x'})
options(outDir='${configDir}/dist', declarationDir='${configDir}')
options(**{name: None for name in ('strict', 'outDir', 'paths', 'lib', 'target', 'types', 'maxNodeModuleJsDepth')})

# Roots and patterns.
for config in [{}, {'files': ['src/a.ts', './main.ts', '../shared/g.ts', 'src/a.ts', 'missing.ts']}, {'include': ['src']}, {'include': ['**/*']},
               {'include': ['./src/**/*', '../shared', '${configDir}/types/'], 'exclude': ['src/deep', '${configDir}/dist', '**/x']},
               {'files': ['main.ts'], 'include': ['src/*.tsx']}, {'include': ['src'], 'exclude': []}, {'files': ['main.ts'], 'include': []},
               {'include': ['src/**/*', 'src/*.json']}, {'include': ['@/app/src'], 'exclude': ['@/app/src/deep']}]:
    case(config)
    case({**config, 'compilerOptions': {'allowJs': True, 'outDir': 'dist'}})
references = [{'path': '../base'}, {'path': '../shared/', 'circular': True}, {'path': './x.json', 'circular': False}]
case({'references': references})
case({'files': [], 'references': references})
case({'references': []})
for save in (True, False, None):
    case({'compileOnSave': save})
    case({'extends': '../base/tsconfig.json', 'compileOnSave': save}, base={'compileOnSave': True})
case({'extends': '../base/tsconfig.json'}, base={'compileOnSave': True, 'references': references})
case('{ // comment\n "compilerOptions": { "strict": true, /* b */ "target": "es2020", }, "include": ["src",], }\n')
case('{"compilerOptions": {"strict": true, "strict": false}}')

# Inheritance.
inherited = {'compilerOptions': {'outDir': 'out', 'rootDir': '${configDir}/src', 'strict': True, 'lib': ['es5'], 'typeRoots': ['t', '${configDir}/t'],
                                 'paths': {'a': ['./a', '${configDir}/b']}, 'target': 'es2020', 'jsxFactory': 'h', 'traceResolution': True},
             'include': ['./src', '../app/main.ts', '${configDir}/src/deep'], 'exclude': ['x', '@/y', '${configDir}/z']}
for parent in ('../base/tsconfig.json', '../base/tsconfig', '@/base/tsconfig.json', ['./other.json', '../base/tsconfig.json']):
    case({'extends': parent}, base=inherited, other={'compilerOptions': {'strict': False, 'noEmit': True}})
case({'extends': ['../base/tsconfig.json', './other.json']}, base=inherited, other={'compilerOptions': {'strict': False, 'target': None}})
case({'extends': '../base/tsconfig.json', 'include': ['src'], 'exclude': [],
      'compilerOptions': {'strict': None, 'outDir': None, 'paths': None, 'lib': None, 'target': None, 'jsxFactory': ''}}, base=inherited)
case({'extends': '../base/tsconfig.json', 'compilerOptions': {'allowJs': None, 'outDir': None}}, base={'compilerOptions': {'allowJs': True, 'outDir': '../app/src'}})
# Each file on the way adds its own part to a pattern.
case({'extends': '../base/tsconfig.json'}, base={'extends': '../app/other.json'},
     other={'include': ['./src'], 'exclude': ['src/deep', '${configDir}/k'], 'compilerOptions': {'outDir': 'o'}})
case({'extends': './other.json'}, base={'include': ['src'], 'files': ['../app/main.ts']}, other={'extends': '../base/tsconfig.json'})

# Arguments replace options, and their paths start at the working directory.
strict = {'compilerOptions': {'strict': True, 'composite': True, 'outDir': 'out', 'target': 'es2022'}}
for cwd, project in [('app', ()), ('app', ('-p', '.')), ('app/src/deep', ()), ('base', ('-p', '../app')), ('base', ('--project', '../app/tsconfig.json')),
                     ('base', ('-p', '@/app'))]:
    for args in [(), ('--outDir', 'dist'), ('--strict', 'false', '--noEmit'), ('--target', 'ES2017', '--module', 'es2015', '--jsx', 'React'),
                 ('--declarationDir', '../d', '--rootDir', '.', '--declaration'), ('--lib', 'es2015, dom,ES2016', '--types', 'a,,b'),
                 ('--composite', 'false'), ('--composite', 'null'), ('--jsxFactory', '', '--maxNodeModuleJsDepth', '3'),
                 ('--types', '', '--newLine', 'LF', '--mapRoot', './m', '--listFilesOnly')]:
        case(strict, *project, *args, cwd=cwd)
case(strict, 'true', '--noEmit')
case({}, '--outDir', 'src')
case({}, '--declarationDir', 'src', '--outDir', 'dist')
case({'exclude': ['x']}, '--outDir', 'src')
case({'extends': '../base/tsconfig.json'}, '--outDir', 'dist', base={'compilerOptions': {'outDir': '../app/src'}})
case({}, '--allowJs')
case({'include': ['src/**/*.json']}, '--resolveJsonModule', 'false')
# Without a project.
case(None)
case(None, '--strict')
case(None, 'src/a.ts', './main.ts', 'missing.ts', 'src/a.ts', '../shared/g.ts', '--outDir', 'o', '--target', 'es2020')
case({'compilerOptions': {'strict': True}}, '--ignoreConfig', 'src/a.ts')
case({'compilerOptions': {'strict': True}}, '--ignoreConfig')
case({}, 'src/a.ts')
case({}, '-p', '.', 'src/a.ts')
case({}, '-p', '../nowhere')
case({}, '-p', '../shared')

# Errors in the configuration. Those that need a program do not count.
case({'include': ['nothing']})
case({'include': ['nothing'], 'exclude': ['${configDir}/a', 'b']})
case({'files': []})
case({'files': [], 'include': ['src']})
case({'files': 'main.ts'})
case({'include': ['src'], 'exclude': ['**/../x']})
case({'compilerOptions': {'nonsense': True}})
case({'compilerOptions': {'module': 'zzz'}})
case({'compilerOptions': {'lib': ['zzz', 'es5']}})
case({}, '--nonsense')
case({}, '--target', 'zzz')
case({}, '--composite')
options(target='es5', module='amd', moduleResolution='classic', baseUrl='.', outFile='x.js', composite=True, declaration=False)
options(paths={'a*b*': ['x*y*'], 'c': []}, sourceMap=True, inlineSourceMap=True)


for name in 'listFiles listEmittedFiles listFilesOnly'.split():
    options('--' + name, 'null', composite=True, strict=True)
    options('-' + name.upper(), 'true', composite=True)
for name in 'strict strictNullChecks allowJs resolveJsonModule composite declaration'.split():
    options('--' + name, 'null', **{name: True})
    options('--' + name, 'null', '--' + name, 'false', **{name: True})
    options('--' + name, 'false', '--' + name, 'null', **{name: False})
options('-showconfig', strict=True)
options('--SHOWCONFIG', '--strict')
options('--declaration', 'null', '-d')
options('-d', '--declaration', 'null')


def snapshot(root):
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob('*') if path.is_file()}


def compare(item):
    config, args, base, other, cwd = item
    with tempfile.TemporaryDirectory() as work:
        root = Path(work).resolve()
        for name in SOURCES:
            (root/name).parent.mkdir(parents=True, exist_ok=True)
            # A program would report this, and would write its output.
            (root/name).write_text('{}' if name.endswith('.json') else 'export const n: number = "";\n')
        for name, value in [('app/tsconfig.json', config), ('base/tsconfig.json', base), ('app/other.json', other)]:
            if value is not None:
                (root/name).write_text((value if isinstance(value, str) else json.dumps(value)).replace('@/', f'{root}/'))
        before = snapshot(root)
        env = {**os.environ, 'PWD': str(root/cwd)}
        results = []
        for binary in (tsc, exe):
            # A leading flag, so that the arguments of the case can end with an option that lacks a value.
            command = [binary, '--pretty', 'false', '--showConfig', *(arg.replace('@/', f'{root}/') for arg in args)]
            proc = subprocess.run(command, cwd=root/cwd, env=env, capture_output=True, text=True, timeout=30)
            results.append((proc.returncode, (proc.stdout + proc.stderr).replace(str(root), '@')))
            assert snapshot(root) == before, (binary, item)
        return results


with ThreadPoolExecutor(4) as pool:
    results = list(pool.map(compare, CASES))
failed = 0
for item, (expected, actual) in zip(CASES, results):
    if expected != actual:
        failed += 1
        print(f'FAIL {item}\n--- tsc {expected[0]}\n{expected[1]}\n--- tsbl {actual[0]}\n{actual[1]}')
assert sum(expected[0] == 0 for expected, _ in results) > len(CASES) * 3 // 4, 'the reference rejects too many cases'
print(f'--showConfig: {len(CASES) - failed} of {len(CASES)} cases match')
sys.exit(failed > 0)
