"""Tests for the demo data sets shipped with the package (no instrument).

Run with:  python3 tests/test_demo.py

The expected THD values were produced by integrating the Fourier series
directly over a single cycle (tools/make_demo_data.py), so this test
checks the analysis path against an independent reference rather than
against its own generator.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np                                             # noqa: E402

from rigol_thd.analysis import analyze                          # noqa: E402
from rigol_thd.demo import (DEFAULT_DEMO, DemoScope, available,  # noqa: E402
                            expected_thd, info, list_demos, load_demo,
                            parse_resource)

HARMONICS = 20


def check(cond: bool, label: str, detail: str = "") -> bool:
    print(f"  {'OK  ' if cond else 'FAIL'}  {label:38s} {detail}")
    return cond


def main() -> int:
    print("rigol-thd demo data set tests")
    print("=" * 84)
    ok = []

    names = available()
    ok.append(check(bool(names), "data sets found", ", ".join(names)))
    ok.append(check(DEFAULT_DEMO in names,
                    "the default data set is present", DEFAULT_DEMO))

    for name in names:
        m = info(name)
        fs, v, meta = load_demo(name)

        # 1) is the load self-consistent?
        ok.append(check(
            v.size == m["points"] and fs == m["sample_rate"]
            and np.isfinite(v).all(),
            f"{name}: load", f"{v.size:,} points @ {fs / 1e6:.1f} MSa/s"))

        # 2) are the codes free of clipping (is the vertical scale sane)?
        full = m["code_fullscale"]
        ok.append(check(
            0 < m["code_min"] and m["code_max"] < full,
            f"{name}: no clipping",
            f"code {m['code_min']}..{m['code_max']} / {full}"))

        # 3) does the measured THD match the documented value?
        r = analyze(v, fs, max_harmonic=HARMONICS, sinefit=False, meta=meta)
        exp = expected_thd(name, HARMONICS)
        tol = float(m.get("tolerance_pct", 5.0))
        dev = 100.0 * abs(r.thd_f_pct - exp) / exp if exp else float("inf")
        ok.append(check(
            dev <= tol, f"{name}: THD is the expected value",
            f"expected {exp:8.5f} %  measured {r.thd_f_pct:8.5f} %  "
            f"(deviation {dev:.2f} %, limit {tol:.0f} %)"))

        # 4) does DemoScope serve the same data (the web / --watch path)?
        with DemoScope(f"demo:{name}") as sc:
            fs2, v2, meta2 = sc.read_waveform(1)
        ok.append(check(
            fs2 == fs and np.array_equal(v2, v) and meta2["points"] == v.size,
            f"{name}: DemoScope serves the same data"))

    # 5) resource parsing
    ok.append(check(parse_resource("demo") == DEFAULT_DEMO,
                    "address: 'demo' -> the default"))
    ok.append(check(parse_resource("demo:clipped") == "clipped",
                    "address: 'demo:clipped'"))
    ok.append(check(parse_resource("192.168.1.50") is None,
                    "address: an IP is not a demo"))

    # 6) the expected-value table against the harmonic count
    clip = expected_thd("clipped", 5), expected_thd("clipped", 40)
    ok.append(check(clip[0] < clip[1],
                    "clipped: THD grows with the harmonic count",
                    f"{clip[0]:.5f} % (5) -> {clip[1]:.5f} % (40)"))

    # 7) the contract list_demos() promises
    rows = list_demos()
    ok.append(check(
        all({"name", "title", "description", "points"} <= set(r)
            for r in rows),
        "list_demos() has every field", f"{len(rows)} entries"))

    # 8) titles and descriptions follow the selected language
    from rigol_thd.i18n import set_language
    try:
        set_language("tr")
        tr_rows = {d["name"]: d["title"] for d in list_demos()}
        set_language("en")
        en_rows = {d["name"]: d["title"] for d in list_demos()}
        ok.append(check(
            all(tr_rows[n] != en_rows[n] for n in en_rows),
            "titles are translated",
            f"{en_rows[DEFAULT_DEMO]} / {tr_rows[DEFAULT_DEMO]}"))
    finally:
        set_language("en")

    print("=" * 84)
    bad = ok.count(False)
    print("all tests passed" if not bad else f"{bad} test(s) failed")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
