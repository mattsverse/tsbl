"""Check module resolution end to end with small projects on disk: python3 tests/modules.py [binary]"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json, os, re, subprocess, sys, tempfile

exe = Path(sys.argv[1] if len(sys.argv) > 1 else '.cache/tsbl').resolve()
NODE = ['--module', 'nodenext']
BUNDLER = ['--module', 'esnext', '--moduleResolution', 'bundler']
CASES = []


def case(name, files, args, expected=(), *, links=(), cwd='.', roots=('main.ts',), emits=None, prints=(), status=None):
    """`expected` lists the diagnostics as `file(line,column): TScode`, or `TScode` without a file.
    `prints` lists parts of the output, where $PWD stands for the working directory.
"""
    CASES.append(dict(name=name, files=files, args=args, expected=sorted(expected), links=links, cwd=cwd, roots=roots, emits=emits, prints=prints, status=status if status is not None else (2 if expected else 0)))


def package(**fields): return json.dumps({'name': 'pkg', 'version': '1.0.0', **fields})


def number(name='value'): return f'export declare const {name}: number;\n'


case('module resolution follows the last valid leading check directive', {
    'a.ts': '// @ts-nocheck-not\nimport x from "./absent";\nx();',
    'b.js': '// @ts-nocheck\n// @ts-Check\nimport x from "./absent";\nx();',
    'c.ts': '// @ts-check\n// @ts-NoCheck\nimport x from "./absent";\nx();',
}, [*BUNDLER, '--allowJs', '--target', 'esnext'], ['a.ts(2,15): TS2307', 'b.js(3,15): TS2307'],
     roots=('a.ts', 'b.js', 'c.ts'))

for checker_flags in [[], ['--checkers', '1'], ['--singleThreaded']]:
    # Describing "outer" while checking b.ts demands only its inferred signatures.
    # A shared checker has already read the receiver when it visits a.ts.
    expected = ['a.ts(4,28): TS2339', 'a.ts(5,36): TS2339', 'b.ts(3,33): TS2339']
    if not checker_flags:
        expected.append('a.ts(3,42): TS2339')
    case(f'return types across a circular type-only import {checker_flags}', {
        'a.ts': """import type { T } from './b';
export const model = {
    outer: { call: (x: T) => model.outer.missing(x) },
    other: (x: T) => model.alsoMissing(x),
    typed: (x: T): string => model.absent(x)
};""",
        'b.ts': """import { model } from './a';
export type T = number;
export const read = model.outer.unknown;""",
    }, [*BUNDLER, '--strict', '--target', 'esnext', *checker_flags], expected,
         roots=('a.ts', 'b.ts'), prints=["Property 'unknown' does not exist on type '{ call: (x: number) => any; }'."])

case('a type query reads a const tuple across an import cycle', {
    'main.ts': '''import type { Kind } from './keys';
declare const key: 'query' | 'mutation';
const table: Record<Kind, string[]> = { query: [], mutation: [] };
table[key].includes('update');
const wrong: Kind = 'missing';
''',
    'keys.ts': '''import type { Call } from './call';
export const kinds = ['query', 'mutation'] as const;
export type Kind = (typeof kinds)[number];
export type Request = Call;
''',
    'call.ts': '''import type { Kind } from './keys';
export interface Call { kind: Kind }
export const valid: Kind = 'query';
export const invalid: Kind = 123;
''',
}, ['--target', 'esnext', '--module', 'preserve', '--noUncheckedIndexedAccess'],
     ['call.ts(4,14): TS2322', 'main.ts(5,7): TS2322'], prints=['"mutation" | "query"'])


case('an earlier script sees class members assigned in a later script', {
    'use.js': 'Outer.Inner.extra=1;',
    'def.js': 'var Outer={}; Outer.Inner=class { method(){} };',
}, ['--allowJs', '--checkJs', '--strict', 'false', '--target', 'esnext'],
     ['use.js(1,13): TS2339'], roots=('use.js', 'def.js'), prints=['typeof Inner'])

case('a conflicting class does not add properties to the original variable', {
    'first.js': 'var Foo=function(){};',
    'second.js': 'class Foo {} Foo.x=1;',
}, ['--allowJs', '--checkJs', '--target', 'esnext'],
     ['first.js(1,5): TS2300', 'second.js(1,7): TS2300', 'second.js(1,18): TS2339'],
     roots=('first.js', 'second.js'), prints=['() => void'])


for roots, sites in [
    (('a.ts', 'b.ts'), ('a.ts', 'b.ts')),
    (('a.ts', 'c.js'), ('a.ts', 'c.js')),
    (('c.js', 'a.ts'), ('a.ts',)),
    (('c.js', 'd.js'), ()),
]:
    case(f'global function implementations in {roots}', {
        path: 'function foo(){return 1}' for path in roots
    }, ['--allowJs', '--checkJs', '--target', 'esnext'],
        [f'{path}(1,10): TS2393' for path in sites], roots=roots)


case('isolated export aliases distinguish local type imports from erased namespaces', {
    'a.ts': 'export namespace JSX { export type T = number }; export type U = string; export class C {}',
    'eq.ts': 'type T = number; export = T',
    'main.ts': 'import { JSX } from "./a";\nexport import J = JSX;\nexport import E = require("./eq");\n'
               'import type { U, C } from "./a";\nexport { U, C };\n'
               'namespace N {export type V = string}\nexport import V = N.V;',
}, ['--target', 'es2015', '--module', 'commonjs', '--isolatedModules'],
    ['main.ts(2,1): TS1269', 'main.ts(3,1): TS1269', 'main.ts(7,1): TS1269'])


case('preserve checks file extensions and distinguishes requires from ES imports', {
    'dep.cjs': 'module.exports.readFile = function () {};',
    'esm.cjs': 'import { readFile as fromEsm, missing } from "./dep.cjs"; fromEsm; import e from "./e.mjs";',
    'cjs.cjs': 'const {readFile} = require("./dep.cjs");readFile();',
    'f.cts': 'export default 0;',
    'e.mts': 'export = 0;',
    'g.js': 'exports.default = 0;',
    'use.ts': 'import e from "./e.mjs"; import f = require("./f.cjs"); f.default;\n'
              'import g from "./g";g.default; import h = require("./g");h.default;',
}, ['--target', 'esnext', '--module', 'preserve', '--checkJs', '--verbatimModuleSyntax'],
    ['esm.cjs(1,10): TS1293', 'esm.cjs(1,31): TS2305', 'esm.cjs(1,75): TS1293', 'f.cts(1,1): TS1286', 'use.ts(1,8): TS1192'],
    roots=('esm.cjs', 'cjs.cjs', 'f.cts', 'use.ts'))


case('resolved declaration packages must be imported by their runtime name', {
    'node_modules/@types/foo-bar/index.d.ts': 'export interface Foo { bar: string }',
    'main.ts': 'import { Foo } from "@types/foo-bar";',
}, ['--target', 'es2015', '--module', 'commonjs'], ['main.ts(1,21): TS6137'])


case('an unbraced JSON object preserves its recovered keys for importers', {
    'main.ts': 'import a = require("./bad.json"); a.missing;',
    'bad.json': 'bad data',
}, ['--noWrite', '--target', 'es2015', '--module', 'commonjs', '--resolveJsonModule'],
    ['bad.json(1,1): TS1005', 'bad.json(1,1): TS1136', 'bad.json(1,5): TS1005',
     'bad.json(1,5): TS1136', 'bad.json(1,9): TS1005', 'main.ts(1,37): TS2339'],
    prints=['{ bad: any; data: any; }'], status=1)

case('a TypeScript-only JavaScript diagnostic leaves module grammar checks enabled', {
    'main.js': 'const a = {}; export = a;',
}, ['--noWrite', '--noEmit', '--allowJs', '--checkJs', '--target', 'es2015', '--module', 'esnext'],
    ['main.js(1,15): TS8003', 'main.js(1,15): TS1203'], roots=('main.js',), status=1)

case('JSON keys and values are validated without evaluating computed names', {
    'main.ts': 'import data = require("./bad.json");',
    'bad.json': """{"ok": [{foo:1}, {"x": bad}], [computed]: 1, "y": 'hello', 12: 4}""",
}, ['--target', 'esnext', '--module', 'commonjs', '--resolveJsonModule'],
    ['bad.json(1,10): TS1327', 'bad.json(1,24): TS1328', 'bad.json(1,31): TS1327',
     'bad.json(1,51): TS1327', 'bad.json(1,60): TS1327'])


for module, export, pure, alias in [
    ('commonjs', 'export =', 1282, 1283),
    ('esnext', 'export default', 1284, 1285),
]:
    case(f'verbatim {module} exports require a runtime value', {
        'pure.ts': f'interface I {{}}\n{export} I;',
        'dep.d.ts': 'export declare class C {}',
        'alias.ts': f'import type {{ C }} from "./dep";\n{export} C;',
    }, ['--target', 'esnext', '--module', module, '--verbatimModuleSyntax'],
        [f'pure.ts(2,{len(export) + 2}): TS{pure}', f'alias.ts(2,{len(export) + 2}): TS{alias}'],
        roots=('pure.ts', 'alias.ts'))


case('verbatim CommonJS distinguishes type namespaces and value exports', {
    'dep.d.ts': 'export declare const value: number;',
    'main.ts': 'import * as ns from "./dep";\nimport("./dep");\n'
               'export namespace Types { export type X = string }\n'
               'export namespace Values { export let a = 3 }\nexport default class C {}',
}, ['--target', 'esnext', '--module', 'commonjs', '--verbatimModuleSyntax'],
    ['main.ts(1,13): TS1295', 'main.ts(2,1): TS1295', 'main.ts(4,1): TS1287', 'main.ts(5,1): TS1287'])


case('DOM dataset properties and generic CSS keys', {
    'main.ts': 'declare let e:HTMLElement;\nconst x:string=e.dataset.title;\ne.dataset.name=42;\n'
               'function read<K extends keyof CSSStyleDeclaration>(k:K){return e.dataset[k]}',
}, ['--lib', 'esnext,dom', '--target', 'es2015'], ['main.ts(2,7): TS2322', 'main.ts(3,1): TS2322', 'main.ts(4,64): TS2536'])


for module_kind in ('module', 'commonjs'):
    case(f'bundler default imports from a {module_kind} package', {
        'main.ts': 'import x from "pkg";\nx.toString();\nconst y=await import("pkg");\ny.default;',
        'node_modules/pkg/package.json': package(type=module_kind),
        'node_modules/pkg/index.d.ts': 'export function toString():string;',
    }, [*BUNDLER, '--target', 'esnext'],
        ['main.ts(1,8): TS1192', 'main.ts(4,3): TS2339'] if module_kind == 'module' else [])


for target, errors in [
    ('es2015', [(13, 1503), (24, 1503), (32, 1501), (33, 1501), (34, 1501), (50, 18062)]),
    ('es2018', [(32, 1501), (34, 1501), (50, 18062)]),
    ('es2022', [(34, 1501), (50, 18062)]),
    ('es2024', [(50, 18062)]),
    ('es2025', []),
]:
    case(f'regular expression features available in {target}', {
        'main.ts': 'const re=/(?<abc>foo)(?<def>.)/dsv; const mod=/(?s:abc)/;',
    }, ['--target', target], [f'main.ts(1,{col}): TS{code}' for col, code in errors])

for flags, library in [
    ([], ['lib.es5.d.ts(528,5): TS2374', 'lib.es5.d.ts(1507,5): TS2374']),
    (['--skipDefaultLibCheck'], []),
    (['--skipLibCheck'], []),
]:
    case(f'global numeric indexes merge with ES5 declarations {flags}', {
        'main.ts': 'interface Array<T> {[index:number]:T}\ninterface String {readonly [index:number]:string}',
    }, flags, ['main.ts(1,21): TS2374', 'main.ts(2,19): TS2374', *library])

case('module-local numeric indexes do not augment the library', {
    'main.ts': 'export interface Array<T> {[index:number]:T}',
}, [])


case('a conflicting global function reports its original library declaration', {
    'main.ts': 'var parseInt;',
}, [], ['lib.es5.d.ts(39,18): TS2300', 'main.ts(1,5): TS2300'])

case('skipLibCheck omits the library side of a conflict', {
    'main.ts': 'var parseInt;',
}, ['--skipLibCheck'], ['main.ts(1,5): TS2300'])

case('skipped declaration namespaces resolve functions on demand and when copied', {
    'api.d.ts': """export declare function map<T>(value: T): { value: T };
export declare function parse(value: string): number;
export declare function parse(value: number): string;
export type Only = string;
""",
    'reexport.d.ts': 'export * as Tools from "./api.js";',
    'main.ts': """import * as ns from "./api.js";
