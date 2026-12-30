"""Compare TSBL's source maps with the pinned native tsc, byte for byte.

By default, the standalone mapper reads tsc's JavaScript to isolate mapping errors.
With `--emitted BINARY`, the examples and upstream fixtures run the actual --sourceMap
command and compare both the emitted JavaScript and the complete map.

  samples     the programs below, in several layouts, with and without inline sources
  examples    the sources in src/emit_tests.blood
  upstream    every 7.1.2 compiler and conformance fixture, under the options in tests/emit.py

A throwaway package holding the compiler libraries and a source map driver is built in a
new temporary directory, so this can run while other work is being built. Neither expectation is
used at run time by TSBL. Exits nonzero while a sample or example differs, a map is invalid, or
the share of identical upstream maps is below --require (100% by default, including syntax errors).
"""
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import argparse, base64, collections, hashlib, json, os, re, shutil, subprocess, sys, tempfile

import emit
from emit import ROOT, TSC, FLAGS, SOURCE_FLAGS

CACHE = ROOT / '.cache/sourcemaps-reference'
CACHE_FORMAT = '1'
DIGITS = {c: i for i, c in enumerate('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/')}
COMMENT = '//# sourceMappingURL='
MAIN = '''namespace mapmain

/// Reads a list of jobs, one per line, with tabs between the path, the destination, the source
/// file, the JavaScript file, and `inline` or `linked`. Prints the URL and the map of each.
pub fn main() fails { std.sys.IoError, std.Malformed } {
    provide { std.sys.Host } {
        for line in std.sys.Fs.read_text(std.os.args()[0])?.split("\\n") {
            if line.is_empty() { continue }
            let a = line.split("\\t")
            let inline = a[4] == "inline"
            let map = tsbl.sourcemaps.generate(tsbl.sourcemaps.Names { path: a[0].clone(), dest: a[1].clone() }, std.sys.Fs.read_text(a[2])?, std.sys.Fs.read_text(a[3])?, inline)
            let url = if inline { tsbl.sourcemaps.inline_url(map) } else { tsbl.sourcemaps.file_url(a[1]) }
            std.sys.Stdio.write_out("$url\\n$map\\n")?
        }
    }
}
'''

SAMPLES = {
    'erasure.ts': '''import { A, type B, C as D } from "./x";
import unused, { kept } from "./y";
import * as q from "q";
import type { T1 } from "t";
import data from "./data.json" with { type: "json" };
interface I { a: string }
type X<T> = T extends (infer U)[] ? U : never;
declare const ambient: number;
declare module "m" { export const x: number; }
const f = async <T,>(x: T, { a, b: c = 1, ...d }: any = {}) => ({ x, a }); // trailing
let t = `a${f as any}b${c}c`, u = <any>f(1)?.[2]!.z ? !a : (b as any).c + -1;
const g = (x as any)!, h = ((a + b) as number).toFixed(), i = (a + b as any).c, j = () => ({} as I);
function over(a: string): void;
function over(this: I, a: any, ...rest: unknown[]): asserts a is string { return kept(A, D, q, data); }
const s = a < b, v = f<string>(1), w = new Map<string, Array<number>>(), z = new Foo;
label: for (const k of [1, , 2]) if (k) { f(k, ...d); continue label } else throw new Error("é😀" + k);
export { f as g, t, type I };
export * from "./z";
export * as ns from "./n";
export default class<T> extends Base<T> implements I { }
''',
    'classes.ts': '''/** Doc
 *  comment */
export abstract class C<T> extends A<T> implements B {
    private readonly x: number = 1; // one
    static #p?: string;
    abstract z: string;
    declare w: number;
    constructor(public a: string, private b = 2, c?: number) {
        super();
        this.b++;
    }
    get p(): number { return this.x!; }
    static async *m<T>(this: C, ...r: T[]): any { yield* r as any; }
    static { init(); }
    [k: string]: any;
    over(a: string): void;
    over(a: any) { }
    ["computed" + 1] = () => { };
    accessor q = 1;
}
class NoSuper { constructor(readonly a: string) { "use strict"; use(a); } }
''',
    'spaces.ts': '''enum E { X, Y = 2, "z z" = "s", W = f(), V = X | Y }
export enum F { P = E.Y }
const enum G { One = 1 }
let one = G.One;
namespace N.M {
    export const v: number = 1, w = 2;
    export let unset: string;
    let local = v;
    export function f(a?: string): void { return g(v, { v, local }); }
    function g(x: any) { }
    export class K { }
    export enum Z { A }
}
namespace N { export interface Erased { } }
namespace TypesOnly { export type T = 1; }
''',
    'control.ts': '''"use strict";
if (a) b(); else if (c) { d() } else { }
for (let i = 0, n = 1; i < n; i++) { }
for (const k in o) ;
for await (x of y) { }
while (a) { break }
do { } while (0)
switch (a) { case 1: break; default: { } }
switch (a) {
    // lead
    case 1:
    case 2:
        b;
        break;
}
try { a; } catch { } finally { }
try { a } catch (e: unknown) { throw e }
const o = { a, b: 1, "c": 2, [d]: 3, get e() { return 1 }, set e(v: number) { }, async *f<T>() { }, ...g };
const r = /[/]\\/x/g.test(a / b) ? a ** b : a >>> b >= c, k = typeof a, y = void 0;
const tag = html<string>`a${b}c${`d${e}`}f`;
({ a, b } = o);
(function () { })();
x => { };
''',
    'view.tsx': '''const a = <div className="x" data-id={id as string} {...rest}>
    Text &amp; more {value!} <b>bold</b>
    {/* note */}
    {items.map((i: Item) => <Item<string> key={i.id} />)}
    <></>
    <A.B x:y="1" />
</div>;
const f = <T,>(x: T) => <p>don't // stop</p>;
''',
    'crlf.ts': '/* a\r\n * b */\r\nlet x: number = 1;\r\nlet y = `a\r\nb`;\r\n\tfunction f() {\r\n\t\treturn x;\r\n\t}\r\n',
}


