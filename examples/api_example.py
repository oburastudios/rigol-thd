#!/usr/bin/env python3
"""Using rigol_thd from your own script.

Sweeps a few frequencies, measures THD at each one and writes both a CSV
summary and a PDF report.  With no hardware around, leave SCOPE on the
"sim:..." string -- every call below behaves the same way.
"""
import csv
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from rigol_thd import analyze, format_text, set_language, write_pdf
from rigol_thd.scope import MSO5000
from rigol_thd.simulate import SimScope

SCOPE = "sim:f0=1000,h2=-62,h3=-55,noise=3e-5,bits=8,hres=4"  # or "192.168.1.50"
CHANNEL = 1
FREQUENCIES = [100, 1_000, 10_000, 100_000]

# Reports follow the selected language; "tr" would write them in Turkish.
set_language("en")


def open_scope(resource):
    return (SimScope(resource) if resource.lower().startswith("sim")
            else MSO5000(resource, timeout=30.0))


with open_scope(SCOPE) as sc, \
        open("sweep.csv", "w", newline="", encoding="utf-8") as fh:
    print(sc.idn)
    w = csv.writer(fh)
    w.writerow(["f0_Hz", "V1_rms", "THD_%", "THD+N_%", "SINAD_dB", "ENOB"])

    for f in FREQUENCIES:
        # Set your generator to f here (over SCPI/USB), then:
        sc.auto_setup(CHANNEL, f0=f, cycles=200, max_harmonic=20,
                      acq="HRESolution")
        fs, v, meta = sc.read_waveform(CHANNEL)
        r = analyze(v, fs, f0=f, max_harmonic=20, meta=meta)

        print(f"{f:>8} Hz   THD {r.thd_f_pct:8.5f} %   "
              f"THD+N {r.thdn_f_pct:8.5f} %   ENOB {r.enob:.2f}")
        w.writerow([f"{r.f0:.6f}", f"{r.v1_rms:.6g}", f"{r.thd_f_pct:.6g}",
                    f"{r.thdn_f_pct:.6g}", f"{r.sinad_db:.4g}", f"{r.enob:.3f}"])

        # A full PDF report for this point (limit=1.0 draws a PASS/FAIL box):
        write_pdf(r, f"sweep_{f}Hz.pdf", meta, v, limit=1.0)

        # ...or the same thing as text:
        # print(format_text(r, meta))

print("\nwrote sweep.csv and one PDF per frequency")