import { Tools } from "./reexport.js";
const a: string = ns.map(1).value;
const b: number = ns.parse(2);
const c: boolean = ns.parse("x");
ns.map("hello").value.toUpperCase();
const method = ns.map;
const d: number = method(true).value;
const e: number = Tools.parse(1);
const copy = { ...Tools };
const f: boolean = copy.parse(1);
const g: { map: <T>(x: T) => { value: number } } = ns;
const h: typeof ns["parse"] = 1;
const i = ns.Only;
const { parse } = ns;
const j: boolean = parse(1);
type M = { [K in keyof typeof ns]: (typeof ns)[K] };
declare const other: M;
const k: number = other.map("x").value;
""",
}, [*BUNDLER, '--strict', '--target', 'esnext', '--skipLibCheck'], [
    *(f'main.ts({line},7): TS2322' for line in (3, 4, 5, 8, 9, 11, 12, 13, 16, 19)),
    'main.ts(14,14): TS2339',
], prints=["Type 'boolean' is not assignable to type 'number'.",
           "Property 'Only' does not exist on type 'typeof import("])

case('an array assignment contextualizes numeric properties through its rest element', {
    'main.ts': 'let a:string,b:boolean[];\n[a,...b]={0:"",1:true};',
}, [], ['main.ts(2,1): TS2488'], prints=['{ 0: string; 1: true; }'])

case('iterator default return and next types are retained', {
    'main.ts': 'declare let a: Iterator<number>, b: IteratorObject<string>;\nlet n:never;\nn=a; n=b;',
}, [], ['main.ts(3,1): TS2322', 'main.ts(3,6): TS2322'],
    prints=['Iterator<number, any, any>', 'IteratorObject<string, unknown, unknown>'])

case('script variables conflict with core functions and incompatible constructor declarations', {
    'main.ts': 'var Promise;\nvar Array: number;\nvar Object: ObjectConstructor;\nvar Date: any;\nvar parseInt;',
}, ['--skipDefaultLibCheck'], ['main.ts(1,5): TS2403', 'main.ts(2,5): TS2403',
    'main.ts(4,5): TS2403', 'main.ts(5,5): TS2300'], prints=["must be of type 'PromiseConstructor'"])

case('an async call with await as an arrow parameter is not an async arrow', {
    'main.ts': 'var foo = async (a = await => await): Promise<void> => {}',
}, ['--strict', 'false', '--noWrite'], ['main.ts(1,11): TS2304', 'main.ts(1,18): TS2304',
    'main.ts(1,37): TS1005', 'main.ts(1,39): TS2403', 'main.ts(1,46): TS1005', 'main.ts(1,53): TS1109'], status=1)

case('an unresolved qualified parameter keeps its spelling in a signature', {
    'main.ts': 'import fs = require("unavailable");\n'
               'declare function apply(fn:(x:fs.Api.Result<number>, y:any)=>boolean):void;\n'
               'apply(()=>{});',
}, NODE, ['main.ts(1,21): TS2307', 'main.ts(3,7): TS2345'], prints=['(x: fs.Api.Result<number>, y: any) => boolean'])

case('an export assignment forwards the named and default members of a module', {
    'lib.d.ts': 'export const direct: number; declare const def: { name: string }; declare const count: number; export default def; export {count};',
    'entry.d.cts': 'declare const lib: typeof import("./lib.js"); export = lib;',
    'main.ts': 'import * as ns from "./entry.cjs"; import def from "./entry.cjs";\n'
               'const name: string = def.name; const count: number = ns.count;\n'
               'const show: never = ns;',
}, NODE, ['main.ts(3,7): TS2322'], prints=["{ readonly direct: number; default: { name: string; }; count: number; }"])

case('namespace import leaves global types visible in bare type positions', {
    'a.ts': 'export const x = 1;',
    'main.ts': 'import * as Array from "./a";\nlet a:Array<number> = [""];\nArray.x;',
}, [], ['main.ts(2,24): TS2322'])

case('namespace import leaves an outer interface visible for a bare type', {
    'a.ts': 'export const x = 1;',
    'globals.d.ts': 'interface Existing { x: string; }',
    'main.ts': 'import * as Existing from "./a";\ndeclare const value: Existing;\nconst n: number = value.x;\nExisting.x;',
}, [], ['main.ts(3,7): TS2322'], roots=('globals.d.ts', 'main.ts'))

case('strict type queries and identifiers followed by a line break', {
    'main.ts': 'var yield;\nfunction* g(){ var v: typeof yield; }\n'
               'function f(interface:number, I:string){\n    interface\n    I\n    {}\n}',
}, ['--alwaysStrict', '--noImplicitAny', 'false'], [
    'main.ts(1,5): TS1212', 'main.ts(2,30): TS1212', 'main.ts(3,12): TS1212', 'main.ts(4,5): TS1212',
])

case('private identifier checks are grammar diagnostics for brand tests', {
    'main.ts': 'function f(v:any){ return #x in v; }',
}, ['--noWrite'], ['main.ts(1,27): TS18016'], status=1)

case('a syntax error suppresses grammar checks on private brand tests', {
    'main.ts': 'const bad = ;\nfunction f(v:any){ return #x in v; }',
}, ['--noWrite'], ['main.ts(1,13): TS1109'], status=1)

case('Intl methods and symbol keys follow the selected library edition', {
    'main.ts': 'const a=new Intl.DateTimeFormat().formatToParts(); const b=Symbol.matchAll; const c=Symbol.dispose;',
}, ['--lib', 'es2015'], ['main.ts(1,35): TS2550', 'main.ts(1,67): TS2550', 'main.ts(1,92): TS2550'])

case('individual Intl and Symbol fragments supply newer members', {
    'main.ts': 'new Intl.DateTimeFormat().formatToParts(); Symbol.matchAll;',
}, ['--lib', 'es2015,es2017.intl,es2020.symbol.wellknown'])

case('function names require the ES2015 core declarations', {
    'main.ts': 'class C{}; C.name;function f(){};f.name;',
}, ['--lib', 'es5'], ['main.ts(1,14): TS2339', 'main.ts(1,36): TS2339'])

case('empty DOM interfaces qualify for a library suggestion', {
    'main.ts': 'interface Element {} interface EventTarget {} interface Node { id:number }\n'
               'declare const e:Element & EventTarget, n:Node;\ne.textContent;\nn.textContent;',
}, ['--lib', 'esnext'], ['main.ts(3,3): TS2812', 'main.ts(4,3): TS2339'],
     prints=["include 'dom'"])

case('control flow limits are local to the function and point at its first statement', {
    'main.ts': 'function f(b:boolean){\n  let x:string|number=1;\n' + 'if(b){}\n' * 1000 +
               'return x;\n}\nfunction g(){\n  const a=[];\n' + 'a[0]=1;\n' * 2001 + '}',
}, ['--strict'], ['main.ts(2,3): TS2563', 'main.ts(1006,3): TS2563'])

case('control flow at the last supported depth still resolves', {
    'main.ts': 'function f(b:boolean){ let x:string|number=1;' + 'if(b){}' * 999 +
               'return x; } function g(){ const a=[];' + 'a.push(1);' * 2000 + '}',
}, ['--strict'])

for flag in ['true', 'false']:
    case(f'JavaScript base defaults retain their origin under noImplicitAny={flag}', {
        'lib.d.ts': 'export declare class Base<T={}, U=unknown, V=string> { t:T; u:U; v:V }',
        'sub.js': 'import {Base} from "./lib";export class Sub extends Base {}',
        'main.ts': 'import {Sub} from "./sub";\ndeclare let s:Sub;\ns.t.x;\ns.u.x;\ns.v.x;',
    }, ['--allowJs', '--noImplicitAny', flag], ['main.ts(5,5): TS2339'])

case('a named CommonJS export retains a unique symbol used as a computed key', {
    'lib.js': 'const sym = Symbol(); exports.S = sym;',
    'main.js': 'const x = require("./lib.js");\nconst z = x[x.S];',
}, ['--checkJs', '--strict', '--target', 'esnext'], ['main.js(2,11): TS7053'], roots=('main.js',))

case('JavaScript defaults widen empty arrays even with strict null checks', {
    'main.js': 'function f(a = null, b = undefined, c = []) {}',
}, ['--checkJs', '--noImplicitAny', '--strictNullChecks'], ['main.js(1,37): TS7006'], roots=('main.js',))

case('non-strict null defaults report implicit any at the binding or field', {
    'main.ts': 'function f(a = null, b = undefined, c = [], d = { x: null }) {}',
}, ['--noImplicitAny', '--strictNullChecks', 'false'], [
    'main.ts(1,12): TS7006', 'main.ts(1,22): TS7006', 'main.ts(1,37): TS7006', 'main.ts(1,51): TS7018',
])

case('an alias collision across namespaces points to the local binding in each file', {
    'a.ts': 'namespace Base { export interface T{} }\nnamespace N {export import V = Base.T}',
    'b.ts': 'namespace N {export type V = string}',
}, [], ['a.ts(2,28): TS2300', 'b.ts(1,26): TS2300'], roots=('a.ts', 'b.ts'))

case('a value import can share a name with a type in another namespace body', {
    'a.ts': 'namespace Base {export const value=1} namespace N {export import V = Base.value;}',
    'b.ts': 'namespace N {export type V = string}',
}, [], roots=('b.ts', 'a.ts'))

case('an interface alone can merge with a global class', {
    'main.ts': 'class Promise<T>{}',
}, ['--target', 'es2015', '--lib', 'es5', '--skipLibCheck'])

case('a global class conflicts with a library constructor', {
    'main.ts': 'class Promise<T>{}',
}, ['--target', 'es2015', '--lib', 'es2015', '--skipLibCheck'], ['main.ts(1,7): TS2300'])

case('a module class can shadow the library constructor', {
    'main.ts': 'export class Promise<T>{}',
}, ['--target', 'es2015', '--lib', 'es2015', '--skipLibCheck'])

case('resolved module names in diagnostics are absolute and omit extensions', {
    'main.ts': 'import value from "./item";\nimport pkg from "pkg";\nimport * as p from "pkg";\nimport * as v from "./item";\nv.abc; p.abc;',
    'item.ts': 'export const item=1;',
    'node_modules/pkg/package.json': package(type='module', types='index.d.ts'),
    'node_modules/pkg/index.d.ts': 'export declare const obj:string;',
}, BUNDLER, ['main.ts(1,8): TS1192', 'main.ts(2,8): TS1192', 'main.ts(5,3): TS2339', 'main.ts(5,10): TS2339'],
     prints=["Module '\"$PWD/item\"' has no default export.", "Module '\"$PWD/node_modules/pkg/index\"' has no default export.",
             'typeof import("$PWD/item")', 'typeof import("$PWD/node_modules/pkg/index")'])

case('private members from separate default exports identify both modules', {
    'a.ts': 'export default class X {private x=1}',
    'b.ts': 'export default class X {private x=1}',
    'main.ts': 'import A from "./a"; import B from "./b";\nfunction take(a:A){}\ntake(new B());',
}, BUNDLER, ['main.ts(3,6): TS2345'],
     prints=['import("$PWD/b").default', 'import("$PWD/a").default', "Types have separate declarations of a private property 'x'."])

case('implicit namespace members inherit their exported module path', {
    'a.d.ts': 'export namespace View { namespace UI { interface Item { brand: void } } } export function draw(): View.UI.Item',
    'b.d.ts': 'export namespace View { namespace UI { interface Item { value: number } } } export function draw(): View.UI.Item',
    'main.ts': 'import {draw as left} from "./a"; import {draw as right} from "./b";\nlet item=left();\nitem=right();',
}, BUNDLER, ['main.ts(3,1): TS2741'], prints=['import("$PWD/a").View.UI.Item', 'import("$PWD/b").View.UI.Item'])

case('a named import combines an ambient namespace type with the exported value property', {
    'api.d.ts': 'declare module "api" { namespace api { interface Item { refresh():this } interface Client extends Item { Item:number } } const api:api.Client; export = api; }',
    'main.ts': 'import * as api from "api"; import {Item} from "api";\nconst value:number=Item;\nconst a:api.Item=api;\nconst b:Item=api.refresh();\nconst c:Item=a;',
}, ['--module', 'commonjs', '--target', 'es2015'], ['main.ts(4,7): TS2322', 'main.ts(5,7): TS2322'],
     roots=('api.d.ts', 'main.ts'), prints=['import("api").Client.Item', "'Client' is assignable to the constraint of type 'this'"])

case('exported namespace imports keep their public name through ambient star exports', {
    'lib.d.ts': 'declare module "base" { export function load(s:string):Promise<number[]>; }\n'
                'declare module "lib" { import * as impl from "base"; export {impl as promises}; }\n'
                'declare module "node:lib" { export * from "lib"; }',
    'main.ts': 'import * as l from "node:lib";\nimport { promises } from "lib";\n'
               'const a:string=l.promises.load("x");\nconst b:string=promises.load("x");\nconst c=l.impl;\nimport {impl} from "lib";\ndeclare let lib:typeof import("node:lib");\nconst d:string=lib.promises.load("x");',
}, BUNDLER, ['main.ts(3,7): TS2322', 'main.ts(4,7): TS2322', 'main.ts(5,11): TS2339',
             'main.ts(6,9): TS2460', 'main.ts(8,7): TS2322'],
     roots=('lib.d.ts', 'main.ts'), prints=["Type 'Promise<number[]>'", "Property 'impl' does not exist"])

case('import types distinguish namespaces from nested types and values', {
    'a.ts': 'export namespace N { export interface A{} export const x=1 } export default N',
    'main.ts': 'type T=import("./a").N;\ntype U=import("./a").default;\ntype V=import("./a").N.A;\ntype W=typeof import("./a").default;',
}, BUNDLER, ['main.ts(1,22): TS2694', 'main.ts(2,22): TS2694'])

case('JSDoc import types report the public namespace alias', {
    'a.d.ts': 'declare namespace N { export const x: string } export default N;',
    'main.js': '/** @type {import("./a.js").default} */ export const x = 1;',
}, BUNDLER + ['--checkJs', '--allowJs'], ['main.js(1,29): TS2694'], roots=('main.js',),
     prints=["has no exported member 'default'."])

case('private namespaces stay local when an export alias uses the same name', {
    'main.ts': "declare module 'm' { namespace X { interface I {} } function y():void; export {y as X}; function f():X.I; }\ndeclare module 'm' { function g():X.I; }",
}, ['--target', 'es2015'], ['main.ts(2,35): TS2503'])

case('equality comparisons distinguish identically named interfaces from different modules', {
    'a.ts': 'export interface F { a: number }',
    'b.ts': 'export interface F { b: number }',
    'main.ts': 'import * as A from "./a"; import * as B from "./b";\ndeclare let a:A.F, b:B.F;\nif (a === b) {}',
}, BUNDLER, ['main.ts(3,5): TS2367'], prints=['import("$PWD/a").F', 'import("$PWD/b").F'])

case('path references supply namespace members before aliases are checked', {
    'internal.ts': 'namespace My.Internal { export const enum Flag { Off, On } }',
    'main.ts': '/// <reference path="./internal.ts" />\nnamespace App.Entry { import I = My.Internal;\nconst value:never = I.Flag.Off; }',
}, ['--target', 'es2015'], ['main.ts(3,7): TS2322'], prints=["Type 'Flag.Off'"])

case('cyclic path references retain the opening namespace exports', {
    'main.ts': '/// <reference path="./other.ts" />\nnamespace A.B { export class Item {} }',
    'other.ts': '/// <reference path="./main.ts" />\nnamespace A.B { export function read() { return B.Item; } }',
}, ['--target', 'es2015'])

case('a missing default expression leaves the next variable declaration intact', {
    'main.js': 'export default class A {}\nexport default var A = 10;',
}, ['--target', 'es2015', '--allowJs', '--checkJs', '--noWrite'],
     ['main.js(1,22): TS2528', 'main.js(1,22): TS2652', 'main.js(2,15): TS2528',
      'main.js(2,16): TS1109', 'main.js(2,20): TS2652'], roots=('main.js',), status=1)

case('an unfinished decorated expression leaves the next statement intact', {
    'main.ts': 'const a = @decorator\nmissing!',
}, [*BUNDLER, '--noWrite'], ['main.ts(1,21): TS1109', 'main.ts(2,1): TS2304'], status=1)

case('local exports expose globally augmented classes and interfaces under aliases', {
    'lib.d.ts': 'declare global { class Model { id: string; } interface Info {x:number} }\n'
                'export { Model, Model as Other, Info };',
    'main.ts': 'import * as B from "./lib";\nimport { Model as M, Info } from "./lib";\n'
               'const a:string=new B.Other().id;\nconst x:number=new B.Model().id;\n'
               'const y:number=new M().id;\nconst z:Info={x:"x"};\nconst t:B.Info={x:"x"};',
}, ['--target', 'esnext', '--module', 'commonjs'],
   ['main.ts(4,7): TS2322', 'main.ts(5,7): TS2322', 'main.ts(6,15): TS2322', 'main.ts(7,17): TS2322'])

case('qualified ambient bases supply inherited members to Pick with skipLibCheck', {
    'base.d.ts': 'declare module "transport" { export class Socket { write(s:string): boolean; } }\n'
                 'declare module "node:transport" { export * from "transport"; }\n'
                 'declare module "terminal" { import * as net from "node:transport"; '
                 'class Writer extends net.Socket { cols:number } }',
    'main.ts': '/// <reference path="./base.d.ts" />\nimport {Writer} from "terminal";\n'
               'declare const w:Writer;\nw.write(1);\n'
               'declare function use(w:Pick<Writer, "cols"|"write">):void;\n'
               'use({cols: 80, write(chunk){return chunk.length > 0;}});',
}, ['--target', 'esnext', '--skipLibCheck'], ['main.ts(4,9): TS2345'])

case('JavaScript parameter defaults contribute only initialized binding names', {
    'main.js': 'export const object = ({required, optional=false}={}) => {};\n'
               'export const array = ([required, optional=false]=[]) => {};\nobject({required:true});',
}, ['--target', 'esnext', '--allowJs', '--checkJs', '--noEmit'],
   ['main.js(1,25): TS2339', 'main.js(2,24): TS7031', 'main.js(3,9): TS2353'], roots=('main.js',))

case('tuple defaults report missing bindings and preserve contextual types', {
    'main.ts': 'type F = (p?: [string?,number?])=>void;\nconst f:F = ([x,y]=[]) => {const z:number=x;};',
}, ['--target', 'esnext'], ['main.ts(2,15): TS7031', 'main.ts(2,17): TS7031', 'main.ts(2,34): TS2322'])

case('JavaScript constructors evolve arrays while methods infer from independent writes', {
    'main.js': 'class A { constructor(){this.foo=[]; this.foo.push("x"); this.foo.unshift(1); } }\n'
               'class B { m(){this.foo=[]; this.foo.push(1);} }\n'
               'class C { m(){this.foo=0; this.foo=this.foo+"s";} }\n'
               '/** @type {boolean} */ const x=new A().foo[0];',
}, ['--target', 'esnext', '--allowJs', '--checkJs', '--noEmit'],
   ['main.js(2,15): TS7008', 'main.js(3,27): TS2322', 'main.js(4,30): TS2322'], roots=('main.js',))

case('Temporal factories preserve distinct calendar and instant fields', {
    'main.ts': 'const i = Temporal.Instant.from("s");\nconst ns: number = i.epochNanoseconds;\n'
               'i.toString({timeZone:"UTC"});\ni.year;\n'
               'const md = Temporal.PlainMonthDay.from("02-15");\nconst code: number = md.monthCode;\nmd.month;',
}, ['--target', 'esnext'],
   ['main.ts(2,7): TS2322', 'main.ts(4,3): TS2339', 'main.ts(6,7): TS2322', 'main.ts(7,4): TS2339'])

case('ambient inline namespaces expose re-exported values but hide private bindings', {
    'lib.d.ts': 'declare module "values" { const o: { id: number }; export = o; }\n'
                'declare module "names" { export { id as code } from "values"; export const tag: string; const hidden: string; }',
    'main.ts': '/// <reference path="./lib.d.ts" />\nimport {hidden} from "names";\n'
               'declare const ns: typeof import("names");\nconst wrong: string = ns.code;\n'
               'const other: number = ns.tag;\nns.missing;',
}, ['--target', 'es2020', '--module', 'commonjs', '--skipLibCheck'],
   ['main.ts(2,9): TS2459', 'main.ts(4,7): TS2322', 'main.ts(5,7): TS2322', 'main.ts(6,4): TS2339'])

case('an index signature on an ambient export assignment does not create named exports', {
    'lib.d.ts': 'declare module "values" { interface Box { id:number; [k:string]:number } const box:Box; export = box; }',
    'main.ts': '/// <reference path="./lib.d.ts" />\nimport {missing, id} from "values";\nconst bad:string=id;',
}, ['--target', 'esnext', '--skipLibCheck'], ['main.ts(2,9): TS2305', 'main.ts(3,7): TS2322'])

case('ambient assignments expose a default function and typed named properties', {
    'lib.d.ts': 'declare module "tools" { function run(): void; export = run; }\n'
                'declare module "sizes" { const sizes: {x:number}; export = sizes; }',
    'main.ts': '/// <reference path="./lib.d.ts" />\nimport * as tools from "tools";\n'
               'tools.default();\ntools.missing;\nexport * from "tools";\n'
               'import {x, y} from "sizes";\nconst bad:string=x;',
}, ['--target', 'es2015', '--module', 'commonjs'],
   ['main.ts(4,7): TS2339', 'main.ts(5,15): TS2498', 'main.ts(6,12): TS2305', 'main.ts(7,7): TS2322'])

case('export assignment rejects both forms of star export', {
    'lib.ts': 'const api = {x: 1}; export = api;',
    'main.ts': 'export * from "./lib";\nexport * as api from "./lib";\nexport {} from "./lib";',
}, ['--target', 'es2015', '--module', 'commonjs'], ['main.ts(1,15): TS2498', 'main.ts(2,22): TS2498'])

case('named re-exports retain the type of an assigned property', {
    'lib.ts': 'const api = {x: 1}; export = api;',
    'named.ts': 'export { x } from "./lib";',
    'main.ts': 'import { x } from "./named";\nconst wrong:string=x;',
}, ['--target', 'es2015', '--module', 'commonjs'], ['main.ts(2,7): TS2322'])

case('UMD namespace and module augmentations share typed exports', {
    'lib.d.ts': 'export as namespace Tools; export const version: string;',
    'main.ts': 'import * as api from "./lib";\n'
               'declare global { namespace Tools { const size: number; } }\n'
               'declare module "./lib" { const ready: boolean; }\n'
               'const a: string = api.size;\nconst b: number = Tools.version;\nconst c: number = Tools.ready;',
}, ['--target', 'es2015', '--module', 'commonjs'],
   ['main.ts(4,7): TS2322', 'main.ts(5,7): TS2322', 'main.ts(6,7): TS2322'])

case('global variable annotations check cycles and resolve module locals', {
    'main.ts': 'export {}; interface Local {} const selfRef=1;\ndeclare global {\n'
               'const a: typeof b;\nconst b: typeof a;\nconst selfRef: typeof selfRef;\n'
               'const local: Local;\nconst z: Missing;\n}',
}, ['--target', 'esnext'], ['main.ts(3,7): TS2502', 'main.ts(4,7): TS2502',
                            'main.ts(5,7): TS2502', 'main.ts(7,10): TS2304'])

case('a reopened global namespace sees both earlier exports and local aliases', {
    'base.d.ts': 'declare namespace Shared { interface Base { x: string } }',
    'main.ts': '/// <reference path="./base.d.ts" />\nexport {};\ntype Local = number;\n'
               'declare global { namespace Shared { type Entry = Local; type Visible = Base } }\n'
               'const wrong: Shared.Entry = "bad";\nconst alsoWrong: Shared.Visible = {x: 1};',
}, ['--target', 'esnext'], ['main.ts(5,7): TS2322', 'main.ts(6,36): TS2322'])

case('an invalid augmentation still checks its nested modules', {
    'main.ts': 'export {};\ndeclare export module "a" { module "inside" {} }',
}, ['--target', 'es2015'], ['main.ts(2,1): TS2668', 'main.ts(2,9): TS1029',
                           'main.ts(2,23): TS2664', 'main.ts(2,36): TS2435'])

case('an ambient variable can reference a namespace alias before its body is checked', {
    'main.ts': 'export namespace N { export class C {} }\nexport declare module "aug" {\n'
               '    import Alias = N;\n    export var value: Alias;\n}',
}, ['--target', 'es2015'], ['main.ts(2,1): TS2668', 'main.ts(2,23): TS2664', 'main.ts(4,23): TS2709'])

case('unparenthesized signatures do not leak expressions into the next statement', {
    'main.ts': 'type U=string | (x:number,y:number) => void; type I=number & new () => boolean & null;',
}, [*BUNDLER, '--noWrite'], ['main.ts(1,16): TS1385', 'main.ts(1,61): TS1388'], status=1)

case('an instance property type cannot see a constructor parameter', {
    'main.ts': 'class C { field:typeof value; constructor(value:number) {} }',
}, ['--target', 'es2015', '--strict', 'false'], ['main.ts(1,24): TS2844'])

case('an accessor keyword before a generator is a separate shorthand', {
    'main.ts': 'const c={ get\n *x() {} };\n',
}, ['--noWrite', '--target', 'es2015', '--strict', 'false'],
    ['main.ts(1,11): TS18004', 'main.ts(2,2): TS1005'], status=1)

case('a malformed shorthand does not bind the name after the dot', {
    'main.ts': 'const b={a.b};\n',
}, ['--noWrite', '--target', 'es2015'],
    ['main.ts(1,10): TS18004', 'main.ts(1,11): TS1005'], status=1)

for order, extra in [('default', []), ('typesfirst', ['main.js(1,25): TS2307'])]:
    case('invalid JSDoc import assignment under ' + order, {
        'main.js': '/** @import x = require("unavailable") */',
    }, ['--noWrite', '--noEmit', '--checkOrder', order, '--allowJs', '--checkJs', '--target', 'es2015'],
        ['main.js(1,15): TS1005', 'main.js(1,15): TS1141', *extra], roots=('main.js',), status=1)

case('a CommonJS function expression exports a value without an instance type', {
    'main.js': '/** @typedef {import("./factory")} Factory */',
    'factory.js': 'module.exports = function create() { return {}; };',
}, ['--noEmit', '--allowJs', '--checkJs', '--target', 'esnext'],
    ['main.js(1,15): TS1340'], roots=('main.js', 'factory.js'))

case('JSDoc inheritance checks the mixin and its captured superclass', {
    'main.js': """class Base { value = 1; }
