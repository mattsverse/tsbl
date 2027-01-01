"""Compare input and output listings with the standard library installed beside the compiler."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def listed(command, root, *args, status=0):
    proc = subprocess.run([command, "--listFilesOnly", "--pretty", "false", *args],
                          cwd=root, capture_output=True, text=True, timeout=30)
    assert proc.returncode == status, (args, proc)
    return [Path(line) for line in proc.stdout.splitlines() if Path(line).is_absolute()]


def compile_listing(command, app, options, libraries, lib):
    proc = subprocess.run([command, "--pretty", "false", *options], cwd=app,
                          capture_output=True, text=True, timeout=30)
    assert proc.returncode in (0, 1, 2), (options, proc)
    lines = []
    messages = []
    for line in (proc.stdout + proc.stderr).splitlines():
        if line.startswith("TSFILE: "):
            path = Path(line.removeprefix("TSFILE: "))
            assert path.is_absolute() and path.is_file(), (options, line)
            lines.append(line)
        elif line.startswith("/"):
            path = Path(line)
            lines.append(str(lib / path.name if path.parent == libraries else path))
        else:
            messages.append(line)
    return proc.returncode, lines, messages


def check_compile_listings(exe, tsc, app, libraries, lib):
    # The import puts dep before main in program order. Use the same
    # destination for each compiler, starting empty both times.
    (app / "tail.ts").write_text("export const tail = true;")
    (app / "list.json").write_text(
        '{"compilerOptions":{"module":"esnext","moduleResolution":"bundler",'
        '"listFiles":true,"listEmittedFiles":true,"sourceMap":true,'
        '"declaration":true,"declarationMap":true},"files":["main.ts","tail.ts"]}')
    out = app / "listing"
    cases = [
        (),
        ("--noEmit",),
        ("--noEmitOnError",),
        ("--noCheck", "--listFiles", "false"),
        ("--listFilesOnly",),
        ("--noCheck", "--listFiles", "null"),
        ("--noCheck", "--listEmittedFiles", "null"),
        ("--listFilesOnly", "false", "--noEmit"),
        ("--listEmittedFiles", "false"),
        ("--noCheck", "--emitDeclarationOnly", "--declarationDir", "listing/types"),
        ("--listfiles", "false", "-listEmittedFiles", "--noCheck"),
    ]
    for flags in cases:
        args = ("-p", "list.json", "--outDir", "listing", *flags)
        results = []
        for compiler in (tsc, exe):
            assert not out.exists()
            results.append(compile_listing(compiler, app, args, libraries, lib))
            if out.exists():
                shutil.rmtree(out)
        assert results[0] == results[1], (args, results)
        if not flags:
            status, paths, errors = results[0]
            assert status == 2 and errors and "TS2322" in errors[0]
            outputs = [line for line in paths if line.startswith("TSFILE: ")]
            assert len(outputs) == 12 and paths[:12] == outputs
            assert paths[-3:] == [str(app / f"{stem}.ts") for stem in ("dep", "main", "tail")]
    print(f"Compile listings matched in {len(cases)} configurations")


def check(binary, tsc, libraries):
    with tempfile.TemporaryDirectory() as work:
        root = Path(work).resolve()
        app = root / "app"
        app.mkdir()
        (app / "dep.ts").write_text("export const n = 1")
        (app / "main.ts").write_text("import { n } from './dep'; const s: string = n")
        (app / "reference.ts").write_text('/// <reference lib="es2015.promise" />\n')
        (app / "tsconfig.json").write_text('{"compilerOptions":{"lib":["ES2017","DOM"]},"files":["main.ts"]}')
        exe = root / binary.name
        shutil.copy2(binary, exe)
        pair = [app / "dep.ts", app / "main.ts"]
        # The independent executable has no physical standard library sources.
        assert listed(exe, app, "-p", ".") == pair

        lib = root / "lib"
        lib.mkdir()
        for file in libraries.glob("lib*.d.ts"):
            shutil.copyfile(file, lib / file.name)
        assert (lib / "lib.es5.d.ts").is_file()
        cases = [
            ("-p", "."),
            ("--ignoreConfig", "main.ts"),
            ("--ignoreConfig", "--noLib", "main.ts"),
            ("--ignoreConfig", "--noLib", "reference.ts"),
            ("--ignoreConfig", "--lib", "es5", "reference.ts"),
            ("--ignoreConfig", "--lib", "dom,es2015.core,es6,es5", "main.ts"),
            ("--ignoreConfig", "--lib", "es2020,webworker,es2020", "main.ts"),
        ]
        for target in [*(f"es{year}" for year in range(2015, 2027)), "esnext"]:
            cases.append(("--ignoreConfig", "--target", target, "main.ts"))
        for name in ("dom", "es2015"):
            directory = app / "node_modules" / "@typescript" / f"lib-{name}"
            directory.mkdir(parents=True)
            (directory / "index.d.ts").write_text(f"declare const {name}: number;")
        cases.extend([
            ("--ignoreConfig", "--libReplacement", "main.ts"),
            ("--ignoreConfig", "--libReplacement", "--lib", "dom,es2015", "main.ts"),
            ("--ignoreConfig", "--libReplacement", "--lib", "es2015,dom", "main.ts"),
            ("--ignoreConfig", "--libReplacement", "--lib", "es5,dom", "main.ts"),
        ])
        for args in cases:
            expected = listed(tsc, app, *args)
            # Only the installation root differs. Compare every path in order.
            expected = [lib / p.name if p.parent == libraries else p for p in expected]
            found = listed(exe, app, *args)
            assert found == expected, (args, found, expected)
        args = ("--ignoreConfig", "missing.ts")
        expected = listed(tsc, app, *args, status=1)
        assert [lib / p.name for p in expected] == listed(exe, app, *args, status=1)
        assert not list(app.glob("*.js"))
        check_compile_listings(exe, tsc, app, libraries, lib)
        print(f"Standard library listings matched in {len(cases) + 1} configurations")


if __name__ == "__main__":
    modules = Path(".cache/reference/node_modules").resolve()
    library = next((modules / "@typescript").glob("typescript-*/lib/lib.es5.d.ts")).parent
    check(Path(sys.argv[1] if len(sys.argv) > 1 else ".cache/tsbl").resolve(),
          library / "tsc", library)
