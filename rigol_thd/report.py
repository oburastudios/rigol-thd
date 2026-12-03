"""Reporting of results as text, CSV, JSON, HTML and PDF.

Every label goes through :func:`rigol_thd.i18n.t`, so the same measurement
can be written out in any installed language.  Column widths are computed
from the translated labels rather than hard-coded, which keeps the text
report aligned whatever the language does to word lengths.
"""
from __future__ import annotations

import base64
import csv
import json
import math
import os
import time

import numpy as np

from .analysis import ThdResult
from .i18n import t


def _f(x, unit="", nd=6):
    if x is None:
        return "-"
    try:
        x = float(x)
    except (TypeError, ValueError):
        return str(x)
    if not math.isfinite(x):
        return "inf" if x > 0 else ("-inf" if x < 0 else "nan")
    return f"{x:.{nd}g}{unit}"


def eng(x: float, unit: str = "", nd: int = 4) -> str:
    """Engineering notation: 1.234 kHz, 850 uV ..."""
    if x is None:
        return "-"
    try:
        x = float(x)
    except (TypeError, ValueError):
        return str(x)
    if not math.isfinite(x):
        return "inf" if x > 0 else ("-inf" if x < 0 else "nan")
    if x == 0:
        return f"0 {unit}".strip()
    pref = {-18: "a", -15: "f", -12: "p", -9: "n", -6: "u", -3: "m", 0: "",
            3: "k", 6: "M", 9: "G", 12: "T"}
    e = int(math.floor(math.log10(abs(x)) / 3.0) * 3)
    e = max(-18, min(12, e))
    return f"{x / 10 ** e:.{nd}g} {pref[e]}{unit}".strip()


def _pad(labels: list[str]) -> int:
    """Column width that fits every translated label."""
    return max((len(s) for s in labels), default=10)


# --------------------------------------------------------------------------

def acquisition_text(meta: dict) -> str:
    """The acquisition line, with the averages only where they mean one.

    An MSO5000 keeps its ``:ACQuire:AVERages`` setting whatever the mode is,
    so printing "averages=2" beside HRES read as if the data had been
    averaged twice -- while HRES does not average acquisitions at all.
    """
    atype = str(meta.get("acq_type", "?"))
    fmt = meta.get("format", "?")
    if atype.upper().lstrip(":").startswith("AVER"):
        return t("report.acquisition_value", type=atype,
                 averages=_f(meta.get("acq_averages"), "", 3), format=fmt)
    return t("report.acquisition_value_plain", type=atype, format=fmt)