class Other { other = 1; }
/**
 * @template {new (...args: any[]) => any} T
 * @param {T} Parent
 */
function mix(Parent) { return class extends Parent { extra = true; }; }
/** @extends {Base} */
class Good extends mix(Base) {}
/** @extends {Other} */
class Bad extends mix(Base) {}
""",
}, ['--noEmit', '--allowJs', '--checkJs', '--target', 'esnext'],
    ['main.js(10,15): TS8023'], roots=('main.js',))

case('JSDoc inheritance specializes factory constructor parameters', {
    'main.js': """/** @template T */
class A {
    /** @param {T} value */
    constructor(value) { this.value = value; }
    /** @returns {typeof A} */
    static extend() { return this; }
}
/** @extends {A<string>} */
class B extends A.extend() {}
new B("ok");
new B(1);
""",
}, ['--noEmit', '--allowJs', '--checkJs', '--target', 'esnext'],
    ['main.js(11,7): TS2345'], roots=('main.js',))

case('a nullish expando initializer retains the implicit any member type', {
    'main.js': 'var o = {}; o.y = void 0; o.y + 1;',
}, ['--noEmit', '--target', 'es2015', '--allowJs', '--checkJs', '--strict'],
    ['main.js(1,13): TS7008'], roots=('main.js',))

case('a dynamic with scope suppresses lexical namespace this errors', {
    'main.ts': 'namespace N { with ({}) { var f = () => this; } }',
}, ['--noEmit', '--target', 'es2015', '--alwaysStrict'],
    ['main.ts(1,15): TS1101', 'main.ts(1,15): TS2410'])

case('an incomplete decorator retains type and expression errors', {
    'main.ts': '@<[[import(argument,\n',
}, ['--noWrite', '--target', 'es2015'],
     ['main.ts(1,2): TS1109', 'main.ts(1,12): TS1141', 'main.ts(1,12): TS2304',
      'main.ts(1,21): TS1109', 'main.ts(2,1): TS1005'], status=1)

case('a missing comparison operand leaves the assignment for the enclosing expression', {
    'main.ts': "export = } x = ( y = z ==== 'function') {\n",
}, ['--noWrite', '--target', 'es2015'],
     ['main.ts(1,10): TS1109', 'main.ts(1,12): TS2304', 'main.ts(1,16): TS2364',
      'main.ts(1,18): TS2304', 'main.ts(1,22): TS2304', 'main.ts(1,27): TS1109',
      'main.ts(1,39): TS1005', 'main.ts(2,1): TS1005'], status=1)

case('a misplaced hashbang leaves the following regex intact', {
    'main.ts': 'const a=1;\n#!/usr/bin/env node',
}, ['--noWrite', '--target', 'es2015', '--lib', 'es5'],
     ['main.ts(2,1): TS18026', 'main.ts(2,3): TS2362', 'main.ts(2,12): TS2304',
      'main.ts(2,16): TS1005', 'main.ts(2,16): TS2304'], status=1)

case('only exported namespace errors include the module name', {
    'main.ts': 'export namespace N { export interface A{} }\nnamespace Local { export interface A{} }\ntype X=N.Missing;\ntype Y=Local.Missing;',
}, BUNDLER, ['main.ts(3,10): TS2694', 'main.ts(4,14): TS2694'],
     prints=["Namespace '\"$PWD/main\".N' has no exported member 'Missing'.", "Namespace 'Local' has no exported member 'Missing'."])

case('invalid dynamic type arguments still resolve the module', {
    'main.ts': 'import<>("./other");\nimport<Promise<any>>("./missing");',
}, BUNDLER, ['main.ts(1,1): TS1326', 'main.ts(1,10): TS2307',
             'main.ts(2,1): TS1326', 'main.ts(2,22): TS2307'])

case('JSON namespace imports respect the importing module format', {
    'data.json': '{"name":"example","default":42}',
    'a.cts': 'import * as ns from "./data.json"; const s: string = ns.default.name; ns.name;',
    'a.mts': 'import * as ns from "./data.json" with { type: "json" }; const s: string = ns.default.name;\nns.name;',
}, NODE + ['--resolveJsonModule'], ['a.mts(2,4): TS2339'], roots=('a.cts', 'a.mts'))

case('an ESM re-export keeps the CommonJS module around its own default', {
    'a.cts': 'export default function f() {}',
    'main.mts': 'export {default as f} from "./a.cjs"; import * as self from "./main.mjs";\nself.f(); self.f.default();',
}, NODE, ['main.mts(2,6): TS2349'], roots=('main.mts',))

case('an imported interface leaves the global constructor available', {
    'types.ts': 'export interface Date { year: number }',
    'main.ts': 'import {Date} from "./types"; function f(x: Date){return new Date(x.year, 0)}',
}, BUNDLER + ['--isolatedModules'], ['main.ts(1,9): TS2866'])

case('an augmentation sees its own name for an export-assignment namespace', {
    'node_modules/foo/index.d.ts': 'export = M; declare namespace M { interface Point {x:number} class A {a:number} }',
    'augment.d.ts': 'import * as Alias from "foo"; declare module "foo" {interface A {point():Alias.Point}}',
    'main.ts': 'import * as f from "foo";\nconst s:string=new f.A().point().x;',
}, ['--module', 'commonjs'], ['main.ts(2,7): TS2322'], roots=('main.ts', 'augment.d.ts'))

case('callable values inherit global Function extensions after their own properties', {
    'main.ts': '''export {};
declare global { interface Function { now():string; opt?:number } }
class C {}
function f(){}
const a:number=C.now();
const b:number=f['now']();
const before:number=C['opt'];
C['opt']=2;
class D {static now(){return 2}}
const d:number=D.now();
const e:number=C['opt'];''',
}, BUNDLER, ['main.ts(5,7): TS2322', 'main.ts(6,7): TS2322', 'main.ts(7,7): TS2322'])

case('type stars are visible in type positions but absent from namespace values', {
    'values.ts': 'export class A {} export class B {}',
    'index.ts': 'export type * from "./values"; export {B} from "./values";',
    'main.ts': 'import * as ns from "./index";\nlet a: ns.A = new ns.A();\nnew ns.B();',
}, BUNDLER, ['main.ts(2,22): TS2339'])

case('a second star cannot silently replace an unrelated binding', {
    'one.ts': 'export class A {}',
    'two.ts': 'export class A {}',
    'main.ts': 'export type * from "./one";\nexport * from "./two";',
}, BUNDLER, ['main.ts(2,1): TS2308'])

case('two star paths to one value preserve the value', {
    'one.ts': 'export class A {}',
    'two.ts': 'export type * from "./one"; export * from "./one";',
    'main.ts': 'import {A} from "./two"; new A();',
}, BUNDLER)

case('isolated class fields require a literal key or global Symbol property', {
    'main.ts': 'const names = { x: "a" } as const;\nexport class C { [names.x] = 1; [Symbol.iterator]():void {} }',
}, ['--target', 'esnext', '--declaration', '--isolatedDeclarations', '--noWrite'], ['main.ts(2,18): TS9038'], status=1)

case('a matching named export suggests a replacement for a missing default', {
    'mod.ts': 'export interface A {}',
    'main.ts': 'import A from "./mod";',
}, ['--target', 'esnext', '--module', 'commonjs'], ['main.ts(1,8): TS2613'], prints=['import { A } from'])

case('JavaScript imports of ambient interfaces point at the exported name', {
    'dep.d.ts': 'declare module "dep" { export interface Item {} }',
    'main.js': 'import { Item as Other } from "dep";',
}, [*BUNDLER, '--allowJs', '--checkJs'], ['main.js(1,10): TS18042'],
    roots=('dep.d.ts', 'main.js'), prints=['import("dep").Item'])

case('an empty export name retains its literal type through a self import', {
    'main.ts': 'const empty = "empty"; export {empty as ""};\nimport {"" as value} from "./main";\nconst x: "other" = value;',
}, BUNDLER, ['main.ts(3,7): TS2322'], prints=['"empty"'])

case('an alias in a second script cannot augment a type merged with an erased namespace', {
    'first.ts': 'interface A {} namespace A {}',
    'second.ts': 'type A = {}',
}, ['--target', 'esnext'], ['second.ts(1,6): TS2649'], roots=('first.ts', 'second.ts'))

case('namespace aliases distinguish explicit type exports from interfaces', {
    'a.ts': 'type Foo = {x:number}; class A {}; export type {Foo, A}; export interface I{}',
    'main.ts': 'import a = require("./a");\nimport foo = a.Foo;\nimport cls = a.A;\nimport iface = a.I;',
}, ['--module', 'commonjs', '--target', 'esnext'], ['main.ts(2,14): TS1379', 'main.ts(3,14): TS1379'])

case('an exported unresolved internal alias needs both value and namespace lookup', {
    'main.ts': 'import Foo = Missing;\nexport {Foo as F};',
}, BUNDLER, ['main.ts(1,1): TS2303', 'main.ts(1,14): TS2304',
             'main.ts(1,14): TS2503', 'main.ts(2,9): TS2303'])

case('an unresolved named re-export cycle reports each alias', {
    'a.ts': 'export type { A } from "./main";',
    'main.ts': 'export type { A } from "./a";',
}, BUNDLER, ['a.ts(1,15): TS2303', 'main.ts(1,15): TS2303'])

case('type imports can supply ambient bases and abstract property names', {
    'a.ts': 'export class A {} export const key = Symbol();',
    'main.ts': 'import type {A, key} from "./a";\ndeclare class B extends A {}\n'
               'abstract class C { abstract [key]():void }\nclass D extends A {}',
}, BUNDLER, ['main.ts(4,17): TS1361'])

case('specifier lookahead separates type modifiers and names', {
    'a.ts': 'export const type = 0; export const as = 1;',
    'main.ts': 'import {type as as, type as as alias} from "./a";\nas; alias;',
}, BUNDLER, ['main.ts(2,5): TS1361'])

case('an augmentation extends the original callable behind a re-export', {
    'core.ts': 'export interface Expect { (n:number):string }',
    'index.ts': 'import { Expect } from "./core"; export { Expect }; export declare const expect:Expect;',
    'main.ts': 'import {expect} from "./index";\ndeclare module "./index" { interface Expect { extra():number } }\n'
               'const a:number=expect(1);\nconst b:string=expect.extra();',
}, BUNDLER, ['main.ts(3,7): TS2322', 'main.ts(4,7): TS2322'])

case('import aliases conflict only in spaces declared by their targets', {
    'lib.ts': 'export type T=number;export const n=1',
    'local.ts': 'import {T} from "./lib";\nconst T=1;\nexport default T;',
    'dup.ts': 'import {T} from "./lib";\ntype T=string;\nexport default T;',
    'name.ts': 'import {n as name} from "./lib";\nconst name=1;',
    'ok.ts': 'import type {T} from "./lib";\nconst T:T=1;\nexport default T;',
}, [*BUNDLER, '--isolatedModules'], [
    'local.ts(1,9): TS2865', 'dup.ts(1,9): TS2440', 'dup.ts(3,16): TS1292', 'name.ts(1,9): TS2440',
], roots=('local.ts', 'dup.ts', 'name.ts', 'ok.ts'))

case('invalid type import resolution mode points to the attribute value', {
    'lib.ts': 'export type T=number;',
    'main.ts': 'import type {T} from "./lib" with {"resolution-mode":"x"};',
}, BUNDLER, ['main.ts(1,54): TS1453'])

case('missing comma operand has zero width before whitespace', {
    'main.ts': '( , );',
}, ['--noWrite'], ['main.ts(1,2): TS2695', 'main.ts(1,3): TS1109', 'main.ts(1,5): TS1109'], status=1)

case('missing parameter retains its place in an overload', {
    'main.ts': 'function f(`hello`);\nfunction f(x: string);\nfunction f(x:string){return x;}',
}, ['--noWrite'], ['main.ts(1,10): TS7010', 'main.ts(1,12): TS1003',
    'main.ts(1,12): TS7006', 'main.ts(2,10): TS7010'], status=1)

case('invalid class and module names recover without declaring those names', {
    'main.ts': 'class void {}\ndeclare module `M` {}\n',
}, ['--noWrite'], ['main.ts(1,7): TS1005', 'main.ts(2,1): TS2304',
    'main.ts(2,9): TS2591', 'main.ts(2,16): TS1443'], status=1)

case('for await needs both a module and a supported target', {
    'main.ts': 'for await (const x of [1]) {}',
}, ['--target', 'es2015', '--module', 'es2022'], ['main.ts(1,5): TS1431', 'main.ts(1,5): TS1432'])

case('top-level module reparsing distinguishes calls from await operators', {
    'main.ts': 'export {};\nawait 1;\nawait (1);\nawait [1];\nawait\n 2;',
}, ['--target', 'es2015', '--module', 'es2022'], ['main.ts(2,1): TS1378'])

case('declaration syntax allows await bindings and quoted exports', {
    'main.d.ts': 'declare const await:any; declare class C extends await {} export { C as "a" };',
    'other.ts': 'const x=1; export {x as "a"};',
}, ['--module', 'es2015'], ['other.ts(1,25): TS18057'], roots=('main.d.ts', 'other.ts'))

for module in ('es2015', 'es2020', 'es2022'):
    case(f'quoted import and export names in {module}', {
        'main.ts': 'const x=1; export {x as "a"};\nimport {"a" as y} from "./main";\n'
                   'export {"a" as "b"} from "./main";\nexport * as "c" from "./main";',
    }, ['--module', module], [] if module == 'es2022' else [
        'main.ts(1,25): TS18057', 'main.ts(2,9): TS18057', 'main.ts(3,9): TS18057',
        'main.ts(3,16): TS18057', 'main.ts(4,13): TS18057',
    ])


case('default exports distinguish cyclic values, deferred reads and aliases', {
    'a.ts': "import D from './a'; export default { mixins:[D] };",
    'b.ts': "import D from './b'; export default { fn:()=>D };",
    'c.ts': "import D from './c'; export default D;",
}, BUNDLER, ['a.ts(1,22): TS7022', 'c.ts(1,8): TS2303', 'c.ts(1,22): TS2303'],
    roots=('a.ts', 'b.ts', 'c.ts'))

case('class member recovery resumes at a new declaration', {
    'main.ts': 'class C {\nclass D {}\nclass F {\nenum E {}',
}, BUNDLER, ['main.ts(2,1): TS1068', 'main.ts(4,1): TS1068'])

case('nonempty object after a heritage comma still needs a class body', {
    'main.ts': 'class A{}class C extends A, { x=1 }\n',
}, [], ['main.ts(2,1): TS1005'])

case('invalid import type attribute recovers at the comma expression', {
    'types.ts': 'export interface Thing{}',
    'main.ts': 'type T=import("./types",{with:{123,"resolution-mode":"require"}}).Thing;',
}, [*BUNDLER, '--noWrite', '--noEmit'], [
    'main.ts(1,8): TS1340', 'main.ts(1,32): TS2695', 'main.ts(1,32): TS1478',
    'main.ts(1,53): TS1005', 'main.ts(1,63): TS1128', 'main.ts(1,64): TS1128',
    'main.ts(1,65): TS1128', 'main.ts(1,66): TS1128', 'main.ts(1,67): TS2304',
], status=1)

case('Node20 require resolves the explicit module.exports binding', {
    'main.cts': 'import C = require("./api.mjs");\nconst x: string = new C().id;',
    'api.mts': 'export default class Default {} class C { id = 1 } export { C as "module.exports" };',
}, ['--module', 'node20'], ['main.cts(2,7): TS2322'], roots=('main.cts',))

case('Node20 require cannot construct a type-only module.exports binding', {
    'main.cts': 'import C = require("./api.mjs");\nnew C();',
    'api.mts': 'export default class C {} export type { C as "module.exports" };',
}, ['--module', 'node20'], ['main.cts(2,5): TS1362'], roots=('main.cts',))

case('a constructor re-export retains its value alongside a type namespace', {
    'main.ts': 'import { Factory } from "./api";\nconst x: string = new Factory().id;',
    'api.ts': 'export { Route as Factory } from "./route"; export declare namespace Factory { type Schema = number }',
    'route.ts': 'export class Route { id = 1 }',
}, BUNDLER, ['main.ts(2,7): TS2322'])

case('a referenced package reopens a global namespace before source checking', {
    'base.d.ts': 'declare namespace Runtime { interface Settings {} }',
    'extra.d.ts': 'declare module "library" { global { namespace Runtime { type Platform = "web" | "node"; } } }',
    'types.d.ts': '/// <reference path="./extra.d.ts" />',
    'main.ts': 'const ok: Runtime.Platform = "node";\nconst bad: Runtime.Platform = 42;',
}, [*BUNDLER, '--skipLibCheck'], ['main.ts(2,7): TS2322'], roots=('base.d.ts', 'main.ts', 'types.d.ts'))


case('a cycle preserves the imported constraint of a generic function', {
    'values.d.ts': 'import type * as S from "./schema.js"; export type Scalar = string | number; export type Example = S.Box<string>;',
    'schema.d.ts': 'import * as V from "./values.js"; export interface Box<T> { value: T } export declare function box<T extends V.Scalar>(x:T): Box<T>;',
    'main.ts': 'import * as S from "./schema.js";\nconst x = S.box("a");\nconst ok: "a" = x.value;\nconst bad: "b" = x.value;\nS.box({});',
}, [*BUNDLER, '--skipLibCheck'], ['main.ts(4,7): TS2322', 'main.ts(5,7): TS2345'])


case('namespace and default imports share the exported expression', {
    'values.ts': 'export default { count: 42 };',
    'main.ts': "import v, * as ns from './values';\nconst a: string = ns.default.count;\nconst b: boolean = v.count;",
}, BUNDLER, ['main.ts(2,7): TS2322', 'main.ts(3,7): TS2322'])
case('anonymous default declarations keep their signatures', {
    'f.ts': 'export default function(x: number) { return x; }',
    'c.ts': 'export default class { field = 1; }',
    'main.ts': "import f from './f'; import C from './c';\nf('a');\nconst s: string = new C().field;",
}, BUNDLER, ['main.ts(2,3): TS2345', 'main.ts(3,7): TS2322'])
case('default identifier re-exports a type', {
    'c.ts': 'interface Item { field: string } export default Item;',
    'main.ts': "import Item from './c';\nconst v: Item = {field: 1};",
}, BUNDLER, ['main.ts(2,18): TS2322'])
case('export lists distinguish global and unknown names', {
    'main.ts': 'export {string, X, undefined};export type {number}',
}, BUNDLER, ['main.ts(1,9): TS2661', 'main.ts(1,17): TS2304', 'main.ts(1,20): TS2661', 'main.ts(1,44): TS2661'])
# The last declaration file takes priority when calling an overloaded
# function, in source order. ReturnType uses the last signature instead.
DELAY_GLOBALS = {
    'browser.d.ts': '''declare global {
  interface BrowserToken { readonly browser: true }
  function delay(callback: Function | string): BrowserToken;
}
export {};''',
    'runtime.d.ts': '''declare global {
  interface RuntimeToken { readonly runtime: true }
  function delay(callback: () => void): RuntimeToken;
  function delay(callback: (input: number) => void): number;
}
export {};''',
    'main.ts': '''const browser: BrowserToken = delay("log()");
const chosen: never = delay(() => {});
const last: never = null! as ReturnType<typeof delay>;
const numbered: never = delay((input: number) => {});''',
}
for first, last, expected_types in [
    ('browser', 'runtime', ['RuntimeToken', 'number', 'number']),
    ('runtime', 'browser', ['BrowserToken', 'BrowserToken', 'BrowserToken']),
]:
    case(f'global overload groups with {last} declared last', {
        **DELAY_GLOBALS,
        'tsconfig.json': json.dumps({'compilerOptions': {'strict': True, 'noEmit': True},
                                     'files': [f'{first}.d.ts', f'{last}.d.ts', 'main.ts']}),
    }, ['-p', '.'], [f'main.ts({line},7): TS2322' for line in range(2, 5)], roots=(),
         prints=[f"main.ts({line},7): error TS2322: Type '{name}'" for line, name in enumerate(expected_types, 2)])
case('global overload augments the DOM declaration', {
    'extra.d.ts': 'declare global { function setInterval(cb: () => void, ms: number): "runtime"; }\nexport {};',
    'main.ts': '''const fallback: number = setInterval("log()", 100);
const call: "runtime" = setInterval(() => {}, 5);
const last: "runtime" = null! as ReturnType<typeof setInterval>;
const fail: "runtime" = setInterval("log()", 100);''',
}, ['--strict'], ['main.ts(4,7): TS2322'], roots=('extra.d.ts', 'main.ts'))

case('ambient namespace re-exports retain qualified types, calls and defaults', {
    'globals.d.ts': """declare module 'some' {
  export const version: string
}
declare module 'some' {
  export * as more from 'extra'
}
declare module 'extra' {
  export function read(p:string):Promise<string>
  export interface Entry {type:string}
  export const value: Entry
  export default function hello():void
}
declare module 'renamed' { export * from 'some' }""",
    'main.ts': """import { more as fs } from 'some'
