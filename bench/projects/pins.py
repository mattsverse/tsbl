"""Pinned projects for matching diagnostics and for performance measurements."""

import json
from pathlib import Path


def load(name):
    rows = json.loads(Path(__file__).with_name(name).read_text())
    return {row["name"].split("/")[-1]: row for row in rows}


TIMED = load("repos.json")
CORRECTNESS = load("correctness.json")
PROJECTS = TIMED | CORRECTNESS
