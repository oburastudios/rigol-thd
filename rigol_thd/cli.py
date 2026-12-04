"""Command-line interface for rigol-thd.

Everything the program can do is reachable from here: a measurement on a
real MSO5000, a simulated or recorded signal, analysis of a saved file,
the web interface, the desktop window, benchmarks and the self test.

The help text below is English only; the measurement reports and the web
interface follow the selected language (``--lang``, ``--list-languages``).
"""
from __future__ import annotations

import argparse
import os
import sys
import time

import numpy as np

from . import __version__
from .analysis import (DEFAULT_WINDOW, analyze, available_windows,
                       parse_excludes)
from .i18n import t
from .platformsupport import fix_console
from .report import (append_trend, eng, format_text, write_csv, write_html,
                     write_json, write_pdf, write_spectrum_csv,
                     write_waveform_csv)
from .scope import ScopeError

ACQ_MAP = {"HRES": "HRESolution", "NORM": "NORMal",
           "AVER": "AVERages", "PEAK": "PEAK"}

#: Output formats ``--format`` accepts.
FORMATS = ("txt", "csv", "json", "pdf", "png", "html", "wave", "spectrum")


# --------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="rigol-thd",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Harmonic distortion measurement with a Rigol MSO5000",
        epilog="""examples:
  # fully automatic measurement over LAN
  rigol-thd --scope 192.168.1.50 --ch 1 --auto

  # 1 kHz, 500 cycles, 30 harmonics, averaged
  rigol-thd --scope 192.168.1.50 --auto --f0 1000 --cycles 500 \\
            --harmonics 30 --acq AVER --averages 64

  # audio-band THD+N (20 Hz - 20 kHz), mains harmonics excluded
  rigol-thd --scope 192.168.1.50 --auto --hp 20 --bw 20000

  # continuous monitoring every 5 s, trend log + reports
  rigol-thd --scope 192.168.1.50 --auto --watch 5 --out run/run1

  # PDF report of a single measurement
  rigol-thd --demo --out report --format pdf

  # no hardware: a recording shipped with the package
  rigol-thd --list-demos
  rigol-thd --demo              # the default data set
  rigol-thd --demo clipped --harmonics 40

  # no hardware: generate a signal with the parameters you want
  rigol-thd --sim "sim:f0=1000,h2=-62,h3=-58,bits=8,hres=4"

  # analyse a saved waveform
  rigol-thd --from-csv wave.csv --fs 2e6

  # level sweep with the built-in generator: 100 mV -> 1 V rms, 6 steps
  rigol-thd --scope 192.168.1.50 --sweep-level 0.1:1:6 --gen-freq 1000 \\
            --acq AVER --averages 64 --out run/sweep

  # frequency response of an amplifier: output on CH1 through a 1/10
  # divider, input on CH2, 20 Hz - 20 kHz in 31 points
  rigol-thd --scope 192.168.1.50 --fresp 20:20000:31 --ch 1 --fresp-in 2 \\
            --fresp-atten 10 --fresp-level 0.1 --out run/amp
""")

    g = p.add_argument_group("connection")
    g.add_argument("--scope", metavar="ADDRESS",
                   help="IP address (raw socket 5555) or VISA resource "
                        "(USB0::0x1AB1::0x0515::...::INSTR)")
    g.add_argument("--sim", nargs="?", const="sim", metavar="SPEC",
                   help="use a simulation instead of an instrument "
                        "(e.g. 'sim:f0=1000,h2=-60,bits=8')")
    g.add_argument("--demo", nargs="?", const="", metavar="NAME",
                   help="work from a recording shipped with the package "
                        "(default one if no name; see --list-demos)")
    g.add_argument("--list-demos", action="store_true",
                   help="list the bundled data sets and exit")
    g.add_argument("--timeout", type=float, default=20.0,
                   help="SCPI timeout [s] (default 20)")
    g.add_argument("--verbose", action="store_true",
                   help="print the SCPI traffic")
    g.add_argument("--retries", type=int, default=2, metavar="N",
                   help="retries per block when a transfer breaks "
                        "(default 2, 0 = off)")
    g.add_argument("--max-fail", type=int, default=10, metavar="N",
                   help="in --watch mode, give up after this many "
                        "consecutive failed measurements "
                        "(default 10, 0 = never)")

    g = p.add_argument_group("instrument settings")
    g.add_argument("--ch", type=int, default=1, help="channel (default 1)")
    g.add_argument("--auto", action="store_true",
                   help="set timebase, memory depth and vertical scale "
                        "automatically")
    g.add_argument("--cycles", type=int, default=200,
                   help="cycles wanted in the record (default 200)")
    g.add_argument("--oversample", type=float, default=6.0,
                   help="sample-rate factor over the highest harmonic (6)")
    g.add_argument("--acq", default="HRES",
                   choices=["HRES", "NORM", "AVER", "PEAK"],
                   help="acquisition type (default HRES: best resolution)")
    g.add_argument("--averages", type=int, default=None,
                   help="number of averages for --acq AVER (2..65536)")
    g.add_argument("--coupling", default="AC", choices=["AC", "DC"],
                   help="channel coupling (default AC)")
    g.add_argument("--bwlimit", default="auto",
                   help="OFF | 20M | 250M | auto (default auto)")
    g.add_argument("--probe", type=float, default=None,
                   help="probe attenuation factor")
    g.add_argument("--vdiv", type=float, default=None,
                   help="vertical sensitivity [V/div]; autoscale if omitted")
    g.add_argument("--no-autoscale", action="store_true",
                   help="do not run the vertical autoscale")
    g.add_argument("--max-mem", type=float, default=10e6,
                   help="largest memory depth to use (1e7)")
    g.add_argument("--mode", default="RAW", choices=["RAW", "NORM"],
                   help="RAW=deep memory, NORM=screen (1000 points)")
    g.add_argument("--fmt", default="WORD", choices=["WORD", "BYTE"],
                   help="data format (WORD is required for HRES)")
    g.add_argument("--points", type=int, default=None,
                   help="largest number of points to read")

    g = p.add_argument_group("analysis")
    g.add_argument("--f0", type=float, default=None,
                   help="fundamental frequency [Hz]; found automatically "
                        "if omitted")
    g.add_argument("--harmonics", type=int, default=20,
                   help="highest harmonic order to include (default 20)")
    g.add_argument("--window", default=DEFAULT_WINDOW,
                   choices=available_windows(),
                   help=f"FFT window (default {DEFAULT_WINDOW})")
    g.add_argument("--kaiser-beta", type=float, default=12.0,
                   help="beta for the kaiser window (default 12)")
    g.add_argument("--hp", type=float, default=None,
                   help="lower edge of the measurement band [Hz], e.g. 20")
    g.add_argument("--bw", type=float, default=None,
                   help="upper edge of the measurement band [Hz], e.g. 20000")
    g.add_argument("--exclude", action="append", default=[], metavar="F1:F2",
                   help="band to keep out of the noise figure; repeatable")
    g.add_argument("--no-sinefit", action="store_true",
                   help="skip the sine-fit method (faster)")
    g.add_argument("--sinefit-max", type=int, default=262144,
                   help="largest number of samples used by the sine fit")
    g.add_argument("--limit", type=float, default=None,
                   help="THD limit [%%]; exit code is 2 when it is exceeded")

    g = p.add_argument_group("output")
    g.add_argument("--out", metavar="PREFIX",
                   help="prefix for the report files (e.g. run/run1)")
    g.add_argument("--format", default="txt,csv,json,pdf,png,html",
                   help="formats to produce, comma separated ("
                        + ",".join(FORMATS) + ")")
    g.add_argument("--dark", action="store_true",
                   help="draw the charts on a dark theme")
    g.add_argument("--quiet", action="store_true",
                   help="do not print the report")
    g.add_argument("--json-stdout", action="store_true",
                   help="print JSON only (for use from scripts)")
    g.add_argument("--lang", metavar="CODE",
                   help="interface and report language (e.g. en, tr); "
                        "see --list-languages")
    g.add_argument("--list-languages", action="store_true",
                   help="list the available languages and exit")

    g = p.add_argument_group("continuous measurement")
    g.add_argument("--watch", type=float, default=None, metavar="SECONDS",
                   help="measure repeatedly at this interval")
    g.add_argument("--count", type=int, default=None,
                   help="with --watch, stop after this many measurements")
    g.add_argument("--trend", metavar="CSV",
                   help="append every measurement to this CSV "
                        "(default <out>_trend.csv)")

    g = p.add_argument_group("level sweep (built-in generator)")
    g.add_argument("--sweep-level", metavar="START:STOP:STEPS",
                   help="step the generator from START to STOP volts rms in "
                        "STEPS logarithmic steps and measure at each; the "
                        "automatic setup runs at every level")
    g.add_argument("--gen-freq", type=float, default=1000.0, metavar="HZ",
                   help="generator frequency for --sweep-level (default 1000)")
    g.add_argument("--gen-source", type=int, default=1, choices=[1, 2],
                   help="which generator drives the sweep (default 1)")
    g.add_argument("--sweep-settle", type=float, default=0.5,
                   metavar="SECONDS",
                   help="wait after each level change (default 0.5)")
    g.add_argument("--sweep-scale", default="fixed",
                   choices=["fixed", "follow"],
                   help="vertical scale: set once at the top level and kept "
                        "(fixed, default: harmonics from the ADC then do "
                        "not pass for the generator's) or set at every "
                        "level (follow)")

    g = p.add_argument_group("frequency response (built-in generator)")
    g.add_argument("--fresp", metavar="START:STOP:POINTS",
                   help="step the generator from START to STOP Hz in POINTS "
                        "logarithmic steps and measure the gain at each "
                        "(e.g. 20:20000:31); --ch reads the output, "
                        "--gen-source and --sweep-settle apply")
    g.add_argument("--fresp-level", type=float, default=0.1, metavar="VRMS",
                   help="generator level for --fresp (default 0.1)")
    g.add_argument("--fresp-in", type=int, default=0, choices=[0, 1, 2, 3, 4],
                   metavar="CH",
                   help="the channel reading the device's input "
                        "(recommended; 0 = none: the generator's level is "
                        "taken as the input and the phase is not measured)")
    g.add_argument("--fresp-atten", type=float, default=1.0, metavar="X",
                   help="ratio of a divider between the device's output and "
                        "the oscilloscope (10 for 9k + 1k); the gain is "
                        "multiplied back by it (default 1)")

    g = p.add_argument_group("analysis from a file")
    g.add_argument("--from-csv", metavar="FILE",
                   help="CSV holding time,volt or a single volt column")
    g.add_argument("--from-npy", metavar="FILE",
                   help="numpy .npy array of volts")
    g.add_argument("--fs", type=float, default=None,
                   help="sample rate [Hz] for --from-*")

    g = p.add_argument_group("appliance mode (Raspberry Pi and friends)")
    g.add_argument("--web", nargs="?", const=8080, type=int, metavar="PORT",
                   help="start the web interface for the local network "
                        "(default port 8080)")
    g.add_argument("--bind", default="0.0.0.0",
                   help="address the web interface listens on "
                        "(default 0.0.0.0; use 127.0.0.1 to keep it local)")
    g.add_argument("--connect", action="store_true",
                   help="with --web: connect to --scope straight away")
    g.add_argument("--profile", default="auto",
                   help="performance profile: auto (default), pi1, pi2, "
                        "pi3, pi4, desktop")
    g.add_argument("--no-restart", action="store_true",
                   help="with --web: hide the 'Restart' button "
                        "(recommended on networks without authentication)")
    g.add_argument("--state-file", metavar="JSON",
                   help="with --web: file the interface stores its settings "
                        "in (default /var/lib/rigol-thd/settings.json, "
                        "~/.config/rigol-thd/settings.json, or "
                        "%%APPDATA%%\\rigol-thd\\settings.json on Windows)")
    g.add_argument("--benchmark", nargs="?", const=1_000_000, type=int,
                   metavar="POINTS",
                   help="time the analysis on this machine "
                        "(no instrument needed)")

    p.add_argument("--gui", action="store_true",
                   help="start the desktop window")
    p.add_argument("--selftest", action="store_true",
                   help="verify the analyser against known signals")
    p.add_argument("--version", action="version",
                   version=f"rigol-thd {__version__}")
    return p


