"""Frequency response: step the generator's frequency, measure the gain.

The generator drives the device (an amplifier); one channel reads its
output, and -- recommended -- a second one its input, both from the same
capture.  At every frequency a sine of that frequency is fitted to each
channel; the ratio of the two is the gain, the difference of their phases
the phase shift.

With an input channel the oscilloscope's own errors cancel: its AC
coupling at the low end, its bandwidth at the top, and the generator's
level (which is only as good as its calibration and its load) are the same
on both channels.  Without one the input is taken as the level the
generator was set to, and the phase is not known.

An output attenuator (a divider to bring a power amplifier's output into
the oscilloscope's range) is given as its ratio and multiplied back in.

The instrument side is the same driver the level sweep uses (``gen_*``,
``auto_setup``, ``read_waveform``); the measurement itself is a callback,
so the web server and the command line run the same loop.
"""
from __future__ import annotations

import csv
import math
import time
from typing import Callable

import numpy as np

from .i18n import t
from .sweep import SQRT8, SweepError, has_generator

#: Bounds for a requested frequency [Hz].  The generator's own top is
#: model-dependent (25 MHz on an MSO5000 with the AWG option); it refuses.
FREQ_MIN = 1.0
FREQ_MAX = 25e6
MAX_POINTS = 200

#: Level bounds [Vrms], as for the level sweep.
LEVEL_MIN = 1e-3
LEVEL_MAX = 10.0

#: Whole cycles in a record, and the harmonic the sample rate is chosen
#: for.  A gain needs only the fundamental; a few harmonics keep the
#: point's THD (a by-product) meaningful.  20 cycles at 20 Hz is a second.
CYCLES = 20
HARMONICS = 5

#: The analysis each point runs (for the frequency, the THD and the
#: clipping check); no band limits, the fundamental moves across the band.
ANALYSIS = {"sinefit": False, "keep_spectrum": False, "hp": None, "bw": None,
            "max_harmonic": HARMONICS}

#: A record whose frequency is this far off the generator's was taken
#: before the generator moved: it is read again.
STALE_TOLERANCE = 0.02

#: -3 dB: the band edges the summary reports.
CORNER_DB = -3.0

#: The gain the others are referred to is read at the point nearest this.
REF_FREQ = 1000.0


class FreqRespError(SweepError):
    pass


# --------------------------------------------------------------------------
def freq_steps(start: float, stop: float, points: int,
               spacing: str = "log") -> list[float]:
    """The frequencies [Hz] of a sweep, ``points`` of them."""
    try:
        start, stop, points = float(start), float(stop), int(points)
    except (TypeError, ValueError):
        raise FreqRespError(t("err.fr_range")) from None
    if not (math.isfinite(start) and math.isfinite(stop)):
        raise FreqRespError(t("err.fr_range"))
    lo, hi = min(start, stop), max(start, stop)
    if lo < FREQ_MIN or hi > FREQ_MAX or lo == hi:
        raise FreqRespError(t("err.fr_bounds", lo=f"{FREQ_MIN:g}",
                              hi=f"{FREQ_MAX:g}"))
    if not 2 <= points <= MAX_POINTS:
        raise FreqRespError(t("err.fr_points", n=MAX_POINTS))
    if spacing == "lin":
        out = [lo + (hi - lo) * i / (points - 1) for i in range(points)]
    else:
        a, b = math.log(lo), math.log(hi)
        out = [math.exp(a + (b - a) * i / (points - 1))
               for i in range(points)]
    return [float(f"{x:.4g}") for x in out]


def parse_range(spec: str) -> tuple[float, float, int]:
    """``"20:20000:31"`` -> (20.0, 20000.0, 31); the command line's --fresp."""
    parts = [p.strip() for p in str(spec).split(":")]
    if len(parts) != 3:
        raise FreqRespError(t("err.fr_spec", spec=spec))
    try:
        return float(parts[0]), float(parts[1]), int(parts[2])
    except ValueError:
        raise FreqRespError(t("err.fr_spec", spec=spec)) from None


def check_level(level: float) -> float:
    try:
        level = float(level)
    except (TypeError, ValueError):
        level = float("nan")
    if not (math.isfinite(level) and LEVEL_MIN <= level <= LEVEL_MAX):
        raise FreqRespError(t("err.sweep_level_bounds", lo=f"{LEVEL_MIN:g}",
                              hi=f"{LEVEL_MAX:g}"))
    return level


# --------------------------------------------------------------------------
def tone(v: np.ndarray, fs: float, freq: float) -> complex:
    """The phasor (peak volts, phase of a sine) of ``freq`` in ``v``.

    A least-squares fit of cos, sin and DC at a known frequency: exact for
    any number of cycles, and harmonics and noise average out over the
    record.  Both channels of a capture start at the same instant, so the
    ratio of their phasors is the transfer between them.
    """
    v = np.asarray(v, dtype=np.float64)
    n = v.size
    w = 2.0 * math.pi * freq / fs
    k = np.arange(n, dtype=np.float64)
    c, s = np.cos(w * k), np.sin(w * k)
    m = np.column_stack((c, s, np.ones(n)))
    (a, b, _dc), *_ = np.linalg.lstsq(m, v, rcond=None)
    # a*cos + b*sin = A*sin(wt + phi) with A*sin(phi) = a, A*cos(phi) = b
    return complex(b, a)


