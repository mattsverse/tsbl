"""Apply the TS7 settings used in the published suites, inside scratch clones only."""

import json
import re
import sys
from pathlib import Path

from pins import PROJECTS

BASE = Path(__file__).resolve().parent


def adjustments(slug, config, read):
    """Derive the permitted configuration changes from the pinned files."""
    spec = Path(config)
    if slug == "drizzle-orm":
        spec = spec.with_name("tsconfig.json")
    if slug not in ("drizzle-orm", "typeorm", "date-fns", "excalidraw", "t3code", "valibot"):
        return {}
    changes = {}
    text = read(spec)
    if slug == "excalidraw":
        text = re.sub(r'^\s*"baseUrl":.*$', "", text, flags=re.MULTILINE)
    else:
        data = json.loads(text)
        opt = data["compilerOptions"]
        if slug == "t3code":
            # Some CLIs read the base directly when loading the Effect plugin.
            base = Path("tsconfig.base.json")
            shared = json.loads(read(base))
            shared["compilerOptions"]["plugins"] = []
            changes[base] = json.dumps(shared, indent=2) + "\n"
            opt["plugins"] = []
        if slug == "typeorm":
            opt.update(module="esnext", moduleResolution="bundler")
        if slug == "valibot":
            # TypeScript 7 removed the legacy node (node10) resolver.
            opt["moduleResolution"] = "bundler"
        if slug == "drizzle-orm":
            opt.pop("baseUrl", None)
            opt["paths"] = {"~/*": ["./src/*"], "*": ["./*"]}
        if slug == "date-fns":
            opt.update(composite=False, declaration=True)
        text = json.dumps(data, indent=2) + "\n"
    changes[spec] = text
    return changes


def configure(slug, config):
    root = BASE / "inputs" / slug
    for path, text in adjustments(slug, config, lambda path: (root / path).read_text()).items():
        (root / path).write_text(text)


if __name__ == "__main__":
    unknown = set(sys.argv[1:]) - PROJECTS.keys()
    if unknown:
        raise SystemExit(f"unknown projects: {sorted(unknown)}")
    for slug in sys.argv[1:] or PROJECTS:
        configure(slug, PROJECTS[slug]["config"])
