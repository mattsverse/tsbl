"""Check how include, exclude and files select the roots of a project. Expectations are those of TypeScript 7.1.2."""
from pathlib import Path
import json, os, re, subprocess, sys, tempfile

exe = Path(sys.argv[1] if len(sys.argv) > 1 else '.cache/tsbl').resolve()
FILES = ['app/main.ts', 'app/src/a.ts', 'app/src/b.tsx', 'app/src/deep/c.ts', 'app/v1.2/d.ts', 'app/.story/e.ts',
         'app/node_modules/m/f.ts', 'app/dist/g.ts', 'app/lib/h.ts', 'app/lib/h.d.ts', 'shared/i.ts', 'shared/deep/j.ts', 'base/src/k.ts']

with tempfile.TemporaryDirectory() as work:
    root = Path(work).resolve()
    app = root/'app'
    for name in FILES:
        (root/name).parent.mkdir(parents=True, exist_ok=True)
        (root/name).write_text('export {};\n')
    os.symlink('../shared', app/'link')
    os.symlink('.', root/'shared/loop')

    def run(config, *args, base=None, cwd=app):
        text = lambda value: json.dumps(value).replace('@', str(root))
        (app/'tsconfig.json').write_text(text(config))
        (root/'base/tsconfig.json').write_text(text(base or {}))
        return subprocess.run([exe, *args], cwd=cwd, capture_output=True, text=True, timeout=10)

    def check(config, expected, base=None):
        # The same project by its absolute path, from its own directory and from another one.
        for args, cwd in [(('-p', str(app)), app), ((), app), (('-p', '../app'), root/'base')]:
            proc = run(config, *args, '--listFilesOnly', base=base, cwd=cwd)
            found = [os.path.relpath(cwd/line, root) for line in proc.stdout.splitlines()]
            found = [name for name in found if name in FILES or name.startswith('app/link/')]
            assert proc.returncode == 0 and found == expected.split(), (config, base, args, found, proc.stderr)

    src = 'app/src/a.ts app/src/b.tsx app/src/deep/c.ts'
    check({'include': ['@/app/src/a.ts']}, 'app/src/a.ts')
    check({'include': ['@/app/src']}, src)
    check({'include': ['@/app/src/**/*.ts']}, 'app/src/a.ts app/src/deep/c.ts')
    check({'include': ['@/app/../shared/./i.ts']}, 'shared/i.ts')
    check({'include': ['@/*/i.ts']}, 'shared/i.ts')
    check({'include': ['${configDir}/../shared', '${configDir}/src/a.ts']}, 'shared/i.ts shared/deep/j.ts app/src/a.ts')
    # Absolute and relative patterns overlap, and the first that matches decides the order.
    check({'include': ['src/deep', '@/shared/*', '@/app/src', 'main.ts']},
          'app/src/deep/c.ts shared/i.ts app/src/a.ts app/src/b.tsx app/main.ts')
    check({'files': ['@/app/src/a.ts'], 'include': ['main.ts', 'src'], 'exclude': ['src/a.ts']},
          'app/src/a.ts app/main.ts app/src/b.tsx app/src/deep/c.ts')
    for include in ['src', '@/app/src', '../app/src/**/*']:
        for exclude in ['src/deep', '@/app/src/deep', '../app/src/deep', '@/app/**/c.ts', '${configDir}/src/deep']:
            check({'include': [include], 'exclude': [exclude]}, 'app/src/a.ts app/src/b.tsx')
    # Relative wildcards in exclude stay in the project.
    check({'include': ['@/shared'], 'exclude': ['**/deep']}, 'shared/i.ts shared/deep/j.ts')
    check({'include': ['@/app/v1.2/*', '@/app/.story/*', 'node_modules/m']}, 'app/v1.2/d.ts app/.story/e.ts app/node_modules/m/f.ts')
    check({'include': ['lib/h.d.ts', '@/app/lib']}, 'app/lib/h.ts')
    # A directory has one name, and links do not lead in circles.
    check({'include': ['link', '@/shared']}, 'app/link/i.ts app/link/deep/j.ts')
    for parent in ['../base/tsconfig.json', '@/base/tsconfig.json']:
        check({'extends': parent}, 'app/src/a.ts', {'include': ['@/app/src/a.ts']})
        check({'extends': parent}, 'base/src/k.ts app/main.ts app/src/deep/c.ts',
              {'include': ['src', '../app/main.ts', '${configDir}/src/deep']})
        check({'extends': parent, 'include': ['src']}, 'app/src/a.ts app/src/b.tsx', {'exclude': ['@/app/src/deep']})
        check({'extends': parent, 'include': ['dist', 'main.ts']}, 'app/main.ts', {'compilerOptions': {'outDir': '../app/dist'}})
        check({'extends': parent, 'include': ['dist', 'main.ts'], 'exclude': []}, 'app/dist/g.ts app/main.ts', {'compilerOptions': {'outDir': '../app/dist'}})
    print('Project root selection passed')

    def errors(config, status, *args, base=None):
        proc = run(config, '--noEmit', '--pretty', 'false', *args, base=base)
        assert proc.returncode == status, (config, proc)
        return (proc.stdout + proc.stderr).replace(str(root), '@').splitlines()

    missing = "error TS18003: No inputs were found in config file '@/app/tsconfig.json'. Specified 'include' paths were '%s' and 'exclude' paths were '%s'."
    assert errors({'include': ['v1.2', '${configDir}/x']}, 2) == [missing % ('["v1.2","${configDir}/x"]', '[]')]
    assert errors({'include': ['@/app/src/a.ts'], 'exclude': ['src']}, 2) == [missing % ('["@/app/src/a.ts"]', '["src"]')]
    assert errors({'extends': '../base/tsconfig.json'}, 2, base={'include': ['x'], 'exclude': ['y']}) == [missing % ('["../base/x"]', '["../base/y"]')]
    assert errors({'files': []}, 2) == ["tsconfig.json(1,11): error TS18002: The 'files' list in config file '@/app/tsconfig.json' is empty."]
    assert errors({'files': [], 'references': [{'path': '../base'}]}, 0) == []
    assert errors({'include': ['src/**', 'main.ts'], 'exclude': ['**/../x']}, 2) == [
        "tsconfig.json(1,14): error TS5010: File specification cannot end in a recursive directory wildcard ('**'): 'src/**'.",
        "tsconfig.json(1,48): error TS5065: File specification cannot contain a parent directory ('..') that appears after a recursive directory wildcard ('**'): '**/../x'."]
    # An absolute root and an import of it are the same file.
    (app/'main.ts').write_text("import { a } from './src/a'; const n: number = a;\n")
    (app/'src/a.ts').write_text("export const a = 'a'; const s: string = 1;\n")
    found = errors({'include': ['@/app/src/a.ts', 'main.ts']}, 2)
    assert len(found) == 2 and all('TS2322' in line for line in found), found
    print('Project root diagnostics passed')