def point_from(out, ref, freq: float, *, level: float, atten: float = 1.0,
               analyze=None) -> tuple[dict, object]:
    """One row of the response from a capture.

    ``out`` and ``ref`` are ``(fs, volts, meta)``; ``ref`` may be None.
    Returns the row and the output channel's analysis result.
    """
    if analyze is None:
        from .analysis import analyze
    fs, v, meta = out
    r = analyze(v, fs, f0=freq, meta=meta, **ANALYSIS)
    f = float(r.f0) if (math.isfinite(r.f0) and r.f0 > 0
                        and abs(r.f0 / freq - 1) < STALE_TOLERANCE) else freq
    po = tone(v, fs, f) * atten
    clipped = bool(getattr(r, "clipped", False))
    warnings = list(r.warnings)
    phase = None
    if ref is not None:
        rfs, rv, rmeta = ref
        rr = analyze(rv, rfs, f0=f, meta=rmeta, **dict(ANALYSIS,
                                                       max_harmonic=2))
        clipped = clipped or bool(getattr(rr, "clipped", False))
        pi = tone(rv, rfs, f)
        vin = abs(pi) / math.sqrt(2.0)
        if abs(pi) > 0 and abs(po) > 0:
            phase = math.degrees(np.angle(po / pi))
            if phase <= -180.0:
                phase += 360.0
    else:
        vin = float(level)
    vout = abs(po) / math.sqrt(2.0)
    gain = vout / vin if vin > 0 else float("nan")
    gain_db = 20.0 * math.log10(gain) if gain > 0 else float("nan")
    vdiv = meta.get("ch_scale_v_div") if isinstance(meta, dict) else None
    row = {
        "freq_hz": float(freq),
        "f_meas_hz": float(r.f0) if math.isfinite(r.f0) else None,
        "vin_rms": float(vin),
        "vout_rms": float(vout),
        "gain": float(gain),
        "gain_db": float(gain_db),
        "phase_deg": None if phase is None else float(phase),
        "thd_f_pct": float(r.thd_f * 100.0),
        "clipped": clipped,
        "vdiv": float(vdiv) if isinstance(vdiv, (int, float)) else None,
        "warnings": warnings,
    }
    return row, r


def _stale(row: dict) -> bool:
    f = row.get("f_meas_hz")
    return not (f and abs(f / row["freq_hz"] - 1) < STALE_TOLERANCE)


def run_freq_sweep(sc, freqs: list[float],
                   measure: Callable[[float], tuple],
                   *, source: int = 1, level: float = 0.1,
                   settle: float = 0.3,
                   should_stop: Callable[[], bool] = lambda: False,
                   on_step: Callable | None = None,
                   restore: bool = True) -> list[dict]:
    """Step the generator through ``freqs`` at ``level`` Vrms.

    ``measure(freq)`` sets the instrument up for that frequency, reads it
    and returns ``(row, result, volts, meta)`` (see point_from);
    ``on_step(i, n, row, result, volts, meta)`` follows every point.  The
    generator is put back the way it was unless ``restore`` is false, also
    when the sweep fails half-way.
    """
    if not has_generator(sc):
        raise FreqRespError(t("err.sweep_no_generator"))
    level = check_level(level)
    saved = sc.gen_state(source)
    rows: list[dict] = []

    def wait() -> bool:
        end = time.time() + max(0.0, settle)
        while time.time() < end and not should_stop():
            time.sleep(0.05)
        return not should_stop()

    try:
        for i, f in enumerate(freqs):
            if should_stop():
                break
            sc.gen_setup(source, freq=f, vpp=level * SQRT8)
            if not wait():
                break
            row, r, v, meta = measure(f)
            # the record is from before the generator moved: once more
            if _stale(row) and wait():
                row, r, v, meta = measure(f)
            row["i"] = i
            rows.append(row)
            if on_step:
                on_step(i, len(freqs), row, r, v, meta)
    finally:
        if restore:
            try:
                sc.gen_restore(source, saved)
            except Exception:
                pass
    return rows


# --------------------------------------------------------------------------
def _crossing(a: dict, b: dict, ref_db: float) -> float:
    """The frequency between rows a and b where the gain crosses
    ref_db + CORNER_DB, interpolated on a log frequency axis."""
    ya, yb = a["gain_db"] - ref_db - CORNER_DB, b["gain_db"] - ref_db - CORNER_DB
    la, lb = math.log10(a["freq_hz"]), math.log10(b["freq_hz"])
    if ya == yb:
        return b["freq_hz"]
    return 10 ** (la + (lb - la) * ya / (ya - yb))


