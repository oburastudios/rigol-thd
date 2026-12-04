"""A stand-in instrument for testing without an oscilloscope.

It offers the same interface as the real MSO5000 driver and generates a
signal of known THD, which is how the analyser's accuracy is checked.

Example resource strings::

    sim
    sim:f0=1000,ampl=2,h2=-60,h3=-55,noise=30e-6,bits=8,hres=1
    sim:h2=-80,a2=1e-4        # plus 100 uV peak of H2 that ignores the level

``hK=`` is relative to the fundamental (dBc, follows the level, like a
generator's distortion); ``aK=`` is absolute (peak volts, stays put, like
crosstalk inside the instrument).  The simulated generator (``gen_*``)
drives ``ampl`` and ``f0``, so a level sweep can be run without hardware.

``amp=G`` puts an amplifier of gain G (linear, as the channel sees it) in
front of channel ``amp_ch`` (1); every other channel sees the generator
itself.  Its response falls off below ``amp_fl`` (first order) and above
``amp_fh`` (second order, Butterworth), so a frequency response can be
run without hardware::

    sim:amp=2,amp_fl=10,amp_fh=40000     # 1 = amplifier output, 2 = input
"""
from __future__ import annotations

import math
import time

import numpy as np

from .i18n import t

_DEFAULTS = dict(
    f0=1000.0,       # Hz
    ampl=1.0,        # peak volts
    dc=0.0,
    noise=50e-6,     # broadband V_rms
    hum=0.0,         # mains component, peak volts
    hum_f=50.0,
    bits=8,          # ADC bits (0 disables quantisation)
    vdiv=0.5,        # V/div -> full scale is 8*vdiv
    hres=0,          # HRES-like decimation gain, in extra bits
    fs=0.0,          # 0 -> automatic
    points=1_000_000,
    jitter=0.0,      # sampling jitter, seconds rms
    clip=0.0,        # clip at this voltage when > 0
    amp=0.0,         # an amplifier in front of amp_ch (0: none)
    amp_ch=1.0,
    amp_fl=10.0,     # Hz, -3 dB low (first order)
    amp_fh=50000.0,  # Hz, -3 dB high (second order)
)


def _parse(resource: str) -> dict:
    cfg = dict(_DEFAULTS)
    harm: dict[int, float] = {2: -60.0, 3: -54.0, 5: -70.0}
    fixed: dict[int, float] = {}
    head, sep, args = resource.partition(":")
    if not sep and "=" in head:
        # Accept "--sim h3=-60" without the leading "sim:" as well;
        # otherwise those parameters were silently ignored.
        args = head
    if args:
        harm = {}
        for tok in args.split(","):
            tok = tok.strip()
            if not tok:
                continue
            key, _, val = tok.partition("=")
            key = key.strip().lower()
            if key.startswith("h") and key[1:].isdigit():
                harm[int(key[1:])] = float(val)
            elif key.startswith("a") and key[1:].isdigit():
                fixed[int(key[1:])] = float(val)
            elif key in cfg:
                cfg[key] = float(val)
            else:
                raise ValueError(t("err.unknown_sim_param", key=key))
        if not harm and not fixed:
            harm = {2: -60.0, 3: -54.0, 5: -70.0}
    cfg["harmonics_dbc"] = harm
    cfg["harmonics_fixed"] = fixed
    return cfg


