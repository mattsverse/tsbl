"""Compare TSBL's JSX calls with the pinned native tsc, byte for byte.

Covers the cases below and every upstream 7.1.2 fixture that has JSX, for each `--jsx` mode that writes
calls and for ES and CommonJS modules. Exits nonzero while anything differs. The options a fixture asks
for are ignored, but its pragmas count.
"""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import argparse, collections, hashlib, json, os, re, shutil, subprocess, sys, tempfile, threading

from emit import REVISION, ROOT, TSC, fixtures, write

CACHE_FORMAT = '1'
INPUTS = re.compile(r'(?<!\.d)\.(tsx?|mts|cts|jsx?|mjs|cjs)$')
TAG = re.compile(r'</|/>')
MODES = ['react', 'react-jsx', 'react-jsxdev']
CONFIGS = [['--jsx', mode, '--module', module, '--target', 'esnext'] for mode in MODES for module in ['esnext', 'commonjs']]
REACT = {
    'node_modules/react/index.d.ts': 'export declare const createElement: any; export declare const Fragment: any; declare const d: any; export default d;\n',
    'node_modules/react/jsx-runtime.d.ts': 'export declare const jsx: any, jsxs: any, Fragment: any; export namespace JSX { interface IntrinsicElements { [k: string]: any } }\n',
    'node_modules/react/jsx-dev-runtime.d.ts': 'export declare const jsxDEV: any, Fragment: any;\n',
}
# Name, extra options, source of `main.tsx` or all files.
CASES = [
    ('children', [], 'export const a = <a>{1}</a>, b = <a>{1}{2}</a>, c = <a>{...x}</a>, d = <a>{}</a>, e = <a>{/* c */}</a>, f = <a> </a>, g = <a>\n</a>, h = <a>x{" "}\n  y</a>, i = <a><b/></a>, j = <a><b/><c/></a>;\n'),
    ('nested', [], 'export const a = <A b={<c d={() => <e/>}/>} f=<g/> h={(<i/>)}><j k={[<l/>, <m/>]}/>{x && <n/>}{y ? <o/> : <p>q</p>}{z.map(z => <r key={z}>{z}</r>)}</A>;\n'),
    ('fragments', [], 'export const a = <></>, b = <>x</>, c = <><a/><b/></>, d = <><></></>, e = <>{...x}</>;\n'),
    ('keys', [], 'export const a = <a key="1"/>, b = <a key/>, c = <a key={x} b/>, d = <a {...p} key="1"/>, e = <a key="1" {...p}/>, f = <a {...{ b: 1 }} key="1"/>, g = <a {...{ ...b }} key="1">x</a>, h = <a key="1" key="2"/>;\n'),
    ('spreads', [], 'export const a = <a {...p}/>, b = <a {...p} b="c" {...q}/>, c = <a {...{ b: 1,\n  c: 2 }} {...{ d,\n e() {} }}/>, d = <a {...{ __proto__: p }}/>, e = <a {...{ "__proto__": p }}/>, f = <a {...{ ...p, q: <b/> }}/>, g = <a {...{}}/>, h = <a {...(p as any)}/>;\n'),
    ('attributes', [], 'export const a = <a b c={} d="" e=\'"\' f="\'" g=\'a\\nb\' h="x\n  y" data-i="j" k:l="m" n-o:p={1} q={"r"} class="s" é="é😀"/>;\n'),
    ('entities', [], 'export const a = <a b="&amp;&lt;&nbsp;&#65;&#x41;&#X41;&bogus;&;&&amp;&#;&#x;&#xD83D;&#xDE00;&#128512;&#x110000;&#4294967296;&#0;1&#1;&#127;&Auml;&auml;">&amp;&lt;&nbsp;&#65;&#x41;&#X41;&bogus;&;&&amp;&#;&#x;&#xD83D;&#xDE00;&#128512;&#x110000;&#4294967296;&#0;1&#1;&#127;&hearts; & ; &quot;</a>;\n'),
    ('text', [], 'export const a = <a>  a  b  </a>, b = <a>\n   a  \n\n  b c  \n</a>, c = <a>  \n a</a>, d = <a>a\n  </a>, e = <a>\t"\\n\' ` ${x}\u00a0\n\u00a0y\u3000\u2028z\u0085</a>, f = <a>a\r\n  b</a>, g = <a>é日本😀\x7f</a>;\n'),
    ('comments', [], '// top\n\nexport const a = /* a */ <a /* b */ b /* c */ = /* d */ "e" /* f */ {.../* g */ p} // h\n  i={/* j */ k /* l */}>{/* m */ n /* o */}{// p\n  q}</a> /* r */; // s\nfunction f() {\n  return (\n    // t\n    <a>\n      {/* u */}\n      <b/>\n    </a>\n  );\n}\n'),
    ('tags', [], 'export const a = <a-b/>, b = <a:b/>, c = <A.B.C/>, d = <a.b/>, e = <_a/>, f = <$/>, g = <É/>, h = <this.x/>, i = <A<string> b/>, j = <this/>;\n'),
    ('directives', [], '"use client";\n"use strict";\nimport * as React from "react";\nexport const a = <a/>;\n'),
    ('names', [], 'const _jsx = 1, _jsxs = 2, _jsxDEV = 3, _Fragment = 4, _createElement = 5, _jsxFileName = 6, jsx_runtime_1 = 7;\nexport const a = <><a/><b/><c {...p} key="1"/></>;\n'),
    ('columns', [], 'export const a = <a>😀<b/>\n\t<c/>é<d/>\u2028<e/></a>;\n'),
    ('script', [], 'const a = <a/>;\n'),
    ('script await', [], 'const a = await (<a/>);\n'),
    ('types only', [], 'import { T } from "./t";\nimport React from "react";\nconst a: T = 1 as any as T;\nexport type U = T;\n'),
    ('react import', [], {'main.tsx': 'import React, { useState } from "react";\nexport const a = <a/>;\n', **REACT}),
    ('react fragment import', [], {'main.tsx': 'import React from "react";\nexport const a = <></>;\n', **REACT}),
    ('unresolved react import', [], 'import React, { useState } from "react";\nexport const a = <a/>;\n'),
    ('imported children', [], 'import d, { a, b } from "./m";\nimport * as n from "n";\nexport let e = 1;\nexport const c = <d b={b}>{a}{b}{e}{a()}<n.X/></d>;\ne = 2;\n'),
    ('namespace', [], 'namespace M { export const React: any = 1; export namespace N { export const a = <a/>; export const B: any = 1; const c = <><B/></>; } }\nenum E { React = 1, a = (<a/>) as any }\n'),
    ('exported factory', [], 'export const React: any = 1;\nexport const a = <><a/></>;\n'),
    ('classes', [], 'export class A<T> extends (<a/> as any) { b = <b/>; static c = <c/>; [<d/> as any]() { return <e/>; } constructor(private x = <f/>) { super(); } }\nexport default function () { return <g/>; }\n'),
    ('statements', [], 'export {};\nif (<a/>) for (const a of <b/>) { switch (<c/>) { case <d/>: <e/>; } }\nlabel: while (<f/>) try { throw <g/>; } catch { <h/>; }\nconst { a = <i/>, [<j/>]: b } = <k/> as any;\nconst t = `${<l/>}`, u = (a = <m/>) => <n/>, v = [<o/>,\n  <p/>], w = {\n  x: <q/>, y: <r/> };\n'),
    ('pragma factory', [], '/** @jsx h */\n/** @jsxFrag F */\nimport { h, F, React } from "h";\nexport const a = <><a b="c"/></>;\n'),
    ('pragma factory only', [], '/** @jsx h */\nimport { h } from "h";\nimport React from "react";\nexport const a = <><a/></>;\n'),
    ('pragma dotted', [], '/* @jsx a.b.c\n * @jsxFrag null */\nimport * as a from "a";\nexport const x = <><a/></>;\n'),
    ('pragma classic', [], '/** @jsxRuntime classic */\nimport React from "react";\nexport const a = <><a/></>;\n'),
    ('pragma automatic', [], '/** @jsxRuntime automatic */\nimport React from "react";\nexport const a = <><a/></>;\n'),
    ('pragma source', [], '/** @jsxImportSource preact */\nexport const a = <><a/><a {...b} key="c"/></>;\n'),
    ('pragma order', [], '/** @jsx a */\n// @jsx no\n/** @jsx b @jsxFrag c */\n/** x@y.z @jsx d */\n/** @JSX e */\nimport { a, b, c, d, e } from "x";\nexport const x = <><a/></>;\n/** @jsx late */\n'),
    ('pragma invalid', [], '/** @jsx 1x */\n/** @jsxFrag a-b */\nimport * as React from "react";\nexport const a = <><a/></>;\n'),
    ('pragma source in a script', [], '/** @jsxImportSource preact */\nconst a = <a/>;\n'),
    ('shebang', [], '#!/usr/bin/env node\n/** @jsx h */\nexport const a = <a/>;\n'),
    ('option factory', ['--jsxFactory', 'h'], 'import { h } from "h";\nimport React from "react";\nexport const a = <><a/></>;\n'),
    ('option factories', ['--jsxFactory', 'p.h', '--jsxFragmentFactory', 'q.F'], 'import * as p from "p";\nimport * as q from "q";\nexport const a = <><a/></>;\n'),
    ('option namespace', ['--reactNamespace', 'R'], 'import * as R from "r";\nexport const a = <><a/></>;\n'),
    ('option source', ['--jsxImportSource', '@scope/lib'], 'import React from "react";\nexport const a = <><a/><b/><c {...d} key="e"/></>;\n'),
    ('assign', ['--target', 'es2017'], 'export const a = <a {...p}/>, b = <a b {...p} c {...q}>x</a>, c = <a {...{ b: 1 }} {...{ ...p, c: 1 }}/>, d = <a {...{}}/>, e = <a b/>, f = <a key="k" {...p}>{1}{2}</a>, g = <a {...{ __proto__: p }}/>;\n'),
    ('javascript', [], {'main.jsx': 'import React from "react";\nexport const a = <><a/></>;\n', 'script.js': 'const a = <a/>;\n'}),
    ('javascript commonjs', [], {'main.jsx': '/** @jsxRuntime automatic */\nconst x = require("x");\nmodule.exports = <><a/><b {...x} key="1"/></>;\n', 'exports.js': '/** @jsxImportSource s */\nexports.a = <a/>;\n'}),
    ('several files', [], {'main.tsx': 'import { b } from "./b";\nexport const a = <a>{b}</a>;\n', 'b.tsx': 'export const b = <b/>;\n', 'c.cts': 'export const c = 1;\n', 'd.ts': 'export const d = <any>1;\n'}),
]


