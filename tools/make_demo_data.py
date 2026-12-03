#!/usr/bin/env python3
"""Produce the demo data sets that ship with the package.

Output: rigol_thd/data/<name>.npz
  codes : the raw ADC codes an MSO5000 returns from :WAVeform:DATA?
          (WORD -> uint16, BYTE -> uint8)
  meta  : a JSON string holding the PREamble fields and the expected values

The data is stored exactly as the oscilloscope hands it over, byte for
byte, and the loader applies the same conversion the real driver uses::

    V = (code - yorigin - yreference) * yincrement

A demo data set therefore exercises the code-to-volts path as well as the
analysis itself.

Usage:  python3 tools/make_demo_data.py
"""
from __future__ import annotations

import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), "rigol_thd", "data")

N = 100_000          # points (100 ms at 1 MSa/s)
FS = 1_000_000.0     # sample rate


def quantize(x: np.ndarray, vdiv: float, bits: int):
    """Move an array of volts onto the MSO5000 code plane.

    Full scale is 8 * V/div.  The WORD format uses a 16-bit code plane;
    outside HRES the real ADC is 8-bit, so the low bits stay empty.
    """
    fullscale = 8.0 * vdiv
    yinc_word = fullscale / 65536.0
    yref = 32768.0
    if bits >= 16:
        codes = np.round(x / yinc_word) + yref
        codes = np.clip(codes, 0, 65535).astype(np.uint16)
        return codes, yinc_word, yref, "WORD", "u2"
    if bits == 8:
        # BYTE format: an 8-bit code plane, so yincrement is large
        yinc = fullscale / 256.0
        codes = np.round(x / yinc) + 128.0
        codes = np.clip(codes, 0, 255).astype(np.uint8)
        return codes, yinc, 128.0, "BYTE", "u1"
    # an 8-bit ADC inside the WORD frame (HRES-like, with extra bits)
    levels = 1 << bits
    lsb = fullscale / levels
    q = np.round(x / lsb) * lsb                    # the real ADC step first
    codes = np.clip(np.round(q / yinc_word) + yref, 0, 65535).astype(np.uint16)
    return codes, yinc_word, yref, "WORD", "u2"


def sine(t, f0, ampl, harmonics_dbc, phase0=0.0):
    x = ampl * np.sin(2 * np.pi * f0 * t + phase0)
    for k, dbc in sorted(harmonics_dbc.items()):
        ak = ampl * 10 ** (dbc / 20.0)
        x = x + ak * np.sin(2 * np.pi * k * f0 * t + 0.3 * k)
    return x


def thd_from_dbc(harmonics_dbc: dict) -> float:
    p = sum((10 ** (d / 20.0)) ** 2 for k, d in harmonics_dbc.items() if k >= 2)
    return 100.0 * math.sqrt(p)


def thd_reference(wave, f0: float, kmax: int = 40, m: int = 1 << 16) -> float:
    """THD_F (%) of the ideal wave: no noise, no quantisation.

    Computed INDEPENDENTLY of the FFT path, by integrating the Fourier
    series directly over a single cycle (a trapezoid sum over m points).
    The result of analysis.py is therefore checked against an independent
    reference rather than against its own generator.

    ``wave(t)`` is a function that can sample one cycle.
    """
    th = np.linspace(0.0, 2 * np.pi, m, endpoint=False)
    x = wave(th / (2 * np.pi * f0))
    amps = []
    for k in range(1, kmax + 1):
        a = 2.0 * np.mean(x * np.cos(k * th))
        b = 2.0 * np.mean(x * np.sin(k * th))
        amps.append(math.hypot(a, b))
    v1 = amps[0]
    harm = math.sqrt(sum(a * a for a in amps[1:]))
    return 100.0 * harm / v1 if v1 > 0 else float("nan")


# --------------------------------------------------------------------------
# The data sets
# --------------------------------------------------------------------------
def ds_clean(rng):
    """A low-distortion source: the floor HRES + WORD can resolve."""
    # Vertical fill ~80 % (full scale = 8*vdiv = 2.0 Vpp/2 = +-1.0 V)
    f0, ampl, vdiv = 1000.0, 0.8, 0.25
    harm = {2: -90.0, 3: -84.0, 5: -96.0}
    t = np.arange(N) / FS
    def ideal(tt):
        return sine(tt, f0, ampl, harm)
    x = ideal(t) + rng.normal(0.0, 8e-6, N)   # the noise left after HRES
    return dict(
        x=x, vdiv=vdiv, bits=16, f0=f0, ampl=ampl, harm=harm,
        ideal=ideal, tol=3.0,
        acq="HRES", bwlimit="20M", averages=16.0,
        title="Clean source (~0.007 %)",
        description="A low-distortion 1 kHz sine. Close to what an MSO5104 "
                    "can actually reach in practice, with HRES and 16x "
                    "averaging.")


def ds_amp(rng):
    """A typical audio amplifier output; f0 is off the bin grid."""
    f0, ampl, vdiv = 997.3, 1.6, 0.5     # does not fit 100 ms -> leakage
    harm = {2: -58.0, 3: -53.0, 4: -72.0, 5: -66.0, 7: -78.0}
    t = np.arange(N) / FS
    def ideal(tt):
        return sine(tt, f0, ampl, harm)
    x = ideal(t)
    x += 2.5e-4 * np.sin(2 * np.pi * 50.0 * t + 1.1)   # mains hum
    x += rng.normal(0.0, 6e-5, N)
    return dict(
        x=x, vdiv=vdiv, bits=16, f0=f0, ampl=ampl, harm=harm,
        ideal=ideal, tol=1.0,
        acq="HRES", bwlimit="20M", averages=1.0,
        title="Audio amplifier (~0.27 %)",
        description="A typical class A/B output: h2/h3 dominated, with 50 Hz "
                    "hum. f0 is 997.3 Hz, so the record holds no whole number "
                    "of cycles; it exercises the windowing and the leakage "
                    "behaviour.")


