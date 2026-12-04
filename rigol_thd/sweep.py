"""Level sweep: step the oscilloscope's own generator, measure at each level.

What a sweep answers is *where a harmonic comes from*.  Plotting each
harmonic's absolute level against the fundamental on log-log axes, the
slope says it:

  slope ~ 0   the harmonic stays put while the signal grows: it belongs to
              the measurement (quantisation floor, crosstalk, the ADC)
  slope ~ 1   it grows with the signal, its dBc stays constant: it comes
              in with the signal (the generator, the source)
  slope > 1   it grows faster than the signal: a non-linearity that
              worsens with level (an order-k term goes roughly as k),
              or the approach of clipping
  in between  more than one cause

Points where a harmonic is lost in the noise are left out of the fit: the
floor is level-independent, so they would pull the slope towards zero and
make a real harmonic look like a measurement artefact.

The instrument side is a driver that offers ``gen_state``, ``gen_setup``,
``gen_amplitude``, ``gen_restore`` (scope.MSO5000, simulate.SimScope); the
measurement itself is a callback, so the web server and the command line
run the same loop with their own set-up and error handling.
"""
from __future__ import annotations

import csv
import math
import time
from typing import Callable

from .i18n import t

SQRT8 = 2.0 * math.sqrt(2.0)          # Vrms of a sine -> Vpp

#: Sane bounds for a requested level [Vrms]; the generator's own range is
#: narrower and model-dependent, and the instrument is what refuses.
LEVEL_MIN = 1e-3
LEVEL_MAX = 10.0
MAX_STEPS = 50

#: A harmonic counts as measured when it stands this far above the noise
#: of one bin [dB].  The harmonic's own reading sums the window's main
#: lobe, so pure noise already reads about 7 dB above a single bin.
FLOOR_MARGIN_DB = 15.0

#: Harmonic orders the summary classifies.
CLASSIFY_ORDERS = (2, 3, 4, 5)


class SweepError(ValueError):
    pass


# --------------------------------------------------------------------------
def level_steps(start: float, stop: float, steps: int,
                spacing: str = "log") -> list[float]:
    """The levels [Vrms] of a sweep, ``steps`` of them from start to stop."""
    try:
        start, stop, steps = float(start), float(stop), int(steps)
    except (TypeError, ValueError):
        raise SweepError(t("err.sweep_range")) from None
    if not (math.isfinite(start) and math.isfinite(stop)):
        raise SweepError(t("err.sweep_range"))
    lo, hi = min(start, stop), max(start, stop)
    if lo < LEVEL_MIN or hi > LEVEL_MAX:
        raise SweepError(t("err.sweep_level_bounds", lo=f"{LEVEL_MIN:g}",
                           hi=f"{LEVEL_MAX:g}"))
    if not 2 <= steps <= MAX_STEPS:
        raise SweepError(t("err.sweep_steps", n=MAX_STEPS))
    if spacing == "lin":
        out = [start + (stop - start) * i / (steps - 1) for i in range(steps)]
    else:
        a, b = math.log(start), math.log(stop)
        out = [math.exp(a + (b - a) * i / (steps - 1)) for i in range(steps)]
    return [float(f"{x:.4g}") for x in out]


def parse_range(spec: str) -> tuple[float, float, int]:
    """``"0.1:2:8"`` -> (0.1, 2.0, 8); the command line's --sweep-level."""
    parts = [p.strip() for p in str(spec).split(":")]
    if len(parts) != 3:
        raise SweepError(t("err.sweep_spec", spec=spec))
    try:
        return float(parts[0]), float(parts[1]), int(parts[2])
    except ValueError:
        raise SweepError(t("err.sweep_spec", spec=spec)) from None


def has_generator(sc) -> bool:
    return all(hasattr(sc, m) for m in
               ("gen_state", "gen_setup", "gen_amplitude", "gen_restore"))