def format_text(r: ThdResult, meta: dict | None = None, *,
                limit: float | None = None, width: int = 78) -> str:
    meta = meta or {}
    lines: list[str] = []
    add = lines.append
    bar = "=" * width

    head = t("report.title")
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    add(bar)
    add(("  " + head).ljust(max(width - len(stamp), len(head) + 3)) + stamp)
    add(bar)

    hdr = [t("report.device"), t("report.channel"), t("report.acquisition"),
           t("report.record"), t("report.resolution")]
    w = _pad(hdr)
    dev = meta.get("idn", "")
    if dev:
        add(f"  {hdr[0]:<{w}} : {dev}")
    if meta.get("channel"):
        add(f"  {hdr[1]:<{w}} : " + t(
            "report.channel_value",
            ch=meta["channel"], coupling=meta.get("ch_coupling", "?"),
            bwlimit=meta.get("ch_bwlimit", "?"),
            probe=_f(meta.get("ch_probe"), "", 3),
            vdiv=eng(meta.get("ch_scale_v_div"), "V")))
        add(f"  {hdr[2]:<{w}} : " + acquisition_text(meta))
    add(f"  {hdr[3]:<{w}} : " + t(
        "report.record_value", points=r.n, rate=eng(r.fs, "Sa/s"),
        duration=eng(r.duration, "s"), cycles=f"{r.cycles:.1f}"))
    add(f"  {hdr[4]:<{w}} : " + t(
        "report.resolution_value", bin=eng(r.bin_hz, "Hz"), window=r.window,
        low=eng(r.band[0], "Hz"), high=eng(r.band[1], "Hz")))
    add("-" * width)

    add("  " + t("report.fundamental"))
    lab = ["f0", "V1", "DC", t("report.vpp_vrms")]
    w = _pad(lab)
    add(f"    {lab[0]:<{w}}  {eng(r.f0, 'Hz', 8)}")
    add(f"    {lab[1]:<{w}}  {eng(r.v1_rms, 'Vrms')}   ({eng(r.v1_pk, 'Vpk')})")
    add(f"    {lab[2]:<{w}}  {eng(r.dc, 'V')}")
    add(f"    {lab[3]:<{w}}  {eng(r.vpp, 'V')} / {eng(r.vrms_ac_time, 'Vrms')}"
        f"   crest={_f(r.crest, '', 4)}")
    add("")

    add("  " + t("report.distortion_fft"))
    lab = ["THD   (F)", "THD   (R)", "THD+N (F)", "SINAD", "SNR", "ENOB",
           "SFDR", t("report.noise")]
    w = _pad(lab)
    add(f"    {lab[0]:<{w}} {r.thd_f_pct:10.5f} %    {r.thd_f_db:8.2f} dB")
    add(f"    {lab[1]:<{w}} {r.thd_r_pct:10.5f} %")
    add(f"    {lab[2]:<{w}} {r.thdn_f_pct:10.5f} %    {r.thdn_f_db:8.2f} dB")
    add(f"    {lab[3]:<{w}} {r.sinad_db:10.2f} dB")
    add(f"    {lab[4]:<{w}} {r.snr_db:10.2f} dB   ({t('report.snr_note')})")
    add(f"    {lab[5]:<{w}} {r.enob:10.2f} bit")
    add(f"    {lab[6]:<{w}} {r.sfdr_db:10.2f} dBc  @ {eng(r.sfdr_freq, 'Hz')}")
    add(f"    {lab[7]:<{w}} {eng(r.noise_vrms, 'Vrms')}  "
        f"({eng(r.noise_density, 'V/rtHz')})")
    if r.worst:
        add(f"    {t('report.worst_harmonic')} H{r.worst.order} "
            f"@ {eng(r.worst.freq, 'Hz')}  {r.worst.dbc:.2f} dBc")

    if r.fit:
        fit = r.fit
        add("")
        add("  " + t("report.distortion_fit", samples=fit["samples_used"],
                     harmonics=fit["n_harmonics"]))
        lab = ["f0", "THD   (F)", "THD+N (F)", "SINAD", "SNR"]
        w = _pad(lab)
        add(f"    {lab[0]:<{w}} {eng(fit['f0'], 'Hz', 9)}")
        add(f"    {lab[1]:<{w}} {fit['thd_f_pct']:10.5f} %    "
            f"{fit['thd_f_db']:8.2f} dB")
        add(f"    {lab[2]:<{w}} {fit['thdn_f_pct']:10.5f} %    "
            f"{fit['thdn_f_db']:8.2f} dB")
        add(f"    {lab[3]:<{w}} {fit['sinad_db']:10.2f} dB"
            f"      ENOB {fit['enob']:.2f} bit")
        add(f"    {lab[4]:<{w}} {fit['snr_db']:10.2f} dB   "
            + t("report.residual_note",
                residual=eng(fit["residual_rms"], "Vrms")))

    add("-" * width)
    add("  " + t("report.harmonic_table"))
    add("    " + t("col.order").rjust(2) + "  "
        + t("col.frequency").rjust(11) + "  " + t("col.vrms").rjust(11) + "  "
        + t("col.dbc").rjust(9) + "  " + t("col.percent").rjust(8) + "  "
        + t("col.phase").rjust(8) + "  " + t("col.note"))
    add("    " + "-" * (width - 6))
    add(f"    {1:<2} {eng(r.f0, 'Hz'):>12}  {eng(r.v1_rms, 'V'):>11}"
        f"  {0.0:9.2f}  {100.0:8.3f}  {0.0:8.1f}")
    fitv = r.fit["harmonic_vrms"] if r.fit else None
    for h in r.harmonics:
        note = []
        if h.folded:
            note.append(t("note.folded"))
        if h.excluded:
            note.append(t("note.excluded"))
        extra = ""
        if fitv and h.order - 1 < len(fitv) and r.v1_rms > 0:
            fv = fitv[h.order - 1]
            fd = 20 * math.log10(fv / r.v1_rms) if fv > 0 else float("-inf")
            extra = f"  fit {fd:7.2f} dBc"
        add(f"    {h.order:<2} {eng(h.freq, 'Hz'):>12}  {eng(h.vrms, 'V'):>11}"
            f"  {h.dbc:9.2f}  {h.percent:8.4f}  {h.phase_deg:8.1f}"
            f"  {' '.join(note)}{extra}")

    if r.spurs:
        add("")
        add("  " + t("report.largest_peaks"))
        for s in r.spurs[:6]:
            add(f"      {eng(s.freq, 'Hz'):>12}  {eng(s.vrms, 'V'):>11}"
                f"  {s.dbc:9.2f} dBc")

    if limit is not None:
        ok = r.thd_f_pct <= limit
        add("-" * width)
        add("  " + t("report.limit_line", limit=f"{limit:g}",
                     verdict=t("verdict.pass") if ok else t("verdict.fail"),
                     measured=f"{r.thd_f_pct:.5f}"))

    if r.warnings:
        add("-" * width)
        add("  " + t("report.warnings"))
        for warn in r.warnings:
            add(f"    ! {warn}")
    add(bar)
    return "\n".join(lines)


