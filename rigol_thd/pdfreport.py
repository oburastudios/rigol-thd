"""The THD report as a PDF.

Layout, not plumbing: :mod:`rigol_thd.pdfwriter` does the PDF itself.  The
charts are drawn as vector graphics straight from the measurement, so the
file stays small, prints sharply at any size and needs no plotting library.

Page 1 carries the headline numbers, the spectrum and the waveform; the
harmonic table, the spurs and any warnings follow on as many pages as they
need.  Every label comes from the active locale.
"""
from __future__ import annotations

import math
import os
import time

import numpy as np

from .analysis import ThdResult
from .i18n import current_meta, t
from .pdfwriter import A4, PdfDocument, find_font
from .report import eng

# -- palette (same hues the web interface uses, on white paper) -----------
INK = (0.10, 0.10, 0.11)
MUTED = (0.42, 0.44, 0.47)
LINE = (0.83, 0.84, 0.86)
GRID = (0.91, 0.92, 0.93)
CARD = (0.97, 0.975, 0.98)
ACCENT = (0.04, 0.39, 0.77)
HARM = (0.90, 0.49, 0.13)
FUND = (0.06, 0.55, 0.35)
GOOD = (0.06, 0.48, 0.26)
BAD = (0.70, 0.15, 0.12)

TITLE_SIZE = 15.0
H2_SIZE = 9.5
BODY = 8.2
SMALL = 7.0


class _Layout:
    """Cursor over the page: drops content downwards, breaks when full."""

    def __init__(self, doc: PdfDocument, footer: str):
        self.doc = doc
        self.footer = footer
        self.page_no = 0
        self.y = 0.0
        self.new_page()

    @property
    def left(self) -> float:
        return self.doc.margin

    @property
    def right(self) -> float:
        return self.doc.w - self.doc.margin

    def new_page(self) -> None:
        self.doc.add_page()
        self.page_no += 1
        self.y = self.doc.h - self.doc.margin
        self.doc.text(self.left, self.doc.margin - 14, self.footer,
                      SMALL, rgb=MUTED)
        self.doc.text(self.right, self.doc.margin - 14,
                      t("pdf.page", n=self.page_no), SMALL,
                      rgb=MUTED, align="right")
        self.doc.line(self.left, self.doc.margin - 6,
                      self.right, self.doc.margin - 6, 0.5, LINE)

    def need(self, height: float) -> None:
        if self.y - height < self.doc.margin + 6:
            self.new_page()

    def gap(self, h: float) -> None:
        self.y -= h

    def heading(self, text: str) -> None:
        self.need(26)
        self.y -= 14
        self.doc.text(self.left, self.y, text, H2_SIZE, bold=True, rgb=ACCENT)
        self.y -= 4
        self.doc.line(self.left, self.y, self.right, self.y, 0.5, LINE)
        self.y -= 10


# --------------------------------------------------------------------------
def _kpi_row(doc: PdfDocument, lay: _Layout, items: list[tuple]) -> None:
    """Boxes with a label, a big number and a sub-line."""
    per_row = 4
    gapx = 8.0
    box_w = (lay.right - lay.left - gapx * (per_row - 1)) / per_row
    box_h = 40.0
    for i in range(0, len(items), per_row):
        chunk = items[i:i + per_row]
        lay.need(box_h + 6)
        top = lay.y
        for j, (label, value, sub) in enumerate(chunk):
            x = lay.left + j * (box_w + gapx)
            doc.rect(x, top - box_h, box_w, box_h, fill=CARD, stroke=LINE,
                     width=0.5, radius=4)
            doc.text(x + 7, top - 12, label.upper(), SMALL - 0.4, rgb=MUTED)
            doc.text(x + 7, top - 26, value, 12.5, bold=True, rgb=INK)
            if sub:
                doc.text(x + 7, top - 35, sub, SMALL - 0.4, rgb=MUTED)
        lay.y = top - box_h - 6


#: Gutter kept between columns so a long value never touches its neighbour.
_CELL_PAD = 5.0