def build(package):
    source = package / 'src'
    source.mkdir()
    # The module loader uses the syntax parser to identify JSX token ranges.
    # Include the same libraries as the CLI so the map driver follows that path.
    for path in (ROOT / 'src').glob('*.blood'):
        if path.name not in {'tsbl.blood', 'directives.blood'} and not path.name.endswith('_tests.blood'):
            shutil.copy(path, source)
    (source / 'main.blood').write_text(MAIN)
    (package / 'package.blood').write_text('Package { name: "mapmain", entry: "mapmain.main" }\n')
    subprocess.run(['blood', 'load', '.'], cwd=package, check=True, stdout=subprocess.DEVNULL)
    subprocess.run(['blood', 'build', '--release', '-o', 'sourcemaps'], cwd=package, check=True, stdout=subprocess.DEVNULL)
    return package / 'sourcemaps'


def decode(mappings):
    """Generated line and column, then source line and column, all zero-based."""
    found, source, line, column = [], 0, 0, 0
    for generated, segments in enumerate(mappings.split(';')):
        start = 0
        for segment in filter(None, segments.split(',')):
            values, value, shift = [], 0, 0
            for c in segment:
                value |= (DIGITS[c] & 31) << shift
                shift += 5
                if DIGITS[c] < 32:
                    values.append(-(value >> 1) if value & 1 else value >> 1)
                    value = shift = 0
            assert shift == 0 and len(values) == 4, segment
            start, source, line, column = start + values[0], source + values[1], line + values[2], column + values[3]
            found.append((generated, start, line, column))
            assert source == 0
    return found


def lines(text):
    """Lines as UTF-16, so that columns are pairs of bytes."""
    return [line.encode('utf-16-le', 'surrogatepass') for line in re.split('\r\n|[\n\r\u2028\u2029]', text)]


def problems(text, source, js, name, dest):
    """Why a map is invalid, or nothing."""
    try:
        data = json.loads(text)
        assert data['version'] == 3 and data['names'] == [] and data['file'] == dest and data['sources'] == [name], 'header'
        found = decode(data['mappings'])
        before, after = lines(source), lines(js)
        assert all(a[:2] <= b[:2] for a, b in zip(found, found[1:])), 'order'
        for a, b, c, d in found:
            assert 0 <= a < len(after) and 0 <= b * 2 <= len(after[a]), f'generated {a}:{b}'
            assert 0 <= c < len(before) and 0 <= d * 2 <= len(before[c]), f'source {c}:{d}'
    except (AssertionError, KeyError, ValueError) as error:
        return repr(error)


def reference(files):
    """Compile a program with tsc. Returns JavaScript and maps by source name, and syntax errors."""
    key = hashlib.sha256(json.dumps([CACHE_FORMAT, FLAGS, files]).encode('utf-8', 'surrogatepass')).hexdigest()
    entry = CACHE / key[:2] / (key + '.json')
    if entry.exists():
        return json.loads(entry.read_text())
    roots = [n for n in files if os.path.splitext(n)[1] in emit.OUTPUTS]
    result = {'out': {}, 'syntax': False}
    if any(map(emit.output, roots)):
        with tempfile.TemporaryDirectory() as work:
            emit.write(work, files)
            proc = subprocess.run([TSC, *FLAGS, '--sourceMap', *('./' + n for n in roots)], cwd=work, capture_output=True, timeout=60)
            result['syntax'] = bool(re.search(rb'error TS(1\d{3}|17\d{3}):', proc.stdout))
            for name in filter(emit.output, roots):
                out = Path(work, emit.output(name))
                if Path(f'{out}.map').is_file():
                    js = out.read_bytes().decode('utf-8', 'surrogateescape')
                    result['out'][name] = [js[:js.rindex(COMMENT)], Path(f'{out}.map').read_bytes().decode()]
    entry.parent.mkdir(parents=True, exist_ok=True)
    partial = entry.with_suffix(f'.{os.getpid()}.tmp')
    partial.write_text(json.dumps(result))
    partial.replace(entry)
    return result


