"""Regression tests for the full-project compatibility check."""

from pathlib import Path
from types import SimpleNamespace
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from compare import (
    check_exports, check_markers, check_outputs, check_program, declaration, diagnostics,
    difference, emit_tree, export_modes, invoke, project_files, type_tests,
)
from pins import CORRECTNESS, TIMED


class CompareTest(unittest.TestCase):
    message = "src/test.ts(4,2): error TS2322: Type 'A' is not assignable to type 'B'."
    detail = "  Types of property 'p' are incompatible.\n    Type 'string' is not assignable to type 'number'."

    def test_project_and_terminal_colors_cannot_change_comparisons(self):
        args = SimpleNamespace(tsc="tsc", tsbl="tsbl", timeout=5)
        with patch("compare.invoke") as run, patch("compare.project_files", return_value={"a.ts"}) as files:
            run.return_value = subprocess.CompletedProcess([], 2, self.message + "\n")
            result = check_program(Path.cwd(), ["-p", "tsconfig.json"], args)
        self.assertTrue(result["passed"])
        commands = [[tool, "--noEmit", "-p", "tsconfig.json", "--pretty", "false"] for tool in ("tsc", "tsbl")]
        self.assertEqual([call.args[0] for call in run.call_args_list], commands)
        self.assertEqual([call.args[0] for call in files.call_args_list], commands)

    def test_consumers_check_intended_errors_with_multiplicity(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "example.ts"
            path.write_text("const ok = 0;\nconst bad: string = 0; // TS2322\n")
            correct = "example.ts(2,7): error TS2322: Type 'number' is not assignable to type 'string'."
            check_markers(path, diagnostics(correct, 2))
            for text in ("", correct.replace("2322", "2345"), correct.replace("(2,", "(1,"),
                         correct.replace("example.ts", "lib.ts"), f"{correct}\n{correct}"):
                with self.subTest(text=text), self.assertRaises(ValueError):
                    check_markers(path, diagnostics(text, 2 if text else 0))
            path.write_text("const ok = 0;\n")
            with self.assertRaises(ValueError):
                check_markers(path, diagnostics("", 0))

    def test_difference_in_explanation_is_a_failure(self):
        expected = diagnostics(self.message + "\n" + self.detail, 2)
        actual = diagnostics(self.message + "\n" + self.detail.replace("number", "bigint"), 2)
        diff = difference(expected, actual)
        self.assertEqual(diff["matching_headers"], 1)
        self.assertEqual(diff["matching_diagnostics"], 0)
        self.assertEqual(diff["missing"], list(expected))
        self.assertEqual(diff["extra"], list(actual))

    def test_order_and_line_endings_do_not_hide_multiplicity(self):
        first = self.message + "\n" + self.detail
        second = "error TS2318: Cannot find global type 'Array'."
        a = diagnostics(f"{first}\n{second}\n{first}\n", 2)
        b = diagnostics(f"{second}\n{first}\n".replace("\n", "\r\n"), 2)
        diff = difference(a, b)
        self.assertEqual(diff["matching_diagnostics"], 2)
        self.assertEqual(diff["missing"], [first])
        self.assertEqual(diff["extra"], [])

    def test_invalid_runs_never_match(self):
        self.assertFalse(diagnostics("", 0))
        for output, code in [
            ("", 1), ("", 2), ("", -11), (self.message, 0), (self.message, 1),
            ("panic", 2), ("  orphan\n" + self.message, 2),
            (self.message + "\nextra log", 2), ("error TS5023: Unknown option.", 2),
            ("tsconfig.json(3,5): error TS5108: Removed option.", 2),
        ]:
            with self.subTest(output=output, code=code), self.assertRaises(ValueError):
                diagnostics(output, code)

    @patch("compare.subprocess.run", side_effect=subprocess.TimeoutExpired("tsbl", 5))
    def test_timeout_is_not_a_clean_check(self, run):
        with self.assertRaisesRegex(ValueError, "timed out"):
            invoke(["tsbl"], Path.cwd(), 5, checked=False)

    def test_files_are_compared_by_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            first = root / "a.ts"
            second = root / "b.ts"
            dependency = root / "node_modules" / "types.d.ts"
            dependency.parent.mkdir()
            for path in first, second, dependency:
                path.touch()
            with patch("compare.invoke") as run:
                run.return_value.stdout = f"{first}\n{dependency}\n"
                self.assertEqual(project_files([], root, 1), {"a.ts"})
                run.return_value.stdout = f"{second}\n"
                self.assertNotEqual(project_files([], root, 1), {"a.ts"})
                run.return_value.stdout = f"{dependency}\n"
                with self.assertRaises(ValueError):
                    project_files([], root, 1)


    def test_schema_projects_are_separate_from_timing_pins(self):
        self.assertEqual(len(TIMED), 10)
        self.assertFalse(CORRECTNESS.keys() & TIMED.keys())
        self.assertTrue({"zod", "valibot", "arktype"} <= CORRECTNESS.keys())
        for item in CORRECTNESS.values():
            self.assertRegex(item["sha"], "^[0-9a-f]{40}$")
            self.assertTrue(item["type_tests"].endswith(".ts"))
            self.assertFalse(Path(item["declaration_root"]).is_absolute())

    def test_a_missing_type_test_cannot_silently_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pattern = "src/**/*.test-d.ts"
            with self.assertRaisesRegex(ValueError, "no type tests"):
                type_tests(root, pattern, set())
            files = {"src/first.test-d.ts", "src/other/second.test-d.ts"}
            for name in files:
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).touch()
            with self.assertRaisesRegex(ValueError, "excludes 1 type tests"):
                type_tests(root, pattern, {"src/first.test-d.ts"})
            self.assertEqual(type_tests(root, pattern, files | {"src/index.ts"}), files)


