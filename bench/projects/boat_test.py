"""Exercise the Boat runner lifecycle without creating a real machine."""

from argparse import Namespace
import contextlib
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch, Mock

import boat
import configure
import setup


class SandboxTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output = Path(directory.name)
        self.args = Namespace(snapshot="private", prepared_sandbox=None, ref="HEAD", mode="compare",
                              ttl=60, timeout=10, projects=["vitest"])
        self.commands = []
        self.provision = '{"id":"box","state":"starting"}\n{"id":"box","state":"ready"}\n'
        self.events = '{"data":"running\\n"}\n{"exitCode":0}\n'
        self.executor = Mock()
        self.executor.wait.return_value = 0

    def transfer(self, *args, **kwargs):
        self.commands.append(args)
        if args[:2] == ("scp", "box:/home/user/result.json"):
            Path(args[2]).write_text('{"vitest": {"passed": true}}')

    def process(self, command, **kwargs):
        self.commands.append(tuple(command[1:]))
        process = Mock() if command[1] in ("new", "fork") else self.executor
        if command[1] in ("new", "fork"):
            process.wait.return_value = 0
            process.stdout = io.StringIO(self.provision)
        else:
            process.stdout = io.StringIO(self.events)
        return contextlib.nullcontext(process)

    def invoke(self):
        (self.output / "source.tar.gz").write_bytes(b"test archive")
        with patch.object(boat, "boat", self.transfer), \
                patch.object(subprocess, "check_output", return_value="abc\n"), \
                patch.object(subprocess, "run"), patch.object(subprocess, "Popen", self.process), \
                contextlib.redirect_stdout(io.StringIO()):
            return boat.run(self.args, self.output)

    def assert_deleted(self):
        self.assertIn("--no-env", self.commands[0])
        self.assertIn("--no-snapshots", self.commands[0])
        cleanup = [cmd for cmd in self.commands if cmd[0] in ("stop", "delete")]
        self.assertEqual(cleanup, [("delete", "box", "--yes", "--json")])
        self.assertEqual(self.commands[-1], cleanup[0])

    def test_failed_delete_falls_back_to_discard_on_stop(self):
        transfer = self.transfer

        def fail_delete(*args, **kwargs):
            transfer(*args, **kwargs)
            if args[0] == "delete":
                raise subprocess.CalledProcessError(1, args)

        self.transfer = fail_delete
        self.assertEqual(self.invoke(), 0)
        self.assertIn("--no-snapshots", self.commands[0])
        self.assertEqual(self.commands[-2:], [("delete", "box", "--yes", "--json"), ("stop", "box", "--json")])

    def test_output_pipe_closed_after_allocation(self):
        with patch("builtins.print", side_effect=BrokenPipeError), self.assertRaises(BrokenPipeError):
            self.invoke()
        self.assert_deleted()

    def test_failed_download_deletes_sandbox(self):
        transfer = self.transfer

        def fail_download(*args, **kwargs):
            if args[:2] == ("scp", "box:/home/user/result.json"):
                raise subprocess.CalledProcessError(1, args)
            transfer(*args, **kwargs)

        self.transfer = fail_download
        with self.assertRaises(subprocess.CalledProcessError):
            self.invoke()
        self.assert_deleted()

    def test_saves_evidence_then_deletes(self):
        self.assertEqual(self.invoke(), 0)
        self.assertEqual((self.output / "run.log").read_text(), "running\n")
        self.assertEqual((self.output / "revision.txt").read_text(), "abc\n")
        script = (self.output / "run.sh").read_text()
        digest = hashlib.sha256(b"test archive").hexdigest()
        self.assertIn(f"'{digest}  source.tar.gz' | sha256sum -c -", script)
        self.assertLess(script.index("sha256sum -c -"), script.index("tar -C compiler"))
        self.assertIn("vitest", json.loads((self.output / "result.json").read_text()))
        self.assert_deleted()

    def test_failed_comparison_preserves_exit_code_and_results(self):
        self.events = '{"exitCode":1}\n'
        self.executor.wait.return_value = 1
        self.assertEqual(self.invoke(), 1)
        self.assertTrue((self.output / "result.json").exists())
        self.assert_deleted()

    def test_prepared_checkouts_are_used_only_in_a_disposable_fork(self):
        self.args.prepared_sandbox = "saved"
        self.provision = '{"event":"created","sandbox":{"id":"box"}}\n{"event":"ready","id":"box"}\n'
        self.assertEqual(self.invoke(), 0)
        self.assertEqual(self.commands[0][:4], ("fork", "saved", "--type", "default"))
        self.assertIn("--wait", self.commands[0])
        script = (self.output / "run.sh").read_text()
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)
        self.assertIn('ln -s "$HOME/project/bench/projects/inputs" inputs', script)
        self.assertIn("python3 setup.py --reuse vitest", script)
        self.assert_deleted()

    def test_never_delete_the_source_if_a_fork_returns_the_source_id(self):
        self.args.prepared_sandbox = "box"
        with self.assertRaisesRegex(RuntimeError, "new sandbox ID"):
            self.invoke()
        self.assertEqual([cmd[0] for cmd in self.commands], ["fork"])

    def test_records_the_host_before_builds_and_measurements(self):
        for mode in ("check", "consumers", "exports", "compare", "declarations", "emit", "checked-emit", "bench"):
            with self.subTest(mode=mode):
                script = boat.job(mode, [], 10, "a" * 64)
                subprocess.run(["bash", "-n"], input=script, text=True, check=True)
                prelude = script.split("blood load --stage-only", 1)[0]
                self.assertIn("export BLOOD_CACHE_MAX_GB=32\n", prelude)
                for command in ("blood --version", "node --version", "/etc/os-release",
                                "uname -a", "/proc/cpuinfo", "nproc", "/proc/meminfo", "ulimit -s"):
                    self.assertIn(command, prelude)

    def test_build_uses_the_staged_sources_before_checking(self):
        for mode in ("consumers", "exports", "compare", "declarations", "emit", "checked-emit", "bench"):
            with self.subTest(mode=mode):
                script = boat.job(mode, [], 10, "a" * 64)
                self.assertIn("blood load --stage-only . --json\n"
                              "blood build --json --release -o .cache/tsbl\n"
                              "sha256sum .cache/tsbl\nblood check --json\n", script)
                self.assertLess(script.index("blood check --json"), script.index("cd bench/projects"))

    @unittest.skipUnless(shutil.which("sha256sum"), "requires the Boat image's checksum command")
    def test_rejects_a_damaged_archive_before_starting_the_compiler(self):
        source = self.output / "source.tar.gz"
        source.write_bytes(b"test archive")
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        script = boat.job("check", [], 10, digest)
        verify = script.split("./verify-blood.sh", 1)[0]
        command = ["bash", "-c", verify]
        subprocess.run(command, cwd=self.output, check=True, capture_output=True)
        source.write_bytes(b"incomplete")
        result = subprocess.run(command, cwd=self.output, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.output / "compiler").exists())

    def test_failed_upload(self):
        transfer = self.transfer

        def fail(*args, **kwargs):
            if args[0] == "scp":
                raise subprocess.CalledProcessError(1, args)
            transfer(*args, **kwargs)

        self.transfer = fail
        with self.assertRaises(subprocess.CalledProcessError):
            self.invoke()
        self.assert_deleted()

    def test_interruption_after_allocation(self):
        self.provision = '{"id":"box"}\nnot-json\n'
        with self.assertRaises(json.JSONDecodeError):
            self.invoke()
        self.assert_deleted()

    def test_interrupted_remote_execution(self):
        self.executor.poll.return_value = None
        self.executor.wait.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.invoke()
        self.executor.terminate.assert_called_once()
        self.assert_deleted()

    def test_no_exit_frame_is_a_failure(self):
        self.events = '{"data":"running"}\n'
        with self.assertRaises(RuntimeError):
            self.invoke()
        self.assert_deleted()

    def test_rejects_an_unknown_slug_before_allocation(self):
        with patch("sys.argv", ["boat.py", "--snapshot", "private", "bench", "unknown"]), \
                contextlib.redirect_stderr(io.StringIO()), patch.object(boat, "sandbox") as create:
            with self.assertRaises(SystemExit):
                boat.main()
            create.assert_not_called()


    def test_comparison_includes_schema_projects_without_changing_benchmarks(self):
        compare = boat.job("compare", [], 10, "a" * 64)
        bench = boat.job("bench", [], 10, "a" * 64)
        for slug in ("zod", "valibot", "arktype"):
            self.assertIn(slug, compare)
            self.assertNotIn(slug, bench)
        for slug in ("t3code", "vitest"):
            self.assertIn(slug, bench)
            self.assertIn(slug, compare)

    def test_cannot_accidentally_time_a_correctness_only_project(self):
        with patch("sys.argv", ["boat.py", "--snapshot", "private", "bench", "zod"]), \
                contextlib.redirect_stderr(io.StringIO()), patch.object(boat, "sandbox") as create:
            with self.assertRaises(SystemExit):
                boat.main()
            create.assert_not_called()

    def test_project_emission_uses_pinned_sources_and_excludes_timing_projects(self):
        for prepared in (False, True):
            for mode in ("declarations", "emit", "checked-emit"):
                script = boat.job(mode, [], 90, "a" * 64, prepared=prepared)
                self.assertIn(f"compare.py --project-{mode} --timeout 90", script)
                self.assertIn("configure.py", script)
                self.assertEqual("setup.py --reuse" in script, prepared)
                self.assertNotIn("npm ci --prefix consumers", script)
                for package in ("arktype", "zod", "valibot"):
                    self.assertIn(package, script)
                self.assertNotIn("vitest", script)
        subset = boat.job("declarations", ["zod"], 90, "a" * 64)
        self.assertIn("setup.py zod", subset)
        self.assertNotIn("arktype", subset)

    def test_published_packages_use_the_lockfile_without_source_checkouts(self):
        for mode in ("consumers", "exports"):
            with self.subTest(mode=mode):
                script = boat.job(mode, [], 90, "a" * 64)
                self.assertIn("npm ci --prefix consumers --ignore-scripts", script)
                self.assertIn(f"compare.py --{mode} --timeout 90", script)
                self.assertNotIn("setup.py", script)
                for package in ("arktype", "zod", "valibot"):
                    self.assertIn(package, script)
                self.assertNotIn("vitest", script)
                self.assertNotIn("arktype", boat.job(mode, ["zod"], 10, "a" * 64))


class PreparedCheckoutTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.root = self.base / "inputs" / "date-fns"
        self.root.mkdir(parents=True)
        self.config = self.root / "tsconfig.json"
        self.config.write_text('{"compilerOptions": {"composite": true}}')
        (self.root / ".gitignore").write_text("node_modules/\n")
        (self.root / "node_modules").mkdir()
        self.git("init", "-q")
        self.git("add", ".gitignore", "tsconfig.json")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.com",
                 "commit", "-qm", "test fixture", "--no-gpg-sign")
        self.pin = dict(sha=self.git("rev-parse", "HEAD").strip(), config=self.config.name)

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True)

    def verify(self):
        setup.verify_checkout(self.root, "date-fns", self.pin)

    def test_parallel_package_manager_installs_use_separate_caches(self):
        caches = []
        with patch.object(setup, "BASE", self.base), patch.object(setup.subprocess, "run") as run:
            run.return_value.stdout = self.pin["sha"]
            for name in ("valibot", "zod"):
                root = self.base / "inputs" / name
                root.mkdir()
                (root / self.pin["config"]).write_text("{}")
                pin = dict(self.pin, name=f"example/{name}", manager="pnpm@12.27.0")
                self.assertTrue(setup.prepare(pin))
                args, kwargs = run.call_args
                self.assertIn("--frozen-lockfile", args[0])
                self.assertIn("--ignore-scripts", args[0])
                cache = Path(kwargs["env"]["npm_config_cache"])
                self.assertFalse(cache.is_relative_to(self.base / "inputs"))
                caches.append(cache)
        self.assertNotEqual(*caches)

    def test_only_the_suite_configuration_is_allowed(self):
        self.verify()
        with patch.object(configure, "BASE", self.base):
            configure.configure("date-fns", self.pin["config"])
        self.verify()
        self.config.write_text('{"compilerOptions": {"noCheck": true}}')
        with self.assertRaisesRegex(ValueError, "unexpected change"):
            self.verify()

    def test_dirty_source_or_stale_dependency_graph_is_rejected(self):
        source = self.root / "stale.ts"
        source.write_text("export {}")
        with self.assertRaisesRegex(ValueError, "stale.ts"):
            self.verify()
        source.unlink()
        (self.root / "node_modules").rmdir()
        with self.assertRaisesRegex(ValueError, "dependencies"):
            self.verify()
        self.pin["sha"] = "different"
        with self.assertRaisesRegex(ValueError, "revision"):
            self.verify()


if __name__ == "__main__":
    unittest.main()