import { more } from 'renamed'
import * as other from 'some'
const s = fs.read('x');
const a:never=s;
const b:never=fs.value;
const x:fs.Entry={type:3};
const y:more.Entry={type:3};
const z:other.more.Entry={type:3};
other.more.read(0)
more.read(0)
fs.read(0)
fs.missing
fs.default()
async function check(filepath:string, files?:Map<string,Promise<string>>){
  let code=files?.get(filepath);
  if (!code){
    code=fs.read(filepath).catch(()=> '');
    files?.set(filepath, code);
  }
  const done:string=await code;
}""",
}, ['--strict', '--module', 'preserve', '--target', 'esnext', '--skipLibCheck'], [
    'main.ts(5,7): TS2322', 'main.ts(6,7): TS2322', 'main.ts(7,19): TS2322',
    'main.ts(8,21): TS2322', 'main.ts(9,27): TS2322', 'main.ts(10,17): TS2345',
    'main.ts(11,11): TS2345', 'main.ts(12,9): TS2345', 'main.ts(13,4): TS2339',
], roots=('globals.d.ts', 'main.ts'))

case('a cycle of namespace re-exports can be read in declaration order', {
    'globals.d.ts': """declare module 'up' { export * as down from 'mid' }
declare module 'mid' { export * as deep from 'deep' }
declare module 'deep' {
 export const num: number;
 export default class Thing { name: string };
 export interface Info { name: string }
 export * as parent from 'up'
}""",
    'main.ts': """import { down } from 'up'
import { deep } from 'mid'
import * as up from 'up'
const x: string=down.deep.num;
const y: string=up.down.deep.num;
const p: down.deep.Info={name:5};
const w: string=deep.parent.down.deep.num;
const a:string=deep.num;
const inst: number = new down.deep.default().name;
deep.Thing;""",
}, ['--strict', '--module', 'preserve', '--target', 'esnext', '--skipLibCheck'], [
    'main.ts(4,7): TS2322', 'main.ts(5,7): TS2322', 'main.ts(6,26): TS2322',
    'main.ts(7,7): TS2322', 'main.ts(8,7): TS2322', 'main.ts(9,7): TS2322',
    'main.ts(10,6): TS2339',
], roots=('globals.d.ts', 'main.ts'))

case('a type-only namespace re-export is a qualifier but not a value', {
    'globals.d.ts': """declare module 'up' { export type * as down from 'mid' }
declare module 'mid' { export const num: number; export interface Info { name:string } }""",
    'main.ts': """import { down } from 'up'
import * as up from 'up'
const x: string=down.num;
const y: string=up.down.num;
const p: down.Info={name:5};
const q: up.down.Info={name:5};""",
}, ['--strict', '--module', 'preserve', '--target', 'esnext', '--skipLibCheck'], [
    'main.ts(3,7): TS2322', 'main.ts(3,17): TS1362', 'main.ts(4,20): TS2339',
    'main.ts(5,21): TS2322', 'main.ts(6,24): TS2322',
], roots=('globals.d.ts', 'main.ts'))

for host in ('dom', 'webworker'):
    case(f'WebAssembly augmentation preserves the {host} namespace', {
        'augment.d.ts': """export {};
declare global { namespace WebAssembly { interface Module {} } }""",
        'main.ts': """const imports: WebAssembly.Imports = {};
imports.env = { seed: 1 };
const invalid: WebAssembly.ModuleImports = { text: 'bad' };
const mod: WebAssembly.Module = new WebAssembly.Module(new Uint8Array());""",
    }, ['--strict', '--target', 'esnext', '--lib', f'esnext,{host}', '--skipLibCheck'],
       ['main.ts(3,46): TS2322'], roots=('augment.d.ts', 'main.ts'))

case('WebAssembly types require a web host library', {
    'main.ts': 'type Missing = WebAssembly.Imports;',
}, ['--strict', '--target', 'esnext', '--lib', 'esnext'], ['main.ts(1,16): TS2503'])

case('an explicit generic factory result crosses an unlinked import cycle', {
    'service.ts': """import {use} from './user';
import {token} from './tokens';
export const Service=token<Service>('storage');
export interface Service {get():string}
export const run=use;""",
    'tokens.ts': """export interface Token<T>{ (t:unknown):void; id:T }
export function token<T>(id:string):Token<T> { return null! }
export interface Container { get<T>(id:Token<T>):T }""",
    'user.ts': """import {Service} from './service';
import {Container} from './tokens';
export function use(container: Container): string {
  const x = container.get(Service);
  const bad:number=x.get();
  return x.get();
}""",
}, ['--strict', '--module', 'preserve'], ['user.ts(5,9): TS2322'], roots=('service.ts',))

case('an unresolved union bound cannot establish a conditional iterator', {
    'main.ts': """import type {AnyStore,Input, Config} from 'not-a-real-store';
type Base = Config | AnyStore;
type Params<T extends Base> = T extends AnyStore ? undefined extends Input<T> ? [value:T, input?: Input<T>] : [value:T,input:Input<T>] : [value:T];
function f<T extends Base>(...[a,b]:Params<T>) {
  if ("load" in a) a.load(b);
}""",
}, ['--strict', '--module', 'preserve'], ['main.ts(1,43): TS2307', 'main.ts(4,31): TS2488'])

case('an unresolved imported callee supplies no parameter types to callbacks', {
    'main.ts': """import { fn, type Input } from 'missing-types';
fn(x => x);
const api = fn();
api.run(x => x);
const item: Input = fn();
item.on(({ e }) => e);
declare function stuff(arg: Input): Input;
stuff(x => x);""",
}, ['--strict', '--module', 'preserve'], [
    'main.ts(1,32): TS2307', 'main.ts(2,4): TS7006', 'main.ts(4,9): TS7006',
    'main.ts(6,12): TS7031', 'main.ts(8,7): TS7006',
])

case('an untyped generic result keeps its callback provenance after a spread and a return', {
    'main.ts': """import type { Service } from 'missing';
declare function create(): Service;
declare function resolve<T>(source: T | (() => T)): T;
interface Options { service?: Service | (() => Service) }
const defaults = { service: () => create() };
function setup(opts?: Options) {
    const merged = { ...defaults, ...opts };
    return { ...merged, service: resolve(merged.service) };
}
const result = setup();
const { service } = result;
service.on(value => value.read());
result.service.on(next => next.read());""",
}, ['--strict', '--module', 'preserve'], ['main.ts(1,30): TS2307', 'main.ts(12,12): TS7006', 'main.ts(13,19): TS7006'])

case('explicit any and failed references remain distinct on object properties', {
    'main.ts': """declare const typed: { item: any };
const { item } = typed;
item.read(value => value);
item.read<string>();
const { failed } = { failed: missing };
failed.read(value => value);
failed.read<string>();
const known = { valid: 1 as any };
known.valid.subscribe(value => value);
known.valid.subscribe<string>();""",
}, ['--strict', '--module', 'preserve'], ['main.ts(3,11): TS7006', 'main.ts(4,1): TS2347', 'main.ts(5,30): TS2304', 'main.ts(6,13): TS7006', 'main.ts(9,23): TS7006', 'main.ts(10,1): TS2347'])

case('an inferred any result cannot supply a callback signature', {
    'main.ts': """declare function identity<T>(value: T): T;
declare const untyped: any;
declare const typed: { on(cb: (x: number) => void): void };
identity(untyped).on(x => x);
identity(typed).on(x => x);
identity(typed).on(x => x.toUpperCase());""",
}, ['--strict', '--module', 'preserve'], ['main.ts(4,22): TS7006', 'main.ts(6,27): TS2339'])

case('a result alias resolves the failed import in the declaring module', {
    'lib.ts': """import type { Store, Creator } from 'missing';
type Result<T> = T extends Creator ? Store<T> : never;
type Alias<T> = Store<T>;
export declare function conditional<T>(input: T): Result<T>;
export declare function plain<T>(input: T): Alias<T>;""",
    'main.ts': """import { conditional, plain } from './lib';
type Store<T> = { on(callback: (value: T) => void): void };
const state = conditional({ x: 1 });
state.on(event => event.x);
plain(1).on(value => value);""",
}, ['--strict', '--module', 'preserve'], ['lib.ts(1,37): TS2307', 'main.ts(4,10): TS7006', 'main.ts(5,13): TS7006'])

case('an unresolved constraint follows a contextual callback parameter', {
    'main.ts': """import type { Readable } from 'missing';
declare function watch<T>(read: () => T, apply: (current: T) => void): void;
function observe<S extends Readable<any>>(store: S) {
    watch(() => store, current => current.subscribe(value => value));
}""",
}, ['--strict', '--module', 'preserve'], ['main.ts(1,31): TS2307', 'main.ts(4,53): TS7006'])

case('a conditional result propagates failed inference but not explicit any', {
    'lib.ts': """import type { Creator, Store, Readable } from 'missing';
type Result<T> = T extends Creator ? Store<T> : never;
export declare function make<T>(input: T): Result<T>;
export declare function select<T, R>(value: T, f: (item: T extends Readable<infer X> ? X : never) => R): R;""",
    'main.ts': """import { make, select } from './lib';
import { create } from 'unavailable';
declare const value: any;
const failed = make(create());
const unknownValue = make(value);
select(failed, item => item.context);
select(unknownValue, item => item.context);""",
}, ['--strict', '--module', 'preserve'], ['lib.ts(1,47): TS2307', 'main.ts(2,24): TS2307', 'main.ts(7,30): TS18046'])

case('unresolved inference patterns retain their written type arguments', {
    'main.ts': """import type { Readable } from 'missing';
function apply<T, U>(read: (value: T extends Readable<infer X> ? X : never) => U,
                      v: T extends Readable<infer Y> ? Y : never) {
    read(v);
}""",
}, ['--strict', '--module', 'preserve'], ['main.ts(1,31): TS2307', 'main.ts(4,10): TS2345'])

case('a conditional rest tuple preserves the failing argument position', {
    'lib.ts': """import type { Creator, Store, Input, Readable } from 'missing';
type Result<T> = T extends Creator ? Store<T> : never;
type Args<T> = T extends Creator
    ? undefined extends Input<T> ? [T, Input<T>?] : [T, Input<T>]
    : [T];
export declare function make<T>(...args: Args<T>): Result<T>;
export declare function read<T, R>(value: T, f: (item: T extends Readable<infer X> ? X : never) => R): R;""",
    'main.ts': """import { make, read } from './lib';
import { create } from 'unavailable';
declare const value: any;
const failed = make(create(), {});
const known = make(value, {});
read(failed, item => item.context);
read(known, item => item.context);""",
}, ['--strict', '--module', 'preserve'], ['lib.ts(1,54): TS2307', 'main.ts(2,24): TS2307', 'main.ts(7,21): TS18046'])

case('global augmentation preserves standard weak constructor signatures', {
    'main.ts': """export {};
declare global {
    interface WeakRefConstructor { readonly field: string }
    interface FinalizationRegistryConstructor {}
}
const ok: string = globalThis.WeakRef.field;
const bad: number = globalThis.WeakRef.field;
const ref = new globalThis.WeakRef({});
new globalThis.FinalizationRegistry(() => {});
const read = WeakRef.prototype.deref;
new WeakRef(123);""",
}, ['--strict', '--target', 'esnext'], ['main.ts(7,7): TS2322', 'main.ts(11,13): TS2345'])

case('an imported constructor value preserves the global instance type', {
    'runtime.ts': """export const WeakRef: WeakRefConstructor = globalThis.WeakRef;
export const FinalizationRegistry: FinalizationRegistryConstructor = globalThis.FinalizationRegistry;
export const read = WeakRef.prototype.deref;""",
    'main.ts': """import { WeakRef, FinalizationRegistry } from "./runtime";
type Ref = WeakRef<() => void>;
const create = (): Ref => new WeakRef(() => 1);
const registry = new FinalizationRegistry<Ref>(r => r.deref());
const bad = new WeakRef(123);
const wrong: string = new WeakRef({}).deref();""",
}, ['--strict', '--target', 'esnext'], ['main.ts(5,25): TS2345', 'main.ts(6,7): TS2322'])

case('a value import leaves global types visible without inventing types for other values', {
    'runtime.ts': """export const Local = 1, Other = 42, Array = 'text';
declare global { interface Local { value: string } }""",
    'main.ts': """import { Local, Other, Array } from "./runtime";
const list: Array<string> = [1];
const local: Local = { value: 7 };
const value: 1 = Local;
type Bad = Other;""",
}, ['--strict'], ['main.ts(2,30): TS2322', 'main.ts(3,24): TS2322', 'main.ts(5,12): TS2749'])

case('an augmented interface resolves its base in the declaring module', {
    'runtime.d.ts': """export {};
type Fallback = typeof globalThis extends { onmessage: any } ? {} : AddEventListenerOptions;
interface AddEventListenerOptions { signal?: AbortSignal }
declare global { interface AddEventListenerOptions extends Fallback {} }""",
    'main.ts': """function subscribe(options?: AddEventListenerOptions | boolean) {
    if (typeof options === 'object' && options?.signal != null) {
        const { signal, ...rest } = options;
        const valid: AbortSignal = signal;
        const bad: never = options;
    }
}""",
}, ['--strict'], ['main.ts(5,15): TS2322'], roots=('runtime.d.ts', 'main.ts'))

case('a local import cannot take ownership of a merged global namespace', {
    'globals.d.ts': """declare module "task" {
    export function delay(name: string): Promise<number>;
}
declare module "runtime" {
    import * as tasks from "task";
    import { delay } from "task";
    global {
        function delay(value: number): number;
        namespace delay {
            import later = tasks.delay;
            export { later };
        }
    }
}""",
    'main.ts': """const value: number = delay(1);
