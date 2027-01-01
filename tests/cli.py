"""Run end-to-end checks against the actual Blood executable."""
from pathlib import Path
import re, subprocess, tempfile, sys
exe = Path(sys.argv[1] if len(sys.argv)>1 else '.cache/tsbl').resolve()

with tempfile.TemporaryDirectory() as work:
    # Namespace spreads expand exported signatures. Direct references retain their names.
    root = Path(work)
    (root/'decl.ts').write_text("""export const id = <T>(x:T)=>x;
export const read = (x:string)=>x;
export function get(x:string){return x}
export const expr = function(x:number){return x}
""")
    (root/'main.ts').write_text("""import * as d from './decl';
export const all={...d};
export const one=d.id;
export const item={my:d.read};
""")
    subprocess.run([exe, '--declaration', '--emitDeclarationOnly', '--target', 'esnext',
                    'main.ts'], cwd=root, check=True, timeout=10)
    assert (root/'main.d.ts').read_text() == """import * as d from './decl';
export declare const all: {
    id: <T>(x: T) => T;
    read: (x: string) => string;
    get(x: string): string;
    expr: (x: number) => number;
};
export declare const one: typeof d.id;
export declare const item: {
    my: typeof d.read;
};
"""

with tempfile.TemporaryDirectory() as work:
    def run(*args, expected=0):
        proc=subprocess.run([exe,*args], cwd=work, capture_output=True, text=True, timeout=10)
        assert proc.returncode==expected,(args,proc)
        return proc
    src=Path(work,'main.ts')
    out=src.with_suffix('.js')
    # A misplaced declaration ends the class or argument list. Checking
    # the recovered statements must not invent duplicate class members.
    src.write_text('class C { public const var export x=1; var constructor(){} }\n'
                   'function f() {} f(var(unknownValue));\n')
    recovered = run('--target', 'esnext', '--noEmit', 'main.ts', expected=2)
    assert re.findall(r'TS(\d+):', recovered.stderr) == [
        '1440', '1068', '1005', '1005', '1128', '1135', '1134', '1005',
    ], recovered.stderr
    src.write_text('interface Config { value: number }\n'
                   'function twice(n: number): number { return n * 2; }\n'
                   'const x: number = twice(21);\nconsole.log(x);\n')
    run('--noEmit','main.ts')
    run('--singleThreaded','--noEmit','main.ts')
    run('--checkers','1','--noEmit','main.ts')
    run('--checkers','+1','--noEmit','main.ts')
    for count in ['0', '-1']:
        assert "TS5002" in run('--checkers',count,'main.ts',expected=1).stderr
    assert "TS6044" in run('--checkers','bad','main.ts',expected=1).stderr
    assert "Unsupported checker count" in run('--checkers','2','main.ts',expected=1).stderr
    assert not out.exists()
    streamed=run('--stdout','main.ts').stdout
    assert not out.exists()
    run('main.ts')
    assert out.read_text()==streamed
    assert subprocess.check_output(['node',out],text=True).strip()=='42'
    src.write_text('const n: number = "oops";')
    failure=run('--noEmit','main.ts',expected=2)
    run('--noEmit','--noEmitOnError','main.ts',expected=2)
    assert 'error TS2322:' in failure.stderr, failure.stderr
    assert out.read_text()==streamed
    src.write_text('declare let a:{b?:{c:string}}|undefined; type C=typeof a.b.c;')
    ordered=run('--noEmit','main.ts',expected=2).stderr
    assert re.findall(r'error TS(\d+):',ordered)==['18048','2532'], ordered
    # Syntax diagnostics suppress jump errors. The first invalid statement
    # in an ambient list gets TS1036 and later jumps get their own errors.
    for name, source, codes in [
        ('main.ts', 'public break;', ['1128']),
        ('main.ts', 'declare namespace A {break; continue;}', ['1036', '1104']),
        ('jumps.d.ts', 'break; continue;', ['1036', '1104']),
        ('main.ts', 'break; continue;', ['1105', '1104']),
    ]:
        Path(work, name).write_text(source)
        jumps = run('--noEmit', name, expected=2).stderr
        assert re.findall(r'error TS(\d+):', jumps) == codes, jumps
    Path(work, 'jumps.d.ts').unlink()
    src.write_text('/*😀*/ let x = ;')
    failure=run('--noEmit','main.ts',expected=2)
    assert 'main.ts(1,16): error TS1109:' in failure.stderr, failure.stderr
    src.write_text("function f(: number) { return missing; }\nconst x:number='bad';")
    ordinary=run('--noEmit','main.ts',expected=2).stderr
    assert 'TS1138' in ordinary and 'TS2322' not in ordinary, ordinary
    recovered=run('--noWrite','main.ts',expected=1).stderr
    assert all(f'TS{code}' in recovered for code in (1138,2304,2322)), recovered
    assert "Parameter ':'" not in recovered, recovered
    src.write_text("var v = (a): => {};\ndeclare function dec<T>(target:T):T;\nenum E { @dec A }")
    recovered=run('--noWrite','main.ts',expected=1).stderr
    assert re.findall(r'error TS(\d+):', recovered) == ['2304','1005','1005','1132','1146','2304','1128'], recovered
    assert "Cannot find name 'a'." in recovered and "Cannot find name 'A'." in recovered, recovered
    for malformed, count in [('class C { public {[name:string]:Value}; }', 1),
                             ('var x = { private [x: string]: string; }', 2)]:
        src.write_text(malformed)
        recovered=run('--noWrite','--strict','false','main.ts',expected=1).stderr
        assert recovered.count('error TS2693:') == count, recovered
    src.write_text("let x: number = null; class Foo { value: number; } function f(z) { return z; }")
    run('--noEmit','--strict','false','main.ts')
    for flag, code in [('--strictPropertyInitialization',2564),('--strictNullChecks',2322),('--noImplicitAny',7006)]:
        flags = [flag, 'true', '--strict', 'false']
        if code == 2564:
            flags += ['--strictNullChecks', 'true']
        result = run('--noEmit', *flags, 'main.ts', expected=2)
        assert f'error TS{code}:' in result.stderr, result.stderr
    result = run('--noEmit','--strictNullChecks','false','--strictPropertyInitialization','true','main.ts',expected=2)
    assert 'TS5052' in result.stderr
    run('--unknown','main.ts',expected=1)
    run('--noEmit','--stdout','main.ts',expected=1)
    Path(work,'defs.d.ts').write_text('declare const n: number;')
    run('defs.d.ts')
    assert not Path(work,'defs.d.js').exists()
print('CLI checks passed')

with tempfile.TemporaryDirectory() as work:
    lib = Path(work,'lib.ts')
    lib.write_text("export interface Item { price: number }\nexport const amount = 5;\nexport function square(x: number): number { return x * x; }")
    src=Path(work,'main.ts')
    src.write_text("import { Item, square as sq, amount } from './lib.js';\nconst item: Item = { price: sq(amount) };")
    run('--noEmit','main.ts')
    src.write_text("import { Item, square as sq, amount } from './lib.js';\nconst flag: boolean = amount;\nsq('oops');\nconst item: Item = {};")
    result=run('--noEmit','main.ts',expected=2)
    for code in (2322,2345,2741):
        assert f'error TS{code}:' in result.stderr, result.stderr
    src.write_text("import { nope } from './lib';")
    assert 'TS2305' in run('--noEmit','main.ts',expected=2).stderr
    src.write_text("import { x } from './missing';")
    assert 'TS2307' in run('--noEmit','main.ts',expected=2).stderr
    src.write_text("import { amount } from './lib'; export const value = amount;")
    lib.write_text("import { value } from './main'; export const amount = 1;")
    run('--noEmit','main.ts','lib.ts')
