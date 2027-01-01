"""Check --pretty from the command line: when errors come with code frames and a summary, and how they look.

    python3 tests/pretty.py [binary [tsc]]

With the command line of TypeScript 7.1.2 as a second argument, every expectation is checked against it too.
The only difference is the stream: TypeScript writes to the standard output, this compiler to the error output.
"""
from pathlib import Path
import json, os, pty, re, subprocess, sys, tempfile, unittest

ARGUMENTS = [sys.argv.pop(1) for _ in sys.argv[1:3] if not sys.argv[1].startswith('-')]
EXE = Path(ARGUMENTS[0] if ARGUMENTS else '.cache/tsbl').resolve()
REFERENCE = Path(ARGUMENTS[1]).resolve() if len(ARGUMENTS) > 1 else None

SOURCE = 'const n: number = "";\n'
PLAIN = "a.ts(1,7): error TS2322: Type 'string' is not assignable to type 'number'.\n"
FRAME = ("<96>a.ts<0>:<93>1<0>:<93>7<0> - <91>error<0><90> TS2322: <0>Type 'string' is not assignable to type 'number'.\n"
         '\n<7>1<0> const n: number = "";\n<7> <0> <91>      ~<0>\n\n')
SUMMARY = '\nFound 1 error in a.ts<90>:1<0>\n\n'

def environment(variables):
    """The environment without anything that decides about colors, except for these variables."""
    kept = {k: v for k, v in os.environ.items() if k not in ('FORCE_COLOR', 'NO_COLOR', 'TERM')}
    return {**kept, 'TERM': 'xterm', **variables}