const result: Promise<number> = delay.later("test");
const bad: string = delay.later("test");
const full: never = delay;""",
}, [*BUNDLER, '--strict', '--skipLibCheck'], ['main.ts(3,7): TS2322', 'main.ts(4,7): TS2322'],
     roots=('globals.d.ts', 'main.ts'), prints=["Type 'Promise<number>'", "Type 'typeof delay'"])

case('a reopened global interface resolves its base in the augmenting module', {
    'globals.d.ts': 'interface Shared {original:boolean}',
    'main.ts': 'export {}; interface Local {extra:string}\n'
               'declare global { interface Shared extends Local {} }\n'
               'declare const x:Shared; const ok:boolean=x.original;\n'
               'const bad:number=x.extra;',
}, BUNDLER, ['main.ts(4,7): TS2322'], roots=('globals.d.ts', 'main.ts'))
case('inherited library arguments use the scope of each global augmentation', {
    'globals.d.ts': 'interface Bag { readonly marker?: string }',
    'augment.d.ts': 'export {};\ntype LocalBag = Set<number>;\n'
                    'declare global { interface Bag extends LocalBag {} }',
    'main.ts': 'declare const bag: Bag;\nconst pass: Set<number> = bag;\nconst fail: Set<string> = bag;',
}, [*BUNDLER, '--strict', '--target', 'esnext'], ['main.ts(3,7): TS2322'],
     roots=('globals.d.ts', 'augment.d.ts', 'main.ts'), prints=["Type 'Bag' is not assignable to type 'Set<string>'"])
case('an ambient module can extend a global interface through an aliased import', {
    'globals.d.ts': 'interface Shared {original:boolean}\n'
                    'declare module "values" { export class RecordBase { extra: string } }\n'
                    'declare module "wrapper" { import {RecordBase as Local} from "values"; '
                    'global { interface Shared extends Local {} } }',
    'main.ts': 'declare const v:Shared;\nconst bad:number=v.extra;\nconst ok:boolean=v.original;',
}, BUNDLER, ['main.ts(2,7): TS2322'], roots=('globals.d.ts', 'main.ts'))
case('an augmentation cannot re-export an enclosing type', {
    'main.ts': 'type Y=string;export {};declare global {export {Y as Z};}',
}, BUNDLER, ['main.ts(1,41): TS2666'])
case('local exports may precede the declaration', {
    'main.ts': 'export {x}; const x = 1;',
}, BUNDLER)
case('nested destructuring exports local names', {
    'values.ts': 'export const { key: renamed, inner: [first,, third] } = {key: 1, inner: [2,3,4]};',
    'main.ts': "import {renamed, first, third} from './values'; void [renamed,first,third];",
}, BUNDLER)
case('renamed destructuring does not export the original property', {
    'values.ts': 'export const { key: renamed } = {key: 1};',
    'main.ts': "import {key} from './values';",
}, BUNDLER, ['main.ts(1,9): TS2305'])


# A `string` annotation on a `number` proves which declaration an import found: TS2322 means `number`.
USE = "import { value } from 'pkg';\nconst check: string = value;\n"
FOUND = 'main.ts(2,7): TS2322'
MISSING = 'main.ts(1,23): TS2307'

for name, exports, expected in [
    ('the first matching condition wins', {'types': './good.d.ts', 'import': './bad.d.ts'}, [FOUND]),
    ('conditions apply in the order written', {'import': './bad.d.ts', 'types': './good.d.ts'}, []),
    ('unknown conditions are skipped', {'deno': './bad.d.ts', 'default': './good.d.ts'}, [FOUND]),
    ('conditions nest', {'node': {'browser': './bad.d.ts', 'import': './good.d.ts'}}, [FOUND]),
    ('a nested miss falls through', {'node': {'browser': './bad.d.ts'}, 'default': './good.d.ts'}, [FOUND]),
    ('null ends the search', {'import': None, 'default': './good.d.ts'}, [MISSING]),
    ('an array uses its first usable target', ['not-relative', './good.d.ts'], [FOUND]),
    ('a target cannot leave the package', '../outside.d.ts', [MISSING]),
    ('types@ ranges match the version', {'types@>=99': './bad.d.ts', 'types@>=5': './good.d.ts', 'types': './bad.d.ts'}, [FOUND]),
]:
    case(name, {'package.json': '{"type":"module"}', 'main.ts': USE, 'node_modules/outside.d.ts': number(),
                'node_modules/pkg/package.json': package(exports={'.': exports}),
                'node_modules/pkg/good.d.ts': number(), 'node_modules/pkg/bad.d.ts': 'export declare const value: string;\n'}, NODE, expected)

SUBPATHS = {'./*': './any/*.d.ts', './deep/*': './deep/*.d.ts', './deep/secret/*': None, './exact': './exact.d.ts', './*.css': './styles/*.d.ts'}
case('subpath patterns prefer the longest prefix', {
    'package.json': '{"type":"module"}',
    'main.ts': "import { a } from 'pkg/a';\nimport { b } from 'pkg/deep/b';\nimport { c } from 'pkg/exact';\nimport { d } from 'pkg/deep/secret/d';\n"
               "import { e } from 'pkg/x/e.css';\nimport { f } from 'pkg/any/a.d.ts';\nconst all: string = a + b + c + e;\n",
    'node_modules/pkg/package.json': package(exports=SUBPATHS),
    'node_modules/pkg/any/a.d.ts': number('a'), 'node_modules/pkg/deep/b.d.ts': number('b'), 'node_modules/pkg/exact.d.ts': number('c'),
    'node_modules/pkg/deep/secret/d.d.ts': number('d'), 'node_modules/pkg/styles/x/e.d.ts': number('e'),
}, NODE, ['main.ts(4,19): TS2307', 'main.ts(6,19): TS2307', 'main.ts(7,7): TS2322'])

case('package imports resolve files, patterns and packages', {
    'package.json': json.dumps({'type': 'module', 'imports': {'#own': './lib/own.js', '#lib/*': './lib/*.js', '#dep': 'pkg', '#no': None}}),
    'lib/own.ts': 'export const own = 1;\n', 'lib/other.ts': 'export const other = 1;\n',
    'main.ts': "import { own } from '#own';\nimport { other } from '#lib/other';\nimport { value } from '#dep';\nimport { no } from '#no';\nconst all: string = own + other + value;\n",
    'node_modules/pkg/package.json': package(types='index.d.ts'), 'node_modules/pkg/index.d.ts': number(),
}, NODE, ['main.ts(4,20): TS2307', 'main.ts(5,7): TS2322'])

case('a package can import itself through exports', {
    'package.json': json.dumps({'name': 'self', 'type': 'module', 'exports': {'./lib': './lib.js'}}),
    'lib.ts': 'export const value = 1;\n', 'main.ts': "import { value } from 'self/lib';\nconst check: string = value;\nimport 'self/other';\n",
}, NODE, ['main.ts(2,7): TS2322', 'main.ts(3,8): TS2882'])

case('written extensions stand for sources and declarations', {
    'package.json': '{"type":"module"}', 'a.ts': 'export const a = 1;\n', 'b.mts': 'export const b = 1;\n', 'c.cts': 'export const c = 1;\n',
    'd.d.ts': number('d'), 'd.js': 'export const d = 1;\n',
    'main.ts': "import { a } from './a.js';\nimport { b } from './b.mjs';\nimport { c } from './c.cjs';\nimport { d } from './d.js';\nimport { e } from './a.mjs';\nconst all: string = a + b + c + d;\n",
}, NODE, ['main.ts(5,19): TS2307', 'main.ts(6,7): TS2322'])

for name, files, args, expected in [
    ('directories resolve without an ES module', {'dir/index.ts': 'export const value = 1;\n'}, BUNDLER, ['main.ts(2,7): TS2322']),
    ('directories read package.json', {'dir/package.json': '{"types":"./lib/entry.d.ts"}', 'dir/lib/entry.d.ts': number()}, BUNDLER, ['main.ts(2,7): TS2322']),
    ('ES modules do not look up directories', {'package.json': '{"type":"module"}', 'dir/index.ts': 'export const value = 1;\n'}, NODE, ['main.ts(1,23): TS2834']),
    ('ES modules need an extension', {'package.json': '{"type":"module"}', 'dir.ts': 'export const value = 1;\n'}, NODE, ['main.ts(1,23): TS2835']),
    ('CommonJS modules need no extension', {'dir.ts': 'export const value = 1;\n'}, NODE, ['main.ts(2,7): TS2322']),
    ('a file wins over a directory', {'dir.ts': 'export const value = 1;\n', 'dir/index.ts': "export const value = '';\n"}, BUNDLER, ['main.ts(2,7): TS2322']),
]:
    case(name, {'main.ts': USE.replace("'pkg'", "'./dir'"), **files}, args, expected)

for name, manifest, files, expected in [
    ('typings and main name declarations', {'typings': 'a.d.ts', 'main': 'b.js'}, {'a.d.ts': number()}, [FOUND]),
    ('main maps to a declaration', {'main': 'lib/b.js'}, {'lib/b.d.ts': number()}, [FOUND]),
    ('a bad main falls back to index', {'main': 'missing.js'}, {'index.d.ts': number()}, [FOUND]),
    ('typesVersions redirects the entry', {'types': 'index.d.ts', 'typesVersions': {'<4': {'*': ['old/*']}, '>=4': {'*': ['new/*']}}},
     {'index.d.ts': 'export declare const value: string;\n', 'new/index.d.ts': number(), 'old/index.d.ts': 'export {};\n'}, [FOUND]),
]:
    case(name, {'main.ts': USE, 'node_modules/pkg/package.json': package(**manifest),
                **{'node_modules/pkg/' + path: text for path, text in files.items()}}, BUNDLER, expected)

case('a malformed package.json is ignored', {'main.ts': USE, 'node_modules/pkg/package.json': '{ "types": ', 'node_modules/pkg/index.d.ts': number()}, BUNDLER, [FOUND])
case('@types supplies missing declarations', {
    'main.ts': USE + "import { scoped } from '@org/lib';\nconst other: string = scoped;\n", 'node_modules/pkg/index.js': '',
    'node_modules/@types/pkg/index.d.ts': number(), 'node_modules/@types/org__lib/index.d.ts': number('scoped'),
}, BUNDLER, [FOUND, 'main.ts(4,7): TS2322'])
case('the search climbs above the working directory', {'node_modules/pkg/index.d.ts': number(), 'a/b/main.ts': USE}, BUNDLER, [FOUND], cwd='a/b')

LINKED = {'store/pkg/package.json': package(types='index.d.ts'), 'store/pkg/index.d.ts': "import { Shape } from 'dep';\nexport declare const value: Shape;\n",
          'store/node_modules/dep/index.d.ts': 'export type Shape = number;\n'}
case('a linked package resolves its own dependencies', {**LINKED, 'app/main.ts': USE}, BUNDLER, [FOUND],
     links=[('app/node_modules/pkg', 'store/pkg')], cwd='app')
case('two links to one package share its types', {
    'store/pkg/index.d.ts': 'export declare class Box { private secret: number; }\nexport declare const box: Box;\n',
    'main.ts': "import { Box } from 'one';\nimport { box } from 'two';\nconst same: Box = box;\n",
}, BUNDLER, [], links=[('node_modules/one', 'store/pkg'), ('node_modules/two', 'store/pkg')])

# `.` and `..` name the root file in another way. A second copy would emit the same output twice (TS5056).
DOTS = {'index.ts': "import { sub } from './sub';\nexport const root = 1;\nexport const again = sub;\n",
        'peer.ts': "import { root } from '.';\nimport { root as slash } from './';\nimport { root as long } from './sub/../index';\nexport const sum: number = root + slash + long;\n",
        'sub/index.ts': "import { root } from '..';\nimport { root as slash } from '../';\nimport { again } from '../sub/..';\nexport const sub: number = root + slash;\nexport type A = typeof again;\n"}
for roots in [('./index.ts', 'peer.ts'), ('index.ts', './peer.ts', './sub/../sub/index.ts'), ('$PWD/index.ts', 'peer.ts')]:
    case(f'dots reach the root file: {" ".join(roots)}', DOTS, [*BUNDLER, '--outDir', 'out'], roots=roots,
         emits=['out/index.js', 'out/peer.js', 'out/sub/index.js'])

# These need options that only the wired CLI passes on, or diagnostics that only the loader knows.
case('customConditions select a target', {'main.ts': USE, 'node_modules/pkg/package.json': package(exports={'.': {'source': './good.d.ts', 'default': './bad.d.ts'}}),
     'node_modules/pkg/good.d.ts': number(), 'node_modules/pkg/bad.d.ts': 'export {};\n'}, [*BUNDLER, '--customConditions', 'source'], [FOUND])
case('moduleSuffixes choose a file', {'main.ts': USE.replace("'pkg'", "'./dir'"), 'dir.ios.ts': 'export const value = 1;\n', 'dir.ts': 'export {};\n'},
     [*BUNDLER, '--moduleSuffixes', '.ios,'], ['main.ts(2,7): TS2322'])
case('rootDirs merge directories', {'src/main.ts': USE.replace("'pkg'", "'./made'"), 'generated/made.ts': 'export const value = 1;\n'},
     [*BUNDLER, '--rootDirs', 'src,generated'], ['src/main.ts(2,7): TS2322'], roots=('src/main.ts',))
case('resolution-mode picks each target', {
    'main.ts': "import type { value } from 'pkg' with { 'resolution-mode': 'require' };\nimport type { value as other } from 'pkg' with { 'resolution-mode': 'import' };\n"
               'const a: typeof value = 1;\nconst b: typeof other = 1;\n',
    'node_modules/pkg/package.json': package(exports={'import': './esm.d.mts', 'require': './cjs.d.cts'}),
    'node_modules/pkg/esm.d.mts': 'export declare const value: string;\n', 'node_modules/pkg/cjs.d.cts': number(),
}, NODE, ['main.ts(4,7): TS2322'])
case('dynamic imports and import types report missing modules', {
    'main.ts': "declare module 'known';\ntype A = import('./gone').A;\nimport('./gone');\nimport('known');\nimport('./go' + 'ne');\n",
}, BUNDLER, ['main.ts(2,17): TS2307', 'main.ts(3,8): TS2307'])
case('a script is not a module', {'main.ts': "import { a } from './script';\nimport './script';\n", 'script.ts': 'const a = 1;\n'}, BUNDLER, ['main.ts(1,19): TS2306'])
case('patterns declare modules', {'main.ts': "import text from './a.txt';\n", 'types.d.ts': "declare module '*.txt' { const text: string; export default text; }\n"},
     BUNDLER, [], roots=('main.ts', 'types.d.ts'))
case('unresolved references are reported', {
    'main.ts': '/* /// <reference path="commented.ts" /> */\n/// <reference path="gone.ts" />\n/// <reference types="nothing" />\n/// <reference path="//server/share.ts" />\nexport {};\n',
}, BUNDLER, ['main.ts(2,22): TS6053', 'main.ts(3,23): TS2688', 'main.ts(4,22): TS5116'])


case('augmentations add callable exports before import checking', {
    'base.ts': 'export {};\n',
    'extra.ts': 'export {}; declare module "./base" { function added(n: number): void; }\n',
    'main.ts': 'import { added } from "./base"; added("oops");\n',
}, BUNDLER, ['main.ts(1,39): TS2345'], roots=('main.ts','extra.ts'))
# The consumer is deliberately listed before its provider. The import
# must see the provider's merged namespace and its inherited class members.
stream_types = """declare module 'feed' {
    import { Bus } from 'forward';
    class Feed extends Bus { output: string; }
    namespace Feed { export { Feed }; }
    export = Feed;
}"""
bus_types = """declare module 'events' {
    class Bus<T = string> { on(event: T): boolean; static ready(): number; }
    import self = require('forward');
    namespace Bus { export { self as Bus }; }
    export = Bus;
}
declare module 'forward' { import events = require('events'); export = events; }"""
feed_source = """import { Bus, Feed, ready } from 'feed';
declare const f: Feed;
const b: boolean = new Bus().on("ok");
const n: number = ready();
f.on(123);
f.missing;
const options: Partial<Feed> = { output: "ok", bad: true };"""
for layout, declarations in [
    ('same declaration file', {'types.d.ts': stream_types + '\n' + bus_types}),
    ('different declaration files', {'feed.d.ts': stream_types, 'events.d.ts': bus_types}),
]:
    case('ambient class bases resolve through export assignments in the ' + layout, {
        'main.ts': feed_source, **declarations,
    }, [*BUNDLER, '--skipLibCheck'], ['main.ts(5,6): TS2345', 'main.ts(6,3): TS2339', 'main.ts(7,48): TS2353'],
         roots=('main.ts', *declarations))

case('augmentation of a re-export preserves defaults and imports in the augmenting scope', {
    'base.d.ts': """import { Packet, Service } from './types';
declare function api(): void;
declare namespace api { export { Packet, Service }; }
export = api;""",
    'types.d.ts': """export interface Packet { raw: string }
export interface Service<T=number> { id: T; }""",
    'extra.d.ts': """export interface Extra { marker: number }""",
    'plugin.d.ts': """import { Service, Packet } from "./base";
import { Extra } from "./extra";
declare module "./base" {
  interface Packet { ws: boolean; }
  interface Service<T> { extra: Extra; }
}""",
    'main.ts': """import { Service, Packet } from './base';
declare const msg: Packet, app: Service;
const raw: string = msg.raw;
const ok: boolean = msg.ws;
const port: number = app.id;
const extra: number = app.extra.marker;
const wrong: string = app.extra.marker;
const bad: number = msg.raw;""",
}, ['--module', 'preserve', '--skipLibCheck'], ['main.ts(7,7): TS2322', 'main.ts(8,7): TS2322'],
     roots=('main.ts', 'plugin.d.ts'))

case('an export assignment reopens its merged namespace', {
    'base.ts': 'class Base {} namespace Base { export const original = 1; } export = Base;',
    'main.ts': """import Base = require('./base');
declare module './base' { interface T { n: number } let added: string; }
Base.added = 'ok';
let item: Base.T = {n: 1};
const invalid: number = Base.added;
const valid: number = Base.original;""",
}, ['--module', 'commonjs'], ['main.ts(5,7): TS2322'])
for root in ('main.ts', 'core.ts'):
    case(f'factory bases contextually type callbacks across a cycle from {root}', {
        'lib.ts': 'export declare function service<T>(): {new(): {}; of(value:T):T};',
        'main.ts': 'import * as C from "./lib"; import { make } from "./core";\n'
                   'export class Service extends C.service<{run:(cwd:string)=>string}>(){}\n'
                   'export const live = make();',
        'core.ts': 'import * as S from "./main"; export function make(){return S.Service.of({run:cwd=>cwd.missing})}',
    }, BUNDLER + ['--strict'], ['core.ts(1,87): TS2339'], roots=(root,), prints=["Property 'missing' does not exist on type 'string'"])


case('factory imports after a cyclic dependency still provide a base', {
    'lib.ts': 'export declare function service<T>(): {new(): {}; of(value:T):T};',
    'main.ts': 'import { make } from "./core"; import { service } from "./lib";\n'
               'export class Service extends service<{run:(cwd:string)=>string}>(){}\n'
               'export const live = make();',
    'core.ts': 'import { Service } from "./main"; export function make(){return Service.of({run:cwd=>cwd.length})}',
}, BUNDLER + ['--strict'], ['core.ts(1,86): TS2322'])


case('an unresolved base and dynamic import retain their respective types', {
    'main.ts': '''import Base from "missing";
class Child extends Base { f(){super.missing();this.missing();} }
import("missing").value;''',
}, BUNDLER + ['--target', 'esnext'], [
    'main.ts(1,18): TS2307', 'main.ts(2,53): TS2339', 'main.ts(3,8): TS2307', 'main.ts(3,19): TS2339',
], prints=["Property 'missing' does not exist on type 'Child'", "Property 'value' does not exist on type 'Promise<any>'"])


case('type-only cycles initialize exported values before their consumers', {
    'a.ts': '''import type {T} from "./b";
export const obj = {get:(v:T)=>v};''',
    'b.ts': '''import {obj} from "./a";
export type T=number;
export const result=obj.missing;''',
}, BUNDLER, ['b.ts(3,25): TS2339'], roots=('a.ts', 'b.ts'))
case('unique symbol keys use the declaring module after a re-export', {
    'keys.ts': 'export const key: unique symbol=Symbol();',
    'barrel.ts': 'export {key} from "./keys";',
    'main.ts': '''import {key as alias} from "./barrel";
declare const o:{};
o[alias];''',
}, BUNDLER, ['main.ts(3,1): TS7053'], prints=['''Property '["./keys".key]' does not exist'''])
case('renamed imports and exported values have conflicting visibility', {
    'a.ts': 'export const a=1;',
    'main.ts': '''import {a as X} from "./a";
export const X=1;''',
}, BUNDLER, ['main.ts(1,9): TS2440', 'main.ts(1,14): TS2395', 'main.ts(2,14): TS2395'])
case('an imported class needs a merged namespace to qualify a type', {
    'db.ts': 'export default class db {} export class Linked {} export namespace Linked { export interface Data {a:string} }',
    'main.ts': """import Db, {Linked} from "./db";