print('Module checks passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    (root/'src').mkdir()
    (root/'src/main.ts').write_text('const n: number = null;')
    (root/'src/ignored.ts').write_text('missing;')
    (root/'tsconfig.json').write_text('''{
        // CLI flags override the project.
        "compilerOptions": {"strict": false, "outDir": "dist",},
        "include": ["src/**/*.ts"],
        "exclude": ["src/ignored.ts"],
    }''')
    # Without `rootDir`, output keeps the path from the project, which is an error if that nests it.
    assert 'tsconfig.json(3,46): error TS5011' in run('-p','.',expected=2).stderr
    assert (root/'dist/src/main.js').exists()
    (root/'tsconfig.json').write_text((root/'tsconfig.json').read_text().replace('"outDir"','"rootDir": ".", "outDir"'))
    run('-p','.')
    assert (root/'dist/src/main.js').exists()
    assert not (root/'src/main.js').exists()
    assert 'TS2322' in run('--noEmit','--strict',expected=2).stderr
    run('--noEmit','--project','tsconfig.json')
    assert 'TS5042' in run('-p','.','src/main.ts',expected=1).stderr
    # Discovery starts in the invocation directory even for explicit input
    # files. An explicit project has priority over automatic discovery.
    conflict = ("error TS5112: tsconfig.json is present but will not be loaded if files are "
                "specified on commandline. Use '--ignoreConfig' to skip this error.")
    assert run('--noEmit','src/main.ts',expected=1).stderr.strip() == conflict
    for value in ('false', 'null'):
        assert run('--ignoreConfig',value,'src/main.ts',expected=1).stderr.strip() == conflict
    for args in [('--ignoreConfig',), ('--ignoreConfig','true')]:
        assert 'TS2322' in run('--noEmit',*args,'src/main.ts',expected=2).stderr
    run('--noEmit','--ignoreConfig')
    run('--noEmit','--ignoreConfig','-p','.')
    assert 'TS5081' in run('-p','src',expected=1).stderr
    assert 'TS5058' in run('-p','missing',expected=1).stderr
    (root/'project.config').write_text('{"compilerOptions":{"strict":false},"files":["src/main.ts"]}')
    run('--noEmit','-p','project.config')
    absent = run('--ignoreConfig','--noEmit','absent.ts',expected=2).stderr
    assert 'TS6053' in absent and 'Root file specified for compilation' in absent
    work = root/'src'
    assert run('--noEmit','main.ts',expected=1).stderr.strip() == conflict
    run('--noEmit')
    inherited = run('--noEmit','--strict',expected=2).stderr
    assert inherited.startswith('main.ts(1,7): error TS2322:'), inherited
    (work/'tsconfig.json').write_text('{"compilerOptions":{"strict":true},"files":["main.ts"]}')
    assert 'TS2322' in run('--noEmit',expected=2).stderr
    run('--noEmit','-p','..')
print('Project checks passed')

with tempfile.TemporaryDirectory() as work:
    src=Path(work,'main.ts')
    for codec,bom in [('utf-16-le',b'\xff\xfe'),('utf-16-be',b'\xfe\xff'),('utf-8',b'\xef\xbb\xbf')]:
        src.write_bytes(bom+'let x: number = "a";'.encode(codec))
        assert 'main.ts(1,5): error TS2322' in run('--noEmit','main.ts',expected=2).stderr
    src.write_bytes(b'/\x80/u')
    run('--noEmit','main.ts')
print('Source decoding checks passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    (root/'a.ts').write_text('const n = 1;')
    (root/'b.ts').write_text('const y: string = n;')
    assert "TS2322" in run('--noEmit','a.ts','b.ts',expected=2).stderr
    (root/'b.ts').write_text('export {}; function f(a: number, _b: number) { const unused = 0; return 1; }')
    result=run('--noEmit','--noUnusedParameters','--noUnusedLocals','b.ts',expected=2)
    assert result.stderr.count("TS6133") == 3, result.stderr
    (root/'c.js').write_text('notDeclared;')
    assert 'TS6504' in run('--noEmit','c.js',expected=2).stderr
    run('--noEmit','--allowJs','c.js')
    assert 'TS2304' in run('--noEmit','--checkJs','c.js',expected=2).stderr
print('Shared scopes and compiler flag checks passed')

with tempfile.TemporaryDirectory() as work:
    package = Path(work,'node_modules/my-lib')
    package.mkdir(parents=True)
    (package/'package.json').write_text('{"types":"defs.d.ts"}')
    (package/'defs.d.ts').write_text('export declare function read(): number;')
    src=Path(work,'main.ts')
    src.write_text("import { read } from 'my-lib'; const s: string = read();")
    assert 'TS2322' in run('--noEmit','main.ts',expected=2).stderr
    src.write_text("import { read } from 'missing-lib';")
    assert 'TS2307' in run('--noEmit','main.ts',expected=2).stderr
    src.write_text("import * as lib from 'my-lib'; const s: string = lib.read();")
    assert 'TS2322' in run('--noEmit','main.ts',expected=2).stderr
print('Package resolution checks passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    (root/'lib').mkdir()
    (root/'lib/global.d.ts').write_text('declare const total: number;')
    (root/'lib/mod.ts').write_text('export const name = "user";')
    (root/'app.ts').write_text('/// <reference path="/lib/global.d.ts" />\nimport {name} from "/lib/mod"; const count: number = total; const label: string = name;')
    run('--noEmit', '--virtualRoot', work, 'app.ts')
    run('--noEmit', '--virtualRoot', '', 'app.ts')
    (root/'app.ts').write_text("/// <reference path='lib/global.d.ts' />\nconst flag: boolean = total;")
    assert 'TS2322' in run('--noEmit', 'app.ts', expected=2).stderr
print('Reference directive checks passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    (root/'lib.ts').write_text('export const x = 1;')
    (root/'app.mts').write_text('import {x} from "./lib"; const f = <T>(a:T)=>a;')
    result = run('--noEmit','--module','nodenext','app.mts',expected=2).stderr
    assert "TS2835" in result and "./lib.js" in result and "TS7060" in result, result
    (root/'app.mts').write_text('import {x} from "./lib.js"; const f = <T,>(a:T)=>a;')
    run('--noEmit','--module','nodenext','app.mts')
    (root/'package.json').write_text('{"type":"module"}')
    (root/'index.ts').write_text('import "./lib";')
    assert "TS5110" in run('--noEmit','--moduleResolution','nodenext','index.ts',expected=2).stderr
    assert "TS2835" in run('--noEmit','--module','nodenext','--moduleResolution','nodenext','index.ts',expected=2).stderr
    run('--noEmit','--moduleResolution','bundler','index.ts')
print('ES module resolution checks passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    app = root/'app.tsx'
    app.write_text('const x = <div a="hi"><span/><Missing/></div>')
    errors = run('--noEmit','--jsx','preserve','app.tsx',expected=2).stderr
    assert errors.count('TS7026') == 3 and errors.count('TS2304') == 1,errors
    app.write_text('declare namespace JSX { interface IntrinsicElements { div: {}; } } const x = <div><span/></div>')
    errors = run('--noEmit','--jsx','preserve','app.tsx',expected=2).stderr
    assert errors.count("TS2339") == 1 and "TS7026" not in errors,errors
print('JSX namespace checks passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    (root/'lib.ts').write_text('export const x = 1;')
    (root/'app.ts').write_text('import {x} from "./lib"; const z: string = x;')
    assert "TS2307" in run('--noEmit','--noResolve','app.ts',expected=2).stderr
    errors = run('--noResolve','--noEmitOnError','lib.ts','app.ts',expected=1).stderr
    assert "TS2322" in errors and "TS2307" not in errors,errors
    assert not list(root.glob('*.js'))
    (root/'app.ts').write_text('import {x} from "./lib"; const z: number = x;')
    run('--noEmitOnError','lib.ts','app.ts')
    assert (root/'lib.js').exists() and (root/'app.js').exists()
    (root/'lib.ts').write_text('export const x: number = "bad";')
    out = run('--noEmitOnError','--stdout','app.ts',expected=1)
    assert not out.stdout and 'TS2322' in out.stderr
print('Whole-program emission checks passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    pkg = root/'node_modules/pkg'
    pkg.mkdir(parents=True)
    (pkg/'package.json').write_text('{"exports":{".":{"import":{"types":"./main.d.mts"},"require":"./main.cjs"},"./sub":"./sub.js"}}')
    (pkg/'main.d.mts').write_text("export declare const value: number;")
    (pkg/'main.d.cts').write_text("export declare const value: string;")
    (pkg/'sub.d.ts').write_text("export declare const sub: boolean;")
    (root/'package.json').write_text('{"imports":{"#alias":"pkg/sub"}}')
    (root/'app.mts').write_text('import {value} from "pkg"; import {sub} from "#alias"; const a:number=value; const b:boolean=sub;')
    (root/'app.cts').write_text('import {value} from "pkg"; const a:string=value;')
    run('--noEmit','--module','nodenext','app.mts','app.cts')
    (root/'app.ts').write_text('import "missing-package";')
    assert "TS2882" in run('--noEmit','app.ts',expected=2).stderr
    run('--noEmit','--noUncheckedSideEffectImports','false','app.ts')
print('Package export and import map checks passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    (root/'lib.ts').write_text('export const value = 2; export interface Item {id:number}')
    (root/'a.ts').write_text('export {value as num, type Item} from "./lib"; export * from "./b";')
    (root/'b.ts').write_text('export * from "./a";')
    (root/'app.ts').write_text('import {num,Item} from "./b"; import * as ns from "./a"; const s:string=num; const b:boolean=ns.num; const obj: Item = {};')
    errors = run('--noEmit','app.ts',expected=2).stderr
    assert errors.count("TS2322")==2 and "TS2741" in errors and "TS2305" not in errors,errors
print('Re-export checks passed')

with tempfile.TemporaryDirectory() as work:
    src=Path(work,'main.ts')
    src.write_text('export {}; const a = 1n, b = /x/ds, c = /x/v; await Promise.resolve(1);')
    result=run('--noEmit','--target','es2015','--module','commonjs','main.ts',expected=2).stderr
    assert 'TS2737' in result and result.count('TS1501')==3 and 'TS1378' in result,result
    run('--noEmit','--target','es2024','--module','esnext','main.ts')
    assert "TS5110" in run('--noEmit','--moduleResolution','node16','main.ts',expected=2).stderr
    assert "TS5109" in run('--noEmit','--module','node18','--moduleResolution','bundler','main.ts',expected=2).stderr
print('Target checks passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    (root/'lib.js').write_text('export const x = 1;')
    (root/'common.js').write_text('module.exports = { a: 2 };')
    (root/'main.ts').write_text('import {x} from "./lib"; import lib from "./common"; const b:boolean=x; const s:string=lib.a;')
    errors = run('--allowJs','--noEmit','main.ts',expected=2).stderr
    assert errors.count("TS2322")==2, errors
    assert run('--noEmit','main.ts',expected=2).stderr.count("TS7016")==2
    assert "TS5052" in run('--noEmit','--allowJs','false','--checkJs','main.ts',expected=2).stderr
print('JavaScript dependency checks passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    (root/'lib.ts').write_text('export const answer = 42;\nexport function add(x: number) { return x + 1; }')
    run('--declaration','--outDir','build','--declarationDir','types','lib.ts')
    assert (root/'build/lib.js').is_file()
    declarations = (root/'types/lib.d.ts').read_text()
    assert "export declare const answer = 42;" in declarations and "export declare function add(x: number): number;" in declarations,declarations
    result = run('-d','--emitDeclarationOnly','--stdout','lib.ts')
    assert declarations == result.stdout
    assert "TS5069" in run('--emitDeclarationOnly','lib.ts',expected=2).stderr
    for ext in ['mts','cts']:
        (root/f'main.{ext}').write_text('export const answer = 42;')
        run('--declaration','--emitDeclarationOnly',f'main.{ext}')
        assert (root/f'main.d.{ext}').is_file()
        assert not (root/f'main.{ext[0]}js').exists()
print('Declaration checks passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    src = root/'main.ts'
    lib = root/'dep.ts'
    lib.write_text('export const value = 2;')
    src.write_text('import {value} from "./dep"; const s:string=value;')
    run('--noCheck','--outDir','build','main.ts')
    assert (root/'build/dep.js').is_file() and (root/'build/main.js').is_file()
    src.write_text('const x = ;')
    assert "TS1109" in run('--noEmit','--noCheck','main.ts',expected=2).stderr
    src.write_text('const x = 1;')
    js = root/'main.js'
    js.write_text('const safe = true;')
    assert "TS5055" in run('--allowJs','main.js',expected=1).stderr
    assert js.read_text()=='const safe = true;'
    js.unlink()
    js.symlink_to(src)
    assert 'TS5055' in run('main.ts',expected=1).stderr
    assert src.read_text()=='const x = 1;'
print('Output safety checks passed')

with tempfile.TemporaryDirectory() as work:
    src = Path(work, 'bad.ts')
    for quote in ("'", '"', "`"):
        src.write_text("export const x = " + quote + "😀")
        for options in (['--noEmit'], ['--declaration', '--declarationMap', '--outDir', 'build']):
            message = run(*options, 'bad.ts', expected=2).stderr
            assert ('TS1160' if quote == "`" else 'TS1002') in message, message
print('Unterminated multibyte literals passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    (root/'lib').mkdir()
    (root/'app').mkdir()
    (root/'lib/value.ts').write_text('export const answer = 42;')
    (root/'base.json').write_text('''{
        "compilerOptions": {"outDir":"dist", "rootDir":".", "noEmit":true,
            "paths":{"*":["./missing/*"], "@lib/*":["./old/*","./lib/*"]}}
    }''')
    (root/'app/tsconfig.json').write_text('''{"extends":"../base",
        "files":["main.ts"], "compilerOptions":{"noEmit":false}}''')
    main=root/'app/main.ts'
    main.write_text('import { answer } from "@lib/value"; const n: number = answer;')
    run('-p','app')
    assert (root/'dist/app/main.js').exists() and (root/'dist/lib/value.js').exists()
    main.write_text('import { answer } from "@lib/value"; const n: string = answer;')
    assert 'TS2322' in run('-p','app','--noEmit',expected=2).stderr
    (root/'base.json').write_text('{"extends":"./app/tsconfig.json"}')
    assert 'TS18000' in run('-p','app',expected=1).stderr
    (root/'base.json').write_text('{"extends":"./absent"}')
    assert 'TS6053' in run('-p','app',expected=1).stderr
print('Configuration inheritance and alias checks passed')

with tempfile.TemporaryDirectory() as work:
    src=Path(work,'main.ts')
    src.write_text('try {} catch (e) { e.message; }')
    assert 'TS18046' in run('--noEmit','main.ts',expected=2).stderr
    run('--noEmit','--useUnknownInCatchVariables','false','main.ts')
    src.write_text('try {} catch (e: any) { e.message; }')
    run('--noEmit','main.ts')
    src.write_text('try {} catch (e: string) {}')
    assert 'TS1196' in run('--noEmit','main.ts',expected=2).stderr
    src.write_text('switch (1 as number) { case 0: case 1: console.log(1); case 2: break; }')
    assert run('--noEmit','--noFallthroughCasesInSwitch','main.ts',expected=2).stderr.count('TS7029')==1
    run('--noEmit','main.ts')
    src.write_text('let x = 1; ' + '++'*48 + 'x;')
    # A non-reference update chain must finish within the standard CLI timeout.
    proc=subprocess.run([exe,'--noEmit','main.ts'],cwd=work,capture_output=True,timeout=10)
    assert proc.returncode == 2 and b'TS1109' in proc.stderr, proc
    src.write_text('let x=1; ++(++x); 3++;')
    assert run('--noEmit','main.ts',expected=2).stderr.count('TS2357')==2
print('Catch variable and control flow checks passed')

with tempfile.TemporaryDirectory() as work:
    src=Path(work,'main.ts')
    src.write_text('declare const dec: any; @dec class A { constructor(@dec x: number) {} }')
    assert 'TS1206' in run('--noEmit','main.ts',expected=2).stderr
    run('--noEmit','--experimentalDecorators','main.ts')
    src.write_text('declare const dec: any; @dec function f() {} class A { @dec constructor() {} }')
    assert run('--noEmit','main.ts',expected=2).stderr.count('TS1206')==2
print('Decorator placement checks passed')

with tempfile.TemporaryDirectory() as work:
    root=Path(work)
    (root/'tsconfig.json').write_text('{"compilerOptions":{"target":"es2022","module":"commonjs","strict":true,"outDir":"out","experimentalDecorators":true,"emitDecoratorMetadata":true},"files":["main.ts"]}')
    (root/'inject.ts').write_text("""(Reflect as any).metadata = (key: string, value: unknown) => (target: any) => { notes.push([target.name, key, value]); };
export const notes: any[][] = [];
export const injected: any = (target: any) => target;
""")
    (root/'service.ts').write_text("""import { injected } from './inject';
import type { Settings } from './types';
import { Clock } from './clock';
@injected export class Service { constructor(public clock: Clock, public settings: Settings, public names: string[]) {} }
""")
    (root/'clock.ts').write_text("export class Clock { now(): number { return 1; } }")
    (root/'types.ts').write_text("export interface Settings { fast: boolean }")
    (root/'main.ts').write_text("""import { notes } from './inject';
import { Service } from './service';
import { Clock } from './clock';
const [name, key, types] = notes[0]!;
console.log(name === Service.name, key, types[0] === Clock, types.slice(1).map((x: Function) => x.name).join());
""")
    # Metadata is there whether or not errors are looked for.
    for more in [[], ['--noCheck']]:
        run('-p','tsconfig.json',*more)
        shown=subprocess.run(['node','out/main.js'],cwd=work,capture_output=True,text=True)
        assert shown.stdout=='true design:paramtypes true Object,Array\n', shown
    run('-p','tsconfig.json','--emitDecoratorMetadata','false')
    assert '__metadata' not in (root/'out/service.js').read_text() and '__decorate' in (root/'out/service.js').read_text()
with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    (root/'clock.ts').write_text('export class Clock { readonly at: number = 1 }')
    (root/'service.ts').write_text("""import { Clock } from "./clock";
declare const injectable: ClassDecorator;
@injectable export class Service { constructor(public clock: Clock) {} }
""")
    # Declaration-only emit retains this import for the public type.
    run('--noCheck', '--emitDeclarationOnly', '--declaration', '--target', 'esnext',
        '--experimentalDecorators', '--emitDecoratorMetadata', '--isolatedDeclarations',
        '--outDir', 'types', 'service.ts')
    assert {path.name for path in (root/'types').iterdir()} == {'clock.d.ts', 'service.d.ts'}
    assert (root/'types/service.d.ts').read_text() == """import { Clock } from "./clock";
export declare class Service {
    clock: Clock;
    constructor(clock: Clock);
}
"""
print('Decorator metadata checks passed')

with tempfile.TemporaryDirectory() as work:
    src=Path(work,'main.ts')
    src.write_text('function f() { return; console.log(1); console.log(2); }')
    run('--noEmit','main.ts')
    assert run('--noEmit','--allowUnreachableCode','false','main.ts',expected=2).stderr.count('TS7027')==1
    src.write_text('loop: while (true) { break loop; } console.log(1);')
    run('--noEmit','--allowUnusedLabels','false','--allowUnreachableCode','false','main.ts')
    src.write_text('unused: while (true) { break; }')
    assert 'TS7028' in run('--noEmit','--allowUnusedLabels','false','main.ts',expected=2).stderr
print('Reachability checks passed')

with tempfile.TemporaryDirectory() as work:
    src=Path(work,'main.js')
    src.write_text('/** @param {number} n @returns {number} */\nfunction double(n) { return n * 2; }\ndouble("a");')
    err=run('--noEmit','--checkJs','main.js',expected=2).stderr
    assert 'TS2345' in err and 'TS7006' not in err,err
    src.write_text('/** @type {string} */ const value = 42;')
    assert 'TS2322' in run('--noEmit','--checkJs','main.js',expected=2).stderr
    src.write_text('/** @param {number} [n] */ const f = n => n; f(); f(1);')
    run('--noEmit','--checkJs','main.js')
    src.write_text('/** @template T @param {T} value @returns {T} */ function id(value) { return value; } id(1);')
    run('--noEmit','--checkJs','main.js')
print('JSDoc checks passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    data = root/'config.json'
    data.write_text('{"port":8080,"nested":{"mode":"dev"}}')
    src = root/'main.ts'
    src.write_text('import config from "./config.json"; const port: number = config.port; const mode:string = config.nested.mode;')
    run('--resolveJsonModule','--outDir','build','main.ts')
    assert data.read_bytes() == b'{"port":8080,"nested":{"mode":"dev"}}'
    assert (root/'build/config.json').read_bytes() == b'{ "port": 8080, "nested": { "mode": "dev" } }\n'
    assert not (root/'build/config.json.js').exists()
    src.write_text('import config = require("./config.json"); const port: string = config.port;')
    assert 'TS2322' in run('--resolveJsonModule','--noEmit','main.ts',expected=2).stderr
    data.write_text('{}\n{}')
    assert 'TS1012' in run('--resolveJsonModule','--noEmit','main.ts',expected=2).stderr
print('JSON module checks passed')

with tempfile.TemporaryDirectory() as work:
    src=Path(work,'main.js')
    src.write_text('/** @typedef {object} Settings\n * @property {number} port */\n/** @type {Settings} */ const settings = {port:"wrong"};')
    err=run('--noEmit','--checkJs','main.js',expected=2).stderr
    assert 'TS2322' in err and 'TS2304' not in err,err
    src.write_text('/** @template T\n * @callback Identity\n * @param {T} value\n * @return {T} */\n/** @type {Identity<number>} */ const identity = value => value;')
    run('--noEmit','--checkJs','main.js')
print('JSDoc alias checks passed')

with tempfile.TemporaryDirectory() as work:
    src=Path(work,'main.ts')
    src.write_text('var b:boolean; class C { [b](){} [true](){} }')
    err=run('--noEmit','main.ts',expected=2).stderr
    assert err.count("TS2464")==2 and 'TS2454' not in err,err
    src.write_text('const obj = { ["key"]: 42 }; const wrong: string = obj.key;')
    assert "TS2322" in run('--noEmit','main.ts',expected=2).stderr
    src.write_text('class C { [this.foo()](){} foo(){ return 1; } }')
    assert "TS2465" in run('--noEmit','main.ts',expected=2).stderr
print('Computed property checks passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    (root/'lib.ts').write_text('export class Thing {} export const answer=42;')
    src=root/'main.ts'
    src.write_text('import {type Thing as T, answer} from "./lib"; const n: number = answer; let t: T;')
    run('--noEmit','main.ts')
    src.write_text('import type {Thing as T} from "./lib"; new T();')
    assert "TS1361" in run('--noEmit','main.ts',expected=2).stderr
    (root/'forward.ts').write_text('export type {Thing as Alias} from "./lib";')
    src.write_text('import {Alias} from "./forward"; new Alias();')
    assert "TS1362" in run('--noEmit','main.ts',expected=2).stderr
print('Type-only import checks passed')

with tempfile.TemporaryDirectory() as work:
    import base64, json
    root = Path(work)
    src = root/'main.ts'
    src.write_text('const n: number = 42;\nconsole.log(n);\n')
    run('--sourceMap','--inlineSources','--outDir','build','main.ts')
    js = root/'build/main.js'
    sm = root/'build/main.js.map'
    data=json.loads(sm.read_bytes())
    assert data['version']==3 and data['file']=='main.js' and data['mappings']
    assert data['sources']==['../main.ts'] and data['sourcesContent']==[src.read_text()],data
    assert js.read_text().endswith('//# sourceMappingURL=main.js.map')
    assert subprocess.check_output(['node','--enable-source-maps',js],text=True).strip()=='42'
    result=run('--stdout','--inlineSourceMap','--inlineSources','main.ts')
    data=json.loads(base64.b64decode(result.stdout.split('base64,')[1],validate=True))
    assert data['sources']==['main.ts'] and data['sourcesContent']==[src.read_text()]
    assert not (root/'main.js.map').exists()
    assert 'TS5051' in run('--inlineSources','main.ts',expected=2).stderr
    assert 'TS5053' in run('--sourceMap','--inlineSourceMap','main.ts',expected=2).stderr
print('Source map checks passed')

with tempfile.TemporaryDirectory() as work:
    src=Path(work,'main.js')
    src.write_text('const x = 1 as number; let b = x!; class C<T> implements I { readonly a?:number; }')
    err=run('--noEmit','--allowJs','main.js',expected=2).stderr
    for pos,code in [(16,8016),(32,8013),(44,8004),(47,8005),(62,8009),(72,8009),(74,8010)]:
        assert f'(1,{pos}): error TS{code}:' in err,err
    src.write_text('let x = 1; const eq = x < 3 && x > 0;')
    run('--noEmit','--allowJs','main.js')
print('JavaScript grammar checks passed')

with tempfile.TemporaryDirectory() as work:
    src=Path(work,'main.js')
    src.write_text('let x:number = 1;')
    err=run('--noWrite','--allowJs','main.js',expected=1).stderr
    assert 'TS5055' in err and 'TS8010' in err,err
    assert 'TS5055' not in run('--noWrite','--allowJs','--noEmit','main.js',expected=1).stderr
    src.write_text('const n = 1;')
    run('--noWrite','--allowJs','--outDir','build','main.js')
    assert not (Path(work)/'build').exists()
print('Output preflight checks passed')

with tempfile.TemporaryDirectory() as work:
    src=Path(work,'main.ts')
    src.write_text('class A { #a=1; get value(){return 1;} x=1; }\n'
        'class B extends A { value=2; get x(){return 0;} z=this.a; a=4; constructor(){ this.a=0; super() } }\n'
        'const b = new B(); b.#a;\nclass C { private #q=1; r=this.s; s=2; }')
    err=run('--noEmit','main.ts',expected=2).stderr
    for code in (2610,2611,2729,17009,18013,18010):
        assert f'TS{code}' in err,err
    src.write_text('class D { f=()=>this.x; x=1; } class E { y=this.z; constructor(public z:number){} }')
    assert run('--noEmit','main.ts',expected=2).stderr.count('TS2729')==1
    run('--noEmit','--useDefineForClassFields','false','main.ts')
print('Class initialization and private member checks passed')

with tempfile.TemporaryDirectory() as work:
    src = Path(work, 'main.ts')
    src.write_text('class A { x = 1; }\nconsole.log(new A().x);\n')
    out = Path(work, 'main.js')
    # Fields are defined from ES2022 on, unless the option says otherwise.
    for args, kept, defined in [
        (['--target', 'es2022'], True, False), (['--target', 'es2021'], False, False),
        (['--target', 'es2021', '--useDefineForClassFields', 'true'], False, True),
        (['--target', 'es2022', '--useDefineForClassFields', 'false'], False, False),
    ]:
        run(*args, 'main.ts')
        js = out.read_text()
        assert ('    x = 1;' in js, 'Object.defineProperty(this, "x"' in js, 'this.x = 1;' in js) == (kept, defined, not kept and not defined), js
        assert subprocess.check_output(['node', out], text=True) == '1\n'
    Path(work, 'tsconfig.json').write_text('{"compilerOptions": {"target": "es2015", "useDefineForClassFields": true}, "files": ["main.ts"]}')
    run('-p', 'tsconfig.json')
    assert 'Object.defineProperty(this, "x"' in out.read_text()
    print('Class field options passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    src = root/'src'
    src.mkdir()
    main = src/'main.js'
    main.write_text('const n = 1;')
    run('--noWrite','--allowJs','--outDir',str(root/'out'),str(main))
    run('--allowJs','--outDir','out',str(main),'--sourceMap')
    assert (root/'out/main.js').is_file()
    assert json.loads((root/'out/main.js.map').read_text())['sources']==['../src/main.js']
    assert main.read_text()=='const n = 1;'
print('Inferred root directory checks passed')

with tempfile.TemporaryDirectory() as work:
    src=Path(work,'main.ts')
    src.write_text('console.log(Symbol(), new Map(), BigInt(2));')
    err=run('--noEmit','--lib','es5','main.ts',expected=2).stderr
    assert 'TS2584' in err and 'TS2585' in err and err.count('TS2583')==2,err
    run('--noEmit','--lib','es2020,dom','main.ts')
    src.write_text('const n = 1;')
    assert run('--noEmit','--noLib','main.ts',expected=2).stderr.count('TS2318')==10
    assert run('--noEmit','--strict','false','--noLib','main.ts',expected=2).stderr.count('TS2318')==8
    src.write_text('const f: (x:string|number)=>void = (x:string) => {};')
    run('--noEmit','--strictFunctionTypes','false','main.ts')
    assert 'TS2322' in run('--noEmit','--strictFunctionTypes','main.ts',expected=2).stderr
print('Library and function variance checks passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    (root/'lib.ts').write_text('export let value=1; export function set(n:number) { value=n; } export default 42;')
    (root/'barrel.ts').write_text('export {value as result, set} from "./lib";')
    (root/'main.ts').write_text('import answer from "./lib"; import * as api from "./barrel"; api.set(answer); console.log(api.result);')
    run('--module','commonjs','--outDir','build','main.ts')
    assert subprocess.check_output(['node',root/'build/main.js'],text=True).strip()=='42'
    (root/'main.cts').write_text('export function double(n:number){return n*2;}')
    run('--module','nodenext','main.cts')
    assert subprocess.check_output(['node','-p','require("./main.cjs").double(21)'],cwd=work,text=True).strip()=='42'
print('CommonJS execution checks passed')

with tempfile.TemporaryDirectory() as work:
    src=Path(work,'main.js')
    src.write_text('const n = 1;')
    run('--noWrite','--allowJs','--suppressOutputPathCheck','main.js')
    assert 'TS5055' in run('--suppressOutputPathCheck','--allowJs','main.js',expected=1).stderr
    assert src.read_text()=='const n = 1;'
print('Write protection with diagnostic-only options passed')

with tempfile.TemporaryDirectory() as work:
    root=Path(work)
    (root/'lib.mts').write_text('export const answer = 42;')
    main=root/'main.cts'
    main.write_text('import {answer} from "./lib.mjs"; console.log(answer);')
    assert "TS1479" in run('--noEmit','--module','node16','main.cts',expected=2).stderr
    run('--noEmit','--module','nodenext','main.cts')
    main.write_text('export {}; console.log(import.meta.url);')
    assert "TS1470" in run('--noEmit','--module','nodenext','main.cts',expected=2).stderr
    main.write_text('export {}; await Promise.resolve();')
    assert "TS1309" in run('--noEmit','--module','nodenext','main.cts',expected=2).stderr
    (root/'settings.json').write_text('{"value":1}')
    es=root/'app.mts'
    es.write_text('import settings from "./settings.json";')
    assert "TS1543" in run('--noEmit','--module','nodenext','app.mts',expected=2).stderr
    es.write_text('import settings from "./settings.json" with { type: "json" };')
    run('--noEmit','--module','nodenext','app.mts')
    es.write_text('export {}; console.log(import.meta.url); await Promise.resolve();')
    run('--noEmit','--module','EsNeXt','--moduleResolution','BuNdLeR','app.mts')
    assert "TS1309" in run('--noEmit','--module','nOdENeXt','main.cts',expected=2).stderr
    (root/'view.tsx').write_text('export const element = <div />;')
    run('--jsx','Preserve','--noCheck','view.tsx')
    assert (root/'view.jsx').exists() and '<div' in (root/'view.jsx').read_text()
    (root/'tsconfig.json').write_text('{"compilerOptions":{"module":"ESNext","moduleResolution":"Bundler","target":"ESNext"},"files":["app.mts"]}')
    run('--noEmit','-p','.')
print('Node module format checks passed')

with tempfile.TemporaryDirectory() as work:
    src=Path(work,'main.ts')
    for body,code in [
        ('function f() { await using x = null; }',2852),
        ('export using x = null;',1491),
        ('export await using x = null;',1495),
        ('if (true) using x = null;',1156),
    ]:
        src.write_text(body)
        assert f"TS{code}" in run('--noEmit','main.ts',expected=2).stderr
    src.write_text('async function f() { await using x = null; }')
    for args in [[], ['--target', 'es2026']]:
        missing = run('--noEmit', *args, 'main.ts', expected=2).stderr
        assert missing.count("TS2318") == 2 and "'AsyncDisposable'" in missing and "'Disposable'" in missing
    run('--noEmit','--target','esnext','main.ts')
print('Resource declaration contexts passed')

with tempfile.TemporaryDirectory() as work:
    root=Path(work)
    (root/'lib.ts').write_text('export interface I {} export const x = 1; export type { x as T };')
    main=root/'main.ts'
    main.write_text('import {T as A, I as B} from "./lib"; export {A, B};')
    for flag,codes in [('--isolatedModules',[1448,1205]),('--verbatimModuleSyntax',[1485,1484,1448,1205])]:
        errors=run('--noEmit',flag,'--module','esnext','main.ts',expected=2).stderr
        assert [int(code) for code in re.findall(r'error TS(\d+):',errors)]==codes, errors
    main.write_text('import type {T as A, I as B} from "./lib"; export type {A, B};')
    run('--noEmit','--verbatimModuleSyntax','--module','esnext','main.ts')
    main.write_text('import {x} from "./lib"; export {x};')
    errors=run('--noEmit','--verbatimModuleSyntax','--module','commonjs','main.ts',expected=2).stderr
    assert errors.count("TS1295")==2 and errors.count("TS1287")==1, errors
print('Verbatim imports and isolated re-exports passed')

with tempfile.TemporaryDirectory() as work:
    src=Path(work,'main.tsx')
    src.write_text('const view = <><div/><div/></>;')
    errors=run('--noEmit','--jsx','react-jsxdev','--jsxImportSource','preact','main.tsx',expected=2).stderr
    assert errors.count("TS2875")==1 and 'preact/jsx-dev-runtime' in errors, errors
    errors=run('--noEmit','--jsx','react','--jsxFactory','h','main.tsx',expected=2).stderr
    assert "TS2879" in errors and "TS17016" in errors and "requires 'h'" in errors,errors
    src.write_text('/** @jsx h */\n/** @jsxFrag Fragment */\ndeclare const h: any, Fragment: any; const view = <><div/></>;')
    run('--noEmit','--noImplicitAny','false','--jsx','react','main.tsx')
print('JSX runtime and fragment factory checks passed')

with tempfile.TemporaryDirectory() as work:
    root=Path(work)
    (root/'lib.ts').write_text('export interface I {} export const x = 1;')
    main=root/'main.ts'
    main.write_text('import type { I } from "./lib" with { type: "json" };')
    run('--noEmit','--module','es2015','main.ts')
    main.write_text('import { x } from "./lib" with { "resolution-mode": "require" };')
    assert "TS1454" in run('--noEmit','--module','esnext','main.ts',expected=2).stderr
    (root/'data.json').write_text('{"value":42}')
    (root/'app.mts').write_text('import { value } from "./data.json" with { type: "other" };')
    errors=run('--noEmit','--module','nodenext','app.mts',expected=2).stderr
    assert 'TS1543' in errors and 'TS1544' in errors, errors
print('Import attribute checks passed')

with tempfile.TemporaryDirectory() as work:
    root=Path(work)
    (root/'lib.d.ts').write_text('export const answer: number;')
    main=root/'main.ts'
    main.write_text('import lib from "./lib"; const n: number = lib.answer;')
    run('--noEmit','main.ts')
    main.write_text('import lib from "./lib"; const n: string = lib.answer;')
    assert "TS2322" in run('--noEmit','main.ts',expected=2).stderr
    main.write_text('export const x = 1; export = x;')
    errors=run('--noEmit','--module','esnext','main.ts',expected=2).stderr
    assert "TS1203" in errors and "TS2309" in errors,errors
    main.write_text('const x = 1; export = x;')
    run('--noEmit','--module','commonjs','main.ts')
    for flag in ['--esModuleInterop','--allowSyntheticDefaultImports']:
        assert 'TS5108' in run('--noEmit',flag,'false','main.ts',expected=2).stderr
print('Synthetic default and export assignment checks passed')

with tempfile.TemporaryDirectory() as work:
    root=Path(work)
    lib=root/'lib.js'
    lib.write_text('function f(a, b) { debugger; }')
    (root/'main.ts').write_text('f(); f(1); f(1,2); debugger;')
    run('--noEmit','--allowJs','lib.js','main.ts')
    lib.write_text('/** @param {number} a */\nfunction f(a, b) {}')
    errors=run('--noEmit','--allowJs','lib.js','main.ts',expected=2).stderr
    assert errors.count("TS2554")==2, errors
print('JavaScript parameter arity checks passed')

with tempfile.TemporaryDirectory() as work:
    src=Path(work,'main.ts')
    src.write_text('declare const item: HTMLSpanElement; new ResizeObserver(() => {});')
    run('--noEmit','main.ts')
    assert "TS2304" in run('--noEmit','--lib','es2022','main.ts',expected=2).stderr
    src.write_text('declare const ctx: DedicatedWorkerGlobalScope; fetch("/");')
    run('--noEmit','--lib','es2022,webworker','main.ts')
    assert "TS2304" in run('--noEmit','--lib','es2022,dom','main.ts',expected=2).stderr
print('DOM and worker library selection passed')

with tempfile.TemporaryDirectory() as work:
    root=Path(work)
    (root/'lib.ts').write_text('export let value = 0; export function inc() { value++; }')
    (root/'main.ts').write_text('import {value, inc} from "./lib"; inc(); console.log(value); function local(value:number) { return value; } console.log(local(7));')
    run('--module','commonjs','main.ts')
    assert subprocess.check_output(['node','main.js'],cwd=work,text=True).splitlines()==['1','7']
print('Live CommonJS bindings and shadowed names passed')

with tempfile.TemporaryDirectory() as work:
    root=Path(work)
    (root/'lib.js').write_text('/** @param {number} n */\nexports.twice = function(n) { return n * 2; };')
    run('--allowJs','--declaration','--emitDeclarationOnly','--outDir','types','lib.js')
    declaration=(root/'types/lib.d.ts').read_text()
    assert 'twice' in declaration and 'n: number' in declaration, declaration
    (root/'view.tsx').write_text('export const view = <section/>;')
    run('--jsx','preserve','--noCheck','--declaration','--emitDeclarationOnly','--outDir','types','view.tsx')
    assert 'view:' in (root/'types/view.d.ts').read_text()
print('JavaScript and JSX declaration output passed')

with tempfile.TemporaryDirectory() as work:
    root=Path(work)
    (root/'index.ts').write_text('export const answer = 42; export * from "./nested";')
    (root/'nested').mkdir()
    (root/'nested/index.ts').write_text('import {answer} from ".."; export const get = () => answer;')
    run('--noCheck','--rootDir','.','--outDir','build','index.ts','nested/index.ts')
    assert sorted(str(p.relative_to(root)) for p in root.glob('build/**/*.js')) == ['build/index.js','build/nested/index.js']
print('Directory import deduplication passed')

with tempfile.TemporaryDirectory() as work:
    src=Path(work,'main.ts')
    src.write_text('declare enum A { X } namespace Types { export type X = string; } const x = 1 as number;')
    run('--noEmit','--erasableSyntaxOnly','main.ts')
    src.write_text('enum E {A} namespace N { export const a=1; } class C { constructor(public x:string){} } const n=<number>1; export = E;')
    errors=run('--noEmit','--erasableSyntaxOnly','--module','commonjs','main.ts',expected=2).stderr
    assert errors.count("TS1294")==5,errors
print('Erasable syntax restrictions passed')

with tempfile.TemporaryDirectory() as work:
    Path(work,'value.ts').write_text('export const answer = 42;\n')
    Path(work,'main.ts').write_text("import {answer} from './value';\nexport const copy = answer;\n")
    run('--declaration','--emitDeclarationOnly','main.ts')
    assert Path(work,'main.d.ts').read_text() == 'export declare const copy = 42;\n'
    assert not Path(work,'main.js').exists()
    print('Cross-file declaration inference passed')

with tempfile.TemporaryDirectory() as work:
    root=Path(work)
    for name, text in {
        'node_modules/outer/package.json': '{"name":"outer","version":"1.0.0","types":"index.d.ts"}',
        'node_modules/outer/index.d.ts': 'import { Hidden } from "inner"; export declare function make(): Hidden;',
        'node_modules/outer/node_modules/inner/package.json': '{"name":"inner","version":"1.0.0","types":"index.d.ts"}',
        'node_modules/outer/node_modules/inner/index.d.ts': 'export interface Hidden { a: number }',
        'main.ts': 'import { make } from "outer";\nexport const x = make();\n',
        'other.ts': 'export const ok = 1;\n',
    }.items():
        (root/name).parent.mkdir(parents=True,exist_ok=True)
        (root/name).write_text(text)
    flags=['--declaration','--module','esnext','--moduleResolution','bundler','main.ts','other.ts']
    message="main.ts(2,14): error TS2883: The inferred type of 'x' cannot be named without a reference to 'Hidden' from 'outer/node_modules/inner'. This is likely not portable. A type annotation is necessary."
    # The file with the type gets JavaScript but no declarations. Other files get both.
    assert run('--outDir','out',*flags,expected=1).stderr.splitlines() == [message]
    assert sorted(p.name for p in (root/'out').iterdir()) == ['main.js','other.d.ts','other.js']
    assert message in run('--noEmit',*flags,expected=2).stderr
    assert message in run('--outDir','none','--noEmitOnError',*flags,expected=1).stderr
    assert not (root/'none').exists()
    # Without declarations nothing has to be named, and an annotation settles it.
    run('--noEmit',*flags[1:])
    (root/'main.ts').write_text('import { make } from "outer";\nexport const x: { a: number } = make();\n')
    run('--outDir','out',*flags)
    assert (root/'out/main.d.ts').read_text() == 'export declare const x: {\n    a: number;\n};\n'
    print('Unnameable declaration types passed')

with tempfile.TemporaryDirectory() as work:
    src=Path(work,'main.ts')
    src.write_text('import greet from "./dep"; export const result = greet("hello"); export * from "./dep";\n')
    Path(work,'dep.ts').write_text('export default (msg: string) => msg; export const a=1;\n')
    args=['--module','commonjs','--target','es2015','--importHelpers','main.ts']
    assert 'TS2354' in run(*args,expected=2).stderr
    lib=Path(work,'node_modules','tslib')
    lib.mkdir(parents=True)
    (lib/'index.d.ts').write_text('export declare function __importDefault(m: any): any;\n')
    error=run(*args,expected=2).stderr
    assert 'TS2343' in error and "'__exportStar'" in error, error
    (lib/'index.d.ts').write_text('export declare const __importDefault: any, __exportStar: any;\n')
    (lib/'index.js').write_text('exports.__importDefault = m => m; exports.__exportStar = (m, out) => {out.a = m.a};')
    run(*args)
    result=Path(work,'main.js').read_text()
    assert 'const tslib_1 = require("tslib");' in result and 'tslib_1.__importDefault(' in result and 'tslib_1.__exportStar(' in result, result
    subprocess.run(['node','-e',"const x=require('./main'); if(x.result!=='hello'||x.a!==1)process.exit(1)"],cwd=work,check=True)
    run('--module','commonjs','--noEmitHelpers','main.ts')
    js=Path(work,'main.js').read_text()
    assert 'var __importDefault' not in js and 'require("tslib")' not in js and '__importDefault(' in js
    print('External and suppressed CommonJS helpers passed')

with tempfile.TemporaryDirectory() as work:
    src = Path(work, 'surface.ts')
    flags = ['--noEmit', '--declaration', '--isolatedDeclarations', src.name]
    src.write_text("export const xs = [1, 2] as const; const local = () => 1; export function f(x = 3): number { return x; }")
    run(*flags)
    run('--noEmit', src.name)
    assert 'TS5069' in run('--isolatedDeclarations', src.name, expected=2).stderr
    src.write_text("export function f(x: number) { return x; } export const xs = [1,2]; export const y = f(2);")
    failure = run(*flags, expected=2)
    # TypeScript 7.1.2 points at the private parameter in a single return.
    assert re.findall(r'error TS(\d+):', failure.stderr) == ['9039', '9017', '9010'], failure.stderr
    assert "surface.ts(1,39): error TS9039: Type containing private name 'x'" in failure.stderr, failure.stderr
    src.write_text("export function f(x: string) { return x.trim(); } "
                   "export function g(x: unknown) { return typeof x === 'string'; } "
                   "export function h(x: number) { return `n=${x}`; }")
    failure = run(*flags, expected=2)
    assert re.findall(r'error TS(\d+):', failure.stderr) == ['9013', '9007'], failure.stderr
    src.write_text("export const x = { name: 1 + 1, method() {} }; export class C { value = Math.random(); }")
    failure = run(*flags, expected=2)
    assert re.findall(r'error TS(\d+):', failure.stderr) == ['9013', '9008', '9012'], failure.stderr
    # Declaration diagnostics follow semantic checking for the whole program.
    src.write_text("export function f(x: boolean) { if (x) return 1; return 2; }")
    bad = Path(work, 'other.ts')
    bad.write_text("export const n: number = 'bad';")
    for option, status in [('--noEmit', 2), ('--noEmitOnError', 1)]:
        result = run(option, '--declaration', '--isolatedDeclarations', src.name, bad.name, expected=status)
        assert re.findall(r'error TS(\d+):', result.stderr) == ['2322'], result.stderr
        assert not src.with_suffix('.d.ts').exists()
    result = run('--emitDeclarationOnly', '--declaration', '--isolatedDeclarations', src.name, bad.name, expected=1)
    # The CLI sorts across both phases by source file, even when emit is withheld.
    assert result.stderr.splitlines() == [
        "other.ts(1,14): error TS2322: Type 'string' is not assignable to type 'number'.",
        "surface.ts(1,17): error TS9007: Function must have an explicit return type annotation with --isolatedDeclarations.",
    ], result.stderr
    bad.write_text("// @ts-expect-error\nexport const n: number = 'bad';")
    result = run(*flags, bad.name, expected=2)
    assert re.findall(r'error TS(\d+):', result.stderr) == ['9007'], result.stderr
print('Isolated declaration surface checks passed')

with tempfile.TemporaryDirectory() as work:
    src = Path(work, 'icons.js')
    src.write_text('/** @typedef {Object} App\n * @property {Object} icons\n * @property {string} icons.small\n * @property {number} icons.large\n */\n/** @type {App} */ const app = { icons: { small: "x", large: 3 } };')
    run('--noEmit', '--checkJs', src.name)
    src.write_text(src.read_text().replace('large: 3', 'large: "x"'))
    assert 'TS2322' in run('--noEmit', '--checkJs', src.name, expected=2).stderr
print('Nested JSDoc properties passed')

with tempfile.TemporaryDirectory() as work:
    src = Path(work, 'attributes.tsx')
    src.write_text('declare namespace JSX { interface Element {} interface IntrinsicElements { div: { id: string }; } }\n'
                   'declare function Box(props: { x: string; handler?: (v: number) => void; }): JSX.Element;\n'
                   '<Box x={42} />;\n<Box x="ok" handler={v => {const t: string = v;}} />;\n'
                   '<Box />;\n<Box x="ok" extra={true} />;\n<div id={2} />;')
    errors = run('--noEmit', '--jsx', 'preserve', src.name, expected=2).stderr
    assert re.findall(r'error TS(\d+):', errors) == ['2322','2322','2741','2322','2322'], errors
    assert '(4,34)' in errors and "Property 'extra' does not exist" in errors
print('JSX attribute and callback checks passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    (root/'base').mkdir()
    (root/'app/src').mkdir(parents=True)
    (root/'base/options.json').write_text('''{
        "include":["${configDir}/src/**/*.ts"],
        "compilerOptions":{"outDir":"${configDir}/dist","rootDir":"${configDir}/src",
            "paths":{"~/*":["${configDir}/src/*"]},"skipLibCheck":true}
    }''')
    (root/'app/tsconfig.json').write_text('{"extends":"../base/options.json"}')
    (root/'app/src/types.d.ts').write_text('export interface Item { id: string }\nexport declare function item(): Item;')
    entry=root/'app/src/main.ts'
    entry.write_text('import {item} from "~/types"; const id: number = item().id;')
    assert 'TS2322' in run('-p','app','--noEmit',expected=2).stderr
    entry.write_text('import {item} from "~/types"; const id: string = item().id;')
    run('-p','app')
    assert (root/'app/dist/main.js').exists()
    print('Inherited configDir and lazy declaration resolution passed')

with tempfile.TemporaryDirectory() as work:
    Path(work, 'escape.ts').write_text(r'const \u0061 = 1; const value: string = a; const n: number = \u{61};')
    diagnostics = run('--noEmit','escape.ts',expected=2).stderr
    assert re.findall('error TS([0-9]+)',diagnostics) == ['2322'], diagnostics
    print('Escaped identifier resolution passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    (root/'app').mkdir()
    (root/'shared').mkdir()
    (root/'app/tsconfig.json').write_text('{"include":["../shared/**/*.ts","../shared/a.ts","local.ts"]}')
    (root/'shared/a.ts').write_text('const id: string = 42;')
    (root/'app/local.ts').write_text('const y = id;')
    (root/'app/ignored.ts').write_text('const z: number = "bad";')
    diagnostics = run('-p','app','--noEmit',expected=2).stderr
    assert diagnostics.count('TS2322') == 1 and 'a.ts' in diagnostics and 'TS2304' not in diagnostics, diagnostics
    print('Sibling and overlapping project includes passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    (root/'global.ts').write_text('type Local = number; declare global { interface Settings { x: Local } var settings: Settings; } export {};')
    (root/'user.ts').write_text('const n: string = settings.x; export {};')
    diagnostics = run('--noEmit','user.ts','global.ts',expected=2).stderr
    assert re.findall('error TS([0-9]+)',diagnostics) == ['2322'], diagnostics
    (root/'global.ts').write_text('declare global { interface Settings { x: string } }')
    assert 'TS2669' in run('--noEmit','--moduleDetection','legacy','global.ts',expected=2).stderr
    print('Global augmentation binding passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work).resolve()
    (root/'entry.ts').write_text('import { x } from "./dep"; const y: number = x;')
    (root/'dep.ts').write_text('export const x = "no";')
    # Check source order independently of installed library declarations.
    output = run('--listFilesOnly','--noLib','entry.ts')
    assert output.stdout.splitlines() == [str(root/'dep.ts'),str(root/'entry.ts')], output
    assert not output.stderr and not list(root.glob('*.js'))
    assert 'TSBL' in run('-v').stdout
    (root/'src').mkdir()
    (root/'src/a.ts').write_text('const n: number = "skip checking";')
    (root/'tsconfig.json').write_text('{"compilerOptions":{"outDir":"dist"},"include":["src"]}')
    listing = run('--listFilesOnly','--noLib','-p','.',expected=1)
    assert listing.stderr.startswith('tsconfig.json(1,21): error TS5011') and 'TS2322' not in listing.stderr, listing
    assert listing.stdout.splitlines() == [str(root/'src/a.ts')], listing
    assert not (root/'dist').exists()
    assert not run('--noEmit','--listFilesOnly','--noLib','-p','.').stderr
    (root/'tsconfig.json').write_text('{"compilerOptions":{"rootDir":"src"},"files":["dep.ts"]}')
    listing = run('--listFilesOnly','--noLib','-p','.',expected=1)
    assert 'TS6059' in listing.stderr and listing.stdout.splitlines() == [str(root/'dep.ts')], listing
    (root/'tsconfig.json').write_text('{"compilerOptions":{"declarationMap":true,"declaration":false},"files":["entry.ts"]}')
    assert 'TS5069' in run('--listFilesOnly','--noLib','-p','.',expected=1).stderr
    (root/'tsconfig.json').write_text('{"files":[]}')
    assert 'TS18002' in run('--listFilesOnly','--noLib','-p','.',expected=1).stderr
    (root/'tsconfig.json').write_text('{"files":["absent.ts"]}')
    listing = run('--listFilesOnly','--noLib','-p','.',expected=1)
    assert f"TS6053: File '{root/'absent.ts'}' not found." in listing.stderr, listing
    (root/'a.js').write_text('let x')
    (root/'tsconfig.json').write_text('{"compilerOptions":{"allowJs":true},"files":["a.js"]}')
    listing = run('--listFilesOnly','--noLib','-p','.',expected=1)
    assert f"TS5055: Cannot write file '{root/'a.js'}'" in listing.stderr, listing
    assert (root/'a.js').read_text() == 'let x'
    (root/'src/b.ts').write_text("import '../dep'")
    (root/'tsconfig.json').write_text('{"compilerOptions":{"rootDir":"src"},"files":["src/b.ts"]}')
    listing = run('--listFilesOnly','--noLib','-p','.')
    assert not listing.stderr and listing.stdout.splitlines() == [str(root/'dep.ts'),str(root/'src/b.ts')], listing
    print('Program file listing passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    (root/'meta.ts').write_text('declare global { interface ImportMeta { x: string } } import.meta.x;')
    run('--module','esnext','--noEmit','meta.ts')
    (root/'module.d.ts').write_text('declare module "lib" { import self from "lib"; export default self; }')
    (root/'node_modules/lib').mkdir(parents=True)
    (root/'node_modules/lib/index.d.ts').write_text('declare global { var leaked: number; } export {};')
    output = run('--listFilesOnly','module.d.ts')
    assert 'index.d.ts' not in output.stdout
    print('Ambient self-imports and import.meta detection passed')

with tempfile.TemporaryDirectory() as work:
    Path(work, 'edition.ts').write_text('declare const ctor: Float16ArrayConstructor; const v = new Float16Array(1);')
    run('--noEmit','--lib','es2025','edition.ts')
    run('--noEmit','--lib','es2020,es2025.float16','edition.ts')
    errors = run('--noEmit','--lib','es2020','edition.ts',expected=2).stderr
    assert 'Float16ArrayConstructor' in errors and 'Float16Array' in errors, errors
    print('ECMAScript library edition and fragment resolution passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    (root/'lib/src').mkdir(parents=True)
    (root/'lib/types').mkdir()
    (root/'lib/src/index.ts').write_text('export const answer = 42;')
    (root/'lib/src/shared.d.ts').write_text('export declare const answer: string;')
    (root/'lib/types/index.d.ts').write_text("export { answer } from './shared.js';")
    (root/'lib/tsconfig.json').write_text('{"compilerOptions":{"composite":true,"rootDir":"src","declarationDir":"types","outDir":"dist"},"include":["src/**/*.ts"]}')
    (root/'tsconfig.json').write_text('{"files":["main.ts"],"references":[{"path":"./lib"}]}')
    (root/'main.ts').write_text("import { answer } from './lib/src/index'; const result: string = answer;")
    listing = run('--listFilesOnly','-p','.').stdout
    assert 'lib/src/shared.d.ts' in listing, listing
    assert 'lib/types/index.d.ts' in listing and 'lib/src/index.ts' not in listing, listing
    run('--noEmit','-p','.')
    print('Referenced project declarations passed')

with tempfile.TemporaryDirectory() as work:
    src = Path(work,'license.ts')
    src.write_text('#!/usr/bin/env node\n/*! license */\n\n// heading\nexport const a= /* hey */ 1; // end\n')
    expected = '#!/usr/bin/env node\n/*! license */\nexport const a = 1;\n'
    assert run('--stdout','--removeComments','license.ts').stdout == expected
    run('--sourceMap','--removeComments','license.ts')
    assert src.with_suffix('.js').read_text() == expected + '//# sourceMappingURL=license.js.map'
    print('Comment removal with detached license passed')

with tempfile.TemporaryDirectory() as work:
    Path(work, 'order.ts').write_text('declare const v: number|string; v.length;')
    errors = run('--noEmit', 'order.ts', expected=2).stderr
    assert "Property 'length' does not exist on type 'string | number'.\n  Property 'length' does not exist on type 'number'." in errors, errors
    print('Union property diagnostic chain passed')

with tempfile.TemporaryDirectory() as work:
    Path(work,'api.d.ts').write_text('declare module "api" { interface Response<T> { value: T } function fetch(): Response<number>; }')
    Path(work,'more.d.ts').write_text('declare module "api" { interface Response<T> { count: number } }')
    Path(work,'app.ts').write_text('import {fetch,Response as Reply} from "api"; const r:Reply<number>=fetch(); const s:string=r.count; const v:string=r.value;')
    errors = run('--noEmit','app.ts','more.d.ts','api.d.ts',expected=2).stderr
    assert errors.count('error TS2322:') == 2 and errors.count('error TS') == 2, errors
    print('Merged ambient package declarations passed')

with tempfile.TemporaryDirectory() as work:
    Path(work, 'collision.ts').write_text('export const x=1; var require=0; var exports=1; var Object=2;')
    errors = run('--module', 'commonjs', '--noWrite', 'collision.ts', expected=1).stderr
    assert errors.count('error TS2441:') == 3, errors
    run('--module', 'commonjs', '--noEmit', 'collision.ts')
    run('--module', 'esnext', '--noWrite', 'collision.ts')
    print('Module wrapper collisions passed')

with tempfile.TemporaryDirectory() as work:
    Path(work, 'types.ts').write_text('export declare namespace require {class C{}} export namespace exports {export interface I{}}')
    run('--module', 'commonjs', '--noWrite', 'types.ts')
    Path(work, 'lib.d.ts').write_text('export declare namespace N {type List<T> = [T?];} export declare const later: string;')
    Path(work, 'app.ts').write_text('import {later} from "./lib"; const s:string=later;')
    run('--skipLibCheck', '--noEmit', 'app.ts')
    print('Type-only namespaces and following declarations passed')

with tempfile.TemporaryDirectory() as work:
    Path(work, 'globals.d.ts').write_text('declare module "codec" { interface Codec { name:string } global { var codec:Codec; interface Packet {size:number} } }')
    Path(work, 'app.ts').write_text('declare const p:Packet; const x:string=p.size; const n:number=codec.name;')
    errors = run('--skipLibCheck', '--noEmit', 'app.ts', 'globals.d.ts', expected=2).stderr
    assert errors.count('error TS2322:') == 2 and errors.count('error TS') == 2, errors
    print('Nested global augmentation passed')

with tempfile.TemporaryDirectory() as work:
    Path(work, 'tsconfig.json').write_text('''{
  // retain source positions
  "compilerOptions": {
    "target": "es3",
    "charset": "utf8",
    "paths": {"alias": ["./a"]},
  }
}''')
    Path(work, 'a.ts').write_text('const a = 1;')
    errors = run('--noEmit', '-p', 'tsconfig.json', expected=2).stderr
    assert re.findall(r'tsconfig.json\((\d+,\d+)\): error TS(\d+)', errors) == [('4,15', '6046'), ('5,5', '5023')], errors
    assert "Unknown compiler option 'charset'." in errors
print('JSONC compiler option diagnostics passed')

with tempfile.TemporaryDirectory() as work:
    Path(work, 'object.js').write_text('const obj = {n: 1}; obj.other; obj.#bar.baz = 20;')
    run('--noEmit', '--checkJs', '--noImplicitAny', 'false', 'object.js')
    errors = run('--noEmit', '--checkJs', '--noImplicitAny', 'true', 'object.js', expected=2).stderr
    assert errors.count("TS2339") == 2, errors
print('JavaScript open object literal checks passed')

with tempfile.TemporaryDirectory() as work:
    Path(work, 'exports.js').write_text('exports.a = exports.b = exports.c = undefined;\nexports.d = void 0; exports.d = 1;')
    errors = run('--noEmit', '--checkJs', 'exports.js', expected=2).stderr
    assert re.findall(r"TS7008: Member '([^']+)'", errors) == ['a', 'b'], errors
print('JavaScript chained export inference passed')

with tempfile.TemporaryDirectory() as work:
    Path(work, 'suggest.ts').write_text(
        '/** @deprecated */ declare const oldValue: {value:number};\n'
        'export enum Values { [oldValue.value] = 1, Large = 1 << 64 }\n'
        'function f(oldValue: number) { return oldValue << -34; }')
    errors = run('--noEmit', 'suggest.ts', expected=2).stderr
    assert 'suggestion' not in errors and errors.count('error TS6807') == 1, errors
    all_messages = run('--noWrite', '--captureSuggestions', 'suggest.ts', expected=1).stderr
    assert all_messages.count('suggestion TS6385') == 1, all_messages
    assert 'suggestion TS6807: This operation can be simplified. This shift is identical to `oldValue << -2`.' in all_messages
print('Suggestion categories and shadowing passed')

with tempfile.TemporaryDirectory() as work:
    src = Path(work, 'rewrite.ts')
    src.write_text('''"use client";
import "./a.tsx";
export * from "../b.mts";
import(`./c.cts`);
import(path, { with: { type: "json" } });
require("./user.ts");
const data = "./data.ts";
import("./file.d.ts");
''')
    flags = ['--stdout', '--noCheck', '--module', 'esnext', '--rewriteRelativeImportExtensions', src.name]
    js = run(*flags).stdout
    assert js.startswith('"use client";\nvar __rewriteRelativeImportExtension ='), js
    for part in ('import "./a.js"', 'export * from "../b.mjs"', 'import(`./c.cjs`)',
                 'import(__rewriteRelativeImportExtension(path), { with:', 'require("./user.ts")',
                 'const data = "./data.ts"', 'import("./file.d.ts")'):
        assert part in js, js
    js = run(*flags, '--jsx', 'preserve', '--importHelpers').stdout
    assert 'import "./a.jsx"' in js and 'import(__rewriteRelativeImportExtension(path, true)' in js, js
    assert 'import { __rewriteRelativeImportExtension } from "tslib"' in js, js
    js = run(*flags, '--disableDynamicImportExtensionRewriting').stdout
    assert '__rewriteRelativeImportExtension' not in js and 'import(path,' in js and 'import "./a.js"' in js, js
    print('Module specifier and dynamic path rewriting passed')

with tempfile.TemporaryDirectory() as work:
    import json
    src = Path(work, 'src/a/f x.ts')
    src.parent.mkdir(parents=True)
    src.write_text('const x:number=1;')
    flags = ['--sourceMap', '--rootDir', 'src', '--outDir', 'out', 'src/a/f x.ts']
    js = Path(work, 'out/a/f x.js')
    sm = js.with_suffix('.js.map')
    run(*flags, '--mapRoot', 'maps')
    assert js.read_text().endswith('//# sourceMappingURL=../../src/maps/a/f%20x.js.map')
    assert json.loads(sm.read_bytes())['sources'] == ['../../a/f x.ts']
    run(*flags, '--mapRoot', 'https://host/maps', '--sourceRoot', 'https://host/src')
    assert js.read_text().endswith('//# sourceMappingURL=https://host/maps/a/f%20x.js.map')
    data = json.loads(sm.read_bytes())
    assert data['sourceRoot'] == 'https://host/src/' and data['sources'] == ['a/f x.ts']
    run(*flags, '--mapRoot', '/maps', '--sourceRoot', '/src/')
    assert js.read_text().endswith('//# sourceMappingURL=/maps/a/f%20x.js.map')
    assert json.loads(sm.read_bytes())['sourceRoot'] == '/src/'
    run('--noEmit', '--ignoreDeprecations', '6.0', 'src/a/f x.ts')
    print('Published source map paths passed')

with tempfile.TemporaryDirectory() as work:
    src = Path(work, 'lines.ts')
    src.write_bytes(b'export const x = `one\ntwo`; /* a\nb */\n')
    run('--sourceMap', '--declaration', '--newLine', 'CRLF', '--emitBOM', src.name)
    bom = b'\xef\xbb\xbf'
    assert src.with_suffix('.js').read_bytes() == bom + b'export const x = `one\ntwo`; /* a\r\nb */\r\n//# sourceMappingURL=lines.js.map'
    assert src.with_suffix('.d.ts').read_bytes() == bom + b'export declare const x = "one\\ntwo";\r\n'
    assert src.with_suffix('.js.map').read_bytes().startswith(b'{"version":3')
    assert 'TS6046' in run('--newLine', 'bad', src.name, expected=1).stderr
    print('Line endings and byte order marks passed')

with tempfile.TemporaryDirectory() as work:
    src = Path(work, 'cycle.ts')
    src.write_text('''type Flatten<A, N extends number> = {value: {
    stop: A,
    next: A extends ReadonlyArray<infer B> ? Flatten<B, [-1, 0, 1][N]> : A
}[N extends -1 ? "stop" : "next"]}["value"]
declare function flat<A>(a: A): Flatten<A, number>[]
function demo<T>(a: T[]) { return flat(a) }
''')
    for flags, status in [(('--noEmit',), 2), (('--emitDeclarationOnly',), 1),
                          (('--emitDeclarationOnly', '--declarationMap'), 1)]:
        errors = run('--declaration', '--strict', *flags, src.name, expected=status).stderr
        assert "cycle.ts(6,10): error TS5088: The inferred type of 'demo'" in errors, errors
        assert not list(Path(work).glob('*.d.ts*'))
    print('Cyclic declaration inference passed')

with tempfile.TemporaryDirectory() as work:
    Path(work, 'a.ts').write_text('interface I {} export declare function f(): I; '
                                  'type AX = { readonly A: unique symbol }; export declare const A: AX;')
    for statement, code in [
        ('export default () => f();', 4082),
        ('export function q() {} q.val = f();', 4032),
        ('export const y = f();', 4023),
        ('export function g() { return f() }', 4058),
        ('export const copy = A;', 2527),
    ]:
        Path(work, 'b.ts').write_text("import { A, f } from './a'; " + statement)
        errors = run('--declaration', '--emitDeclarationOnly', 'b.ts', 'a.ts', expected=1).stderr
        assert re.findall(r'error TS(\d+)', errors) == [str(code)], errors
        assert not Path(work, 'b.d.ts').exists()
    print('Private names in inferred exports passed')

    src = Path(work, "main.ts")
    members = ' | '.join(f'"entry{i:02}"' for i in range(50))
    src.write_text(f'declare const x: {members}; const y: never = x;')
    short = run('--noEmit', 'main.ts', expected=2).stderr
    full = run('--noEmit', '--noErrorTruncation', 'main.ts', expected=2).stderr
    assert ' more ...' in short and members in full, (short, full)

with tempfile.TemporaryDirectory() as work:
    package = Path(work, 'node_modules/@types/pkg')
    package.mkdir(parents=True)
    (package / 'index.d.ts').write_text('interface Private {}\ndeclare const obj: { fn(x: Private): void };\nexport = obj;\n')
    Path(work, 'index.cjs').write_text(
        'Object.defineProperty(exports, "api", { value: require("pkg") });\n'
        'exports["bar"] = require("pkg");\n'
        'exports.baz = require("pkg");\n'
    )
    errors = run('--declaration', '--emitDeclarationOnly', '--allowJs', '--checkJs',
                 '--module', 'commonjs', '--target', 'es6', '--outDir', 'out', 'index.cjs', expected=1).stderr
    assert re.findall(r'index.cjs\((\d+,\d+)\): error TS(\d+)', errors) == [
        ('1,32', '4023'), ('2,1', '4032'), ('3,1', '4032')
    ], errors
    assert '''Exported variable '"api"' ''' in errors and '''Property '"bar"' ''' in errors, errors
    assert not Path(work, 'out/index.d.cts').exists()
    print('Private names in CommonJS exports passed')

with tempfile.TemporaryDirectory() as work:
    src = Path(work, 'global.ts')
    src.write_text('interface Object { [name: string]: number }')
    errors = run('--target', 'es2015', '--noEmit', src.name, expected=2).stderr
    assert re.findall(r'lib.es5.d.ts\((\d+),5\): error TS2411', errors) == [
        '122', '125', '128', '131', '137', '143', '149'
    ], errors
    for option in ('--skipLibCheck', '--skipDefaultLibCheck'):
        run('--target', 'es2015', '--noEmit', option, src.name)
    src.write_text('export interface Object { [name: string]: number }')
    run('--noEmit', src.name)
    print('Global Object index signatures passed')

with tempfile.TemporaryDirectory() as work:
    Path(work, 'good.ts').write_text('export const ok = 1;')
    Path(work, 'bad.ts').write_text('const names = { x: "a" } as const;\nexport class C { [names.x] = 1; }')
    for folder, options in [('normal', []), ('fast', ['--noCheck']), ('types', ['--emitDeclarationOnly'])]:
        errors = run('--target', 'esnext', '--declaration', '--declarationMap',
                     '--isolatedDeclarations', '--outDir', folder, *options, 'bad.ts', 'good.ts', expected=1).stderr
        assert re.findall(r'error TS(\d+)', errors) == ['9038'], errors
        outputs = {path.name for path in Path(work, folder).iterdir()}
        expected = {'good.d.ts', 'good.d.ts.map'}
        if folder != 'types':
            expected.update({'bad.js', 'good.js'})
        assert outputs == expected, outputs
    print('Isolated declaration output checks passed')

with tempfile.TemporaryDirectory() as work:
    # --noCheck still checks the surface of an isolated declaration.
    # An error in one file should not suppress independent outputs.
    root = Path(work)
    (root/'typed.ts').write_text("""declare function source(): number;
export const annotated: number = source()
export const inferred = source()
export class A { value: number = source(); other = source() }
""")
    (root/'ordinary.ts').write_text("""export const n: number = "hello"
export function read(x: number): number { return x.missing }
export const data = {n: 1} as const
""")
    (root/'overloaded.ts').write_text("""export function echo(value: number): number
export function echo(value: string): string
export function echo(value: string | number) { return value }
""")
    flags = ('--ignoreConfig', '--strict', '--target', 'esnext', '--noCheck', '--declaration',
             '--isolatedDeclarations', '--emitDeclarationOnly', '--outDir', 'types')
    errors = run(*flags, 'typed.ts', 'ordinary.ts', 'overloaded.ts', expected=1).stderr
    assert re.findall(r'(.+?\.ts\(\d+,\d+\)): error TS(\d+)', errors) == [
        ('typed.ts(3,14)', '9010'), ('typed.ts(4,44)', '9012'),
    ], errors
    outputs = {path.name: path.read_text() for path in (root/'types').iterdir()}
    assert outputs == {
        'ordinary.d.ts': """export declare const n: number;
export declare function read(x: number): number;
export declare const data: {
    readonly n: 1;
};
""",
        'overloaded.d.ts': """export declare function echo(value: number): number;
export declare function echo(value: string): string;
""",
    }, outputs
    # Inferred predicates, enum initializers, parameter defaults and
    # computed property names still need semantic information.
    for source, code in [
        ("export function isString(x: unknown) { return typeof x === \"string\" }", '9007'),
        ("const outside = 1\nexport enum Token { x = outside }", '9020'),
        ("export function read(x = get()): number { return x }\ndeclare function get(): number;", '9011'),
        ("export const name = \"tag\"\nexport class Box { [name] = 1 }", '9038'),
    ]:
        (root/'check.ts').write_text(source)
        errors = run(*flags, 'check.ts', expected=1).stderr
        assert re.findall(r'error TS(\d+)', errors) == [code], errors
        assert not (root/'types/check.d.ts').exists()
    print('Isolated declaration checks without body diagnostics passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    for name in ('a.ts', 'b.ts', 'b.tsx'):
        (root/name).write_text('export const value = 1;\n')
    args = ['--target', 'esnext', '--declaration', '--declarationMap', '--sourceMap',
            '--jsx', 'preserve', 'a.ts', 'b.ts', 'b.tsx']
    result = run('--outDir', 'out', *args, expected=1)
    assert result.stderr.count('TS5056') == 2, result.stderr
    assert {p.name for p in (root/'out').iterdir()} == {
        'a.d.ts', 'a.d.ts.map', 'a.js', 'a.js.map', 'b.js', 'b.js.map', 'b.jsx', 'b.jsx.map'}
    run('--noEmitOnError', '--outDir', 'blocked', *args, expected=1)
    assert not (root/'blocked').exists()
    js = root/'input.js'
    js.write_text('export const protectedInput = 1;\n')
    result = run('--target', 'esnext', '--allowJs', '--declaration', '--sourceMap',
                 'input.js', 'a.ts', expected=1)
    assert 'TS5055' in result.stderr
    assert js.read_text() == 'export const protectedInput = 1;\n'
    assert not (root/'input.js.map').exists()
    assert all((root/name).is_file() for name in ('input.d.ts', 'a.js', 'a.js.map', 'a.d.ts'))
print('Partial emit and input protection checks passed')

with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    src = root / 'src'
    src.mkdir()
    (src / 'tsconfig.json').write_text('''{
        "compilerOptions": {
            "module": "esnext", "moduleResolution": "bundler", "resolveJsonModule": true,
            "allowJs": true, "outDir": "../build", "rootDir": "."
        },
        "files": ["main.ts"]
    }''')
    (src / 'main.ts').write_text('import "./inner.json"; import "../shared.json";')
    (src / 'inner.json').write_text('{"value":1}')
    shared = root / 'shared.json'
    shared.write_text('{"value":2}')
    run('-p', 'src')
    assert shared.read_text() == '{"value":2}'
    assert (src / 'inner.json').read_bytes() == b'{"value":1}'
    assert (root / 'build/inner.json').read_bytes() == b'{ "value": 1 }\n'
    assert not (root / 'build/shared.json').exists()
    js = root / 'shared.js'
    js.write_text('export const value = 2;')
    (src / 'main.ts').write_text('import "../shared.js";')
    result = run('-p', 'src', '--declaration', expected=1)
    assert 'TS5055' in result.stderr and 'TS6059' not in result.stderr, result.stderr
    assert js.read_text() == 'export const value = 2;'
    assert (root / 'shared.d.ts').exists()
print('Source root output checks passed')

with tempfile.TemporaryDirectory() as work:
    # A host declaration can reuse the DOM constructor when available and
    # supply a local fallback otherwise, as the Node declarations do.
    root = Path(work)
    (root / 'global.d.ts').write_text("""export {};
declare class Fallback {
    constructor(url: string);
    readonly fallback: boolean;
}
declare global {
    var Request: typeof globalThis extends { onmessage: any; Request: infer C } ? C : typeof Fallback;
    var activeHost: number;
    let lexical: string;
    class HostClass {}
    function startHost(): void;
}
""")
    (root / 'main.ts').write_text("""export function createRequest() { return new Request("test"); }
declare const choice: typeof globalThis extends { Date: infer D } ? D : undefined;
export function getDate() { return choice; }
declare const exposed: typeof globalThis extends { activeHost: number; startHost: any } ? true : false;
export function getExposed() { return exposed; }
declare const hidden: typeof globalThis extends { lexical: string } ? true : false;
export function getHidden() { return hidden; }
declare const globalClass: typeof globalThis extends { HostClass: any } ? true : false;
export function getClass() { return globalClass; }
""")
    for libs, request in [('esnext,dom', 'Request'), ('esnext', '{\n    readonly fallback: boolean;\n}')]:
        run('--target', 'esnext', '--skipLibCheck', '--module', 'preserve',
            '--declaration', '--emitDeclarationOnly', '--lib', libs, '--outDir', libs,
            'main.ts', 'global.d.ts')
        output = (root / libs / 'main.d.ts').read_text()
        assert output == f"""export declare function createRequest(): {request};
export declare function getDate(): DateConstructor;
export declare function getExposed(): true;
export declare function getHidden(): false;
export declare function getClass(): false;
""", (libs, output)
print('Global declaration checks passed')