def _table(doc: PdfDocument, lay: _Layout, head: list[str],
           rows: list[list[str]], widths: list[float],
           aligns: list[str] | None = None,
           row_colors: list | None = None,
           stretch: bool = True) -> None:
    """A table that repeats its header whenever it spills to a new page.

    ``widths`` are relative.  With ``stretch`` they are scaled to fill the
    text column; otherwise they are used as given and only shrunk if the
    table would run past the margin.
    """
    aligns = aligns or (["left"] + ["right"] * (len(head) - 1))
    total = sum(widths)
    avail = lay.right - lay.left
    scale = avail / total if (stretch or total > avail) else 1.0
    cols = [w * scale for w in widths]
    line_h = 11.5

    def cell_x(x: float, i: int) -> float:
        return x + (cols[i] - _CELL_PAD if aligns[i] == "right"
                    else _CELL_PAD * 0.4)

    def header() -> None:
        lay.need(line_h * 2)
        x = lay.left
        for i, htxt in enumerate(head):
            doc.text(cell_x(x, i), lay.y - 8, htxt, SMALL, bold=True,
                     rgb=MUTED, align=aligns[i])
            x += cols[i]
        lay.y -= line_h
        doc.line(lay.left, lay.y + 2, lay.right, lay.y + 2, 0.5, LINE)
        lay.y -= 2

    header()
    for n, row in enumerate(rows):
        if lay.y - line_h < doc.margin + 6:
            lay.new_page()
            header()
        colour = (row_colors[n] if row_colors and n < len(row_colors)
                  else None) or INK
        if n % 2 == 1:
            doc.rect(lay.left - 2, lay.y - line_h + 3,
                     lay.right - lay.left + 4, line_h, fill=CARD)
        x = lay.left
        for i, cell in enumerate(row):
            doc.text(cell_x(x, i), lay.y - 8, cell, BODY - 0.4, rgb=colour,
                     align=aligns[i])
            x += cols[i]
        lay.y -= line_h
    lay.y -= 2


def _pairs(doc: PdfDocument, lay: _Layout, rows: list[tuple]) -> None:
    """Two-column label/value block for the measurement conditions."""
    label_w = max((doc.text_width(k, BODY, bold=True) for k, _ in rows),
                  default=80) + 12
    for key, val in rows:
        lay.need(12)
        doc.text(lay.left, lay.y - 8, key, BODY, bold=True, rgb=MUTED)
        doc.text(lay.left + label_w, lay.y - 8, str(val), BODY, rgb=INK)
        lay.y -= 11.5


# --------------------------------------------------------------------------
def _nice_step(span: float, target: int) -> float:
    """A round axis step close to span/target."""
    if span <= 0 or target <= 0:
        return 1.0
    raw = span / target
    mag = 10 ** math.floor(math.log10(raw))
    for mult in (1, 2, 2.5, 5, 10):
        if raw <= mult * mag:
            return mult * mag
    return 10 * mag


def _frame(doc: PdfDocument, x, y, w, h, title: str, sub: str = "") -> None:
    doc.text(x, y + h + 13, title, H2_SIZE, bold=True, rgb=ACCENT)
    if sub:
        doc.text(x, y + h + 4, sub, SMALL, rgb=MUTED)
    doc.rect(x, y, w, h, stroke=LINE, width=0.6)