declare let bad: Db.Data;
function f(Db: Db.Data):void {}
declare let good: Linked.Data;""",
}, BUNDLER, ['main.ts(2,18): TS2702', 'main.ts(3,16): TS2702'])
case('a JSDoc parameter cannot qualify a type through a class', {
    'main.js': '''class A {}
/** @param {A.Inner} a */
function f(a){}''',
}, ['--target', 'esnext', '--allowJs', '--checkJs'], ['main.js(2,13): TS2702'], roots=('main.js',))
case('a plain exported function has no namespace', {
    'base.ts': 'function f() {} export = f;',
    'main.ts': """import f = require('./base');
declare module './base' { interface T {} }
let item: f.T;""",
}, ['--module', 'commonjs'], ['main.ts(2,16): TS2671', 'main.ts(3,11): TS2503'])
case('namespace re-exports do not bind the public name locally', {
    'values.ts': 'export const id = 1;',
    'barrel.ts': 'export * as values from "./values";\nvalues.id;',
    'main.ts': 'import { values } from "./barrel"; const x: number = values.id;',
}, BUNDLER, ['barrel.ts(2,1): TS2304'])
case('local names and namespace re-exports are independent', {
    'values.ts': 'export const id = 1;',
    'barrel.ts': 'const values = "text"; export * as values from "./values"; const s: string = values;',
    'main.ts': 'import { values } from "./barrel"; const x: number = values.id;',
}, BUNDLER)
case('namespace re-exports preserve renamed types and hide private names', {
    'values.ts': 'interface Internal { id: number } export type { Internal as Public }; export const id = 1;',
    'barrel.ts': 'export * as values from "./values";',
    'main.ts': """import {values} from './barrel';
const a: values.Public = {id: 'bad'};
const b: string = values.id;
type C = values.Internal;""",
}, BUNDLER, ['main.ts(2,27): TS2322', 'main.ts(3,7): TS2322', 'main.ts(4,17): TS2694'])
case('node esm default import wraps a commonjs default export', {
    'c.cts': 'export default {n: 1};',
    'main.mts': """import c from './c.cjs';
const a: number = c.default.n;
const b: string = c.default.n;""",
}, NODE, ['main.mts(3,7): TS2322'], roots=('main.mts',))
case('unresolved augmentation', {'main.ts': 'export {}; declare module "missing" { interface X {} }\n'}, BUNDLER, ['main.ts(1,27): TS2664'])


umd = {
    'foo.d.ts': 'export as namespace Foo; export interface Item {n:number} export function fn(): number;',
    'main.ts': 'export {}; let item: Foo.Item; const n: number = Foo.fn();',
}
case('UMD references in modules allow types but reject values', umd, BUNDLER,
     ['main.ts(1,50): TS2686'], roots=('main.ts', 'foo.d.ts'))
case('UMD value access enabled for a module', umd, [*BUNDLER, '--allowUmdGlobalAccess'],
     roots=('main.ts', 'foo.d.ts'))
case('UMD class export assignment supplies type and constructor', {
    'foo.d.ts': 'declare class C {n:number} export = C; export as namespace Foo;',
    'main.ts': 'let x: Foo = new Foo(); const s: string = x.n;',
}, ['--module', 'commonjs'], ['main.ts(1,31): TS2322'], roots=('main.ts', 'foo.d.ts'))
case('circular export assignment aliases', {
    'main.ts': 'import self = require("./b"); export = self;',
    'b.ts': 'import self = require("./main"); export = self;',
}, ['--module', 'commonjs'], ['main.ts(1,1): TS2303', 'main.ts(1,31): TS2303', 'b.ts(1,1): TS2303', 'b.ts(1,34): TS2303'])


case('an inferred computed key needs a value name in the declaration', {
    'type.ts': 'export namespace Foo {export const sym = Symbol();} export type T = { x?: { [Foo.sym]: 0 } };',
    'main.ts': 'import { type T } from "./type";\nexport const foo = { ...({} as T) };',
}, [*BUNDLER, '--declaration'], ['main.ts(2,14): TS4023'])
case('enum keys can be written as literals without an import', {
    'type.ts': 'export enum Key { A="a" } export type T = { x?: { [Key.A]: 0 } };',
    'main.ts': 'import { type T } from "./type";\nexport const foo = { ...({} as T) };',
}, [*BUNDLER, '--declaration'])
case('empty attribute declarations merge without exposing default export locals', {
    'lib.d.ts': 'declare module "*.foo" { const v:number; export default v; export const a:1; }\n'
                'declare module "*.foo" with {} { const hidden:1; export const b:2; }',
    'main.ts': 'import x, * as ns from "x.foo" with {};\n'
               'const a:1=ns.a;\nconst b:2=ns.b;\nconst c:string=x;\nns.v;\nns.hidden;\n'
               'import {v} from "x.foo";',
}, ['--module', 'preserve'], ['main.ts(4,7): TS2322', 'main.ts(5,4): TS2339', 'main.ts(7,9): TS2614'],
     roots=('lib.d.ts', 'main.ts'), prints=['typeof import("*.foo")', 'Did you mean to use \'import v from "*.foo"\' instead?'])


case('ambient namespace imports see the types used in later overloads', {
    'defs.d.ts': """
declare module "early" { import * as S from "node:second"; export const early: typeof S; }
declare module "first" { export interface Opt {mode?: string} export class Entry { name: string } }
declare module "node:first" { export * from "first" }
declare module "second" {
    import {Opt, Entry} from "node:first";
    export function f(x: Opt & {entries?: false}): string[];
    export function f(x: Opt & {entries: true}): Entry[];
}
declare module "node:second" { export * from "second" }
""",
    'main.ts': 'import * as S from "node:second";\n'
               'const name: string = S.f({entries:true})[0].name;\n'
               'const wrong: number = S.f({entries:true})[0].name;\n',
}, BUNDLER + ['--skipLibCheck'], ['main.ts(3,7): TS2322'], roots=('defs.d.ts', 'main.ts'))

case('ambient signatures wait for re-exported namespace types', {
    'defs.d.ts': """
declare module "early" { import * as S from "node:second"; export const early: typeof S; }
declare module "first" { class Base {} namespace Base { export interface Opt {mode?: string} } export = Base; }
declare module "node:first" { import base = require("first"); export = base; }
declare module "second" {
    import {Opt} from "node:first";
    export function f(x: Opt & {entries?: false}): string[];
    export function f(x: Opt & {entries: true}): number[];
}
declare module "node:second" { export * from "second" }
""",
    'main.ts': 'import * as S from "node:second";\n'
               'const correct: number = S.f({entries:true})[0];\n'
               'const wrong: string = S.f({entries:true})[0];\n',
}, BUNDLER + ['--skipLibCheck'], ['main.ts(3,7): TS2322'], roots=('defs.d.ts', 'main.ts'))

case('a self namespace export resolves signatures after later imports', {
    'lib.d.ts': 'export * as Lib from "./lib.js"; export interface Box<T> {value:T}',
    'client.d.ts': 'export * as Client from "./client.js"; import {Lib} from "./lib.js"; export declare const make:()=>Lib.Box<string>;',
    'main.ts': 'import { Client,make } from "./client.js";\n'
               'const a:number=Client.make().value;\n'
               'const b:number=make().value;\n',
}, BUNDLER + ['--skipLibCheck'], ['main.ts(2,7): TS2322', 'main.ts(3,7): TS2322'])

case('inline import types follow type stars and keep local arguments', {
    'base.d.ts': 'export interface Box<T> {value:T}',
    'lib.d.ts': 'export type * from "./base.js";',
    'main.ts': 'interface Local {id: string}\n'
               'declare const x: import("./lib.js").Box<Local>;\n'
               'const wrong:number=x.value.id;\n',
}, BUNDLER + ['--skipLibCheck'], ['main.ts(3,7): TS2322'])

case('bare import types require an exported type meaning', {
    'values.ts': 'export const x = 1;',
    'factory.ts': 'function f() {} export = f;',
    'instance.ts': 'class A {} export = A;',
    'main.ts': 'type V = import("./values");\n'
               'type F = import("./factory");\n'
               'type A = import("./instance");\n'
               'type M = typeof import("./values");\n',
}, ['--target', 'es2015', '--module', 'commonjs'], ['main.ts(1,10): TS1340', 'main.ts(2,10): TS1340'])

case('an assigned value resolves its annotation after namespace merging', {
    'lib.d.ts': 'export = errors; declare const errors: errors.Named; '
                'declare namespace errors { type Named = { [K in "NotFound"]: number } }',
    'main.ts': 'import errors = require("./lib");\n'
               'import { NotFound } from "./lib";\n'
               'const a:string=NotFound;\n'
               'const b:string=errors.NotFound;\n',
}, ['--target', 'es2015', '--module', 'commonjs'], ['main.ts(3,7): TS2322', 'main.ts(4,7): TS2322'])

case('named imports from an assigned namespace retain both meanings', {
    'lib.d.ts': 'export = Api; declare namespace Api { export type Pair<T>={a:T,b:T}; '
                'export interface Config { key:string } export const id:number; }',
    'main.ts': 'import {Pair, Config as Options, id} from "./lib";\n'
               'const a:Pair<number>={a:1,b:"wrong"};\n'
               'const b:Options={key:1};\n'
               'const c:string=id;\n',
}, ['--target', 'es2015', '--module', 'commonjs'], ['main.ts(2,27): TS2322', 'main.ts(3,18): TS2322', 'main.ts(4,7): TS2322'])

case('calls through a cycle see generic members of an assigned namespace', {
    'lib.d.ts': 'export = Store; declare namespace Store { interface Ref<T> { value: T } '
                'function box<T>(value: T): Ref<T>; function read<T>(ref: Ref<T>): T; }',
    'main.ts': 'import Store, {read} from "./lib"; import {child} from "./child";\n'
               'const ref = Store.box<{n: number}>({n: 1});\n'
               'export const useInfo = () => read(ref); export const render = () => child();',
    'child.ts': 'import {useInfo} from "./main";\nexport function child() {\n'
                '    const data = useInfo();\n    const wrong: string = data.n;\n    return data.n;\n}',
}, ['--strict', '--module', 'preserve'], ['child.ts(4,11): TS2322'])

case('a cycle reads an assigned namespace even when its import follows the cycle', {
    'lib.d.ts': 'export = Api; declare namespace Api { function make<T>(input: T): {value: T}; '
                'function read<T>(input: {value: T}): T; }',
    'main.ts': 'import {child} from "./child"; import * as Api from "./lib"; import {read as get} from "./lib";\n'
               'const ref = Api.make<number>(1);\n'
               'export const useValue = () => get(ref); export const render = () => child();',
    'child.ts': 'import {useValue} from "./main";\nexport function child() {\n'
                '    const wrong: string = useValue();\n    return useValue();\n}',
}, ['--strict', '--module', 'preserve'], ['child.ts(3,11): TS2322'])

case('overload checks do not freeze a local type alias referring to an unlinked import', {
    'main.ts': """import type { Item } from './lib';
type Choice = keyof Item | (keyof Item)[] | ((item: Item) => unknown);
const bad: Choice = 'missing';
function use<K extends keyof Item>(prop: K): Item[K];
function use<T>(read: (item: Item) => T): T;
function use(selector: Choice): unknown {
    return selector;
}
const wrong: Choice = 1;
const ok: Choice = 'name';
const get: Choice = it => it.absent;""",
    'lib.ts': """export interface Item { name: string; value: number; }""",
}, ['--strict', '--module', 'preserve'], ['main.ts(3,7): TS2322', 'main.ts(9,7): TS2322', 'main.ts(11,30): TS2339'])

case('a cycle reads enum values from an exported namespace before its body', {
    'main.ts': '''import { test } from "./worker";
export interface API { state: API.State }
export namespace API {
    export const enum Kind { Waiting = "waiting", Done = "done" }
    export interface Waiting {type: Kind.Waiting; cancel(): void}
    export interface Done { type: Kind.Done; value: string }
    export type State = Waiting | Done;
}
export function run(state: API.State) { test(state); }''',
    'worker.ts': '''import { API } from "./main";
export function test(state: API.State) {
  if (state.type !== API.Kind.Done) return;
  const n: number = state.value;
  state.cancel();
  const bad: number = API.Kind.Done;
}''',
}, ['--strict', '--module', 'preserve'], ['worker.ts(4,9): TS2322', 'worker.ts(5,9): TS2339', 'worker.ts(6,9): TS2322'])

case('inline namespace and value queries visit the referenced module first', {
    'lib.ts': 'export namespace N { export interface I {x:number}; export const name="a" } export const x=1;',
    'main.ts': 'const a:import("./lib").N.I={x:"x"};\n'
               'const b:typeof import("./lib").x=2;\n'
               'const c:typeof import("./lib").N.name=42;\n'
               'type D=import("./lib").N.Q;\n',
}, BUNDLER, ['main.ts(1,30): TS2322', 'main.ts(2,7): TS2322', 'main.ts(3,7): TS2322', 'main.ts(4,26): TS2694'])

case('bare inline namespace queries supply destructured exports', {
    'sdk.ts': 'export class Agent { static create(){ return new Agent() } id=1 }',
    'wrapper.ts': 'declare function load():any; export const {Agent}=load() as typeof import("./sdk");',
    'main.ts': 'import {Agent} from "./wrapper";\nconst x:string=Agent.create().id;\n',
}, BUNDLER, ['main.ts(2,7): TS2322'])

case('type-only namespaces do not contribute properties to module values', {
    'lib.ts': 'export namespace Types { export interface I {} } export const x=1;',
    'main.ts': 'const shim:typeof import("./lib")={x:1};',
}, BUNDLER, [])

case('an ambient export assignment must name a declaration', {
    'main.ts': 'declare module "M" { export = A; }',
}, BUNDLER, ['main.ts(1,31): TS2304'])


# Qualified export assignments can refer to a namespace declared in
# another script, in either root order, or later in the same file.
host_namespace = '''declare namespace Host {
  const hidden: string;
  interface Context { name: string }
  namespace Native {
    interface Event { type: 'load' }
    const ctx: Context;
    function open(id: number): Event;
    namespace IO {
      const flags: number;
      function write(s:string): boolean;
    }
  }
}
'''
host_modules = '''declare module 'host' { export = Host.Native; }
declare module 'host/io' { export = Host.Native.IO; }
'''
host_usage = '''import host, {ctx, open, Event} from 'host';
import * as other from 'host';
import io = require('host/io');
import { flags, write } from 'host/io';
const ev:Event=host.open(1);
const also:host.Event=other.open(1);
const name:string=ctx.name;
const text:string=host.ctx.name;
const id:number=io.flags;
const b:boolean=write('ok');
host.open('bad');
open('bad');
host.hidden;
other.ctx.missing;
const wrong:number=ctx.name;
const bad:string=flags;
io.write(2);
'''
for description, scripts in [
    ('namespace first', {'lib.d.ts': host_namespace + host_modules}),
    ('module first', {'lib.d.ts': host_modules + host_namespace}),
    ('separate module first', {'decl.d.ts': host_modules, 'global.d.ts': host_namespace}),
    ('separate namespace first', {'global.d.ts': host_namespace, 'decl.d.ts': host_modules}),
]:
    case(f'qualified ambient export with {description}', {'main.ts': host_usage, **scripts},
         ['--module', 'preserve', '--moduleResolution', 'bundler'], [
             'main.ts(11,11): TS2345', 'main.ts(12,6): TS2345', 'main.ts(13,6): TS2339',
             'main.ts(14,11): TS2339', 'main.ts(15,7): TS2322', 'main.ts(16,7): TS2322',
             'main.ts(17,10): TS2345',
         ], roots=('main.ts', *scripts), prints=["type 'typeof Native'", "type 'Context'"])

case('a qualified ambient assignment checks its value and exposes its type', {
    'lib.d.ts': host_namespace + '''declare module 'bad' { export = Host.Nope; }
declare module 'missing' { export = None.A; }
declare module 'lost' { export = Host.Native.Blank; }
declare module 'extra' { export = Host.Native.IO.write; }
declare module 'alias' { export = Host.Native.Event; }
''',
    'main.ts': '''import write = require('extra');
import E = require('alias');
const result:number=write('ok');
const ev:E={type:'fail'};
''',
}, ['--module', 'preserve', '--moduleResolution', 'bundler'], [
    'lib.d.ts(14,38): TS2339', 'lib.d.ts(15,37): TS2304', 'lib.d.ts(16,46): TS2339',
    'lib.d.ts(18,47): TS2339', 'main.ts(3,7): TS2322', 'main.ts(4,13): TS2322',
], roots=('lib.d.ts', 'main.ts'), prints=["Property 'Event'", "Property 'Blank'"])


for order in [('main.ts', 'lib.d.ts'), ('lib.d.ts', 'main.ts')]:
    case(f'inline queries use ambient types and values with {order[0]} first', {
        'lib.d.ts': 'declare module "lib" { export interface Box<T> {value:T} export const create:<T>(v:T)=>Box<T> }',
        'main.ts': 'declare const factory:typeof import("lib").create;\n'
                   'declare const box:import("lib").Box<number>;\n'
                   'const a:string=box.value;\nconst b:number=factory("hi").value;',
    }, [*BUNDLER, '--skipLibCheck'], ['main.ts(3,7): TS2322', 'main.ts(4,7): TS2322'], roots=order)

    case(f'ambient callable namespace is complete with {order[0]} first', {
        'main.ts': 'import check from "check"; check.ok("yes"); check.ok(1); check.hidden;',
        'lib.d.ts': 'declare module "check" { function check(x: unknown): void; const hidden: unique symbol; namespace check { function ok(x: string): void; } export = check; }',
    }, [*BUNDLER, '--skipLibCheck'], ['main.ts(1,54): TS2345', 'main.ts(1,64): TS2339'], roots=order)


case('Node namespace default wraps the whole CommonJS module', {
    'a.cts': 'export const a: number = 1; export default "text";',
    'main.mts': 'import d from "./a.cjs"; import * as ns from "./a.cjs"; const x:number=ns.default.a; const y:string=ns.default.default; const z:number=d.a;',
}, NODE, roots=('main.mts',))


case('attribute requirements separate exports and reject unmatched imports', {
    'types.d.ts': 'declare module "*.asset" with { type: "css" } {export const css:"css"}\n'
                  'declare module "*.asset" with { type: "text" } {export const text:"text"}',
    'main.ts': 'import * as css from "./style.asset" with {type:"css"};\n'
               'import * as text from "./style.asset" with {type:"text"};\n'
               'import * as other from "./style.asset" with {type:"json"};\n'
               'const a:"css"=css.css; const b:"text"=text.text;\n'
               'css.text; text.css;',
}, ['--module', 'preserve'], ['main.ts(3,24): TS2307', 'main.ts(5,5): TS2339', 'main.ts(5,16): TS2339'],
     roots=('types.d.ts', 'main.ts'), prints=['typeof import("*.asset", { with: { type: "css" } })'])


case('an ambient export conflicts with a variable in a second declaration', {
    'a.d.ts': 'declare module "base" { export const foo:number }\n'
              'declare module "m" { import {foo} from "base"; export {foo as x}; }',
    'b.d.ts': 'declare module "m" { export const x:number; }',
}, BUNDLER, ['a.d.ts(2,63): TS2451', 'b.d.ts(1,35): TS2451'], roots=('a.d.ts', 'b.d.ts'))

for declaration, expected in [
    ('const A:number; type B=string;', []),
    ('type A=number; const B:string;', ['aug.d.ts(2,33): TS2300', 'aug.d.ts(2,49): TS2451',
                                       'index.d.ts(1,14): TS2300', 'index.d.ts(1,16): TS2451']),
]:
    case(f'augmentation checks re-export declaration spaces for {declaration}', {
        'base.d.ts': 'export interface A { a: string } export const B: number;',
        'index.d.ts': 'export type {A,B} from "./base";',
        'aug.d.ts': 'import "./index";\ndeclare module "./index" { ' + declaration + ' }',
    }, BUNDLER, expected, roots=('aug.d.ts',))

case('an invalid attribute delays module errors until a binding is used', {
    'main.ts': 'import x from "x" with { a: 0 };\nimport y from "y" with { a: 0 }; y;',
}, ['--target', 'esnext', '--module', 'esnext'],
     ['main.ts(1,19): TS2322', 'main.ts(1,29): TS2858', 'main.ts(2,15): TS2307',
      'main.ts(2,19): TS2322', 'main.ts(2,29): TS2858'])

case('a default binding named require is a normal ES import', {
    'base.ts': 'export default function require(value: string) {}',
    'main.ts': 'import require from "./base"; require("ok");',
}, BUNDLER)

for module in ['commonjs', 'esnext']:
    case(f'isolated decorator metadata imports in {module}', {
        'base.ts': 'export interface I {} export class C {}',
        'main.ts': """import {I,C} from './base';