# --------------------------------------------------------------------------
def write_json(r: ThdResult, path: str, meta: dict | None = None,
               spectrum: bool = False) -> str:
    payload = {"measurement": r.to_dict(spectrum=spectrum),
               "instrument": _clean(meta or {})}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False, default=_default)
    return path


def _default(o):
    if isinstance(o, (np.floating, np.integer)):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    return str(o)


def _clean(d: dict) -> dict:
    return {k: (v.tolist() if isinstance(v, np.ndarray) else v)
            for k, v in d.items()}


def write_csv(r: ThdResult, path: str, meta: dict | None = None) -> str:
    """Machine-readable CSV.

    Field names stay in English whatever the interface language is, so a
    spreadsheet or script written against one machine keeps working on a
    differently configured one.
    """
    meta = meta or {}
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["# rigol-thd measurement report",
                    time.strftime("%Y-%m-%d %H:%M:%S")])
        w.writerow([])
        w.writerow(["parameter", "value", "unit"])
        rows = [
            ("device", meta.get("idn", ""), ""),
            ("channel", meta.get("channel", ""), ""),
            ("acq_type", meta.get("acq_type", ""), ""),
            ("f0", r.f0, "Hz"),
            ("V1", r.v1_rms, "Vrms"),
            ("DC", r.dc, "V"),
            ("Vpp", r.vpp, "V"),
            ("Vrms_ac", r.vrms_ac_time, "Vrms"),
            ("crest", r.crest, ""),
            ("THD_F", r.thd_f_pct, "%"),
            ("THD_F_dB", r.thd_f_db, "dB"),
            ("THD_R", r.thd_r_pct, "%"),
            ("THDN_F", r.thdn_f_pct, "%"),
            ("SINAD", r.sinad_db, "dB"),
            ("SNR", r.snr_db, "dB"),
            ("ENOB", r.enob, "bit"),
            ("SFDR", r.sfdr_db, "dBc"),
            ("SFDR_f", r.sfdr_freq, "Hz"),
            ("noise", r.noise_vrms, "Vrms"),
            ("noise_density", r.noise_density, "V/rtHz"),
            ("sample_rate", r.fs, "Sa/s"),
            ("points", r.n, ""),
            ("duration", r.duration, "s"),
            ("cycles", r.cycles, ""),
            ("window", r.window, ""),
            ("transfer_recoveries", meta.get("transfer_recoveries", 0), ""),
            ("reconnects", meta.get("reconnects", 0), ""),
            ("band_low", r.band[0], "Hz"),
            ("band_high", r.band[1], "Hz"),
        ]
        if r.fit:
            rows += [("fit_f0", r.fit["f0"], "Hz"),
                     ("fit_THD_F", r.fit["thd_f_pct"], "%"),
                     ("fit_THDN_F", r.fit["thdn_f_pct"], "%"),
                     ("fit_SINAD", r.fit["sinad_db"], "dB"),
                     ("fit_residual", r.fit["residual_rms"], "Vrms")]
        for row in rows:
            w.writerow(row)
        w.writerow([])
        w.writerow(["harmonic", "freq_Hz", "Vrms", "dBc", "percent",
                    "phase_deg", "folded", "excluded", "fit_Vrms"])
        fitv = r.fit["harmonic_vrms"] if r.fit else []
        w.writerow([1, r.f0, r.v1_rms, 0.0, 100.0, 0.0, False, False,
                    fitv[0] if fitv else ""])
        for h in r.harmonics:
            fv = fitv[h.order - 1] if len(fitv) >= h.order else ""
            w.writerow([h.order, h.freq, h.vrms, h.dbc, h.percent,
                        h.phase_deg, h.folded, h.excluded, fv])
        if r.spurs:
            w.writerow([])
            w.writerow(["spur_freq_Hz", "Vrms", "dBc"])
            for s in r.spurs:
                w.writerow([s.freq, s.vrms, s.dbc])
        if r.warnings:
            w.writerow([])
            w.writerow(["warnings"])
            for warn in r.warnings:
                w.writerow([warn])
    return path


