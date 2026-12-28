"""Compare the JavaScript of `verbatimModuleSyntax`, `isolatedModules` and `preserveConstEnums` with the pinned native tsc.

Runs the samples below under every combination in MODES and MODULES. Name an upstream mode with
`--upstream` to compare the compiler and conformance fixtures under it too, and split those between
processes with `--shard`. Exits nonzero while anything differs.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse, difflib, hashlib, json, os, re, shutil, subprocess, sys, tempfile

import emit
from emit import ROOT, TSC

COMMON = ['--target', 'esnext', '--jsx', 'preserve', '--noCheck']
MODES = {
    'verbatim': ['--verbatimModuleSyntax'],
    'isolated': ['--isolatedModules'],
    'preserve': ['--preserveConstEnums'],
    'both': ['--verbatimModuleSyntax', '--isolatedModules'],
}
MODULES = {'esnext': ['--module', 'esnext'], 'commonjs': ['--module', 'commonjs']}
CACHE = ROOT / '.cache/isolated-reference'

LIB = {'b.ts': 'export interface I { }\nexport class C { }\nexport const enum E { A = 1, B = "b", C = A << 3 }\nexport enum F { X = 5 }\nexport declare const enum D { Q = 9 }\nexport namespace N { export const enum M { Z = 2 } export interface J { } }\nexport namespace T { export interface K { } }\nexport const v = 1, s = "s";\nexport type { C as OnlyType };\nexport default class { }\n'}
SAMPLES = {
    'imports': 'import d, { I, C, v } from "./b";\nimport * as ns from "./b";\nimport { type I as I2, C as C2 } from "./b";\nimport { type I as I3, type C as C3 } from "./b";\nimport e, { type I as I4 } from "./b";\nimport type { C as C5 } from "./b";\nimport type f from "./b";\nimport { } from "./b";\nimport g, { } from "./b";\nimport "./b";\nimport { x } from "missing";\nlet i: I, c: C2;\nv;\n',
    'exports': 'import { I, C, E, N, T, OnlyType, v as w } from "./b";\nexport { I, C, E, N, T, OnlyType, w };\nexport { I as I1, C as C1, E as E1, N as N1, T as T1, OnlyType as O1 } from "./b";\nexport { type I as I2, type C as C2 } from "./b";\nexport { type I as I3 };\nexport type { C as C4 } from "./b";\nexport type { C as C5 };\nexport { } from "./b";\nexport { };\nexport * from "./b";\nexport type * from "./b";\nexport * as all from "./b";\nexport type * as none from "./b";\n',
    'only types': 'import { I } from "./b";\nimport type { C } from "./b";\nexport type A = I | C;\n',
    'local exports': 'interface I { }\ntype A = 1;\nconst enum E { A }\ndeclare const enum D { A }\nnamespace N { export const enum M { A } }\nnamespace T { export type U = 1 }\nclass C { }\nexport { I, A, E, D, N, T, C, type C as C2 };\n',
    'default interface': 'interface I { }\nexport default I;\n',
    'default type import': 'import { I } from "./b";\nexport default I;\n',
    'default const enum': 'const enum E { A }\nexport default E;\n',
    'default imported const enum': 'import { E } from "./b";\nexport default E;\n',
    'default const enum member': 'import { E } from "./b";\nexport default E.A;\n',
    'default const enum member in brackets': 'import { E, F } from "./b";\nexport default (E.A);\nE["A"];\nF["X"];\n',
    'default namespace member': 'import { N } from "./b";\nexport default N.M;\n',
    'assigned const enum': 'import { E } from "./b";\nexport = E;\n',
    'assigned const enum member': 'import * as b from "./b";\nexport = b.N.M.Z;\n',
    'assigned type': 'import { I } from "./b";\nexport = I;\n',
    'const enums': 'const enum E { A, B = 2, C = "c", D = B | 4, F = -1, "a b" }\nE.A; E["B"]; E.C; E.D; E.F; E["a b"];\nlet x: E = E.A;\nexport const enum G { A = E.B, B }\nG.A; G.B;\ndeclare const enum H { A = 3 }\nH.A;\nexport declare const enum J { A = 3 }\nJ.A;\n',
    'const enums over declarations': '// one\nconst enum E { A } // two\n// three\nconst enum E { B = 1 }\nenum F { A = E.B, B = E.A }\nfunction f() { const enum E { Z } return E.Z; }\n{ const enum E { Y = 4 } E.Y; }\nE.A + E.B;\n',
    'imported const enums': 'import { E, F, D, N } from "./b";\nimport * as b from "./b";\nE.A; E["B"]; F.X; D.Q; N.M.Z;\nb.E.C; b.N.M.Z; b.E["A"];\nenum G { A = E.A, B = F.X, C = b.F.X, D = E.B }\n',
    'imported const enum as a type': 'import { E } from "./b";\nlet e: E, f: E.A;\n',
    'imported enum in an enum': 'import { F } from "./b";\nexport enum G { A = F.X }\n',
    'imported constants in an enum': 'import { s, v } from "./b";\nexport enum G { A = s, B = v, C = `${s}!`, D = s.length }\n',
    'one const enum import': 'import { E } from "./b";\nimport { N } from "./b";\nE.A;\nN.M.Z;\n',
    'aliased const enum': {'main.ts': 'import { Q, all } from "./c";\nQ.A; all.E.A; all.N.M.Z;\n', 'c.ts': 'export { E as Q } from "./b";\nexport * as all from "./b";\n', **LIB},
    'namespaces of const enums': 'namespace N { export const enum E { A } }\nnamespace N.O.P { export const enum E { A } }\nnamespace T { export interface I { } }\nnamespace T.U { type A = 1 }\nN.E.A; N.O.P.E.A;\nexport namespace M { const enum E { A } E.A; export let a = E.A; }\nnamespace V { export const enum E { A } export let b = E.A; function f(E: any) { return V.E.A; } }\nexport namespace W { export const enum E { A } }\ndeclare namespace X { const enum E { A } }\nX.E.A;\n',
    'import equals': 'import a = N.E;\nimport b = N.M;\nimport c = N.x;\nimport d = N.I;\nimport used = N.E;\nimport chain = used;\nexport import f = N.E;\nexport import g = N.I;\nexport import h = N.M;\nused.A; chain.A;\nnamespace N { export const enum E { A } export namespace M { export const enum F { B } } export let x = 1; export interface I { } }\n',
    'import equals in a script': 'import a = N.E;\nimport b = N.M;\nimport c = N.x;\nimport d = N.I;\na.A;\nnamespace N { export const enum E { A } export namespace M { export const enum F { B } } export let x = 1; export interface I { } }\nconst enum K { A }\nK.A;\n',
    'import equals in a namespace': 'namespace N { export const enum E { A } export let x = 1; export interface I { } }\nnamespace P { import a = N.E; import b = N.x; import c = N.I; export import d = N.E; export import e = N.x; export import f = N.I; a.A; d.A; }\nexport { P };\n',
    'exported alias of an alias': 'namespace N { export const enum E { A } }\nimport a = N.E;\nexport import b = a;\nimport c = N;\nexport import d = c.E;\n',
    'type import equals': 'import type a = require("./b");\nimport b = require("./b");\nimport c = require("./b");\nexport import d = require("./b");\nimport e = b.E;\nc.E.A;\nlet x: b.I;\n',
    'require as a type': 'import b = require("./b");\nlet x: b.I;\nexport { };\n',
    'assigned class': 'import b = require("./b");\nclass K extends b.C { }\nexport = K;\n',
    'script globals': {'main.ts': 'G.A;\nenum H { A = G.A }\nlet t: G;\n', 'c.ts': 'const enum G { A = 4 }\n'},
    'module without exports left': 'import { I } from "./b";\nlet i: I;\n',
    'comments': '/*1*/ import { /*2*/ type I /*3*/, /*4*/ C /*5*/ } from "./b"; // 6\n// 7\nimport { type E /*8*/ } from "./b"; // 9\n/*10*/ export { /*11*/ type I /*12*/ }; // 13\n// 14\nexport const enum Z { /*15*/ A /*16*/, // 17\n    B = A /*18*/ } // 19\nZ.A /*20*/;\n',
    'attributes': 'import j from "./b" with { type: "json" };\nimport { type I } from "./b" with { a: "b" };\nexport { type C } from "./b" with { a: "b" };\n',
    'shadowed imports': 'import { E, C } from "./b";\nfunction f(E: { A: 1 }, C: any) { return E.A + C; }\n{ const E = { A: 1 }; E.A; }\nE.A;\n',
    'names of types': 'import { I, OnlyType, N, type C } from "./b";\nimport d, * as ns from "./b";\n(I as any).x; I; new OnlyType; N.M.Z; ns.N.M; C; d;\nexport default I;\nexport { ns, d as e };\n',
    'split script namespace': {'main.ts': 'namespace P { export let b = a + 1; f(E.A); }\nenum Q { C = A, D = f() }\n', 'c.ts': 'namespace P { export let a = 1; export const enum E { A } }\nenum Q { A = 6 }\n'},
    'import in a block': '{ import a = require("./b"); }\n',
    'merged imports': 'import { I, E } from "./b";\nconst I = 1;\ninterface E { }\nI; E.A;\n',
    'shorthand and spread': 'import { E, C, v } from "./b";\nlet o = { E, C, v }, { a = E.A } = o as any;\nf(E, ...[E.B]);\n[E.A]: 1;\nlet k = { [E.B]: E.A, [E.A]() { } };\nclass K { [E.B] = E.A; static { E.C; } }\n',
    'preserved in functions': 'function f() { const enum E { A } return E.A; }\nfunction g(x = E.B) { return x; }\nconst enum E { B = 7 }\nswitch (1) { case E.B: const enum L { M } L.M; }\nexport { f, g };\n',
    'merged enum and namespace': 'const enum E { A }\nnamespace E { export let x = E.A; }\nexport { E };\nE.x; E.A;\n',
    'modules.mts': {'main.mts': 'import { a, type T } from "./b.cjs";\nimport { type T as U } from "./b.cjs";\nexport const enum Z { A }\nZ.A;\n', 'b.cts': 'export let a = 1;\nexport type T = 1;\nexport const enum Y { A }\nY.A;\n', 'c.cts': 'import b = require("./b.cjs");\nimport unused = require("./b.cjs");\nb.a; b.Y.A;\nexport = b;\n'},
    'script.js': {'main.ts': 'import { q } from "./m.js";\nimport { E } from "./b";\nq;\n', **LIB},
    'tags.tsx': {'main.tsx': 'import React, { type FC } from "react";\nimport { E, C as Tag, I } from "./b";\n<Tag a={E.A} {...E} />;\n<div>{E.B}</div>;\n', **LIB},
    'unused react.tsx': {'main.tsx': 'import * as React from "react";\nimport { h } from "h";\nexport { };\n<a />;\n', **LIB},
}
DECORATED = 'import { C, E, I, F } from "./b";\nimport type { C as T } from "./b";\nimport { type C as U, C as W } from "./b";\ndeclare const dec: any;\n@dec class K {\n    @dec a: C;\n    @dec b: E;\n    @dec c: I;\n    @dec d: T;\n    @dec e: U;\n    @dec f(x: F, y: W): E { return E.A; }\n    constructor(@dec z: E) { }\n}\n'
EXTRA = [
    ('decorators', DECORATED, ['--experimentalDecorators']),
    ('metadata', DECORATED, ['--experimentalDecorators', '--emitDecoratorMetadata']),
    ('metadata of a const enum', 'import { E } from "./b";\ndeclare const dec: any;\nclass K { @dec a: E; }\n', ['--experimentalDecorators', '--emitDecoratorMetadata']),
    ('classic tags', SAMPLES['tags.tsx'], ['--jsx', 'react']),
    ('classic unused tags', SAMPLES['unused react.tsx'], ['--jsx', 'react']),
    ('automatic tags', SAMPLES['tags.tsx'], ['--jsx', 'react-jsx']),
    ('older target', SAMPLES['shorthand and spread'], ['--target', 'es2015']),
    ('older target enums', SAMPLES['const enums over declarations'], ['--target', 'es2015']),
    ('imported helpers', 'import { E, type I } from "./b";\nlet { a, ...b } = E as any;\nexport { b };\n', ['--target', 'es2015', '--importHelpers']),
    ('helpers in a script', {'main.ts': 'let { a, ...b } = {} as any;\n'}, ['--target', 'es2015', '--importHelpers']),
    ('no comments', SAMPLES['comments'], ['--removeComments']),
    ('rewritten extensions', {'main.ts': 'import { type I, C } from "./b.ts";\nimport { type I as J } from "./b.ts";\nexport { type I } from "./b.ts";\n', **LIB}, ['--rewriteRelativeImportExtensions']),
    ('overridden', SAMPLES['imported const enums'], ['--preserveConstEnums', 'false']),
]


def compiled(command, files, flags):
    """Compile a program in a new directory. Returns JavaScript by source name, and the log."""
    roots = [n for n in files if os.path.splitext(n)[1] in emit.OUTPUTS]
    with tempfile.TemporaryDirectory() as work:
        emit.write(work, files)
        try:
            proc = subprocess.run([*command, *flags, '--rootDir', '.', '--outDir', '.out', *('./' + n for n in roots)],
                                  cwd=work, capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f'compiler timed out on {roots}')
        if proc.returncode not in (0, 1, 2):
            raise RuntimeError(f'compiler exited {proc.returncode} on {roots}: {proc.stderr[-300:]!r}')
        found = {}
        for name in filter(emit.output, roots):
            path = Path(work, '.out', emit.output(name))
            if path.is_file():
                found[name] = path.read_bytes().decode('utf-8', 'surrogateescape')
        return found, (proc.stdout + proc.stderr).decode(errors='replace')


def reference(files, flags):
    key = hashlib.sha256(json.dumps([emit.REVISION, flags, files]).encode('utf-8', 'surrogatepass')).hexdigest()
    entry = CACHE / key[:2] / (key + '.json')
    if entry.exists():
        return json.loads(entry.read_text())
    found, log = compiled([TSC, '--ignoreConfig', '--pretty', 'false'], files, flags)
    if log != 'timeout':
        entry.parent.mkdir(parents=True, exist_ok=True)
        partial = entry.with_suffix(f'.{os.getpid()}-{id(files)}.tmp')
        partial.write_text(json.dumps(found))
        partial.replace(entry)
    return found


def compare(binary, label, files, flags):
    if not any(map(emit.output, files)):
        return []
    expected = reference(files, flags)
    actual, log = compiled([binary], files, flags)
    return [{'case': label, 'file': name, 'status': 'identical' if actual.get(name) == text else 'mismatch' if name in actual else 'execution failure',
             **({} if actual.get(name) == text else {'expected': text, 'actual': actual.get(name), 'log': log[-300:]})}
            for name, text in expected.items()] + [
                {'case': label, 'file': name, 'status': 'unexpected output', 'expected': '', 'actual': actual[name], 'log': log[-300:]}
                for name in sorted(actual.keys() - expected.keys())]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('binary', nargs='?', default='.cache/tsbl')
    parser.add_argument('--upstream', default='', help='mode and module for the fixtures, as in verbatim/esnext')
    parser.add_argument('--only', default='', help='regular expression selecting fixtures by path')
    parser.add_argument('--containing', default='', help='regular expression that a fixture has to contain')
    parser.add_argument('--shard', default='0/1', help='which part of the fixtures to run, as in 0/2')
    parser.add_argument('--jobs', type=int, default=os.cpu_count())
    parser.add_argument('--log', type=Path, default=ROOT / '.cache/isolated.jsonl')
    parser.add_argument('--show', type=int, default=0, help='how many differences to print')
    args = parser.parse_args()
    assert subprocess.check_output([TSC, '--version']).strip() == b'Version 7.1.2'
    if args.upstream:
        mode, module = args.upstream.split('/')
        at, of = map(int, args.shard.split('/'))
        flags = [*MODULES[module], *COMMON, *MODES[mode]]
        cases = [(label, files, flags) for label, files in [c for c in emit.fixtures(args.only) if re.search(args.containing, '\n'.join(c[1].values()))][at::of]]
    else:
        cases = []
        for mode, module in ((mode, module) for mode in MODES for module in MODULES):
            for label, source, extra in [*((name, source, []) for name, source in SAMPLES.items()), *EXTRA]:
                files = source if isinstance(source, dict) else {'main.ts': source, **LIB}
                cases.append((f'{mode}/{module}: {label}', files, [*MODULES[module], *COMMON, *MODES[mode], *extra]))
    # All programs must see the same binary even during a local rebuild.
    with tempfile.TemporaryDirectory() as scratch, ThreadPoolExecutor(args.jobs) as pool:
        binary = shutil.copy2(Path(args.binary).resolve(), Path(scratch, 'tsbl'))
        rows = [r for found in pool.map(lambda case: compare(binary, *case), cases) for r in found]
    with args.log.open('w') as log:
        for row in rows:
            print(json.dumps(row), file=log)
    failed = [r for r in rows if r['status'] != 'identical']
    print(f"{args.upstream or 'Samples'}: {len(rows) - len(failed)}/{len(rows)} emissions identical")
    for row in failed[:None if not args.upstream else args.show]:
        print(' ', row['case'], row['file'], row['status'])
    for row in failed[:args.show]:
        print(f"--- {row['case']} {row['file']}")
        print('\n'.join(difflib.unified_diff(row['expected'].split('\n'), (row['actual'] or row['log']).split('\n'), 'tsc', 'tsbl', lineterm='', n=1)))
    sys.exit(bool(failed) or not rows)


if __name__ == '__main__':
    main()
