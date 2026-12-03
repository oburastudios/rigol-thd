"""Demo data sets shipped with the package: the whole path, no instrument.

``--sim`` *generates* a synthetic signal.  These are **recordings**: fixed,
versioned files whose expected values are documented.  They are stored as
the raw ADC codes the oscilloscope would have returned and go through the
same conversion the real driver uses::

    V = (code - yorigin - yreference) * yincrement

Usage::

    from rigol_thd.demo import load_demo, list_demos, DemoScope
    fs, v, meta = load_demo("amp")

    with DemoScope("demo:amp") as sc:        # behaves like an MSO5000
        fs, v, meta = sc.read_waveform(1)

From the command line::

    rigol-thd --demo              # the default data set
    rigol-thd --demo amp --out report
    rigol-thd --list-demos
"""
from __future__ import annotations

import json
import os
import time

import numpy as np

from .i18n import t

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")

#: Used when ``--demo`` is given without a name.
DEFAULT_DEMO = "amp"

#: Presentation order (the file is ``<name>.npz``).
DEMO_ORDER = ("clean", "amp", "clipped", "noisy")

_cache: dict[str, tuple[np.ndarray, dict]] = {}


class DemoError(RuntimeError):
    """A demo data set is missing or could not be read."""


# --------------------------------------------------------------------------
def available() -> list[str]:
    """Names of the installed data sets, in presentation order."""
    try:
        found = {f[:-4] for f in os.listdir(DATA_DIR) if f.endswith(".npz")}
    except OSError:
        return []
    ordered = [n for n in DEMO_ORDER if n in found]
    return ordered + sorted(found - set(ordered))


def _path(name: str) -> str:
    return os.path.join(DATA_DIR, f"{name}.npz")


def _read(name: str) -> tuple[np.ndarray, dict]:
    """Read the codes and the metadata (cached)."""
    if name in _cache:
        return _cache[name]
    path = _path(name)
    if not os.path.exists(path):
        have = ", ".join(available()) or t("demo.none")
        raise DemoError(t("err.demo_missing", name=name, have=have))
    try:
        with np.load(path, allow_pickle=False) as z:
            codes = z["codes"]
            meta = json.loads(str(z["meta"]))
    except Exception as exc:                 # truncated or corrupt file
        raise DemoError(t("err.demo_unreadable", path=path,
                          error=exc)) from exc
    _cache[name] = (codes, meta)
    return codes, meta


def info(name: str) -> dict:
    """Metadata for a data set (codes are read but not converted)."""
    return dict(_read(name)[1])


def title(name: str) -> str:
    """Translated one-line title, falling back to the stored English one."""
    key = f"demo.{name}.title"
    from .i18n import has
    if has(key):
        return t(key)
    try:
        return info(name).get("title", name)
    except DemoError:
        return name


def description(name: str) -> str:
    key = f"demo.{name}.desc"
    from .i18n import has
    if has(key):
        return t(key)
    try:
        return info(name).get("description", "")
    except DemoError:
        return ""


def list_demos() -> list[dict]:
    """Summary of every data set: name, title, description, expected THD."""
    out = []
    for name in available():
        try:
            m = info(name)
        except DemoError:
            continue
        out.append({
            "name": name,
            "title": title(name),
            "description": description(name),
            "points": m.get("points", 0),
            "format": m.get("format", ""),
            "sample_rate": m.get("sample_rate", 0.0),
            "f0": m.get("f0_nominal", 0.0),
            "acq_type": m.get("acq_type", ""),
            "expected_thd_pct": m.get("expected_thd_pct"),
            "expected_thd_pct_by_harmonics":
                m.get("expected_thd_pct_by_harmonics") or {},
            "tolerance_pct": m.get("tolerance_pct", 5.0),
            "default": name == DEFAULT_DEMO,
        })
    return out


def load_demo(name: str | None = None) -> tuple[float, np.ndarray, dict]:
    """Convert a data set to volts.

    Returns the same shape as ``MSO5000.read_waveform()``:
    ``(fs, volts, metadata)``.
    """
    name = (name or DEFAULT_DEMO).strip() or DEFAULT_DEMO
    codes, meta = _read(name)
    yinc = float(meta["y_increment"])
    yorig = float(meta["y_origin"])
    yref = float(meta["y_reference"])
    volts = (codes.astype(np.float64) - yorig - yref) * yinc
    fs = float(meta["sample_rate"])
    out = dict(meta)
    out["timestamp"] = time.strftime("%Y-%m-%d %H:%M:%S")
    out["read_seconds"] = 0.0
    out["transfer_recoveries"] = 0
    out["reconnects"] = 0
    out["demo_source"] = _path(name)
    return fs, volts, out


def parse_resource(resource: str) -> str | None:
    """Return the data-set name if the address is "demo" or "demo:amp"."""
    res = (resource or "").strip().lower()
    if res == "demo":
        return DEFAULT_DEMO
    if res.startswith("demo:") or res.startswith("demo="):
        return res[5:].strip() or DEFAULT_DEMO
    return None