def write_waveform_csv(path: str, fs: float, v: np.ndarray,
                       decimate: int = 1) -> str:
    v = np.asarray(v)[::max(1, int(decimate))]
    t_axis = np.arange(v.size) / (fs / max(1, int(decimate)))
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["time_s", "volt"])
        for ti, vi in zip(t_axis, v):
            w.writerow([f"{ti:.12g}", f"{vi:.9g}"])
    return path


def write_spectrum_csv(path: str, r: ThdResult,
                       fmax: float | None = None) -> str:
    if not r.spectrum:
        raise ValueError(t("err.no_spectrum"))
    f = np.asarray(r.spectrum["f"])
    vr = np.asarray(r.spectrum["vrms"])
    if fmax:
        m = f <= fmax
        f, vr = f[m], vr[m]
    ref = r.v1_rms if r.v1_rms > 0 else 1.0
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["freq_Hz", "Vrms", "dBc"])
        for fi, vi in zip(f, vr):
            dbc = 20 * math.log10(vi / ref) if vi > 0 else -400.0
            w.writerow([f"{fi:.9g}", f"{vi:.6g}", f"{dbc:.3f}"])
    return path


# --------------------------------------------------------------------------
_HTML = """<!doctype html>
<html lang="{lang}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>
 :root{{--bg:#fff;--fg:#1a1a1a;--mut:#666;--line:#e2e2e2;--acc:#0b63c4;
        --ok:#107a43;--bad:#b3261e;--card:#fafafa}}
 @media(prefers-color-scheme:dark){{:root:not([data-theme=light]){{
   --bg:#15171a;--fg:#e8e8e8;--mut:#9aa0a6;--line:#2c2f34;--acc:#5aa9f8;
   --ok:#5bd68f;--bad:#ff8a80;--card:#1c1f23}}}}
 body{{margin:0;padding:24px 16px;background:var(--bg);color:var(--fg);
   font:15px/1.55 ui-sans-serif,system-ui,'Segoe UI',Roboto,sans-serif}}
 main{{max-width:960px;margin:0 auto}}
 h1{{font-size:1.5rem;margin:0 0 4px}}
 .sub{{color:var(--mut);font-size:.85rem;margin-bottom:20px}}
 .grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));
   gap:10px;margin:18px 0}}
 .kpi{{background:var(--card);border:1px solid var(--line);border-radius:10px;
   padding:12px 14px}}
 .kpi b{{display:block;font-size:1.35rem;font-variant-numeric:tabular-nums}}
 .kpi span{{color:var(--mut);font-size:.78rem;display:block;
   font-variant-numeric:tabular-nums}}
 .kpi span:first-child{{font-size:.75rem;text-transform:uppercase;
   letter-spacing:.04em}}
 table{{border-collapse:collapse;width:100%;font-size:.88rem;margin:10px 0 22px}}
 th,td{{padding:6px 8px;border-bottom:1px solid var(--line);text-align:right;
   font-variant-numeric:tabular-nums}}
 th:first-child,td:first-child{{text-align:left}}
 thead th{{color:var(--mut);font-weight:600;font-size:.78rem;
   text-transform:uppercase;letter-spacing:.04em}}
 h2{{font-size:1rem;margin:26px 0 6px;color:var(--acc)}}
 img{{max-width:100%;border:1px solid var(--line);border-radius:10px}}
 .warn{{background:var(--card);border-left:3px solid var(--bad);
   padding:8px 12px;margin:6px 0;border-radius:4px;font-size:.88rem}}
 .pass{{color:var(--ok);font-weight:600}} .fail{{color:var(--bad);font-weight:600}}
 pre{{background:var(--card);border:1px solid var(--line);border-radius:8px;
   padding:12px;overflow:auto;font-size:.8rem}}
</style></head><body><main>
<h1>{heading}</h1>
<div class="sub">{subtitle}</div>
{kpis}
{limit}
<h2>{h_harmonics}</h2>
{table}
{spurs}
{image}
<h2>{h_conditions}</h2>
{cond}
{warn}
</main></body></html>
"""


