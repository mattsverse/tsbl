"""Compare how ES modules write `import x = require()` and `export =` with the pinned native tsc, byte for byte.

Runs the samples below under every module mode in MODES, with source maps, and Node checks that the ones
in RUNS print what they should. `--upstream MODE` also compares the compiler and conformance fixtures that
use this syntax, or all of them with `--all`. Exits nonzero while any JavaScript or source map differs.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse, difflib, hashlib, json, os, re, shutil, subprocess, sys, tempfile

import emit
from emit import ROOT, TSC

COMMON = ['--target', 'esnext', '--jsx', 'preserve', '--noCheck', '--sourceMap']
MODES = {
    'esnext': ['--module', 'esnext'],
    'preserve': ['--module', 'preserve'],
    'preserve helpers': ['--module', 'preserve', '--importHelpers', '--target', 'es2015', '--rewriteRelativeImportExtensions'],
    'preserve verbatim': ['--module', 'preserve', '--verbatimModuleSyntax'],
    'preserve isolated': ['--module', 'preserve', '--isolatedModules', '--removeComments'],
    'node16': ['--module', 'node16'],
    'nodenext': ['--module', 'nodenext'],
    'nodenext helpers': ['--module', 'nodenext', '--importHelpers', '--target', 'es2015', '--rewriteRelativeImportExtensions'],
    'nodenext verbatim': ['--module', 'nodenext', '--verbatimModuleSyntax'],
}
CACHE = ROOT / '.cache/interop-reference'
SYNTAX = re.compile(r'\bimport\b[^;\n]*=\s*require\b|\bexport\s*=')

LIB = {'b.ts': 'export interface I { }\nexport class C { }\nexport let v = 1;\n'}
SAMPLES = {
    'unresolved default': 'import type D from "missing"; export default D;\n',
    'require ESM type': {'main.cts': 'import C = require("./c.mjs"); new C();\n', 'c.mts': 'export default class C {} export type { C as "module.exports" }\n'},
    'extension suggestion': 'import { I } from /* suggest .js */ "./b";\nimport b = require("./b");\nnew I(); b.v;\n',
    'import': 'import b = require("./b");\nb.v;\n',
    'several imports': 'import a = require("a");\nimport b = require("./b"), c;\nimport d = require(\'d"\');\na; b.v; d;\n',
    'exported import': 'export import b = require("./b");\nimport c = require("./b");\nexport { c, c as d };\n',
    'unused import': 'import b = require("./b");\nexport let x: b.I;\n',
    'only an unused import': 'import b = require("./b");\n',
    'only an exported import': 'export import b = require("./b");\n',
    'type imports': 'import type b = require("./b");\nexport import type c = require("./b");\nlet x: b.C;\n',
    'mixed imports': 'import { v } from "./b";\nimport b = require("./b");\nimport * as c from "./b";\nb; v; c;\nexport default b;\n',
    'alias of an import': 'import b = require("./b");\nimport C = b.C;\nimport I = b.I;\nexport import D = b.C;\nnew C;\n',
    'comments': '/*1*/ import /*2*/ b /*3*/ = /*4*/ require(/*5*/ "./b" /*6*/) /*7*/; // 8\n// 9\nexport /*10*/ import /*11*/ c /*12*/ = require("./b"); // 13\n// 14\nb; c;\n/*15*/ export /*16*/ = /*17*/ b /*18*/; // 19\n// 20\n',
    'directives': '"use client"; // a\n"use strict";\n// b\nimport b = require("./b"); // c\nb;\n',
    'header': '#!/usr/bin/env node\n/*! license */\n\n// a\nimport b = require("./b");\nb;\n',
    'taken names': 'import b = require("./b");\nlet _createRequire = 1, __require = 2, __require_1 = 3, createRequire, require, module;\nb;\nfunction f(_createRequire_1: any) { }\n',
    'names of other files': {'main.ts': 'import b = require("./c");\nb;\n', 'c.ts': 'export let __require = 1, _createRequire = 2;\n'},
    'export value': 'export = 1 + 2;\n',
    'export class': 'import b = require("./b");\nclass K extends b.C { }\nexport = K;\n',
    'export function and namespace': 'function f() { return f.a; }\nnamespace f { export let a = 1; }\nexport = f;\n',
    'export function right before': 'function f() { }\nexport = f;\nclass g { }\n',
    'export expressions': {'main.ts': 'export = { a: 1, f() { } };\n', 'c.ts': 'export = class { };\n', 'd.ts': 'export = function () { };\n', 'e.ts': 'export = () => { };\n', 'f.ts': 'export = (a, b);\n', 'g.ts': 'export = <any>x as any;\n'},
    'export type': 'interface I { }\nexport = I;\n',
    'export imported type': 'import b = require("./b");\nimport I = b.I;\nexport = I;\n',
    'export first': 'export = f;\nfunction f() { }\nlet a = 1;\n',
    'export twice': 'export = 1;\nexport = 2;\nexport let a = 1;\n',
    'declared export': 'let v = 1 as any;\nexport declare export = v;\n',
    'only types': 'export type T = 1;\n',
    'script': 'let a = 1;\n',
    'empty export': 'export { };\n',
    'in a block': '{ import a = require("./b"); a; }\nif (1) { export = 1; }\nexport { };\n',
    'in a block of a script': '{ import a = require("./b"); a; }\n',
    'in a namespace': 'namespace N { import a = require("./b"); a; export = 1; }\nexport { };\n',
    'extensions': 'import a = require("./b.ts");\nimport c = require("./b.d.ts");\nimport d = require(`./b.ts`);\nimport e = require("x/b.ts");\nimport f = require();\nexport import g = require("../a.mts");\na; c; d; e; f;\n',
    'helpers': 'import b = require("./b");\nasync function f(p) { let { a, ...r } = b as any; return await r ** 2; }\nlet q = p?.a.b ?? 1;\nexport { f };\n',
    'helpers of an export': 'export = async (p) => { let { a, ...r } = p; await r; };\n',
    'dynamic import': {'main.ts': 'import b = require("./b");\nb;\nimport(x);\nimport("./b.ts");\n', 'c.ts': 'export = import(x);\n'},
    'decorated export': '@dec class K { @dec a = 1; static b = K; }\nexport = K;\n',
    'resources': 'import b = require("./b");\nusing a = b.v;\nexport = a;\n',
    'resources and an exported import': 'export import b = require("./b");\nawait using a = b.v;\nexport let c = a;\n',
    'enum': 'import b = require("./b");\nexport enum E { A, B = b.v }\nexport const enum F { A }\nF.A;\n',
    'modules.mts': {'main.mts': 'import b = require("./b.cjs");\nb.a;\n', 'b.cts': 'import c = require("./c.cjs");\nexport let a = c;\n', 'c.cts': 'export = 1;\n', 'd.mts': 'export = 1;\n', 'e.cts': 'let a = 1;\n', 'f.cts': 'export default 1;\nimport("a");\n'},
    'commonjs package': {'main.ts': 'import b = require("./b");\nexport = b;\n', 'package.json': '{ "type": "commonjs" }\n'},
    'nested packages': {'main.ts': 'import b = require("./p/b.js");\nb;\n', 'p/b.ts': 'import c = require("c");\nexport = c;\n', 'p/package.json': '{ }\n'},
    'tags.tsx': {'main.tsx': 'import React = require("react");\nimport { A } from "a";\nexport = <A x={React}><b /></A>;\n'},
    'unused react.tsx': {'main.tsx': 'import React = require("react");\nexport let a = <b />;\n'},
    'other syntax for require.js': {'main.js': 'const a = require("./b.ts");\nmodule.exports = a;\n', 'c.ts': 'export { };\n'},
}
RUNS = {
    'nodenext': ({'main.ts': 'import b = require("./b.cjs");\nimport path = require("path");\nexport import c = require("./b.cjs");\nimport * as self from "./main.js";\nconsole.log(b.a, path.basename("x/y"), self.c === b);\n',
                  'b.cts': 'export = { a: 1 };\n'}, '1 y true\n'),
    'preserve': ({'main.cts': 'import b = require("./b.cjs");\nexport = b;\nconsole.log(b.a, module.exports === b);\n', 'b.cts': 'export = { a: 1 };\n'}, '1 true\n'),
}


def outputs(command, files, flags):
    """Compile a program in a new directory. Returns [JavaScript, map] by source name, and the log."""
    roots = [n for n in files if os.path.splitext(n)[1] in emit.OUTPUTS or n.endswith('.js') and '--allowJs' in flags]
    with tempfile.TemporaryDirectory() as work:
        emit.write(work, files)
        try:
            proc = subprocess.run([*command, '--ignoreConfig', *flags, '--rootDir', '.', '--outDir', '.out', *('./' + n for n in roots)],
                                  cwd=work, capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f'compiler timed out on {roots}')
        if proc.returncode not in (0, 1, 2):
            raise RuntimeError(f'compiler exited {proc.returncode} on {roots}: {proc.stderr[-300:]!r}')
        found = {}
        for name in roots:
            path = Path(work, '.out', emit.output(name) or name)
            if path.is_file():
                source_map = Path(f'{path}.map')
                found[name] = [path.read_bytes().decode('utf-8', 'surrogateescape'),
                               source_map.read_bytes().decode('utf-8', 'surrogateescape') if source_map.is_file() else '']
        return found, (proc.stdout + proc.stderr).decode(errors='replace')


def reference(files, flags):
    key = hashlib.sha256(json.dumps([emit.REVISION, flags, files]).encode('utf-8', 'surrogatepass')).hexdigest()
    entry = CACHE / key[:2] / (key + '.json')
    if entry.exists():
        return json.loads(entry.read_text())
    found, _ = outputs([TSC, '--pretty', 'false'], files, flags)
    entry.parent.mkdir(parents=True, exist_ok=True)
    partial = entry.with_suffix(f'.{os.getpid()}-{os.urandom(4).hex()}.tmp')
    partial.write_text(json.dumps(found))
    partial.replace(entry)
    return found


def program(files, mode):
    """The files of a case. Under Node's modes, they are ES modules unless the case says otherwise."""
    files = files if isinstance(files, dict) else {'main.ts': files, **LIB}
    return {'package.json': '{ "type": "module" }\n', **files} if mode.startswith('node') else files


