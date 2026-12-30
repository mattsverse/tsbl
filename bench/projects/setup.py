"""Install the pinned benchmark projects in a disposable Linux sandbox."""

import concurrent.futures
import os
import shutil
import subprocess
import sys
from pathlib import Path

from pins import PROJECTS

BASE = Path(__file__).resolve().parent


def prepare(p):
    slug = p["name"].split("/")[-1]
    root = BASE / "inputs" / slug
    root.mkdir(exist_ok=True, parents=True)
    env = dict(
        os.environ,
        CI="true",
        PUPPETEER_SKIP_CHROMIUM_DOWNLOAD="true",
        PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD="1",
        npm_config_registry="https://registry.npmjs.org",
        COREPACK_ENABLE_DOWNLOAD_PROMPT="0",
    )
    with (BASE / f"{slug}.log").open("w") as log:

        def run(*cmd, timeout=360):
            print(*cmd, file=log, flush=True)
            subprocess.run(
                cmd,
                cwd=root,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=env,
                check=True,
                timeout=timeout,
            )

        try:
            if not (root / ".git").exists():
                run("git", "init", "-q")
            if (
                subprocess.run(
                    ["git", "rev-parse", "--verify", "HEAD"],
                    cwd=root,
                    capture_output=True,
                    check=False,
                    text=True,
                ).stdout.strip()
                != p["sha"]
            ):
                run(
                    "git",
                    "fetch",
                    "--depth=1",
                    "--no-tags",
                    "-q",
                    "https://github.com/" + p["name"] + ".git",
                    p["sha"],
                )
                run("git", "checkout", "-q", "--detach", "FETCH_HEAD")
            assert (root / p["config"]).exists()
            if p["manager"].startswith(("pnpm@", "@nubjs/nub@")):
                filters = {
                    "t3code": ["t3...", "@t3tools/scripts..."],
                    "vitest": ["vitest..."],
                    "typeorm": ["typeorm..."],
                    "trpc": ["@trpc/server..."],
                    "drizzle-orm": ["drizzle-orm..."],
                    "valibot": ["valibot..."],
                }.get(slug, [])
                run(
                    "npm",
                    "exec",
                    "--prefix",
                    str(BASE),
                    "--yes",
                    "--package",
                    p["manager"],
                    "--",
                    "nub" if p["manager"].startswith("@nubjs/nub@") else "pnpm",
                    "install",
                    "--ignore-scripts",
                    "--frozen-lockfile",
                    *[s for f in filters for s in ("--filter", f)],
                )
            elif p["manager"].startswith("yarn"):
                run(
                    "npx",
                    "--yes",
                    p["manager"],
                    "install",
                    "--frozen-lockfile",
                    "--ignore-scripts",
                    "--ignore-engines",
                    "--registry",
                    "https://registry.npmjs.org",
                )
            else:
                run("npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund")
            if slug == "vscode":
                deps = BASE / "electron-deps"
                deps.mkdir(exist_ok=True)
                run(
                    "npm",
                    "install",
                    "--prefix",
                    str(deps),
                    "--ignore-scripts",
                    "--no-audit",
                    "--no-fund",
                    "electron@43.7.3",
                )
                shutil.copytree(
                    deps / "node_modules/electron",
                    root / "node_modules/electron",
                    dirs_exist_ok=True,
                )
            if slug == "playwright":
                run("node", "utils/generate_injected.js")
            if slug == "date-fns":
                run(
                    "node_modules/.bin/tsc",
                    "--build",
                    "pkgs/tz",
                    "pkgs/utc",
                    "pkgs/docs",
                )
            print(slug, "installed", flush=True)
        except (OSError, subprocess.SubprocessError, AssertionError) as e:
            print(slug, "failed", str(e)[:160], flush=True)
            return False
    return True


if __name__ == "__main__":
    unknown = set(sys.argv[1:]) - PROJECTS.keys()
    if unknown:
        raise SystemExit(f"unknown projects: {sorted(unknown)}")
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        ok = list(pool.map(prepare, [PROJECTS[slug] for slug in sys.argv[1:] or PROJECTS]))
    sys.exit(not all(ok))