import type {I as IT} from './base';
import * as ns from './base';
declare const dec:any;
@dec class Test {
 constructor(x:I) {}
 @dec method(x:I, y:C, z:IT): I {return x}
 @dec prop!:I;
 @dec rest(...values:I[]) {}
 @dec qualified!:ns.I;
 @dec mixed!:I|string;
 plain!:I;
}""",
    }, ['--module', module, '--target', 'esnext', '--experimentalDecorators',
        '--emitDecoratorMetadata', '--isolatedModules'],
        [] if module == 'commonjs' else [f'main.ts({loc}): TS1272' for loc in
                                       ('6,16', '7,16', '7,31', '8,13', '9,22')])

case('type-only exports retain their declaration spaces in an import conflict', {
    'values.ts': 'function A(){} interface B{} export type {A,B};',
    'main.ts': 'import {A,B} from "./values"; namespace A{export const x=1;} namespace B{export const x=2;}',
}, BUNDLER, ['main.ts(1,9): TS2440'])
case('erased namespaces preserve merged imports across re-exports', {
    'base.ts': 'const A = {}; export type {A}; export const enum E {X}',
    'barrel.ts': 'import {A,E} from "./base"; namespace A{} namespace E{export type T=number} export {A,E};',
    'main.ts': 'import {A,E} from "./barrel";\nA; E.X;',
}, BUNDLER, ['barrel.ts(1,11): TS2440', 'main.ts(2,1): TS1362'], roots=('main.ts',))
case('named exports from shorthand modules propagate through barrels', {
    'decls.d.ts': 'declare module "legacy";',
    'adapter.ts': 'export {run as execute} from "legacy";',
    'barrel.ts': 'export * from "./adapter";',
    'main.ts': 'import {execute} from "./barrel"; execute(1);',
}, BUNDLER, roots=('decls.d.ts', 'main.ts'))
case('ambient namespace imports expose both values and types', {
    'lib.d.ts': 'declare module "sample" { export const id: number; export type Key = string; }',
    'main.ts': 'import * as ns from "sample"; const x:string=ns.id; ns.extra; const y:ns.Key = false;',
}, BUNDLER, ['main.ts(1,37): TS2322', 'main.ts(1,56): TS2339', 'main.ts(1,69): TS2322'], roots=('main.ts', 'lib.d.ts'))


case('require aliases preserve ambient class identity and constructor values', {
    'lib.d.ts': 'declare module "left" {class Foo {private n: number; id: number}}\n'
                'declare module "right" {class Foo {private n: number; id: string}}',
    'main.ts': 'import l = require("left");\nimport r = require("right");\n'
               'var x:l.Foo;\nvar x:r.Foo;\ndeclare const y:r.Foo;\n'
               'const a:never=y.id;\nconst b:never=r.Foo;',
}, NODE, ['main.ts(4,5): TS2403', 'main.ts(6,7): TS2322', 'main.ts(7,7): TS2322'],
     roots=('lib.d.ts', 'main.ts'), prints=["Type 'string'", "Type 'typeof Foo'"])


case('namespace imports are values and qualifiers, not standalone types', {
    'a.ts': 'export interface Item {} export const x = 1;',
    'main.ts': 'import * as A from "./a";\nimport B = require("./a");\n'
               'let a: A; let b: B;\nlet value: typeof A = B; let item: A.Item = {};',
}, ['--target', 'es2015', '--module', 'commonjs'], [
    'main.ts(3,8): TS2709', 'main.ts(3,18): TS2709',
])

case('invalid surrogate escapes do not create punctuation imports', {
    'a.ts': 'export const a=1;',
    'main.ts': r'import {a as \uD800\uDEA7} from "./a";',
}, [*BUNDLER, '--noWrite'], ['main.ts(1,14): TS1127', 'main.ts(1,15): TS2305',
                           'main.ts(1,20): TS1127', 'main.ts(1,21): TS2305'], status=1)
case('an invalid phased import leaves following identifier references intact', {
    'a.ts': 'export const x = 1;',
    'main.ts': 'import defer type * as ns1 from "./a";',
}, ['--module', 'esnext', '--noWrite'], [
    'main.ts(1,19): TS1005', 'main.ts(1,19): TS1141', 'main.ts(1,24): TS1005',
    'main.ts(1,24): TS2304', 'main.ts(1,28): TS1434', 'main.ts(1,28): TS2304',
], status=1)

DUAL = {
    'node_modules/pkg/package.json': package(exports={'import': './import.js', 'require': './require.js'}),
    'node_modules/pkg/import.d.ts': 'export interface I {}',
    'node_modules/pkg/require.d.ts': 'export interface R {}',
}

case('an import type without its attribute keyword ends where the parser gives up', {
    **DUAL, 'main.ts': 'export type T =\n  & import("pkg", {"resolution-mode": "require"}).R\n'
                       '  & import("pkg", {"resolution-mode": "import"}).I;',
}, [*NODE, '--strict', 'false', '--noWrite'], [
    'main.ts(2,5): TS1340', 'main.ts(2,20): TS1005', 'main.ts(2,37): TS1005', 'main.ts(2,48): TS1128',
    'main.ts(2,49): TS1128', 'main.ts(2,50): TS1128', 'main.ts(2,51): TS2304', 'main.ts(3,20): TS2353', 'main.ts(3,50): TS2339',
], prints=["does not exist in type 'ImportCallOptions'", 'on type \'Promise<{ default: typeof import("'], status=1)

case('a name in place of import attributes continues the variable list', {
    **DUAL, 'main.ts': 'Late;\nexport const a = (null as any as import("pkg", Late).R);',
}, [*NODE, '--strict', 'false', '--noWrite'], [
    'main.ts(1,1): TS2448', 'main.ts(2,34): TS1340', 'main.ts(2,48): TS1005', 'main.ts(2,52): TS1005',
    'main.ts(2,53): TS1134', 'main.ts(2,55): TS1005',
], status=1)

case('a dynamic import promises the namespace of its module', {
    'a.ts': 'export const x = 1; export interface I {}', 'b.ts': 'export default "b";',
    'main.ts': 'export async function f() {\n  const a = await import("./a.js"); const s: string = a.x;\n'
               '  a.y; a.default;\n  const n: number = (await import("./b.js")).default;\n  import("./a.js").x;\n}',
}, BUNDLER, [
    'main.ts(2,43): TS2322', 'main.ts(3,5): TS2339', 'main.ts(3,10): TS2339', 'main.ts(4,9): TS2322', 'main.ts(5,20): TS2339',
], prints=["on type 'typeof import("])

case('a dynamic import of a CommonJS module has a default in Node.js', {
    'package.json': '{"type": "module"}', 'a.cts': 'export const x = 1;', 'b.mts': 'export const x = 1;', 'c.cts': 'class C { y = 1 } export = C;',
    'main.ts': 'const a = await import("./a.cjs"); a.x; a.default.x; a.default.z;\n'
               'const b = await import("./b.mjs"); b.x; b.default;\nconst c = await import("./c.cjs"); new c.default().y;',
}, NODE, ['main.ts(1,64): TS2339', 'main.ts(2,43): TS2339'])

case('dynamic imports in a cycle do not change how its files are checked', {
    'a.ts': 'export const lazy = () => import("./b.js"); export const one = 1;',
    'b.ts': 'import { one } from "./a.js"; export const two: string = one;',
}, BUNDLER, ['b.ts(1,44): TS2322'], roots=('a.ts', 'b.ts'))

case('namespace writes distinguish imports, local aliases and exported constants', {
    'a.ts': 'export var x = 1; export const y = 2;',
    'main.ts': 'import * as a from "./a"; import b = require("./a"); const c = a;\n'
               'a.x = 1; b.x = 1; c.x = 1;\n'
               'a.y = 2; b.y = 2; c.y = 2;\n'
               'a["x"] = 1; b["x"] = 1; c["x"] = 1;',
}, ['--target', 'es2015', '--module', 'commonjs'], [
    'main.ts(2,3): TS2540', 'main.ts(3,3): TS2540', 'main.ts(3,12): TS2540',
    'main.ts(3,21): TS2540', 'main.ts(4,3): TS2540',
])

case('namespace wraps an assigned function but require preserves callability', {
    'foo.d.ts': 'declare function foo(): void; declare namespace foo {} export = foo;',
    'main.ts': 'import * as ns from "./foo";\nimport fn = require("./foo");\n'
               'fn(); ns.default();\nns();\nns.default = () => {};',
}, NODE, ['main.ts(4,1): TS2349', 'main.ts(5,4): TS2540'],
     prints=["Type '{ default: () => void; }' has no call signatures."])


case('an augmented method resolves imports in the declaring file', {
    'a.ts': 'export class A {}',
    'b.ts': 'export class B { n!: number }',
    'main.ts': 'import {A} from "./a";\nimport {B} from "./b";\n'
               'declare module "./a" { interface A { foo(): B; } }\n'
               'A.prototype.foo = function () { return undefined; }\n'
               'const s: string = new A().foo().n;',
}, ['--module', 'preserve', '--strict'], ['main.ts(4,1): TS2322', 'main.ts(5,7): TS2322'],
     prints=["Type 'undefined' is not assignable to type 'B'.", "Type 'number' is not assignable to type 'string'."])


case('an augmentation of one wildcard module leaves other matches unchanged', {
    'lib.d.ts': 'declare module "*.foo" { let everywhere:string; }',
    'main.ts': 'import {everywhere, onlyInA} from "a.foo";\n'
               'declare module "a.foo" { let onlyInA:number; }\n'
               'const a:never=everywhere;\nconst b:never=onlyInA;',
    'other.ts': 'import {everywhere, onlyInA} from "b.foo";\nconst a:never=everywhere;',
}, ['--module', 'commonjs'], ['main.ts(3,7): TS2322', 'main.ts(4,7): TS2322',
    'other.ts(1,21): TS2305', 'other.ts(2,7): TS2322'], roots=('lib.d.ts', 'main.ts', 'other.ts'),
    prints=["Type 'string'", "Type 'number'", '''Module '"*.foo"' has no exported member'''])


case('cyclic ambient star exports carry both values and types', {
    'lib.d.ts': 'declare module "a" {export * from "b";} declare module "b" { export * from "a"; export const id: number; export type Key = string; }',
    'main.ts': 'import * as ns from "a"; const x:number=ns.id; const y:ns.Key = "ok"; ns.extra;',
}, [*BUNDLER, '--skipLibCheck'], ['main.ts(1,74): TS2339'], roots=('main.ts', 'lib.d.ts'))


case('specifiers with a TypeScript extension need an option', {
    'a.ts': 'export const a = 1;',
    'b.d.ts': number(),
    'main.ts': 'import { a } from "./a.ts";\nimport "./a.ts";\nimport type { a as t } from "./a.ts";\nimport { value } from "./b.d.ts";\n',
}, BUNDLER, ['main.ts(1,19): TS5097', 'main.ts(4,23): TS2846'])


case('only relative TypeScript specifiers can be rewritten', {
    'package.json': '{"name":"pkg","type":"module","imports":{"#lib/*":"./*"}}',
    'a.ts': 'export const a = 1;',
    'dir.ts/index.ts': 'export const b = 1;',
    'main.ts': 'import { a } from "#lib/a.ts";\nimport { b } from "./dir.ts";\nimport { a as c } from "./a.ts";\n',
}, [*BUNDLER, '--rewriteRelativeImportExtensions'], ['main.ts(1,19): TS2877', 'main.ts(2,19): TS2876'])
case('type imports are unsafe to rewrite too, except those that no output can contain', {
    'b.ts/index.ts': 'export interface B {}\n',
    'main.ts': "import type { B } from './b.ts';\nexport type { B as C } from './b.ts';\nexport type * as D from './b.ts';\n"
               "export type * from './b.ts';\nexport type E = import('./b.ts').B | B;\n",
}, [*BUNDLER, '--rewriteRelativeImportExtensions'], ['main.ts(1,24): TS2876', 'main.ts(2,29): TS2876', 'main.ts(3,25): TS2876'])
case('decorator metadata requires its own tslib export', {
    'node_modules/tslib/index.d.ts': 'export declare function __decorate(...args:any[]):any;',
    'main.ts': '''declare function dec(...args:any[]):any;
@dec export class A {}''',
}, ['--target', 'es2015', '--module', 'commonjs', '--importHelpers', '--experimentalDecorators', '--emitDecoratorMetadata'],
     ['main.ts(2,1): TS2343'], prints=['__metadata'])
case('private destructuring destinations require only a setter helper', {
    'node_modules/tslib/index.d.ts': 'export {};',
    'main.ts': '''export class Example {
  #foo=1;
  update(x:{a:number}){ ({a:this.#foo}=x); }
}''',
}, ['--target', 'es2015', '--module', 'commonjs', '--importHelpers'],
     ['main.ts(3,29): TS2343'], prints=['__classPrivateFieldSet'])
case('the emitted helper for computed imports has to be in tslib', {
    'node_modules/tslib/package.json': package(name='tslib', types='tslib.d.ts'), 'node_modules/tslib/tslib.d.ts': 'export declare function __awaiter(): void;\n',
    'main.ts': "export const load = (path: string) => import(path);\nexport const fixed = () => import('./main.ts');\n",
}, [*BUNDLER, '--rewriteRelativeImportExtensions', '--importHelpers'], ['main.ts(1,39): TS2343'])


case('imports in blocks and augmentations never resolve', {
    'a.ts': 'export interface A {}',
    'b.ts': 'export interface B {}',
    'main.ts': 'import { A } from "./a";\ndeclare module "./a" {\n    import { B } from "./b";\n    interface A { b: B }\n}\nexport type C = A;\n',
}, BUNDLER, ['main.ts(3,5): TS2667', 'main.ts(3,23): TS2307'])


case('an unused import in a namespace only reports the namespace', {
    'a.ts': 'export const a = 1;',
    'main.ts': 'export namespace N {\n    import x = require("./a");\n}\nexport namespace M {\n    import x = require("./a");\n    export const y = x.a;\n}\n',
}, ['--module', 'commonjs'], ['main.ts(2,24): TS1147', 'main.ts(5,24): TS1147', 'main.ts(5,24): TS2307'])


case('missing exports suggest what the module has', {
    'a.ts': 'const hidden = 1, inner = 2;\nexport const assertNever = hidden;\nexport { inner as outer };\n',
    'b.ts': 'const b = 1;\nexport default b;\n',
    'main.ts': 'import { assertNevar } from "./a";\nimport { hidden } from "./a";\nimport { inner } from "./a";\nimport { b } from "./b";\nexport { default } from "./a";\n',
}, BUNDLER, ['main.ts(1,10): TS2724', 'main.ts(2,10): TS2459', 'main.ts(3,10): TS2460', 'main.ts(4,10): TS2614', 'main.ts(5,10): TS2305'])


case('deferred imports bind a namespace', {
    'a.ts': 'export const a = 1;\nexport default 2;\n',
    'main.ts': 'import defer * as ns from "./a";\nimport defer { a } from "./a";\nimport defer b from "./a";\nimport defer from "./a";\nexport const x: string = ns.a;\n',
}, BUNDLER, ['main.ts(2,8): TS18059', 'main.ts(3,8): TS18058', 'main.ts(5,14): TS2322'])


case('paths are checked where the project writes them', {
    'tsconfig.json': '{"compilerOptions": {"module": "esnext", "paths": {\n"a": ["a"],\n"b": [],\n"*c*": ["./c"],\n"d": ["./*/*"]}},\n"files": ["main.ts"]}',
    'main.ts': 'export {};',
}, ['-p', '.'], ['./tsconfig.json(2,7): TS5090', './tsconfig.json(3,6): TS5066', './tsconfig.json(4,1): TS5061', './tsconfig.json(5,7): TS5062'], roots=())


case('an inferred output layout is an error', {
    'tsconfig.json': '{"compilerOptions": {"module": "esnext",\n"outDir": "out"}, "files": ["src/main.ts"]}',
    'src/main.ts': 'export {};',
}, ['-p', '.'], ['./tsconfig.json(2,1): TS5011'], roots=(), emits=['out/src/main.js'])


case('source files belong under the root directory', {
    'tsconfig.json': '{"compilerOptions": {"module": "esnext", "rootDir": "src", "outDir": "out"}, "files": ["src/main.ts"]}',
    'src/main.ts': 'import "../lib/a";\n',
    'lib/a.ts': 'export {};',
}, ['-p', '.'], ['src/main.ts(1,8): TS6059'], roots=())


# A JSON file outside the source root is already at its output path.
# It is still an input for type checking, including under --noEmit.
JSON_LAYOUT = {
    'tsconfig.json': '{"compilerOptions":{"module":"esnext","moduleResolution":"bundler","resolveJsonModule":true,"rootDir":"src","outDir":"out"},"files":["src/main.ts"]}',
    'src/main.ts': 'import cfg from "../config.json";\nconst name: string = cfg.name;\n',
    'config.json': '{"name":"example"}',
}
case('no output or collision for JSON outside rootDir', JSON_LAYOUT, ['-p', '.'], roots=(), emits=['out/main.js'])
case('check JSON outside rootDir without emitting', {
    **JSON_LAYOUT, 'config.json': '{"name":1}',
}, ['-p', '.'], ['src/main.ts(2,7): TS2322'], roots=())

case('implicit root layout is diagnosed once', {
    'src/tsconfig.json': '{"compilerOptions":{"module":"esnext","outDir":"../out"},"files":["main.ts"]}',
    'src/main.ts': 'import "../shared";\n',
    'shared.ts': 'export {};',
}, ['-p', '.'], ['./tsconfig.json(1,39): TS5011'], cwd='src', roots=(), emits=['out/main.js', 'shared.js'])


case('an explicit external root gets an inclusion diagnostic as well as a layout error', {
    'src/tsconfig.json': '{"compilerOptions":{"module":"esnext","outDir":"../out"},"files":["../outside.ts"]}',
    'outside.ts': 'export {};',
}, ['-p', '.'], ['TS6059', './tsconfig.json(1,39): TS5011'], cwd='src', roots=(), emits=['outside.js'])


conflict = {'main.ts': 'import "./missing.js";\nexport const x: string = 1;\n'}
inconsistent = ['--module', 'esnext', '--moduleResolution', 'nodenext']
case('the CLI stops before semantic diagnostics on conflicting options', conflict, inconsistent, ['TS5110'])
case('the compiler harness requests all diagnostics on conflicting options', conflict, ['--noWrite', *inconsistent],
     ['TS5110', 'main.ts(1,8): TS2882', 'main.ts(2,14): TS2322'], status=1)
case('syntax errors in any input take priority over options and semantics', {
    **conflict, 'a.ts': 'let a=;\n', 'z.ts': 'let z=;\n',
}, ['--target', 'es5'], ['a.ts(1,7): TS1109', 'z.ts(1,7): TS1109'], roots=('z.ts', 'main.ts', 'a.ts'),
     prints=['a.ts(1,7): error TS1109: Expression expected.\nz.ts(1,7): error TS1109: Expression expected.'])
case('invalid module arguments stop the command before checking', conflict,
     ['--module', 'none', '--moduleResolution', 'invalid'], ['TS6046', 'TS6046'], status=1,
     prints=["Argument for '--module' option", "Argument for '--moduleResolution' option"])
case('all removed choices retain their settings and point to the right tokens', {
    **conflict,
    'tsconfig.json': '{"compilerOptions":{"module":"system","target":"es5","alwaysStrict":false,"moduleResolution":"node","baseUrl":"."},"files":["main.ts"]}'
}, ['-p', 'tsconfig.json'], ['tsconfig.json(1,30): TS5108', 'tsconfig.json(1,48): TS5108', 'tsconfig.json(1,69): TS5108',
                            'tsconfig.json(1,94): TS5095', 'tsconfig.json(1,94): TS5108', 'tsconfig.json(1,101): TS5102'],
     roots=(), prints=["Option 'module=System'", "Option 'moduleResolution=node10'", '"paths": {"*": ["./*"]}'])
case('a base config reports its own unknown option when extended twice', {
    'base.json': '{"compilerOptions":{"importsNotUsedAsValues":"error"}}',
    'tsconfig.json': '{"extends":["./base.json","./base.json"],"files":["main.ts"]}',
    'main.ts': 'export {};',
}, ['-p', 'tsconfig.json'], ['base.json(1,21): TS5023'], roots=())


ANY_CASE = ['--useCaseSensitiveFileNames', 'false']
SPELLINGS = """import * as xs1 from "fp-ts/lib/Struct";
import * as xs2 from "fp-ts/lib/struct";
import * as xs3 from "./Struct";
import * as xs4 from "./struct";"""
STRUCT = {'node_modules/fp-ts/lib/struct.d.ts': 'export function foo(): void', 'src/struct.d.ts': SPELLINGS}


# Scenarios and messages of testdata/baselines/reference/tsc/forceConsistentCasingInFileNames upstream.
case('files included from several places with different casing', {
    **STRUCT, 'src/anotherFile.ts': SPELLINGS, 'src/oneMore.ts': SPELLINGS, 'tsconfig.json': '{}',
}, [*ANY_CASE, '-p', '.'], [
    'src/Struct.d.ts(2,22): TS1149', 'src/Struct.d.ts(4,22): TS1149', 'src/anotherFile.ts(2,22): TS1149', 'src/anotherFile.ts(3,22): TS1261',
    'src/anotherFile.ts(4,22): TS1149', 'src/oneMore.ts(2,22): TS1149', 'src/oneMore.ts(4,22): TS1149',
], roots=(), prints=["""src/anotherFile.ts(3,22): error TS1261: Already included file name '$PWD/src/Struct.d.ts' differs from file name '$PWD/src/struct.d.ts' only in casing.
  The file is in the program because:
    Imported via "./Struct" from file '$PWD/src/anotherFile.ts'
    Imported via "./Struct" from file '$PWD/src/Struct.d.ts'
    Imported via "./struct" from file '$PWD/src/Struct.d.ts'
    Imported via "./struct" from file '$PWD/src/anotherFile.ts'
    Imported via "./Struct" from file '$PWD/src/oneMore.ts'
    Imported via "./struct" from file '$PWD/src/oneMore.ts'
    Matched by default include pattern '**/*'