def generate(binary, jobs):
    """Map many files with one process. Each result is the map and its URL, or None and why it failed."""
    results = []
    with tempfile.TemporaryDirectory() as work:
        table = []
        for i, (path, dest, source, js, inline) in enumerate(jobs):
            Path(work, f'{i}.in').write_bytes(source.encode('utf-8', 'surrogateescape'))
            Path(work, f'{i}.js').write_bytes(js.encode('utf-8', 'surrogateescape'))
            table.append('\t'.join([path, dest, f'{i}.in', f'{i}.js', 'inline' if inline else 'linked']))
        step = len(jobs)
        while len(results) < len(jobs):
            Path(work, 'jobs').write_text('\n'.join(table[len(results):][:step]))
            try:
                proc = subprocess.run([binary, 'jobs'], cwd=work, capture_output=True, timeout=60)
                detail = f'exit {proc.returncode}: ' + proc.stderr.decode(errors='replace').strip().partition('\n')[0]
                lines = proc.stdout.decode('utf-8', 'surrogateescape').split('\n')[:-1]
            except subprocess.TimeoutExpired:
                detail, lines = 'timeout', []
            if len(lines) == 2 * len(table[len(results):][:step]):
                results += zip(lines[1::2], lines[::2])
            elif step > 1:
                # One of the files failed. Mapping them one by one shows which.
                step = 1
            else:
                results.append((None, detail))
    return results


def emitted_maps(emitter, work, roots):
    # Match the reference layout so the entire map, including the relative
    # source path, is comparable byte for byte. All files here are scratch.
    try:
        proc = subprocess.run([emitter, *SOURCE_FLAGS, '--sourceMap', *('./' + n for n in roots)],
                              cwd=work, capture_output=True, timeout=30)
    except subprocess.TimeoutExpired:
        return {}, 'timeout'
    outputs = {}
    for name in filter(emit.output, roots):
        path = Path(work, emit.output(name))
        mapping = Path(f'{path}.map')
        if not path.is_file() or not mapping.is_file():
            continue
        js, marker, url = path.read_bytes().decode('utf-8', 'surrogateescape').rpartition(COMMENT)
        if marker and url.strip():
            outputs[name] = js, mapping.read_bytes().decode('utf-8', 'surrogateescape')
    return outputs, f'exit {proc.returncode}: {proc.stderr.decode(errors="replace")[-200:]}'


def compare(binary, emitter, cases):
    rows, jobs, printed = [], [], []
    for label, files in cases:
        ref = reference(files)
        if emitter and ref['out']:
            # Both compilers must see every root, including global scripts and
            # declarations that are not reachable through module imports.
            roots = [n for n in files if os.path.splitext(n)[1] in emit.OUTPUTS]
            with tempfile.TemporaryDirectory() as work:
                emit.write(work, files)
                own, failure = emitted_maps(emitter, work, roots)
        for name, (js, expected) in ref['out'].items():
            row = {'case': label, 'file': name, 'syntax': ref['syntax'], 'same_js': True}
            rows.append(row)
            if emitter:
                if name not in own:
                    row.update(status='no javascript', detail=failure)
                    continue
                emitted_js, mapping = own[name]
                row['same_js'], js = emitted_js == js, emitted_js
                printed.append((mapping, ''))
            jobs.append((row, expected, (name, emit.output(name), files[name], js, False)))
    results = printed if emitter else generate(binary, [j[2] for j in jobs])
    for (row, expected, (name, dest, source, js, _)), (text, detail) in zip(jobs, results, strict=True):
        if text is None:
            row.update(status='failure', detail=detail)
            continue
        want = decode(json.loads(expected)['mappings'])
        if text == expected and row['same_js']:
            row.update(status='identical', expected=len(want), matched=len(want), actual=len(want))
            continue
        invalid = problems(text, source.removeprefix('\ufeff'), js, os.path.basename(name), os.path.basename(dest))
        if invalid:
            row.update(status='invalid', detail=invalid)
            continue
        got = decode(json.loads(text)['mappings'])
        row.update(status='different', expected=len(want), actual=len(got), matched=sum((collections.Counter(want) & collections.Counter(got)).values()),
                   want=[m for m in want if m not in set(got)][:5], got=[m for m in got if m not in set(want)][:5])
    return rows


