"""Compare TSBL's output for targets ES2015 to ES2026 with the pinned native tsc, byte for byte.

Covers the samples below as ES modules and as CommonJS, and the upstream 7.1.2 compiler and conformance fixtures that
use an operator TSBL rewrites, a class, async code, tagged templates, `using` or legacy decorators with and without metadata.
Node checks that the programs in RUNS log the same for every target.
Exits nonzero for any difference.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse, collections, hashlib, json, os, re, shutil, subprocess, sys, tempfile, threading

import emit
from emit import ROOT, TSC

TARGETS = ['es2015', 'es2016', 'es2017', 'es2018', 'es2019', 'es2020', 'es2021']
# One target from each group with its own set of rewritten operators.
STEPS = ['es2015', 'es2019', 'es2020']
CACHE_FORMAT = '1'
# Targets and options for the fixtures with a class. Fields are assigned or defined, by the constructor or in place.
DEFINE = '--useDefineForClassFields'
CLASS_STEPS = [(*step, '--inlineSourceMap') for step in [('es2015',), ('es2021',), ('es2022',), ('es2015', DEFINE, 'true'), ('es2022', DEFINE, 'false'), ('esnext', DEFINE, 'false')]]
HAS_CLASS = re.compile(r'\bclass\b')
# ES2015 lacks async functions and ES2017 async generators.
ASYNC_STEPS = [('es2015', '--inlineSourceMap'), ('es2017', '--inlineSourceMap')]
HAS_ASYNC = re.compile(r'\basync\b|\bawait\b')
# tsc rewrites `using` for every edition, and the older ones need more rewriting around it.
USING_STEPS = [('es2015', '--inlineSourceMap'), ('es2017', '--inlineSourceMap'), ('es2021', '--inlineSourceMap'), ('es2025', '--inlineSourceMap'), ('es2026', '--inlineSourceMap'), ('esnext', '--inlineSourceMap')]
HAS_USING = re.compile(r'\busing\s+[\w$\[{]')
# Legacy decorators, without and with metadata.
LEGACY_STEPS = [(*step, '--experimentalDecorators', *more, '--inlineSourceMap') for step in [('es2015', 'commonjs'), ('es2022', 'esnext'), ('esnext', 'esnext')] for more in [[], ['--emitDecoratorMetadata']]]
HAS_DECORATOR = re.compile(r'^(?=[\s\S]*\bclass\b)[\s\S]*@\s*[\w(]')
HAS_TEMPLATE_ESCAPE = re.compile(r'`[^`]*\\')
GROUPS = {HAS_TEMPLATE_ESCAPE: 'with template escapes ', HAS_CLASS: 'with a class ', HAS_ASYNC: 'with async code ', HAS_USING: 'with resources '}
USES = re.compile(r'\?\?|\?\.|\|\|=|&&=|\*\*|\d_\d|catch\s*\{|\.\.\.')

SAMPLES = {
    'logical assignment': 'a ||= b; a &&= (b); a ??= c;\na.b ||= 1; a.b.c &&= 2; a().b ??= 3; this.x ??= 4;\na[b] ||= 1; a[b.c] &&= 2; a()[b()] ??= 3; a["x"] ??= 4; a[0] ||= 5;\n(a) ??= b; (a.b) ||= c; (a as any) ??= b; (a.b as any)! &&= c;\nlet x = a ??= b ||= c &&= d, y = (a ??= b).c;\na ??= () => 1; a.b ??= function () { return a ||= 1; };\n',
    'nullish coalescing': 'let a1 = a ?? b, a2 = a.b ?? c, a3 = a() ?? b() ?? c(), a4 = (a ?? b) || c, a5 = a || (b ?? c);\nlet a6 = (a ?? b).c, a7 = (a ?? b)(), a8 = a ?? (b, c), a9 = !(a ?? b), b1 = `${a ?? b}`, b2 = null ?? 1, b3 = this ?? 1;\na ?? b;\n({}).x ?? b;\n(function () { }) ?? b;\nif (a ?? b) c ?? d; else e() ?? f;\nlet b4 = (a, b) ?? c, b5 = (a = b) ?? c, b6 = (a ? b : c) ?? d, b7 = a ?? (b ? c : d), b8 = a ?? (() => b), b9 = typeof (a ?? b);\n',
    'optional chains': 'a?.b; a?.[b]; a?.(b); a?.b.c.d; a?.b?.c?.d; a.b?.c; a.b.c?.(1); a[b]?.(1); a[b()]?.(...c); a()?.b(); a?.b(); a?.b?.();\na?.b[c?.d]?.(e?.f); (a?.b).c; (a?.b)(); (a?.b.c)(1); ((a?.b))(1); (a.b?.())(); (a?.[b])(c);\na!?.b; a?.b!; a?.b!.c; a?.b!(); (a?.b)!.c; (a?.b)!(); (a as any)?.b; (a as any)?.b.c; (a?.b as any).c; (a?.b as any)(); (<any>a)?.(1); (a)?.b; (a)!?.b; (a.b)?.(1); ((a.b))?.(1); (a.b as any)?.(1); a.b!?.(1);\ndelete a?.b; delete a?.b.c; delete (a?.b); delete a?.[b]; delete a.b?.c; delete a().b?.c; delete (a?.b as any);\ntypeof a?.b; void a?.b; !a?.b; -a?.b; a?.b + 1; a?.b, c; a?.b ? c : d; `${a?.b}`; [...a?.b]; new (a?.b)(); new (a?.b.c)(1);\nthis?.a; this.a?.(); eval?.("a"); "a"?.length; a?.b === undefined;\n',
    'super': 'class A extends B {\n    m() { super.m?.(1); super["m"]?.(); super[a()]?.(); return super.m?.b?.(); }\n    n() { super.x ??= 1; super.x **= 2; super[a()] ||= 3; super[a()] **= 4; (super.m?.b)(); return () => super.m?.(); }\n    static s() { return super.s?.() ?? super.t; }\n}\nlet o = { m() { return super.m?.(); } };\n',
    'exponentiation': 'let a1 = a ** b, a2 = a ** b ** c, a3 = (a ** b) ** c, a4 = (-a) ** b, a5 = a ** -b, a6 = a ** b * c, a7 = -(a ** b), a8 = (a ** b).c;\na **= b; a.b **= c; a[b] **= c; a.b.c **= d ** e; a()[b()] **= c(); (a) **= b; (a.b) **= c; a["x"] **= 2; a[0] **= 2; a **= b **= c;\nlet z = a.b **= c;\na = b ** (c, d);\nfor (; a **= 2;) { }\n',
    'numeric separators': 'let a = 1_000, b = 0xFF_FF, c = 0b1010_0001, d = 0o7_7, e = 1_0.5_0e1_0, f = 1_000n, g = 0xF_Fn, h = 1_000_000_000_000_000_000_000_000;\n1_000..toFixed(); 1_000.5.toFixed(); 1_000 .toFixed(); 1_0e3.toFixed(); 1_000["x"];\nlet o = { 1_000: 1, [1_0]: 2 }, { 1_0: q } = o;\nclass C { 1_0() { } }\nenum E { A = 1_000, B }\n[\n    1_0,\n    2_0\n];\n1_0 ?? 2_0;\nlet y = 1000, z = 1_000 /* a */;\n',
    'optional catch': 'try { } catch { }\ntry { a(); } catch { a ?? b(); try { } catch { } }\nfunction f() { try { } catch { return a?.(); } finally { } }\nlet _a;\ntry { } catch /* a */ { /* b */ } // c\ntry { }\ncatch {\n    // d\n}\n',
    'parameters': 'function f1(a = b?.c) { }\nfunction f2(a = b()?.c) { return a; }\nfunction f3(a, { b } = c().d ?? {}, [e] = f, g = 1, ...h) { return a()?.b; }\nfunction f4({ a = b() ?? 1 }) { "use strict"; return a; }\nconst f5 = (a = b() ?? 1) => a, f6 = (a = b() ?? 1) => ({ a }), f7 = async => async() ?? 1;\nclass C { constructor(a = b() ?? 1, c = 2) { d(); } m({ a }, b = c() ?? 2) { } set x(v = a() ?? 1) { } get y() { return a() ?? 1; } static s(a = () => b() ?? 1) { } }\nlet o = { m(a = b() ?? 1) { }, get x() { return a() ?? 1; }, f: function (a = b() ?? 1) { }, [a() ?? 1]: 2, [b() ?? 1]() { return c() ?? 1; } };\nfunction f8(a = b() ?? 1) { }\n',
    'patterns': 'let { [a() ?? 1]: { b = c() ?? 2 }, d = e?.f } = g() ?? {}, [h = i()?.j, ...k] = l ?? [];\n({ a: b.c, [a() ?? 1]: b[c() ?? 2] = d() ?? 3 } = e() ?? {});\nfor (const { a = b() ?? 1 } of c() ?? []) a?.b;\nfor (let i = a() ?? 0; i < (b() ?? 1); i += c()?.d) { }\nfor (const k in a?.b) { }\nfor (a.b of c?.d) ;\n',
    'scopes': '"use strict";\n// a\nlet a = b() ?? 1;\nfunction f() {\n    "use asm";\n    // b\n    let c = b() ?? 1;\n    return function () { return c() ?? (() => d() ?? 1); };\n}\nconst g = () => b() ?? 1;\nconst h = (x) => (y) => x()?.(y()?.z);\nclass C { m() { return a() ?? 1; } }\nnamespace N { export let a = b() ?? 1; export function f() { return a() ?? 1; } let c = a?.b; }\nenum E { A = b() ?? 1, B = b?.c }\nswitch (a() ?? 1) { case b() ?? 2: c() ?? 3; }\nlabel: while (a() ?? 1) { break label; }\ndo { a() ?? 1; } while (b() ?? 2);\nwith (a() ?? 1) { b; }\nthrow a() ?? 1;\n',
    'many variables': 'let _a, _c;\n' + ''.join(f'a{i}() ?? b;\n' for i in range(30)) + 'function f() { return a() ?? (b() ?? c()); }\n',
    'mixed operators': 'a.b ??= c?.d ?? e ** f;\n(a?.b ?? c).d ||= e()?.f(g ?? h);\na().b ||= c().d ?? e().f ?? 1_0 ** 2;\nfunction f(a = b().c ??= d()?.e) { try { return a().b &&= c()?.d; } catch { return a() ** 2; } }\n(a ??= b)?.c; (a ??= b())(); (a() ?? b)?.(c); delete (a() ?? b).c; (await a)?.b;\nexport { };\n',
    'comments': '/*1*/ a /*2*/ ?? /*3*/ b /*4*/; // 5\n/*1*/ a /*2*/ ?. /*3*/ b /*4*/ . /*5*/ c /*6*/ ( /*7*/ d /*8*/ ) /*9*/; // 10\n/*1*/ a() /*2*/ ??= /*3*/ b /*4*/; // 5\n/*1*/ a. /*2*/ b /*3*/ ||= /*4*/ (/*5*/ c /*6*/) /*7*/; // 8\n/*1*/ a /*2*/ ** /*3*/ b /*4*/; // 5\n/*1*/ a /*2*/ . /*3*/ b /*4*/ **= /*5*/ c /*6*/; // 7\n/*1*/ a /*2*/ [ /*3*/ b /*4*/ ] /*5*/ **= /*6*/ c /*7*/; // 8\nlet f = (/*1*/ a /*2*/) => /*3*/ a() /*4*/ ?? /*5*/ b /*6*/; // 7\nfunction g(/*1*/ a /*2*/ = /*3*/ b() /*4*/ ?? 1 /*5*/, /*6*/ { c } /*7*/ = /*8*/ d /*9*/) { /*10*/ return /*11*/ a?.b /*12*/; /*13*/ }\n// end\n',
    'lines': 'let a = b\n    ?.c()\n    ?.d\n    .e // f\n    ?? g;\nlet h = i(\n    j ?? k,\n    l?.m\n);\nlet n = [\n    o ?? p,\n    q ** r\n];\nlet s = {\n    t: u ?? v,\n    w: x?.y };\nfunction f() {\n    return (\n        // a\n        a()?.b\n    );\n}\nconst g1 = () =>\n    a() ?? b;\nconst g2 = () => a() ??\n    b;\nconst g3 = () => (\n    // c\n    a()?.b\n);\na\n    ??= b;\na.b\n    **= c\n    ** d;\nfunction g4(a = b() ?? 1) {\n    return a;\n}\nfunction g5() { return a() ?? 1; }\nfunction g6() {\n    a() ?? 1; }\n',
    'modules': 'import d, { f, g as h } from "x";\nimport * as n from "y";\nf?.(); f ?? h; h ??= 1; d?.f(1); n.a?.(2); (f)?.(); f?.a.b(h?.c); n?.a;\nexport let a = f?.() ?? h(), b = 1;\na ??= b; a ||= 2; a **= 3; b = a ** 2; n.a.b **= a;\nexport { b as c, b as e };\nb ??= a; b **= 2;\nexport const { p, q = f() ?? 1 } = h() ?? {};\nexport function k(x = f() ?? 1) { return x() ?? a++; }\nexport const l = (x) => x() ?? f;\nexport default f() ?? h;\nexport class C { m() { return f() ?? a; } }\n',
    'constants': 'const enum E { A = 1, B = "b" }\nE.A ?? 1; E.B?.length; E.A ** 2; a[E.A] ??= 1; a[E.B] **= E.A;\nenum F { A = 2 ** 3, B = A ** 2 }\nnamespace N { export const a = 1; a ?? 1; a?.b; a ** 2; }\nN.a ?? 1;\n',
    'jsx.tsx': 'let a = <b c={d?.e} {...f ?? {}}>{g() ?? <h />}{i ** 2}</b>;\n',
}
# Compared with fields assigned and defined, and for the targets that have fields too.
CLASS_SAMPLES = {
    'fields': '''// lead
class A {
    // x comment
    x = 1; // after x
    y;
    static z = 2;
    "q r" = 3;
    [k()] = 4;
    #p = 5;
    static #sp = 6;
    static { console.log(this.z, A.z, A.#sp); }
    #m(a = 1) { return this.#p++ + this.#g; }
    get #g() { return this.#p; }
    set #g(v) { this.#p += v; }
    constructor(public w: number, private v = 2) { this.#m(); this.#g = 3; this.#g ||= 4; }
    has(o) { return #p in o && this.#m(3); }
}
class B extends A { b = 1; static s = super.z + this.s2; static s2 = 1; }
const C = class { static a = 1; b = 2; #c = 3; };
let D = class { static { D; } };
for (const i of [1]) { const E = class { #e = i; static f = () => this; get() { return this.#e; } }; }
[a.b, new A(1).x] = [1, 2];
class F { #x; t(o) { [this.#x, { a: o.#x = 2 }] = [1, {}]; ({ z: this.#x } = o); this.#x ??= 1; return o.#x; } }
''',
    'field names': '''export default class { static #m() { } static x = 1; }
let o = { C: class { static a = 1; }, "q r": class { static a = 2; }, [k()]: class { static a = 3; }, 5: class { static b; static { } }, __proto__: class { static a = 1; } };
let C1 = class C1 { static x = C1; static y = { C1 }; #p = C1; };
class D1 { static x = D1; static y = { D1 }; static z = { D1: 1 }; m() { return D1; } }
class P1 { [a = b] = 1; ["lit"] = 2; [3] = 3; [`t`] = 4; [id] = 5; static [s()] = 6; static [s2()]; [u()]; }
class Q { [this.x] = 1; static [this.y] = 2; }
function f({ a = class { static x = 1; } } = {}, b = class { static #q; }) { }
x = class { static x = 1; }; x ||= class { static x = 1; }; (y) = (class { static x = 1; });
''',
    'accessors and super': '''class A { accessor x = 1; static accessor y = 2; accessor #z = 3; static accessor #w; accessor [k()] = 4; accessor "l m" = 5; accessor ["c"]; m() { return this.#z + A.#w; } }
const B = class { static accessor y = 2; accessor q; };
class C2 extends A { x = 1; constructor() { "use strict"; foo(); super(); bar(); } }
class C3 extends A { x = 1; constructor() { try { super(); } finally { } } }
class C4 { x = 1; constructor(readonly a, public b = 3) { "use strict"; use(a); } }
class C5 extends null { x = 1; }
class C6 extends (class { static q = 1; }) { static r = super.q; static { super.q = 2; super.q++; super["q"] += 3; const v = super.q = 4; super.f(); super.f`a`; [super.q] = [1]; } }
''',
    'private names': '''export class X { static #a = 1; static b = X.#a++; c = (() => this.#d)(); #d = a?.b ?? 2; static *#g() { yield 1; } }
for (let i = 0; i < 3; i++) (class { static #z = i; [i++] = 1; static m() { return this.#z; } });
while (1) class W { static x = 1; #y; }
if (q) class V { static x = 1; }
class N { #a; f() { delete this.#a; this.#nope; class I { #b; g(n) { n.#a = this.#b; f().#a(); this.#b.c(); f().#a`x`; (this.#a)++; return -n.#a--; } } } }
label: class L { static x = 1; }
switch (1) { case 1: class S { static x = 1; } }
class T { 'constructor' = 1; #constructor = 2; #dup = 1; #dup = 2; }
class M { x = 1; /* a */ static y = 2 /* b */; // c
  /** doc */ z = () => { this; } }
abstract class Ab { abstract q; declare w; x!: number; y?: string = "a"; }
export default class G<T> { static a: number = 1; b?: T; }
''',
    'field comments': '''/*0*/ class /*1*/ A /*2*/ extends /*3*/ B /*4*/ { // 5
    /*6*/ static /*7*/ x /*8*/ = /*9*/ 1 /*10*/; // 11
    /*12*/ y /*13*/ = /*14*/ 2 /*15*/; // 16
    /*17*/ #z /*18*/ = /*19*/ 3 /*20*/; // 21
    // 22
    static /*23*/ { /*24*/ foo(); /*25*/ } // 26
    // 27
    #m(/*28*/ a /*29*/) /*30*/ { /*31*/ return /*32*/ this /*33*/ . /*34*/ #z /*35*/ (/*36*/ a /*37*/) /*38*/; } // 39
    /*40*/ [/*41*/ k() /*42*/] /*43*/ = /*44*/ 4 /*45*/; // 46
    // 47
    static /*48*/ #s /*49*/ = /*50*/ 5 /*51*/; // 52
    /*53*/ accessor /*54*/ v /*55*/ = /*56*/ 6 /*57*/; // 58
    /** doc */
    n() {
        /*60*/ this /*61*/ . /*62*/ #z /*63*/ = /*64*/ 1 /*65*/; // 66
        // 67
        A.#s++; // 68
        // 69
        o.#m(1); // 70
        return /*71*/ #z /*72*/ in /*73*/ o /*74*/;
    }
    // 75
} // 76
// 77
/*78*/ let /*79*/ C /*80*/ = /*81*/ class /*82*/ { /*83*/
    // 84
    static a = 1; // 85
    /*86*/ static /*87*/ { /*88*/ this; } // 89
    /*90*/ #q = 1; // 91
} /*92*/; // 93
class D {
    // a
    constructor(/*1*/ public /*2*/ p, /*4*/ readonly q = 2 /*5*/) { // 6
        // 7
        super(); // 8
        // 9
        x();
        // 10
    } // 11
    // 12
    r = 1; // 13
}
class E extends F {
    r = 1;
    constructor() {
        // before
        "use strict";
        // more
        a();

        super(); // s
        // after
    }
}
export default class /*1*/ { /*2*/ static x = 1; /*3*/ } // 4
// end
''',
    'fields and modules': '''import { a, b as B2 } from "x";
export class X { static s = a; static t = B2; #p = a(); static self = X.s; static { X.t = 1; } [a] = 1; }
export let v = 1;
class Y { static #c = v++; m() { v = Y.#c; Y.#c += v; [v, Y.#c] = [1, 2]; } }
export { Y, Y as Z };
export default class { static q = v; #z = a; }
export const W = class { static w = W; #n = 1; };
namespace N { export class Q { static r = Q.name; #g = Q; } export const z = class { static #i = z; }; }
enum En { A = 1 }
class U { static [En.A] = En.A; static e = En.A; }
''',
    'field scopes': '''let _a, _C_x, _b;
class C { #x = 1; static #y = this; m() { const f = () => { this.#x++; return o().#x++ + --o().#x; }; function g() { return class { #x = 2; static { let _a; } }; } } }
class C { #x; #x_1; }
const o1 = { a: class { #k = 1; }, m() { return { b: class { static #k = 2; static l = this.#k; } }; } };
(class { #f = 1; g = class { #f = 2; static { this; } }; });
function outer() { class In { static p = 1; #q = arguments; } var z = class { static p = 1; }; return class Named { static p = Named; }; }
const arrow = () => class { static p = 1; #z; };
export default (class { static x = 1; });
class G1 { static a = 1; static b = () => { this.a ??= 2; this.a?.c; return this.a ** 2; }; c = this.a ?? b()?.d; static #e = 1_000; f() { G1.#e ??= f(); G1.#e **= 2; return G1.#e?.x; } }
class Obj { a = { b: this, c() { return this; } }; static a = { b: this, c() { return this; }, d: () => this, get [this.x]() { return 1; } }; }
class K1 { static f = function () { return this; }; static g = class { x = this; static y = this; [this.z] = 1; }; }
class Gen { static *#g() { yield* this.#g(); } static get #v() { return 1; } static set #v(v) { } static r = this.#v++ + (this.#v += 2); h() { new Gen.#g(); Gen.#g?.(); typeof Gen.#v; } }
''',
    'classes in loops': '''const made = [];
for (let i = 0; i < 3; i++) made.push(class { [key(i)] = i; static #n = i; static own = this.#n; get() { return i; } });
for (const k of keys) { class L { [k] = 1; #p = k; static [k + "s"] = 2; } made.push(L, class { #p = k; accessor q = 1; accessor [k] = 2; }); }
for (const k in o) made.push(class E { [k] = E; #z = E; });
while (next()) { const f = () => class { [key(0)] = 1; }; function g() { return class { [key(1)] = 1; static s = 2; }; } }
do made.push(class { [key(2)] = 1; }); while (next());
for (let f = class { static a = 1; }; f; f = class { static [key(3)] = 1; }) { }
''',
    'names of classes': '''let v1 = class { static #a; }, { v2 = class { static a = 1; } } = o, [v3 = class { static { } }] = [];
v1 = class { static a = 1; }; v1 ??= class { static a = 1; }; v1 &&= (class { static a = 1; }); v1.x = class { static a = 1; #b; }; v1["y"] = class { static a = 1; #b; };
({ v1 = class { static a = 1; } } = o); [v1 = class { static a = 1; }] = []; ({ q: v1 = class { static a = 1; } } = o);
o = { v4: class { static a = 1; }, "v-5": class { static #a = 1; }, 6: class { static a = 1; }, [`v7`]: class { static a = 1; }, [v()]: class { static a = 1; }, get g() { return class { static a = 1; }; } };
class H { x = class { static a = 1; }; static y = class { static a = 1; }; #z = class { static a = 1; }; "s t" = class { static a = 1; }; [k()] = class { static a = 1; }; static accessor w = class { static a = 1; }; }
function p1(a = class { static a = 1; }, { b = class { static a = 1; } }) { }
const v8 = class V { static a = 1; }, v9 = class { a = 1; }, v10 = class { static m() { } }, v11 = [class { static a = 1; }], v12 = (0, class { static a = 1; });
''',
    'class members': '''abstract class A<T> { declare a: 1; abstract b; c?; d!: number; readonly e = 1; protected static f?: T; [k: string]: any; m(): void; m(x?) { } abstract n(); static override g = 2; private accessor h: T; declare static i; }
class B { #o: any; #n = null; t() { this.#o?.b; this.#o?.b.c?.(this.#n); this.#o?.(); this.#o.b?.(1); this.#o?.[this.#n]; delete this.#o?.b; (this.#o)?.b(); this.#n ?? this.#o ?? 1; this.#n ||= this.#o &&= 2; this.#o.p ??= this.#n; this.#o.q **= 2; this.#o[this.#n]++; this.#n **= this.#o ** 2; } }
const o = { __proto__: class { static a = 1; }, "__proto__": class { static a = 1; }, ["__proto__"]: class { static a = 1; } };
class D extends (a, b) { static x = super.y(1, 2)?.z; static { super[a]++; --super.b; [super.a, super["b"]] = [1, 2]; ({ a: super.c } = {}); super.x ||= 1; super.x &&= super.y; } }
class E { static { var a = 1; let b = 2; function c() { return this; } class d { static e = this; } } static { } static { return; } }
class F { static #a() { return 1; } static #b = F.#a(); static get #c() { return F; } static d = F.#c.#c.#a(); static [F.name] = 1; }
class G { constructor(private a, public b = this.a) { if (a) return; } x = this.a; ["y"] = this.b; }
class H extends G { constructor() { const a = 1; if (a) { super(a); } } x = 1; }
class I extends G { constructor() { a(); try { b(); super(a); c(); } catch { } d(); } x = 1; }
class J extends G { x = 1; constructor(); constructor(a?) { super(a), b(); } }
class K extends G { x = 1; constructor(public z) { "a"; "b"; super(1); /* c */ } }
type T1 = 1; interface I1 { } class L { static x: T1 = <any>1; static y = <I1>{}; z = (1 as any)!; }
''',
    'classes in other syntax': '''let x = [class { static a = 1; }, class A { static a = A; }], y = f(class { static a = 1; }), z = new (class { static a = 1; })(), w = (class { static a = 1; }).a, v = class { static a = 1; }.a;
export const fn = () => class { static a = 1; #b = 2; }, fn2 = () => { return class { static a = 1; #b = 2; }; }, fn3 = () => (class { static a = 1; }, 1);
const t = cond ? class { static a = 1; } : class B { static b = B; #c = B; };
class M extends class { static a = 1; } { static b = super.a; }
class N extends class O extends mix(class { static a = 1; }) { static b = super.a; #c = super.d; } { }
if (x) class P { static a = 1; } else class Q { #a = 1; }
for (const c of [class { static a = 1; }]) { }
for (var i = class { static a = 1; }.a; i < 3; i++) { }
function* g() { class R { [yield 1] = yield 2; static [yield 3] = 4; } }
function d(a = class { static x = this; #y = 1; }, b = () => class { static z = 1; }) { return class { static q = arguments; }; }
class S { static a = 1; static get b() { return class { static c = 1; }; } ["x" + class { static d = 1; }.d]() { } static ["y"] = class { static e = 1; }; }
class U { a = 1; "b" = 2; 3 = 4; [`c`] = 5; [6] = 7; [-1] = 8; [Symbol.iterator] = 9; [`d${1}`] = 10; ["e"]; [a.b]; [f()]; static 1n = 2; "constructor" = 3; }
var self = class self { static self = self; static m = () => self; }, { q } = class { static q = 1; };
(class { static a = 1; }); (class { #a = 1; }); (class { a = 1; });
switch (class { static a = 1; }) { case class { static b = 1; }: class Y { static c = 1; } break; default: let z1 = class { #d = 1; }; }
throw class { static a = 1; };
''',
    'field lines': '''class A {
    static x = 1

    static y =
        2;
    a = {
        b: 1,
        c: () => {
            return this;
        }
    };

    b = [
        1,
        2
    ]
    c = function () {
        // hi
    }
    #d = `
    ${this.a}
    `;
    static #e = class {
        static f = 1;
        g = 2;
    };
    static {
        // only comment
    }
    static {

        a();

        b();
    }
    m() {
        return this
            .#d
            .length;
    }
    n() { return this.#d = 1, this.#d += 2, (this.#d) = 3, void (this.#d = 1), !(this.#d++), typeof this.#d--, `${this.#d++}`, { a: this.#d }, new this.#d.x(this.#d), await1(this.#d), this.#d ? this.#d : this.#d; }
}
const B = class
{
    static x = 1;

    // c
    y = 2;
}
const C = class Foo extends Bar {
    static x = 1; y = 2;
};
foo(class {
    static x = 1;
}, class {
    static [x] = 1;
    #y;
});
export default class extends A { static x = super.x; static y = class { static z = 1; }; #q = 1; }
''',
    'decorated classes': '''// lead
@dec class A { }
/*1*/ @dec /*2*/ @dec2(1) /*3*/ class /*4*/ B /*5*/ extends /*6*/ A /*7*/ { /*8*/ } // 9
@(a.b) @a.b.c @a.b() @(a.b as any) @((a.b)) @(a["b"]) @(a().b) @(() => { }) class C { }
export @dec class D { }
@dec export class E { static x = 1; }
abstract class F { @dec abstract x; @dec declare y; @dec z; }
const G = @dec class { }, H = @dec class I { m() { return I; } }, J = (@dec class { static x = 1; }), K = class { @dec x; };
let o = { L: @dec class { }, "m n": @dec class { }, [k()]: @dec class { }, [`p`]: class { @dec static x = 1; }, "": @dec class { }, q: class { @dec m() { } } };
G ||= @dec class { }; (G) = @dec class { static { this; } };
function f(p = @dec class { }, { q = @dec class { @dec r; } } = {}) { return @dec class { }; }
@dec class M extends (class { }) { }
@dec class N extends (() => { }) { }
@dec class O extends null { @dec x; }
class P extends null { @dec x; }
class Q extends o.x<any> implements I { @dec m() { super.m(); } }
@dec class R { static self = R; m() { return R; } static n() { return new R(); } @R.dec x = R; [R.y] = 1; }
foo(@dec class { }, class { @dec static x; });
@dec class S { constructor(public a, private b = 1) { } }
@dec class T extends A { constructor(public a) { "use strict"; foo(); super(a); bar(); } @dec x = 1; }
{ @dec class U { } new U(); }
if (a) { @dec class V { } }
switch (a) { case 1: @dec class W { } }
namespace X { export @dec class Y { } export class Z { @dec x; } @dec class Q1 { } }
@dec export default class AA { @dec x = 1; }
// end
''',
    'fields next to a decorated class': 'class A { static readonly x = 1; static y = 2; readonly z = 3; static readonly [k()] = 4; private static m() { } }\n@dec class B { }\n',
    'decorated members': '''export class A {
    // 1
    @dec x = 1; // 2
    @dec static y = 2;
    @dec #z = 3;
    @dec static #w = 4;
    @dec accessor a = 5;
    @dec static accessor b = 6;
    @dec accessor #c = 7;
    @dec static accessor #d = 8;
    /** m */
    @dec m(a, b = a) { return this; }
    @dec static n() { return this; }
    @dec #o() { }
    @dec static *#p() { yield this; }
    @dec get q() { return this.#z; }
    @dec set q(v) { this.#z = v; }
    @dec static get r() { return 1; }
    @dec get #s() { return 1; }
    @dec set #s(v) { }
    @dec static set #t(v) { }
}
class B extends A {
    @dec "a b" = 1; @dec 5 = 2; @dec ["c"] = 3; @dec [`d`] = 4; @dec [6] = 5; @dec [k()] = 6; @dec static [k2()] = 7; @dec [k3()]() { } @dec get [k4()]() { return 1; } @dec accessor [k5()] = 8; @dec "q"() { }
    y = 1; #u = 2; [k6()] = 3; static v = 4; static { super.x; this.y; super.m(); super.x = 1; super[k()]++; v = super.x += 2; super.f`a`; [super.x] = [1]; ({ a: super["y"] } = b); }
    static w = super.x + this.v;
    constructor(readonly p) { foo(); super(); bar(); }
}
class C extends A { @dec x = 1; }
class D { @dec m() { } }
class E { @dec static m() { } static x = 1; static { } @dec static y; static #z = 1; }
class F { @dec m() { } a = 1; constructor() { "use strict"; use(); } }
class G extends A { @dec m() { } constructor() { try { super(); } catch { } } }
class H { @dec a; b = 1; @dec c = 2; d; }
class I { @(this.x) a; [this.y] = 1; @(super.x) @(this.a.b) b; }
class J { x = class { @dec y = 1; }; @dec z = @dec class { }; @dec static w = class { static a = 1; }; }
class K { @dec x = a ?? b; @dec y = c?.d; @dec [a?.b] = a ||= b; @a?.b z; }
class L { @dec constructor() { } m(@dec a) { } @dec static { } }
class M { @dec @dec2
    x = 1;

    @dec
    y() {
    }
}
class N { @dec default; @dec "constructor"() { } @dec $a; @dec _b; @dec \\u0061c; @dec "d-e"; }
class O { @dec x; @dec x; @dec static x; @dec get y() { return 1; } @dec y() { } }
''',
    'decorated default export': '''// 1
@dec /*2*/ export /*3*/ default /*4*/ class /*5*/ { // 6
    /*7*/ static { this; } // 8
    /*9*/ @dec /*10*/ @(/*11*/ dec /*12*/) /*13*/ x /*14*/ = /*15*/ 1 /*16*/; // 17
    // 18
    @dec // 19
    // 20
    static /*21*/ m(/*22*/ @dec /*23*/ a /*24*/) /*25*/ { /*26*/ } // 27
    /** 28 */
    @dec /*29*/ accessor /*30*/ y /*31*/ = /*32*/ 2 /*33*/; // 34
    // 35
    @dec get /*36*/ #z() { return 1; } // 37
    // 38
    @dec /*39*/ static /*40*/ accessor /*41*/ #w /*42*/ = /*43*/ 3 /*44*/; // 45
    /*46*/ @dec /*47*/ [/*48*/ k() /*49*/] /*50*/ () { } // 51
    /*52*/ constructor(/*53*/ private /*54*/ q /*55*/ = 1) { /*56*/ } // 57
    // 58
} // 59
// 60
''',
    'members of default export': 'import { a } from "a"; import * as b from "b"; import dec from "c";\nexport default class { @dec x = a; @b.dec static y = b.c; m() { return a; } }\nexport { D, D as D2 }; @dec class D { static x = a(); @a y = D; }\n@dec class E extends a { static { super.x = b; } }\nexport @dec class F { @b.c(a) static #x = F; } F.y; export let { G = @dec class { } } = {};\n',
    'decorated classes and members': '''let _classThis, _a, _metadata;
@dec class A {
    @dec x = 1; @dec static y = this; @dec #z = 3; @dec static #w = A.#w; @dec accessor a = 5; @dec static accessor b = 6; @dec accessor #c = 7; @dec static accessor #d = 8;
    @dec m() { return A; } @dec static n() { return this; } @dec #o() { return A.#w; } @dec static #p() { return this.#w; } @dec static get #r() { return this; } @dec static set #r(v) { this; }
    static #e = 1; static #f = 2; static #h() { return A.#e++; } #i = A.#e; static get j() { return A.#h() + #e in A; }
    static { this.#e = 1; A.#f += 2; [A.#e] = [1]; A.#h?.(); }
}
@dec class B extends A { static { super.x; super.y = 1; super.m(1); super["z"]--; } static a = super.x; static b = () => super.f(this); m() { return super.m(); } @dec c = super.x; }
@dec class C { static { super.x; super.f(); super.f(this); super.f`${this}`; super.x = 1; } static a = super.b; }
const D = @dec class { static #a = 1; static b = this.#a; @dec #c = 1; };
@dec class E { static #a = 1; #a1 = 2; b() { return class F { static #a = 3; @dec #b = E; c() { return E.#a1 + F.#b; } }; } }
@dec class G { x = 1; [k()] = 2; static [k2()] = 3; @dec [k3()] = 4; static { } "q" = 5; }
class H { @dec static m() { return @dec class { @dec n; static { this; } }; } @dec x = @dec class I { @dec y = I; }; }
@dec class J { @(@dec class { }) x; @(class { @dec y; }) z; }
for (const i of a) { @dec class K { static x = i; #y = i; } const L = class { @dec static x = () => i; }; }
@dec class M { @dec y; constructor() { return M; } }
@dec class N extends M { #a; @dec b; c = this.#a; }
@dec class O { accessor [k2()] = 2; }
''',
    'static accessors of decorated classes': '''let _a;
@dec class A { static accessor #a = 1; static accessor b = this; accessor #c = A.#a; static m() { return A.#a++ + this.b; } static { A.#a += 2; [A.#a] = [1]; } }
@dec class B { static accessor [k()] = 1; accessor [k2()] = 2; static accessor "c d" = class { static x = 1; }; }
const C = @dec class { static accessor a = 1; #b = 2; static accessor #a = this; };
let o = { D: @dec class extends A { static accessor a = super.b; @dec static accessor b = 1; } };
''',
}

# Compared for the targets that lack async functions or async generators, and the first one that has both.
ASYNC_SAMPLES = {
    'async functions': '''// lead
async function f1() { }
async function f2(a, b) { await a; return await b; }
export async function f3(a = 1, { b, c: [d] } = {}, ...rest) { await a; }
async function f4({ a }, b, c = 2, d) { "use strict"; await a; }
async function f5([a], [b]) { return a; }
async function f6(...rest) {
    // first
    await rest;
    // last
}
export default async function (a) { return this; }
const e1 = async function () { await 1; }, e2 = async function named(a, b = 2) { await named; };
const a1 = async () => await 1, a2 = async x => x, a3 = async (x) => { await x; }, a4 = async (x, y = 1, ...z) => [x, y, z], a5 = async ({ x }, y) => ({ x }), a6 = async (...z) => { };
const a7 = async (x = await1) => { }, a8 = async () => ({}), a9 = async (a, [b], c) => { b; };
function outer() { const g = async () => { await this; }; return async () => this; }
async function nested() { const g = async () => { await this; async function h() { await 1; } }; await g(); }
await1(async () => { });
(async () => { await 1; })();
let _a, a_1, args_1; async (a, b = 1) => { };
''',
    'awaited expressions': '''async function f(x, y) {
    await x + await y; (await x).y; (await x)(); await x.y; -await x; !(await x); await (x, y); await (await x); typeof await x; x = await y; x ? await x : await y;
    const { a = await x, [await y]: b } = await x; [await x, ...await y]; ({ a: await x, b: await y }); `${await x}`; x[await y]; new (await x)(); await x ? 1 : 2; (await x) ** 2; x ** await y; x ?? await y; x?.[await y]; (await x)?.y; await x?.y; x.y ??= await y; x &&= await y;
    for (const a of await x) await a; for (const k in await x) { } for (let i = await x; i < await y; i += await x) { } while (await x) await y; do { await x; } while (await y); if (await x) await y; else await x;
    switch (await x) { case await y: await x; default: await y; } try { await x; } catch (e) { await e; } finally { await y; } throw await x; label: await x; await x, await y; await x as any; (await x as any).y; <any>await x; (await x)!;
    return (await x) || (await y) && !await x;
}
''',
    'variables that hide parameters': '''async function f(x, y, z) { var x; var y = 1, w = 2, x = 3; var { z } = y; var [q, { z: x = 1, y }, ...z] = w; { var x = await 1; } }
async function g(x, y) { for (var x = 0, y = 1; x < 1; x++) { } for (var x of y) { } for (var x in y) { } for (var { x } of y) await x; for (var [y = 1, , ...x] of y) { } for (var x; ;) { var y; } if (x) var x; else var y = 1; label: var x = 1; }
async function h(x) { try { } catch (x) { var x = 1; } try { } catch ({ x, y }) { var x; } try { } catch { var x = 2; } switch (x) { case 1: var x = 3; } do var x = 4; while (x); let y = () => { var x; }; function k() { var x = 1; } }
async function i({ x, y: [y] }, z = 1) { var x = 1, z; var { a, b: x = await 2, "c": y, [await z]: z, b } = x; let q = 1; const r = 1; }
const j = async (x) => { var x = x || 1; }, k = async (x) => { /*1*/ var /*2*/ x /*3*/ = /*4*/ 1 /*5*/; /*6*/ }; // 7
''',
    'arguments': '''function f() { const a = async () => { arguments; }; const b = async () => arguments[0]; async () => { }; return () => async () => arguments; }
async function g() { arguments; const h = async () => arguments; const { arguments: a } = { arguments: 1 }; x.arguments; arguments.length; }
function h() { return async (a = arguments[0]) => { await arguments; }; }
class A { m() { return async () => arguments; } async n() { return () => arguments; } constructor() { async () => arguments; } get x() { return async () => arguments; } o = async () => 1; }
const o = { async m(a, b = 1) { return arguments; }, f: async function () { return { arguments }; }, g: async () => { arguments; } };
function outer() { function inner() { return arguments; } return async () => { function i2() { return arguments; } await i2(); }; }
let arguments_1; async function z() { return arguments; }
''',
    'super': '''class A extends B {
    async m() { super.a; super.b(); super.b(1, await super.c()); super["d"]; super["d"](1); super[await 1]; const f = () => super.e; const g = async () => { super.g(); }; }
    async n(x = super.q) { super.a = 1; super.a++; --super["b"]; super["c"] = super.d; ({ a: super.e, b: [super.f] } = {}); [super.g, super["h"]] = []; super[super.a](); }
    async o() { super.a(); class C extends B { async p() { super.b(); } q() { super.c; } } const o = { async r() { super.d(); } }; function f() { return this; } }
    p() { return async () => super.a(); }
    q() { return async () => { super["a"](); super.b = 1; }; }
    get r() { return async () => await super.r; }
    set s(v) { (async () => { super.s = v; })(); }
    constructor() { super(); async () => super.a; }
    static async t() { return super.t(); }
    async "u v"() { await super.x`y`; }
    async [super.z]() { super?.a; super.a?.b; super.a ??= 1; super.a **= 2; }
    async *g() { yield super.a(); yield super["b"]; const f = async () => super.c(); }
    async *h(x = super.a) { super.a = 1; super["b"]++; }
    async e() { }
    async k() { return super.a; }
}
let _super; ({ async a() { return super.x; }, async b() { return super["x"]; } });
''',
    'classes': '''const p = async () => { }, key = "k";
export class A {
    static a = async () => this; static b = async () => await A.a; static #c = async () => { await this; }; d = async () => this; #e = async (x) => { await this.#e; };
    static { (async () => { await 1; arguments; })(); const f = async () => this; }
    async #m(a, b = 1) { await this.#m(a); } static async #n() { await this.#n(); } async *#o() { yield this.#o; }
    async [key]() { } async 1() { } async "x"() { } static async s() { return class { async t() { await this; } }; }
    constructor(public x = async () => 1) { (async () => { await this.x; })(); }
    accessor y = async () => { await this; };
}
export default class extends (class { async m() { } }) { async n() { await 1; } }
const o = { async a() { }, async *b() { }, [key]: async () => { }, async [key + 1]() { }, async 2() { }, get c() { return async () => this; } };
abstract class T { abstract async x(); async y?(): Promise<void>; async z(this: T, a?: number): Promise<number> { return a!; } }
''',
    'async generators': '''async function* g1() { yield 1; yield; yield await 2; yield* g1(); await 3; return 4; }
async function* g2(a, b = 1) { return; }
export async function* g3({ a }, ...b) { const x = yield a; const y = yield* b; return await x; }
export default async function* () { yield this; }
const g4 = async function* () { yield 1; }, g5 = async function* named() { yield named; (yield 1).x; (yield) + (yield* a); };
const o = { async *a() { yield 1; }, async *"b"() { }, async *[c]() { }, async *1(a = 1) { } };
class A { async *a() { yield* this.a(); } static async *b() { yield arguments; } async *[c]() { yield 1; } async *"d"() { yield 2; } }
async function* g6() { "use strict"; function* h() { yield 1; return 2; } const f = async () => { await 1; return 2; }; const k = () => { return 3; }; async function* l() { yield 4; } }
function* g7() { yield 1; return async () => { await 2; }; }
async function* g8() {
    // a
    yield /*1*/ 1 /*2*/; // b
    /*3*/ await /*4*/ x /*5*/; // c
    /*6*/ return /*7*/ y /*8*/; // d
}
let g1_1; async function* e() { }
''',
    'for await': '''async function f(xs, o) {
    for await (const x of xs) { x; }
    for await (const x of xs) x;
    for await (x of xs.y) { }
    for await (o.x of f()) await o;
    for await (const { a, b: [c = await 1] } of xs) { continue; }
    for await ({ a: o.a, b } of xs) { break; }
    for await (var y of [1, 2]) for await (let z of y) { z; }
    while (1) { for await (const x of xs) { } }
    for (const x of xs) for await (const y of x) { }
    outer: for await (const x of xs) { inner: for await (const y of x) { continue outer; } }
    a: b: for await (const x of (xs as any)) { break a; }
    c: for (const x of xs) { await x; }
    if (xs) for await (const x of xs) { } else for await (const x of o) { }
    const g = async () => { for await (const x of xs) { await x; } }, h = () => { for (const x of xs) { } };
}
async function* g(xs) { for await (const x of xs) { yield x; } l: for await (const x of xs) yield* x; }
const k = async (e = 1) => { let e_1, _a; for await (const e of k()) { } };
for await (const x of g([])) { await x; }
top: for await (const x of g([])) { }
class A { async m() { for await (const x of this.#n()) { super.m(x); } } async *#n() { for await (const x of []) { yield x; } } }
''',
    'async comments and lines': '''/*1*/ async /*2*/ function /*3*/ f /*4*/ ( /*5*/ a /*6*/ , /*7*/ b /*8*/ = /*9*/ 1 /*10*/ ) /*11*/ { /*12*/ await /*13*/ a /*14*/ ; /*15*/ } /*16*/ // 17
/*1*/ const /*2*/ g /*3*/ = /*4*/ async /*5*/ ( /*6*/ a /*7*/ ) /*8*/ => /*9*/ await /*10*/ a /*11*/ ; // 12
/** doc */
export async function h() {
    // a

    // b
    await f(
        1,
        2
    ); // c
    return {
        // d
        a: await g(1)
    };
    // e
}
const i = async () =>
    // a
    await 1;
const j = async () => (
    // a
    await 1
);
class A {
    /** doc */
    async m() { // a
        await 1; // b
    } // c
    /*1*/ async /*2*/ * /*3*/ n /*4*/ ( /*5*/ ) /*6*/ { /*7*/ yield /*8*/ 1 /*9*/ ; /*10*/ } /*11*/ // 12
    // d
    static /*1*/ async /*2*/ o /*3*/ ( /*4*/ a /*5*/ ) /*6*/ { /*7*/ return /*8*/ super.x( /*9*/ a /*10*/ ) /*11*/ ; } // 12
}
async function k(xs) {
    // a
    for await (const x of xs) { // b
        // c
        x; // d
        // e
    } // f
    /*1*/ for /*2*/ await /*3*/ ( /*4*/ const /*5*/ x /*6*/ of /*7*/ xs /*8*/ ) /*9*/ { /*10*/ x /*11*/ ; /*12*/ } /*13*/ // 14
    // g
    l: /*1*/ for await (const x of xs) /*2*/ x; // 3
    // h
}
async function l() { }
async function m() {
}
async function n() { return 1; }
async function o() {
    return 1; }
''',
    'async modules': '''import d, { a, b as c } from "x";
import * as n from "y";
export async function f(x = a) { await c(x); await d; f(); }
export const g = async () => { await a; n.b(await c()); }, h = async function () { await g(); };
export let v = 1; async function k() { v = await a; v++; ({ v } = await a); var w = await import("z"); }
export { k, k as kk };
export default async () => { await f(); };
export async function* gen() { yield a; for await (v of gen()) { } }
namespace N { export async function f() { await g(); } export const x = async () => await f(); }
enum E { A = 1 } async function e() { return await E.A; }
await f();
''',
    'async code and spread': '''async function f({ a, ...b }, ...c) { const { d, ...e } = await a; ({ a, ...b } = await { ...b, a: await c }); return { ...await e }; }
const g = async ({ a, ...b }) => ({ ...b }), h = async (x, { ...y } = {}) => { var { x, ...y } = y; };
async function* i(a, { b, ...c }) { yield { ...a, ...yield c }; for await (const { d, ...e } of a) { e; } for await ({ a, ...c } of b) { } }
class A extends B { async m({ a, ...b }) { ({ a: super.x, ...super.y } = await b); return { ...super.z }; } async *n({ ...a }) { yield { ...super.q }; } }
export const { p, ...q } = await f({}); for await (const { r, ...s } of i()) { }
''',
    'decorators, async code and spread': '''class A extends B { @dec async m({ a, ...b }, ...c) { await super.m({ ...b }); return async () => [this, arguments]; } @dec async #p(x = 1) { return await this.#p(x); } @dec static async *g() { yield* super.g(); } @(await k) x = async () => ({ ...this }); @dec accessor y = async ({ a, ...b }) => b; }
@dec class C extends B { static async s() { return await super.s(); } static f = async () => await this.s(); static #q = async ({ ...a }) => { await a; }; static { (async () => { await super.s({ ...this }); })(); } @dec({ ...a }) async [k()]() { for await (const { b, ...c } of this) { c; } } }
export async function f(x) { @dec({ ...x }) class D { @(await x) m() { } static p = x; } return await new D(); }
export default @dec class { @dec async m() { return arguments; } }
''',
    'async mixed with other rewrites': '''async function f(a = b() ?? 1, { c } = d?.()) { a ??= await b?.(); await a?.b(await c) ** 2; try { } catch { await a; } return (await a)?.[await b] ?? 1_000; }
const g = async (a = b() ?? 1) => a, h = async () => (await a())?.b ?? 2, i = async () => await a() ** 2, j = async (x) => { x().y **= 2; };
class A { #a = 1; static s = 1; async m() { this.#a ??= await 1; await this.#a++; super.x ??= await 1; super.x **= 2; super.m?.(1); } static { await1(async () => { this.s ??= 1; }); } }
async function* k(a = b() ?? 1) { yield a?.b ?? (yield 1); for await (const x of a?.b ?? []) { x.y ||= 1; } a().b **= yield 2; }
async function l() { const C = class { static x = 1; #y = 2; async z() { return await this.#y; } }; for (const i of []) { class D { static p = async () => i; } } }
''',
}
# tsc crashes on this for ESNext without `useDefineForClassFields`.
PANICS = {'static accessors of decorated classes'}

# Compared with `--experimentalDecorators`, for every target and with fields assigned and defined.
LEGACY_SAMPLES = {
    'legacy: static names in decorators': '''declare var dec: any;
class A { static #p = 1; @(dec(A.#p)) m() {} }
@dec export class Example { static x() { return Example.y } }
export namespace Example { export const y = 1; }
class Z { static m(v: number) {} @dec y; static set q(v: number) {} constructor(@dec v: number) {} }
''',
    'legacy: class merged with a namespace': '''declare var dec: any;
class Z { static m(v: number) {} @dec y; static set q(v: number) {} static set r(v) {}  static n(v) {} static get z() { return 1 }}
@dec class Y { static m(v: number) {} static set q(v: number) {} static set r(v) {}  static n(v) {} static get z() { return 1 }}
''',
    'legacy: setters and accessors': '''declare var dec: any;
class C1 { #x; @dec((x: C1) => x.#x) y() {} }
class C2 { static #p = 1; @(dec(C2.#p)) m() {} }
class C3 { static #p = 1; @(dec(C2)) m() {} }
class C4 { static #p = 1; @(dec((a) => a.#p)) m() {} @dec static q() {} }
class C5 { #p = 1; @(dec((a) => a.#p, C5)) m() {} }
''',
    'legacy: private names in decorators': '''declare var dec: any;
@dec class C1 { #x; @dec((x: C1) => x.#x) y() {} }
@dec export class C2 { static #p = 1; @(dec(C2.#p)) m() {} }
export class C3 { static #p = 1; @(dec(C3.#p)) static m() {} }
export default class C4 { static #p = 1; @(dec(C4.#p)) m() { return C4 } @dec static q() {} }
@dec class C5 { static r = C5; @(dec((a) => a.r, C5)) m() {} }
@dec class C6 extends C5 { static r = super.r; static { this.r; super.r } @dec static accessor z = 1 }
{ @dec class C7 { @dec ["a" + 1] = 1; @dec static [`b`]; @dec get x() { return 1 } set x(@dec v) {} } }
export abstract class C8 { @dec abstract x: number; @dec declare y: string; @dec m?(): void; constructor(@dec private a, @dec public b = 1) { } }
function f() { @dec class A { [f()]() { return A } } return A }
''',
    'legacy: names, order and comments': '''import { a, dec } from "x";
/*1*/ @dec /*2*/ @dec(1) /*3*/ export /*4*/ class /*5*/ A /*6*/ extends /*7*/ a.B<any> /*8*/ { // 9
    // 10
    /*11*/ @dec /*12*/ x /*13*/ = /*14*/ 1 /*15*/; // 16
    /** 17 */
    @dec @(/*18*/ dec /*19*/) static /*20*/ m(/*21*/ @dec /*22*/ a /*23*/, @dec @a({ ...a }) b = a ?? 1, ...c) { return A; } // 24
    @dec "q r"() { } @dec 5() { } @dec [a.k]() { } @dec ["l"] = 1; @dec [`t`]; @dec static [a()] = A; @dec async *g() { yield* super.g(); } @dec async h() { await super.h(); }
    @dec get y() { return 1; } set y(@dec v) { } static get z() { return 1; } @dec static set z(v) { }
    @dec accessor w = 1; @dec static accessor v = this; static { this.m(1, 2); A.m; } static self = () => A;
    constructor(@dec private readonly p, @dec public q = A) { super(p); A.self; } // 25
} // 26
@dec
export default class
{
    @dec
    // 27
    x;

    @dec y;
}
@dec class C { }
export { C, C as D };
namespace N { @dec export class E { static e = E; @dec f; } @dec class F { } new F(); }
for (const i of [1]) { @dec class G { static i = i; g() { return G; } } }
function f() { @dec class H { @dec x = a?.b; } return @dec class I { @dec y; }; }
let C_1, _a; const J = class { @dec x; static y = 1; }, K = @dec class { };
abstract class L { @dec abstract x; @dec declare y: string; @dec z?(): void; @dec m(a: string): void; @dec m(a) { } constructor(@dec a); constructor(@dec b) { } }
class O { m(@(/*1*/ dec /*2*/) /*3*/ a, @dec /*4*/ (1) /*5*/ b, /*6*/ @dec.x /*7*/ c, @dec // 8
    d) { } }
@dec class M<T> { constructor(private a = 1, @dec b?: T) { "use strict"; } }
// 28
''',
}
# Compared with `--emitDecoratorMetadata` too.
METADATA_SAMPLES = {
    'metadata: kinds of types': {'main.ts': '''import { Missing, type Gone } from "./missing";
import type { AlsoGone } from "./missing";
import * as ns from "./missing";
declare var dec: any;
declare namespace Deep { namespace Er { class K {} interface I {} } class Q {} }
namespace Real { export class R {} export namespace In { export class S { @dec r: R; } } export enum E { A, B = "x" } @dec class U { constructor(r: R, s: In.S) {} } }
enum Num { A, B } enum Str { A = "a", B = `b`, C = "a" + "b" } enum Mix { A = 1, B = "b" } const enum CE { X = 1 } declare enum DE { Z } enum None {}
interface Call { (): void } interface Sub extends Call { x: number } interface New { new (): New } interface Plain { a: 1 }
type Al = string; type U1 = "a" | "b"; type U2 = 1 | "b"; type Fn = () => void; type Ar = Plain[]; type Tp = [1, 2]; type An = any; type Un = unknown; type Nv = never; type Vd = void; type Nl = null; type Ud = undefined; type VU = undefined | null; type Bo = true | false; type Sy = symbol; type Bi = 1n | 2n; type Br = string & { b: 1 }; type SN = string & number;
type Gen<T> = T[]; type Gen2<T> = T; type Gen3<T extends string> = T; type Ky = keyof Plain; type Ix = Plain["a"]; type Cd = string extends string ? number : string; type Mp = { [K in "a"]: 1 }; type Tq = typeof f; type Tl = `a${string}`; type SO = string | undefined; type En = Num | Num.A; type Cls = Base; type Arr = Array<string>; type RO = readonly string[]; type Dt = Date; type Ex = Exclude<"a" | "b", "a">; type RT = ReturnType<typeof f>; type Up = Uppercase<"a">;
function f(): number { return 1 }
class Base { } abstract class Abs { } class Gx<T> { }
interface Both { } declare var Both: { new (): Both }; interface VarNo { } declare var VarNo: number; type TV = {}; declare const TV: { new (): {} };
class A1 {
    @dec a1: Al; @dec a2: U1; @dec a3: U2; @dec a4: Fn; @dec a5: Ar; @dec a6: Tp; @dec a7: An; @dec a8: Un; @dec a9: Nv; @dec b1: Vd; @dec b2: Nl; @dec b3: Ud; @dec b4: VU; @dec b5: Bo; @dec b6: Sy; @dec b7: Bi; @dec b8: Br; @dec b9: SN;
    @dec c1: Gen<string>; @dec c2: Gen2<string>; @dec c3: Gen3<"a">; @dec c4: Ky; @dec c5: Ix; @dec c6: Cd; @dec c7: Mp; @dec c8: Tq; @dec c9: Tl; @dec d1: SO; @dec d2: En; @dec d3: Cls; @dec d4: Arr; @dec d5: RO; @dec d6: Dt; @dec d7: Ex; @dec d8: RT; @dec d9: Up;
    @dec e1: Num; @dec e2: Str; @dec e3: Mix; @dec e4: CE; @dec e5: DE; @dec e6: None; @dec e7: Num.A; @dec e8: Str.A; @dec e9: Mix.B; @dec f1: Real.E; @dec f2: Real.E.A; @dec f3: Real.E.B; @dec f4: Num.Q;
    @dec g1: Call; @dec g2: Sub; @dec g3: New; @dec g4: Plain; @dec g5: Both; @dec g6: VarNo; @dec g7: TV; @dec g8: Abs; @dec g9: Gx<string>;
    @dec h1: Missing; @dec h2: Gone; @dec h3: AlsoGone; @dec h4: ns.A; @dec h5: ns.A.B; @dec h6: ns.A.B.C; @dec h7: Nope; @dec h8: Nope.A; @dec h9: Nope.A.B.C.D; @dec i1: Deep.Er.K; @dec i2: Deep.Er.I; @dec i3: Deep.Q; @dec i4: Deep.No; @dec i5: Real.In.S; @dec i6: Real;
    @dec j1: string | null; @dec j2: null | undefined; @dec j3: Base | null; @dec j4: Base | Base; @dec j5: Nope | Nope; @dec j6: Nope.A.B | Nope.A.B; @dec j7: Nope | Oops; @dec j8: 1n | bigint; @dec j9: Base & Plain; @dec k1: unknown & string; @dec k2: any & string; @dec k3: never | string; @dec k4: never & string; @dec k5: (string); @dec k6: ("a" | ("b")); @dec k7: string extends number ? Nope : Nope; @dec k8: string extends number ? Base : Base; @dec k9: -1 | 2; @dec l1: -1n;
    @dec m1: typeof f; @dec m2: import("./missing").X; @dec m3: this; @dec m4: unique symbol; @dec m5: readonly string[]; @dec m6: keyof Plain; @dec m7: Plain["a"]; @dec m8: { a: 1 }; @dec m9: { [K in "a"]: 1 }; @dec n1: new () => Base; @dec n2: () => void; @dec n3: `a`; @dec n4: `a${string}`; @dec n5: object; @dec n6: symbol; @dec n7: [1]; @dec n8: undefined; @dec n9: | string;
    @dec o1: Date; @dec o2: Promise<string>; @dec o3: Map<string, string>; @dec o4: Partial<Base>; @dec o5: ArrayLike<string>; @dec o6: ReadonlyArray<string>; @dec o7: Function; @dec o8: Object; @dec o9: String; @dec p1: Symbol; @dec p2: BigInt; @dec p3: PropertyKey; @dec p4: Intl.Collator; @dec p5: Intl.CollatorOptions; @dec p6: Intl.No; @dec p7: HTMLElement; @dec p8: RequestMode; @dec p9: EventListener; @dec q1: Record<string, string>; @dec q2: Exclude<"a", "b">; @dec q3: Iterator<string>; @dec q4: JSON; @dec q5: WebAssembly.Module; @dec q6: PromiseLike<string>; @dec q7: Uppercase<"a">; @dec q8: ReturnType<typeof f>; @dec q9: Awaited<string>;
}
class M1<T, S extends string, N extends number | undefined, D extends Date> {
    @dec m(a: T, b: S, c: N, d: D, ...r: Base[]): T { return a }
    @dec async n<Q, T>(a: Q, b?: T, ...r: Array<Base>) { }
    @dec async o(...r: Gen<Base>): Promise<void> { } @dec *p(...r: any) { } @dec async *q(this: Base, a: string) { }
    r(@dec a, b: string): asserts b { } s(@dec a: number): a is 1 { return true } @dec t(): asserts this is Base { } @dec u(): this is Base { return true }
    @dec get v() { return 1 } set v(x: string) { } get w(): Base { return null } @dec set w(x) { } set x(@dec a: string) { } @dec get y(): Date { return null } @dec static set z(a: Base) { }
    @dec ov(a: string): void; @dec ov(a: any) { } @dec abstract abs: Base; @dec declare dc: Str; @dec #p: string; @dec static accessor ac: Base; @dec ["x" + 1]: Base; pp(@dec x: M1<T, S, N, D>) { } ["q" + 2](@dec x: string) { }
}
@dec class Self { @dec s: Self; constructor(a: Self, private b: Base, @dec c?: string) { } @dec m(s: Self): Self { return s } static q = Self }
class P1 { constructor(@dec private readonly a: Nope, b: Nope.B.C) { } }
@dec export class Ex1 { constructor(a: Ex1) { } @dec e: Ex1 }
@dec export default class { constructor(a: Base) { } @dec e: Base }
export @dec class Ex2 { constructor(a: Ex2) { } }
@dec export abstract class Ex3 { constructor(a: Nope) { } }
function outer<T>() { class Loc { } type L = Loc; @dec class In { constructor(a: Loc, b: L, c: T, d: Nope) { } @dec m(a: Nope) { @dec class W { constructor(a: Nope) { } } } n() { @dec class W { constructor(a: Nope) { } } } } const x = () => { @dec class Q { @dec a: Nope } }; { @dec class B { @dec a: Nope } } }
const ce = class { @dec a: string };
'''},
    'metadata: a program': {
        'a.ts': '''export class Service { run(): void {} }
export interface Shape { x: number }
export type Name = string;
export type Alias = Service;
export enum Color { Red, Green }
export enum Text { A = "a" }
export const enum Fast { A = 1 }
export const value = 1;
export abstract class Base<T> { v!: T }
export namespace Space { export class Inner {} export interface Only {} export enum E { A } export namespace Deep { export class Core {} } }
export declare class Ambient {}
export type Fn = (a: number) => string;
export type Union = "a" | "b";
export type Mixed = "a" | 1;
export type Maybe = Service | undefined;
export type List = number[];
export type Generic<T> = T;
export function func() {}
export default class Main {}
''',
        'b.ts': '''export { Service as Renamed, type Shape as TypeShape, Color } from "./a";
export * from "./a";
export * as all from "./a";
export type { Service as OnlyType } from "./a";
import Main from "./a";
export { Main };
''',
        'c.ts': '''import Main, { Service, Shape, Name, Alias, Color, Text, Fast, Base, Space, Ambient, Fn, Union, Mixed, Maybe, List, Generic, func } from "./a";
import * as ns from "./a";
import type { Service as TypeOnly } from "./a";
import { type Service as InlineType } from "./a";
import type * as typeSpace from "./a";
import { Renamed, TypeShape, all, OnlyType, Main as M2 } from "./b";
import { Missing } from "./missing";
import Unknown, { type Foo } from "package";
import { Cyclic } from "./d";
declare const d: any;
@d
export class One {
    constructor(a: Main, b: Service, @d c: Shape, e: Name, f: Alias, g: Color, h: Text, i: Fast, j: Base<string>, k: Space.Inner, l: Space.Only, m: Space.E, n: Space.Deep.Core) {}
    @d p1: Ambient; @d p2: Fn; @d p3: Union; @d p4: Mixed; @d p5: Maybe; @d p6: List; @d p7: Generic<number>; @d p8: typeof func;
    @d q1: ns.Service; @d q2: ns.Shape; @d q3: ns.Space.Inner; @d q4: ns.Color.Red; @d q5: Color.Red | Color.Green; @d q6: ns.Name; @d q7: ns.default;
    @d r1: TypeOnly; @d r2: InlineType; @d r3: typeSpace.Service; @d r4: Renamed; @d r5: TypeShape; @d r6: all.Service; @d r7: OnlyType; @d r8: M2; @d r9: all.Space.Inner;
    @d s1: Missing; @d s2: Unknown; @d s3: Foo; @d s4: Cyclic; @d s5: Unknown.Bar; @d s6: import("./a").Service; @d s7: Service | null; @d s8: Service & Shape;
    @d m(a: Service, ...rest: Service[]): Promise<Service> { return null!; }
    @d get x(): Service { return null!; } set x(v: Service) {}
}
''',
        'd.ts': '''import { One } from "./c";
import eq = require("./a");
import Short = eq.Service;
import Deep = eq.Space.Deep;
import type T = require("./a");
declare const d: any;
export class Cyclic { @d one: One; @d two: eq.Service; @d three: Short; @d four: Deep.Core; @d five: T.Service; }
namespace N { export class K {} export namespace P { export class Q {} } }
namespace N { export class W { @d a: K; @d b: P.Q; @d c: N.K; } }
namespace M { export class C {} export interface I {} export enum E { A } export namespace D { export class X {} } export var V: { new(): V }; export interface V {} }
import MC = M.C; import MI = M.I; import ME = M.E; import MD = M.D; import MX = MD.X; import MV = M.V; import MM = M; import MEA = M.E.A; import EI = eq.Space.Only; import EE = eq.Space.E; import EF = eq.func; import ES = eq.Alias;
import TS = T.Service;
export class Aliases { @d a: MC; @d b: MI; @d c: ME; @d e: MD.X; @d f: MX; @d g: MV; @d h: MM.C; @d i: MEA; @d j: EI; @d k: EE; @d l: typeof EF; @d m: ES; @d n: TS; @d o: ME.A; @d p: MM.D.X; }
''',
        'e.tsx': '''import React from "react";
import { Service, Shape } from "./a";
declare const d: any;
@d export default class View<P extends Shape> { @d s: Service; @d p: P; @d e: JSX.Element; @d n: React.Node; @d r(x: P): Service { return <div>{this.s}</div> as any; } }
''',
        'f.ts': '''import { Service } from "./a";
declare const d: any;
export class Late { @d a: Later; @d b: Service; @d c(x: Late): this { return this; } }
class Later {}
export = Late;
''',
        's1.ts': '''interface Array<T> { extra: T } interface Promise<T> { extra: T } interface Date { extra: 1 } interface Own { a: 1 }
declare var Own: { new(): Own };
class Global {}
declare const dd: any;
''',
        's2.ts': '''class Uses { @dd a: Global; @dd b: Own; @dd c: Date; @dd e: Promise<Global>; @dd f(x: Array<number>, y: Global): Promise<void> { return null!; } @dd g: GlobalNs.T; @dd h: GlobalNs.I; }
namespace GlobalNs { export class T {} export interface I {} }
''',
    },
    'metadata: names of the library in a script': {'main.ts': '''declare var dec: any;
type Text = "a"; class Attr { } enum Comment { A } interface Range { } type ArrayLike = 1; class PromiseLike { } class Partial { } enum RequestMode { A } type Range2 = 1; class RequestInit { } type RequestInit2 = 1; enum Pick { A } type AddEventListenerOptions = string; enum AbortSignalEventMap { A } namespace Node { export class I { } } namespace RsaKeyAlgorithm { export class I { } } class Date { } type Map = 1;
class U { @dec a: Text; @dec b: Attr; @dec c: Comment; @dec d: Range; @dec e: ArrayLike; @dec f: PromiseLike; @dec g: Partial; @dec h: RequestMode; @dec i: RequestInit; @dec j: Pick; @dec k: AddEventListenerOptions; @dec l: AbortSignalEventMap; @dec m: Node; @dec n: Node.I; @dec o: RsaKeyAlgorithm; @dec p: RsaKeyAlgorithm.I; @dec q: Date; @dec r: Map; @dec s: Comment.A }
'''},
    'metadata: types of the library': {'main.ts': 'declare var dec: any;\n' + ''.join(f'class C{i} {{ @dec m(x: {name}) {{ }} }}\n' for i, name in enumerate('''
AbstractModuleSource AggregateError AggregateErrorConstructor Array ArrayBuffer ArrayBufferConstructor ArrayBufferLike ArrayBufferTypes ArrayBufferView ArrayConstructor ArrayIterator ArrayLike
AsyncDisposable AsyncDisposableStack AsyncDisposableStackConstructor AsyncGenerator AsyncGeneratorFunction AsyncGeneratorFunctionConstructor AsyncIterable AsyncIterableIterator AsyncIterator
AsyncIteratorObject Atomics Awaited BigInt BigInt64Array BigInt64ArrayConstructor BigIntConstructor BigIntToLocaleStringOptions BigUint64Array BigUint64ArrayConstructor Boolean BooleanConstructor
BuiltinIteratorReturn CallableFunction Capitalize ClassAccessorDecoratorContext ClassAccessorDecoratorResult ClassAccessorDecoratorTarget ClassDecorator ClassDecoratorContext
ClassFieldDecoratorContext ClassGetterDecoratorContext ClassMemberDecoratorContext ClassMethodDecoratorContext ClassSetterDecoratorContext ConcatArray ConstructorParameters DataView
DataViewConstructor Date DateConstructor DecoratorContext DecoratorMetadata DecoratorMetadataObject Disposable DisposableStack DisposableStackConstructor Error ErrorConstructor ErrorOptions EvalError
EvalErrorConstructor Exclude Extract FinalizationRegistry FinalizationRegistryConstructor FlatArray Float16Array Float16ArrayConstructor Float32Array Float32ArrayConstructor Float64Array
Float64ArrayConstructor Function FunctionConstructor Generator GeneratorFunction GeneratorFunctionConstructor IArguments ImportAssertions ImportAttributes ImportCallOptions ImportMeta InstanceType
Int16Array Int16ArrayConstructor Int32Array Int32ArrayConstructor Int8Array Int8ArrayConstructor Iterable IterableIterator Iterator IteratorConstructor IteratorInput IteratorObject
IteratorObjectConstructor IteratorResult IteratorReturnResult IteratorYield IteratorYieldResult IteratorZipDefaultPadding IteratorZipKey IteratorZipKeyedInput IteratorZipKeyedResult
IteratorZipLongestOptions IteratorZipOptions IteratorZipPaddingKeys IteratorZipResult IteratorZipShortestOptions IteratorZipStrictOptions IteratorZipValue JSON Lowercase Map MapConstructor MapIterator
Math MethodDecorator NewableFunction NoInfer NonNullable Number NumberConstructor Object ObjectConstructor Omit OmitThisParameter ParameterDecorator Parameters Partial Pick Promise PromiseConstructor
PromiseConstructorLike PromiseFulfilledResult PromiseLike PromiseRejectedResult PromiseSettledResult PromiseWithResolvers PropertyDecorator PropertyDescriptor PropertyDescriptorMap PropertyKey
ProxyConstructor ProxyHandler RangeError RangeErrorConstructor RawJSONInstance Readonly ReadonlyArray ReadonlyMap ReadonlySet ReadonlySetLike Record ReferenceError ReferenceErrorConstructor RegExp
RegExpConstructor RegExpExecArray RegExpIndicesArray RegExpMatchArray RegExpStringIterator Required ReturnType Set SetConstructor SetIterator SharedArrayBuffer SharedArrayBufferConstructor String
StringConstructor StringIterator SuppressedError SuppressedErrorConstructor Symbol SymbolConstructor SyntaxError SyntaxErrorConstructor TemplateStringsArray ThisParameterType ThisType TypeError
TypeErrorConstructor TypedPropertyDescriptor URIError URIErrorConstructor Uint16Array Uint16ArrayConstructor Uint32Array Uint32ArrayConstructor Uint8Array Uint8ArrayConstructor Uint8ClampedArray
Uint8ClampedArrayConstructor Uncapitalize Uppercase WeakKey WeakKeyTypes WeakMap WeakMapConstructor WeakRef WeakRefConstructor WeakSet WeakSetConstructor
'''.split()))},
}

# Every program logs what it evaluates, so running one twice or out of order shows.
# Compared with an inline map too. They leave out what upstream turns into invalid code; see "nested loops" in RUNS.
TEMPLATE_SAMPLES = {
    'template invalid head middle and tail': r'tag`\u${a} \x${b} end\8`; tag`\u{110000}`; tag`\x41`;',
    'template module cache and collision': r'export const templateObject_1 = true; function f(){return obj.tag`ok${x}\x`;} tag`\u`;',
    'template nested tags': r'tag`a${tag`\x`}b`; tag`\x${tag`\u`}ok`;',
    'template raw and cooked': 'tag`a\\n\\t${x}b\r\nc${y}\\x`;',
}

SPREAD_SAMPLES = {
    'object spread': '''const a = { ...b }, c = { x: 1, ...b, y, z() { return { ...a }; }, get w() { return 1; }, ...f(), "q-r": 2, [k()]: 3 };
let d = { ...{ a: 1 } }, e = { ...{ a: 1 }, ...b }, f1 = { ...a ? b : c, ...(d, e) }, g = { a: { ...b }, c }, h = [{ ...a }, { b, ...c }];
({ ...a }).x; ({ ...a, b: 1 }); f({ ...a }, ...b); (() => ({ ...a }))(); const i = () => ({ x: 1, ...a });
const j = {
    // first
    a: 1, // one
    /* before */ ...b, /* after */
    // second
    c: 2,
    d,
    ...e // last
};
const k1 = { a, ...await1, /** doc */ m() { }, *o() { } } as any, l = <any>{ ...a!, ...(b as any) };
class C { static x = { ...a }; y = { ...this }; z() { return { ...super.z() }; } }
label: while ({ ...a }) { if (x) y = { ...z }; else z = { ...y, }; }
switch ({ ...a }) { case { ...b }: break; default: ({ ...c }); }
const t = `${{ ...a }}`, u = tag`${{ ...a, b }}`, v = { ...a }?.b ?? { ...c };
''',
    'declared rest': '''let { ...a } = b, { c, d: e, ...f } = b, { "g-h": g, 'i': i, 1: j, [`k`]: k, ["l"]: l, ...m } = n();
const { o = 1, p: { q } = { q: 2 }, r: [s] = t(), ...u } = v.w;
var { x: { y, ...z }, ...a1 } = b1, { c1: { ...d1 } = {}, e1 } = f1(), { g1: [h1, { i1, ...j1 }], k1 } = l1;
let [m1, { n1, ...o1 }, p1, q1 = r1(), [s1], ...t1] = u1, [{ ...v1 } = {}] = w1(), [, { ...x1 }] = y1;
let { [k()]: a2, b2, [c2]: d2, ...e2 } = f2, { [g()]: { ...h2 } } = i2, { [1n]: j2, ...k2 } = l2();
let { m2, ...m3 } = m2, { ...n2 } = n2, { o2, [o2]: p2, ...q2 } = r2;
let { s2 = [...t2], u2 } = v2, { w2 = { ...x2 } } = y2, z2 = { ...z1 };
const { a3 /* a */, // a line
    b3, ...c3 /* rest */ } /* pattern */ = /* value */ d3; // end
for (let { a, ...b } = c, i = 0; i < 1; i++) { let { d, ...e } = a; }
if (x) var { a4, ...b4 } = c4; else { let { a, ...b } = c; }
''',
    'exported rest': '''export const { a, ...b } = c;
export let { d: { e, ...f }, g = 1, ...h } = i(), [j, { ...k }] = l, m = { ...n }, { o } = p;
export var { [q()]: r, ...s } = t;
export const { ...u } = () => { const { v, ...w } = b; return { ...w }; };
export default { ...b };
export { h as i1 };
b = 1;
({ a, ...b } = c);
export function f1({ x, ...y }) { ({ x, ...b } = y); return b; }
''',
    'assigned rest': '''({ ...a } = b); ({ c, d: e.f, ...g[h] } = i); ({ a, ...b } = f()); x = { a, ...b } = c; y = ({ a, ...b } = c());
f({ a, ...b } = c, ({ ...d } = e()).x); (({ a, ...b } = c), { ...d } = e, z); z, { ...a } = b;
({ a: { b, ...c }, d = 1, "e": e, 'f-g': f, [g()]: h, ...i } = j);
[{ a, ...b }, c] = d; [a, { ...b }, c.d, e = f(), [g], ...h] = i(); [, { ...a } = {}] = b; [{ a: [{ ...b }] }] = c;
({ a: { ...b } = {} } = c); ({ a, ...a.b } = a); ({ a, ...b } = a); ({ [a]: a, ...b } = a); ({ a: b = { ...c } } = d);
({ a = [...b], c } = d); [a = { ...b }, { ...c }] = d; ({ ...a } = { ...b } = c); ({ ...{ a }.b } = c);
for ({ a, ...b } = c; { ...d } = e; { ...f } = g) { }
const h1 = () => ({ a, ...b } = c), i1 = () => { return { ...b } = c; };
/* before */ ({ a, /* rest */ ...b } = /* value */ c) /* after */; // end
if ({ ...a } = b) ({ ...a } = b); else ({ a, ...b } = (c as any));
''',
    'parameters with rest': '''function a({ b, ...c }) { return c; }
function d(e, { f, ...g } = h(), i = 1, { j, k: [l] = [] }, [m, , n = 2, ...o] = p, {} = q(), [], ...r) { "use strict"; var s; return g; }
const t = ({ u, ...v }) => v, w = ({ ...x } = {}, y = x) => ({ ...y }), z = ({ a, ...b }) => { b; };
const a1 = function* ({ b, ...c }, d) { yield* c; }, b1 = { c({ d, ...e }) { return e; }, set f({ ...g }) { }, *h({ i, ...j }) { } };
class C { constructor(public a, { b, ...c }, private d = 1) { } e({ f, ...g }) { } static set h({ ...i }) { } #j({ ...k }) { } }
class D extends C { constructor({ a, ...b }) { super(a, b); } x = 1; }
function e1({ a: { ...b }, [c()]: d }, { [e()]: f, g }, [[h], { i } = {}]) { const { ...j } = b; }
function f1(a = { ...b }, c = ({ ...d } = e)) { }
function g1(a = ({ ...b } = c), d = 1) { return a; }
// lead
function h1(/* one */ { a, ...b } /* two */, /* three */ c = /* four */ 1 /* five */, // six
    d = 2) {
    // body
    return a; // end
}
const i1 = ({ a, ...b }) => // why
    a + b, j1 = ({ ...a }) => /* c */ a;
const k1 = ({ a, ...b }: any): any => {
    return b;
};
function l1({ ...a }) { }
function m1({ ...a }) {
    function n1({ ...b }, c = a?.b ?? 1) { return b; }
}
''',
    'loops and catch with rest': '''for (const { a, ...b } of c) { d(a, b); }
for (let { ...a } of b) c(a);
for (var [{ a, ...b }, c] of d()) { /* inside */ a; } // after
for ({ a, ...b } of c) { d; }
for ([{ ...a }] of [{ ...b }]) ;
for ({ a: { ...b } } of c) { ({ ...d } = b); let { ...e } = d; const f = { ...e }; }
label: for (const { a, ...b } of c) { continue label; }
for (const a of { ...b }) { let { ...c } = a; }
for (const { a = { ...b } } of c) { }
for (const /* v */ { a, ...b } /* w */ of /* x */ c /* y */) /* z */ {
    // first
    a;
    // last
}
try { } catch ({ a, ...b }) { c(a, b); }
try { } catch ({ a: { ...b }, [c()]: d }) { } finally { ({ ...e } = b); }
try { } catch { let { ...a } = b; }
try { let { ...a } = b; } catch (e) { ({ ...a } = e); }
''',
    'rest in odd places': '''let { a = [...b] } = c, { d = f(...e), ...g } = h, { i: { j = [...k] } } = l;
function m({ a = [...b] }, c = 1) { }
function n(a, { b = () => { const { c, ...d } = a; return d; }, ...e }) { }
const o = { ...p, q({ ...r }) { return r; }, s: ({ t, ...u }) => ({ ...u, t }) }, v = { w: { ...x } = y };
const [{ a1 = { ...b1 }, ...c1 }, d1 = e1(), f1 = 1, g1 = h1, { i1, j1 = 2 }, { k1 = l1() }] = m1;
({ a: [{ ...b }, c = d()], ...e } = f); ({ a: { b: { ...c } }, d: { e } } = f);
const { [a2]: { [b2]: c2, ...d2 }, ["e2"]: f2, 0x10: g2, ...h2 } = i2;
const { "\u0061b": j2, k2, ...l2 } = m2, { n2, } = { ...o2, };
do var { ...p2 } = q2; while (r2);
if (s2) for (var { ...t2 } of u2) ; else for (const v2 in { ...w2 }) ;
new x2({ ...y2 }, ...z2); a3[{ ...b3 }.c] = { ...d3 }.e; delete { ...f3 }.g; void { ...h3 }; typeof { ...i3 };
class A extends ({ ...B }).C { [{ ...d }.e]({ ...f }) { } get [g({ ...h })]() { return { ...i }; } }
const j3 = class { constructor({ ...a } = {}, b = this) { } }, k3 = { get l() { let { ...m } = n; return m; } };
function* o3({ ...p }) { const { ...q } = yield { ...p }; ({ ...q } = yield* p); }
{ let { a4, ...b4 } = c4; { let { a4, ...b4 } = c4; } }
var _a = { ...e4 }, { _b, ...f4 } = _a;
''',
    'rest of imported names': '''import a, { b, c as d } from "e";
export let f, g;
export { g as h };
const { [b]: i, j = d, ...k } = a, { ...l } = b;
({ f, ...g } = { ...a, b, d, ...d }); ({ x: f = b, ...g.y } = d);
for ({ f, ...g } of b) f;
for (const { [d]: m, ...n } of d) g = n;
function o({ [b]: p, ...q } = a, r = d, [s = b, ...t] = d()) { f = q; }
export default function ({ ...u }) { return u; }
export const v = ({ w, ...x }) => x, { y, ...z } = b, a1 = 1, { ...b1 } = { ...d };
''',
    'rest beside other syntax': '''const { a = b ?? c, ...d } = e?.f, g = { ...h?.i, j: k ?? l, ...(m ||= n) };
function o({ p = q ?? r, ...s }, t = u ?? 1, v = w ** 2) { return t ?? s?.p; }
const x = ({ y, ...z }) => y ?? z?.a ?? (b.c ??= { ...z });
const a1 = ({ b, ...c }, d = b.e ** 2) => { d **= 2; c.e.f **= 2; };
class C { #a = { ...this }; b({ c, ...d }) { ({ x: this.#a, ...d } = c); return { ...this.#a }; } static { let { ...e } = C; } }
import { q1 } from "q"; import * as r1 from "r";
const { s1, ...t1 } = q1, u1 = { ...q1, q1, ...r1 }; ({ v1: t1.x, ...t1.y } = q1);
namespace N { export const { a, ...b } = q1; export let c = { ...b }; ({ a: c, ...b.x } = c); }
''',
}

USING_SAMPLES = {
    'using and decorators': '''using a = f();
@dec class A { @dec m() { using b = a; return b; } @dec static x = this; static #y = 1; }
@dec export class B extends A { @dec accessor z = () => { using c = a; }; static { using d = a; } }
export default @dec class { @dec static n = this.name; }
{ await using e = @dec class { }; const g = @dec class { @dec #p = e; }; }
for (using h of []) { @dec class C { @(h.dec) [h.k] = h; } }
''',
    'using: in blocks and functions': '''
{ using a = b; }
{ using a = b, c = null, d = undefined!; use(a); }
{ await using a = b; using c = d; }
{ using a = b; await using c = d; }
{ const before = 1; /* a */ using a = b; /* b */ use(a); /* c */ } // d
function f() { "use strict"; using a = b; return a; }
function g() { using a = b; { using c = d; return c; } }
async function h() { await using a = b, c = await d; return await a; }
function* i() { using a = yield 1; yield* a; }
async function* j() { await using a = yield 1; yield a; }
const k = () => { using a = b; }, l = async () => { await using a = b; };
const m = { get x() { using a = b; return a; }, async y() { await using a = this; } };
if (a) { using b = c; } else { using d = e; }
try { using a = b; } catch (e) { using c = e; } finally { using d = b; }
while (a) { using b = c; if (b) break; else continue; }
{
    // first
    using a = b; // second
    // third
    interface I { }
    let c = a as any;
    // last
}
{ let env_1, e_1, result_1; await using a = b; }
{ function f() { return a; } using a = b; class C { x = a; } }
''',
    'using: in loops': '''
for (using a = b; a.c; a.d()) { use(a); }
for (using a = b, c = d;;) use(a, c);
for (await using a = b; ;) { }
for (using a of b) { use(a); }
for (using a of b) use(a);
for (await using a of b) { use(a); }
for (using a of b) { }
for (using a of b) { using c = a; }
for (using a of b) for (using c of a) { use(a, c); }
async function f() { for await (using a of b) { use(a); } for await (await using a of b) use(a); }
async function* g() { for await (await using a of b) { yield a; } }
label: for (using a of b) { continue label; }
/* a */ for (/* b */ using /* c */ a /* d */ of /* e */ b /* f */) /* g */ { /* h */ use(a); /* i */ } // j
// k
for (using a = b; ;) { break; } // l
do { using a = b; } while (c);
for (using a of b) { const f = () => a; class C { static x = a; #y = a; } }
''',
    'using: named values': '''
{ using a = class { }, b = class C { }, c = () => { }, d = function () { }, e = function f() { }, g = (class { static x = 1; }); }
{ using a = (() => { }) as any, b = <any>function () { }, c = async () => await 1; }
{ using a = class { static #x = 1; static y = this.#x; static { use(this); } z = a; }; }
{ using a = f(class { }); const b = class { static x = 1; }; }
{ await using a = class { [Symbol.asyncDispose]() { } } as any; }
''',
    'using: top level of a script': '''
"use strict";
const before = 1;
using a = b;
var c = 1, d, { e, f: [g = 2, ...h], ...i } = c;
let j = class { };
const k = () => a, [l] = [1];
function m() { return a; }
class C { static x = C; y = a; }
class D extends C { static { use(this); } #z = 1; get() { return this.#z; } }
enum E { A = f() }
namespace N { export let v = a; }
interface I { }
type T = I;
declare let z;
for (var n = 0; n < 1; n++) { }
a.x ??= b?.c ** 2;
''',
    'using: top level of a module': '''
import { b, type B } from "b";
import * as space from "space";
import type { T } from "t";
export const before = b;
/* a */ using a = b; // b
/* c */ export const c = 1, { d, e: [f] = [2], ...g } = b; // d
/* e */ export let h, i = b; // f
export var j;
/* g */ export function k() { return [a, c, d, h, l]; } // h
/* i */ const l = space.x; // j
export { l, l as m, a as n };
export { o } from "o";
export * from "p";
h = c; [h, i] = [f, d]; h++;
/** class */ export class C { static x = C; m() { return C; } } // k
class D { static y = 1; }
export { D as E };
export enum F { A }
export namespace N { export const v = a; }
use(F.A, N.v, C, D);
C = 1; D = 2; F = 3;
// end
''',
    'using: await at the top level': '''
export { };
const a = await b;
await using c = a;
export const d = await c;
for (await using e of d) { use(e); }
for await (await using e of d) { use(e); }
''',
    'using: only a declaration': 'using a = b;\n',
    'using: only in a module': 'export { };\nusing a = b;\n',
    'using: hashbang and directives': '#!/usr/bin/env node\n"use strict";\n"use other";\n// a\nusing a = b;\n// c\n',
    'using: header': '/*! license */\n\n// header\n\n/* a */ using a = b;\n// end\n',
    'using: header of a module': '// header\n\n// import\nimport { b } from "b";\n// a\nusing a = b;\nexport { a };\n// end\n',
    'using: default expression': 'using a = b;\n/* a */ export default /* b */ a.b; // c\n',
    'using: default function': 'using a = b;\nexport default function () { return a; }\n',
    'using: default named function': 'using a = b;\nexport default function f() { return a; }\nf();\n',
    'using: default arrow': 'using a = b;\nexport default () => a;\n',
    'using: default class': 'using a = b;\nexport default class { x = a; }\n',
    'using: default class with static code': 'using a = b;\nexport default class { static x = a; static { use(this); } }\n',
    'using: default named class': 'using a = b;\n/* a */ export default class C { static x = C; m() { return C; } } // b\nuse(C);\n',
    'using: default class before': 'export default class C { static x = 1; }\nusing a = C;\nexport { C as D };\n',
    'using: default and exported name collision': 'using a = b;\nlet _default = 1, env_1, e_1;\nexport default a;\nuse(_default, env_1);\nexport { _default as c };\n',
    'using: default and names': 'using a = b;\nlet _default = 1, env_1, e_1;\nexport default a;\nuse(_default, env_1);\nexport { e_1 as c };\n',
    'using: export equals': 'const a = 1;\nusing b = a;\nexport = b;\n',
    'using: import equals': 'import a = require("a");\nusing b = a;\nexport import c = a.c;\nimport d = a.d;\nuse(c, d);\n',
    'using: with fields and private names': '''
export class A { #x = 1; static #y = 2; accessor z = 3; m() { using a = this.#x; A.#y = a; { using b = super.m?.(a); } } }
export class B extends A { static async f() { await using a = super.f(); super.g ??= a; return () => arguments; } constructor(public p) { using q = p; super(); } }
class C { static { using a = this; use(a); } static x = () => { using b = this; return b; }; }
''',
    'using: with async parameters': '''
async function f(a, { b, ...c }, d = a) { await using e = b; var a = e; for (using x of a) await x; return arguments; }
const g = async ({ ...a }) => { using b = { ...a }; return this; };
class A extends B { async *m() { await using a = super.x; for await (using b of a) yield* b; } }
''',
    'using: errors': '''
{ using { a } = b; }
{ using a = 1, [c] = d; }
{ using a; }
switch (a) { case 1: using b = c; }
if (a) using b = c;
''',
    'using: as a name': '''
using(a); using.b; using = 1; using
a;
for (using of b) { } for (using in b) { } for (using;;) { }
''',
}

PRELUDE = '''const log: any[] = [];
const t = (name: string, value?: any): any => { log.push(name); return value; };
const store = (name: string, value: any): any => ({ get v() { log.push(`get ${name}`); return value; }, set v(x) { log.push(`set ${name} ${String(x)}`); value = x; } });
'''
RESOURCES = '''
(Symbol as any).dispose ??= Symbol("Symbol.dispose"); (Symbol as any).asyncDispose ??= Symbol("Symbol.asyncDispose");
const count = { n: 0 };
function r(id: string, fails = false): any { log.push("open " + id); return { id, open: true, [Symbol.dispose]() { this.open = false; log.push("close " + this.id); if (fails) throw new Error(id); } }; }
function ar(id: string, fails = false): any { log.push("open " + id); return { id, async [Symbol.asyncDispose]() { log.push("closing " + this.id); await null; log.push("closed " + this.id); if (fails) throw new Error(id); }, [Symbol.dispose]() { log.push("sync close " + this.id); } }; }
function fail(m: string): any { throw new Error(m); }
function show(e: any): any { return e && e.name === "SuppressedError" ? { error: show(e.error), suppressed: show(e.suppressed) } : e instanceof Error ? e.name + (e.name === "Error" ? ": " + e.message : "") : String(e); }
function attempt(f: () => void) { try { f(); return "fine"; } catch (e) { return show(e); } }
async function rejected(f: () => Promise<any>) { try { await f(); return "fine"; } catch (e) { return show(e); } }
'''
RUNS = {
    'tagged templates preserve cooked and raw values and module identity': r'''
export { };
let previous;
function capture(parts, value) {
    log.push(parts === previous, parts[0], parts[1], parts.raw[0], parts.raw[1], value);
    previous = parts;
}
function twice(i) { capture`foo\n${i}\u`; }
twice(1); twice(2);
''',
    'spread evaluation order': '''const next = (() => { let n = 0; return (name: string, v: any = {}) => (log.push([name, n++]), v); })();
const k: any = { a: 1, b: 2 };
log.push({ a: 3, ...k, b: k.a++ }, k);
let l: any = { c: 3 };
const getter = { a: 1, get b() { l = { z: 9 }; return 2; } };
log.push({ ...getter, ...l });
log.push({ ...next("x", { x: 1 }), [next("key", "y")]: next("y"), ...next("z", { x: 2 }), x: next("last", 3) });
log.push({ ...null, ...undefined, ...1 as any, ..."ab" as any, ...[3] });
const symbol = Symbol("s"), hidden = Object.defineProperty({ [symbol]: 1, a: 2 }, "h", { value: 3 });
log.push(Object.getOwnPropertySymbols({ ...hidden }).length, Object.keys({ ...hidden }));
''',
    'rest evaluation order': '''const next = (name: any, v: any = name) => (log.push(name), v);
const source = () => next("source", { a: 1, b: undefined, c: { d: 4, e: 5 }, f: [6, { g: 7, h: 8 }], i: 9, 10: 11 });
{ const { a, [next("b")]: b = next("default b"), c: { d, ...e }, f: [f, { ...g }], ...rest } = source(); log.push(a, b, d, e, f, g, rest); }
{ const { [next(10)]: a, ...rest } = source(); log.push(a, rest); }
{ const [{ a, ...b }, c = next("c"), { d } = next("d", { d: 1 })] = next("array", [{ a: 1, z: 2 }]) as any; log.push(a, b, c, d); }
let a: any, b: any, c: any = {}, r: any;
log.push(({ a, c: { d: next("target", c)[next("key")] }, ...next("rest", c).rest } = source()) === c, a, c);
a = { a: { x: 1 }, b: 2 }; ({ a, ...b } = a); log.push(a, b);
a = "b"; ({ [a]: a, ...b } = { b: "a", a: 3 } as any); log.push(a, b);
r = ({ a, ...b } = { a: 1, c: 2 } as any); log.push(r, a, b);
[a, { ...b }, c = next("late")] = [1, { x: 2 }] as any; log.push(a, b, c);
{ let { s, ...others } = next("getters", { get s() { return next("get s"); }, get u() { return next("get u"); } }); log.push(s, others); }
const key = Symbol("key"); { const { [key]: v, ...w } = { [key]: 1, [Symbol("other")]: 2, x: 3 }; log.push(v, w, Object.getOwnPropertySymbols(w).length); }
''',
    'parameters with rest': '''const next = (name: any, v: any = name) => (log.push(name), v);
function f(a = next("a"), { b, ...c } = next("bc", { b: 1, x: 2 }), d = next("d", c), { e, g: [g] } = next("eg", { e: d, g: "g" }), [h, ...i] = next("hi", ["h", "i", "j"]), {} = next("empty"), ...j: any[]) {
    var c2 = c; log.push(a, b, c, d, e, g, h, i, j, c2, arguments.length);
    return c;
}
f(); f(1, { b: 2, y: 3 }, undefined, undefined, [4, 5, 6], undefined, 8, 9);
const g = ({ a, ...b }: any, c = b, d = () => ({ ...b, c })) => ({ ...d(), a }); log.push(g({ a: 1, b: 2 }));
class A { x; constructor(public p: any, { q, ...r }: any, private s = r) { this.x = q; } m({ ...n }) { return [n, this.s]; } static set v({ w, ...x }: any) { log.push(x); } }
class B extends A { y = 1; constructor({ z, ...rest }: any) { super(z, rest); } }
const o = new B({ z: 1, q: 2, t: 3 }); log.push(o, o.m({ u: 1 })); A.v = { w: 1, x: 2 };
function fact({ n, ...rest }: any): any { return n ? { ...fact({ n: n - 1, ...rest, [n]: n }), n } : rest; } log.push(fact({ n: 3 }));
log.push(f.length, g.length);
'''.replace('log.push(f.length, g.length);\n', ''),
    # Upstream leaves the inner loop without a value, and the inner function without its variables.
    'nested loops': '''const rows = [{ a: 1, in: [{ b: 2, c: 3 }, { b: 4, d: 5 }], e: 6 }, { a: 7, in: [], f: 8 }] as any[], fs: any[] = [];
for (const { a, ...rest } of rows) {
    for (const { b, ...inner } of rest.in) { fs.push(() => [a, b, inner]); }
    function g({ a, ...h }: any) { return h; }
    let q; ({ ...q } = rest); log.push(g(rest), q);
}
for (const { in: list } of rows) for (let { ...copy } of list) { copy.z = 1; log.push(copy); }
log.push(fs.map(f => f()));
let x: any, y: any; for ({ a: x, ...y } of rows) log.push(x, y); for ([{ ...x }, y = 1] of [rows]) log.push(x, y);
try { throw { code: 1, message: "m", more: [2] }; } catch ({ code, ...error }) { log.push(code, error); }
const [m = { ...rows[0] }, { ...n }] = [undefined, { o: 1 }] as any; log.push(m, n);
''',
    'logical assignment': '''for (const start of [undefined, null, 0, "", 1]) {
    const o = store("o", start), at = () => t("object", o), key = () => t("key", "v"), value = () => t("value", 7);
    log.push(at().v ??= value(), at()[key()] ||= value(), at()[key()] &&= value());
    let a = start; log.push(a ??= value(), a);
}
const frozen: any = Object.freeze({ a: 1 });
frozen.a ??= 2; frozen.a ||= 2; log.push(frozen.a);
let f: any; f ??= () => 1; log.push(f.name);
''',
    'optional chains': '''const o: any = { name: "o", get self() { return t("self", this); }, f(...x: any[]) { return [this?.name, ...x].join(); }, n: null, deep: { name: "deep", f(this: any) { return this?.name; } } };
const get = (x: any) => t("get", x), key = (x: any) => t("key", x);
log.push(get(o)?.self?.f(key(1)), get(o)?.[key("f")]?.(key(2)), get(null)?.[key("f")](key(3)), get(o).n?.f(key(4)).g.h, get(o).zz?.(key(5)));
log.push((get(o)?.f)(6), (get(o)?.deep.f)(), ((get(o).deep?.f))(), (o.deep?.["f"])?.(), o.self.deep.f?.());
log.push(delete get(o)?.n, "n" in o, delete get(undefined)?.x, delete o.deep?.name, o.deep.f());
for (const falsy of [0, "", false, NaN]) log.push((falsy as any)?.toString());
try { get(o).zz?.x; get(o).zz.x?.y; } catch (e) { log.push(e instanceof TypeError); }
try { (get(o)?.zz)(); } catch (e) { log.push(e instanceof TypeError); }
class A { m(x: any) { return t("m", [this.constructor.name, x].join()); } static s() { return this.name; } }
class B extends A { m(x: any) { return super.m?.(x); } n() { return (super.m)?.(1) + (super["m"])?.(2) + (super.m?.call)(this, 3); } static s() { return super.s?.(); } z() { return (super.m as any).zz?.(key(9)); } }
const b: any = new B(); log.push(b.m(0), b.n(), B.s(), b.z());
''',
    'nullish and defaults': '''const v = (x: any) => t("v", x);
log.push(v(null) ?? v(undefined) ?? v(0) ?? v(1), (v(null) ?? 1) || 2, v(false) ?? 3);
function f(a = v(null) ?? "a", { b = v(undefined) ?? a, c } = v(null) ?? { c: a }, ...rest: any[]) { return [a, b, c, rest.length].join(); }
log.push(f(), f(1 as any), f(undefined, { b: 2, c: 3 } as any, 4), f(null as any));
const g = (a: any, b = a?.x ?? v("d")) => [a, b].join(); log.push(g(1), g({ x: 5 }), g(null, 2));
const h = (x: any) => () => v(x) ?? (() => v(x)?.y ?? "in")(); log.push(h(null)(), h(3)());
const { [v("p") ?? "q"]: p = v(null) ?? "dp", ...others } = { q: 1, r: 2 } as any; log.push(p, others.q);
for (const x of v(null) ?? [1, 2]) log.push(x);
''',
    'recursion keeps temporary variables apart': '''const visit = (n: any): any => (t("n" + n.id, n).kids ?? []).map((k: any) => visit(k)?.id ?? "none").join() + (n.next?.id ?? "-");
log.push(visit({ id: 1, kids: [{ id: 2, kids: [{ id: 3 }], next: { id: 9 } }, { id: 4 }] }));
let depth = 0;
class C { value: any; made = (depth++ < 2 ? { [t("k" + depth, "v")]: null as any } : { v: depth }); inner = depth < 3 ? new C() : null; x = (this.mk() ?? {})[this.key()] ??= t("set", this.id); id = 1; other = this.mk()?.v ?? "none";
    static count = 0; static first = C.pick()?.a ?? "f"; static pick(): any { return null; }
    mk(): any { return t("mk", { v: null }); } key(): any { if (C.count++ < 2) new C(); return t("key", "v"); } }
log.push(new C().x, C.first, C.count, new C().other);
function* gen(): any { const o: any = { a: null }; o[(yield 1) ?? "a"] ??= yield 2; return o.a ?? (yield 3); }
const it = gen(); log.push(it.next().value, it.next(null).value, it.next("late").value);
''',
    'exponentiation': '''const o = store("o", 3), at = () => t("object", o), key = () => t("key", "v");
log.push(at().v **= t("power", 2), at()[key()] **= 2, 2 ** 3 ** 2, (-2) ** 2, 2 ** -1, -(2 ** 2));
let a = 2; a **= a **= 2; log.push(a);
class A { get x() { return 3; } set x(v) { log.push(`super ${v}`); } } class B extends A { m() { super.x **= 2; super["x"] **= t("p", 3); } } new B().m();
''',
    'separators and catch': '''log.push(1_000, 0xFF_FF, 0b1_1, 0o1_7, 1_0.2_5e1_0, 1_000n === 1000n, 1_000..toString(), 0x1_0.toString(), 1_000.5.toFixed(1), { 1_0: "x" }[10], 0xFFFF_FFFF_FFFF);
function f() { try { throw 1; } catch { try { throw t("two"); } catch { return t("three", null) ?? "end"; } finally { t("finally"); } } }
log.push(f());
''',
    'field initialization order': '''const key = (name: string) => t(`key ${name}`, name), value = (name: string) => t(`value ${name}`, name);
class A { [key("a")] = value("a"); static [key("s")] = value("s"); b = value("b"); static { t("block", this.name); } static c = value("c"); [key("m")]() { } static last = value("last");
    constructor(public p = 1, private q = 2) { t("constructor", Object.keys(this).join()); log.push(Object.keys(this).join()); } }
class B extends A { x = value(`x after ${this.p}`); #y = value("y"); static z = super.last + this.c; constructor() { t("before"); super(value("super")); log.push(this.x, this.#y); } }
new B(); new A(1 as any); log.push(B.z, A.c);
class C { static a = C.name; static b = () => this.a; static self = this; n = C.b(); } log.push(C.b(), C.self === C, new C().n);
class D { x = 1; ["y z"] = 2; 3 = 3; "q" = this.x + 1; f = () => this.x; g = function (this: any) { return this; }; } log.push(JSON.stringify(new D()), new D().f());
const made: any[] = []; for (let i = 0; i < 3; i++) made.push(class { [key("k" + i)] = i; static n = i; #p = i * 2; get() { return this.#p + i; } });
log.push(made.map(M => [M.n, new M().get(), Object.entries(new M()).join()].join()).join(";"));
''',
    'private names': '''const at = (x: any) => t("at", x), v = (x: any) => t("v", x);
class A { #f = 1; static #s = 2; #m(x: any) { return [this.#f, x].join(); } static #n() { return this.#s; } get #g() { t("get"); return this.#f; } set #g(x) { t("set " + x); this.#f = x; }
    run(o: any) { log.push(at(o).#f++, ++at(o).#f, at(o).#f += v(5), at(o).#f **= 2, at(o).#m(v("x")), (at(o).#g += 2), at(o).#g--, A.#n(), A.#s ??= 9, A.#s &&= v(4), at(o).#f ||= v(8), at(o).#m`tpl`);
        [o.#f, A.#s = 7] = [v(1)] as any; ({ a: o.#f, ...o.#g } = { a: 3, b: 4 } as any); log.push(JSON.stringify(o.#f), A.#s, #f in o, #m in o, #f in {}, #s in A);
        delete (o.#f as any).x; log.push(typeof o.#f, -o.#f, new (class { #f = 6; x = this.#f; })().x); }
    static bad(what: string, o: any) { try { if (what == "get") o.#f; else if (what == "set") o.#f = 1; else if (what == "call") o.#m(); else if (what == "static") o.#s; else o.#g = 1; log.push("no error"); } catch (e) { log.push(what, e instanceof TypeError); } } }
const a = new A(); a.run(a); for (const what of ["get", "set", "call", "static", "accessor"]) { A.bad(what, {}); A.bad(what, class extends A { }); }
class N { #x = 1; Inner = class { #y = 2; sum(n: N) { return n.#x + this.#y; } }; add() { return new this.Inner().sum(this); } } log.push(new N().add());
class R { static #count = 0; static make() { return ++R.#count + R.#count++ * 10 + this.#count; } } log.push(R.make(), R.make());
''',
    'static this, super and names': '''class A { static n = "A"; static f(x: any) { return [this.n, x].join(); } static get g() { return this.n; } static set g(x) { log.push(`set ${this.n} ${x}`); } }
class B extends A { static n = "B"; static a = super.f(1); static b = super["f"](t("arg", 2)); static c = super.g; static d = (super.g = 3); static { super.g += "4"; log.push(super.g, (() => super.f(this.n))()); } static e = super.f`x`; }
log.push(B.a, B.b, B.c, B.d, B.e);
const X = class { static a = this.name; }, o: any = { Y: class { static a = this.name; }, [t("key", "Z")]: class { static a = this.name; }, "q r": class { static a = this.name; } };
let W: any; W = class { static a = this.name; }; W ||= 1; const { V = class { static a = this.name; } } = {} as any;
log.push(X.a, o.Y.a, o.Z.a, o["q r"].a, W.a, V.a); class E { static inner = class { static a = this.name; }; } log.push((E.inner as any).a);
const Self = class S { static a = S; m() { return S; } }; log.push(Self.a === Self, new Self().m() === Self);
''',
    'auto accessors': '''const key = (name: string) => t(`key ${name}`, name);
class A { accessor x = t("x", 1); static accessor y = t("y", 2); accessor [key("z")] = t("z", 3); accessor #p = 4; static accessor #q = 5; bump() { return [++this.#p, A.#q += 2, this.x++, this.x].join(); } }
const a: any = new A(); a.z += 1; A.y *= 3; log.push(a.bump(), a.z, A.y, Object.keys(a).join(), "x" in A.prototype); class B extends A { accessor x = t("bx", 7); get up() { return super.x; } } log.push(new B().x);
''',
    'async functions': '''const later = (x: any): any => new Promise(resolve => setTimeout(() => resolve(t("later " + x, x))));
class A { x = 1; get v() { return t("get v", 5); } set v(x) { log.push(`set v ${x}`); } async m(...a: any[]) { return [this.x, ...a, await later("m")].join(); } static async s() { return "s"; } }
class B extends A { x = 2;
    async m(a: any, b = t("default", 3)) { super.v = await later(1); super["v"] += 2; const f = async () => super.m(a, b, arguments.length); return await f() + super["v"]; }
    n() { return async () => [await super.m(9), arguments.length].join(); } async *g() { yield super.v; yield* [await super.m("g"), super["v"]]; } static async s() { return await super.s() + this.name; } #p = 4; async q() { return await later(this.#p++) + this.#p; } }
async function hides(x: any, y: any) { var x = x || "or", z = y; for (var i of [1, await later(2)] as any) z += i; { var x: any = x + "!"; } return [x, y, z, arguments.length].join(); }
const fails = async (x = t("throws", null).y) => x, loop = async (n: number): Promise<number> => n ? n + await loop(n - 1) : 0;
const b = new B();
log.push(await b.m("a"), await b.m("a", undefined), await (b as any).n(1, 2)(), await B.s(), await b.q(), await hides(0, 1), await loop(5));
for await (const x of b.g()) log.push(x);
try { fails().catch(e => log.push(e instanceof TypeError)); await null; await (async () => { throw t("error", "e"); })(); } catch (e) { log.push(e); } finally { await later("finally"); }
log.push((async (a: any, b: any) => a).length, (async function (a: any, b: any, c = 1, d: any) { }).length, await (async (a: any, [b]: any, c = a + b, ...d: any[]) => [a, b, c, d.length].join())(1, [2], undefined, 4, 5));
export { };
''',
    'async generators and loops': '''const later = (x: any): any => new Promise(resolve => setTimeout(() => resolve(t("later " + x, x))));
async function* count(n: number, name = "count"): any { try { for (let i = 0; i < n; i++) { const got = yield later(name + i); if (got) t("got " + got); } return t("done", name); } catch (e) { yield "caught " + e; } finally { await later("close " + name); } }
async function* both(): any { const r = yield* count(2, "inner"); t("returned " + r); yield* [later("array"), 1]; yield; }
for await (const x of both()) log.push(x);
const labels = async (): Promise<void> => { outer: for await (const x of count(3)) { for await (const y of count(3, "second")) { if (y == "second1") continue outer; log.push(x + y); if (x == "count1") break outer; } } }; await labels();
try { for await (const x of count(2, "thrown")) throw t("throw", "error " + x); } catch (e) { log.push(e); }
const it = count(3, "manual"); log.push(JSON.stringify([await it.next(), await it.next("value"), await it.throw("bad"), await it.next(), await it.next()]), it[Symbol.asyncIterator]() === it);
const early = count(3, "early"); log.push(JSON.stringify([await early.next(), await early.return("r"), await early.next()]));
const o: any = {}; for await (o.x of [later(1), 2]) log.push(o.x); for await (const { a = await later("d"), ...rest } of [{ b: 1 }, { a: 2 }] as any) log.push(a, JSON.stringify(rest));
const bad = { [Symbol.asyncIterator]() { return { async next() { throw "next failed"; }, async return() { t("never"); } }; } }; try { for await (const x of bad as any) { } } catch (e) { log.push(e); }
export { };
''',
    # Each program defines what it disposes, because the log has to say in which order that happens.
    'disposal order and control flow': RESOURCES + '''
{ using a = r("a"), b = r("b"), c = null, d = undefined; log.push("body"); }
function f(how: number) { using a = r("fa"); { using b = r("fb"); if (how === 0) return t("value", b.id); if (how === 1) throw t("throw", "thrown"); } return a.id; }
log.push(f(0), attempt(() => f(1)), f(2));
outer: for (const i of [0, 1, 2]) { using a = r("o" + i); for (const j of [0, 1]) { using b = r("i" + i + j); if (i === 0) continue outer; if (i === 1) break; if (j === 1) break outer; } log.push("after" + i); }
function* g() { using a = r("ga"); try { yield 1; yield 2; } finally { log.push("finally"); } }
for (const x of g()) { log.push(x); break; }
log.push([...g()]);
for (using x of [r("x1"), r("x2")]) { if (x.id === "x1") continue; log.push(x.id); }
for (using x = r("for"), n = null; count.n < 3; count.n++) log.push(x.id + count.n);
const late = []; for (using x of [r("l1"), r("l2")]) late.push(() => x.id + x.open); log.push(late.map((l: any) => l()));
switch (1 as number) { case 1: { using a = r("case"); log.push("in"); break; } }
''',
    'errors while disposing': RESOURCES + '''
log.push(attempt(() => { using a = r("a", true); using b = r("b", true); throw new Error("body"); }));
log.push(attempt(() => { using a = r("c", true); using b = r("d"); }));
log.push(attempt(() => { using a = r("e"); using b = { } as any; }));
log.push(attempt(() => { using a = 1 as any; }));
log.push(attempt(() => { using a = r("f"); throw undefined; }));
log.push(attempt(() => { using a = r("g"); using b = t("init", null) ?? fail("g2"); }));
log.push(attempt(() => { for (using a of [r("h", true), r("never")]) { log.push(a.id); } }));
log.push(attempt(() => { using a = Object.defineProperty({}, Symbol.dispose, { get() { log.push("get"); return () => log.push("got"); } }) as any; log.push("read once"); }));
''',
    'waiting for resources': RESOURCES + '''
async function main() {
    { await using a = ar("a"); using b = r("b"); await using c = r("c"); await using d = null; log.push("body"); }
    log.push(await rejected(async () => { await using a = ar("e", true); await using b = ar("f", true); throw new Error("body"); }));
    log.push(await rejected(async () => { await using a = r("sync", true); }));
    log.push(await rejected(async () => { await using a = {} as any; }));
    for (await using x of [ar("x1"), ar("x2")]) { log.push(x.id); }
    async function* gen() { await using a = ar("ga"); yield ar("y1"); yield ar("y2"); }
    for await (await using x of gen()) { log.push(x.id); if (x.id === "y1") break; }
    for await (using x of gen() as any) { log.push("sync " + x.id); }
    const early = async (n: number) => { await using a = ar("early" + n); if (n) return t("return", n); await null; return -1; };
    log.push(await early(1), await early(0));
    // Even without a resource, the end of the block waits.
    const order: any[] = [];
    await Promise.all([(async () => { { await using n = null; order.push(1); } order.push(3); })(), (async () => { order.push(2); })()]);
    log.push(order.join());
    class A { v = 5; async m(...args: any[]) { await using a = ar("m" + this.v); return [this.v, ...args, arguments.length]; } }
    class B extends A { async m(...args: any[]) { await using b = ar("sub"); return super.m(...args); } }
    log.push(await new B().m(1, 2));
}
main().catch(e => log.push("failed " + e)).then(() => console.log(JSON.stringify(log)));
export { }
''',
    'resources at the top level': RESOURCES + '''
using a = r("a");
const { id: x, ...rest } = a, [y = 5] = [];
class A { static self = A; #p = a.id; get() { return this.#p; } static { log.push(this.name); } }
let B = class { static n = this.name; };
enum E { P = 1, Q }
namespace N { export const v = a.id; }
function hoisted() { return [x, y, a.open]; }
log.push(hoisted(), new A().get(), A.self === A, B.name, B.n, E.Q, N.v, Object.keys(rest).length);
{ using f = Object.assign(() => 1, { [Symbol.dispose]() { log.push("f"); } }) as any; log.push(f.name); }
{ using c = class { static [Symbol.dispose]() { log.push("c " + this.name); } } as any; log.push(c.name); }
''',
    'waiting at the top level': RESOURCES + '''
await using a = ar("a");
export const b = await Promise.resolve(a.id);
export default class C { static x = b; }
log.push(b, C.x, C.name);
export { };
''',
    'decorators': '''type Context = { kind: string, name: any, static: boolean, private: boolean, access: any, metadata: any, addInitializer(f: any): void };
const show = (c: Context) => [c.kind, String(c.name), c.static, c.private].join();
const d = (label: string) => t(`evaluate ${label}`, function (this: any, value: any, c: Context) {
    log.push(`apply ${label} ${show(c)} ${typeof value}`); c.addInitializer?.(function (this: any) { log.push(`extra ${label} ${typeof this}`); });
    if (c.kind == "method") return function (this: any, ...args: any[]) { return `<${label} ${value.apply(this, args)}>`; };
    if (c.kind == "getter") return function (this: any) { return value.call(this) + 1; };
    if (c.kind == "setter") return function (this: any, x: any) { value.call(this, x * 2); };
    if (c.kind == "field") return (x: any) => t(`init ${label}`, (x ?? 0) + 10);
    if (c.kind == "accessor") return { get(this: any) { return value.get.call(this) + 100; }, set(this: any, x: any) { value.set.call(this, x + 1); }, init: (x: any) => t(`init ${label}`, x * 3) };
});
const key = (name: string) => t(`key ${name}`, name);
const uses = { mark: "m", d(value: any, c: Context) { log.push(this.mark, c.kind); } };
class A {
    @d("x") x = t("x", 1); @d("y1") @d("y2") y: any; @d("s") static s = t("s", 2); @d("m") m(a: any) { return [this.x, a].join(); } @d("n") static n() { return this.s; }
    @d("g") get g() { return this.x; } @d("h") set h(v: any) { this.x = v; } @d("a") accessor a = 5; @d("b") static accessor b = 6;
    @d("#x") #x = 7; @d("#m") #m() { return this.#x; } @d("#g") get #g() { return this.#x; } @d("#h") set #h(v: any) { this.#x = v; } @d("#a") accessor #a = 8;
    @d("#s") static #s = 9; @d("#n") static #n() { return A.#s; } @d("#b") static accessor #b = 10; @d("k") [key("k")] = 11; @d("l") static [key("l")]() { return 12; }
    @uses.d @(uses["d"]) z = 1; plain = t("plain"); static { t("block", this.name); }
    all() { this.#h = 1; this.#a += 1; A.#b += 1; return [this.#x, this.#m(), this.#g, this.#a, A.#s, A.#n(), A.#b, "k" in this].join(); }
}
const a: any = new A(); a.h = 4; a.a = 1; A.b++; log.push(a.x, a.y, A.s, a.m(1), A.n(), a.g, a.a, A.b, a.all(), a.k, (A as any).l(), a.z);
''',
    'class decorators': '''const wrap = (label: string) => t(`evaluate ${label}`, (value: any, c: any) => { log.push(label, c.kind, c.name, value.name); c.addInitializer(function (this: any) { log.push(`extra ${label}`, this === last); }); return last = class extends value { static label = label; }; });
let last: any;
const init = (x: any, c: any) => { c.addInitializer(function (this: any) { log.push(`member ${String(c.name)}`, typeof this); }); };
const base = (x: any) => t("base", x);
@wrap("one") @wrap("two") class A { static self = A; static #p = 1; static p() { return A.#p++ + this.#p; } static made = t("made", () => new A()); m() { return A; } static { log.push(this === A, A.name); } }
log.push(A === last, (A as any).label, A.self === A, new A().m() === A, A.made() instanceof A); try { log.push(A.p()); } catch (e) { log.push((e as any).constructor.name); }
class P { static get v() { return this.name; } static set v(x) { log.push(`set ${this.name} ${x}`); } static f(x: any) { return [this.name, x].join(); } constructor(public given = "p") { } }
@wrap("three") class B extends base(P) { static q = super.v; static { super.v = "w"; log.push(super.f(1), super["f"](2)); super.v += "!"; } @init x = t("x", this.given); #y = 3; constructor() { t("before"); super(t("super", "arg")); log.push(this.x, this.#y); } }
new B();
const X = @wrap("four") class { static n = this.name; }, o = { Y: @wrap("five") class { static n = this.name; }, [t("key", "Z")]: @wrap("six") class { } }, V = class { @init x = 1; static n = this.name; };
log.push(X.n, o.Y.n, V.n, new V().x); (@wrap("seven") class { });
class S { constructor(public a: any, private b = 2) { t("body", [a, this.b].join()); } @init m() { } @init static s = t("static"); static t = 1; } log.push(JSON.stringify(new S(1)));
for (const i of [1, 2]) { @wrap("loop" + i) class L { static i = i; #i = i; get() { return this.#i; } } log.push(L.i, new L().get()); }
const meta = (x: any, c: any) => { if (c.metadata) c.metadata[c.name] = c.kind; }; (Symbol as any).metadata ??= Symbol("metadata");
@meta class M { @meta a = 1; @meta static b() { } } class N extends M { @meta c = 2; } log.push(JSON.stringify((M as any)[(Symbol as any).metadata]), (N as any)[(Symbol as any).metadata].a, JSON.stringify((N as any)[(Symbol as any).metadata]));
''',
}


# Run with `LEGACY_METADATA`. What tsc makes of them has to log the same.
LEGACY_RUNS = {
    'legacy decorators': '''const show = (x: any) => typeof x == "function" ? `class ${x.name}` : typeof x == "object" && x ? `prototype of ${x.constructor.name}` : String(x);
const d = (label: string) => t(`evaluate ${label}`, (...args: any[]) => { log.push(`apply ${label}`, args.slice(0, 2).map(show).join(), typeof args[2]); });
const key = (name: string) => t(`key ${name}`, name);
const twice = (target: any, name: string, own: any) => ({ ...own, value(this: any, ...args: any[]) { return [own.value.apply(this, args), own.value.apply(this, args)]; } });
const fixed = (target: any, name: string, own: any) => { own.get = function (this: any) { return `${name} of ${this.v}`; }; };
@d("A1") @d("A2") class A {
    v = 1; @d("x1") @d("x2") x = t("x", 1); @d("s") static s = t("s", 2); @d("k") [key("k")] = 3; @d("l") static [key("l")]() { return 4; }
    @d("m") @twice m(@d("m0") a: any, @d("m1a") @d("m1b") b = 1) { return [this.v, a, b].join(); }
    @d("n") static n(@d("n0") a: any) { return this.s; } @fixed get g() { return "g"; } @d("h") get h() { return 1; } set h(@d("h0") v: any) { this.v = v; }
    static { t("block"); } constructor(@d("c0") a: any, @d("c1") private b = 2) { t("constructor"); } sum() { return this.v + this.b; }
}
const a: any = new A(1); a.h = 5; log.push(a.x, a.k, (A as any).l(), a.m("p"), A.n(0), a.g, a.sum());
let made: any; const replace = (value: any) => made = class extends value { static replaced = value; };
@replace class B { static self = B; static again() { return B; } me() { return B; } static early = t("early", () => B); static #p = 7; static p() { return B.#p; } }
log.push(B === made, B.self === (B as any).replaced, B.again() === B, new B().me() === B, B.early() === B); try { log.push(B.p()); } catch (e) { log.push((e as any).constructor.name); }
class Base { static hi() { return `hi ${this.name}`; } go() { return "base"; } }
@d("C") class C extends Base { @twice go() { return super.go() + "!"; } @d("async") async later(@d("later0") x: any) { return x; } }
log.push(C.hi(), new C().go());
for (const i of [1, 2]) { @replace class L { static i = i; own() { return [i, L.i]; } } log.push(new L().own()); }
namespace N { @replace export class Q { static q = Q; } log.push(Q === made, Q.q === (Q as any).replaced); }
log.push(N.Q.name, typeof (N.Q as any).replaced);
''',
    'decorator metadata': '''const notes = new Map<any, any[]>();
(Reflect as any).metadata = (name: string, value: any) => (target: any, key?: any) => {
    const show = (x: any): any => Array.isArray(x) ? x.map(show) : typeof x == "function" ? x.name : String(x);
    log.push([typeof target == "function" ? target.name : target.constructor.name, key, name.slice(7), show(value)]);
};
const d: any = () => { };
interface Shape { x: number }
enum Level { Low, High } enum Word { A = "a" } type Words = "a" | "b"; type Maybe = Date | undefined;
class Service { } namespace Inner { export class Deep { } }
@d class User {
    @d a: string; @d b: number; @d c: boolean; @d e: Shape; @d f: Level; @d g: Word; @d h: Words; @d i: Service; @d j: Inner.Deep; @d k: string[]; @d l: Maybe; @d n: symbol; @d o: bigint; @d p: () => void; @d q: Service | null;
    @d list: Map<string, Service>; @d me() { return this; }
    @d m(a: Service, @d b: Shape, ...c: number[]): Promise<string> { return null!; } @d async z(): Promise<void> { } @d get w(): Date { return null!; } @d static set v(x: Service) { }
    constructor(a: Service, private b1: Inner.Deep, c1?: string) { }
}
''',
}
LEGACY = ['--experimentalDecorators']
LEGACY_METADATA = [*LEGACY, '--emitDecoratorMetadata']


def compile_with(command, files, flags):
    """Returns the outputs by source name, and the log."""
    roots = [n for n in files if os.path.splitext(n)[1] in emit.OUTPUTS]
    with tempfile.TemporaryDirectory() as work:
        emit.write(work, files)
        try:
            proc = subprocess.run([*command, *flags, '--noCheck', '--rootDir', '.', '--outDir', '.out', *('./' + n for n in roots)],
                                  cwd=work, capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
        except subprocess.TimeoutExpired:
            return {}, 'timeout'
        js = {}
        for name in filter(emit.output, roots):
            path = Path(work, '.out', emit.output(name) if '--jsx' in flags else re.sub(r'x$', '', emit.output(name)))
            if path.is_file():
                js[name] = path.read_bytes().decode('utf-8', 'surrogateescape')
        return js, (proc.stdout + proc.stderr).decode(errors='replace')


def reference(files, flags):
    key = hashlib.sha256(json.dumps([CACHE_FORMAT, emit.REVISION, flags, files]).encode('utf-8', 'surrogatepass')).hexdigest()
    entry = ROOT / '.cache/downlevel-reference' / key[:2] / (key + '.json')
    if entry.exists():
        return json.loads(entry.read_text())
    js, log = compile_with([TSC, '--ignoreConfig', '--pretty', 'false'], files, flags)
    if log == 'timeout':
        return {}
    entry.parent.mkdir(parents=True, exist_ok=True)
    partial = entry.with_suffix(f'.{os.getpid()}-{threading.get_ident()}.tmp')
    partial.write_text(json.dumps(js))
    partial.replace(entry)
    return js


def flags_for(target, module='esnext', *more):
    return ['--target', target, '--module', module, '--jsx', 'preserve', *more]


def run_program(binary, name, source, directory, options=()):
    """Runs a program as written and for every target. Returns the targets that log something else.

    With `options`, what tsc writes for the newest target has to log the same too.
    """
    files = {'main.ts': PRELUDE + source + 'console.log(JSON.stringify(log.map(x => x === undefined ? "undefined" : x)));\n'}
    logs = {}
    # Node has no `accessor` and no decorators. Fields that are assigned instead of defined run in another order.
    newest = 'es2022' if re.search('accessor|@', source) else 'esnext'
    for target in [newest, *TARGETS, 'es2025']:
        # Only a module can wait for what it starts.
        module = 'esnext' if 'export { }' in source else 'commonjs'
        flags = flags_for(target, module, DEFINE, 'true', *options)
        outputs = {target: compile_with([binary], files, flags)[0]}
        if options and target == newest:
            outputs['tsc'] = reference(files, flags)
        for label, js in outputs.items():
            path = Path(directory, f'{re.sub(r"[^a-z]+", "-", name)}-{label}.{"mjs" if module == "esnext" else "js"}')
            path.write_text(js.get('main.ts', 'throw "no output"'))
            proc = subprocess.run(['node', path], capture_output=True, text=True, timeout=30)
            logs[label] = proc.stdout + proc.stderr
    assert logs[newest].startswith('['), logs[newest]
    return {t: [logs[newest], out] for t, out in logs.items() if out != logs[newest]}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('binary', nargs='?', default='.cache/tsbl')
    parser.add_argument('--only', default='', help='regular expression selecting fixtures by path')
    parser.add_argument('--samples', action='store_true', help='skip the upstream fixtures')
    parser.add_argument('--fixtures', action='store_true', help='skip the samples and programs')
    parser.add_argument('--jobs', type=int, default=os.cpu_count())
    parser.add_argument('--log', type=Path, default=ROOT / '.cache/downlevel.jsonl')
    args = parser.parse_args()
    assert subprocess.check_output([TSC, '--version']).strip() == b'Version 7.1.2'
    failed = False
    with tempfile.TemporaryDirectory() as scratch, ThreadPoolExecutor(args.jobs) as pool, args.log.open('w') as log:
        binary = shutil.copy2(Path(args.binary).resolve(), Path(scratch, 'tsbl'))

        def compare(case):
            label, files, flags = case
            expected = reference(files, flags)
            actual, output = compile_with([binary], files, flags)
            return [{'case': label, 'file': n, 'flags': flags, 'identical': actual.get(n) == expected[n], 'expected': expected[n], 'actual': actual.get(n, output)} for n in expected]

        def report(title, rows):
            good = sum(r['identical'] for r in rows)
            print(f'{title}: {good}/{len(rows)} emissions identical')
            for r in rows:
                if not r['identical']:
                    print(json.dumps(r), file=log)
            return good != len(rows)

        if not args.fixtures:
            cases = [(name, {'main.tsx' if name.endswith('.tsx') else 'main.ts': text}, flags_for(target, module, *more))
                     for name, text in SAMPLES.items() for target in TARGETS for module in ['esnext', 'commonjs'] for more in [[], ['--removeComments']]]
            # An inline map makes the comparison cover where the output comes from.
            cases += [(name, {'main.ts': text}, flags_for(target, module, *more))
                      for name, text in CLASS_SAMPLES.items() for target in [*TARGETS, 'es2022', 'esnext'] for module in ['esnext', 'commonjs']
                      for more in [[], ['--inlineSourceMap'], ['--removeComments'], [DEFINE, 'true', '--inlineSourceMap'], [DEFINE, 'false', '--inlineSourceMap'], ['--importHelpers', '--inlineSourceMap']]
                      if not (name in PANICS and target == 'esnext' and 'false' in more)]
            cases += [(name, {'main.ts': text}, flags_for(target, module, *more))
                      for name, text in (SPREAD_SAMPLES | TEMPLATE_SAMPLES).items() for target in TARGETS for module in ['esnext', 'commonjs']
                      for more in [[], ['--inlineSourceMap'], ['--removeComments'], ['--importHelpers', '--inlineSourceMap']]]
            cases += [(name, {'main.ts': text}, flags_for(target, module, *more))
                      for name, text in ASYNC_SAMPLES.items() for target in TARGETS[:4] for module in ['esnext', 'commonjs']
                      for more in [[], ['--inlineSourceMap'], ['--removeComments'], ['--importHelpers'], [DEFINE, 'true']]]
            cases += [(name, {'main.ts': text}, flags_for(target, module, *more))
                      for name, text in USING_SAMPLES.items() for target in [*TARGETS, 'es2022', 'es2025', 'esnext'] for module in ['esnext', 'commonjs']
                      for more in [[], ['--inlineSourceMap'], ['--removeComments'], ['--importHelpers', '--inlineSourceMap'], [DEFINE, 'true']]]
            cases += [(name, {'main.ts': text}, flags_for(target, module, *LEGACY, *more))
                      for name, text in LEGACY_SAMPLES.items() for target in [*TARGETS, 'es2022', 'esnext'] for module in ['esnext', 'commonjs']
                      for more in [[], ['--inlineSourceMap'], ['--removeComments'], [DEFINE, 'true', '--inlineSourceMap'], [DEFINE, 'false', '--inlineSourceMap'], ['--importHelpers', '--inlineSourceMap'], ['--emitDecoratorMetadata', '--inlineSourceMap']]]
            cases += [(name, files, flags_for(target, module, *LEGACY_METADATA, *more))
                      for name, files in METADATA_SAMPLES.items() for target in ['es2015', 'es2017', 'es2020', 'es2022', 'es2025', 'esnext'] for module in ['esnext', 'commonjs']
                      for more in [[], ['--inlineSourceMap'], ['--strictNullChecks', 'false'], ['--importHelpers', '--removeComments']]]
            # The classes of the library depend on what `--lib` names.
            cases += [('metadata: types of the library', METADATA_SAMPLES['metadata: types of the library'], flags_for('esnext', 'esnext', *LEGACY_METADATA, '--lib', lib))
                      for lib in ['es5', 'es5,dom', 'es2015', 'es2022,webworker', 'es2025', 'es5,esnext.iterator', 'es2026,dom']]
            results = list(pool.map(compare, cases))
            for (name, files, flags), found in zip(cases, results):
                assert len(found) == len(files), f'tsc left out a file of {name}: {flags}'
            rows = [r for found in results for r in found]
            failed |= report('Samples', rows)
            for name, bad in collections.Counter((r['case'], r['flags'][1], r['flags'][3], *r['flags'][6:]) for r in rows if not r['identical']).items():
                print('  differs:', *name, bad)
            programs = [(*item, ()) for item in RUNS.items()] + [(*item, LEGACY_METADATA) for item in LEGACY_RUNS.items()]
            for (name, *_), wrong in zip(programs, pool.map(lambda item: run_program(binary, *item[:2], scratch, item[2]), programs)):
                print(f'Program "{name}":', f'differs for {", ".join(wrong)}' if wrong else 'the same for every target')
                for target, logs in wrong.items():
                    print(json.dumps({'case': name, 'target': target, 'logs': logs}), file=log)
                failed |= bool(wrong)
        if not args.samples:
            fixtures = list(emit.fixtures(args.only))
            steps = [(HAS_TEMPLATE_ESCAPE, ('es2015', '--inlineSourceMap'))] + [(USES, (target,)) for target in STEPS] + [(HAS_CLASS, step) for step in CLASS_STEPS] + [(HAS_ASYNC, step) for step in ASYNC_STEPS] + [(HAS_USING, step) for step in USING_STEPS]
            for pattern, (target, *more) in steps:
                cases = [(label, files) for label, files in fixtures if any(pattern.search(text) for text in files.values())]
                results = list(pool.map(compare, [(label, files, flags_for(target, 'esnext', *more)) for label, files in cases]))
                title = ' '.join([target, *more])
                failed |= report(f'Upstream fixtures {GROUPS.get(pattern, "")}for {title}', [r for rows in results for r in rows])
            for target, module, *more in LEGACY_STEPS:
                cases = [(label, files, flags_for(target, module, *more)) for label, files in fixtures if any(HAS_DECORATOR.search(text) for text in files.values())]
                failed |= report(f'Upstream fixtures with legacy decorators for {" ".join([target, module, *more])}', [r for rows in pool.map(compare, cases) for r in rows])
    sys.exit(failed)


if __name__ == '__main__':
    main()
