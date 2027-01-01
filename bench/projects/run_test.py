"""Verify the workload selected by the benchmark runner."""

import contextlib
import io
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import run


class CoverageTest(unittest.TestCase):
    def test_prepared_checkouts_use_the_compilers_physical_root(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            checkout = base / "installed" / "example"
            checkout.mkdir(parents=True)
            (base / "inputs").symlink_to(checkout.parent)
            source = checkout / "app.ts"
            source.write_text("export {}")
            dep = checkout / "node_modules" / "lib.d.ts"
            dep.parent.mkdir()
            dep.write_text("export {}")
            listing = subprocess.CompletedProcess([], 0, stdout=f"{source}\n{dep}\n".encode())
            item = {"name": "org/example", "config": "tsconfig.json", "sha": "abc"}
            with patch.object(run, "BASE", base), \
                    patch.object(subprocess, "check_output", side_effect=["abc\n", b'{"compilerOptions":{}}']), \
                    patch.object(subprocess, "run", return_value=listing), \
                    patch.object(run, "measure", return_value={}) as measure, \
                    contextlib.redirect_stdout(io.StringIO()):
                row = run.run(item, True)
            self.assertEqual(row["program_files"], 2)
            self.assertEqual(row["files"], 1)
            self.assertEqual(row["bytes"], source.stat().st_size)
            self.assertEqual(measure.call_count, len(run.BIN))
            for call in measure.call_args_list:
                self.assertEqual(call.args[1], checkout)
            for tool in run.BIN:
                self.assertEqual(row["coverage"][tool]["shared"], 1)


if __name__ == "__main__":
    unittest.main()