def _spectrum_chart(doc: PdfDocument, lay: _Layout, r: ThdResult,
                    height: float = 168.0) -> None:
    if not r.spectrum:
        return
    f = np.asarray(r.spectrum["f"], dtype=float)
    vr = np.asarray(r.spectrum["vrms"], dtype=float)
    if f.size < 4 or r.v1_rms <= 0:
        return
    fmax = min(float(f[-1]),
               max(r.f0 * (len(r.harmonics) + 3), r.f0 * 4))
    sel = f <= fmax
    f, vr = f[sel], vr[sel]
    with np.errstate(divide="ignore"):
        db = 20.0 * np.log10(np.maximum(vr, 1e-30) / r.v1_rms)
    floor = max(-150.0, math.floor((np.percentile(db, 1) - 10) / 20) * 20)
    db = np.maximum(db, floor)

    lay.need(height + 34)
    lay.y -= 24                      # room for the title and its sub-line
    w = lay.right - lay.left
    y0 = lay.y - height
    x0 = lay.left
    _frame(doc, x0, y0, w, height, t("pdf.spectrum"),
           t("pdf.spectrum_sub", points=f"{r.n:,}", rate=eng(r.fs, "Sa/s"),
             cycles=f"{r.cycles:.1f}", bin=eng(r.bin_hz, "Hz"),
             window=r.window))

    pad_l, pad_b, pad_t, pad_r = 30.0, 16.0, 8.0, 6.0
    px, py = x0 + pad_l, y0 + pad_b
    pw, ph = w - pad_l - pad_r, height - pad_b - pad_t

    def sx(freq):
        return px + pw * (freq / fmax if fmax else 0)

    def sy(val):
        return py + ph * (val - floor) / (0.0 - floor)

    # grid
    step_db = _nice_step(-floor, 5)
    v = floor
    while v <= 0.1:
        yy = sy(v)
        doc.line(px, yy, px + pw, yy, 0.35, GRID)
        doc.text(px - 4, yy - 2.4, f"{v:g}", SMALL - 0.8, rgb=MUTED,
                 align="right")
        v += step_db
    step_f = _nice_step(fmax, 6)
    fv = 0.0
    while fv <= fmax * 1.0001:
        xx = sx(fv)
        doc.line(xx, py, xx, py + ph, 0.35, GRID)
        doc.text(xx, py - 9, eng(fv, "Hz", 3), SMALL - 0.8, rgb=MUTED,
                 align="center")
        fv += step_f
    doc.text(px - 4, py + ph + 6, "dBc", SMALL - 0.8, rgb=MUTED,
             align="right")

    # spectrum: max-pool into one column per ~0.7 pt so nothing is lost
    ncol = max(60, min(900, int(pw / 0.7)))
    edges = np.linspace(0, fmax, ncol + 1)
    idx = np.clip(np.searchsorted(edges, f, side="right") - 1, 0, ncol - 1)
    tops = np.full(ncol, floor)
    np.maximum.at(tops, idx, db)
    doc.clip_begin(px, py, pw, ph)
    pts = []
    for i in range(ncol):
        if tops[i] <= floor:
            continue
        xx = px + pw * (i + 0.5) / ncol
        pts.append((xx, sy(tops[i])))
        doc.line(xx, py, xx, sy(tops[i]), 0.45, (0.55, 0.69, 0.87))
    # harmonic markers
    for h in r.harmonics:
        if h.freq > fmax or h.excluded:
            continue
        xx, yy = sx(h.freq), sy(max(h.dbc, floor))
        doc.polyline([(xx - 2.4, yy + 5), (xx + 2.4, yy + 5), (xx, yy + 1.2)],
                     0.4, HARM, close=True, fill=HARM)
    xx, yy = sx(r.f0), sy(0.0)
    doc.polyline([(xx - 2.6, yy - 5.5), (xx + 2.6, yy - 5.5), (xx, yy - 1.5)],
                 0.4, FUND, close=True, fill=FUND)
    # noise floor
    if r.noise_density > 0 and r.v1_rms > 0:
        nf = 20 * math.log10(max(r.noise_vrms, 1e-30) / r.v1_rms
                             / math.sqrt(max(r.n / 2, 1)))
        if nf > floor:
            doc.line(px, sy(nf), px + pw, sy(nf), 0.5, MUTED, dash="2 2")
    doc.clip_end()

    # labels for the strongest harmonics
    shown = sorted((h for h in r.harmonics
                    if not h.excluded and h.freq <= fmax),
                   key=lambda h: h.vrms, reverse=True)[:6]
    for h in shown:
        doc.text(sx(h.freq), min(sy(max(h.dbc, floor)) + 7.5,
                                 py + ph - 7), f"H{h.order}",
                 SMALL - 1.0, rgb=HARM, align="center")
    doc.text(sx(r.f0), sy(0.0) - 12, "f0", SMALL - 1.0, rgb=FUND,
             align="center")
    lay.y = y0 - 8


