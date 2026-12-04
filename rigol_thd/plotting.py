"""Matplotlib charts (an optional dependency).

Three panels:
  1) Spectrum (dBc) with fundamental, harmonic and spur markers, plus the
     noise floor
  2) Time domain (a few cycles)
  3) Harmonic levels (dBc, by order)

Colours: three slots chosen separately for each theme and checked against
colour blindness.  Identity never rests on colour alone -- the marker
shape differs and everything carries a direct label as well.

The PDF report does not come through here; it draws its own vector charts
so that it works with no matplotlib installed.
"""
from __future__ import annotations

import math

import numpy as np

from .analysis import ThdResult
from .i18n import t as _t

# -- theme ------------------------------------------------------------------
LIGHT = dict(
    surface="#ffffff", panel="#fafafa", text="#191919", muted="#666666",
    line="#e2e2e2", s1="#257de0", s2="#f47230", s3="#00b894",
)
DARK = dict(
    surface="#191919", panel="#1c1f23", text="#efefef", muted="#9c9c9c",
    line="#2c2f34", s1="#338ced", s2="#e76624", s3="#00a888",
)


def theme(dark: bool = False) -> dict:
    return DARK if dark else LIGHT


def _require_mpl():
    try:
        import matplotlib
        return matplotlib
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(_t("err.matplotlib_missing")) from exc


def _style_axes(ax, t: dict) -> None:
    ax.set_facecolor(t["surface"])
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(t["line"])
        ax.spines[side].set_linewidth(0.8)
    ax.tick_params(colors=t["muted"], labelsize=8, length=3, width=0.8)
    ax.grid(True, color=t["line"], linewidth=0.6, alpha=0.9)
    ax.set_axisbelow(True)
    ax.xaxis.label.set_color(t["muted"])
    ax.yaxis.label.set_color(t["muted"])
    ax.xaxis.label.set_size(9)
    ax.yaxis.label.set_size(9)
    ax.title.set_color(t["text"])
    ax.title.set_size(10)


def _hz(x: float) -> str:
    if not math.isfinite(x) or x == 0:
        return "0"
    for d, s in ((1e9, "G"), (1e6, "M"), (1e3, "k"), (1, "")):
        if abs(x) >= d:
            return f"{x/d:.4g} {s}Hz"
    return f"{x*1e3:.3g} mHz"