def write_html(r: ThdResult, path: str, meta: dict | None = None,
               png_path: str | None = None, limit: float | None = None) -> str:
    from .i18n import current
    meta = meta or {}
    kpi = [
        ("THD (F)", f"{r.thd_f_pct:.4f} %", f"{r.thd_f_db:.1f} dB"),
        ("THD+N (F)", f"{r.thdn_f_pct:.4f} %", f"{r.thdn_f_db:.1f} dB"),
        ("f0", eng(r.f0, "Hz", 7), ""),
        ("V1", eng(r.v1_rms, "Vrms"), eng(r.v1_pk, "Vpk")),
        ("SINAD", f"{r.sinad_db:.1f} dB", ""),
        ("SNR", f"{r.snr_db:.1f} dB", ""),
        ("ENOB", f"{r.enob:.2f} bit", ""),
        ("SFDR", f"{r.sfdr_db:.1f} dBc", eng(r.sfdr_freq, "Hz")),
    ]
    kpis = '<div class="grid">' + "".join(
        f'<div class="kpi"><span>{k}</span><b>{v}</b>'
        f'<span>{s}</span></div>' for k, v, s in kpi) + "</div>"

    rows = [f"<tr><td>1 ({t('report.fundamental_short')})</td>"
            f"<td>{eng(r.f0, 'Hz')}</td>"
            f"<td>{eng(r.v1_rms, 'V')}</td><td>0.00</td><td>100.000</td>"
            f"<td>0.0</td><td></td></tr>"]
    for h in r.harmonics:
        note = (t("note.folded") if h.folded
                else (t("note.excluded") if h.excluded else ""))
        rows.append(
            f"<tr><td>{h.order}</td><td>{eng(h.freq, 'Hz')}</td>"
            f"<td>{eng(h.vrms, 'V')}</td><td>{h.dbc:.2f}</td>"
            f"<td>{h.percent:.4f}</td><td>{h.phase_deg:.1f}</td>"
            f"<td>{note}</td></tr>")
    table = (f"<table><thead><tr><th>{t('col.harmonic')}</th>"
             f"<th>{t('col.frequency')}</th><th>{t('col.vrms')}</th>"
             f"<th>{t('col.dbc')}</th><th>{t('col.percent')}</th>"
             f"<th>{t('col.phase')}</th><th>{t('col.note')}</th></tr></thead>"
             "<tbody>" + "".join(rows) + "</tbody></table>")

    spurs = ""
    if r.spurs:
        sr = "".join(f"<tr><td>{eng(s.freq, 'Hz')}</td>"
                     f"<td>{eng(s.vrms, 'V')}</td><td>{s.dbc:.2f}</td></tr>"
                     for s in r.spurs)
        spurs = (f"<h2>{t('report.largest_spurs')}</h2><table><thead><tr>"
                 f"<th>{t('col.frequency')}</th><th>{t('col.vrms')}</th>"
                 f"<th>{t('col.dbc')}</th></tr></thead><tbody>"
                 + sr + "</tbody></table>")

    image = ""
    if png_path and os.path.exists(png_path):
        with open(png_path, "rb") as fh:
            b64 = base64.b64encode(fh.read()).decode("ascii")
        image = (f'<h2>{t("report.charts")}</h2>'
                 f'<img alt="{t("report.spectrum")}" '
                 f'src="data:image/png;base64,{b64}">')

    cond_rows = [
        (t("report.device"), meta.get("idn", "-")),
        (t("report.channel"),
         f"CH{meta.get('channel', '?')} / {meta.get('ch_coupling', '?')} "
         f"/ BW {meta.get('ch_bwlimit', '?')} / "
         f"{eng(meta.get('ch_scale_v_div'), 'V')}/div"),
        (t("report.acquisition"), acquisition_text(meta)),
        (t("report.record"),
         t("report.record_value", points=r.n, rate=eng(r.fs, "Sa/s"),
           duration=eng(r.duration, "s"), cycles=f"{r.cycles:.1f}")),
        (t("report.resolution"),
         t("report.resolution_short", bin=eng(r.bin_hz, "Hz"),
           window=r.window)),
        (t("report.band"),
         f"{eng(r.band[0], 'Hz')} - {eng(r.band[1], 'Hz')}"),
        (t("report.noise"),
         f"{eng(r.noise_vrms, 'Vrms')} ({eng(r.noise_density, 'V/rtHz')})"),
    ]
    if r.fit:
        cond_rows.append((t("report.sine_fit"), t(
            "report.sine_fit_value",
            thd=f"{r.fit['thd_f_pct']:.5f}",
            thdn=f"{r.fit['thdn_f_pct']:.5f}",
            f0=eng(r.fit["f0"], "Hz", 9),
            samples=r.fit["samples_used"])))
    cond = ("<table><tbody>" + "".join(
        f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in cond_rows)
        + "</tbody></table>")

    warn = ""
    if r.warnings:
        warn = f"<h2>{t('report.warnings')}</h2>" + "".join(
            f'<div class="warn">{w}</div>' for w in r.warnings)

    lim = ""
    if limit is not None:
        ok = r.thd_f_pct <= limit
        cls = "pass" if ok else "fail"
        txt = t("verdict.pass") if ok else t("verdict.fail")
        lim = (f'<p>{t("report.limit_html", limit=f"{limit:g}")} &rarr; '
               f'<span class="{cls}">{txt}</span> '
               f'({t("report.measured", value=f"{r.thd_f_pct:.5f}")})</p>')

    html = _HTML.format(
        lang=current(),
        title=t("report.html_title", f0=eng(r.f0, "Hz")),
        heading=t("report.title"),
        subtitle=f"{meta.get('model', meta.get('idn', '-'))} &middot; "
                 f"{meta.get('timestamp', time.strftime('%Y-%m-%d %H:%M:%S'))}",
        h_harmonics=t("report.harmonics"),
        h_conditions=t("report.conditions"),
        kpis=kpis, table=table, spurs=spurs, image=image, cond=cond,
        warn=warn, limit=lim)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(html)
    return path