def _wave_chart(doc: PdfDocument, lay: _Layout, r: ThdResult, volts,
                height: float = 110.0) -> None:
    if volts is None:
        return
    v = np.asarray(volts, dtype=float).ravel()
    if v.size < 8:
        return
    cycles = 3.0
    n = int(min(v.size, max(64, round(r.fs / r.f0 * cycles)))) if r.f0 > 0 \
        else min(v.size, 2048)
    seg = v[:n]
    lay.need(height + 34)
    lay.y -= 24
    w = lay.right - lay.left
    y0 = lay.y - height
    x0 = lay.left
    _frame(doc, x0, y0, w, height, t("pdf.waveform"),
           t("pdf.waveform_sub", cycles=f"{min(cycles, r.cycles):.0f}"))

    pad_l, pad_b, pad_t, pad_r = 38.0, 14.0, 6.0, 6.0
    px, py = x0 + pad_l, y0 + pad_b
    pw, ph = w - pad_l - pad_r, height - pad_b - pad_t
    lo, hi = float(seg.min()), float(seg.max())
    if hi - lo < 1e-15:
        lo, hi = lo - 1e-9, hi + 1e-9
    pad = (hi - lo) * 0.08
    lo, hi = lo - pad, hi + pad

    def sy(val):
        return py + ph * (val - lo) / (hi - lo)

    step = _nice_step(hi - lo, 4)
    g = math.ceil(lo / step) * step
    while g <= hi:
        yy = sy(g)
        doc.line(px, yy, px + pw, yy, 0.35, GRID)
        doc.text(px - 4, yy - 2.4, eng(g, "V", 3), SMALL - 0.8, rgb=MUTED,
                 align="right")
        g += step
    dur = n / r.fs if r.fs else 0.0
    step_t = _nice_step(dur, 5)
    tv = 0.0
    while tv <= dur * 1.0001 and step_t > 0:
        xx = px + pw * (tv / dur if dur else 0)
        doc.line(xx, py, xx, py + ph, 0.35, GRID)
        doc.text(xx, py - 9, eng(tv, "s", 3), SMALL - 0.8, rgb=MUTED,
                 align="center")
        tv += step_t

    # one point per ~0.5 pt, keeping both extremes of each bucket
    ncol = max(80, min(1400, int(pw / 0.5)))
    pts = []
    if n <= ncol:
        pts = [(px + pw * i / max(n - 1, 1), sy(val))
               for i, val in enumerate(seg)]
    else:
        edges = np.linspace(0, n, ncol + 1).astype(int)
        for i in range(ncol):
            a, b = edges[i], max(edges[i + 1], edges[i] + 1)
            chunk = seg[a:b]
            xx = px + pw * (i + 0.5) / ncol
            pts.append((xx, sy(float(chunk.min()))))
            pts.append((xx, sy(float(chunk.max()))))
    doc.clip_begin(px, py, pw, ph)
    doc.polyline(pts, 0.6, ACCENT)
    doc.clip_end()
    lay.y = y0 - 8