class SimScope:
    """A simulation offering the MSO5000 method signatures."""

    def __init__(self, resource: str = "sim", timeout: float = 5.0,
                 verbose: bool = False):
        self.resource = resource
        self.cfg = _parse(resource)
        self.idn = ("RIGOL TECHNOLOGIES,MSO5104,SIM0000000000,"
                    "00.01.03 (simulated)")
        self.model = "MSO5104 (sim)"
        self.verbose = verbose
        self._mem = int(self.cfg["points"])
        self._fs = self.cfg["fs"] or max(
            20 * self.cfg["f0"] * 20, 1e6)
        self._vdiv: dict[int, float] = {}       # per channel; 1 is cfg["vdiv"]
        self._gen = {"func": "SIN", "freq": f"{self.cfg['f0']:g}",
                     "vpp": f"{2 * self.cfg['ampl']:g}", "offset": "0",
                     "output": "0"}

    # -- interface compatibility -----------------------------------------
    def close(self): pass
    def __enter__(self): return self
    def __exit__(self, *e): self.close()
    def run(self): pass
    def stop(self): pass
    def single(self): pass
    def wait(self): pass
    def channel_display(self, ch, on=True): pass
    def configure_channel(self, ch, **kw):
        if kw.get("scale"):
            self._set_vdiv(ch, kw["scale"])

    def _get_vdiv(self, ch) -> float:
        return self.cfg["vdiv"] if ch == 1 else self._vdiv.get(
            ch, self.cfg["vdiv"])

    def _set_vdiv(self, ch, v) -> None:
        if ch == 1:
            self.cfg["vdiv"] = float(v)
        else:
            self._vdiv[ch] = float(v)

    def _amplified(self, ch) -> bool:
        return self.cfg["amp"] > 0 and ch == int(self.cfg["amp_ch"])

    def _gain(self, ch, freq):
        """The channel's transfer at ``freq``: 1, or the amplifier's."""
        c = self.cfg
        if not self._amplified(ch):
            return 1.0 + 0j
        s = 1j * freq
        hp = s / (s + c["amp_fl"]) if c["amp_fl"] > 0 else 1.0
        x = s / c["amp_fh"] if c["amp_fh"] > 0 else 0.0
        lp = 1.0 / (x * x + math.sqrt(2.0) * x + 1.0)
        return c["amp"] * hp * lp
    def configure_acquire(self, atype="HRESolution", averages=None, mem_depth=None):
        self._atype = atype
        if mem_depth not in (None, "AUTO"):
            self._mem = int(mem_depth)
        if str(atype).upper().startswith("HRES"):
            self.cfg["hres"] = max(self.cfg["hres"], 4)
    def set_timebase(self, scale, offset=0.0): self._tdiv = scale
    def sample_rate(self): return self._fs
    def mem_depth(self): return float(self._mem)
    def measure(self, item, ch):
        a, dc = self.cfg["ampl"], self.cfg["dc"]
        return {"VPP": 2 * a, "VTOP": dc + a, "VBASe": dc - a,
                "VMAX": dc + a, "VMIN": dc - a,
                "FREQuency": self.cfg["f0"]}.get(item, float("nan"))
    def measure_frequency(self, ch, retries=1): return self.cfg["f0"]
    def channel_info(self, ch):
        return {"channel": ch, "scale_v_div": self._get_vdiv(ch), "offset_v": 0.0,
                "coupling": "AC", "bwlimit": "20M", "probe": 1.0,
                "impedance": "OMEG", "units": "VOLT"}
    def vertical_autoscale(self, ch, **kw):
        peak = self.cfg["ampl"] * abs(self._gain(ch, self.cfg["f0"]))
        self._set_vdiv(ch, max(2 * peak / 6.4, 1e-3))
        return self.channel_info(ch)
    def average_settle(self, averages, extra=0.0): pass

    # -- generator: drives the simulated signal ----------------------------
    def gen_state(self, src=1):
        return dict(self._gen)
    def gen_setup(self, src=1, *, freq, vpp, offset=0.0):
        self._gen.update(func="SIN", freq=f"{freq:g}", vpp=f"{vpp:g}",
                         offset=f"{offset:g}", output="1")
        self.cfg["f0"], self.cfg["ampl"] = float(freq), float(vpp) / 2.0
    def gen_amplitude(self, src, vpp):
        self._gen["vpp"] = f"{vpp:g}"
        self.cfg["ampl"] = float(vpp) / 2.0
        return float(vpp)
    def gen_restore(self, src, state):
        self._gen = dict(state)
        self.cfg["f0"] = float(state.get("freq") or self.cfg["f0"])
        self.cfg["ampl"] = float(state.get("vpp") or 2 * self.cfg["ampl"]) / 2

    def auto_setup(self, ch=1, *, f0=None, cycles=200, max_harmonic=20,
                   oversample=6.0, acq="HRESolution", averages=None,
                   coupling="AC", bwlimit="auto", max_mem=10_000_000,
                   autoscale=True, extra=()):
        f0 = f0 or self.cfg["f0"]
        self.cfg["f0"] = f0
        self._fs = max(oversample * max_harmonic * f0, 1e4)
        want = cycles / f0 * self._fs
        self._mem = int(min(max(want, 1000), max_mem))
        self._fs = self._mem / (cycles / f0)
        if autoscale:
            for c in (ch, *extra):
                self.vertical_autoscale(c)
        self.configure_acquire(acq, averages, self._mem)
        return {"f0_measured": f0, "sample_rate": self._fs,
                "mem_depth": float(self._mem), "timebase_s_div": cycles / f0 / 10,
                "record_s": self._mem / self._fs, "cycles": cycles,
                "fs_per_fmax": self._fs / (f0 * max_harmonic),
                "acq_type": "HRES", "bwlimit": "20M",
                **self.channel_info(ch)}

    # -- signal generation -------------------------------------------------
    # Same interface as the real driver (recovery parameters are ignored)
    alive = True
    reconnects = 0

    def reconnect(self, attempts=3, delay=0.5, notify=None):
        if notify:
            notify(t("sim.no_reconnect"))

    def read_waveform(self, ch=1, *, mode="RAW", fmt="WORD",
                      max_points=None, chunk=None, progress=None,
                      retries=2, on_retry=None):
        c = self.cfg
        n = int(min(self._mem, max_points or self._mem))
        fs = float(self._fs)
        # channel 1 keeps the seed it always had: recorded results stay put
        rng = np.random.default_rng(12345 + (ch - 1) * 7)
        x = self._clean(ch, n, fs, rng)
        if c["clip"] > 0:
            x = np.clip(x, -c["clip"], c["clip"])

        bits = int(c["bits"])
        fullscale = 8.0 * self._get_vdiv(ch)
        code_min = code_max = 0
        code_fs = (1 << 16) - 1
        if bits > 0:
            eff_bits = bits + int(c["hres"])
            levels = 1 << eff_bits
            lsb = fullscale / levels
            codes = np.round(x / lsb) + levels / 2
            codes = np.clip(codes, 0, levels - 1)
            x = (codes - levels / 2) * lsb
            code_min, code_max = int(codes.min()), int(codes.max())
            code_fs = levels - 1
        meta = {
            "idn": self.idn, "model": self.model, "channel": ch, "mode": mode,
            "format": fmt, "points": n, "sample_rate": fs,
            "x_increment": 1.0 / fs, "x_origin": 0.0,
            "y_increment": fullscale / (1 << (bits + int(c["hres"]))) if bits else 1.0,
            "y_origin": 0.0, "y_reference": 0.0, "read_seconds": 0.0,
            "code_min": code_min, "code_max": code_max,
            "code_fullscale": code_fs,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "acq_type": "HRES" if c["hres"] else "NORM",
            "acq_averages": 1.0, "timebase_s_div": (n / fs) / 10.0,
            "sim_config": {k: v for k, v in c.items()},
        }
        meta.update({f"ch_{k}": v for k, v in self.channel_info(ch).items()})
        return fs, x, meta


