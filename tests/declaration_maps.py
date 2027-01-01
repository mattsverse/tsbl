"""Compare TSBL's declaration maps with TypeScript 7.1.2, byte for byte.

Both compilers run as commands in directories of their own with the same sources and options.

  options     programs under output, line ending, BOM, root and map options: every written file must match
  errors      options that can't be combined, and outputs that would overwrite each other: the messages and
              the exit status and every file written must match
  samples     sources that cover the declaration syntax and inferred types
  upstream    the upstream fixtures of UPSTREAM, or with --corpus every compiler and conformance fixture

Every program also runs without --declarationMap, whose declarations must be the same but for the last line.
A fixture passes only if its entire output tree matches.
What tsc writes is cached. Nothing here is used at run time by TSBL.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse, collections, hashlib, json, re, subprocess, sys, tempfile

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / '.cache/upstream/tsc/testdata/tests/cases'
TSC = ROOT / '.cache/reference/node_modules/.bin/tsc'
CACHE = ROOT / '.cache/declaration-maps-reference'
OPTION = re.compile(r'^[ \t]*//[ \t]*@(\w+)[ \t]*:[ \t]*([^\r\n]*)', re.M)
COMMON = ['--target', 'esnext', '--module', 'esnext']
MAPS = [*COMMON, '--declaration', '--declarationMap', '--emitDeclarationOnly']
# Options of fixtures that change declarations.
PASSED = {k.lower(): '--' + k for k in ('strict', 'strictNullChecks', 'exactOptionalPropertyTypes', 'stripInternal', 'removeComments')}
COMMENT = re.compile(rb'(?:\r?\n)?//# sourceMappingURL=[^\r\n]*$')


def execute(command, files, args):
    """What a command prints, its status, and the files that it writes or changes."""
    with tempfile.TemporaryDirectory() as work:
        work = Path(work).resolve()
        for name, data in files.items():
            path = work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        try:
            config = [] if '-p' in args or '--project' in args else ['--ignoreConfig']
            run = subprocess.run([*map(str, command), *config, *args], cwd=work, capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            return {'status': 'timeout', 'text': '', 'files': {}}
        written = {}
        for path in sorted(work.rglob('*')):
            name = str(path.relative_to(work))
            if path.is_file() and files.get(name) != (data := path.read_bytes()):
                written[name] = data.replace(str(work).encode(), b'<work>').decode('latin-1')
        text = (run.stdout + run.stderr).decode('utf-8', 'replace').replace(f'{work}/', '')
        return {'status': run.returncode, 'text': text, 'files': written}


def reference(files, args):
    key = hashlib.sha256(json.dumps(['3', args, {k: v.decode('latin-1') for k, v in files.items()}]).encode()).hexdigest()
    entry = CACHE / f'{key}.json'
    if entry.exists():
        return json.loads(entry.read_text())
    command = [TSC, '--pretty', 'false']
    result = execute(command, files, args)
    if result['status'] != 'timeout':
        CACHE.mkdir(parents=True, exist_ok=True)
        # Distinct fixtures can have identical inputs. Give concurrent
        # writers private staging files and publish only complete results.
        with tempfile.NamedTemporaryFile('w', dir=CACHE, delete=False) as staging:
            json.dump(result, staging)
        Path(staging.name).replace(entry)
    return result


def is_map(name):
    return name.endswith('.map')


def compare(binary, files, args):
    """The verdict on one program, and the names of the files that differ."""
    expected, actual = reference(files, args), execute([binary], files, args)
    if expected['status'] == 'timeout':
        return 'skipped', []
    if actual['status'] not in (0, 1, 2):
        return 'crash', [actual['text'][-300:]]
    plain = execute([binary], files, [a for a in args if a != '--declarationMap'])
    if plain['status'] not in (0, 1, 2):
        return 'crash without maps', [plain['text'][-300:]]
    texts = {n: COMMENT.sub(b'', t.encode('latin-1')).rstrip() for n, t in actual['files'].items() if not is_map(n)}
    if texts != {n: t.encode('latin-1').rstrip() for n, t in plain['files'].items() if not is_map(n)}:
        return 'changed by the flag', sorted(texts)
    # A fixture can emit several declaration/map pairs. Compare the union of
    # paths so a missing, extra or differing sibling cannot be hidden.
    outputs = expected['files'].keys() | actual['files'].keys()
    wrong = sorted(n for n in outputs if expected['files'].get(n) != actual['files'].get(n))
    if any(not is_map(n) for n in wrong):
        return 'other declarations', wrong
    return 'mismatch' if wrong else 'identical', wrong


SOURCE = '''\ufeff/*! kept */
/** Doc of a */
export const a = 1, b: Map<string, number[]> = new Map();
export interface I<T extends object = {}> { readonly x?: T; m(y: "é😀", ...rest: T[]): asserts y; -readonly?: 1 }
/** Doc of C */
export abstract class C extends Array<string> implements I<{}> {
    constructor(private readonly p: string, public q = 2) { super() }
    static #secret = 1; protected get g() { return { "😀": this.q, z: [1] } }
    abstract m(y: string): asserts y;
}
'''.encode()
OTHER = b'import { a, type I } from "./main";\nexport { a as z, I };\nexport default function f(x = a) { return { x } }\nexport * as ns from "./main";\n'
PAIR = {'src/main.ts': SOURCE.replace(b'; -readonly?: 1', b''), 'src/lib/other.ts': OTHER.replace(b'./main', b'../main')}
ROOTS = ['src/main.ts', 'src/lib/other.ts']
CRLF = {k: v.replace(b'\n', b'\r\n') for k, v in PAIR.items()}
WRITE = ['--declaration', '--declarationMap', *COMMON]
OPTIONS = {
    'beside the source': (PAIR, [*WRITE, *ROOTS]),
    'composite': (PAIR, ['--composite', '--declarationMap', '--tsBuildInfoFile', 'info', '--rootDir', 'src', *COMMON, '--outDir', 'out', *ROOTS]),
    'outDir': (PAIR, [*WRITE, '--outDir', 'out', *ROOTS]),
    'rootDir': (PAIR, [*WRITE, '--outDir', 'out', '--rootDir', '.', *ROOTS]),
    'declarationDir': (PAIR, [*WRITE, '--outDir', 'out', '--declarationDir', 'types/deep', *ROOTS]),
    'only declarations': (PAIR, [*WRITE, '--emitDeclarationOnly', '--declarationDir', 'types', *ROOTS]),
    'false': (PAIR, ['--declaration', '--declarationMap', 'false', *COMMON, '--outDir', 'out', *ROOTS]),
    'sourceMap': (PAIR, [*WRITE, '--sourceMap', '--inlineSources', '--outDir', 'out', *ROOTS]),
    'inlineSourceMap': (PAIR, [*WRITE, '--inlineSourceMap', '--inlineSources', '--outDir', 'out', *ROOTS]),
    'sourceRoot': (PAIR, [*WRITE, '--sourceMap', '--sourceRoot', 'https://example.com/src', '--outDir', 'out', *ROOTS]),
    'mapRoot': (PAIR, [*WRITE, '--mapRoot', 'https://example.com/maps', '--outDir', 'out', *ROOTS]),
    'relative mapRoot': (PAIR, [*WRITE, '--sourceMap', '--mapRoot', 'maps', '--declarationDir', 'types', '--outDir', 'out', *ROOTS]),
    'both roots': (PAIR, [*WRITE, '--sourceMap', '--mapRoot', '/maps', '--sourceRoot', '/src', '--outDir', 'out', *ROOTS]),
    'emitBOM': (PAIR, [*WRITE, '--emitBOM', '--outDir', 'out', *ROOTS]),
    'crlf output': (PAIR, [*WRITE, '--newLine', 'crlf', '--outDir', 'out', *ROOTS]),
    'crlf input': (CRLF, [*WRITE, '--outDir', 'out', *ROOTS]),
    'crlf and BOM': (CRLF, [*WRITE, '--newLine', 'crlf', '--emitBOM', '--outDir', 'out', *ROOTS]),
    'removeComments': ({k: v.replace(b'/*! kept */', b'/* gone */') for k, v in PAIR.items()}, [*WRITE, '--removeComments', '--outDir', 'out', *ROOTS]),
    'module names': ({'a b%é.mts': b'export let x: 1', 'c.cts': b'export let y: 2', 'd.tsx': b'export let z = <a/>'}, [*WRITE, '--jsx', 'preserve', '--outDir', 'out', 'a b%é.mts', 'c.cts', 'd.tsx']),
    'empty file': ({'a.ts': b''}, [*WRITE, 'a.ts']),
    'only statements': ({'a.ts': b'let x = 1; x++'}, [*WRITE, 'a.ts']),
    'UTF-16': ({'a.ts': '\ufeffexport let é: "😀", b: 1'.encode('utf-16-le')}, [*WRITE, 'a.ts']),
    'tsconfig': ({**PAIR, 'tsconfig.json': b'{"compilerOptions":{"declaration":true,"declarationMap":true,"target":"esnext","module":"esnext","rootDir":"src","outDir":"out","declarationDir":"types"}}'}, ['-p', '.']),
    'escapes': ({'a.ts': '/** \ufdd0 \\ufdd1 */\nexport let a: "\ufdd2 \\uFDD3 \\u{fdd4}" = null!;'.encode()}, [*WRITE, 'a.ts']),
}
ONE = {'a.ts': b'export let a: 1'}
ERRORS = {
    'without declaration': (ONE, ['--declarationMap', *COMMON, 'a.ts']),
    'declaration false': (ONE, ['--declaration', 'false', '--declarationMap', *COMMON, 'a.ts']),
    'without declaration, noEmit': (ONE, ['--declarationMap', '--noEmit', *COMMON, 'a.ts']),
    'mapRoot alone': (ONE, ['--declaration', '--mapRoot', 'x', *COMMON, 'a.ts']),
    'mapRoot with a false map': (ONE, ['--declaration', '--declarationMap', 'false', '--mapRoot', 'x', *COMMON, 'a.ts']),
    'sourceRoot needs a JavaScript map': (ONE, [*WRITE, '--sourceRoot', 'x', 'a.ts']),
    'inlineSources needs a JavaScript map': (ONE, [*WRITE, '--inlineSources', 'a.ts']),
    'noEmit': (ONE, [*WRITE, '--noEmit', 'a.ts']),
    'noEmitOnError': ({'a.ts': b'export let a: 1 = 2'}, [*WRITE, '--noEmitOnError', 'a.ts']),
    'error in the source': ({'a.ts': b'export let a: 1 = 2'}, [*WRITE, 'a.ts']),
    'same outputs': ({'a.ts': b'export let a: 1', 'a.tsx': b'export let b: 1'}, [*WRITE, '--jsx', 'react-jsx', '--noResolve', '--emitDeclarationOnly', 'a.ts', 'a.tsx']),
}
SAMPLES = {
    'inferredQualifiedName.ts': '''declare namespace X { interface Good {} }
export function make() {
    return class {
        a(): X.Good { throw 1 }
        b(): Y.Unknown { throw 1 }
    }
}
export function explicit(): Y.Unknown { throw 1 }
''',
    'trailingComments.ts': r'''export class A {
    a: number; /** t1 */
    b = 1 /** t2 */;
    c() {} /** t3 */
    private d: string; /** t4 */
    private e() {} /** t5 */
    constructor(x: string) {} /** t6 */
    get g() { return 1 } /** t7 */ /** t7b */
    set g(v) {} /*! t8 */
    [k: string]: any; /* no */
    f(): void; /** o1 */
    f(a?: any): void {} /** o2 */
    #p = 1; /** hidden */
    q: string /** t9 */
    r: number; /** t10
       more */
    s: number; /** t11 */ t: number; // no
    readonly u = 1; /** lit */
    /** last */
} /** after A */
export interface I {
    a: number; /** i1 */
    b(): void /** i2 */
    (): void; /** i3 */
    new (): I; /** i4 */
    [k: string]: any; /** i5 */
} /** after I */
export type T = { a: 1; /** m1 */ b: 2 /** m2 */ }; /** after T */
export type U = {
    a: 1; /** n1 */
    b: 2 /** n2 */
}; /** after U */
export enum E {
    A, /** e1 */
    B = 2, /** e2 */
    C /** e3 */
} /** after E */
export const v = 1; /** after v */
export let w: string; /** after w */
export let w1: string /** after w1 */
export let w2 = 1, /** mid */ w3 = 2; /** after w3 */
export function fn() {} /** after fn */
export function fo(): void; /** after fo1 */
export function fo(a?: any): void {} /** after fo2 */
export namespace N {
    export const a = 1; /** na */
    const hidden = 1; /** nh */
    export function f() {} /** nf */
} /** after N */
export { v as v2 }; /** after spec */
export default A; /** after default */
let gone = 1; /** gone */
''',
    'listComments.ts': r'''export let {
    /** c1 */
    a, /** c1b */
    /* no */
    b: c,
    /** c2 */ d,
    // no
    e, /** c3 */ f: { /** c4 */ g, 
      /** c5 */
      h },
    /** c6 */
    ...rest
} = null as any;
export let [
    /** d1 */
    x, /** d2 */ y,
    /** d3 */
    , z /** d4 */
] = null as any;
export let { /** one */ j } = null as any, {
   /** two */ k
} = null as any;
export function p({
    /** p1 */
    a, /** p2 */ b }: any, [
    /** p3 */
    q]: any) {}
export function a1( // one
  a: 1, /* two */ // three
  // four
  /** five */
  b: 2 // six
) {}
export let b1 = 1, // seven
  /** eight */ c1 = 2, /** nine */
  d1 = 3;
export type G<T, // ten
  U> = T | U;
export class C { constructor( // el
   public x: 1, // twelve
   /** th */ y: 2, // fo
   private z: 3, /** fi */ 
   readonly w: 4) {} }
export let { // six
   q1, // seven
   r1, /* eight */
   s1 } = null as any;
''',
    'enumComments.ts': r'''export enum E1 {
    A, // line
    B, /* plain */
    /** lead */ C, /** cc */ D /** dd */, /** ee */
    F = 1 /** f1 */, /** f2 */
    G = 2, /* p2 */ // l2
    H // hh
} // ff
/** next */
export enum E2 { A /** a */ } /** post */
enum E3 { A = 1, /** z */ B, } /** post3 */
export { E3 }
export enum E4 { /** open */
    A = "x", /** q
    r */
    B = A /** b */
    }
''',
    "reverseMappedAssertion.ts": """declare function make<const T extends {types?:unknown}>(cfg:{[K in keyof T & 'types']:T[K]}): T;