class Pretty(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.enterContext(directory := tempfile.TemporaryDirectory())
        self.root = Path(os.path.realpath(directory.name))

    def write(self, **files):
        for name, text in files.items(): (self.root/(name + '.ts')).write_bytes(text.encode())

    def config(self, options, **fields):
        (self.root/'tsconfig.json').write_text(json.dumps(dict(compilerOptions=dict(noEmit=True, **options), **fields)))

    def expect(self, arguments, output, status=2, **variables):
        """Run the compiler, whose colors are written as <91>, and compare its errors and its exit status."""
        for exe in filter(None, [EXE, REFERENCE]):
            with self.subTest(exe=exe.name, arguments=arguments, variables=variables):
                proc = subprocess.run([exe, *arguments], cwd=self.root, capture_output=True, timeout=30, env=environment(variables))
                actual = (proc.stdout if exe == REFERENCE else proc.stderr).decode()
                self.assertEqual(re.sub('\x1b\\[(\\d+)m', r'<\1>', actual), output)
                self.assertEqual(proc.returncode, status)

    def test_command_line(self):
        self.write(a=SOURCE)
        for arguments in [], ['--pretty', 'false'], ['--pretty', 'null'], ['--pretty', '--PRETTY', 'false']:
            self.expect(['--noEmit', 'a.ts', *arguments], PLAIN)
        for arguments in ['--pretty'], ['--pretty', 'true'], ['-PRETTY', 'true'], ['--pretty', 'false', '--pretty']:
            self.expect(['--noEmit', 'a.ts', *arguments], FRAME + SUMMARY)
        self.expect(['--pretty', 'a.ts', '--noEmit'], FRAME + SUMMARY)

    def test_environment(self):
        self.write(a=SOURCE)
        arguments = ['--noEmit', 'a.ts']
        for value in '', '1', '3', 'true': self.expect(arguments, FRAME + SUMMARY, FORCE_COLOR=value)
        for value in '0', 'false': self.expect(arguments, PLAIN, FORCE_COLOR=value)
        self.expect(arguments, FRAME + SUMMARY, FORCE_COLOR='1', NO_COLOR='1')
        self.expect([*arguments, '--pretty', 'false'], PLAIN, FORCE_COLOR='1')
        self.expect([*arguments, '--pretty'], FRAME + SUMMARY, NO_COLOR='1', TERM='dumb')

    def test_configuration(self):
        # A configuration only decides about the summary, as in TypeScript.
        self.write(a=SOURCE)
        self.config(dict(pretty=True))
        self.expect([], PLAIN + SUMMARY)
        self.expect(['--pretty', 'false'], PLAIN)
        self.expect(['--pretty', 'null'], PLAIN)
        self.expect(['--pretty'], FRAME + SUMMARY)
        self.config(dict(pretty=False))
        self.expect([], FRAME, FORCE_COLOR='1')
        self.expect(['--pretty'], FRAME + SUMMARY)

    def test_no_errors(self):
        self.write(a='const n = 1;\n')
        self.expect(['--pretty', '--noEmit', 'a.ts'], '', 0)

    def test_errors_without_source(self):
        self.expect(['--pretty', '-p', 'missing'], f"<91>error<0><90> TS5058: <0>The specified path does not exist: '{self.root}/missing'.\n", 1)
        self.expect(['--pretty', '--noEmit', 'missing.ts'],
                    "<91>error<0><90> TS6053: <0>File 'missing.ts' not found.\n  The file is in the program because:\n"
                    '    Root file specified for compilation\n\nFound 1 error.\n\n')

    def test_option_error(self):
        self.config(dict(allowImportingTsExtensions=False, checkJs=True, allowJs=False), files=['a.ts'])
        self.write(a='export {};\n')
        output = self.frames('--pretty')
        self.assertIn('error TS5052: ', output)
        self.assertIn(' '*(output.splitlines()[2].index('"checkJs"')) + '~'*9 + '\n', output)

    def test_removed_options(self):
        self.config(dict(target='es5', baseUrl='src', alwaysStrict=False), files=['a.ts'])
        self.write(a=SOURCE)
        result = self.frames('--pretty', '--noEmit')
        self.assertIn('error TS5102: ', result)
        self.assertIn('"paths": {"*": ["./src/*"]}', result)
        self.assertEqual(result.count('error TS5108:'), 2)
        self.assertNotIn('TS2322', result)

    def test_multiple_lines(self):
        self.write(a='declare function f(o: { a: 1; b: 2; c: 3; d: 4 }): void;\n\nf(\n\t[\n\t\t1,\n\t\t2,\n\t\t3,\n\t],\n\t2);\nf([\n  1,\n]);\n')
        output = self.frames('--pretty', '--noEmit', 'a.ts')
        self.assertIn('Found 2 errors in the same file, starting at: a.ts', output)

    def frames(self, *arguments):
        """The output without colors, which has to be what TypeScript prints if that's there to compare."""
        run = lambda exe: subprocess.run([exe, *arguments], cwd=self.root, capture_output=True, timeout=30, env=environment({}))
        text = run(EXE).stderr.decode()
        if REFERENCE: self.assertEqual(text, run(REFERENCE).stdout.decode())
        return re.sub('\x1b\\[\\d+m', '', text)

    def test_unicode(self):
        self.write(a='/* 😀 é 漢 */\tlet ñ: number = "";\u00a0\r\n')
        self.assertIn('1 /* 😀 é 漢 */ let ñ: number = "";\n  ' + ' '*17 + '~\n', self.frames('--pretty', '--noEmit', 'a.ts'))

    def test_unfinished(self):
        for text in '3333%!!!', 'f(1, [2, { a: ', 'class C { m() { return (', 'type T = { a: [', 'let s = `a${':
            with self.subTest(text=text):
                self.write(a=text)
                proc = subprocess.run([EXE, '--pretty', '--noEmit', 'a.ts'], cwd=self.root, capture_output=True, text=True, timeout=30)
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertIn('\x1b[96ma.ts\x1b[0m:', proc.stderr)
        # The next file must not count as the rest of this one.
        self.write(a='missing(1, [', b='export const n = [1, 2];\n')
        proc = subprocess.run([EXE, '--pretty', '--noEmit', 'a.ts', 'b.ts'], cwd=self.root, capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertNotIn('b.ts', proc.stderr)

    def test_missing_delete_operand(self):
        self.write(a='delete', b='export const next = 1;\n')
        frame = ('<96>a.ts<0>:<93>1<0>:<93>7<0> - <91>error<0><90> TS1109: <0>Expression expected.\n'
                 '\n<7>1<0> delete\n<7> <0> <91>      ~<0>\n\n')
        for files in ['a.ts'], ['a.ts', 'b.ts']:
            self.expect(['--noEmit', *files], 'a.ts(1,7): error TS1109: Expression expected.\n')
            self.expect(['--pretty', '--noEmit', *files], frame + SUMMARY)

    def test_files(self):
        self.write(b='missing;\n\n\n\n\n\n\n\n\n\nmissing;\n', a='let s: string = 1;\n')
        self.assertTrue(self.frames('--pretty', '--noEmit', 'b.ts', 'a.ts').endswith(
            '\nFound 3 errors in 2 files.\n\nErrors  Files\n     1  a.ts:1\n     2  b.ts:1\n\n'))

    def test_terminal(self):
        """On a terminal, frames are the default."""
        self.write(a=SOURCE)
        def run(*arguments, **variables):
            primary, secondary = pty.openpty()
            try:
                proc = subprocess.run([EXE, '--noEmit', 'a.ts', *arguments], cwd=self.root, stdout=secondary, stderr=secondary,
                                      timeout=30, env=environment(variables))
                # macOS can discard queued output when the last writer closes.
                # The child has exited, so drain just the bytes already waiting.
                os.set_blocking(primary, False)
                output = b''
                try:
                    while part := os.read(primary, 65536): output += part
                except BlockingIOError: pass
            finally:
                os.close(secondary)
                os.close(primary)
            self.assertEqual(proc.returncode, 2)
            return re.sub('\x1b\\[(\\d+)m', r'<\1>', output.decode().replace('\r\n', '\n'))
        self.assertEqual(run(), FRAME + SUMMARY)
        self.assertEqual(run('--pretty', 'false'), PLAIN)
        self.assertEqual(run(NO_COLOR='1'), PLAIN)
        self.assertEqual(run(TERM='dumb'), PLAIN)

if __name__ == '__main__': unittest.main()