def ds_clipped(rng):
    """An overdriven, clipped output: large distortion."""
    f0, ampl, vdiv = 1000.0, 2.0, 0.5
    t = np.arange(N) / FS
    def ideal(tt):
        return np.clip(ampl * np.sin(2 * np.pi * f0 * tt), -1.75, 1.75)
    x = ideal(t) + rng.normal(0.0, 5e-5, N)
    return dict(
        x=x, vdiv=vdiv, bits=16, f0=f0, ampl=ampl, harm=None,
        ideal=ideal, tol=1.0,
        acq="HRES", bwlimit="20M", averages=1.0,
        title="Clipped output (~5 %)",
        description="A 2 Vpk sine clipped at 1.75 V. Odd harmonics dominate; "
                    "it shows the difference between THD_F and THD_R at large "
                    "distortion.")


def ds_noisy(rng):
    """8-bit BYTE format, noisy and humming: the worst case."""
    f0, ampl, vdiv = 1000.0, 1.2, 0.5
    harm = {2: -52.0, 3: -48.0, 5: -60.0, 9: -70.0}
    t = np.arange(N) / FS
    def ideal(tt):
        return sine(tt, f0, ampl, harm)
    x = ideal(t)
    x += 1.2e-3 * np.sin(2 * np.pi * 50.0 * t + 0.7)
    x += 6e-4 * np.sin(2 * np.pi * 150.0 * t + 2.0)
    x += rng.normal(0.0, 9e-4, N)
    return dict(
        x=x, vdiv=vdiv, bits=8, f0=f0, ampl=ampl, harm=harm,
        ideal=ideal, tol=6.0,
        acq="NORM", bwlimit="OFF", averages=1.0,
        title="Noisy, 8-bit BYTE (~0.45 %)",
        description="Recorded without averaging or HRES, in BYTE format. It "
                    "shows how 8-bit quantisation and the noise floor set the "
                    "limit of the measurement.")


SEEDS = {"clean": 11, "amp": 22, "clipped": 33, "noisy": 44}

BUILDERS = {
    "clean": ds_clean,
    "amp": ds_amp,
    "clipped": ds_clipped,
    "noisy": ds_noisy,
}


def build(name: str) -> tuple[np.ndarray, dict]:
    # A fixed seed, so every run produces bit-identical data sets
    rng = np.random.default_rng(SEEDS[name])
    d = BUILDERS[name](rng)
    codes, yinc, yref, fmt, dtype = quantize(d["x"], d["vdiv"], d["bits"])
    meta = {
        "name": name,
        "title": d["title"],
        "description": d["description"],
        "idn": "RIGOL TECHNOLOGIES,MSO5104,DEMO00000001,00.01.03.00.03",
        "model": "MSO5104",
        "channel": 1,
        "mode": "RAW",
        "format": fmt,
        "dtype": dtype,
        "points": int(codes.size),
        "sample_rate": FS,
        "x_increment": 1.0 / FS,
        "x_origin": 0.0,
        "y_increment": yinc,
        "y_origin": 0.0,
        "y_reference": yref,
        "code_min": int(codes.min()),
        "code_max": int(codes.max()),
        "code_fullscale": (1 << (16 if dtype == "u2" else 8)) - 1,
        "acq_type": d["acq"],
        "acq_averages": d["averages"],
        "bwlimit": d["bwlimit"],
        "timebase_s_div": (N / FS) / 10.0,
        "ch_scale_v_div": d["vdiv"],
        "ch_offset_v": 0.0,
        "ch_coupling": "AC",
        "ch_probe": 1.0,
        "ch_bwlimit": d["bwlimit"],
        "f0_nominal": d["f0"],
        "demo": True,
    }
    # The expected THD comes from a direct Fourier integral over one cycle
    # of the ideal wave: a reference independent of the FFT path.
    # THD_F depends by definition on how many harmonics are summed (clearly
    # so on a clipped wave), so a small table is stored instead of one
    # number.
    meta["expected_thd_pct_by_harmonics"] = {
        str(k): round(thd_reference(d["ideal"], d["f0"], kmax=k), 6)
        for k in (5, 10, 20, 40)
    }
    meta["expected_thd_pct"] = meta["expected_thd_pct_by_harmonics"]["20"]
    meta["tolerance_pct"] = d["tol"]      # relative deviation limit, %
    if d["harm"]:
        meta["harmonics_dbc"] = {str(k): v for k, v in d["harm"].items()}
        meta["thd_from_harmonics_pct"] = round(thd_from_dbc(d["harm"]), 6)
    return codes, meta


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    total = 0
    for name in BUILDERS:
        codes, meta = build(name)
        path = os.path.join(OUT, f"{name}.npz")
        np.savez_compressed(path, codes=codes,
                            meta=np.array(json.dumps(meta,
                                                     ensure_ascii=False)))
        size = os.path.getsize(path)
        total += size
        print(f"  {name:11s} {codes.size:>8,} points  {meta['format']:4s}  "
              f"{size / 1024:7.1f} KiB  {meta['title']}")
    print(f"  {'total':11s} {'':>8}          {'':4s}  {total / 1024:7.1f} KiB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