def write_pdf(r: ThdResult, path: str, meta: dict | None = None,
              volts=None, limit: float | None = None) -> str:
    """PDF report.  See :mod:`rigol_thd.pdfreport` for the writer itself."""
    from .pdfreport import build_pdf
    return build_pdf(r, path, meta=meta, volts=volts, limit=limit)


# --------------------------------------------------------------------------
TREND_FIELDS = ["timestamp", "f0_hz", "v1_rms", "thd_f_pct", "thd_f_db",
                "thd_r_pct", "thdn_f_pct", "sinad_db", "snr_db", "enob_bits",
                "sfdr_db", "dc_v", "vpp", "noise_vrms", "fit_thd_f_pct"]


def append_trend(path: str, r: ThdResult) -> str:
    new = not os.path.exists(path) or os.path.getsize(path) == 0
    with open(path, "a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(TREND_FIELDS)
        w.writerow([
            time.strftime("%Y-%m-%d %H:%M:%S"),
            f"{r.f0:.9g}", f"{r.v1_rms:.9g}", f"{r.thd_f_pct:.6g}",
            f"{r.thd_f_db:.6g}", f"{r.thd_r_pct:.6g}", f"{r.thdn_f_pct:.6g}",
            f"{r.sinad_db:.6g}", f"{r.snr_db:.6g}", f"{r.enob:.4g}",
            f"{r.sfdr_db:.6g}", f"{r.dc:.6g}", f"{r.vpp:.6g}",
            f"{r.noise_vrms:.6g}",
            f"{r.fit['thd_f_pct']:.6g}" if r.fit else "",
        ])
    return path