# --------------------------------------------------------------------------
class DemoScope:
    """A stand-in instrument that serves a recording through the MSO5000 API.

    Everything -- the web interface, ``--watch``, the report writers --
    therefore runs with no hardware.  Configuration writes are ignored and
    every read returns the same recording.
    """

    alive = True
    reconnects = 0

    def __init__(self, resource: str = "demo", timeout: float = 5.0,
                 verbose: bool = False):
        name = parse_resource(resource) or (resource.strip() or DEFAULT_DEMO)
        self.name = name
        self.resource = resource
        self.verbose = verbose
        self._fs, self._v, self._meta = load_demo(name)
        self.idn = self._meta.get("idn",
                                  "RIGOL TECHNOLOGIES,MSO5104,DEMO,0")
        self.model = self._meta.get("model", "MSO5104")
        self._tdiv = float(self._meta.get("timebase_s_div", 0.001))

    # -- lifecycle -------------------------------------------------------
    def close(self): pass
    def __enter__(self): return self
    def __exit__(self, *e): self.close()

    def reconnect(self, attempts=3, delay=0.5, notify=None):
        if notify:
            notify(t("demo.no_reconnect"))

    # -- ignored configuration -------------------------------------------
    def run(self): pass
    def stop(self): pass
    def single(self): pass
    def wait(self): pass
    def clear_sweeps(self): pass
    def channel_display(self, ch, on=True): pass
    def configure_channel(self, ch, **kw): pass
    def configure_acquire(self, atype="HRESolution", averages=None,
                          mem_depth=None): pass
    def set_timebase(self, scale, offset=0.0): self._tdiv = scale

    def vertical_autoscale(self, ch, **kw):
        return float(self._meta.get("ch_scale_v_div", 0.5))

    def average_settle(self, averages, extra=0.0): pass
    def trigger_status(self): return "STOP"

    # -- queries ----------------------------------------------------------
    def sample_rate(self): return self._fs
    def mem_depth(self): return float(self._v.size)

    def measure_frequency(self, ch=1, retries=1):
        return float(self._meta.get("f0_nominal", 1000.0))

    def measure(self, item, ch=1):
        item = item.upper()
        peak = float(np.max(np.abs(self._v)))
        return {"VPP": 2 * peak, "VTOP": peak, "VMAX": peak,
                "VBAS": -peak, "VMIN": -peak,
                "FREQ": float(self._meta.get("f0_nominal", 1000.0)),
                }.get(item, float("nan"))

    def channel_info(self, ch=1):
        m = self._meta
        return {"scale_v_div": m.get("ch_scale_v_div", 0.5),
                "offset_v": m.get("ch_offset_v", 0.0),
                "coupling": m.get("ch_coupling", "AC"),
                "probe": m.get("ch_probe", 1.0),
                "bwlimit": m.get("ch_bwlimit", "20M")}

    def auto_setup(self, ch=1, *, f0=None, cycles=200, max_harmonic=20, **kw):
        m = self._meta
        f = float(f0 or m.get("f0_nominal", 1000.0))
        n = float(self._v.size)
        return {"f0_measured": f,
                "timebase_s_div": self._tdiv,
                "mem_depth": n,
                "sample_rate": self._fs,
                "record_s": n / self._fs,
                "cycles": (n / self._fs) * f,
                "fs_per_fmax": (self._fs / (f * max_harmonic) if f
                                else float("nan")),
                "acq_type": m.get("acq_type", "HRES"),
                "bwlimit": m.get("bwlimit", "20M"),
                **self.channel_info(ch)}

    # -- data --------------------------------------------------------------
    def read_waveform(self, ch=1, *, mode="RAW", fmt="WORD", max_points=None,
                      chunk=None, progress=None, retries=2, on_retry=None):
        n = int(min(self._v.size, max_points or self._v.size))
        if progress and n > 1:
            progress(n, n)
        meta = dict(self._meta)
        meta["channel"] = ch
        meta["points"] = n
        meta["timestamp"] = time.strftime("%Y-%m-%d %H:%M:%S")
        meta["read_seconds"] = 0.0
        meta["transfer_recoveries"] = 0
        meta["reconnects"] = 0
        meta["demo_source"] = _path(self.name)
        return self._fs, self._v[:n], meta


def expected_thd(name: str | None = None, harmonics: int = 20) -> float:
    """The documented expected THD_F (%), for a given harmonic count.

    THD_F depends by definition on how many harmonics are summed, and on a
    clipped waveform that difference is measurable.  When the table has no
    exact entry the nearest one is used.
    """
    m = info(name or DEFAULT_DEMO)
    table = m.get("expected_thd_pct_by_harmonics") or {}
    if table:
        key = min(table, key=lambda k: abs(int(k) - int(harmonics)))
        return float(table[key])
    val = m.get("expected_thd_pct")
    return float(val) if val is not None else float("nan")