# --------------------------------------------------------------------------
def point_from_result(r, level: float, readback_vpp: float | None) -> dict:
    """One row of the sweep, from an analysis result."""
    floor = (r.noise_density * math.sqrt(r.bin_hz)
             if r.noise_density > 0 else 0.0)
    harm = {}
    for h in r.harmonics:
        if h.order > max(CLASSIFY_ORDERS) + 5:
            break
        above = (floor <= 0 or h.vrms >= floor * 10 ** (FLOOR_MARGIN_DB / 20))
        harm[str(h.order)] = {
            "vrms": float(h.vrms), "dbc": float(h.dbc),
            "measured": bool(above and not h.folded),
        }
    return {
        "set_vrms": float(level),
        "set_vpp": float(level * SQRT8),
        "readback_vpp": (float(readback_vpp)
                         if readback_vpp is not None
                         and math.isfinite(readback_vpp) else None),
        "v1_rms": float(r.v1_rms),
        "f0_hz": float(r.f0),
        "thd_f_pct": float(r.thd_f * 100.0),
        "thdn_f_pct": float(r.thdn_f * 100.0),
        "noise_vrms": float(r.noise_vrms),
        "floor_vrms": float(floor),
        "harmonics": harm,
        # a clipped point makes harmonics of its own: kept in the table,
        # left out of every fit
        "clipped": bool(getattr(r, "clipped", False)),
        "adc_span": (float(r.adc_span)
                     if getattr(r, "adc_span", None) is not None else None),
        "warnings": list(r.warnings),
    }


