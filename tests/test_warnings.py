#!/usr/bin/env python3
"""The report's warnings: do they fire when they should, and only then?

Run with:  python3 tests/test_warnings.py

The screen-usage and clipping warnings used to be computed from the code
range the instrument reports, which only works in BYTE format: an MSO5000
asked for WORD puts codes that span the screen alone into a 16-bit
container, so "(cmax - cmin) / 65535" came out near zero however full the
screen was -- and the clipping test ("cmax >= 65534") never fired at all.
They are now computed from volts against V/div, with a flat-top test as the
backstop.  Both cases are checked here with the real instrument's numbers.
"""
from __future__ import annotations

import os
import string
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rigol_thd.analysis import _flat_top_fraction, analyze     # noqa: E402
from rigol_thd.demo import list_demos, load_demo               # noqa: E402
from rigol_thd.i18n import strings, t                         # noqa: E402

results: list[bool] = []
FS = 200e3
F0 = 385.99992


def check(ok: bool, what: str, detail: str = "") -> bool:
    results.append(bool(ok))
    print(f"  {'OK  ' if ok else 'FAIL'}  {what:46s} {detail}")
    return bool(ok)


def signal(amp: float, n: int = 100_000, clip_hi: float | None = None,
           clip_lo: float | None = None) -> np.ndarray:
    t = np.arange(n) / FS
    v = amp * np.sin(2 * np.pi * F0 * t)
    v += 1e-4 * np.random.default_rng(7).standard_normal(n)
    if clip_hi is not None or clip_lo is not None:
        v = np.clip(v, clip_lo if clip_lo is not None else -np.inf,
                    clip_hi if clip_hi is not None else np.inf)
    return v


def meta_word(vdiv: float, cmin: int = 1200, cmax: int = 1360) -> dict:
    """What a real MSO5104 reports after a WORD-format read."""
    return {"format": "WORD", "code_min": cmin, "code_max": cmax,
            "code_fullscale": 65535, "ch_scale_v_div": vdiv,
            "acq_type": "HRES"}


def warned(r, key: str) -> bool:
    """Is this warning present, whatever the language and its numbers?

    The template is rendered with a marker in every placeholder, and the
    literal pieces between the markers are what has to appear in the
    warning.  That way the check does not depend on the wording, on the
    language in force, or on the values that were substituted.
    """
    raw = strings().get(key, key)
    fields = {name for _, name, _, _ in string.Formatter().parse(raw) if name}
    rendered = t(key, **{f: "\x00" for f in fields})
    parts = [p.strip() for p in rendered.split("\x00") if len(p.strip()) > 4]
    return bool(parts) and any(all(p in w for p in parts) for w in r.warnings)


def run(v, meta, **kw):
    return analyze(v, FS, meta=meta, max_harmonic=20, sinefit=False, **kw)


def test_span_from_volts() -> None:
    """The measurement that exposed this: 250 mVpp at 50 mV/div = 63 %."""
    v = signal(0.1246)
    r = run(v, meta_word(0.05))
    check(not warned(r, "warn.low_adc_span"),
          "63 % of the window is not reported as 0 %",
          f"{np.ptp(v) * 1000:.0f} mVpp at 50 mV/div")

    r = run(v, meta_word(0.2))
    span = next((w for w in r.warnings if "16" in w), "")
    check(warned(r, "warn.low_adc_span") and "16" in span,
          "a quarter-filled window is reported, with the figure",
          span[:52] or "no warning")

    r = run(signal(0.1246), meta_word(0.05, cmin=0, cmax=65535))
    check(not warned(r, "warn.low_adc_span"),
          "the 16-bit container is ignored when V/div is known")

    # No V/div (a file, or an instrument that did not answer): BYTE codes
    # are still usable, a 16-bit container is not.
    r = run(signal(0.1246), {"format": "BYTE", "code_min": 100,
                             "code_max": 140, "code_fullscale": 255})
    check(warned(r, "warn.low_adc_span"),
          "BYTE codes still drive the warning without V/div",
          "40/255 = 16 %")
    r = run(signal(0.1246), {"format": "WORD", "code_min": 1200,
                             "code_max": 1360, "code_fullscale": 65535})
    check(not warned(r, "warn.low_adc_span"),
          "and a WORD container alone never does", "no false 0 %")


def test_clipping() -> None:
    # Hard clipping, WORD format: invisible to the old code-range test.
    r = run(signal(1.6, clip_hi=1.0, clip_lo=-1.0), meta_word(0.25))
    check(warned(r, "warn.clipping"),
          "clipping is caught in WORD format", f"THD {r.thd_f_pct:.2f} %")

    # One-sided clipping in the middle of the screen: neither the code
    # range nor the window usage shows it, only the flat top does.
    r = run(signal(0.9, clip_hi=0.55), meta_word(0.25))
    check(warned(r, "warn.clipping"),
          "a one-sided clip away from the screen edge is caught",
          "72 % of the window")

    # A signal filling the whole window is clipped by definition.
    r = run(signal(1.0), meta_word(0.25))
    check(warned(r, "warn.clipping"),
          "a signal filling the window is reported", "2 Vpp on a 2 V screen")

    # ... and a clean one is not.
    r = run(signal(0.1246), meta_word(0.05))
    check(not warned(r, "warn.clipping"),
          "a clean sine at 63 % is not reported as clipped")
    r = run(signal(0.1246), meta_word(0.05))
    check(r.warnings == [] or all("clip" not in w.lower()
                                  for w in r.warnings),
          "and carries no clipping text at all",
          "; ".join(w[:30] for w in r.warnings) or "no warnings")