# --------------------------------------------------------------------------
def _parse_excludes(items: list[str]) -> list[tuple[float, float]]:
    try:
        return parse_excludes(items)
    except ValueError as exc:
        raise SystemExit(f"--exclude {exc}") from None


def _load_file(args) -> tuple[float, np.ndarray, dict]:
    from .waveio import WaveFileError, load_wave
    path = args.from_npy or args.from_csv
    try:
        return load_wave(path, args.fs)
    except WaveFileError as exc:
        raise SystemExit(str(exc)) from None


def _open_scope(args):
    if args.demo is not None:
        from .demo import DemoScope
        return DemoScope(args.demo or "demo", verbose=args.verbose)
    if args.scope:
        from .demo import DemoScope, parse_resource
        if parse_resource(args.scope):
            return DemoScope(args.scope, verbose=args.verbose)
    if args.sim:
        from .simulate import SimScope
        return SimScope(args.sim, timeout=args.timeout, verbose=args.verbose)
    from .scope import MSO5000
    return MSO5000(args.scope, timeout=args.timeout, verbose=args.verbose)


def _progress(done: int, total: int) -> None:
    pct = 100.0 * done / total
    sys.stderr.write("\r" + t("cli.reading", done=f"{done:,}",
                              total=f"{total:,}", percent=f"{pct:5.1f}"))
    sys.stderr.flush()
    if done >= total:
        sys.stderr.write("\n")