def _slope(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx <= 0:
        return float("nan")
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx


def classify_slope(slope: float) -> str:
    if not math.isfinite(slope):
        return "unknown"
    if slope < 0.25:
        return "fixed"
    if slope < 0.75:
        return "mixed"
    if slope <= 1.35:
        return "tracks"
    return "grows"


def summarize(points: list[dict],
              orders: tuple[int, ...] = CLASSIFY_ORDERS) -> list[dict]:
    """Per harmonic: the log-log slope against the fundamental, and a verdict.

    Needs two measured points at least, spanning a factor of 1.5 in level;
    otherwise the verdict is "unknown" and says why.
    """
    out = []
    bad = suspect(points)
    for k in orders:
        key = str(k)
        pts = [(p["v1_rms"], p["harmonics"][key]["vrms"],
                p["harmonics"][key]["dbc"])
               for j, p in enumerate(points)
               if not p.get("clipped") and j not in bad
               and key in p.get("harmonics", {})
               and p["harmonics"][key]["measured"]
               and p["v1_rms"] > 0 and p["harmonics"][key]["vrms"] > 0]
        row = {"order": k, "points": len(pts), "of": len(points),
               "slope": None, "verdict": "unknown",
               "dbc_first": None, "dbc_last": None,
               "abs_ratio": None, "v1_ratio": None}
        if len(pts) >= 2:
            pts.sort()
            v1_ratio = pts[-1][0] / pts[0][0]
            row.update(dbc_first=pts[0][2], dbc_last=pts[-1][2],
                       abs_ratio=pts[-1][1] / pts[0][1], v1_ratio=v1_ratio)
            if v1_ratio >= 1.5:
                s = _slope([math.log(p[0]) for p in pts],
                           [math.log(p[1]) for p in pts])
                row["slope"] = s
                row["verdict"] = classify_slope(s)
        out.append(row)
    return out


def verdict_text(row: dict) -> str:
    """One translated sentence for a summary row."""
    k = row["order"]
    if row["verdict"] == "unknown":
        if row["points"] < 2:
            return t("sweep.v_floor", k=k, n=row["points"], of=row["of"])
        return t("sweep.v_narrow", k=k)
    return t("sweep.v_" + row["verdict"], k=k, slope=f"{row['slope']:.2f}",
             d0=f"{row['dbc_first']:.1f}", d1=f"{row['dbc_last']:.1f}",
             ra=f"{row['abs_ratio']:.2f}", rv=f"{row['v1_ratio']:.2f}")


# --------------------------------------------------------------------------
def _stale(prev: dict, level: float, v1: float) -> bool:
    """Has the level changed by 10 % or more while V1 stayed within 1 %?"""
    if prev["set_vrms"] <= 0 or prev["v1_rms"] <= 0:
        return False
    moved = abs(level / prev["set_vrms"] - 1.0) >= 0.10
    return moved and abs(v1 / prev["v1_rms"] - 1.0) < 0.01


def suspect(points: list[dict]) -> set[int]:
    """Points whose fundamental does not match the level that was set.

    Whatever lies between the generator and the input (a divider, the
    device under test), V1 / set level is the same at every level; a point
    far off it (25 %) was measured on another level's record, or the
    generator did not follow.  Needs three unclipped points.
    """
    # the same record twice (same V1 and THD to the last digit): the
    # first of them is the level it was taken at, the rest are not
    out = set()
    for j in range(1, len(points)):
        a, b = points[j - 1], points[j]
        if (a.get("set_vrms") != b.get("set_vrms")
                and a.get("v1_rms") == b.get("v1_rms")
                and a.get("thd_f_pct") == b.get("thd_f_pct")):
            out.add(j)
    good = [(i, p["v1_rms"] / p["set_vrms"]) for i, p in enumerate(points)
            if i not in out and not p.get("clipped")
            and p.get("set_vrms", 0) > 0 and p.get("v1_rms", 0) > 0]
    if len(good) >= 3:
        gains = sorted(g for _, g in good)
        med = gains[len(gains) // 2]
        out |= {i for i, g in good if abs(g / med - 1.0) > 0.25}
    return out


#: The verdicts come from the FFT harmonics alone; the sine fit only adds
#: a second opinion per point, and on a Pi 3 it is 9 of the ~13 s a
#: level takes.  A sweep runs without it.
SWEEP_ANALYSIS = {"sinefit": False}


def run_level_sweep(sc, levels: list[float],
                    measure: Callable[[float], tuple],
                    *, source: int = 1, freq: float = 1000.0,
                    settle: float = 0.5,
                    should_stop: Callable[[], bool] = lambda: False,
                    on_step: Callable | None = None,
                    fix_scale: Callable[[float], object] | None = None,
                    restore: bool = True) -> list[dict]:
    """Step the generator through ``levels`` and measure at each.

    ``measure(freq)`` sets the instrument up for that frequency and returns
    ``(result, volts, meta)``; ``on_step(i, n, point, result, volts, meta)``
    is called after every level.  The generator is put back the way it was
    unless ``restore`` is false, also when the sweep fails half-way.

    ``fix_scale(freq)``, when given, runs once with the generator at the
    highest level, before the first measurement: it is where the caller
    picks the vertical scale that ``measure`` then keeps.  With the range
    fixed, anything referred to the ADC's full scale (quantisation, the
    converter's own errors) stops following the level; with a scale that
    follows every level it would read as slope ~1, i.e. as the generator.
    """
    if not has_generator(sc):
        raise SweepError(t("err.sweep_no_generator"))
    if not (math.isfinite(freq) and freq > 0):
        raise SweepError(t("err.sweep_freq"))
    saved = sc.gen_state(source)
    points: list[dict] = []

    def wait() -> bool:
        end = time.time() + max(0.0, settle)
        while time.time() < end and not should_stop():
            time.sleep(0.05)
        return not should_stop()

    try:
        first = max(levels) if fix_scale else levels[0]
        sc.gen_setup(source, freq=freq, vpp=first * SQRT8)
        if fix_scale:
            if not wait():
                return points
            fix_scale(freq)
        for i, level in enumerate(levels):
            if should_stop():
                break
            back = sc.gen_amplitude(source, level * SQRT8)
            if not wait():
                break
            r, v, meta = measure(freq)
            # The level moved but the fundamental did not: an old record
            # was read.  Once more, after another settle.
            prev = points[-1] if points else None
            if (prev and _stale(prev, level, r.v1_rms) and wait()):
                r, v, meta = measure(freq)
            pt = point_from_result(r, level, back)
            pt["i"] = i
            vdiv = meta.get("ch_scale_v_div") if isinstance(meta, dict) else None
            pt["vdiv"] = float(vdiv) if isinstance(vdiv, (int, float)) else None
            points.append(pt)
            if on_step:
                on_step(i, len(levels), pt, r, v, meta)
    finally:
        if restore:
            try:
                sc.gen_restore(source, saved)
            except Exception:
                pass
    return points


# --------------------------------------------------------------------------
def write_sweep_csv(path: str, points: list[dict],
                    orders: tuple[int, ...] = CLASSIFY_ORDERS) -> str:
    """One row per level; per harmonic its Vrms, dBc and whether measured."""
    head = ["set_vrms", "set_vpp", "readback_vpp", "v1_rms", "f0_hz",
            "thd_f_pct", "thdn_f_pct", "noise_vrms", "floor_vrms", "vdiv", "adc_span", "clipped"]
    base = len(head)
    for k in orders:
        head += [f"h{k}_vrms", f"h{k}_dbc", f"h{k}_measured"]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(head)
        for p in points:
            row = [int(p[c]) if isinstance(p.get(c), bool)
                   else p[c] if p.get(c) is not None else ""
                   for c in head[:base]]
            for k in orders:
                h = p["harmonics"].get(str(k))
                row += ([f"{h['vrms']:.6e}", f"{h['dbc']:.2f}",
                         int(h["measured"])] if h else ["", "", ""])
            w.writerow([f"{x:.6g}" if isinstance(x, float) else x
                        for x in row])
    return path


#: How the vertical scale is handled: set once at the top level and kept
#: (the default, see run_level_sweep), or set again at every level.
SCALES = ("fixed", "follow")


def notes(scale: str, points: list[dict] | None = None) -> list[str]:
    """What the reader has to know to read the verdicts right."""
    out = [t("sweep.follow_note")] if scale == "follow" else []
    bad = suspect(points or [])
    if bad:
        out.append(t("sweep.suspect_note", n=len(bad),
                     levels=", ".join(f"{points[i]['set_vrms']:.4g}"
                                      for i in sorted(bad))))
    clipped = [p for p in points or [] if p.get("clipped")]
    if clipped:
        out.append(t("sweep.clipped_note", n=len(clipped),
                     levels=", ".join(f"{p['set_vrms']:.4g}"
                                      for p in clipped)))
    return out


def format_sweep_text(points: list[dict], summary: list[dict],
                      scale: str = "fixed") -> str:
    """The table and the verdicts, for the terminal."""
    lines = [t("sweep.title"), "=" * 78,
             "  " + t("sweep.table_head")]
    bad = suspect(points)
    for j, p in enumerate(points):
        h2 = p["harmonics"].get("2", {})
        h3 = p["harmonics"].get("3", {})

        def cell(h):
            if not h:
                return f"{'-':>18s}"
            mark = "" if h["measured"] else "*"
            return f"{h['dbc']:8.1f} {h['vrms'] * 1e6:8.1f}{mark:1s}"

        lines.append(f"{'!' if p.get('clipped') else '?' if j in bad else ' ':>2s}"
                     f"{p['set_vrms']:8.4g} {p['v1_rms']:9.4f} "
                     f"{p['thd_f_pct']:9.4f} {p['thdn_f_pct']:9.4f} "
                     f"{cell(h2)} {cell(h3)}")
    lines += ["  " + t("sweep.floor_note"), ""]
    lines += ["  " + n for n in notes(scale, points)]
    lines += ["  " + verdict_text(row) for row in summary]
    return "\n".join(lines)
