"""Regression tests for the full-project compatibility check."""

from pathlib import Path
from types import SimpleNamespace
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from compare import check_markers, check_program, diagnostics, difference, invoke, project_files, type_tests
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


if __name__ == "__main__":
    unittest.main()
