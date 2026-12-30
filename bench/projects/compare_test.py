"""Regression tests for the full-project compatibility check."""

from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from compare import diagnostics, difference, invoke, project_files


class CompareTest(unittest.TestCase):
    message = "src/test.ts(4,2): error TS2322: Type 'A' is not assignable to type 'B'."
    detail = "  Types of property 'p' are incompatible.\n    Type 'string' is not assignable to type 'number'."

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


if __name__ == "__main__":
    unittest.main()
