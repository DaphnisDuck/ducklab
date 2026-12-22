#!/usr/bin/env python3
"""Synthetic reader proof for `ducklab-report-access`: run on the owner workstation before any activation.

    python3 -B tests/report_access_reader_proof.py EMPTY_PRIVATE_FOLDER

It builds a throwaway HOME, VM and approvals file, contacts nothing, and serves invented reports in the named
folder through the real tool. The reader opens each printed path between the steps. Everything it wrote is removed
at the end, and it fails if anything is left. Never name the live staging folder.
"""

import hashlib
import os
from pathlib import Path
import subprocess
import sys

from test_report_staging import Workstation
from test_visibility_pilot import Fixture

TOOL = Path(__file__).resolve().parent.parent / "bin" / "ducklab-report-access"
REPORTS = (("synthetic-a", "00000000a001"), ("synthetic-a", "00000000a002"), ("synthetic-b", "00000000b001"))


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    root = Path(sys.argv[1]).absolute()
    if not root.is_dir() or os.listdir(root):
        sys.exit("The reader folder must exist and be empty.")
    fixture = Fixture()
    station = Workstation(fixture.home)

    def run(*args):
        subprocess.run([sys.executable, "-B", str(TOOL), *map(str, args)], env=station.env, check=True)

    def pause(text):
        print(f"\n{text}\nPress Enter when the reader has answered.", flush=True)
        if not sys.stdin.readline():
            sys.exit("Stopped early.")

    active = False
    try:
        digests = {}
        for project, identifier in REPORTS:
            if not (fixture.home / project).exists():
                subprocess.run(["git", "init", "-q", str(fixture.home / project)], check=True)
            reports = fixture.home / ".local/state/ducklab/projects" / project / "reports"
            reports.mkdir(parents=True, mode=0o700, exist_ok=True)
            raw = (f"> Report `{identifier}` · 1 · Scotty · 2026-07-04 09:00:00 CDT\n\n"
                   f"# Synthetic report {identifier}\n\nInvented text for a reader proof.\n").encode()
            (reports / f"{identifier}.md").write_bytes(raw)
            digests[project, identifier] = hashlib.sha256(raw).hexdigest()
        station.approve()
        active = True  # an activation that fails partway may already have written files
        run("activate", "--reference", "00000000f001", "--root", root, "--no-ledger",
            "--approvals-sha256", hashlib.sha256(station.approvals.read_bytes()).hexdigest())
        for (project, identifier), digest in digests.items():
            run("admit", "--project", project, "--report", identifier, "--report-sha256", digest)
        print("\nExpected canonical sha256 for each path:")
        for (project, identifier), digest in digests.items():
            print(f"  {digest}  {root / project / identifier}.json")
        pause("Step 1. The reader opens each exact path and recomputes sha256 over header + blank line + body.")
        run("withhold", "--project", REPORTS[0][0], "--report", REPORTS[0][1])
        run("refresh")
        pause(f"Step 2. {REPORTS[0][0]}/{REPORTS[0][1]}.json must be absent; the other two must still open.")
        run("withhold", "--all")
        run("refresh")
        pause("Step 3. Every path must be absent.")
    finally:
        if active:
            subprocess.run([sys.executable, "-B", str(TOOL), "withhold", "--all"], env=station.env)
        station.cleanup()
        fixture.cleanup()
        if left := os.listdir(root):
            sys.exit(f"The proof failed: the folder still holds {len(left)} entries. Inspect and remove them by hand.")
    print("Done; the folder is empty and the throwaway stores are removed.")


if __name__ == "__main__":
    main()