# --------------------------------------------------------------------------
def make_figure(
    r: ThdResult, v: np.ndarray | None = None, *, dark: bool = False,
    title: str | None = None, fmax: float | None = None,
    floor_db: float = -140.0, label_harmonics: int = 9,
    figsize: tuple[float, float] = (11.0, 7.6), dpi: int = 110,
):
    """Build the three-panel summary figure (returns a Figure)."""
    _require_mpl()
    from matplotlib.figure import Figure
    from matplotlib.gridspec import GridSpec

    t = theme(dark)
    fig = Figure(figsize=figsize, dpi=dpi, facecolor=t["surface"])
    gs = GridSpec(2, 2, figure=fig, height_ratios=[1.25, 1.0],
                  hspace=0.42, wspace=0.22,
                  left=0.075, right=0.985, top=0.885, bottom=0.085)
    ax_sp = fig.add_subplot(gs[0, :])
    ax_tm = fig.add_subplot(gs[1, 0])
    ax_hb = fig.add_subplot(gs[1, 1])
    for ax in (ax_sp, ax_tm, ax_hb):
        _style_axes(ax, t)

    head = title or _t("plot.title")
    fig.suptitle(head, color=t["text"], fontsize=13, fontweight="bold",
                 x=0.075, ha="left", y=0.975)
    sub = (f"f0 {_hz(r.f0)}   V1 {r.v1_rms*1e3:.4g} mVrms   "
           f"THD {r.thd_f_pct:.4f} %  ({r.thd_f_db:.1f} dB)   "
           f"THD+N {r.thdn_f_pct:.4f} %   SINAD {r.sinad_db:.1f} dB   "
           f"ENOB {r.enob:.2f} bit")
    fig.text(0.075, 0.935, sub, color=t["muted"], fontsize=8.6, ha="left")

    # ---- 1) spectrum -------------------------------------------------
    if r.spectrum:
        f = np.asarray(r.spectrum["f"])
        vr = np.asarray(r.spectrum["vrms"])
        ref = r.v1_rms if r.v1_rms > 0 else 1.0
        with np.errstate(divide="ignore"):
            dbc = 20.0 * np.log10(np.maximum(vr / ref, 1e-30))
        hi = fmax or min(r.f0 * (len(r.harmonics) + 3), r.fs / 2)
        # axis unit: Hz / kHz / MHz
        if hi >= 1e6:
            xs, xunit = 1e-6, "MHz"
        elif hi >= 1e3:
            xs, xunit = 1e-3, "kHz"
        else:
            xs, xunit = 1.0, "Hz"
        m = (f <= hi)
        ax_sp.plot(f[m] * xs, dbc[m], color=t["s1"], linewidth=0.9,
                   solid_joinstyle="round", label=_t("plot.spectrum"))

        nf = None
        if r.noise_density > 0:
            nf = 20 * math.log10(max(r.noise_density * math.sqrt(r.bin_hz)
                                     / ref, 1e-30))
            ax_sp.axhline(nf, color=t["muted"], linewidth=0.9,
                          linestyle=(0, (5, 4)), alpha=0.95, zorder=1.6)
            ax_sp.text(hi * xs * 0.995, nf + 1.5, _t("plot.noise_floor"),
                       color=t["muted"], fontsize=7.5, ha="right", va="bottom",
                       zorder=4,
                       bbox=dict(facecolor=t["surface"], edgecolor="none",
                                 pad=1.2, alpha=0.85))

        # fundamental
        ax_sp.plot([r.f0 * xs], [0.0], marker="o", markersize=6.5, color=t["s3"],
                   markeredgecolor=t["surface"], markeredgewidth=1.4,
                   linestyle="none", label=_t("plot.fundamental"), zorder=5)
        ax_sp.annotate("f0", (r.f0 * xs, 0.0), textcoords="offset points",
                       xytext=(0, 9), ha="center", fontsize=8, zorder=5,
                       color=t["text"], fontweight="bold")

        # harmonics
        vis = [h for h in r.harmonics if h.freq <= hi and math.isfinite(h.dbc)]
        if vis:
            ax_sp.plot([h.freq * xs for h in vis],
                       [max(h.dbc, floor_db) for h in vis],
                       marker="v", markersize=6, color=t["s2"],
                       markeredgecolor=t["surface"], markeredgewidth=1.4,
                       linestyle="none", label=_t("plot.harmonics"), zorder=5)
            # Label only the ones clearly above the noise floor; otherwise
            # the labels disappear into the grass.
            thr = (nf + 8) if nf is not None else floor_db
            cand = [h for h in vis if h.dbc >= thr]
            cand.sort(key=lambda h: -h.vrms)
            for h in cand[:max(0, label_harmonics)]:
                ax_sp.annotate(f"H{h.order}", (h.freq * xs, max(h.dbc, floor_db)),
                               textcoords="offset points", xytext=(0, 8),
                               ha="center", fontsize=8, zorder=5,
                               color=t["text"], fontweight="bold")

        ax_sp.set_xlim(0, hi * xs)
        ax_sp.set_ylim(floor_db, 14)
        ax_sp.set_xlabel(_t("plot.frequency", unit=xunit))
        ax_sp.set_ylabel(_t("plot.level"))
        ax_sp.set_title(_t("plot.spectrum_title", window=r.window,
                            bin=f"{r.bin_hz:.4g}"), loc="left",
                        color=t["text"], fontsize=10)
        leg = ax_sp.legend(loc="upper right", frameon=False, fontsize=8,
                           handlelength=1.4, labelspacing=0.3)
        for txt in leg.get_texts():
            txt.set_color(t["muted"])
    else:
        ax_sp.text(0.5, 0.5, _t("err.no_spectrum"), ha="center",
                   color=t["muted"], transform=ax_sp.transAxes)

    # ---- 2) time domain ------------------------------------------------
    if v is not None and len(v) > 4:
        v = np.asarray(v, dtype=float)
        n_show = int(min(len(v), max(64, round(r.fs / r.f0 * 3))))
        tt = np.arange(n_show) / r.fs
        span = tt[-1] if n_show > 1 else 1.0
        if span >= 1.0:
            ts, tunit = 1.0, "s"
        elif span >= 1e-3:
            ts, tunit = 1e3, "ms"
        elif span >= 1e-6:
            ts, tunit = 1e6, "us"
        else:
            ts, tunit = 1e9, "ns"
        ax_tm.plot(tt * ts, v[:n_show], color=t["s1"], linewidth=1.2)
        ax_tm.set_xlabel(_t("plot.time", unit=tunit))
        ax_tm.set_ylabel(_t("plot.voltage"))
        ax_tm.set_title(_t("plot.waveform", cycles=3), loc="left",
                        color=t["text"], fontsize=10)
        ax_tm.set_xlim(0, span * ts)
    else:
        ax_tm.set_axis_off()

    # ---- 3) harmonic bars ----------------------------------------------
    hs = [h for h in r.harmonics if math.isfinite(h.dbc)]
    if hs:
        orders = [h.order for h in hs]
        vals = [max(h.dbc, floor_db) for h in hs]
        base = floor_db
        colors = [t["muted"] if h.excluded else t["s1"] for h in hs]
        bars = ax_hb.bar(orders, [x - base for x in vals], bottom=base,
                         width=0.62, color=colors, linewidth=0.0)
        for b, h in zip(bars, hs):
            b.set_edgecolor(t["surface"])
            b.set_linewidth(1.0)        # a 2 px gap at about 110 dpi
            if h.excluded:
                b.set_hatch("///")
        worst = max(hs, key=lambda h: h.vrms)
        x0, x1 = 1.4, max(orders) + 0.6
        frac = (worst.order - x0) / max(x1 - x0, 1e-9)
        ha = "left" if frac < 0.18 else ("right" if frac > 0.82 else "center")
        dx = 6 if ha == "left" else (-6 if ha == "right" else 0)
        ax_hb.annotate(f"H{worst.order}  {worst.dbc:.1f} dBc",
                       (worst.order, max(worst.dbc, floor_db)),
                       textcoords="offset points", xytext=(dx, 6),
                       ha=ha, fontsize=8, color=t["text"],
                       fontweight="bold")
        ax_hb.set_ylim(base, 10)
        ax_hb.set_xlim(x0, x1)
        ax_hb.set_xticks([o for o in orders if o % 2 == 0 or o == orders[0]])
        ax_hb.set_xlabel(_t("plot.harmonic_order"))
        ax_hb.set_ylabel(_t("plot.level"))
        ax_hb.set_title(_t("plot.harmonic_levels"), loc="left",
                        color=t["text"], fontsize=10)
        if any(h.excluded for h in hs):
            ax_hb.text(0.99, 0.02, _t("plot.hatched_note"),
                       transform=ax_hb.transAxes, ha="right", va="bottom",
                       fontsize=7, color=t["muted"])
    else:
        ax_hb.set_axis_off()
    return fig