def compare(binary, case):
    label, files, mode = case
    flags = [*COMMON, *MODES[mode], *(['--allowJs'] if 'main.js' in files else [])]
    files = program(files, mode)
    expected = reference(files, flags)
    own, log = outputs([binary], files, flags)
    rows = []
    for name, (js, source_map) in expected.items():
        actual = own.get(name)
        rows.append({'case': f'{label} ({mode})', 'file': name, 'js': bool(actual) and actual[0] == js, 'map': bool(actual) and actual[1] == source_map,
                     'expected': js, 'actual': actual[0] if actual else log[-300:]})
    for name in sorted(own.keys() - expected.keys()):
        rows.append({'case': f'{label} ({mode})', 'file': name, 'js': False, 'map': False,
                     'expected': '', 'actual': own[name][0], 'status': 'unexpected output'})
    return rows


def execute(binary, mode):
    files = program(RUNS[mode][0], mode)
    with tempfile.TemporaryDirectory() as work:
        emit.write(work, files)
        roots = [n for n in files if n != 'package.json']
        subprocess.run([binary, *COMMON, *MODES[mode], *roots], cwd=work, capture_output=True, timeout=60, check=True)
        proc = subprocess.run(['node', emit.output(roots[0])], cwd=work, capture_output=True, text=True, timeout=60)
        return proc.stdout if proc.returncode == 0 else proc.stderr


