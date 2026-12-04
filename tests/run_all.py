#!/usr/bin/env python3
"""Run every test in this directory and report one summary.

Usage:  python3 tests/run_all.py [name ...]

Each test file is a standalone program that returns 0 when it passes, so
they are run as subprocesses: one failing test cannot take the rest down
with it.  Naming one or more tests runs only those (the ``test_`` prefix
is optional).
"""
from __future__ import annotations

import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

#: Slowest last, so a quick mistake surfaces quickly.
ORDER = [
    "test_platform.py",
    "test_warnings.py",
    "test_i18n.py",
    "test_demo.py",
    "test_pdf.py",
    "test_sweep.py",
    "test_fresp.py",
    "test_web_params.py",
    "test_faults.py",
    "test_web_apply.py",
    "test_restart.py",
]


def discover(argv: list[str]) -> list[str]:
    found = sorted(f for f in os.listdir(HERE)
                   if f.startswith("test_") and f.endswith(".py"))
    files = [f for f in ORDER if f in found] + [f for f in found
                                                if f not in ORDER]
    if not argv:
        return files
    wanted = []
    for name in argv:
        base = name if name.endswith(".py") else f"{name}.py"
        if not base.startswith("test_"):
            base = f"test_{base}"
        if base in files:
            wanted.append(base)
        else:
            print(f"unknown test: {name}", file=sys.stderr)
    return wanted


def main(argv: list[str]) -> int:
    files = discover(argv)
    if not files:
        return 1
    print(f"running {len(files)} test files\n")
    rows, failed = [], 0
    for name in files:
        t0 = time.time()
        proc = subprocess.run([sys.executable, os.path.join(HERE, name)],
                              cwd=ROOT, capture_output=True, text=True)
        dt = time.time() - t0
        ok = proc.returncode == 0
        failed += 0 if ok else 1
        rows.append((name, ok, dt, proc))
        print(f"  {'OK  ' if ok else 'FAIL'}  {name:24s} {dt:6.1f} s")
        if not ok:
            tail = (proc.stdout or "").rstrip().splitlines()[-25:]
            for line in tail:
                print(f"        | {line}")
            if proc.stderr.strip():
                for line in proc.stderr.rstrip().splitlines()[-10:]:
                    print(f"        ! {line}")

    total = sum(r[2] for r in rows)
    print("\n" + "=" * 60)
    print(f"{len(rows) - failed}/{len(rows)} test files passed "
          f"in {total:.0f} s")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
