#!/usr/bin/env python3
"""The content mappers that TypeScript's own tests use, as programs that speak the mapper protocol.

    content_mappers.py NAME

Ported from .cache/upstream/tsc/internal/testutil/contentmappertest. Upstream serves them in its own
process, so a package.json only says `"exec": ["lisp-mapper"]`. install() makes a directory with one
command per name, which goes on the PATH of the compiler. All positions count UTF-8 bytes.
"""
from pathlib import Path
import json, os, sys

# If this environment variable names a file, every transform adds a JSON line [file name, original, result] to it.
LOG = 'CONTENT_MAPPERS_LOG'
VERBATIM, ATOM, ALIAS = 0, 1, 2
PREAMBLE = b'const __VERSION = "1.0.0";\n'

class Failure(Exception):
    """An error response."""

def text(data): return data.decode('utf-8', 'replace')
def whole(content, start=0): return [[start, len(content), 0, len(content), VERBATIM]] if content else []
def output(source, mappings=(), extension='.ts', **more): return dict(text=text(source), extension=extension, mappings=list(mappings), **more)

def segments_to_virtual(segments, start, end):
    """The virtual range of the original range, if all segments that overlap it follow each other."""
    found = []
    for virtual, virtual_length, original, length, kind in segments:
        low, high = max(start, original), min(end, original + length)
        if low > high or low == high and start != end: continue
        found.append((virtual + low - original, virtual + high - original) if kind == VERBATIM else (virtual, virtual + virtual_length))
    return (min(f[0] for f in found), max(f[1] for f in found)) if found else None

def box_directives(content, segments):
    invalid = b'// @box-invalid-directive:'
    if content.startswith(invalid):
        ignored = lambda *row: dict(directives=[[*row, 0]])
        return {
            'invalid-range': ignored(0, 0, -1, 0),
            'original-range-out-of-bounds': ignored(len(content) + 1, 0, 0, 0),
            'virtual-range-out-of-bounds': ignored(0, 0, 1 << 20, 1 << 20),
            'invalid-policy': dict(directives=[[0, 0, 0, 0, 2]]),
            'ignore-with-unused-diagnostic': dict(unusedExpectDirectiveDiagnostics=[dict(messageText='', code=0)], **ignored(0, 0, 0, 0)),
            'expect-without-unused-diagnostic': dict(directives=[[0, 0, 0, 0, 1]]),
            'invalid-unused-diagnostic-index': dict(unusedExpectDirectiveDiagnostics=[dict(messageText='', code=0)], directives=[[0, 0, 0, 0, 1, 1]]),
            'overlap': dict(directives=[[0, 0, 0, 2, 0], [0, 0, 1, 3, 0]]),
        }[text(content.split(b'\n', 1)[0][len(invalid):].strip())]
    rows, unused, start = [], [], 0
    lines = content.split(b'\n')
    for line, following in zip(lines, lines[1:] + [None]):
        stripped, end, index = line.strip(), start + len(line), None
        expect = stripped.startswith(b'// @box-expect-error:')
        if expect:
            index = len(unused)
            unused.append(dict(messageText=text(stripped.split(b':', 1)[1].strip()), code=2578))
        if (expect or stripped == b'// @box-ignore') and following is not None:
            if span := segments_to_virtual(segments, end + 1, end + 1 + len(following)):
                rows.append([start, len(line), *span, int(expect), *([index] if expect else [])])
        start = end + 1
    if len(unused) == 1: rows = [row[:5] for row in rows]
    return dict(unusedExpectDirectiveDiagnostics=unused, directives=rows) if rows or unused else None

def box(content, options, _):
    """compiler-test-mapper: `#{name}` stands for a compiler option."""
    virtual, segments, diagnostics, at = bytearray(PREAMBLE), [], [], 0
    def write(value, start, end, kind):
        if kind == VERBATIM and start == end: return
        segments.append([len(virtual), len(value), start, end - start, kind])
        virtual.extend(value)
    while at < len(content):
        start = content.find(b'#{', at)
        if start < 0: start = len(content)
        write(content[at:start], at, start, VERBATIM)
        if start == len(content): break
        line = content.find(b'\n', start)
        if line < 0: line = len(content)
        end = content.find(b'}', start, line) + 1
        if end:
            name = text(content[start+2:end-1])
            write(json.dumps(options[name]).encode() if name in options else b'undefined', start, end, ATOM)
        else:
            end = line
            write(b'undefined', start, end, ATOM)
            diagnostics.append(dict(messageText='Unclosed interpolation.', start=start, length=end - start, code=1000))
        at = end
    first, newline, _ = content.partition(b'\n')
    prefix = b'// @box-extension:'
    extension = text(first[len(prefix):].strip()) if newline and first.startswith(prefix) else '.ts'
    directives = box_directives(content, segments)
    return output(virtual, segments, extension, diagnostics=diagnostics, **(dict(diagnosticDirectives=directives) if directives else {}))