def samples(binary):
    """Compare whole outputs, with the URL comment, in the layouts that change `sources`."""
    failed = 0
    count = 0
    for name, source in SAMPLES.items():
        for inline in [False, True]:
            for folder, out in [('', ''), ('src/deep dir', 'out')]:
                with tempfile.TemporaryDirectory() as work:
                    path = os.path.join(folder, name)
                    emit.write(work, {path: source})
                    flags = ['--inlineSourceMap', '--inlineSources'] if inline else ['--sourceMap']
                    target = ['--outDir', out, '--rootDir', '.'] if out else []
                    subprocess.run([TSC, *FLAGS, *flags, *target, './' + path], cwd=work, capture_output=True, timeout=60)
                    dest = os.path.join(out, emit.output(path))
                    full = Path(work, dest).read_bytes().decode()
                    js, url = full[:full.rindex(COMMENT)], full[full.rindex(COMMENT) + len(COMMENT):]
                    text, own = generate(binary, [(path, dest, source, js, inline)])[0]
                    expected = base64.b64decode(url.split(',')[1]).decode() if inline else Path(work, dest + '.map').read_text()
                count += 1
                if text is None or text != expected or own != url:
                    failed += 1
                    print('sample', path, 'inline' if inline else 'linked', 'differs', own if text is None else '')
                    if text and text != expected and not inline and not out:
                        want, got = decode(json.loads(expected)['mappings']), decode(json.loads(text)['mappings'])
                        print('  only tsc ', [m for m in want if m not in got][:8])
                        print('  only tsbl', [m for m in got if m not in want][:8])
    print(f'Samples: {count - failed}/{count} identical')
    return failed


def summarize(title, rows):
    counts = collections.Counter(r['status'] for r in rows)
    want, got, matched = (sum(r.get(k, 0) for r in rows) for k in ['expected', 'actual', 'matched'])
    rest = {k: v for k, v in counts.items() if k != 'identical'}
    print(f"{title}: {counts['identical']}/{len(rows)} maps identical; {matched}/{want} of tsc's mappings found, {got - matched} others", json.dumps(rest))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--binary', type=Path, help='a built comparison program, instead of building one')
    parser.add_argument('--emitted', type=Path, metavar='BINARY', help='map the JavaScript of this TSBL binary')
    parser.add_argument('--only', default='', help='regular expression selecting fixtures by path')
    parser.add_argument('--examples', action='store_true', help='skip the upstream fixtures')
    parser.add_argument('--require', type=float, default=1.0, help='required share of identical upstream maps across all fixtures')
    parser.add_argument('--jobs', type=int, default=os.cpu_count())
    parser.add_argument('--log', type=Path, default=ROOT / '.cache/sourcemaps.jsonl')
    args = parser.parse_args()
    assert subprocess.check_output([TSC, '--version']).strip() == b'Version 7.1.2'
    with tempfile.TemporaryDirectory(prefix='tsbl-maps-') as package:
        if args.emitted:
            args.emitted = Path(shutil.copy2(args.emitted, Path(package) / 'tsbl-under-test'))
        run(parser, args, (args.binary or build(Path(package))).resolve())


def run(parser, args, binary):
    emitter = args.emitted and args.emitted.resolve()

    failed = samples(binary)
    local = compare(binary, emitter, list(emit.examples()))
    cases = [] if args.examples else list(emit.fixtures(args.only))
    batches = [cases[i:i + 40] for i in range(0, len(cases), 40)]
    with ProcessPoolExecutor(args.jobs) as pool:
        rows = [r for found in pool.map(compare, *zip(*[(binary, emitter, b) for b in batches])) for r in found] if batches else []
    with args.log.open('w') as log:
        for row in local + rows:
            print(json.dumps(row), file=log)
    summarize('Examples', local)
    bad = [r for r in local + rows if r['status'] in ('invalid', 'failure')]
    bad += [r for r in local if r['status'] in ('different', 'no javascript')]
    if not rows and not args.examples:
        parser.error('no upstream maps selected')
    if rows:
        summarize('Upstream', rows)
        # The groups overlap. They locate gaps and exclude nothing from the total.
        valid = [r for r in rows if not r['syntax'] and r['same_js']]
        summarize('  valid syntax', valid)
        summarize('  syntax errors in fixture', [r for r in rows if r['syntax']])
        summarize('  JSX', [r for r in rows if r['file'].endswith('.tsx')])
        if emitter:
            summarize('  other JavaScript than tsc', [r for r in rows if not r['same_js']])
        share = sum(r['status'] == 'identical' for r in rows) / len(rows)
        failed += share < args.require
        print(f'  required share {args.require}, found {share:.4f}')
    for row in bad[:20]:
        print(row['case'], row['file'], row['status'], row.get('detail', ''), row.get('want', ''), row.get('got', ''))
    sys.exit(bool(failed or bad))


if __name__ == '__main__':
    main()
