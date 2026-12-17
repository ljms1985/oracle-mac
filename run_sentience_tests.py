"""Run the sentience test suites that can run off the PC.

    python run_sentience_tests.py

Runs, in charter order: test_workspace.py, test_self_model.py,
test_goals.py, test_introspection.py. Exits 0 only when every
suite passes.

test_noticer.py is NOT run here on purpose: its check 4 calls
check_disk_space() with an impossible threshold to prove it
reads real drives — and the disk check looks for Windows drive
letters (C:\\, D:\\ ...), which do not exist on this Linux VM.
That check is PC-gated, not broken: it passed live on the PC
on 2026-12-08 (8/8). Run it on the PC with `python
test_noticer.py` once the PC is back. Do not "fix" it by
weakening the check — the disk check is supposed to read real
Windows drives.
"""

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

SUITES = [
    ("workspace.py (GWT-2/3/4)", "test_workspace.py"),
    ("self_model.py (HOT, AST-1, AE-2)", "test_self_model.py"),
    ("goals.py (AE-1, HOT-3)", "test_goals.py"),
    ("introspection.py (HOT-2, PP-1, HOT-3)", "test_introspection.py"),
]

PC_GATED = [
    ("noticer.py (disk check reads Windows drives)",
     "test_noticer.py — run on the PC once it is back."),
]


def main():
    failures = []
    for label, script in SUITES:
        print(f"=== {label} ===")
        result = subprocess.run(
            [sys.executable, str(HERE / script)],
            cwd=str(HERE), capture_output=False)
        if result.returncode != 0:
            failures.append(script)
        print()
    print("=== PC-gated (skipped here, run on the PC) ===")
    for label, note in PC_GATED:
        print(f"SKIP: {label} — {note}")
    print()
    if failures:
        print(f"FAILED: {', '.join(failures)}")
        return 1
    print("All off-PC sentience suites passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