def _components(c: dict) -> list[tuple[float, float, float]]:
    """(frequency, peak volts, phase) of everything the source plays."""
    a, f0 = c["ampl"], c["f0"]
    out = [(f0, a, 0.0)]
    for k, dbc in sorted(c["harmonics_dbc"].items()):
        out.append((k * f0, a * 10 ** (dbc / 20.0), 0.3 * k))
    for k, ak in sorted(c.get("harmonics_fixed", {}).items()):
        out.append((k * f0, ak, 0.7 * k))
    if c["hum"] > 0:
        out.append((c["hum_f"], c["hum"], 1.1))
    return out


def _clean(self, ch: int, n: int, fs: float, rng) -> np.ndarray:
    """What channel ``ch`` sees before the ADC: each tone through the
    channel's transfer (amplitude and phase), plus the noise."""
    c = self.cfg
    t = np.arange(n, dtype=np.float64) / fs
    if c["jitter"] > 0:
        t = t + rng.normal(0.0, c["jitter"], n)
    x = np.zeros(n)
    for f, a, ph in _components(c):
        g = self._gain(ch, f)
        x += a * abs(g) * np.sin(2 * np.pi * f * t + ph + np.angle(g))
    x += c["dc"]
    if c["noise"] > 0:
        x += rng.normal(0.0, c["noise"], n)
    return x


SimScope._clean = _clean


def expected_thd(resource: str = "sim") -> float:
    """The THD_F (%) the simulation settings imply."""
    cfg = _parse(resource)
    p = sum((10 ** (d / 20.0)) ** 2
            for k, d in cfg["harmonics_dbc"].items() if k >= 2)
    return 100.0 * math.sqrt(p)
