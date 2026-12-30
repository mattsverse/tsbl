"""Compare TSBL's CommonJS output and its source maps with the pinned native tsc, byte for byte.

Covers the samples below and every upstream 7.1.2 compiler and conformance fixture under one fixed
configuration, FLAGS. The samples also run with `--importHelpers`, and Node checks that the ones in
RUNS behave alike. Exits nonzero while any JavaScript or source map differs.
"""
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import argparse, hashlib, json, os, re, shutil, subprocess, sys, tempfile

import emit
from emit import ROOT, TSC

FLAGS = ['--module', 'commonjs', '--target', 'esnext', '--jsx', 'preserve', '--noCheck', '--sourceMap']
CACHE = ROOT / '.cache/commonjs-reference'
CACHE_FORMAT = '1'

SAMPLES = {
    'default function and namespace': 'export default function f() { return f.a; }\nexport namespace f { export let a = 1; }\nf.a++;\n',
    'default function and local namespace': 'export default function f() { return f.a; }\nnamespace f { export let a = 1; }\nexport { f as g };\nf();\n',
    'default class and namespace': 'export default class C { }\nexport namespace C { export let a = 1; }\nnew C;\n',
    'function and namespace': 'export function f() { return f.a; }\nexport namespace f { export let a = 1; }\nexport { f as g, f as default };\nf();\n',
    'class, enum and namespace': 'export class C { }\nexport namespace C { export let a = 1; }\nexport enum E { A }\nexport namespace E { export let b = E.A; }\nexport { C as D, E as F };\nnamespace N { export let c = C.a; }\nexport { N, N as M };\n',
    'exported aliases': 'namespace x { export class c { static s = 1 }\nexport namespace n { export let v = 1; export function f() { } }\nexport enum e { A }\nexport interface I { } }\nexport import a = x.c;\nexport import n = x.n;\nexport import f = x.n.f;\nexport import e = x.e;\nimport local = x.c;\nexport import v = n.v;\nexport import I = x.I;\nnew a; new a(); f(); f``; n.f(); n.v++; e.A; new local; v;\nlet o = { a, f, b: a }, i: I;\nfunction g(a: any) { return a + f(); }\nexport { a as again, local as other };\nexport namespace y { export import a = x.c; new a; import q = a; new q; }\n',
    'exported require': {'main.ts': 'export import a = require("./b");\nexport import /*1*/ b /*2*/ = require(/*3*/ "./b" /*4*/); // end\nimport c /*5*/ = require("./b");\na.x; b.x; c.x;\nexport { c as d, a as e };\n', 'b.ts': 'export let x = 1;\n'},
    'export assignments': {'main.ts': 'import self = require("./main");\nexport = self;\n', 'b.ts': 'let v = 1 as any;\nexport declare export = v;\n', 'c.ts': 'interface I { }\nexport = I;\n', 'd.ts': '/*a*/ export = /*b*/ 1 + 2 /*c*/; // d\n// e\n', 'e.ts': 'function f() { }\nnamespace f { export let a = 1; }\nexport = f;\n'},
    'names of modules': {'main.ts': 'import a from ".";\nimport { b } from "./";\nimport { c } from "..";\nimport { d } from "../";\nimport { e } from "./9a-b.c";\nimport { f } from "a/_";\nimport * as g from "\\u0061/x";\nimport h, { default as i } from \'x"y\';\nimport "z\\n";\nimport t from `t`;\n[a, b, c, d, e, f, g, h, i, t];\n'},
    'comments around names': 'export function /*1*/ f /*2*/ (/*3*/) { }\nexport class /*4*/ C /*5*/ { }\nexport default /*6*/ class /*7*/ D /*8*/ { }\nexport const /*9*/ a /*10*/ = /*11*/ 1 /*12*/, /*13*/ b /*14*/ = () => { } /*15*/; // 16\nlet x = 1, /*17*/ y /*18*/ = 2;\nexport { /*19*/ x /*20*/ as /*21*/ z /*22*/, /*23*/ f /*24*/ as /*25*/ g /*26*/, y /*27*/ } /*28*/; // 29\n/*30*/ export * /*31*/ as /*32*/ ns /*33*/ from /*34*/ "q" /*35*/;\nx = 3; /*36*/ x++ /*37*/;\n',
    'comments in patterns': 'export const { /*1*/ a /*2*/, /*3*/ b /*4*/ : /*5*/ c /*6*/ = /*7*/ 1 /*8*/, /*9*/ d /*10*/ = 2, /*11*/ ...r /*12*/ } = o, [/*13*/ e /*14*/, , /*15*/ f = 3 /*16*/, /*17*/ ...s /*18*/] /*19*/ = /*20*/ p;\n',
    'patterns over lines': 'export const {\n    // one\n    a,\n    b: { c, d = 2 }, // two\n    ...r\n} = o;\nexport let [\n    e, // three\n    f = 1\n] = p, g = 1, { } = q;\n',
    'patterns with aliases': 'export let { a, b: [b] } = o, c = 1;\nexport { a as x, b as y, b as "z z" };\n[a, b] = p;\n({ a, q: b = 1, ...c } = p);\nfor (a of p) { }\nfor ([a] of p) { }\nlet v = ([a] = p), w = (a = b = c);\n({ a } = { a });\n',
    'updates': 'export let a = 1;\nlet b = 1;\nexport { a as x, b, b as c };\na++; ++a; a--; b++; ++b;\nlet p = a++, q = ++b, r = b--, s = (a++, b++);\nfor (a = 0; a < 1; a++, b++) { }\na += b; b **= 2; b ??= a;\nexport function f() { return a++ + b--; }\nfunction g(z = b++) { return b++; }\nexport default function (z = b++) { return () => b++; }\nexport const h = () => b++;\nexport class K { m(z = b++) { return b++; } static { b++; b = b++; } [b++] = b++; }\n',
    'declared and overloaded functions': 'declare function f(): void;\nfunction g(a: string): void;\nfunction g(a: any) { }\nexport function h(a: string): void;\nexport function h(a: any) { }\nexport { f, f as "f f", g, g as g2, h as h2, h as default };\n',
    'declared values': 'declare const a: number, b: string;\ndeclare class C { }\ndeclare enum E { A }\ndeclare namespace N { let n: number; }\nexport { a, b as c, C, E, N, E as F };\nexport declare let z: number;\nexport declare function y(): void;\nz; y(); a;\n',
    'escaped names': 'export const \\u0061 = 1, b\\u{62} = () => \\u0061;\nexport function \\u0063() { return bb; }\nexport class D\\u0064 { }\nlet \\u0065 = 1;\nexport { \\u0065, \\u0065 as \\u0066, a as "\\u0067" };\n\\u0061 + a + { \\u0061 }.\\u0061;\n\\u0065++;\nexport let { \\u0068, i: \\u0069, j = \\u0061 } = o;\nimport { \\u006b, l as \\u006d } from "x";\nk(m, \\u006b);\nexport { \\u006e, o as \\u0070 } from "y";\nimport * as \\u0071 from "z";\nq;\n',
    'nested statements': 'export {};\nif (a) export var v1; else export var v2;\nif (a) var w1; else var w2 = 1;\nwhile (a) export var v3;\nfor (;;) export var v4;\nfor (var i = 0; ;) export var v5 = 1, v6 = 2;\nfor (var k in o) k;\nfor (var [m] of o) ;\nl: export var v7;\nl: var w3 = 1;\nwith (a) export var v8;\ndo var w4 = 1; while (a)\ntry { var w5 = 1; } catch (e) { var w6 = e; } finally { var w7 = 1; }\nswitch (a) { case 1: var w8 = 1; default: var w9 = 2; }\nexport { w1, w2, i, k, m, w3, w4, w5, w6, w7, w8, w9 };\n',
    'imports merged with exports': 'import A, { B, C, type T } from "x";\nexport function A() { }\nexport class B { }\nexport const C = 1;\nA(); new B; C; A.x = 1;\nfunction f(A: any) { return A(B); }\n',
    'imports used in every way': 'import d, { f, g as h, "a b" as s } from "x";\nimport * as ns from "y";\nf(); f``; f?.(); f.call(); new f; (f)(); (f as any)(); f!(); d(); s(); h`${f()}`;\nlet o = { f, h: h, [d]: s, ns }, { a = f, [d]: b } = o;\nclass K extends f { @h x = d; @(f()) m() { } }\nexport { f, h as i, d as default, ns as j, s as "c d", ns };\nexport default f;\ntypeof f; delete ns.x; f = 1; ns.x++;\nlabel: for (const f of d) { f(); break label; }\n',
    'type-only and unused imports': {'main.ts': 'import { I, C, T, type D, E } from "./b";\nimport type * as q from "./b";\nimport * as r from "./b";\nimport u from "./b";\nlet i: I, c: C = new C, t: T = new T, d: D, e = E.A;\nexport { I, C, T, D };\nexport { I as I2, C as C2, T as T2 } from "./b";\nexport type { C as C3 } from "./b";\nexport * from "./b";\nexport type * from "./b";\n', 'b.ts': 'export interface I { }\nexport class C { }\nclass U { }\nexport type { U as T };\nexport class D { }\nexport const enum E { A = 1 }\nexport default 1;\n'},
    're-exports': 'export * from "a";\nexport * as b from "a";\nexport * as default from "a";\nexport * as "x y" from "a";\nexport { c, d as e, default as f, default, "g h" as i, j as "k l" } from \'a\';\nexport { } from "a";\nexport { };\nimport { } from "a";\nimport "a";\n',
    'dynamic imports': 'import("a"); import(`a`); import(b); import(b + "c"); import("a", { with: { } }); import();\nasync function f() { const { a } = await import("./a"); for await (const c of (await import(a)).b) { } }\nimport.meta.url;\nimport(import("a") as any).then();\n',
    'dynamic import in a script': 'let a = import("a");\nif (a) { var b = 1; }\n',
    'script': '"use client";\nlet a = 1;\nnamespace N { export let b = a; }\nimport q = N.b;\nq;\n',
    'directives': '"use client"; // a\n"use strict"; // b\n\n// c\nimport { a } from "a"; // d\n// e\na; // f\nexport { b } from "b"; // g\n// h\n',
    'unnamed': 'export class { }\nexport default function () { }\nexport default class { static a = 1 }\nexport default () => { };\nexport default a = 1;\n',
    'more than fifty names': ''.join(f'export let a{i} = {i};\n' for i in range(53)),
    'comments around split declarations': 'export const /*1*/ a = () => { } /*2*/, /*3*/ b /*4*/ = 1 /*5*/; // 6\nexport let c = 1 /*7*/, d = class { } /*8*/, e = 2 /*9*/; /*10*/\nexport const f = function () { } /*11*/;\nexport { a as x };\n',
    'comments in patterns': 'export let a, b, c;\nexport { a as x, b as y };\n[/*1*/ a /*2*/, /*3*/ b /*4*/ = 1 /*5*/] = p;\n({ /*6*/ a /*7*/, /*8*/ q /*9*/ : /*10*/ b /*11*/ = 2 /*12*/, ...c /*13*/ } = p);\nexport const { /*14*/ d /*15*/, e: /*16*/ [f /*17*/] } = p;\nexport { d as z, f as w };\n',
    'reserved names': 'const exports = 1, require = 2, module = 3, Promise = 4, Object = 5;\nexport { exports as a };\nimport { x } from "x_1";\nlet x_1_1 = x, x_1_2, _a, tslib_1;\nx_1_2++;\nexport { x_1_2 };\nlet z = x_1_2++;\nexport const { ...rest } = _a;\nexport { rest as r };\n',
    'operators over lines': 'import { a, b } from "x";\nexport let c = 1;\na\n    && b\n    || c;\nb.\n    d\n    .e;\n[\n    a, b,\n    c\n];\na ?\n    b :\n    c;\nb(\n    a,\n    c);\n({\n    a, b,\n    c });\n',
    'tags.tsx': {'main.tsx': 'import { a, B, c as d } from "x";\nimport * as N from "y";\nexport let e = 1, F = 2;\nexport { };\n<a x={a} />; <B>{B}</B>; <d></d>; <N.C {...e} />; <e />; <F></F>; <N.c.d>\n    <a></a>\n</N.c.d>; <p />;\nfunction g(a: any) { return <a />; }\n'},
    'unused tag.tsx': {'main.tsx': 'import { a } from "x";\nexport { };\n<a />;\n'},
    'modules stay modules.mts': {'main.mts': 'import { a } from "./b.cjs";\na;\n', 'b.cts': 'export let a = 1;\na++;\n', 'c.mts': 'type T = 1;\nexport { type T };\n', 'd.mts': '"use strict";\nexport let a = 1;\n'},
    'underscored parameters': 'namespace N_ { let N_ = 1; export let a = N_; }\nenum E_ { A = f(), E_ = A }\nexport { N_, E_ };\n',
}
RUNS = {
    'live bindings': ({'main.ts': 'import { n, add, C, D, now } from "./b";\nimport * as b from "./b";\nadd(); add();\nconsole.log(n, b.n, b.m, now(), new C() instanceof D, b.default(), b.default.tag, b.Color.Red);\n',
                       'b.ts': 'import { value as v } from "./c";\nexport let n = 0;\nexport { n as m };\nexport function add() { n++; }\nnamespace X { export class K { } }\nexport import C = X.K;\nexport import D = C;\nexport const now = () => [v, new C() instanceof X.K].join();\nexport default function f() { return f.tag; }\nnamespace f { export let tag = "t"; }\nexport enum Color { Red = 3 }\n',
                       'c.ts': 'export let { value, ...others } = { value: 1, x: 2 };\nvalue += Object.keys(others).length;\n'}, '2 2 2 2,true true t t 3\n'),
    'destructuring exports': ({'main.ts': 'import * as b from "./b";\nconsole.log(b.a, b.x, b.c, b.d, b.last);\n',
                               'b.ts': 'export let a = 1, c = 2;\nlet d = 0;\nexport { a as x, d };\n[a, c] = [c, a];\n({ d = 7 } = {} as any);\nexport const last = d++;\n'}, '2 2 1 8 7\n'),
}