class ProjectDeclarationTest(unittest.TestCase):
    def test_project_output_keeps_relative_paths_and_reports_all_byte_differences(self):
        args = SimpleNamespace(tsc="tsc", tsbl="tsbl", timeout=10)
        before = {"a/x.d.ts": b"a\nb\n", "b/x.d.ts": b"b", "c/y.d.cts": b"c", "z.d.mts": b"z"}
        after = {"a/x.d.ts": b"a\nc\n", "b/x.d.ts": b"b", "x/y.d.cts": b"c", "z.d.mts": b"z\n"}
        for output in (before, after):
            with self.subTest(output=output), patch("compare.emit_tree", side_effect=[(before, None), (output, None)]):
                result = check_outputs(Path("."), ["-p", "tsconfig.json"], args,
                                       {"declaration_root": "."}, incremental=False)
                self.assertEqual(result["passed"], output == before)
                self.assertEqual(result["matching_declarations"], 4 if output == before else 1)
                if output != before:
                    self.assertEqual(result["missing_files"], ["c/y.d.cts"])
                    self.assertEqual(result["extra_files"], ["x/y.d.cts"])
                    changed = result["changed_files"]
                    self.assertEqual(set(changed), {"a/x.d.ts", "z.d.mts"})
                    self.assertEqual(changed["a/x.d.ts"]["first_difference"]["line"], 2)
                    self.assertEqual(changed["z.d.mts"]["first_difference"]["offset"], 1)

    @patch("compare.invoke")
    def test_project_emit_is_isolated_and_fails_on_unexpected_files_or_output(self, run):
        folders = []
        for files, stdout in (({}, ""), ({"x.d.ts": b""}, ""), ({"x.d.ts": b"A", "x.js": b"B"}, ""),
                              ({"x.d.ts": b"A"}, "warning"), ({"a/x.d.ts": b"A", "b/x.d.ts": b"B"}, "")):
            with self.subTest(files=files, stdout=stdout):
                def emit(command, root, timeout, *, checked):
                    self.assertTrue(checked)
                    self.assertEqual(command[command.index("--rootDir") + 1], "library/src")
                    self.assertEqual(command[command.index("--noEmit") + 1], "false")
                    for flag in ("--noCheck", "--declaration", "--emitDeclarationOnly"):
                        self.assertIn(flag, command)
                    out = command[command.index("--outDir") + 1]
                    info = command[command.index("--tsBuildInfoFile") + 1]
                    self.assertFalse(info.is_relative_to(out))
                    info.write_bytes(b"cache")
                    self.assertNotIn(out, folders)
                    folders.append(out)
                    for name, data in files.items():
                        (out / name).parent.mkdir(exist_ok=True, parents=True)
                        (out / name).write_bytes(data)
                    return SimpleNamespace(stdout=stdout)
                run.side_effect = emit
                args = ("tsbl", Path("."), ["-p", "tsconfig.json"], "library/src", 10)
                if "a/x.d.ts" in files:
                    self.assertEqual(emit_tree(*args, incremental=True), (files, None))
                else:
                    with self.assertRaises(ValueError):
                        emit_tree(*args, incremental=True)
                self.assertFalse(folders[-1].parent.exists())

    @patch("compare.invoke")
    def test_full_emit_compares_every_kind_of_file_including_map_and_json_bytes(self, run):
        files = {"mod.mjs": b"x", "mod.mjs.map": b"{}", "mod.d.mts": b"x",
                 "mod.d.mts.map": b"{}", "sub/data.json": b"{}\n"}

        def emit(command, root, timeout, *, checked):
            self.assertTrue(checked)
            self.assertEqual(command[command.index("--emitDeclarationOnly") + 1], "false")
            for flag in ("--sourceMap", "--declarationMap", "--declaration", "--rewriteRelativeImportExtensions"):
                self.assertIn(flag, command)
            output = command[command.index("--outDir") + 1]
            self.assertFalse(output.exists())
            for name, data in files.items():
                if command[0] == "tsbl" and name.endswith((".map", ".json")):
                    data += b" "
                (output / name).parent.mkdir(parents=True, exist_ok=True)
                (output / name).write_bytes(data)
            return SimpleNamespace(stdout="")

        run.side_effect = emit
        args = SimpleNamespace(tsc="tsc", tsbl="tsbl", timeout=10)
        row = check_outputs(Path("."), ["-p", "."], args, {"declaration_root": "."},
                            incremental=False, full=True, rewrite=True)
        self.assertFalse(row["passed"])
        self.assertEqual(row["matching_files"], 2)
        self.assertEqual(row["matching_by_kind"], {"javascript": 1, "declarations": 1})
        self.assertEqual(row["expected_by_kind"]["declaration_maps"], 1)
        self.assertEqual(set(row["changed_files"]), {"mod.mjs.map", "mod.d.mts.map", "sub/data.json"})
        del files["mod.d.mts.map"]
        with self.assertRaisesRegex(ValueError, "no declaration_maps"):
            emit_tree("tsc", Path("."), [], ".", 10, incremental=False, full=True, rewrite=True)


    @patch("compare.invoke")
    def test_checked_emit_requires_the_same_files_and_complete_diagnostics(self, run):
        message = "src/a.ts(2,1): error TS2344: Bad type\n  Missing 'a'.\n"
        args = SimpleNamespace(tsc="tsc", tsbl="tsbl", timeout=10)
        item = {"declaration_root": "."}
        for actual, changed in ((message, False), (message, True), (message * 2, False),
                                (message.replace("'a'", "'b'"), False), ("", False)):
            with self.subTest(actual=actual, changed=changed):
                def emit(command, root, timeout, *, checked):
                    self.assertFalse(checked)  # A nonzero status can still produce output.
                    self.assertEqual(command[command.index("--noCheck") + 1], "false")
                    out = command[command.index("--outDir") + 1]
                    out.mkdir()
                    for name in ("a.js", "a.js.map", "a.d.ts", "a.d.ts.map"):
                        different = changed and command[0] == "tsbl" and name == "a.d.ts"
                        (out / name).write_bytes(b"changed" if different else b"same")
                    output = message if command[0] == "tsc" else actual
                    return SimpleNamespace(stdout=output, returncode=2 if output else 0)

                run.side_effect = emit
                result = check_outputs(Path("."), ["-p", "."], args, item,
                                       incremental=False, full=True, check_types=True)
                self.assertEqual(result["passed"], actual == message and not changed)
                self.assertEqual(result["matching_files"], 3 if changed else 4)
                self.assertEqual(result["diagnostics"]["reported"], actual.count("error TS"))
                self.assertEqual(result["diagnostics"]["matching_diagnostics"], int(message in actual))