def save_png(fig, path: str, dpi: int | None = None) -> str:
    fig.savefig(path, dpi=dpi or fig.dpi,
                facecolor=fig.get_facecolor(), bbox_inches=None)
    return path


def plot_to_png(r: ThdResult, path: str, v: np.ndarray | None = None,
                **kw) -> str:
    _require_mpl()
    import matplotlib
    matplotlib.use("Agg", force=False)
    fig = make_figure(r, v, **kw)
    return save_png(fig, path)


def plot_fresp(rows: list[dict], summary: dict, png_path: str, *,
               dark: bool = False, title: str | None = None) -> str:
    """Gain (dB) against frequency on a log axis; the phase, when it was
    measured, on a second axis; the -3 dB corners marked."""
    _require_mpl()
    import matplotlib
    matplotlib.use("Agg", force=False)
    from matplotlib.figure import Figure
    from matplotlib.ticker import FuncFormatter

    t = theme(dark)
    pts = sorted((r for r in rows if math.isfinite(r.get("gain_db",
                                                         float("nan")))),
                 key=lambda r: r["freq_hz"])
    fig = Figure(figsize=(9, 4.2), dpi=110, facecolor=t["surface"])
    ax = fig.add_subplot(111)
    _style_axes(ax, t)
    ax.set_xscale("log")
    ax.xaxis.set_major_formatter(FuncFormatter(lambda x, _p: _hz(x)))
    ok = [r for r in pts if not r.get("clipped")]
    bad = [r for r in pts if r.get("clipped")]
    ax.plot([r["freq_hz"] for r in pts], [r["gain_db"] for r in pts],
            color=t["s1"], linewidth=1.6, zorder=3)
    ax.plot([r["freq_hz"] for r in ok], [r["gain_db"] for r in ok],
            linestyle="none", marker="o", markersize=3.6, color=t["s1"],
            markeredgecolor=t["surface"], markeredgewidth=0.7, zorder=4)
    if bad:
        ax.plot([r["freq_hz"] for r in bad], [r["gain_db"] for r in bad],
                linestyle="none", marker="o", markersize=5,
                markerfacecolor=t["surface"], markeredgecolor=t["s1"],
                zorder=4, label="clipped")
    ref = summary.get("ref_gain_db")
    if ref is not None:
        ax.axhline(ref - 3.0, color=t["muted"], linewidth=0.8,
                   linestyle=(0, (4, 3)), zorder=2)
        for key, ok_key in (("f_low_hz", "low_reached"),
                            ("f_high_hz", "high_reached")):
            f = summary.get(key)
            if f and summary.get(ok_key):
                ax.axvline(f, color=t["muted"], linewidth=0.8,
                           linestyle=(0, (4, 3)), zorder=2)
                ax.annotate(f"{_t('plot.fr_corner')}  {_hz(f)}",
                            (f, ref - 3.0), textcoords="offset points",
                            xytext=(5, -12), fontsize=8, color=t["text"])
    ax.set_xlabel(_t("web.fr_xlab"))
    ax.set_ylabel(_t("web.fr_ylab"))
    ph = [r for r in pts if r.get("phase_deg") is not None]
    if ph:
        a2 = ax.twinx()
        a2.plot([r["freq_hz"] for r in ph], [r["phase_deg"] for r in ph],
                color=t["s2"], linewidth=1.2, linestyle=(0, (5, 3)))
        a2.set_ylabel(_t("web.fr_phase_lab"), color=t["muted"], size=9)
        a2.tick_params(colors=t["muted"], labelsize=8, length=3, width=0.8)
        a2.set_ylim(-180, 180)
        a2.set_yticks(range(-180, 181, 45))
        for side in ("top", "left", "bottom"):
            a2.spines[side].set_visible(False)
        a2.spines["right"].set_color(t["line"])
    ax.set_title(title or _t("plot.fr_title"), loc="left", color=t["text"])
    fig.tight_layout()
    fig.savefig(png_path, facecolor=fig.get_facecolor())
    return png_path


