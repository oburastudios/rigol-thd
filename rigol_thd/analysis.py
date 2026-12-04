"""Harmonic distortion analysis: THD, THD+N, SINAD, SNR, ENOB, SFDR.

Two independent methods:
  1) Windowed FFT plus main-lobe cluster summation (leakage tolerant)
  2) Least-squares harmonic sine fit in the time domain (completely free
     of leakage, far more accurate on short records)

Needs nothing but numpy.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from .i18n import t

# Window name -> main-lobe half width, in bins
_WINDOWS = {
    "rect": 1,
    "hann": 2,
    "hamming": 2,
    "blackman": 3,
    "blackmanharris": 4,
    "flattop": 5,
    "kaiser": 5,
}

DEFAULT_WINDOW = "blackmanharris"


def available_windows() -> list[str]:
    return sorted(_WINDOWS)


def make_window(name: str, n: int, beta: float = 12.0) -> np.ndarray:
    """Build a periodic (DFT-symmetric) window."""
    name = name.lower()
    k = np.arange(n, dtype=np.float64)
    th = 2.0 * np.pi * k / n
    if name in ("rect", "rectangular", "none"):
        return np.ones(n)
    if name == "hann":
        return 0.5 - 0.5 * np.cos(th)
    if name == "hamming":
        return 0.54 - 0.46 * np.cos(th)
    if name == "blackman":
        return 0.42 - 0.5 * np.cos(th) + 0.08 * np.cos(2 * th)
    if name in ("blackmanharris", "bh", "bh4"):
        a = (0.35875, 0.48829, 0.14128, 0.01168)
        return (a[0] - a[1] * np.cos(th) + a[2] * np.cos(2 * th)
                - a[3] * np.cos(3 * th))
    if name in ("flattop", "ft"):
        a = (0.21557895, 0.41663158, 0.277263158, 0.083578947, 0.006947368)
        return (a[0] - a[1] * np.cos(th) + a[2] * np.cos(2 * th)
                - a[3] * np.cos(3 * th) + a[4] * np.cos(4 * th))
    if name == "kaiser":
        return np.kaiser(n, beta)
    raise ValueError(t("err.unknown_window", name=name,
                       options=", ".join(available_windows())))


def _db(ratio: float) -> float:
    return (-np.inf if (not math.isfinite(ratio) or ratio <= 0)
            else 20.0 * math.log10(ratio))


def _pct(ratio: float) -> float:
    return 100.0 * ratio if math.isfinite(ratio) else float("nan")


# --------------------------------------------------------------------------
@dataclass
class Harmonic:
    order: int
    freq: float
    vrms: float
    dbc: float
    percent: float
    phase_deg: float
    folded: bool = False          # was above Nyquist and aliased back
    excluded: bool = False        # left out of the THD sum

    def as_row(self) -> tuple:
        return (self.order, self.freq, self.vrms, self.dbc, self.percent,
                self.phase_deg, self.folded, self.excluded)


@dataclass
class Spur:
    freq: float
    vrms: float
    dbc: float


@dataclass
class ThdResult:
    # record
    fs: float
    n: int
    duration: float
    cycles: float
    window: str
    band: tuple[float, float]
    bin_hz: float
    # fundamental
    f0: float
    v1_rms: float
    v1_pk: float
    dc: float
    # overall amplitude
    vrms_total: float
    vrms_ac_time: float
    vpp: float
    crest: float
    # distortion
    thd_f: float          # ratio, referred to the fundamental (IEEE THD_F)
    thd_r: float          # ratio, referred to the total RMS (THD_R)
    thdn_f: float         # THD+N, referred to the fundamental
    thdn_r: float
    sinad_db: float
    snr_db: float
    enob: float
    sfdr_db: float
    sfdr_freq: float
    noise_vrms: float
    noise_density: float  # V/sqrt(Hz)
    # detail
    harmonics: list[Harmonic] = field(default_factory=list)
    spurs: list[Spur] = field(default_factory=list)
    worst: Harmonic | None = None
    fit: dict | None = None
    warnings: list[str] = field(default_factory=list)
    # the same findings as flags, for code that must not parse the
    # (translated) warnings: the level sweep leaves clipped points out
    clipped: bool = False
    adc_span: float | None = None     # share of the 8 vertical divisions
    spectrum: dict = field(default_factory=dict, repr=False)

    # -- derived views -------------------------------------------------
    @property
    def thd_f_pct(self) -> float: return _pct(self.thd_f)

    @property
    def thd_f_db(self) -> float: return _db(self.thd_f)

    @property
    def thd_r_pct(self) -> float: return _pct(self.thd_r)

    @property
    def thdn_f_pct(self) -> float: return _pct(self.thdn_f)

    @property
    def thdn_f_db(self) -> float: return _db(self.thdn_f)

    def to_dict(self, spectrum: bool = False) -> dict:
        out = {
            "f0_hz": self.f0,
            "v1_rms": self.v1_rms,
            "v1_peak": self.v1_pk,
            "dc_v": self.dc,
            "vrms_total": self.vrms_total,
            "vrms_ac_time": self.vrms_ac_time,
            "vpp": self.vpp,
            "crest_factor": self.crest,
            "thd_f_pct": self.thd_f_pct,
            "thd_f_db": self.thd_f_db,
            "thd_r_pct": self.thd_r_pct,
            "thdn_f_pct": self.thdn_f_pct,
            "thdn_f_db": self.thdn_f_db,
            "sinad_db": self.sinad_db,
            "snr_db": self.snr_db,
            "enob_bits": self.enob,
            "sfdr_db": self.sfdr_db,
            "sfdr_freq_hz": self.sfdr_freq,
            "noise_vrms": self.noise_vrms,
            "noise_density_v_rthz": self.noise_density,
            "sample_rate_hz": self.fs,
            "points": self.n,
            "duration_s": self.duration,
            "cycles": self.cycles,
            "window": self.window,
            "band_hz": list(self.band),
            "bin_hz": self.bin_hz,
            "harmonics": [
                {
                    "order": h.order, "freq_hz": h.freq, "vrms": h.vrms,
                    "dbc": h.dbc, "percent": h.percent,
                    "phase_deg": h.phase_deg, "folded": h.folded,
                    "excluded": h.excluded,
                }
                for h in self.harmonics
            ],
            "spurs": [{"freq_hz": s.freq, "vrms": s.vrms, "dbc": s.dbc}
                      for s in self.spurs],
            "fit": self.fit,
            "warnings": self.warnings,
        }
        if spectrum and self.spectrum:
            out["spectrum"] = {k: np.asarray(v).tolist()
                               for k, v in self.spectrum.items()}
        return out


# --------------------------------------------------------------------------
# Spectrum
# --------------------------------------------------------------------------
def power_spectrum(v: np.ndarray, fs: float, window: str = DEFAULT_WINDOW,
                   beta: float = 12.0):
    """One-sided spectrum carrying V_rms^2 per bin.

    The normalisation is chosen so that
      * the bins of a sine's main lobe sum to V_rms^2
      * the noise bins sum to the noise power
    (Parseval consistent, so no window ENBW correction is needed.)
    """
    x = np.asarray(v, dtype=np.float64)
    n = x.size - (x.size % 2)          # even length
    x = x[:n]
    w = make_window(window, n, beta)
    sw = w.sum()
    sw2 = (w * w).sum()
    X = np.fft.rfft(x * w)
    f = np.fft.rfftfreq(n, 1.0 / fs)
    P = 2.0 * np.abs(X) ** 2 / (n * sw2)
    P[0] = np.abs(X[0]) ** 2 / (n * sw2)
    P[-1] = np.abs(X[-1]) ** 2 / (n * sw2)
    enbw_bins = n * sw2 / (sw * sw)
    return f, P, X, dict(n=n, window=window, sum_w=sw, enbw_bins=enbw_bins,
                         bin_hz=fs / n, coherent_gain=sw / n)


def _cluster_indices(nbins: int, center_bin: int, hw: int) -> np.ndarray:
    lo = max(center_bin - hw, 0)
    hi = min(center_bin + hw, nbins - 1)
    return np.arange(lo, hi + 1)


def _centroid_freq(f: np.ndarray, P: np.ndarray, kpk: int, hw: int) -> float:
    """Power-weighted main-lobe centre, for sub-bin frequency resolution."""
    idx = _cluster_indices(P.size, kpk, hw)
    w = P[idx]
    tot = w.sum()
    if tot <= 0:
        return float(f[kpk])
    return float((f[idx] * w).sum() / tot)


# --------------------------------------------------------------------------
# Harmonic sine fit (time domain)
# --------------------------------------------------------------------------
def harmonic_sine_fit(x: np.ndarray, fs: float, f0: float, n_harm: int,
                      max_samples: int = 262_144, refine: bool = True,
                      span_bins: float = 0.5, rounds: int = 2) -> dict:
    """Least-squares fit of DC plus ``n_harm`` harmonics.

    Window leakage never enters the picture, so on short records and at
    very low distortion this gives a more accurate THD than the FFT.

    Three things are done for speed (on an old Raspberry Pi the difference
    is minutes):
      * the design matrix is built by complex exponentiation (one array
        multiply per harmonic instead of 2N trigonometric calls)
      * normal equations with Cholesky replace SVD-based lstsq; over many
        cycles the harmonic Gram matrix is nearly diagonal, so conditioning
        is not a problem (it falls back to lstsq if it ever is)
      * f0 is refined by parabolic search rather than golden section
        (~7 solves instead of ~26)
    """
    x = np.asarray(x, dtype=np.float64)
    n_use = min(x.size, int(max_samples))
    xs = np.ascontiguousarray(x[:n_use])
    n_harm = max(1, int(n_harm))
    # Keep harmonics above Nyquist out of the model
    n_harm = max(1, min(n_harm, int(math.floor((fs / 2) / f0 - 1e-9))))
    ncol = 2 * n_harm + 1
    xx = float(xs @ xs)
    idx = np.arange(n_use, dtype=np.float64)

    def design(f: float) -> np.ndarray:
        A = np.empty((n_use, ncol), dtype=np.float64)
        A[:, 0] = 1.0
        z = np.exp((2j * np.pi * f / fs) * idx)
        cur = z.copy()
        for k in range(1, n_harm + 1):
            A[:, 2 * k - 1] = cur.real          # cos(k w n)
            A[:, 2 * k] = cur.imag              # sin(k w n)
            if k < n_harm:
                cur *= z
        return A

    def solve(f: float):
        A = design(f)
        G = A.T @ A
        b = A.T @ xs
        try:
            c = np.linalg.solve(G, b)
        except np.linalg.LinAlgError:
            c, *_ = np.linalg.lstsq(A, xs, rcond=None)
        # ||x - Ac||^2 = x.x - 2 c.b + c.G.c  (no N-long residual needed)
        sse_ = xx - 2.0 * float(c @ b) + float(c @ (G @ c))
        return max(sse_, 0.0), c

    sse, coef = solve(f0)
    f_best = f0
    if refine and n_use > 16:
        df = fs / n_use
        step = span_bins * df
        for _ in range(max(1, int(rounds))):
            pts = [(f_best - step, None), (f_best, (sse, coef)),
                   (f_best + step, None)]
            vals = []
            for fv, cached in pts:
                s, c = cached if cached else solve(fv)
                vals.append((fv, s, c))
            # best sampled point
            fv, sse, coef = min(vals, key=lambda v: v[1])
            f_best = fv
            s1, s2, s3 = vals[0][1], vals[1][1], vals[2][1]
            den = s1 - 2.0 * s2 + s3
            if den > 0:                 # convex, so the vertex is meaningful
                delta = 0.5 * (s1 - s3) / den
                if abs(delta) < 1.0:
                    fq = vals[1][0] + delta * step
                    sq, cq = solve(fq)
                    if sq < sse:
                        sse, coef, f_best = sq, cq, fq
            step *= 0.25

    dc = float(coef[0])
    amps, phases = [], []
    for k in range(1, n_harm + 1):
        a_c, a_s = float(coef[2 * k - 1]), float(coef[2 * k])
        amps.append(math.hypot(a_c, a_s))
        phases.append(math.degrees(math.atan2(-a_s, a_c)))
    amps = np.asarray(amps)
    rms = amps / math.sqrt(2.0)
    v1 = rms[0]
    harm_power = float((rms[1:] ** 2).sum()) if rms.size > 1 else 0.0
    resid_rms = float(np.sqrt(sse / n_use)) if n_use else float("nan")
    thd_f = math.sqrt(harm_power) / v1 if v1 > 0 else float("nan")
    thd_r = (math.sqrt(harm_power) / math.sqrt(harm_power + v1 ** 2)
             if v1 > 0 else float("nan"))
    # The residual is everything outside the model (noise plus unmodelled
    # harmonics).  For a true THD+N the modelled harmonics go back in.
    thdn_power = harm_power + resid_rms ** 2
    thdn_f = math.sqrt(thdn_power) / v1 if v1 > 0 else float("nan")
    noise_only = resid_rms / v1 if v1 > 0 else float("nan")
    return {
        "f0": f_best,
        "n_harmonics": n_harm,
        "samples_used": n_use,
        "dc": dc,
        "v1_rms": v1,
        "harmonic_vrms": rms.tolist(),
        "harmonic_phase_deg": phases,
        "harmonic_dbc": [_db(r / v1) if v1 > 0 else float("nan") for r in rms],
        "thd_f": thd_f,
        "thd_f_pct": _pct(thd_f),
        "thd_f_db": _db(thd_f),
        "thd_r_pct": _pct(thd_r),
        "residual_rms": resid_rms,
        "noise_only_pct": _pct(noise_only),
        "noise_only_db": _db(noise_only),
        "thdn_f": thdn_f,
        "thdn_f_pct": _pct(thdn_f),
        "thdn_f_db": _db(thdn_f),
        "snr_db": _db(v1 / resid_rms) if resid_rms > 0 else float("inf"),
        "sinad_db": (_db(v1 / math.sqrt(thdn_power))
                     if thdn_power > 0 else float("inf")),
        "enob": ((_db(v1 / math.sqrt(thdn_power)) - 1.76) / 6.02
                 if thdn_power > 0 else float("inf")),
    }


# --------------------------------------------------------------------------
# Main analysis
# --------------------------------------------------------------------------
def parse_excludes(items) -> list[tuple[float, float]]:
    """Turn ``"F1:F2"`` strings into ``(low, high)`` pairs.

    The command line (``--exclude``) and the web interface use the same
    format.  A single string may separate bands with commas or spaces.
    """
    if not items:
        return []
    if isinstance(items, str):
        items = [tok for tok in items.replace(",", " ").split() if tok]
    out: list[tuple[float, float]] = []
    for it in items:
        txt = str(it).strip()
        if not txt:
            continue
        a, _, b = txt.partition(":")
        try:
            lo, hi = float(a), float(b)
        except ValueError:
            raise ValueError(t("err.band_format", got=txt)) from None
        if hi < lo:
            lo, hi = hi, lo
        out.append((lo, hi))
    return out




def _eng_hz(hz: float) -> str:
    """A frequency in the unit a reader expects, for the warnings."""
    if hz >= 1e6:
        return f"{hz / 1e6:.4g} MHz"
    if hz >= 1e3:
        return f"{hz / 1e3:.4g} kHz"
    return f"{hz:.4g} Hz"


def _flat_top_fraction(v: np.ndarray, band: float = 0.02) -> float:
    """How much of the record sits within `band` of its extremes.

    A clean sine spends 12.8 % of its samples within 2 % of its peaks; once
    the tops are flattened that climbs past 30 %.  It is the only clipping
    test that needs nothing from the instrument -- no code range, no offset
    convention -- so it catches a clipped waveform whatever the format.
    """
    if v.size < 16:
        return 0.0
    hi, lo = float(v.max()), float(v.min())
    amp = (hi - lo) / 2.0
    if amp <= 0.0:
        return 0.0
    edge = band * amp
    n = (int(np.count_nonzero(v >= hi - edge))
         + int(np.count_nonzero(v <= lo + edge)))
    return n / float(v.size)


def analyze(
    v: np.ndarray,
    fs: float,
    *,
    f0: float | None = None,
    max_harmonic: int = 20,
    window: str = DEFAULT_WINDOW,
    kaiser_beta: float = 12.0,
    hp: float | None = None,
    bw: float | None = None,
    exclude: list[tuple[float, float]] | None = None,
    search: tuple[float | None, float | None] = (None, None),
    sinefit: bool = True,
    sinefit_max: int = 262_144,
    n_spurs: int = 6,
    keep_spectrum: bool = True,
    meta: dict | None = None,
) -> ThdResult:
    """Extract harmonic distortion metrics from a waveform.

    v            : array of volts
    fs           : sample rate [Hz]
    f0           : fundamental; found from the spectrum when None
    max_harmonic : highest harmonic to include (2..max_harmonic)
    hp / bw      : measurement band limits [Hz] (e.g. 20 / 20000 for audio)
    exclude      : (f1, f2) bands kept out of the noise estimate (mains hum)
    """
    v = np.asarray(v, dtype=np.float64)
    if v.size < 64:
        raise ValueError(t("err.too_few_samples"))
    if not (math.isfinite(fs) and fs > 0):
        raise ValueError(t("err.invalid_sample_rate"))
    if not np.isfinite(v).all():
        # One NaN poisons the whole FFT, and the failure that follows
        # ("cannot convert float NaN to integer") says nothing useful.
        bad = int((~np.isfinite(v)).sum())
        raise ValueError(t("err.data_not_finite", n=bad, total=v.size))

    warnings: list[str] = []
    exclude = list(exclude or [])

    f, P, X, sp = power_spectrum(v, fs, window, kaiser_beta)
    n = sp["n"]
    df = sp["bin_hz"]
    hw = _WINDOWS[window.lower()] if window.lower() in _WINDOWS else 4
    nb = P.size
    vv = v[:n]

    band_lo = float(hp) if hp else 0.0
    band_hi = float(bw) if bw else fs / 2.0
    band_hi = min(band_hi, fs / 2.0)

    # -- locate the fundamental ----------------------------------------
    s_lo = search[0] if search[0] else max(band_lo, (hw + 2) * df)
    s_hi = search[1] if search[1] else band_hi
    sel = (f >= s_lo) & (f <= s_hi)
    if not sel.any():
        raise ValueError(t("err.no_bins_in_search_band"))
    if f0 is None or not math.isfinite(f0) or f0 <= 0:
        kpk = int(np.flatnonzero(sel)[np.argmax(P[sel])])
        f0 = _centroid_freq(f, P, kpk, hw)
    else:
        kpk = int(round(f0 / df))
        kpk = min(max(kpk, 1), nb - 1)
        f0 = _centroid_freq(f, P, kpk, hw)
    if f0 <= 0:
        raise ValueError(t("err.fundamental_not_found"))

    cycles = n * f0 / fs
    if cycles < 10:
        warnings.append(t("warn.few_cycles", cycles=f"{cycles:.1f}"))
    if f0 * max_harmonic > fs / 2:
        kmax_ok = int((fs / 2) / f0)
        warnings.append(t("warn.above_nyquist", order=kmax_ok + 1,
                          nyquist=f"{fs / 2:.4g}"))

    # Everything the harmonics need may fit under Nyquist and the record
    # still be sampled too slowly: whatever the signal carries above fs/2 --
    # a switching supply at 55 kHz, say -- folds back into the band and is
    # indistinguishable from distortion there.  An oscilloscope has no
    # anti-alias filter to stop it, so the only defence is sampling fast
    # enough to leave that content where it is.  Six times the highest
    # harmonic is what --oversample aims for; below four it is worth saying.
    f_top = min(f0 * max_harmonic, fs / 2)
    if f_top > 0 and fs / f_top < 4.0:
        warnings.append(t("warn.low_sample_rate",
                          ratio=f"{fs / f_top:.1f}",
                          fmax=_eng_hz(f_top), nyquist=_eng_hz(fs / 2)))

    # -- fundamental and harmonic clusters -----------------------------
    fund_idx = _cluster_indices(nb, int(round(f0 / df)), hw)
    v1_sq = float(P[fund_idx].sum())
    v1 = math.sqrt(max(v1_sq, 0.0))
    if v1 <= 0:
        raise ValueError(t("err.fundamental_zero"))
    # A flat line or pure noise still yields "a fundamental"; saying so is
    # more use than a THD figure computed from nothing.
    ac_rms = float(np.sqrt(np.mean((vv - vv.mean()) ** 2)))
    if ac_rms <= 0 or v1 < 0.05 * ac_rms:
        warnings.append(t("warn.no_fundamental",
                          percent=f"{(100.0 * v1 / ac_rms) if ac_rms > 0 else 0:.1f}"))
    kpk_f = int(fund_idx[np.argmax(P[fund_idx])])
    phase1 = math.degrees(np.angle(X[kpk_f]))

    dc_idx = _cluster_indices(nb, 0, hw + 1)   # DC and the very low end

    harmonics: list[Harmonic] = []
    used_idx = [fund_idx, dc_idx]
    harm_power = 0.0
    nyq = fs / 2.0
    for k in range(2, int(max_harmonic) + 1):
        fk_ideal = k * f0
        folded = False
        fk = fk_ideal
        if fk_ideal > nyq:
            # a harmonic up there aliases back into the band
            m = fk_ideal / fs
            fk = abs(fk_ideal - round(m) * fs)
            folded = True
        in_band = (fk >= band_lo) and (fk <= band_hi) and (fk > 0)
        kb = int(round(fk / df))
        kb = min(max(kb, 0), nb - 1)
        idx = _cluster_indices(nb, kb, hw)
        pk = float(P[idx].sum())
        vk = math.sqrt(max(pk, 0.0))
        kp = int(idx[np.argmax(P[idx])])
        ph = math.degrees(np.angle(X[kp]))
        rel = ((ph - k * phase1 + 180.0) % 360.0) - 180.0
        excluded = folded or not in_band
        h = Harmonic(order=k, freq=fk, vrms=vk,
                     dbc=_db(vk / v1), percent=_pct(vk / v1),
                     phase_deg=rel, folded=folded, excluded=excluded)
        harmonics.append(h)
        if not excluded:
            harm_power += pk
            used_idx.append(idx)

    thd_f = math.sqrt(harm_power) / v1
    thd_r = math.sqrt(harm_power) / math.sqrt(harm_power + v1_sq)

    # -- band mask and noise -------------------------------------------
    k_lo = max(int(math.ceil(band_lo / df)), hw + 2)
    k_hi = min(int(math.floor(band_hi / df)), nb - 1)
    if k_hi <= k_lo:
        raise ValueError(t("err.band_too_narrow"))
    in_band_mask = np.zeros(nb, dtype=bool)
    in_band_mask[k_lo:k_hi + 1] = True

    signal_mask = np.zeros(nb, dtype=bool)
    for idx in used_idx:
        signal_mask[idx] = True
    # harmonics outside the band are kept out of the noise estimate too
    for h in harmonics:
        kb = int(round(h.freq / df))
        if 0 <= kb < nb:
            signal_mask[_cluster_indices(nb, kb, hw)] = True
    for (a, b) in exclude:
        signal_mask[(f >= a) & (f <= b)] = True

    noise_mask = in_band_mask & ~signal_mask
    n_noise = int(noise_mask.sum())
    if n_noise < 16:
        warnings.append(t("warn.noise_bins"))
        dens = 0.0
    else:
        med = float(np.median(P[noise_mask]))
        dens = med / math.log(2.0)      # median -> mean for an exponential

    n_band = int(in_band_mask.sum())
    noise_power = dens * n_band
    noise_vrms = math.sqrt(max(noise_power, 0.0))
    noise_density = math.sqrt(dens / df) if dens > 0 and df > 0 else 0.0

    # -- THD+N (everything in band except DC and the fundamental) ------
    resid_mask = in_band_mask.copy()
    resid_mask[fund_idx] = False
    resid_mask[dc_idx[dc_idx < nb]] = False
    resid_power = float(P[resid_mask].sum())
    thdn_f = math.sqrt(max(resid_power, 0.0)) / v1
    vrms_band = math.sqrt(max(resid_power + v1_sq, 0.0))
    thdn_r = (math.sqrt(max(resid_power, 0.0)) / vrms_band
              if vrms_band > 0 else float("nan"))

    sinad_db = (_db(v1 / math.sqrt(resid_power))
                if resid_power > 0 else float("inf"))
    snr_db = _db(v1 / noise_vrms) if noise_vrms > 0 else float("inf")
    enob = (sinad_db - 1.76) / 6.02 if math.isfinite(sinad_db) else float("inf")

    # -- spur search (SFDR) --------------------------------------------
    spurs: list[Spur] = []
    work = np.where(in_band_mask, P, 0.0).copy()
    work[fund_idx] = 0.0
    work[dc_idx[dc_idx < nb]] = 0.0
    for _ in range(max(0, int(n_spurs))):
        kb = int(np.argmax(work))
        if work[kb] <= 0:
            break
        idx = _cluster_indices(nb, kb, hw)
        pwr = float(P[idx].sum())
        fc = _centroid_freq(f, P, kb, hw)
        spurs.append(Spur(freq=fc, vrms=math.sqrt(max(pwr, 0.0)),
                          dbc=_db(math.sqrt(max(pwr, 0.0)) / v1)))
        work[idx] = 0.0
    if spurs:
        sfdr_db = -spurs[0].dbc
        sfdr_freq = spurs[0].freq
    else:
        sfdr_db, sfdr_freq = float("inf"), float("nan")

    # -- time-domain quantities ----------------------------------------
    dc_time = float(np.mean(vv))
    vrms_ac = float(np.std(vv))
    vpp = float(np.ptp(vv))
    crest = (vpp / 2.0) / vrms_ac if vrms_ac > 0 else float("nan")
    vrms_total = float(np.sqrt(np.mean(vv ** 2)))

    # clipping / resolution warnings
    clipped, span = False, None
    if meta:
        cmin, cmax = meta.get("code_min"), meta.get("code_max")
        cfs = meta.get("code_fullscale")
        fmt = str(meta.get("format", "")).upper()
        try:
            vdiv = float(meta.get("ch_scale_v_div") or 0.0)
        except (TypeError, ValueError):
            vdiv = 0.0
        # How much of the vertical window is in use.  The code range cannot
        # answer that in WORD format: an MSO5000 puts codes that only span
        # the screen into a 16-bit container, so (cmax - cmin) / 65535 comes
        # out near zero however full the screen is -- and the matching
        # "cmax >= 65534" test never fires, however hard the signal clips.
        # Volts against V/div is unambiguous: the screen is 8 divisions.
        codes_usable = (cmin is not None and cmax is not None and cfs
                        and (fmt.startswith("BYTE") or cfs <= 255))
        span = None
        if vdiv > 0:
            span = vpp / (8.0 * vdiv)
        elif codes_usable:
            span = (cmax - cmin) / cfs
        if span is not None and span < 0.25:
            warnings.append(t("warn.low_adc_span",
                              percent=f"{span * 100:.0f}"))

        clipped = span is not None and span >= 0.98
        if not clipped and codes_usable:
            clipped = cmin <= 1 or cmax >= cfs - 1
        if not clipped:
            clipped = _flat_top_fraction(vv) >= 0.22
        if clipped:
            warnings.append(t("warn.clipping"))
        at = str(meta.get("acq_type", "")).upper()
        if at.startswith("NORM"):
            warnings.append(t("warn.normal_acq"))

    if thd_f > 0 and noise_vrms / v1 > thd_f * 0.5:
        warnings.append(t("warn.thd_near_noise"))

    # -- sine fit -------------------------------------------------------
    fit = None
    if sinefit:
        try:
            fit = harmonic_sine_fit(vv, fs, f0, max_harmonic,
                                    max_samples=sinefit_max)
        except Exception as exc:        # numerical trouble: trust the FFT
            warnings.append(t("warn.sinefit_failed", error=exc))

    inband = [h for h in harmonics if not h.excluded]
    worst = max(inband, key=lambda h: h.vrms) if inband else None

    spectrum = {}
    if keep_spectrum:
        spectrum = {"f": f, "P": P, "vrms": np.sqrt(np.maximum(P, 0.0))}

    return ThdResult(
        fs=fs, n=n, duration=n / fs, cycles=cycles, window=window.lower(),
        band=(band_lo, band_hi), bin_hz=df,
        f0=(fit["f0"] if fit else f0), v1_rms=v1, v1_pk=v1 * math.sqrt(2.0),
        dc=dc_time, vrms_total=vrms_total, vrms_ac_time=vrms_ac, vpp=vpp,
        crest=crest, thd_f=thd_f, thd_r=thd_r, thdn_f=thdn_f, thdn_r=thdn_r,
        sinad_db=sinad_db, snr_db=snr_db, enob=enob,
        sfdr_db=sfdr_db, sfdr_freq=sfdr_freq,
        noise_vrms=noise_vrms, noise_density=noise_density,
        harmonics=harmonics, spurs=spurs, worst=worst, fit=fit,
        warnings=warnings, spectrum=spectrum,
        clipped=bool(clipped), adc_span=span,
    )
