"""Compare --listFilesOnly with the standard library installed beside the compiler."""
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
        print(f"Standard library listings matched in {len(cases) + 1} configurations")


if __name__ == "__main__":
    modules = Path(".cache/reference/node_modules").resolve()
    library = next((modules / "@typescript").glob("typescript-*/lib/lib.es5.d.ts")).parent
    check(Path(sys.argv[1] if len(sys.argv) > 1 else ".cache/tsbl").resolve(),
          library / "tsc", library)