def _emit(r, v, meta, args, index: int | None = None) -> None:
    fmts = {f.strip().lower() for f in args.format.split(",") if f.strip()}
    if args.json_stdout:
        import json
        print(json.dumps({"measurement": r.to_dict(), "instrument": meta},
                         ensure_ascii=False, default=str))
        return
    if not args.quiet and "txt" in fmts:
        print(format_text(r, meta, limit=args.limit))

    if not args.out:
        return
    prefix = args.out
    if index is not None:
        prefix = f"{args.out}_{index:04d}"
    d = os.path.dirname(prefix)
    if d:
        os.makedirs(d, exist_ok=True)

    made = []
    png = None
    if "png" in fmts or "html" in fmts:
        try:
            from .plotting import plot_to_png
            png = plot_to_png(r, f"{prefix}.png", v, dark=args.dark,
                              title=f"THD - {meta.get('model','')} "
                                    f"CH{meta.get('channel','')}")
            if "png" in fmts:
                made.append(png)
        except Exception as exc:
            print(f"{t('cli.warn_prefix')} {t('cli.plot_failed', error=exc)}",
                  file=sys.stderr)
    if "txt" in fmts:
        with open(f"{prefix}.txt", "w", encoding="utf-8") as fh:
            fh.write(format_text(r, meta, limit=args.limit) + "\n")
        made.append(f"{prefix}.txt")
    if "csv" in fmts:
        made.append(write_csv(r, f"{prefix}.csv", meta))
    if "json" in fmts:
        made.append(write_json(r, f"{prefix}.json", meta))
    if "pdf" in fmts:
        try:
            made.append(write_pdf(r, f"{prefix}.pdf", meta, v, args.limit))
        except Exception as exc:
            print(f"{t('cli.warn_prefix')} {t('cli.pdf_failed', error=exc)}",
                  file=sys.stderr)
    if "html" in fmts:
        made.append(write_html(r, f"{prefix}.html", meta, png, args.limit))
    if "wave" in fmts and v is not None:
        dec = max(1, v.size // 200_000)
        made.append(write_waveform_csv(f"{prefix}_wave.csv", r.fs, v, dec))
    if "spectrum" in fmts:
        made.append(write_spectrum_csv(f"{prefix}_spectrum.csv", r,
                                       fmax=r.f0 * (args.harmonics + 3)))
    if made and not args.quiet:
        print("  " + t("cli.wrote",
                       files=", ".join(os.path.basename(m) for m in made)))


def _analyze_args(args) -> dict:
    return dict(
        f0=args.f0, max_harmonic=args.harmonics, window=args.window,
        kaiser_beta=args.kaiser_beta, hp=args.hp, bw=args.bw,
        exclude=_parse_excludes(args.exclude),
        sinefit=not args.no_sinefit, sinefit_max=args.sinefit_max,
    )


def _run_sweep(scope, args) -> int:
    """--sweep-level: step the generator, measure, print the verdicts."""
    import json
    from .sweep import (format_sweep_text, level_steps, parse_range,
                        run_level_sweep, summarize, write_sweep_csv)
    start, stop, steps = parse_range(args.sweep_level)
    levels = level_steps(start, stop, steps)
    talk = not (args.quiet or args.json_stdout)
    from .sweep import SWEEP_ANALYSIS
    analysis = dict(_analyze_args(args), f0=None, **SWEEP_ANALYSIS)

    fixed = args.sweep_scale == "fixed"
    if args.vdiv is not None:
        scope.configure_channel(args.ch, probe=args.probe, scale=args.vdiv)

    def setup(f0, autoscale):
        scope.auto_setup(
            args.ch, f0=f0, cycles=args.cycles, max_harmonic=args.harmonics,
            oversample=args.oversample, acq=ACQ_MAP[args.acq],
            averages=args.averages, coupling=args.coupling,
            bwlimit=args.bwlimit, max_mem=int(args.max_mem),
            autoscale=autoscale and args.vdiv is None)

    def fix_scale(f0):
        setup(f0, True)

    def measure(f0):
        setup(f0, not fixed)
        fs, v, meta = scope.read_waveform(
            args.ch, mode=args.mode, fmt=args.fmt,
            max_points=args.points or int(args.max_mem),
            retries=max(0, args.retries))
        return analyze(v, fs, meta=meta, **analysis), v, meta

    def on_step(i, n, pt, r, v, meta):
        if talk:
            print("  " + t("cli.sweep_step", i=i + 1, n=n,
                           level=f"{pt['set_vrms']:.4g}",
                           v1=f"{pt['v1_rms']:.4g}",
                           thd=f"{pt['thd_f_pct']:.4f}"))

    if talk:
        print(t("cli.sweep_start", n=len(levels), freq=f"{args.gen_freq:g}",
                src=args.gen_source))
    points = run_level_sweep(scope, levels, measure,
                             source=args.gen_source, freq=args.gen_freq,
                             settle=args.sweep_settle, on_step=on_step,
                             fix_scale=fix_scale if fixed else None)
    summary = summarize(points)
    if args.json_stdout:
        print(json.dumps({"scale": args.sweep_scale, "points": points,
                          "summary": summary},
                         ensure_ascii=False))
    elif not args.quiet:
        print("\n" + format_sweep_text(points, summary, args.sweep_scale))
    if args.out and points:
        d = os.path.dirname(args.out)
        if d:
            os.makedirs(d, exist_ok=True)
        made = [write_sweep_csv(f"{args.out}_sweep.csv", points)]
        with open(f"{args.out}_sweep.json", "w", encoding="utf-8") as fh:
            json.dump({"freq": args.gen_freq, "source": args.gen_source,
                       "scale": args.sweep_scale, "points": points,
                       "summary": summary}, fh, indent=1)
        made.append(f"{args.out}_sweep.json")
        if talk:
            print("  " + t("cli.wrote", files=", ".join(
                os.path.basename(m) for m in made)))
    return 0 if len(points) == len(levels) else 1


def _run_fresp(scope, args) -> int:
    """--fresp: step the generator's frequency, print the response."""
    import json
    from . import freqresp as fr
    start, stop, n = fr.parse_range(args.fresp)
    freqs = fr.freq_steps(start, stop, n)
    level = fr.check_level(args.fresp_level)
    out, inp = args.ch, args.fresp_in or None
    if inp == out:
        raise fr.FreqRespError(t("err.fr_same_ch"))
    if not (args.fresp_atten >= 1.0):
        raise fr.FreqRespError(t("err.fr_atten"))
    talk = not (args.quiet or args.json_stdout)
    extra = (inp,) if inp else ()
    if args.probe is not None:
        for c in (out, *extra):
            scope.configure_channel(c, probe=args.probe)

    def measure(f):
        scope.auto_setup(
            out, f0=f, cycles=fr.CYCLES, max_harmonic=fr.HARMONICS,
            oversample=args.oversample, acq=ACQ_MAP[args.acq],
            averages=args.averages, coupling=args.coupling,
            bwlimit=args.bwlimit, max_mem=int(args.max_mem), extra=extra)
        read = dict(mode=args.mode, fmt=args.fmt,
                    max_points=args.points or int(args.max_mem),
                    retries=max(0, args.retries))
        o = scope.read_waveform(out, **read)
        r = scope.read_waveform(inp, **read) if inp else None
        row, res = fr.point_from(o, r, f, level=level,
                                 atten=args.fresp_atten)
        return row, res, o[1], o[2]

    def on_step(i, n, row, r, v, meta):
        if talk:
            ph = row.get("phase_deg")
            print("  " + t("cli.fr_step", i=i + 1, n=n,
                           f=fr.fmt_hz(row["freq_hz"]),
                           db=f"{row['gain_db']:+.2f}",
                           phase=(f", {ph:+.1f}°" if ph is not None
                                  else "")) + ("  !" if row["clipped"]
                                               else ""))

    if talk:
        print(t("cli.fr_start", n=len(freqs), level=f"{level:g}",
                src=args.gen_source, out=out,
                inp=f"CH{inp}" if inp else t("cli.fr_no_input")))
    rows = fr.run_freq_sweep(scope, freqs, measure, source=args.gen_source,
                             level=level, settle=args.sweep_settle,
                             on_step=on_step)
    summary = fr.summarize(rows)
    doc = {"level_vrms": level, "source": args.gen_source, "output": out,
           "input": inp, "atten": args.fresp_atten, "points": rows,
           "summary": summary, "summary_text": fr.summary_lines(summary)}
    if args.json_stdout:
        print(json.dumps(doc, ensure_ascii=False))
    elif not args.quiet:
        print("\n" + fr.format_text(rows, summary, bool(inp)))
    if args.out and rows:
        d = os.path.dirname(args.out)
        if d:
            os.makedirs(d, exist_ok=True)
        made = [fr.write_csv(f"{args.out}_fresp.csv", rows)]
        with open(f"{args.out}_fresp.json", "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=1, ensure_ascii=False)
        made.append(f"{args.out}_fresp.json")
        try:
            from .plotting import plot_fresp
            made.append(plot_fresp(rows, summary, f"{args.out}_fresp.png",
                                   dark=args.dark))
        except Exception as exc:
            print(f"{t('cli.warn_prefix')} {t('cli.plot_failed', error=exc)}",
                  file=sys.stderr)
        if talk:
            print("  " + t("cli.wrote", files=", ".join(
                os.path.basename(m) for m in made)))
    return 0 if len(rows) == len(freqs) else 1


# --------------------------------------------------------------------------
def selftest() -> int:
    """Check the analyser against signals whose THD is known exactly."""
    from .simulate import SimScope, expected_thd
    print(t("cli.selftest_title") + "\n" + "=" * 58)
    cases = [
        ("cli.case.single_h3", "sim:f0=1000,h3=-60,noise=1e-9,bits=0", 0.05),
        ("cli.case.mixed",
         "sim:f0=1000,h2=-60,h3=-54,h5=-70,noise=1e-9,bits=0", 0.05),
        ("cli.case.large", "sim:f0=1000,h2=-20,h3=-26,noise=1e-9,bits=0", 0.02),
        ("cli.case.off_bin", "sim:f0=997.3,h3=-55,noise=1e-9,bits=0", 0.05),
        ("cli.case.eight_bit",
         "sim:f0=1000,h2=-50,h3=-46,noise=2e-5,bits=8,hres=4", 0.12),
    ]
    fails = 0
    for key, spec, tol in cases:
        sc = SimScope(spec)
        sc.auto_setup(1, cycles=200, max_harmonic=20)
        fs, v, meta = sc.read_waveform(1)
        r = analyze(v, fs, max_harmonic=20, meta=meta)
        exp = expected_thd(spec)
        e_fft = abs(r.thd_f_pct - exp) / exp
        e_fit = (abs(r.fit["thd_f_pct"] - exp) / exp) if r.fit else float("nan")
        ok = (e_fft <= tol) and (not r.fit or e_fit <= tol)
        fails += 0 if ok else 1
        msg = (f"{_mark(ok)}  {t(key):22s} "
               + t("cli.selftest_expected", expected=f"{exp:8.5f}",
                   measured=f"{r.thd_f_pct:8.5f}",
                   deviation=f"{e_fft * 100:5.2f}"))
        if r.fit:
            msg += "   " + t("cli.selftest_fit",
                             value=f"{r.fit['thd_f_pct']:8.5f}",
                             deviation=f"{e_fit * 100:5.2f}")
        print(msg)

    # frequency accuracy
    sc = SimScope("sim:f0=1234.567,h3=-60,noise=1e-9,bits=0")
    sc.auto_setup(1, cycles=200, max_harmonic=20)
    fs, v, meta = sc.read_waveform(1)
    r = analyze(v, fs, max_harmonic=10, meta=meta)
    ferr = abs(r.f0 - 1234.567) / 1234.567
    ok = ferr < 1e-6
    fails += 0 if ok else 1
    print(f"{_mark(ok)}  {t('cli.selftest_f0'):22s} "
          + t("cli.selftest_f0_line", expected="1234.567000",
              measured=f"{r.f0:.6f}", error=f"{ferr:.2e}"))

    # --- the data sets shipped with the package -----------------------
    # Their expected values were produced independently of the FFT path,
    # by integrating the Fourier series over a single cycle.
    try:
        from .demo import list_demos, load_demo
        rows = list_demos()
    except Exception as exc:
        print(f"{_mark(False)}  "
              + t("cli.selftest_demo_failed", error=exc))
        rows, fails = [], fails + 1
    for d in rows:
        label = f"demo: {d['name']}"
        try:
            fs, v, meta = load_demo(d["name"])
            r = analyze(v, fs, max_harmonic=20, sinefit=False, meta=meta)
        except Exception as exc:
            print(f"{_mark(False)}  {label:22s} "
                  + t("cli.selftest_demo_unreadable", error=exc))
            fails += 1
            continue
        exp = (d.get("expected_thd_pct_by_harmonics") or {}).get("20")
        tol = float(d.get("tolerance_pct") or 5.0)
        if exp is None:
            print(f"{_mark(True)}  {label:22s} "
                  + t("cli.selftest_demo_no_expected",
                      value=f"{r.thd_f_pct:8.5f}"))
            continue
        exp = float(exp)
        dev = 100.0 * abs(r.thd_f_pct - exp) / exp if exp else float("inf")
        ok = dev <= tol
        fails += 0 if ok else 1
        print(f"{_mark(ok)}  {label:22s} "
              + t("cli.selftest_demo_line", expected=f"{exp:8.5f}",
                  measured=f"{r.thd_f_pct:8.5f}", deviation=f"{dev:5.2f}",
                  limit=f"{tol:.0f}"))

    print("=" * 58)
    print(t("cli.selftest_pass") if not fails
          else t("cli.selftest_fail", n=fails))
    return 0 if not fails else 1


def _mark(ok: bool) -> str:
    """Fixed-width pass/fail marker, so the columns still line up."""
    return f"{t('cli.ok'):4.4s}" if ok else f"{t('cli.failed'):4.4s}"


# --------------------------------------------------------------------------
def _print_demos() -> int:
    """Print the bundled data sets as a readable table."""
    from .demo import DEFAULT_DEMO, list_demos
    rows = list_demos()
    if not rows:
        print(t("cli.demo_none"), file=sys.stderr)
        return 1
    print(t("cli.demo_header") + "\n")
    for d in rows:
        mark = f"  ({t('cli.default')})" if d["default"] else ""
        print(f"  {d['name']}{mark}")
        print(f"      {d['title']}")
        print("      " + t("cli.demo_stats", points=f"{d['points']:,}",
                           rate=eng(d["sample_rate"], "Sa/s"),
                           format=d["format"], acq=d["acq_type"],
                           f0=eng(d["f0"], "Hz")))
        if d["expected_thd_pct"] is not None:
            print("      " + t("cli.demo_expected",
                               value=f"{d['expected_thd_pct']:.5f}"))
        for line in _wrap(d["description"], 68):
            print(f"      {line}")
        print()
    print(t("cli.demo_usage", name=rows[0]["name"]))
    print(t("cli.demo_usage_default", name=DEFAULT_DEMO))
    return 0


def _print_languages() -> int:
    """Print the languages that can be selected and where they come from."""
    from .i18n import available, coverage, current, user_dir
    now = current()
    print(t("cli.lang_header") + "\n")
    for entry in available():
        mark = f"  ({t('cli.current')})" if entry["code"] == now else ""
        origin = t("cli.lang_builtin") if entry["builtin"] \
            else t("cli.lang_user")
        print(f"  {entry['code']:6s} {entry['name']}{mark}")
        print(f"         {entry['english_name']}, {origin}")
        try:
            cov = coverage(entry["code"])
            if cov["total"] and cov["translated"] < cov["total"]:
                print("         " + t("cli.lang_coverage",
                                      done=cov["translated"],
                                      total=cov["total"]))
        except Exception:
            pass
    print()
    print(t("cli.lang_dirs", path=user_dir()))
    return 0


def _wrap(text: str, width: int) -> list[str]:
    out, line = [], ""
    for word in (text or "").split():
        if line and len(line) + 1 + len(word) > width:
            out.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    if line:
        out.append(line)
    return out


def _fail(exc) -> None:
    print(t("cli.error", error=exc), file=sys.stderr)


# --------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    # On Windows a redirected stream falls back to the legacy code page, and
    # the report's box-drawing lines and "+/-" would raise UnicodeEncodeError.
    fix_console()
    parser = build_parser()
    args = parser.parse_args(argv)

    # The language has to be settled before anything can be printed.  In
    # web mode the stored preference is applied later, once the settings
    # file is open.
    from .i18n import set_language
    set_language(args.lang or os.environ.get("RIGOL_THD_LANG") or "")

    # Unless the user said otherwise, the profile trims the record length
    # and the sine-fit size to suit the hardware (it matters on old Pis).
    if args.profile and args.profile != "desktop":
        from .tuning import get_profile
        prof = get_profile(args.profile)
        given = set(argv if argv is not None else sys.argv[1:])

        def _not_given(*flags):
            return not any(f in given for f in flags)

        if _not_given("--max-mem"):
            args.max_mem = min(args.max_mem, prof["max_mem"])
        if _not_given("--sinefit-max"):
            args.sinefit_max = min(args.sinefit_max, prof["sinefit_max"])
        if _not_given("--no-sinefit") and not prof["sinefit"]:
            args.no_sinefit = True
        args._profile = prof

    if args.list_languages:
        return _print_languages()
    if args.list_demos:
        return _print_demos()
    if args.benchmark:
        from .tuning import benchmark
        b = benchmark(int(args.benchmark), args.harmonics)
        print(f"{t('cli.bench_hardware'):8s}: {b['hardware']}")
        print(f"{t('cli.bench_profile'):8s}: "
              + t("cli.bench_profile_value", name=b["profile"],
                  points=f"{b['recommended_max_mem']:,}"))
        print(f"{t('cli.bench_scale'):8s}: "
              + t("cli.bench_scale_value", points=f"{b['points']:,}",
                  harmonics=b["harmonics"]))
        print(f"  {t('cli.bench_fft'):26s}{b['fft_s']:7.2f} s")
        print(f"  {t('cli.bench_analyze'):26s}{b['analyze_s']:7.2f} s")
        print(f"  {t('cli.bench_analyze_fit'):26s}"
              f"{b['analyze_with_fit_s']:7.2f} s"
              f"   ({b['sinefit_max']:,} " + t("cli.bench_samples") + ")")
        return 0
    if args.web:
        from .webapp import run_web
        return run_web(int(args.web), args.bind, profile=args.profile,
                       resource=(args.scope or args.sim
                                 or (("demo:" + args.demo) if args.demo
                                     else ("demo" if args.demo == "" else ""))
                                 or ""),
                       connect=args.connect, state_file=args.state_file,
                       allow_restart=not args.no_restart,
                       language=args.lang,
                       trend=args.trend or (f"{args.out}_trend.csv"
                                            if args.out else None))
    if args.selftest:
        return selftest()
    if args.gui:
        try:
            from .gui import run_gui
            return run_gui(args)
        except RuntimeError as exc:
            _fail(exc)
            return 1

    # --- analysis from a file ----------------------------------------
    if args.from_csv or args.from_npy:
        fs, v, meta = _load_file(args)
        r = analyze(v, fs, meta=meta, **_analyze_args(args))
        _emit(r, v, meta, args)
        if args.limit is not None and r.thd_f_pct > args.limit:
            return 2
        return 0

    if not (args.scope or args.sim or args.demo is not None):
        build_parser().print_help()
        print("\n" + t("cli.need_source"), file=sys.stderr)
        return 1

    # --- measurement from an instrument ------------------------------
    try:
        scope = _open_scope(args)
    except Exception as exc:
        _fail(exc)
        return 1

    rc = 0
    try:
        if not args.quiet and not args.json_stdout:
            print(t("cli.connected", idn=scope.idn))
        if args.sweep_level:
            return _run_sweep(scope, args)
        if args.fresp:
            return _run_fresp(scope, args)

        def _setup():
            if args.probe is not None or args.vdiv is not None:
                scope.configure_channel(args.ch, probe=args.probe,
                                        scale=args.vdiv)
            if args.auto:
                return scope.auto_setup(
                    args.ch, f0=args.f0, cycles=args.cycles,
                    max_harmonic=args.harmonics, oversample=args.oversample,
                    acq=ACQ_MAP[args.acq],
                    averages=args.averages, coupling=args.coupling,
                    bwlimit=args.bwlimit, max_mem=int(args.max_mem),
                    autoscale=not (args.no_autoscale or args.vdiv is not None),
                )
            scope.configure_channel(args.ch, coupling=args.coupling,
                                    bwlimit=None if args.bwlimit == "auto"
                                    else args.bwlimit)
            scope.configure_acquire(ACQ_MAP[args.acq], averages=args.averages)
            return None

        if args.auto and not args.quiet and not args.json_stdout:
            print(t("cli.auto_setup"))
        info = _setup()
        if info and not args.quiet and not args.json_stdout:
            print("  " + t("cli.setup_summary",
                           f0=eng(info["f0_measured"], "Hz"),
                           rate=eng(info["sample_rate"], "Sa/s"),
                           points=f"{int(info['mem_depth']):,}",
                           cycles=f"{info['cycles']:.0f}",
                           vdiv=eng(info["scale_v_div"], "V"),
                           acq=info["acq_type"]))

        interval = args.watch
        n_done = 0
        trend_path = args.trend or (f"{args.out}_trend.csv"
                                    if args.out and interval else None)

        fails = 0        # consecutive failed measurements
        n_try = 0        # measurements attempted, failures included

        def _retry_note(att, lim, got, tot, msg):
            if not (args.quiet or args.json_stdout):
                print("\r  " + t("cli.recovery", attempt=att, limit=lim,
                                 got=f"{got:,}", total=f"{tot:,}",
                                 message=msg[:60]), file=sys.stderr)

        while True:
            try:
                if interval and args.acq == "AVER" and args.averages:
                    scope.average_settle(args.averages)
                elif interval:
                    scope.run()
                    time.sleep(min(1.0, interval * 0.3))
                    scope.stop()

                # the profile cap applies even without --auto (old Pis)
                cap = args.points or int(args.max_mem)
                fs, v, meta = scope.read_waveform(
                    args.ch, mode=args.mode, fmt=args.fmt, max_points=cap,
                    retries=max(0, args.retries), on_retry=_retry_note,
                    progress=None if (args.quiet or args.json_stdout)
                    else _progress)
                r = analyze(v, fs, meta=meta, **_analyze_args(args))
            except ScopeError as exc:
                n_try += 1
                if not interval:
                    raise
                fails += 1
                print(t("cli.measure_failed", n=n_try, error=exc),
                      file=sys.stderr)
                if args.max_fail and fails >= args.max_fail:
                    print(t("cli.gave_up", n=fails), file=sys.stderr)
                    return 1
                # try to bring the link back, then carry on with backoff
                relinked = scope.alive
                if not relinked:
                    try:
                        scope.reconnect(notify=lambda m: print(f"  {m}",
                                                               file=sys.stderr))
                        relinked = True
                    except ScopeError as exc2:
                        print("  " + t("cli.relink_failed", error=exc2),
                              file=sys.stderr)
                if relinked:
                    # The instrument may have come back from a power cut:
                    # re-apply memory depth, HRES and the vertical scale.
                    try:
                        _setup()
                        print("  " + t("cli.resetup_done"), file=sys.stderr)
                    except ScopeError as exc3:
                        relinked = False
                        print("  " + t("cli.resetup_failed", error=exc3),
                              file=sys.stderr)
                back = (interval if relinked
                        else min(interval * (2 ** min(fails - 1, 4)), 60.0))
                try:
                    time.sleep(max(interval, back))
                except KeyboardInterrupt:
                    break
                continue

            fails = 0
            n_try += 1
            _emit(r, v, meta, args, index=(n_done if interval else None))
            if trend_path:
                append_trend(trend_path, r)
            if args.limit is not None and r.thd_f_pct > args.limit:
                rc = 2
            n_done += 1
            if not interval:
                break
            if args.count and n_done >= args.count:
                break
            try:
                time.sleep(max(0.0, interval))
            except KeyboardInterrupt:
                break
    except KeyboardInterrupt:
        print("\n" + t("cli.interrupted"), file=sys.stderr)
    except Exception as exc:
        _fail(exc)
        if args.verbose:
            import traceback
            traceback.print_exc()
        return 1
    finally:
        try:
            scope.close()
        except Exception:
            pass
    return rc