def summarize(title, rows):
    print(f"{title}: {sum(r['js'] for r in rows)}/{len(rows)} emissions and {sum(r['map'] for r in rows)}/{len(rows)} maps identical", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('binary', nargs='?', default='.cache/tsbl')
    parser.add_argument('--upstream', action='append', default=[], choices=list(MODES), help='also compare the upstream fixtures in this mode')
    parser.add_argument('--all', action='store_true', help='include the fixtures without this syntax')
    parser.add_argument('--only', default='', help='regular expression selecting fixtures by path')
    parser.add_argument('--jobs', type=int, default=os.cpu_count())
    parser.add_argument('--log', type=Path, default=ROOT / '.cache/interop.jsonl')
    args = parser.parse_args()
    assert subprocess.check_output([TSC, '--version']).strip() == b'Version 7.1.2'
    cases = [(name, files, mode) for mode in MODES for name, files in SAMPLES.items()]
    fixtures = [f for f in emit.fixtures(args.only) if args.all or any(map(SYNTAX.search, f[1].values()))] if args.upstream else []

    # All programs must see the same binary even during a local rebuild.
    with tempfile.TemporaryDirectory() as scratch, ThreadPoolExecutor(args.jobs) as pool:
        binary = shutil.copy2(Path(args.binary).resolve(), Path(scratch, 'tsbl'))
        run = lambda case: compare(binary, case)
        samples = [r for rows in pool.map(run, cases) for r in rows]
        printed = {mode: execute(binary, mode) for mode in RUNS}
        upstream = {mode: [r for rows in pool.map(run, [(*f, mode) for f in fixtures]) for r in rows] for mode in args.upstream}
    everything = samples + [r for rows in upstream.values() for r in rows]
    with args.log.open('w') as log:
        for row in everything:
            print(json.dumps(row), file=log)
    for row in samples:
        if not row['js']:
            print(row['case'], row['file'])
            print('\n'.join(difflib.unified_diff(row['expected'].splitlines(), row['actual'].splitlines(), 'tsc', 'tsbl', lineterm='')))
        elif not row['map']:
            print(row['case'], row['file'], 'has another map')
    summarize('Samples', samples)
    for mode, rows in upstream.items():
        summarize(f'Upstream, {mode}', rows)
    wrong = {mode: text for mode, text in printed.items() if text != RUNS[mode][1]}
    print(f'Runs: {len(RUNS) - len(wrong)}/{len(RUNS)} print what is expected', *map(repr, wrong.items()))
    sys.exit(bool(wrong) or not all(r['js'] and r['map'] for r in everything))


if __name__ == '__main__':
    main()