def test_flat_top_margin() -> None:
    """The flat-top threshold has to clear a clean sine by a wide margin."""
    pure = _flat_top_fraction(signal(1.0))
    clip10 = _flat_top_fraction(signal(1.0, clip_hi=0.9, clip_lo=-0.9))
    check(0.10 <= pure <= 0.15,
          "a clean sine sits at the theoretical 12.8 %", f"{pure:.3f}")
    check(clip10 > 0.28, "10 % clipping is far above it", f"{clip10:.3f}")
    check(_flat_top_fraction(np.zeros(1000)) == 0.0,
          "a flat line does not divide by zero")
    check(_flat_top_fraction(np.ones(4)) == 0.0,
          "a record too short to judge returns 0")


def test_demo_sets_unchanged() -> None:
    """The bundled sets are the control group: three clean, one clipped."""
    for d in list_demos():
        name = d["name"] if isinstance(d, dict) else d
        fs, v, meta = load_demo(name)
        r = analyze(v, fs, meta=meta, max_harmonic=20, sinefit=False)
        clip = any("clip" in w.lower() or "kırp" in w.lower()
                   for w in r.warnings)
        want = name == "clipped"
        check(clip == want,
              f"demo '{name}': clipping warning {'yes' if want else 'no'}",
              f"THD {r.thd_f_pct:.5f} %")


def test_acquisition_line() -> None:
    """The averages belong in the line only when the mode averages."""
    from rigol_thd.report import acquisition_text
    base = {"format": "WORD", "acq_averages": 2.0}
    hres = acquisition_text(dict(base, acq_type="HRES"))
    aver = acquisition_text(dict(base, acq_type="AVERages"))
    norm = acquisition_text(dict(base, acq_type="NORMal"))
    check("averages" not in hres and "HRES" in hres and "WORD" in hres,
          "HRES does not claim to average", hres)
    check("2" in aver and "AVER" in aver,
          "AVERages states how many", aver)
    check("averages" not in norm, "NORMal does not either", norm)
    bare = acquisition_text({"format": "BYTE"})
    check("?" in bare and "BYTE" in bare,
          "an unknown mode is still printed", bare)


def test_sample_rate() -> None:
    """Too slow a sample rate folds out-of-band content into the band."""
    def run_at(rate: float, n: int = 100_000, harmonics: int = 20):
        tt = np.arange(n) / rate
        v = 0.4236 * np.sin(2 * np.pi * F0 * tt)
        v += 1e-4 * np.random.default_rng(3).standard_normal(n)
        return analyze(v, rate, meta=meta_word(0.2),
                       max_harmonic=harmonics, sinefit=False)

    # The measurement that prompted this: 20 kSa/s with 20 harmonics of
    # 386 Hz.  Every harmonic fits under Nyquist, so the old warnings all
    # stayed quiet while a 55 kHz switching spur folded into the audio band.
    r = run_at(20e3)
    check(warned(r, "warn.low_sample_rate"),
          "2.6x the top harmonic is reported", "20 kSa/s, 386 Hz x 20")
    check(not warned(r, "warn.above_nyquist"),
          "and not confused with harmonics past Nyquist")
    text = next((w for w in r.warnings if "2.6" in w), "")
    check("7.72 kHz" in text and "10 kHz" in text,
          "the warning names the harmonic and Nyquist", text[:58])

    r = run_at(772e3, n=200_000)
    check(not warned(r, "warn.low_sample_rate"),
          "a healthy rate says nothing", "772 kSa/s = 100x")
    r = run_at(50e3)
    check(not warned(r, "warn.low_sample_rate"),
          "6.5x, what --oversample aims for, is fine", "50 kSa/s")
    r = run_at(25e3)
    check(warned(r, "warn.low_sample_rate"),
          "3.2x is still reported", "25 kSa/s")

    # Harmonics above Nyquist are a different fault and keep their own
    # warning; the rate is then measured against Nyquist, not the harmonic.
    r = run_at(12e3, harmonics=40)
    check(warned(r, "warn.above_nyquist"),
          "harmonics past Nyquist are still reported separately")

    for d in list_demos():
        name = d["name"] if isinstance(d, dict) else d
        fs, v, meta = load_demo(name)
        r = analyze(v, fs, meta=meta, max_harmonic=20, sinefit=False)
        if not check(not warned(r, "warn.low_sample_rate"),
                     f"demo '{name}' is sampled fast enough",
                     f"{fs / (r.f0 * 20):.0f}x"):
            break


def main() -> int:
    print("report warnings")
    print("=" * 78)
    test_span_from_volts()
    test_clipping()
    test_flat_top_margin()
    test_demo_sets_unchanged()
    test_acquisition_line()
    test_sample_rate()
    print("=" * 78)
    bad = results.count(False)
    print(f"{len(results) - bad}/{len(results)} checks passed"
          if bad else "all tests passed")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