def outputs(command, files, extra):
    """Compile a program in a new directory. Returns [JavaScript, map] by source name, and the log."""
    roots = [n for n in files if os.path.splitext(n)[1] in emit.OUTPUTS]
    with tempfile.TemporaryDirectory() as work:
        emit.write(work, files)
        try:
            proc = subprocess.run([*command, '--ignoreConfig', *FLAGS, *extra, '--rootDir', '.', '--outDir', '.out', *('./' + n for n in roots)],
                                  cwd=work, capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            return {}, 'timeout'
        found = {}
        for name in filter(emit.output, roots):
            path = Path(work, '.out', emit.output(name))
            if path.is_file():
                source_map = Path(f'{path}.map')
                found[name] = [path.read_bytes().decode('utf-8', 'surrogateescape'),
                               source_map.read_bytes().decode('utf-8', 'surrogateescape') if source_map.is_file() else '']
        return found, (proc.stdout + proc.stderr).decode(errors='replace')


def reference(files, extra=()):
    key = hashlib.sha256(json.dumps([CACHE_FORMAT, emit.REVISION, FLAGS, extra, files]).encode('utf-8', 'surrogatepass')).hexdigest()
    entry = CACHE / key[:2] / (key + '.json')
    if entry.exists():
        return json.loads(entry.read_text())
    found, log = outputs([TSC, '--pretty', 'false'], files, extra)
    ref = {'out': found, 'syntax': bool(re.search(r'error TS(1\d{3}|17\d{3}):', log))}
    if log != 'timeout':
        entry.parent.mkdir(parents=True, exist_ok=True)
        partial = entry.with_suffix(f'.{os.getpid()}.tmp')
        partial.write_text(json.dumps(ref))
        partial.replace(entry)
    return ref


def compare(binary, cases, extra=()):
    rows = []
    for label, files in cases:
        if not any(map(emit.output, files)):
            continue
        ref = reference(files, extra)
        own, log = ({}, '') if not ref['out'] else outputs([binary], files, extra)
        for name, (js, source_map) in ref['out'].items():
            row = {'case': label, 'file': name, 'syntax': ref['syntax']}
            rows.append(row)
            if name not in own:
                row.update(status='execution failure', detail=log[-300:], map='missing')
                continue
            same = own[name][0] == js
            row['status'] = 'identical' if same else 'mismatch'
            row['map'] = 'identical' if own[name][1] == source_map else 'different'
            if not same:
                row.update(expected=js, actual=own[name][0])
            elif row['map'] != 'identical':
                row.update(expected_map=source_map, actual_map=own[name][1])
    return rows


def execute(binary, files):
    """What Node prints for the program, whose first file is the entry."""
    with tempfile.TemporaryDirectory() as work:
        emit.write(work, files)
        subprocess.run([binary, *FLAGS, '--rootDir', '.', '--outDir', '.out', *files], cwd=work, capture_output=True, timeout=60)
        proc = subprocess.run(['node', Path('.out', emit.output(next(iter(files))))], cwd=work, capture_output=True, text=True, timeout=60)
        return proc.stdout if proc.returncode == 0 else proc.stderr


def summarize(title, rows):
    count = lambda field: sum(r[field] == 'identical' for r in rows)
    print(f"{title}: {count('status')}/{len(rows)} emissions and {count('map')}/{len(rows)} maps identical", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('binary', nargs='?', default='.cache/tsbl')
    parser.add_argument('--only', default='', help='regular expression selecting fixtures by path')
    parser.add_argument('--samples', action='store_true', help='skip the upstream fixtures')
    parser.add_argument('--jobs', type=int, default=os.cpu_count())
    parser.add_argument('--log', type=Path, default=ROOT / '.cache/commonjs.jsonl')
    args = parser.parse_args()
    assert subprocess.check_output([TSC, '--version']).strip() == b'Version 7.1.2'

    # All programs must see the same binary even during a local rebuild.
    with tempfile.TemporaryDirectory() as scratch, ProcessPoolExecutor(args.jobs) as pool:
        binary = shutil.copy2(Path(args.binary).resolve(), Path(scratch, 'tsbl'))
        local = [(name, files if isinstance(files, dict) else {'main.ts': files}) for name, files in SAMPLES.items()]
        plain = [pool.submit(compare, binary, [case]) for case in local]
        helped = [pool.submit(compare, binary, [case], ('--importHelpers',)) for case in local]
        ran = {name: pool.submit(execute, binary, files) for name, (files, _) in RUNS.items()}
        cases = [] if args.samples else list(emit.fixtures(args.only))
        # Neighbors in the listing take alike long, so each batch gets cases from all over.
        step = max(1, len(cases) // 25)
        batches = [pool.submit(compare, binary, cases[i::step]) for i in range(min(step, len(cases)))]
        samples = [r for f in plain + helped for r in f.result()]
        rows = [r for f in batches for r in f.result()]
        failed = [(name, f.result()) for name, f in ran.items() if f.result() != RUNS[name][1]]
    with args.log.open('w') as log:
        for row in samples + rows:
            print(json.dumps(row), file=log)
    summarize('Samples', samples)
    for row in samples:
        if row['status'] != 'identical' or row['map'] != 'identical':
            print(' ', row['case'], row['file'], row['status'], 'map', row['map'])
    print(f'Runs: {len(RUNS) - len(failed)}/{len(RUNS)} print what is expected')
    for name, printed in failed:
        print(' ', name, repr(printed))
    if rows:
        summarize('Upstream', rows)
        summarize('  valid syntax', [r for r in rows if not r['syntax']])
        summarize('  syntax errors in fixture', [r for r in rows if r['syntax']])
    sys.exit(bool(failed) or any(r['status'] != 'identical' for r in samples + rows) or any(r['map'] != 'identical' for r in samples + rows))


if __name__ == '__main__':
    main()