def lisp(content, *_):
    if content.removesuffix(b'\n') != b'(+ 1 2 "oops")': raise Failure('unsupported Lisp expression')
    return output(b'add(1, 2, "oops");', [[0, 3, 1, 1, ALIAS], [4, 1, 3, 1, VERBATIM], [7, 1, 5, 1, VERBATIM], [10, 6, 7, 6, VERBATIM]])

def supplemental_diagnostics(content, *_):
    prefix = b'missingSupplementalGlobal;\n'
    return output(b'export {};', supplemental=[output(prefix + content, whole(content, len(prefix)))])

def supplemental_globals(_, __, name):
    extra = {'a.vue': b'/// <reference path="./extra.d.ts" />\ninterface Shared extends Extra { value: string }',
             'b.vue': b'declare const shared: Shared;'}.get(os.path.basename(name))
    if extra is None: raise Failure('unexpected supplemental global input')
    return output(b'export default shared.value;', supplemental=[output(extra)])

def failing(*_): raise Failure('content mapper failed to transform the file')

# The code prefix and the transformation of each command.
MAPPERS = {
    'compiler-test-mapper': ('box', box),
    'verbatim-mapper': ('mapper', lambda content, *_: output(content, whole(content))),
    'dynamic-verbatim-mapper': ('mapper', lambda content, *_: output(content, whole(content))),
    'failing-mapper': ('mapper', failing),
    'synthesizing-mapper': ('mapper', lambda *_: output(b'export const el = jsxRuntime(Widget);\n')),
    'lisp-mapper': ('lisp', lisp),
    'supplemental-mapper': ('mapper', lambda content, *_: output(b'export {};', supplemental=[output(content, whole(content))])),
    'supplemental-diagnostics-mapper': ('mapper', supplemental_diagnostics),
    'supplemental-globals-mapper': ('mapper', supplemental_globals),
    'supplemental-module-mapper': ('mapper', lambda *_: output(b'export default 1;', supplemental=[output(b'export const privateValue: number = "wrong";')])),
}

def install(directory):
    """Make one command for every mapper in directory."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    for name in MAPPERS:
        command = directory/name
        command.write_text(f'#!/bin/sh\nexec "{sys.executable}" -S -E "{Path(__file__).resolve()}" {name}\n')
        command.chmod(0o755)
    return str(directory)

def answer(name, projects, method, params):
    source, transform = MAPPERS[name]
    if method == 'initialize': return dict(positionEncoding='utf-8', diagnosticSource=source)
    if method == 'openProject':
        projects[params['projectHandle']] = params['compilerOptions']
        if not name.startswith('dynamic-'): return {}
        options = params.get('options')
        wrong = options == {'plugins': [{'name': 1}]}
        return dict(configIdentity=f'{params["configFileName"]}:{json.dumps(options)}', optionDiagnostics=[dict(path=['plugins', 0, 'name'], messageText="Option 'name' requires a string.", code=123)] if wrong else [])
    if method == 'closeProject': return projects.pop(params['projectHandle'], None) and None
    if method != 'transform': raise Failure(f'unexpected method {method}')
    row = [params['fileName'], params['content'], '']
    try:
        result = transform(params['content'].encode('utf-8', 'surrogatepass'), projects[params['projectHandle']], params['fileName'])
        row[2] = result['text']
        return result
    finally:
        if path := os.environ.get(LOG):
            with open(path, 'a') as log: log.write(json.dumps(row) + '\n') # One write, so that mappers can share a log.

def serve(name):
    projects = {}
    while header := sys.stdin.buffer.readline():
        length = 0
        while header.strip():
            key, _, value = header.partition(b':')
            if key.strip().lower() == b'content-length': length = int(value)
            header = sys.stdin.buffer.readline()
        request = json.loads(sys.stdin.buffer.read(length))
        if 'id' not in request: continue
        response = dict(jsonrpc='2.0', id=request['id'])
        try: response['result'] = answer(name, projects, request['method'], request.get('params') or {})
        except Failure as error: response['error'] = dict(code=-32603, message=str(error))
        body = json.dumps(response).encode()
        sys.stdout.buffer.write(b'Content-Length: %d\r\n\r\n' % len(body) + body)
        sys.stdout.buffer.flush()

if __name__ == '__main__': serve(sys.argv[1])