def usable(extra, config):
    """tsc rejects the factory options for the automatic runtimes, and an import source for the classic one."""
    mode = config[1]
    if '--jsxImportSource' in extra:
        return mode != 'react'
    return mode == 'react' or not {'--jsxFactory', '--reactNamespace'} & set(extra)


def compile_with(command, files, flags):
    """Every JavaScript output by path, with the scratch directory's name taken out."""
    # The compiler writes absolute paths, and macOS reaches its temporary directory through a link.
    with tempfile.TemporaryDirectory() as made:
        work = os.path.realpath(made)
        write(work, files)
        roots = ['./' + n for n in files if INPUTS.search(n) and 'node_modules/' not in n]
        env = dict(os.environ, PWD=work)
        try:
            proc = subprocess.run([*command, '--ignoreConfig', *flags, '--noCheck', '--allowJs', '--rootDir', '.', '--outDir', 'out', *roots],
                                  cwd=work, env=env, capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            return {'js': {}, 'failure': 'timeout'}
        js = {}
        for path in sorted(Path(work, 'out').rglob('*')):
            if path.is_file():
                js[str(path.relative_to(Path(work, 'out')))] = path.read_bytes().decode('utf-8', 'surrogateescape').replace(work, '/work')
        failure = None if proc.returncode in (0, 1, 2) else f'exit {proc.returncode}: {proc.stderr.decode(errors="replace")[-300:]}'
        return {'js': js, 'failure': failure, 'log': (proc.stdout + proc.stderr).decode(errors='replace')[-600:]}


def reference(cache, files, flags):
    key = hashlib.sha256(json.dumps([CACHE_FORMAT, REVISION, flags, files]).encode('utf-8', 'surrogatepass')).hexdigest()
    entry = cache / key[:2] / (key + '.json')
    if entry.exists():
        return json.loads(entry.read_text())
    ref = compile_with([TSC, '--singleThreaded', '--pretty', 'false'], files, flags)
    if not ref['failure']:
        entry.parent.mkdir(parents=True, exist_ok=True)
        partial = entry.with_suffix(f'.{os.getpid()}-{threading.get_ident()}.tmp')
        partial.write_text(json.dumps(ref))
        partial.replace(entry)
    return ref


def compare(binary, cache, label, files, flags):
    ref = reference(cache, files, flags)
    own = compile_with([binary], files, flags)
    rows = []
    for name in sorted(set(ref['js']) | set(own['js'])):
        row = {'case': label, 'flags': ' '.join(flags), 'file': name}
        expected, actual = ref['js'].get(name), own['js'].get(name)
        if expected is None:
            row.update(status='extra output', actual=actual)
        elif actual is None:
            row.update(status='missing output', detail=own['failure'] or own['log'])
        elif actual == expected:
            row['status'] = 'identical'
        else:
            row.update(status='mismatch', expected=expected, actual=actual)
        rows.append(row)
    if not ref['js']:
        rows.append({'case': label, 'flags': ' '.join(flags), 'file': '', 'status': 'no reference output', 'detail': ref['failure'] or ref['log']})
    return rows


def report(title, rows):
    counts = collections.Counter(r['status'] for r in rows)
    compared = len(rows) - counts['no reference output']
    rest = {k: v for k, v in counts.items() if k != 'identical'}
    print(f"{title}: {counts['identical']}/{compared} emissions identical", json.dumps(rest) if rest else '')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('binary', nargs='?', default='.cache/tsbl')
    parser.add_argument('--only', default='', help='regular expression selecting fixtures by path')
    parser.add_argument('--examples', action='store_true', help='skip the upstream fixtures')
    parser.add_argument('--jobs', type=int, default=os.cpu_count())
    parser.add_argument('--log', type=Path, default=ROOT / '.cache/jsx-emit.jsonl')
    args = parser.parse_args()
    assert subprocess.check_output([TSC, '--version']).strip() == b'Version 7.1.2'
    cache = ROOT / '.cache/jsx-reference'
    own = [(name, files if isinstance(files, dict) else {'main.tsx': files}, config + extra)
           for name, extra, files in CASES for config in CONFIGS if usable(extra, config)]
    upstream = [] if args.examples else [
        (label, files, config) for label, files in fixtures(args.only)
        if any(re.search(r'\.[jt]sx$', n) and TAG.search(text) for n, text in files.items()) for config in CONFIGS]
    with tempfile.TemporaryDirectory() as scratch, ThreadPoolExecutor(args.jobs) as pool:
        binary = shutil.copy2(Path(args.binary).resolve(), Path(scratch, 'tsbl'))
        run = lambda case: compare(binary, cache, *case)
        own_rows = [r for rows in pool.map(run, own) for r in rows]
        rows = [r for rows in pool.map(run, upstream) for r in rows]
    with args.log.open('w') as log:
        for row in own_rows + rows:
            print(json.dumps(row), file=log)
    bad = [r for r in own_rows + rows if r['status'] not in ('identical', 'no reference output')]
    for row in bad[:40]:
        print(f"{row['status']}: {row['case']} [{row['flags']}] {row['file']}")
    report('cases', own_rows)
    if upstream:
        report('fixtures', rows)
    sys.exit(bool(bad))


if __name__ == '__main__':
    main()