"""])
case('a root file that imports itself in another case', STRUCT, ANY_CASE,
     ['src/struct.d.ts(2,22): TS1149', 'src/struct.d.ts(3,22): TS1149'], roots=('src/struct.d.ts',),
     prints=["File name '$PWD/src/Struct.d.ts' differs from already included file name '$PWD/src/struct.d.ts' only in casing."])
case('a path reference in another case', {
    'src/c.ts': '/// <reference path="./D.ts"/>', 'src/d.ts': 'declare class c { }', 'tsconfig.json': '{ }',
}, [*ANY_CASE, '-p', '.'], ['src/c.ts(1,22): TS1261'], roots=(), prints=["    Referenced via './D.ts' from file '$PWD/src/c.ts'\n    Matched by default include pattern '**/*'\n"])
case('a type reference in the right case', {
    'src/file2.d.ts': '/// <reference types="./fileOne.d.ts"/>\ndeclare const y: c;', 'src/fileOne.d.ts': 'declare class c { }', 'tsconfig.json': '{ }',
}, [*ANY_CASE, '-p', '.'], roots=())


CASING = {'main.ts': 'import "./Lib/a";\nimport "./lib/A";', 'lib/a.ts': 'export {};'}
case('inconsistent casing is allowed on request', CASING, [*BUNDLER, *ANY_CASE, '--forceConsistentCasingInFileNames', 'false'])
case('a directive excuses inconsistent casing', {**CASING, 'main.ts': 'import "./Lib/a";\n// @ts-ignore\nimport "./lib/A";'}, [*BUNDLER, *ANY_CASE])
case('names must match on a case-sensitive file system', CASING, [*BUNDLER, '--useCaseSensitiveFileNames', 'true'],
     ['main.ts(1,8): TS2882', 'main.ts(2,8): TS2882'])
case('patterns and lists of files ignore case', {
    'tsconfig.json': '{"compilerOptions": {"module": "esnext"}, "include": ["src/*.TS"], "files": ["src/a.ts", "SRC/A.ts"], "exclude": ["SRC/Skip.ts"]}',
    'src/a.ts': 'export {};', 'src/b.ts': 'const x: string = 1; export {};', 'src/skip.ts': 'const x: string = 1; export {};',
}, [*ANY_CASE, '-p', '.'], ['src/b.ts(1,7): TS2322'], roots=())


case('lists in a configuration must be arrays', {
    'tsconfig.json': '{"files": "main.ts",\n"exclude": 1, "include": null}', 'main.ts': 'export {};',
}, ['-p', '.'], ['./tsconfig.json(1,11): TS5024', './tsconfig.json(2,12): TS5024'], roots=())
case('an ambient module pattern has one asterisk', {
    'main.ts': 'declare module "a*b*c" {}',
}, BUNDLER, ['main.ts(1,16): TS5061'])
case('files on two drives have no common directory', {
    'A:/a.ts': 'export {};', 'B:/b.ts': 'export {};',
}, [*BUNDLER, '--virtualRoot', '.', '--outDir', 'out'], ['TS5009'], roots=('A:/a.ts', 'B:/b.ts'))
case('composite cannot be enabled on the CLI', {'main.ts': 'export {};'}, ['--composite'], ['TS6230'], status=1)
case('composite can be cleared on the CLI', {'main.ts': 'export {};'}, ['--composite', 'null'])
case('composite can be disabled on the CLI', {'main.ts': 'export {};'}, ['--composite', 'false'])
case('composite projects declare and build incrementally', {
    'tsconfig.json': '{"compilerOptions": {"composite": true,\n"declaration": false, "incremental": false}, "files": ["main.ts"]}', 'main.ts': 'export {};',
}, ['-p', '.'], ['./tsconfig.json(2,1): TS6304', './tsconfig.json(2,1): TS6379'], roots=())
case('incremental needs a place for its state', {'main.ts': 'export {};'}, [*BUNDLER, '--incremental'], ['TS5074'])
case('incremental has a place for its state', {'main.ts': 'export {};'}, [*BUNDLER, '--incremental', '--tsBuildInfoFile', 'x.tsbuildinfo'])
case('isolated modules keep constant enums', {'main.ts': 'export {};'}, [*BUNDLER, '--isolatedModules', '--preserveConstEnums', 'false'], ['TS5091'])


case('a lib reference adds its library file and everything that it refers to', {
    'main.ts': '/// <reference lib="dom" />\nlet e: HTMLElement; new Map(); WScript;',
}, ['--lib', 'es5'], ['main.ts(2,32): TS2304'])

case('a lib reference in a package counts for the whole program', {
    'main.ts': 'export const buffer = new SharedArrayBuffer(1);',
    'node_modules/@types/runtime/index.d.ts': '/// <reference lib="ES2017.SharedMemory" />',
}, ['--lib', 'es2015', '--types', 'runtime'])

library_reference = {'main.ts': '/// <reference lib="es2015" />\nlet m: Map<string, string>;'}
case('noLib ignores lib references in the compiler harness', library_reference,
     ['--noLib', '--noWrite'], ['TS2318'] * 10 + ['main.ts(2,8): TS2583'], status=1)
for extra in ([], ['--noCheck']):
    case(f'the CLI reports absent globals before semantics {extra}', library_reference,
         ['--noLib', *extra], ['TS2318'] * 10)
case('config parsing errors preserve semantic diagnostics', {
    'main.ts': 'const n: number = "x";',
    'tsconfig.json': '{"compilerOptions":{"module":"none"},"files":["main.ts"]}'
}, ['-p', 'tsconfig.json'], ['main.ts(1,7): TS2322', 'tsconfig.json(1,30): TS6046'], roots=())
case('an invalid choice leaves the inherited choice in effect', {
    'base.json': '{"compilerOptions":{"module":"amd","target":"es5","alwaysStrict":false}}',
    'tsconfig.json': '{"extends":"./base.json","compilerOptions":{"module":"none","target":"bad","alwaysStrict":true},"files":["main.ts"]}',
    'main.ts': 'const n: number = "x";',
}, ['-p', 'tsconfig.json'], ['tsconfig.json(1,26): TS5095', 'tsconfig.json(1,54): TS5108', 'tsconfig.json(1,54): TS6046',
                            'tsconfig.json(1,70): TS5108', 'tsconfig.json(1,70): TS6046'], roots=())
case('a missing root stops the CLI before semantic diagnostics', {
    'main.ts': 'const n: number = "x";'
}, [], ['TS6053'], roots=('missing.ts', 'main.ts'))

for skip in ('true', 'false'):
    case(f'skipDefaultLibCheck={skip} affects only the library replacement', {
        'node_modules/@typescript/lib-dom/index.d.ts': 'interface Replacement { x: Missing; }',
        'main.ts': 'let a: Replacement;',
        'user.d.ts': 'interface Ordinary { x: Missing; }',
    }, ['--lib', 'es2016,dom', '--libReplacement', '--skipDefaultLibCheck', skip],
         ['user.d.ts(1,25): TS2304'] + ([] if skip == 'true' else ['node_modules/@typescript/lib-dom/index.d.ts(1,28): TS2304']),
         roots=('main.ts', 'user.d.ts'))

case('libReplacement puts a package in the place of a library file', {
    'main.ts': '/// <reference lib="es2015.symbol.wellknown" />\nlet a: Mine; let b: Other; document;',
    'node_modules/@typescript/lib-dom/index.d.ts': 'interface Mine {}',
    'node_modules/@typescript/lib-es2015/symbol-wellknown.d.ts': 'interface Other {}',
}, ['--lib', 'es2016,dom', '--libReplacement'], ['main.ts(2,28): TS2584'])

case('without libReplacement the package is not read', {
    'main.ts': 'let a: Mine; document;', 'node_modules/@typescript/lib-dom/index.d.ts': 'interface Mine {}',
}, ['--lib', 'es2016,dom'], ['main.ts(1,8): TS2304'])

case('lib options accept aliases and ignore case', {'main.ts': 'let values: Set<number>;'},
     ['--lib', 'ES7, DOM'])

case('lib command line rejects internal filenames', {'main.ts': 'let n: number = "x";'},
     ['--lib', 'lib.es5.d.ts'], ['TS6046'], status=1, prints=["'es5', 'es6', 'es2015', 'es7'"])

case('lib config errors point at invalid names and preserve valid libraries', {
    'main.ts': 'let values: Set<number>;',
    'tsconfig.json': '{"compilerOptions":{"lib":["esnext","bad","DOM","lib.es5.d.ts"]}}',
}, ['-p', 'tsconfig.json'], ['tsconfig.json(1,37): TS6046', 'tsconfig.json(1,49): TS6046'], roots=())

for exact, instantiated in [(False, 'number | undefined'), (True, 'number')]:
    case(f'optional spread annotations and their read types (exact = {exact})', {
        'main.ts': """declare const a: {a: number; b?: string; c?: boolean | undefined};
declare const b: {b?: string; z?: number};
const copy = { ...a, ...b };
const wrong: never = copy;
const bad: string = copy.b;
const replace: never = { ...a, c: 1, a: 'x' };
function clone<T>(x: {a?: T}) { return {...x}; }
const instantiated: never = clone<number>({});
""",
    }, ['--target', 'esnext', '--exactOptionalPropertyTypes', str(exact).lower()],
         [f'main.ts({line},7): TS2322' for line in (4, 5, 6, 8)],
         prints=["Type '{ a: number; b?: string; c?: boolean | undefined; z?: number; }'",
                 "Type 'string | undefined' is not assignable to type 'string'",
                 "Type '{ b?: string; c: number; a: string; }'",
                 f"Type '{{ a?: {instantiated}; }}'"])


case('import.meta exposes host members and narrowed global extensions', {
    'main.ts': 'export {}; declare global { interface ImportMeta {foo?:()=>void} }\n'
               'if(import.meta.foo) import.meta.foo();\nconst api: ImportMeta = import.meta;\n'
               'const url:string=api.url;\nimport.meta.missing;\nimport.meta=import.meta;',
}, BUNDLER, ['main.ts(5,13): TS2339', 'main.ts(6,1): TS2364'])

def check(test):
    with tempfile.TemporaryDirectory(prefix='tsbl-modules-') as work:
        work = Path(work).resolve()
        for path, text in test['files'].items():
            path = work/path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        for link, target in test['links']:
            link = work/link
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(os.path.relpath(work/target, link.parent))
        cwd = work/test['cwd']
        roots = [root.replace('$PWD', str(cwd)) for root in test['roots']]
        emit = [] if test['emits'] else ['--noEmit']
        proc = subprocess.run([exe, *emit, *test['args'], *roots], cwd=cwd, capture_output=True, text=True, timeout=10)
        found = []
        for line in (proc.stdout + proc.stderr).splitlines():
            match = re.match(r'(?:(.*\(\d+,\d+\)): )?error (TS\d+):', line)
            if match: found.append(f'{match[1]}: {match[2]}' if match[1] else match[2])
        assert sorted(found) == test['expected'], f'expected {test["expected"]}\n{proc.stdout}{proc.stderr}'
        for part in test['prints']: assert part.replace('$PWD', str(cwd)) in proc.stdout + proc.stderr, f'expected {part}\n{proc.stdout}{proc.stderr}'
        assert proc.returncode == test['status'], f'exit status {proc.returncode}\n{proc.stdout}{proc.stderr}'
        if test['emits']:
            outputs = sorted(str(path.relative_to(work)) for path in work.rglob('*.js'))
            assert outputs == test['emits'], outputs
    return 'passed'


def attempt(test):
    try: return check(test), ''
    except (AssertionError, subprocess.TimeoutExpired) as error: return 'FAILED', str(error)


with ThreadPoolExecutor(int(os.environ.get('JOBS', 4))) as pool: results = list(pool.map(attempt, CASES))
for test, (status, detail) in zip(CASES, results):
    if status == 'FAILED': print(f'FAILED {test["name"]}\n{detail}')
counts = {status: sum(result[0] == status for result in results) for status in ('passed', 'FAILED')}
print(', '.join(f'{count} {status.lower()}' for status, count in counts.items()))
sys.exit(1 if counts['FAILED'] else 0)