def plot_trend(csv_path: str, png_path: str, *, dark: bool = False) -> str:
    """A THD-over-time curve from the CSV append_trend builds up."""
    _require_mpl()
    import csv as _csv
    import matplotlib
    matplotlib.use("Agg", force=False)
    from matplotlib.figure import Figure

    t = theme(dark)
    xs: list[int] = []
    ys: list[float] = []
    with open(csv_path, newline="", encoding="utf-8") as fh:
        for i, row in enumerate(_csv.DictReader(fh)):
            try:
                ys.append(float(row["thd_f_pct"]))
                xs.append(i)
            except (KeyError, ValueError):
                continue
    fig = Figure(figsize=(9, 3.4), dpi=110, facecolor=t["surface"])
    ax = fig.add_subplot(111)
    _style_axes(ax, t)
    ax.plot(xs, ys, color=t["s1"], linewidth=1.4, marker="o", markersize=3.5,
            markeredgecolor=t["surface"], markeredgewidth=0.8)
    if ys:
        ax.annotate(f"{ys[-1]:.4f} %", (xs[-1], ys[-1]),
                    textcoords="offset points", xytext=(6, 0), va="center",
                    fontsize=8.5, color=t["text"], fontweight="bold")
    ax.set_xlabel(_t("plot.measurement_no"))
    ax.set_ylabel("THD [%]")
    ax.set_title(_t("plot.trend_title"), loc="left", color=t["text"])
    fig.tight_layout()
    fig.savefig(png_path, facecolor=fig.get_facecolor())
    return png_path