class DeclarationCheckTest(unittest.TestCase):
    def test_strict_and_exact_optional_declarations_must_both_match(self):
        args = SimpleNamespace(tsc="tsc", tsbl="tsbl", timeout=10)
        flags = ["--strict", "--skipLibCheck", "a.ts"]
        for strict in (True, False):
            for exact in (True, False):
                values = [b"a", b"a" if strict else b"b", b"c", b"c" if exact else b"d"]
                with self.subTest(strict=strict, exact=exact), patch("compare.declaration", side_effect=values) as run:
                    result = export_modes(Path("."), flags, args)
                    self.assertEqual(result["passed"], strict and exact)
                    self.assertEqual(result["strict"]["passed"], strict)
                    self.assertEqual(result["exact_optional"]["passed"], exact)
                    configs = [call.args[2] for call in run.call_args_list]
                    enabled = ["--exactOptionalPropertyTypes", *flags]
                    self.assertEqual(configs, [flags, flags, enabled, enabled])

    def test_equal_counts_and_prefixes_do_not_hide_byte_changes(self):
        args = SimpleNamespace(tsc="tsc", tsbl="tsbl", timeout=10)
        expected = b"export declare const x: 1;\nexport declare const y: 2;\n"
        for actual, line in ((expected, None), (expected.replace(b"2", b"3"), 2),
                             (expected[:-1], 2), (expected + b" ", 3), (expected.replace(b"\n", b"\r\n"), 1)):
            with self.subTest(actual=actual), patch("compare.declaration", side_effect=[expected, actual]):
                result = check_exports(Path("."), ["a.ts"], args)
                self.assertEqual(result["passed"], line is None)
                if line is None:
                    self.assertEqual(result["reference_sha256"], result["actual_sha256"])
                    self.assertNotIn("first_difference", result)
                else:
                    self.assertEqual(result["first_difference"]["line"], line)
                    self.assertNotEqual(result["reference_sha256"], result["actual_sha256"])

    def test_requires_clean_run_and_only_the_expected_nonempty_output(self):
        for files, stdout in (({}, ""), ({"x.d.ts": b""}, ""), ({"other.d.ts": b"A"}, ""),
                              ({"x.d.ts": b"A", "x.js": b"B"}, ""), ({"x.d.ts": b"A"}, "warning"),
                              ({"x.d.ts": b"A"}, "")):
            with self.subTest(files=files, stdout=stdout), patch("compare.invoke") as run:
                def emit(command, root, timeout):
                    self.assertIn("--declaration", command)
                    self.assertIn("--emitDeclarationOnly", command)
                    out = command[command.index("--outDir") + 1]
                    for name, data in files.items():
                        (out / name).write_bytes(data)
                    return SimpleNamespace(stdout=stdout)
                run.side_effect = emit
                if files == {"x.d.ts": b"A"} and not stdout:
                    self.assertEqual(declaration("tsbl", Path("."), ["x.ts"], 10), b"A")
                else:
                    with self.assertRaises(ValueError):
                        declaration("tsbl", Path("."), ["x.ts"], 10)


if __name__ == "__main__":
    unittest.main()