def summarize(rows: list[dict], ref_freq: float = REF_FREQ) -> dict:
    """The reference gain, the -3 dB corners and the flatness.

    Clipped points are left out: a clipped output reads low and would
    pass for a roll-off.
    """
    ok = sorted((r for r in rows if not r.get("clipped")
                 and math.isfinite(r.get("gain_db", float("nan")))),
                key=lambda r: r["freq_hz"])
    out = {"ref_freq_hz": None, "ref_gain_db": None, "ref_gain": None,
           "f_low_hz": None, "f_high_hz": None, "low_reached": False,
           "high_reached": False, "dev_min_db": None, "dev_max_db": None,
           "start_hz": None, "stop_hz": None, "n": len(ok),
           "excluded": len(rows) - len(ok)}
    if not ok:
        return out
    j = min(range(len(ok)), key=lambda i: abs(math.log10(
        ok[i]["freq_hz"] / ref_freq)))
    ref = ok[j]["gain_db"]
    out.update(ref_freq_hz=ok[j]["freq_hz"], ref_gain_db=ref,
               ref_gain=ok[j]["gain"], start_hz=ok[0]["freq_hz"],
               stop_hz=ok[-1]["freq_hz"])
    rel = [r["gain_db"] - ref for r in ok]
    out["dev_min_db"], out["dev_max_db"] = min(rel), max(rel)
    for i in range(j, 0, -1):                  # down from the reference
        if rel[i - 1] <= CORNER_DB:
            out["f_low_hz"] = _crossing(ok[i], ok[i - 1], ref)
            out["low_reached"] = True
            break
    for i in range(j, len(ok) - 1):            # up from the reference
        if rel[i + 1] <= CORNER_DB:
            out["f_high_hz"] = _crossing(ok[i], ok[i + 1], ref)
            out["high_reached"] = True
            break
    return out


def fmt_hz(f: float | None) -> str:
    if f is None or not math.isfinite(f):
        return "-"
    if f >= 1e6:
        return f"{f / 1e6:.4g} MHz"
    if f >= 1e3:
        return f"{f / 1e3:.4g} kHz"
    return f"{f:.4g} Hz"


def summary_lines(s: dict) -> list[str]:
    """The summary in words, for the terminal, the page and the files."""
    if s.get("ref_gain_db") is None:
        return [t("fr.no_points")]
    out = [t("fr.ref_gain", f=fmt_hz(s["ref_freq_hz"]),
             db=f"{s['ref_gain_db']:+.2f}", x=f"{s['ref_gain']:.4g}")]
    lo = (fmt_hz(s["f_low_hz"]) if s["low_reached"]
          else t("fr.below", f=fmt_hz(s["start_hz"])))
    hi = (fmt_hz(s["f_high_hz"]) if s["high_reached"]
          else t("fr.above", f=fmt_hz(s["stop_hz"])))
    out.append(t("fr.corners", lo=lo, hi=hi))
    out.append(t("fr.flatness", a=fmt_hz(s["start_hz"]),
                 b=fmt_hz(s["stop_hz"]), up=f"{s['dev_max_db']:+.2f}",
                 down=f"{s['dev_min_db']:+.2f}"))
    if s.get("excluded"):
        out.append(t("fr.excluded", n=s["excluded"]))
    return out


# --------------------------------------------------------------------------
CSV_HEAD = ["freq_hz", "f_meas_hz", "vin_rms", "vout_rms", "gain", "gain_db",
            "phase_deg", "thd_f_pct", "vdiv", "clipped"]


def write_csv(path: str, rows: list[dict]) -> str:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(CSV_HEAD)
        for r in rows:
            w.writerow([int(r[c]) if isinstance(r.get(c), bool)
                        else (f"{r[c]:.6g}" if isinstance(r.get(c), float)
                              else ("" if r.get(c) is None else r[c]))
                        for c in CSV_HEAD])
    return path


def format_text(rows: list[dict], summary: dict, has_ref: bool) -> str:
    """The table and the summary, for the terminal."""
    lines = [t("fr.title"), "=" * 72, "  " + t("fr.table_head"), ""]
    for r in rows:
        ph = (f"{r['phase_deg']:8.1f}" if r.get("phase_deg") is not None
              else f"{'-':>8s}")
        lines.append(f"{'!' if r.get('clipped') else ' ':>2s}"
                     f"{fmt_hz(r['freq_hz']):>11s} {r['vin_rms']:10.4g} "
                     f"{r['vout_rms']:10.4g} {r['gain_db']:9.2f} {ph} "
                     f"{r['thd_f_pct']:9.4f}")
    lines.append("")
    if not has_ref:
        lines.append("  " + t("fr.no_ref_note"))
    if any(r.get("clipped") for r in rows):
        lines.append("  " + t("fr.clip_note"))
    lines += ["  " + x for x in summary_lines(summary)]
    return "\n".join(lines)