const c=make({types:{} as {actors:{x:number}}})
""",
    "repeatedInferredType.ts": """declare function make<T>(a:T):(x:T)=>T;
declare function pair<T>(a:T):[T,T];
declare function two<T>(a:T):(x:T,y:T)=>T;
declare function both<T>(a:T):{x:T,y:T};
declare const a:{x:number,y?:number};
export const one=make(a), twice=pair(a), triple=two(a), object=both(a);
""",
    'adopted.ts': '''declare function wrap<P>(f:(p:P)=>unknown):(p:P)=>unknown;
declare const f:<T extends string>(p:{key:T})=>unknown;
export const result = wrap(f);
''',
    'missingReturn.js': '/** @param {<} x */\nfunction call(x) {}\n',
    'qualifiedTypedef.js': '''var exports = {};
/** @typedef {string} */
exports.Label;
/** @type {exports.Label} */
const label = 'tiny';
''',
    'conditionalObject.ts': '''var K = 'k';
var a = { p : true ? { [K] : 'v'} : null };
var b = { p : true ? { foo : 'v'} : null };
var c = { p : true ? { [K] : 'v'} : { [K] : 'x'} };
var d = { p : true ? { foo : 'v'} : { foo: 'x' } };
''',
    'leadingDoc.ts': '''export type A =
/** head */
| "one"
/** next */
| "two"
export type Combo =
/** first */
& {a:1}
& {b:2}
''',
    'reusedLiterals.ts': '''interface First<T> { value: T }
interface Second<T> { also: T }
type KeysOf<T> = { readonly [K in keyof T]: string } & {}
type Nested<T> = { [K in keyof T]: KeysOf<T[K]> } & {}
declare function make<T>(t: T): First<Nested<T>> & Second<Nested<T>>
export const both = make({ user: { id: "key" } })
export const changed = make({ user: { id: 1 } })
export const callback = make({ user: { id: () => "key" } })
export const fixed = make({ user: { id: "key" } } as const)
const image = { schema: { values: { id: { type: "number" } } } }
export const pair = { a: image.schema, b: image.schema }
''',
    'annotated.ts': r'''/** doc */
export const a: string = "x", b = 1, c = { q: 1, w(x: number) { return x }, r: (y: string) => y };
export function f<T extends string = "a">(this: Date, x: T, y = 2, z?: Array<T>, ...rest: string[]): x is T { return true }
export default class K<T> extends Array<T> implements Foo.Bar<T> {
    /** p */ private readonly p = 1; static s: number; readonly lit = "lit";
    constructor(public pp: string, private qq = 1, readonly rr?: number) { super() }
    get g() { return 1 } set g(v) {}
    private m() {} protected async n<U>(u: U) { return u }
    [k: string]: any
    #z = 1;
    public declare opt?: string;
}
namespace Foo { export interface Bar<T> { (a: T): void; new (b: T): T; readonly m?: T; f?(x: T): void } export type X = Bar<string>[] }
export enum E { A, B = "x", C = A | 4, "q-r" = 5 }
export type M<T> = { readonly [K in keyof T as `a${K & string}b`]?: T[K] };
export type C<T> = T extends (infer U extends string)[] ? [a: U, b?: T, ...c: T[]] : { x: 1; y: -1, z: "s" };
export let u: | string | (() => void) | null, v: typeof import("./x").y, w: unique symbol;
''',
    'inferred.ts': r'''const o = { a: 1 };
export const s1 = { ...o, y: (z: number) => 1, w: { v: 2 } };
export const s2 = { arr: [{ k: 1 }], n: { m: 1 } };
export const s3 = [{ k: 1 as number, j: { l: "x" } }];
export const s4 = { p: s3, q: [1, 2], r: o, h: { a: <T extends string>(t: T) => t } };
export function fn<T extends { a: number }>(t: T) { return { t, u: t.a, v: (x: T) => x }; }
export const tup = [1, "a", { b: true, c: 2 }, [3n]] as const;
export const cc = { k: "v", n: -1, t: true, f() { return 1 } } as const;
export class C<U> { m = { a: 1, b: null as U | null }; get g() { return { x: 1 } } n<V>(v: V, u: U) { return [v, u] } }
export const cls = class<W> { q(a: string): W { return null! } };
export let same = s1, same2 = s1;
export const two: { x: number }[] = [], ff = function <T, const K extends T>(this: Date, a: T, ...b: K[]): asserts a is K {};
interface I<A> { m: { a: A; b: string }; g(x: A): A }
declare const i: I<string>; declare const j: I<number>;
export const im = i.m, jm = { ...j }, ig = i.g;
''',
    'setterReceiver.ts': r'''type Owner = { n: number }
export const value = { get x() { return 1 }, set x(this: Owner, n: number) {} }
export const receiver = { get x() { return 1 }, set x(this: number, n: number) {} }
export const explicit = { set x(this: Owner, n: 2 | 1) {} }
export const ordinary = { set x(n: 2 | 1) {} }
''',
    'accessors.ts': r'''export class A { get a(): string { return "" } set a(v) {} get b() { return "" } set b(v: string) {} set c(v: number) {} static get d(): Date { return null! } static set d(v) {} }
export const o = { get a(): string { return "" }, set a(v) {}, get b() { return 1 as number }, set b(v: number) {} };
const sy: any = Symbol(); 
export class S { [sy]() { return 1 } [sy + "a"]: string; readonly [sy + "b"]: number = 1 }
export class G<T extends { length: number }> { foo<U extends T>(x: U) { function bar<V extends U>(x: V) { return x } return bar } }
export const g = new G<string>().foo("a"), g2 = new G<string>().foo;
export const h = [1, 2].map(x => ({ x, y: "s" })), k = Promise.resolve({ a: 1 }), l = { a: [{ b: 1 }].map(x => x) };
function make() { return { p: 1, q: { r: (z?: string) => z } } }
export const mk = make(), mk2 = { inner: make(), ...make() };
export function outer(a: string, { b, c: [d] = [1] }: { b: string, c?: number[] } = { b: "" }) { return { a, b, d } }
''',
    'literals.ts': r'''export function mk() { return 1 as const }
export const lit = "s", num = 5; let wide = "s";
export const a = { a: lit, b: mk(), c: wide, d: (wide = "k"), e: lit ? "x" : "y", f: num, g: -num, h: !num, i: `a${num}`, j: lit as string };
export const b = { a: lit }, c = { a: (wide = "k") }, d = { a: num ? 1 : 2 }, e = { a: mk() }, f = { a: true }, g = { a: undefined }, h = { a: null }, i = { a: num > 1 }, j = { a: lit || "z" }, k = {a: ("p")}, l = {a: lit!}, m = {a: (1, "s")}, n = {a: <const>"s"}, o = {a: "s" as "s"}, p = {a: Math.PI}, q = {a: E.A}, r = {a: E}, s = {a: [lit]}, t2 = {a: ["s"]}, u = {a: typeof lit}, v = {a: void 0}, w = { a: num === 5 ? null : 1 }, x = {a: `z`}, y = { a: 1n }, z = { a: /x/ };
export enum E { A, B }
const sy: unique symbol = Symbol(), k1: any = 1;
export class S { [k1]() { return 1 } readonly [k1]: number = 1; [k1]: string; static [k1]?: 2; get [k1]() { return 1 } }
export class S2 { [k1]: string }
export class S3 { [k1](a: string) { } [sy]() {} }
export function pat([, a, , b]: number[], [, ...c]: string[] = []) {}
''',
    'expandos.ts': r'''export function f1() {} f1.x = 1;
export function f2<T>(a: T) {} f2.x = 1; f2.y = "s";
function f3(a: string) {} f3.x = () => 1;
export function f4(a: string): void; export function f4(a: number): void; export function f4(a: any) {} f4.x = 1;
export default function f5() {} f5.x = 1;
export const f6 = () => {}; f6.x = 1;
export class K { static a = 1 } 
export { f3 as g3 };
export const o1 = { set a(v) {} }, o2 = { get a() { return 1 } }, o3 = { get a() { return 1 }, set a(v) {} }, o4 = { set a(v: string) {} }, o5 = { b: 1, get a(): string { return "" } };
''',
    'plain.js': r'''/** doc */
export const a = 1, b = { x: "s" };
export function f(a, b = 1) { return b }
export class C extends Array { constructor() { super(); this.p = 1 } m(x) { return x } static s = 1 }
export default () => 1;
''',
    'jsdoc.js': r'''/** @typedef {Object} A
 * @property {*} a
 * @property {?string} b
 * @property {Function} [c]
 * @property {Object<string, *>} d
 * @property {!Function} e
 * @property {number=} f - note
 */
/** @callback B
 * @param {*} a
 * @param {{ x: Number, y?: Array }} b
 * @param {Object} o
 * @param {string} o.p
 * @returns {?string}
 */
/** @typedef {(a: *, b: ?string, c: Function) => ?string} C */
/** @typedef {{ f(a: *): ?string, g: Function, h: Array<Function>, i: (a: *) => *, [k: string]: Function }} D */
/** @typedef {[*, ?string, Function] | !Function | ?string} E */
/** @typedef {{ foo:
 *   *, bar: ?string,
 *   baz: number }} F */
/** @typedef {{ n: number }} ns.G */
/**
 * @template const T
 * @template {string} [U="a"]
 * @param {T} x
 * @param {U=} y
 * @param {...String} rest
 * @returns {Promise<T | U>}
 */
export function f1(x, y, ...rest) { return null }
/**
 * @overload
 * @param {number} a
 * @returns {number}
 */
/**
 * @overload
 * @param {string} [a]
 * @returns {string}
 */
/** @param {any} [a] */
export function f2(a) { return a }
/** @type {C} */
export function f3(a, b, c) { return b }
/** @type {(a: { b?: number }) => void} */
export function f4(a) {}
/** @param {object} [foo={}] */
export function f5(foo = {}) {}
export const t1 = f1({ a: 1, b: "c" }), t2 = /** @type {?A} */ (null), t3 = /** @type {const} */ ({ q: 1 });
/** @satisfies {{ a: "x" | "y" }} */
export const t4 = { a: "x" };
/** @type {String|Number} */
export let t5 = 1;
/** @implements {B2<string>}
 * @implements {D2} */
export class K {
    /** @private @type {number} */ p = 1;
    /** @readonly */ static q = 2;
    constructor() {
        /** @type {Array<string>} */
        this.r = [];
        /** @protected */
        this.s = 1;
    }
    /** @override
     * @returns {boolean} */
    m() { return true }
}
/** @template T @typedef {{ t: T }} B2 */
/** @typedef {{ u?: 1 }} D2 */
''',
    'commonjs.js': r'''/** @param {number} n
 * @returns {string} */
exports.a = exports.b = exports.c = function(n) { return "" }
/** @type {(a: string) => {b: number}} */
exports.g = exports.h = function q(a) { return { b: 1 } }
exports.v = exports.w = void 0;
exports.v = 1;
function local() {}
exports.local = local;
exports.renamed = local;
exports["a b"] = local;
exports["c d"] = { x: 1 };
exports["plain"] = local;
exports[1] = local;
exports.K = class K { m() {} };
exports.L = class { m() {} };
''',
    'inferred.js': r'''const k = "kk";
exports.a = exports.b = undefined;
exports.c = undefined;
exports.f = function({ z, a = 1, [k]: b }, { r, o = [] } = {}, l = []) { return { a: 1, b: 2, a: l } };
exports.o = {};
exports.o[-1] = 0; exports.o.x = 3;
/** @returns {Missing} */
function missing() {}
exports.m = missing();
exports.n = [missing()];
''',
    'itself.js': r'''module.exports = { a: 1, b: module.exports.a };
''',
    'assigned.js': r'''const n = Math.random();
class C { m() {} }
C.s = 1;
/** @type {{ a: 'x', m(n: number): void }} */
module.exports = { a: 'x', m(n) {} };
''',
    'computed.ts': r'''declare const n: number;
export const a = { [n]: 1, }, b = { [n]: { x: 1 } , }, c = { [n]: 1, [n]: "a" };
export class C { [n]: number = 1; static [n] = 2 }
export function f() { return { [n]: 1 } }
declare function f1<const T>(x: T): T;
export const l = f1({ a: 1, b: "c", d: { e: 1 } }), q = Object.freeze({ a: "thing", b: 1 }), s = { a: "x" } satisfies { a: "x" | "y" };
declare function g<T, P>(r: (p: P, q: T) => string): (props: P, other: number, x: T) => string;
declare function h<U extends string>(a: U, b: U): string;
export const i = g(h);
''',
    'expandoNames.ts': r'''const k = "kay", typed: "typed" = "typed", o = { p: "pea" } as const, { p } = o; let loose: "loose" = "loose";
enum E { A, B = "bee", C = 3 }
export function f(q: "cue") {}
f.apply = 1; f.find = 1; f.toString = () => {}; f.length = 1; f.length = 2; f.Partial = 1; f.globalThis = 1; f.async = 1; f.let = 1;
f[k] = 1; f[typed] = 1; f[loose] = 1; f[o.p] = 1; f[p] = 1; f[E.A] = 1; f[E.B] = 1; f[E.C] = 1; f["lit"] = 1; f[late] = 1;
const late = "late";
export function only() {}
only[o.p] = 1;
''',
    'computedMembers.ts': r'''let s: string, n: number, y: symbol; const ok = "ok", u: unique symbol = Symbol();
export class A { [missing] = 1; [s]() {} [n] = "n"; [y] = true; get [s]() { return 0 } }
export class B { [("A" + "B") as "AB"] = 1; [s] = "a"; [ok] = 1; [u] = 2; [`t`] = 3 }
export class C { static [missing] = 1; static [s] = 2; [missing] = "x" }
export interface I { [("z") as "z"]: 1; b: 2 }
export let b = new B().AB, spread = { ...(null! as I) };
export const lit = { [missing]: 1, [s]: "a", [y]: true }, one = { [missing]: 1, b: "a" }, cast = { [("A" + "B") as "AB"]: 1, [s]: "x" };
''',
    'redeclared.ts': r'''var a = <{}[]>[]; var a = <{}[]>[];
var b = { x: 1, y: [1] }; var b = { x: 1, y: [1] };
var c = 1 as number; var c = 1 as number;
var d = (z: string) => z; var d = (z: string) => z;
var e: string; var e: string; var e = "s";
var f = { m(a: number) { return a as any as string }, g: null as string | null }; var f = { m(a: number) { return "" }, g: null as string | null };
class Q { a() { return 1 }; b(): void { }; c; d = 1; [k: string]: any; static { } ; }
interface P { private x: string; public y(): void; static z: 1; readonly w: 2 }
enum R { A, // first
  B = 2, // second
  C } // third
''',
}
# Those that ask for maps, and those about declarations with a name in a range that has some of everything.
UPSTREAM = ['compiler/arrayFakeFlatNoCrashInferenceDeclarations.ts', 'transpile/declarationBasicSyntax.ts', 'compiler/declarationMap*.ts', 'compiler/declFile*.ts', 'compiler/declarationEmit[A-G]*.ts*',
            'compiler/objectBindingPatternContextuallyTypesArgument.ts', 'compiler/intraBindingPatternReferences.ts',
            'compiler/declarationEmitNoCrash*.ts', 'compiler/isolatedDeclarationErrors[CE]*.ts', 'compiler/isolatedDeclarationLazySymbols.ts', 'conformance/classes/classStaticBlock/classStaticBlock25.ts',
            'conformance/esDecorators/classDeclaration/esDecorators-classDeclaration-sourceMap.ts', 'conformance/jsdoc/importTag5.ts']


def fixture(path):
    """The files and options of an upstream fixture, or None if it needs more of the harness."""
    data = path.read_bytes()
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        return None
    text = data.decode('utf-8', 'surrogateescape')
    options = {k.lower(): v.strip(' ;\t').split(',')[0].strip().lower() for k, v in OPTION.findall(text)}
    names = list(re.finditer(r'^[ \t]*//[ \t]*@filename[ \t]*:[ \t]*([^\r\n]*?)[ \t]*(?:\r?\n|$)', text, re.M | re.I))
    if names:
        files = {}
        for at, m in enumerate(names):
            files[m[1].lstrip('/').removeprefix('./')] = text[m.end():names[at + 1].start() if at + 1 < len(names) else len(text)].encode('utf-8', 'surrogateescape')
        if any('node_modules' in n or '..' in n or ':' in n or n.endswith(('.json', '/', '.js.map')) for n in files) or '@link' in text or '@symlink' in text:
            return None
    else:
        files = {path.name: data}
    roots = ['./' + n for n in files if re.search(r'\.[cm]?tsx?$', n) or options.get('allowjs') == 'true' and re.search(r'\.[cm]?jsx?$', n)]
    if not roots:
        return None
    args = [*MAPS, '--jsx', 'preserve', '--rootDir', '.', '--outDir', '.out']
    if options.get('allowjs') == 'true' or options.get('checkjs') == 'true':
        args.append('--allowJs')
    for name, flag in PASSED.items():
        if options.get(name) in ('true', 'false'):
            args += [flag, options[name]]
    return files, [*args, *roots]


def report(title, rows, verbose):
    counts = collections.Counter(status for _, status, _ in rows)
    print(f'{title}: ' + ', '.join(f'{n} {s}' for s, n in counts.most_common()), flush=True)
    for label, status, wrong in rows:
        if status not in ('identical', 'skipped', 'other declarations') or verbose and status == 'other declarations':
            print(f'  {status}: {label}' + (f' ({", ".join(wrong)[:300]})' if wrong else ''))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('binary', type=Path)
    parser.add_argument('--corpus', action='store_true', help='compare every compiler and conformance fixture')
    parser.add_argument('--every', type=int, default=1, help='take only one of so many fixtures')
    parser.add_argument('--shard', default='0/1', help='take part I of N, counted from 0, to split the work between processes')
    parser.add_argument('--javascript', choices=('only', 'without'), help='select fixtures by whether they have JavaScript')
    parser.add_argument('--filter', default='', help='regular expression for fixture paths')
    parser.add_argument('--jobs', type=int, default=2)
    parser.add_argument('--require', type=float, default=1.0, help='required share of identical output trees with --corpus')
    parser.add_argument('--verbose', action='store_true')
    parser.add_argument('--log', type=Path)
    args = parser.parse_args()
    binary, failed = args.binary.resolve(), False
    with ThreadPoolExecutor(args.jobs) as pool:
        run = lambda jobs: list(pool.map(lambda job: (job[0], *compare(binary, *job[1])), jobs))
        if not args.corpus:
            def whole(item):
                files, options = item[1]
                expected, actual = reference(files, options), execute([binary], files, options)
                for made in expected, actual:
                    made['files'] = {n: t for n, t in made['files'].items() if n != 'info'}
                parts = [k for k in ('status', 'text', 'files') if expected[k] != actual[k] and (k != 'text' or item[0] in ERRORS)]
                if 'files' in parts:
                    names = {**expected['files'], **actual['files']}
                    parts += [n for n in names if expected['files'].get(n) != actual['files'].get(n)]
                return item[0], 'mismatch' if parts else 'identical', parts
            for title, table in ('options', OPTIONS), ('errors', ERRORS):
                rows = list(pool.map(whole, table.items()))
                report(title, rows, args.verbose)
                failed |= any(r[1] != 'identical' for r in rows)
            rows = run([(name, ({name: text.encode()}, [*MAPS, *(['--allowJs'] if name.endswith('js') else []), name])) for name, text in SAMPLES.items()])
            report('samples', rows, True)
            failed |= any(r[1] != 'identical' for r in rows)
            paths = sorted({p for name in UPSTREAM for p in CASES.glob(name)})
        else:
            paths = sorted(p for s in ('compiler', 'conformance') for p in (CASES / s).rglob('*') if re.search(r'(?<!\.d)\.[cm]?tsx?$', p.name))
            paths = [p for p in paths if re.search(args.filter, str(p.relative_to(CASES)))][::args.every]
            part, parts = map(int, args.shard.split('/'))
            paths = paths[part::parts]
        jobs = [(str(p.relative_to(CASES)), job) for p in paths if (job := fixture(p))]
        if args.javascript:
            jobs = [(name, job) for name, job in jobs if ('--allowJs' in job[1]) == (args.javascript == 'only')]
        rows = run(jobs)
        report('upstream', rows, args.verbose)
    if args.log:
        args.log.write_text(''.join(json.dumps(r) + '\n' for r in rows))
    if args.corpus:
        judged = [r for r in rows if r[1] != 'skipped']
        share = sum(r[1] == 'identical' for r in judged) / max(1, len(judged))
        print(f'  share of identical output trees {share:.4f}')
        failed |= share < args.require or any(r[1] == 'changed by the flag' for r in rows)
    else:
        failed |= any(status != 'identical' for _, status, _ in rows)
    sys.exit(failed)


if __name__ == '__main__':
    main()