# --------------------------------------------------------------------------
def build_pdf(r: ThdResult, path: str, *, meta: dict | None = None,
              volts=None, limit: float | None = None,
              page_size=A4) -> str:
    """Write the full report to ``path`` and return the path."""
    meta = meta or {}
    doc = PdfDocument(page_size=page_size, margin=42.0,
                      unicode_font=find_font(),
                      unicode_font_bold=find_font(bold=True))
    stamp = meta.get("timestamp") or time.strftime("%Y-%m-%d %H:%M:%S")
    lay = _Layout(doc, t("pdf.footer", app="rigol-thd", stamp=stamp))

    # -- header ----------------------------------------------------------
    lay.y -= 16
    doc.text(lay.left, lay.y, t("report.title"), TITLE_SIZE, bold=True,
             rgb=INK)
    doc.text(lay.right, lay.y, stamp, BODY, rgb=MUTED, align="right")
    lay.y -= 12
    sub = meta.get("idn") or meta.get("model") or t("pdf.no_device")
    doc.text(lay.left, lay.y, str(sub), BODY, rgb=MUTED)
    lay.y -= 6
    doc.line(lay.left, lay.y, lay.right, lay.y, 0.8, ACCENT)
    lay.y -= 12

    # -- headline numbers ------------------------------------------------
    _kpi_row(doc, lay, [
        ("THD (F)", f"{r.thd_f_pct:.4f} %", f"{r.thd_f_db:.1f} dB"),
        ("THD+N (F)", f"{r.thdn_f_pct:.4f} %", f"{r.thdn_f_db:.1f} dB"),
        ("f0", eng(r.f0, "Hz", 7), ""),
        ("V1", eng(r.v1_rms, "Vrms"), eng(r.v1_pk, "Vpk")),
        ("SINAD", f"{r.sinad_db:.1f} dB", ""),
        ("SNR", f"{r.snr_db:.1f} dB", ""),
        ("ENOB", f"{r.enob:.2f} bit", ""),
        ("SFDR", f"{r.sfdr_db:.1f} dBc", eng(r.sfdr_freq, "Hz")),
    ])

    if limit is not None:
        ok = r.thd_f_pct <= limit
        lay.need(26)
        lay.y -= 4
        colour = GOOD if ok else BAD
        doc.rect(lay.left, lay.y - 18, lay.right - lay.left, 20,
                 fill=(0.95, 0.98, 0.95) if ok else (0.99, 0.94, 0.94),
                 stroke=colour, width=0.6, radius=4)
        doc.text(lay.left + 9, lay.y - 12,
                 t("report.limit_line", limit=f"{limit:g}",
                   verdict=t("verdict.pass") if ok else t("verdict.fail"),
                   measured=f"{r.thd_f_pct:.5f}"),
                 BODY + 0.6, bold=True, rgb=colour)
        lay.y -= 26

    # -- charts ----------------------------------------------------------
    lay.gap(14)
    _spectrum_chart(doc, lay, r)
    lay.gap(14)
    _wave_chart(doc, lay, r, volts)

    # -- conditions ------------------------------------------------------
    lay.heading(t("report.conditions"))
    rows = []
    if meta.get("channel"):
        rows.append((t("report.channel"), t(
            "report.channel_value", ch=meta["channel"],
            coupling=meta.get("ch_coupling", "?"),
            bwlimit=meta.get("ch_bwlimit", "?"),
            probe=f"{meta.get('ch_probe', 1)}",
            vdiv=eng(meta.get("ch_scale_v_div"), "V"))))
        rows.append((t("report.acquisition"), t(
            "report.acquisition_value", type=meta.get("acq_type", "?"),
            averages=meta.get("acq_averages", "-"),
            format=meta.get("format", "?"))))
    rows += [
        (t("report.record"), t(
            "report.record_value", points=f"{r.n:,}", rate=eng(r.fs, "Sa/s"),
            duration=eng(r.duration, "s"), cycles=f"{r.cycles:.1f}")),
        (t("report.resolution"), t(
            "report.resolution_value", bin=eng(r.bin_hz, "Hz"),
            window=r.window, low=eng(r.band[0], "Hz"),
            high=eng(r.band[1], "Hz"))),
        (t("report.noise"), f"{eng(r.noise_vrms, 'Vrms')}  "
                            f"({eng(r.noise_density, 'V/rtHz')})"),
        ("THD (R)", f"{r.thd_r_pct:.5f} %"),
        ("DC / Vpp / crest", f"{eng(r.dc, 'V')} / {eng(r.vpp, 'V')} / "
                             f"{r.crest:.3f}"),
    ]
    if meta.get("source_file"):
        rows.insert(0, (t("pdf.source_file"), meta["source_file"]))
    if meta.get("transfer_recoveries") or meta.get("reconnects"):
        rows.append((t("pdf.link_health"), t(
            "pdf.link_health_value",
            recoveries=meta.get("transfer_recoveries", 0),
            reconnects=meta.get("reconnects", 0))))
    _pairs(doc, lay, rows)

    if r.fit:
        lay.heading(t("report.distortion_fit",
                      samples=f"{r.fit['samples_used']:,}",
                      harmonics=r.fit["n_harmonics"]))
        _pairs(doc, lay, [
            ("f0", eng(r.fit["f0"], "Hz", 9)),
            ("THD (F)", f"{r.fit['thd_f_pct']:.5f} %   "
                        f"({r.fit['thd_f_db']:.2f} dB)"),
            ("THD+N (F)", f"{r.fit['thdn_f_pct']:.5f} %   "
                          f"({r.fit['thdn_f_db']:.2f} dB)"),
            ("SINAD / ENOB", f"{r.fit['sinad_db']:.2f} dB / "
                             f"{r.fit['enob']:.2f} bit"),
            (t("pdf.residual"), eng(r.fit["residual_rms"], "Vrms")),
        ])

    # -- harmonic table --------------------------------------------------
    lay.heading(t("report.harmonic_table"))
    head = [t("col.order"), t("col.frequency"), t("col.vrms"), t("col.dbc"),
            t("col.percent"), t("col.phase"), t("col.note")]
    rows = [["1", eng(r.f0, "Hz"), eng(r.v1_rms, "V"), "0.00", "100.0000",
             "0.0", t("report.fundamental_short")]]
    colors = [FUND]
    fitv = r.fit["harmonic_vrms"] if r.fit else None
    for h in r.harmonics:
        note = []
        if h.folded:
            note.append(t("note.folded"))
        if h.excluded:
            note.append(t("note.excluded"))
        if fitv and h.order - 1 < len(fitv) and r.v1_rms > 0 and not note:
            fv = fitv[h.order - 1]
            if fv > 0:
                note.append(f"fit {20 * math.log10(fv / r.v1_rms):.1f} dBc")
        rows.append([str(h.order), eng(h.freq, "Hz"), eng(h.vrms, "V"),
                     f"{h.dbc:.2f}", f"{h.percent:.4f}",
                     f"{h.phase_deg:.1f}", " ".join(note)])
        colors.append(MUTED if h.excluded else INK)
    _table(doc, lay, head, rows, [24, 66, 66, 50, 56, 48, 100],
           ["right", "right", "right", "right", "right", "right", "left"],
           colors)

    if r.spurs:
        lay.heading(t("report.largest_spurs"))
        _table(doc, lay,
               [t("col.frequency"), t("col.vrms"), t("col.dbc")],
               [[eng(s.freq, "Hz"), eng(s.vrms, "V"), f"{s.dbc:.2f}"]
                for s in r.spurs],
               [90, 90, 70], ["right", "right", "right"], stretch=False)

    if r.warnings:
        lay.heading(t("report.warnings"))
        for warn in r.warnings:
            for chunk in _wrap(doc, "! " + str(warn), BODY,
                               lay.right - lay.left - 10):
                lay.need(12)
                doc.text(lay.left + 4, lay.y - 8, chunk, BODY, rgb=BAD)
                lay.y -= 10.5
            lay.y -= 3

    doc.save(path)
    return path


def _wrap(doc: PdfDocument, text: str, size: float, width: float) -> list[str]:
    words = str(text).split()
    out, cur = [], ""
    for word in words:
        trial = (cur + " " + word).strip()
        if cur and doc.text_width(trial, size) > width:
            out.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        out.append(cur)
    return out or [""]


def font_status() -> dict:
    """What the PDF will use for text -- shown in diagnostics."""
    reg = find_font()
    return {
        "unicode_font": reg,
        "bold_font": find_font(bold=True),
        "fallback": None if reg else "Courier (base-14, ASCII only)",
        "language": current_meta().get("code", "en"),
    }
