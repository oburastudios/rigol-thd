"""The measurement server reached over the local network (appliance mode).

It uses the standard library plus numpy and nothing else: matplotlib is not
needed because the charts are drawn in the browser, so it runs comfortably
on an old Raspberry Pi.

    rigol-thd --web                 # 0.0.0.0:8080
    rigol-thd --web 8000 --scope 192.168.1.50 --connect
"""
from __future__ import annotations

import json
import math
import os
import socket
import sys
import tempfile
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

from . import __version__
from .analysis import (DEFAULT_WINDOW, analyze, available_windows,
                       parse_excludes)
from .i18n import current as current_language
from .i18n import t
from .platformsupport import (is_windows, port_in_use, replace_process,
                              restart_command)
from .report import (append_trend, format_text, write_csv, write_json,
                     write_pdf, write_spectrum_csv, write_waveform_csv)
from .scope import ScopeError
from .settings import Settings
from .tuning import get_profile
from .webpage import render as render_page

ACQ = {"HRESolution", "AVERages", "NORMal", "PEAK"}


# --------------------------------------------------------------------------
def _num(value, default=None):
    """Turn a value from the interface into a number; default if empty."""
    if value is None or value == "":
        return default
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def _parse_excludes(spec):
    try:
        return parse_excludes(spec)
    except ValueError:
        return []


#: Cached per language: the titles and descriptions are translated, so a
#: single cache would keep serving the language that was active first.
_DEMOS_CACHE: dict[str, list] = {}


def _has_generator(sc) -> bool:
    from .sweep import has_generator
    return has_generator(sc)


def _demo_list() -> list:
    """The bundled data sets, in the language that is currently selected."""
    lang = current_language()
    if lang not in _DEMOS_CACHE:
        try:
            from .demo import list_demos
            _DEMOS_CACHE[lang] = list_demos()
        except Exception:
            _DEMOS_CACHE[lang] = []
    return _DEMOS_CACHE[lang]


def _pack_spectrum(r, px: int) -> dict:
    """Shrink the spectrum enough to send it, keeping every peak."""
    if not r.spectrum:
        return {}
    f = np.asarray(r.spectrum["f"])
    vr = np.asarray(r.spectrum["vrms"])
    ref = r.v1_rms if r.v1_rms > 0 else 1.0
    fmax = min(max(r.f0 * (len(r.harmonics) + 3), r.f0 * 4), r.fs / 2)
    m = f <= fmax
    vr = vr[m]
    n = vr.size
    px = max(200, min(int(px), n))
    # the largest value per bucket: harmonics and spurs never vanish
    edges = np.linspace(0, n, px + 1).astype(int)
    out = np.empty(px)
    for i in range(px):
        a, b = edges[i], max(edges[i + 1], edges[i] + 1)
        out[i] = vr[a:b].max()
    with np.errstate(divide="ignore"):
        db = 20.0 * np.log10(np.maximum(out / ref, 1e-30))
    nf = (20 * math.log10(max(r.noise_density * math.sqrt(r.bin_hz) / ref, 1e-30))
          if r.noise_density > 0 else float("-inf"))
    # harmonics to label: the strongest 8 that stand clear of the noise
    hs = [h for h in r.harmonics if h.freq <= fmax and math.isfinite(h.dbc)]
    strong = sorted([h for h in hs if h.dbc >= nf + 8], key=lambda h: -h.vrms)[:8]
    sids = {id(h) for h in strong}
    return {
        "fmax": float(fmax), "f0": float(r.f0),
        "db": [round(float(x), 2) for x in db],
        "nf": (float(nf) if math.isfinite(nf) else None),
        "harm": [{"k": h.order, "f": float(h.freq),
                  "db": round(float(h.dbc), 2), "lab": id(h) in sids}
                 for h in hs],
    }


def _pack_wave(r, v: np.ndarray, px: int) -> dict:
    n_show = int(min(len(v), max(64, round(r.fs / r.f0 * 3))))
    seg = np.asarray(v[:n_show], dtype=float)
    px = max(100, min(int(px), seg.size))
    idx = np.linspace(0, seg.size - 1, px)
    out = np.interp(idx, np.arange(seg.size), seg)
    return {"v": [round(float(x), 7) for x in out],
            "t_span": float(n_show / r.fs)}


# --------------------------------------------------------------------------
class AppState:
    def __init__(self, profile: dict, resource: str = "", trend: str | None = None,
                 settings: Settings | None = None):
        self.lock = threading.Lock()
        self.profile = profile
        self.settings = settings or Settings()
        # with no --scope on the command line, use the stored address
        self.resource = resource or self.settings.get("resource", "")
        self.trend = trend
        self.scope = None
        self.idn = ""
        self.busy = False
        self.continuous = False
        self.status = t("srv.ready")
        self.error = ""
        self.progress = (0, 0)
        self.seq = -1
        self.payload: dict | None = None
        self.last: tuple | None = None      # (result, volts, metadata)
        self.stop_flag = threading.Event()
        self.worker: threading.Thread | None = None
        # link health counters
        self.warn = ""          # last transient error (measurement survived)
        self.fails = 0          # consecutive failed measurements
        self.recoveries = 0     # recovered transfers
        self.reconnects = 0
        self.max_fail = 10      # stop after this many consecutive failures
        self.done = 0           # measurements completed in this run
        self.timeout = 30.0     # SCPI timeout [s]
        # level sweep: the last one run, kept until the next one starts
        self.sweep: dict | None = None
        self.sweep_seq = -1
        self.fresp: dict | None = None          # the frequency response
        self.fresp_seq = -1
        # what the server is busy with, for the interface's progress
        # dialog: measure | watch | sweep | file, and a counter that tells
        # one run from the next
        self.task: str | None = None
        self.task_id = 0

    # -- link --------------------------------------------------------
    def connect(self, resource: str, timeout: float | None = None):
        self.disconnect()
        resource = (resource or "").strip()
        if not resource:
            raise ValueError(t("err.resource_empty"))
        if timeout is None:
            timeout = _num((self.settings.get("measure") or {}).get("timeout"),
                           30.0)
        timeout = max(1.0, float(timeout or 30.0))
        from .demo import parse_resource
        if parse_resource(resource):
            from .demo import DemoScope
            sc = DemoScope(resource)
        elif resource.lower().startswith("sim"):
            from .simulate import SimScope
            sc = SimScope(resource)
        else:
            from .scope import MSO5000
            sc = MSO5000(resource, timeout=timeout)
        with self.lock:
            self.scope, self.idn, self.resource = sc, sc.idn, resource
            self.timeout = timeout
            self.error, self.status = "", t("srv.connected")
        # when the address came from the interface, store it
        self.settings.remember_resource(resource)

    def disconnect(self):
        """Drop the link, ending a measurement that is still running.

        Without stopping the worker first it would see the closed socket
        as a dropout, reconnect by itself and carry on measuring an
        instrument the user has just disconnected.
        """
        self.stop_flag.set()
        with self.lock:
            sc, self.scope, self.idn = self.scope, None, ""
            self.status = t("srv.no_link")
        w = self.worker
        if (w is not None and w.is_alive()
                and w is not threading.current_thread()):
            w.join(timeout=2.0)       # a deep read may still be in flight
        if sc is not None:
            try:
                sc.close()
            except Exception:
                pass

    def relink(self):
        """Reconnect to the same instrument (the address is kept)."""
        with self.lock:
            sc, busy = self.scope, self.busy
        if busy:
            raise RuntimeError(t("err.relink_while_busy"))
        if sc is None:
            self.connect(self.resource)
            return
        sc.reconnect(notify=lambda m: self._set(warn=m))
        with self.lock:
            self.error, self.warn, self.fails = "", "", 0
            self.status = t("srv.relinked")
            self.reconnects = int(getattr(sc, "reconnects", 0))

    # -- measurement --------------------------------------------------
    def start(self, cfg: dict):
        with self.lock:
            if self.scope is None:
                raise RuntimeError(t("err.connect_first"))
            if self.busy:
                raise RuntimeError(t("err.already_measuring"))
            self.busy = True
            self.continuous = bool(cfg.get("continuous"))
            self.task = "watch" if self.continuous else "measure"
            self.task_id += 1
            self.error = ""
            self.done = 0
            self.status = t("srv.starting")
        self.settings.remember_measure(cfg)
        self.stop_flag.clear()
        self.worker = threading.Thread(target=self._run, args=(cfg,), daemon=True)
        self.worker.start()

    def stop(self):
        self.stop_flag.set()
        with self.lock:
            self.status = t("srv.stopping")

    def start_sweep(self, body: dict):
        """Start a level sweep; ``body`` is cfg plus a ``sweep`` object."""
        from .sweep import SweepError, has_generator, level_steps
        sw = body.get("sweep") or {}
        levels = level_steps(_num(sw.get("start"), 0.1),
                             _num(sw.get("stop"), 2.0),
                             int(_num(sw.get("steps"), 8) or 8),
                             "lin" if sw.get("spacing") == "lin" else "log")
        freq = _num(sw.get("freq"), 1000.0)
        if not freq or freq <= 0:
            raise SweepError(t("err.sweep_freq"))
        source = int(_num(sw.get("source"), 1) or 1)
        if source not in (1, 2):
            source = 1
        settle = max(0.0, min(_num(sw.get("settle"), 0.5), 30.0))
        scale = sw.get("scale")
        if scale not in ("fixed", "follow"):
            scale = "fixed"
        cfg = {k: v for k, v in body.items() if k != "sweep"}
        with self.lock:
            if self.scope is None:
                raise RuntimeError(t("err.connect_first"))
            if self.busy:
                raise RuntimeError(t("err.already_measuring"))
            if not has_generator(self.scope):
                raise SweepError(t("err.sweep_no_generator"))
            self.busy = True
            self.continuous = False
            self.task = "sweep"
            self.task_id += 1
            self.error = ""
            self.done = 0
            self.status = t("srv.sweep_start")
            self.sweep = {"kind": "level", "active": True,
                          "freq": freq, "source": source, "scale": scale,
                          "notes": [],
                          "levels": levels, "i": 0, "n": len(levels),
                          "points": [], "summary": [], "verdicts": [],
                          "started": time.strftime("%Y-%m-%d %H:%M:%S"),
                          "error": ""}
            self.sweep_seq += 1
        self.settings.remember_measure(cfg)
        self.stop_flag.clear()
        self.worker = threading.Thread(
            target=self._run_sweep,
            args=(cfg, levels, freq, source, settle, scale), daemon=True)
        self.worker.start()

    def _run_sweep(self, cfg, levels, freq, source, settle, scale="fixed"):
        from .sweep import (notes, run_level_sweep, summarize, suspect,
                            verdict_text)
        sc = self.scope
        try:
            p = self._plan(cfg)
            p["cont"] = False
            if p["timeout"]:
                try:
                    sc.io.set_timeout(float(p["timeout"]))
                except Exception:
                    pass
            from .sweep import SWEEP_ANALYSIS
            analysis = dict(p["analysis"], f0=None, **SWEEP_ANALYSIS)

            fixed = scale == "fixed"
            with self.lock:
                self.sweep["notes"] = notes(scale)

            def fix_scale(f0):
                # the vertical scale for the whole sweep, at its top level
                # (a V/div typed in the settings is that scale already)
                self._set(status=t("srv.sweep_scale"))
                self._setup(sc, p, f0=f0, force_auto=True,
                            autoscale=p["vdiv"] is None)

            def measure(f0):
                self._set(status=t("srv.auto_setup"))
                self._setup(sc, p, f0=f0, force_auto=True,
                            autoscale=not fixed)
                self._set(status=t("srv.reading"))
                fs, v, meta = sc.read_waveform(
                    p["ch"], mode=p["mode"], fmt=p["fmt"],
                    max_points=p["cap"], retries=p["retries"],
                    progress=lambda a, b: self._set(progress=(a, b)))
                self._set(status=t("srv.analyzing"), progress=(0, 0))
                return analyze(v, fs, meta=meta, **analysis), v, meta

            def on_step(i, n, pt, r, v, meta):
                self._publish(r, v, meta)
                with self.lock:
                    self.done = i + 1
                    sw = self.sweep
                    sw["points"].append(pt)
                    sw["i"] = i + 1
                    sw["summary"] = summarize(sw["points"])
                    sw["verdicts"] = [verdict_text(row)
                                      for row in sw["summary"]]
                    sw["notes"] = notes(scale, sw["points"])
                    sw["suspect"] = sorted(suspect(sw["points"]))
                    self.sweep_seq += 1
                    self.status = t("srv.sweep_step", i=i + 1, n=n,
                                    level=f"{pt['set_vrms']:.4g}")

            run_level_sweep(sc, levels, measure, source=source, freq=freq,
                            settle=settle,
                            should_stop=self.stop_flag.is_set,
                            on_step=on_step,
                            fix_scale=fix_scale if fixed else None)
            with self.lock:
                n_done = len(self.sweep["points"])
                self.status = (t("srv.sweep_stopped", i=n_done,
                                 n=len(levels))
                               if n_done < len(levels)
                               else t("srv.sweep_done", n=n_done))
        except Exception as exc:
            if not isinstance(exc, (ScopeError, ValueError)):
                traceback.print_exc()
            with self.lock:
                self.error = str(exc)
                self.status = t("srv.error")
                if self.sweep is not None:
                    self.sweep["error"] = str(exc)
        finally:
            with self.lock:
                if self.sweep is not None:
                    self.sweep["active"] = False
                self.sweep_seq += 1
            self._set(busy=False, continuous=False, task=None,
                      progress=(0, 0))

    def start_fresp(self, body: dict):
        """Start a frequency response; ``body`` is cfg plus a ``fresp``
        object {start, stop, points, level, source, out, inp, atten,
        settle}."""
        from . import freqresp as fr
        from .sweep import has_generator
        q = body.get("fresp") or {}
        freqs = fr.freq_steps(_num(q.get("start"), 20.0),
                              _num(q.get("stop"), 20000.0),
                              int(_num(q.get("points"), 31) or 31))
        level = fr.check_level(_num(q.get("level"), 0.1))
        source = int(_num(q.get("source"), 1) or 1)
        source = source if source in (1, 2) else 1
        out = int(_num(q.get("out"), 1) or 1)
        inp = int(_num(q.get("inp"), 0) or 0) or None
        if out not in (1, 2, 3, 4) or inp not in (None, 1, 2, 3, 4):
            raise fr.FreqRespError(t("err.fr_same_ch"))
        if inp == out:
            raise fr.FreqRespError(t("err.fr_same_ch"))
        atten = _num(q.get("atten"), 1.0)
        if not (atten and atten >= 1.0):
            raise fr.FreqRespError(t("err.fr_atten"))
        settle = max(0.0, min(_num(q.get("settle"), 0.3), 30.0))
        cfg = {k: v for k, v in body.items() if k != "fresp"}
        with self.lock:
            if self.scope is None:
                raise RuntimeError(t("err.connect_first"))
            if self.busy:
                raise RuntimeError(t("err.already_measuring"))
            if not has_generator(self.scope):
                raise fr.FreqRespError(t("err.sweep_no_generator"))
            self.busy = True
            self.continuous = False
            self.task = "fresp"
            self.task_id += 1
            self.error = ""
            self.done = 0
            self.status = t("srv.fr_start")
            self.fresp = {"active": True, "level_vrms": level,
                          "source": source, "output": out, "input": inp,
                          "atten": atten, "freqs": freqs, "i": 0,
                          "n": len(freqs), "points": [], "summary": {},
                          "summary_text": [],
                          "started": time.strftime("%Y-%m-%d %H:%M:%S"),
                          "error": ""}
            self.fresp_seq += 1
        self.settings.remember_measure(cfg)
        self.stop_flag.clear()
        self.worker = threading.Thread(
            target=self._run_fresp,
            args=(cfg, freqs, level, source, out, inp, atten, settle),
            daemon=True)
        self.worker.start()

    def _run_fresp(self, cfg, freqs, level, source, out, inp, atten, settle):
        from . import freqresp as fr
        sc = self.scope
        try:
            p = self._plan(cfg)
            if p["timeout"]:
                try:
                    sc.io.set_timeout(float(p["timeout"]))
                except Exception:
                    pass
            extra = (inp,) if inp else ()
            if p["probe"] is not None:
                for c in (out, *extra):
                    sc.configure_channel(c, probe=p["probe"])
            read = dict(mode=p["mode"], fmt=p["fmt"], max_points=p["cap"],
                        retries=p["retries"])

            def measure(f):
                self._set(status=t("srv.auto_setup"))
                sc.auto_setup(
                    out, f0=f, cycles=fr.CYCLES, max_harmonic=fr.HARMONICS,
                    oversample=p["oversample"], acq=p["acq"],
                    averages=p["avg"] if p["acq"].startswith("AVER")
                    else None,
                    coupling=p["coupling"], bwlimit=p["bwlimit"],
                    max_mem=p["max_mem"], extra=extra)
                self._set(status=t("srv.reading"))
                o = sc.read_waveform(out, **read)
                r = sc.read_waveform(inp, **read) if inp else None
                self._set(status=t("srv.analyzing"), progress=(0, 0))
                row, res = fr.point_from(o, r, f, level=level, atten=atten)
                return row, res, o[1], o[2]

            def on_step(i, n, row, r, v, meta):
                with self.lock:
                    self.done = i + 1
                    q = self.fresp
                    q["points"].append(row)
                    q["i"] = i + 1
                    q["summary"] = fr.summarize(q["points"])
                    q["summary_text"] = fr.summary_lines(q["summary"])
                    self.fresp_seq += 1
                    self.status = t("srv.fr_step", i=i + 1, n=n,
                                    f=fr.fmt_hz(row["freq_hz"]))

            fr.run_freq_sweep(sc, freqs, measure, source=source, level=level,
                              settle=settle,
                              should_stop=self.stop_flag.is_set,
                              on_step=on_step)
            with self.lock:
                n_done = len(self.fresp["points"])
                self.status = (t("srv.fr_stopped", i=n_done, n=len(freqs))
                               if n_done < len(freqs)
                               else t("srv.fr_done", n=n_done))
        except Exception as exc:
            if not isinstance(exc, (ScopeError, ValueError)):
                traceback.print_exc()
            with self.lock:
                self.error = str(exc)
                self.status = t("srv.error")
                if self.fresp is not None:
                    self.fresp["error"] = str(exc)
        finally:
            with self.lock:
                if self.fresp is not None:
                    self.fresp["active"] = False
                self.fresp_seq += 1
            self._set(busy=False, continuous=False, task=None,
                      progress=(0, 0))

    def fresp_payload(self) -> dict | None:
        with self.lock:
            if self.fresp is None:
                return None
            return json.loads(json.dumps(self.fresp))      # a copy

    def sweep_payload(self) -> dict | None:
        with self.lock:
            if self.sweep is None:
                return None
            return json.loads(json.dumps(self.sweep))      # a copy

    def _set(self, **kw):
        with self.lock:
            for k, v in kw.items():
                setattr(self, k, v)

    def _publish(self, r, v, meta) -> dict:
        """Convert the result into what the interface expects, publish it."""
        prof = self.profile
        payload = {
            "summary": r.to_dict(),
            "fit": r.fit,
            "spectrum": _pack_spectrum(r, prof["spectrum_px"]),
            "wave": _pack_wave(r, v, prof["wave_px"]),
            "instrument": {k: (float(x) if isinstance(x, (np.floating,))
                               else x) for k, x in meta.items()
                           if k != "sim_config"},
        }
        with self.lock:
            self.payload = payload
            self.last = (r, v, meta)
            self.seq += 1
            self.status = t("srv.thd_value", value=f"{r.thd_f_pct:.5f}")
        return payload

    def analyze_file(self, name: str, data: bytes, cfg: dict) -> dict:
        """Analyse an uploaded CSV/NPY file (--from-csv / --from-npy).

        Refused while a measurement is running; no instrument is needed.
        """
        from .waveio import WaveFileError, file_meta, load_csv, load_npy

        with self.lock:
            if self.busy:
                raise RuntimeError(t("err.file_while_busy"))
            self.busy = True
            self.task = "file"
            self.task_id += 1
            self.status = t("srv.reading_file")
        try:
            fs_in = _num(cfg.get("fs"), None)
            if name.lower().endswith(".npy"):
                # numpy.load needs a real file.  The temporary copy keeps
                # the uploaded name, so an error message names the file
                # the user chose rather than a scratch path.
                with tempfile.TemporaryDirectory(prefix="rigol-thd-") as d:
                    # Keep the chosen name for the error messages, but write
                    # the copy under one every filesystem accepts: ':' and
                    # '?' are legal on Linux and rejected by Windows.
                    safe = "".join(c if c > " " and c not in '<>:"/\\|?*'
                                   else "_" for c in name) or "upload.npy"
                    tmp = os.path.join(d, safe)
                    with open(tmp, "wb") as fh:
                        fh.write(data)
                    fs, v = load_npy(tmp, fs_in)
            else:
                fs, v = load_csv(data, fs_in, name)
            if v.size < 16:
                raise WaveFileError(t("err.file_too_short", name=name,
                                      n=v.size))

            prof = self.profile
            cap = int(_num(cfg.get("points"), 0) or 0) or prof["max_mem"]
            if v.size > cap:
                v = v[:cap]
            self._set(status=t("srv.analyzing"))
            r = analyze(
                v, fs, meta=None,
                f0=_num(cfg.get("f0"), None),
                max_harmonic=int(_num(cfg.get("harmonics"),
                                      prof["harmonics"])),
                window=cfg.get("window") or DEFAULT_WINDOW,
                kaiser_beta=_num(cfg.get("kaiser_beta"), 12.0),
                hp=cfg.get("hp"), bw=cfg.get("bw"),
                exclude=_parse_excludes(cfg.get("exclude")),
                sinefit=bool(cfg.get("sinefit", prof["sinefit"])),
                sinefit_max=int(_num(cfg.get("sinefit_max"),
                                     prof["sinefit_max"])),
            )
            meta = file_meta(name, fs, v.size)
            self._publish(r, v, meta)
            return {"ok": True, "points": int(v.size), "sample_rate": fs,
                    "thd_f_pct": r.thd_f_pct}
        finally:
            self._set(busy=False, task=None, progress=(0, 0))

    def _plan(self, cfg: dict) -> dict:
        """The measurement settings, read from the interface's cfg."""
        prof = self.profile
        acq = cfg.get("acq", "HRESolution")
        if acq not in ACQ:
            acq = "HRESolution"
        harm = int(cfg.get("harmonics") or prof["harmonics"])
        vdiv = _num(cfg.get("vdiv"), None)               # --vdiv
        autoscale = cfg.get("autoscale")                 # --no-autoscale
        autoscale = True if autoscale is None else bool(autoscale)
        if vdiv:
            autoscale = False
        max_mem = int(_num(cfg.get("max_mem"), prof["max_mem"])
                      or prof["max_mem"])
        max_mem = max(1_000, min(max_mem, prof["max_mem"]))
        mode = str(cfg.get("mode") or "RAW").upper()     # --mode
        fmt = str(cfg.get("fmt") or "WORD").upper()      # --fmt
        points = _num(cfg.get("points"), None)           # --points
        auto = cfg.get("auto")
        return dict(
            acq=acq, harm=harm, vdiv=vdiv, autoscale=autoscale,
            max_mem=max_mem,
            cycles=int(cfg.get("cycles") or prof["cycles"]),
            avg=int(cfg.get("averages") or 16),
            ch=int(cfg.get("ch") or 1),
            cont=bool(cfg.get("continuous")),
            interval=float(cfg.get("interval") or 5.0),
            auto=True if auto is None else bool(auto),       # --auto
            oversample=_num(cfg.get("oversample"), 6.0),     # --oversample
            probe=_num(cfg.get("probe"), None),              # --probe
            mode=mode if mode in ("RAW", "NORM") else "RAW",
            fmt=fmt if fmt in ("WORD", "BYTE") else "WORD",
            cap=int(points) if points else max_mem,
            retries=int(_num(cfg.get("retries"), 2) or 0),   # --retries
            max_fail=int(_num(cfg.get("max_fail"), 10) or 0),    # --max-fail
            count=int(_num(cfg.get("count"), 0) or 0),       # --count
            timeout=_num(cfg.get("timeout"), None),          # --timeout
            trend=(cfg.get("trend") or "").strip() or self.trend,  # --trend
            coupling=cfg.get("coupling") or "AC",
            bwlimit=cfg.get("bwlimit") or "auto",
            f0=cfg.get("f0"),
            analysis=dict(                                   # analysis group
                f0=cfg.get("f0"),
                max_harmonic=harm,
                window=cfg.get("window") or DEFAULT_WINDOW,
                kaiser_beta=_num(cfg.get("kaiser_beta"), 12.0),
                hp=cfg.get("hp"), bw=cfg.get("bw"),
                exclude=_parse_excludes(cfg.get("exclude")),
                sinefit=bool(cfg.get("sinefit", prof["sinefit"])),
                sinefit_max=int(_num(cfg.get("sinefit_max"),
                                     prof["sinefit_max"])
                                or prof["sinefit_max"]),
            ),
        )

    @staticmethod
    def _setup(sc, p: dict, *, f0=None, force_auto: bool = False,
               autoscale: bool | None = None):
        """Configure the instrument for one measurement (--auto and friends).

        A sweep passes the generator's frequency as ``f0`` and forces the
        automatic set-up (time base and memory depth have to suit the
        generator); ``autoscale`` says whether the vertical scale is set
        again (None: as the measurement settings say).
        """
        acq, avg, ch = p["acq"], p["avg"], p["ch"]
        if p["probe"] is not None or p["vdiv"] is not None:
            sc.configure_channel(ch, probe=p["probe"], scale=p["vdiv"])
        if p["auto"] or force_auto:
            return sc.auto_setup(
                ch, f0=f0 if f0 is not None else p["f0"],
                cycles=p["cycles"], max_harmonic=p["harm"],
                oversample=p["oversample"], acq=acq,
                averages=avg if acq.startswith("AVER") else None,
                coupling=p["coupling"], bwlimit=p["bwlimit"],
                max_mem=p["max_mem"],
                autoscale=(p["autoscale"] if autoscale is None
                           else autoscale))
        sc.configure_channel(
            ch, coupling=p["coupling"],
            bwlimit=None if p["bwlimit"] == "auto" else p["bwlimit"])
        sc.configure_acquire(
            acq, averages=avg if acq.startswith("AVER") else None)
        return None

    def _run(self, cfg: dict):
        sc = self.scope
        try:
            p = self._plan(cfg)
            acq, avg, ch = p["acq"], p["avg"], p["ch"]
            cont, interval = p["cont"], p["interval"]
            mode, fmt, cap = p["mode"], p["fmt"], p["cap"]
            retries, count, trend = p["retries"], p["count"], p["trend"]
            analysis, auto = p["analysis"], p["auto"]
            with self.lock:
                self.max_fail = (p["max_fail"] if p["max_fail"] > 0
                                 else 10 ** 9)

            if p["timeout"]:
                try:
                    sc.io.set_timeout(float(p["timeout"]))
                except Exception:
                    pass

            def _setup():
                return self._setup(sc, p)

            self._set(status=t("srv.auto_setup") if auto
                      else t("srv.setup"))
            _setup()

            def _retry_note(att, lim, got, tot, msg):
                self._set(warn=t("srv.transfer_recovering", attempt=att,
                                 limit=lim, got=f"{got:,}", total=f"{tot:,}",
                                 message=msg))

            while True:
                if self.stop_flag.is_set():
                    break
                try:
                    if cont and acq.startswith("AVER"):
                        self._set(status=t("srv.averaging"))
                        sc.average_settle(avg)
                    elif cont:
                        sc.run()
                        time.sleep(min(0.8, interval * 0.3))
                        sc.stop()

                    self._set(status=t("srv.reading"))
                    fs, v, meta = sc.read_waveform(
                        ch, mode=mode, fmt=fmt, max_points=cap,
                        retries=retries, on_retry=_retry_note,
                        progress=lambda a, b: self._set(progress=(a, b)))
                    self._set(status=t("srv.analyzing"), progress=(0, 0))
                    r = analyze(v, fs, meta=meta, **analysis)
                except ScopeError as exc:
                    if not cont:
                        raise
                    if self.stop_flag.is_set() or self.scope is not sc:
                        # Stop or Disconnect, not a dropout: leave the link
                        # alone instead of reconnecting it.
                        break
                    with self.lock:
                        self.fails += 1
                        fails = self.fails
                    self._set(warn=t("srv.measure_failed", n=fails,
                                     error=exc),
                              status=t("srv.link_trouble"), progress=(0, 0))
                    if fails >= self.max_fail:
                        raise ScopeError(
                            t("srv.fail_limit", n=fails, error=exc)) from exc
                    relinked = bool(getattr(sc, "alive", True))
                    if not relinked:
                        try:
                            sc.reconnect(notify=lambda m: self._set(warn=m))
                            relinked = True
                        except ScopeError as exc2:
                            self._set(warn=t("srv.relink_failed",
                                             error=exc2))
                    if relinked:
                        # The instrument may have come back from a power
                        # cut: re-apply memory depth, HRES, vertical scale.
                        try:
                            self._set(status=t("srv.resetup"))
                            _setup()
                            self._set(warn=t("srv.link_back"))
                        except ScopeError as exc3:
                            relinked = False
                            self._set(warn=t("srv.resetup_failed",
                                             error=exc3))
                    with self.lock:
                        self.reconnects = int(getattr(sc, "reconnects", 0))
                    back = (interval if relinked
                            else min(interval * (2 ** min(fails - 1, 4)), 60.0))
                    t_end = time.time() + max(interval, back)
                    while time.time() < t_end and not self.stop_flag.is_set():
                        time.sleep(0.05)
                    continue

                with self.lock:
                    self.fails = 0
                    self.warn = ""
                    self.recoveries += int(meta.get("transfer_recoveries", 0) or 0)
                    self.reconnects = int(getattr(sc, "reconnects", 0))

                self._publish(r, v, meta)
                if trend:
                    try:
                        append_trend(trend, r)
                    except Exception as exc:
                        self._set(warn=t("srv.trend_failed", error=exc))
                with self.lock:
                    self.done += 1
                    n_done = self.done
                if not cont or self.stop_flag.is_set():
                    break
                if count and n_done >= count:
                    self._set(status=t("srv.done_n", n=n_done))
                    break
                t_end = time.time() + interval
                while time.time() < t_end and not self.stop_flag.is_set():
                    time.sleep(0.05)
        except ScopeError as exc:
            # A link or protocol error: one line is enough, a traceback
            # would only be noise.
            self._set(error=str(exc), status=t("srv.error"))
            print(t("srv.measure_stopped", error=exc))
        except Exception as exc:
            self._set(error=str(exc), status=t("srv.error"))
            traceback.print_exc()
        finally:
            self._set(busy=False, continuous=False, task=None,
                      progress=(0, 0))

    # -- state ---------------------------------------------------------
    def state(self) -> dict:
        with self.lock:
            return {
                "connected": self.scope is not None,
                "idn": self.idn, "resource": self.resource,
                "busy": self.busy, "continuous": self.continuous,
                "task": self.task, "task_id": self.task_id,
                "status": self.status, "error": self.error,
                "progress": list(self.progress), "seq": self.seq,
                "warn": self.warn,
                "link_ok": (self.scope is None
                            or bool(getattr(self.scope, "alive", True))),
                "fails": self.fails,
                "done": self.done,
                "timeout": self.timeout,
                "recoveries": self.recoveries,
                "reconnects": self.reconnects,
                "can_restart": ALLOW_RESTART,
                "version": __version__,
                "sweep": ({"active": self.sweep["active"],
                           "i": self.sweep["i"], "n": self.sweep["n"],
                           "seq": self.sweep_seq}
                          if self.sweep else None),
                "fresp": ({"active": self.fresp["active"],
                           "i": self.fresp["i"], "n": self.fresp["n"],
                           "seq": self.fresp_seq}
                          if self.fresp else None),
                "can_sweep": bool(self.scope is not None
                                  and _has_generator(self.scope)),
                "language": current_language(),
                "profile": self.profile["name"],
                "hardware": self.profile["hardware"],
                "max_mem": self.profile["max_mem"],
                "windows": available_windows(),
                "demos": _demo_list(),
                "default_window": DEFAULT_WINDOW,
                "defaults": {"cycles": self.profile["cycles"],
                             "harmonics": self.profile["harmonics"],
                             "sinefit": self.profile["sinefit"]},
                "settings": self.settings.snapshot(),
                "settings_path": self.settings.path,
                "settings_error": self.settings.error,
            }


# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "rigol-thd"
    protocol_version = "HTTP/1.1"
    state: AppState = None          # bound at class level

    def log_message(self, fmt, *args):
        if os.environ.get("RIGOL_THD_HTTPLOG"):
            super().log_message(fmt, *args)

    # -- helpers -------------------------------------------------------
    def _send(self, code, body: bytes, ctype="application/json; charset=utf-8",
              fname: str | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if fname:
            self.send_header("Content-Disposition",
                             f'attachment; filename="{fname}"')
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False,
                                    default=str).encode("utf-8"))

    def _err(self, msg, code=400):
        self._send(code, json.dumps({"error": str(msg)}).encode("utf-8"))

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    # -- routing -------------------------------------------------------
    def do_GET(self):
        p = self.path.split("?")[0].rstrip("/") or "/"
        st = self.state
        try:
            if p == "/":
                self._send(200, render_page().encode("utf-8"),
                           "text/html; charset=utf-8")
            elif p == "/api/state":
                self._json(st.state())
            elif p == "/api/result":
                with st.lock:
                    pay = st.payload
                if pay is None:
                    return self._err(t("err.no_result"), 404)
                self._json(pay)
            elif p == "/api/settings":
                self._json({"settings": st.settings.snapshot(),
                            "path": st.settings.path,
                            "error": st.settings.error})
            elif p == "/api/languages":
                from .i18n import available, user_dir
                self._json({"current": current_language(),
                            "languages": available(),
                            "user_dir": user_dir()})
            elif p == "/api/benchmark":
                from .tuning import benchmark
                self._json(benchmark(250_000))
            elif p == "/api/fresp":
                pay = st.fresp_payload()
                if pay is None:
                    return self._err(t("err.no_fresp"), 404)
                self._json(pay)
            elif p == "/api/sweep":
                pay = st.sweep_payload()
                if pay is None:
                    return self._err(t("err.no_sweep"), 404)
                self._json(pay)
            elif p.startswith("/api/download/"):
                self._download(p.rsplit("/", 1)[-1])
            elif p == "/healthz":
                self._send(200, b"ok", "text/plain")
            else:
                self._err(t("err.not_found"), 404)
        except BrokenPipeError:
            pass
        except Exception as exc:
            traceback.print_exc()
            self._err(exc, 500)

    def do_POST(self):
        p = self.path.split("?")[0].rstrip("/")
        st = self.state
        try:
            if p == "/api/upload":
                # The body is the raw file; _body() must not swallow it as
                # JSON, so this is dispatched before the body is read.
                return self._upload()
            body = self._body()
            if p == "/api/connect":
                st.connect(body.get("resource", ""),
                           timeout=_num(body.get("timeout"), None))
                self._json(st.state())
            elif p == "/api/disconnect":
                st.disconnect()
                self._json(st.state())
            elif p == "/api/measure":
                st.start(body)
                self._json(st.state())
            elif p == "/api/sweep":
                st.start_sweep(body)
                self._json(st.state())
            elif p == "/api/fresp":
                st.start_fresp(body)
                self._json(st.state())
            elif p == "/api/restart":
                if not ALLOW_RESTART:
                    return self._err(t("err.restart_disabled"), 403)
                _restart_process()
                self._json({"ok": True, "restarting": True,
                            "cmd": " ".join(_RESTART_CMD)})
            elif p == "/api/reconnect":
                st.relink()
                self._json(st.state())
            elif p == "/api/stop":
                st.stop()
                self._json(st.state())
            elif p == "/api/settings":
                if "resource" in body and body["resource"]:
                    st.settings.remember_resource(body["resource"])
                patch = {k: body[k] for k in ("autoconnect",) if k in body}
                if "measure" in body:
                    patch["measure"] = body["measure"]
                if "language" in body:
                    # An unknown code falls back to English rather than
                    # raising, so a typo cannot lock the interface up.
                    from .i18n import set_language
                    patch["language"] = set_language(body["language"])
                if patch:
                    st.settings.update(patch)
                self._json({"ok": not st.settings.error,
                            "language": current_language(),
                            "settings": st.settings.snapshot(),
                            "path": st.settings.path,
                            "error": st.settings.error})
            else:
                self._err(t("err.not_found"), 404)
        except BrokenPipeError:
            pass
        except Exception as exc:
            self._err(exc, 400)

    #: Largest file that may be uploaded (so a Pi does not run out of RAM)
    MAX_UPLOAD = 64 << 20

    def _upload(self) -> None:
        """Analyse a CSV/NPY file that arrived as the raw request body.

        Request headers:
          X-Filename : the file name (its extension picks CSV or NPY)
          X-Config   : the measurement settings (cfg) as JSON; its ``fs``
                       field gives the sample rate (--fs)
        """
        st = self.state
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return self._err(t("err.file_empty"), 400)
        if n > self.MAX_UPLOAD:
            # We answer without reading the body, so the connection has to
            # close or the next request would read the leftover bytes.
            self.close_connection = True
            return self._err(t("err.file_too_large",
                               size=f"{n / 1048576:.0f}",
                               limit=self.MAX_UPLOAD >> 20), 413)
        name = (self.headers.get("X-Filename") or "data.csv").strip()
        name = os.path.basename(name)[:120] or "data.csv"
        try:
            cfg = json.loads(self.headers.get("X-Config") or "{}")
            if not isinstance(cfg, dict):
                cfg = {}
        except Exception:
            cfg = {}
        data = self.rfile.read(n)
        try:
            out = st.analyze_file(name, data, cfg)
        except Exception as exc:
            return self._err(exc, 400)
        out["state"] = st.state()
        self._json(out)

    # -- downloads -------------------------------------------------------
    def _download(self, kind: str):
        st = self.state
        if kind in ("sweep", "sweep.csv", "sweep_json"):
            return self._download_sweep(kind)
        if kind in ("fresp", "fresp_json", "fresp_png"):
            return self._download_fresp(kind)
        with st.lock:
            last = st.last
        if last is None:
            return self._err(t("err.no_result"), 404)
        r, v, meta = last
        stamp = time.strftime("%Y%m%d_%H%M%S")
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            if kind == "txt":
                data = format_text(r, meta).encode("utf-8")
                return self._send(200, data, "text/plain; charset=utf-8",
                                  f"thd_{stamp}.txt")
            path = os.path.join(d, "o")
            if kind == "csv":
                write_csv(r, path, meta); name = f"thd_{stamp}.csv"
            elif kind == "json":
                write_json(r, path, meta); name = f"thd_{stamp}.json"
            elif kind == "spectrum":
                write_spectrum_csv(path, r, fmax=r.f0 * (len(r.harmonics) + 3))
                name = f"spectrum_{stamp}.csv"
            elif kind == "wave":
                dec = max(1, v.size // 200_000)
                write_waveform_csv(path, r.fs, v, dec)
                name = f"waveform_{stamp}.csv"
            elif kind == "pdf":
                limit = _num((st.settings.get("measure") or {}).get("limit"),
                             None)
                write_pdf(r, path, meta, v, limit)
                with open(path, "rb") as fh:
                    return self._send(200, fh.read(), "application/pdf",
                                      f"thd_{stamp}.pdf")
            elif kind == "png":
                # matplotlib is optional: it is missing on most Pi builds,
                # and that is a 503, not a crash.  The import succeeds
                # either way; the call is what refuses.
                try:
                    from .plotting import plot_to_png
                    plot_to_png(r, path, v)
                except (ImportError, RuntimeError) as exc:
                    return self._err(exc, 503)
                with open(path, "rb") as fh:
                    return self._send(200, fh.read(), "image/png",
                                      f"thd_{stamp}.png")
            else:
                return self._err(t("err.unknown_download"), 404)
            with open(path, "rb") as fh:
                data = fh.read()
        ctype = ("application/json" if kind == "json"
                 else "text/csv; charset=utf-8")
        self._send(200, data, ctype, name)


    def _download_sweep(self, kind: str):
        from .sweep import write_sweep_csv
        pay = self.state.sweep_payload()
        if pay is None or not pay["points"]:
            return self._err(t("err.no_sweep"), 404)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        if kind == "sweep_json":
            return self._send(200, json.dumps(pay, indent=1).encode("utf-8"),
                              "application/json", f"sweep_{stamp}.json")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "sweep.csv")
            write_sweep_csv(path, pay["points"])
            with open(path, "rb") as fh:
                data = fh.read()
        self._send(200, data, "text/csv; charset=utf-8", f"sweep_{stamp}.csv")

    def _download_fresp(self, kind: str):
        from . import freqresp as fr
        pay = self.state.fresp_payload()
        if pay is None or not pay["points"]:
            return self._err(t("err.no_fresp"), 404)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        if kind == "fresp_json":
            return self._send(200, json.dumps(pay, indent=1,
                                              ensure_ascii=False)
                              .encode("utf-8"),
                              "application/json", f"fresp_{stamp}.json")
        with tempfile.TemporaryDirectory() as d:
            if kind == "fresp_png":
                path = os.path.join(d, "fresp.png")
                try:
                    from .plotting import plot_fresp
                    plot_fresp(pay["points"], pay["summary"], path)
                except (ImportError, RuntimeError) as exc:
                    return self._err(exc, 503)
                with open(path, "rb") as fh:
                    return self._send(200, fh.read(), "image/png",
                                      f"fresp_{stamp}.png")
            path = os.path.join(d, "fresp.csv")
            fr.write_csv(path, pay["points"])
            with open(path, "rb") as fh:
                data = fh.read()
        self._send(200, data, "text/csv; charset=utf-8", f"fresp_{stamp}.csv")


# --------------------------------------------------------------------------
#: The interface's "Restart" button (turned off with --no-restart)
ALLOW_RESTART = True

#: The command captured at start-up; the process re-runs itself with it.
_RESTART_CMD: list[str] = []
_RESTART_CWD = ""

#: The listening server, so the restart can free the port before respawning.
_HTTPD = None
#: Windows: set when serve_forever() was stopped for a restart.
_RESTART_PENDING = False


def _capture_restart_cmd() -> None:
    """Remember the command that starts this process again, unchanged.

    The platform-dependent part (``-m rigol_thd`` versus an installed
    ``rigol-thd.exe``) is in platformsupport.restart_command.
    """
    global _RESTART_CMD, _RESTART_CWD
    _RESTART_CMD = restart_command(list(sys.argv))
    _RESTART_CWD = os.getcwd()


def _restart_process(delay: float = 0.6) -> None:
    """Start the program again in place of this process, answer sent first.

    On Unix this is ``os.execv``: the PID survives, so systemd does not
    count it against ``Restart=``.  Windows has no real exec, so there the
    replacement is spawned and this process exits -- which means the port
    has to be given up first, hence the server_close below.
    """
    def go() -> None:
        time.sleep(delay)
        st = Handler.state
        if st is not None:
            try:
                st.stop()
                st.disconnect()
            except Exception:
                pass
        print("\n  " + t("srv.restart_requested",
                         cmd=" ".join(_RESTART_CMD)))
        sys.stdout.flush()
        sys.stderr.flush()
        if is_windows() and _HTTPD is not None:
            # Closing the socket under serve_forever() makes its select()
            # raise WinError 10038 and the process dies before the
            # replacement is spawned.  Stop the loop instead and let the
            # main thread close the port and respawn (see run_web).
            global _RESTART_PENDING
            _RESTART_PENDING = True
            _HTTPD.shutdown()
            return
        try:
            replace_process(_RESTART_CMD, _RESTART_CWD)
        except Exception as exc:      # if that fails the process must die,
            print(t("srv.restart_failed", error=exc))   # so that the service
            sys.stdout.flush()                          # manager takes over
            os._exit(1)
    threading.Thread(target=go, daemon=True).start()


def _lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def run_web(port: int = 8080, bind: str = "0.0.0.0", *, profile: str = "auto",
            resource: str = "", connect: bool = False,
            trend: str | None = None, state_file: str | None = None,
            allow_restart: bool = True, language: str | None = None) -> int:
    global ALLOW_RESTART
    ALLOW_RESTART = bool(allow_restart)
    _capture_restart_cmd()
    prof = get_profile(profile)
    cfgstore = Settings(state_file)
    # --lang beats the environment variable, which beats the stored choice.
    from .i18n import current_meta, init_from_settings
    init_from_settings(cfgstore, language)
    st = AppState(prof, resource=resource, trend=trend, settings=cfgstore)
    # --connect forces it for this run; otherwise the stored preference
    # decides.
    want = connect or bool(cfgstore.get("autoconnect"))
    if want and st.resource:
        try:
            st.connect(st.resource)
            print("  " + t("cli.connected", idn=st.idn))
        except Exception as exc:
            print(t("srv.autoconnect_failed", resource=st.resource,
                    error=exc))

    Handler.state = st

    # SO_REUSEADDR (on by default) is what lets a restart take the port
    # back immediately, but on Windows it would also let this process bind
    # a port another instance is already serving -- so ask there first.
    if is_windows() and port_in_use(bind, port):
        print(t("srv.port_in_use", port=port))
        return 1

    class _Server(ThreadingHTTPServer):
        daemon_threads = True

    global _HTTPD
    httpd = _HTTPD = _Server((bind, port), Handler)

    ip = _lan_ip() if bind in ("0.0.0.0", "") else bind
    lang = current_meta()
    width = 9
    def row(label: str, value: str) -> str:
        return f"  {label:<{width}}: {value}"
    print("=" * 62)
    print("  " + t("srv.banner_title"))
    print(row(t("srv.banner_hardware"), prof["hardware"]))
    print(row(t("srv.banner_profile"),
              t("srv.banner_profile_value", name=prof["name"],
                points=f"{prof['max_mem']:,}",
                state=t("web.on") if prof["sinefit"] else t("web.off"))))
    print(row(t("srv.banner_url"), f"http://{ip}:{port}/"))
    print(row(t("srv.banner_language"),
              f"{lang['name']} ({lang['code']})"))
    print(row(t("srv.banner_settings"), cfgstore.path + "  "
              + (t("srv.banner_unwritable") if cfgstore.error
                 else t("srv.banner_managed"))))
    print(row(t("srv.banner_restart"),
              t("srv.banner_restart_on") if ALLOW_RESTART
              else t("srv.banner_restart_off")))
    if bind in ("0.0.0.0", ""):
        print("  " + t("srv.banner_warning1"))
        print("  " + t("srv.banner_warning2"))
    print("=" * 62)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n" + t("srv.shutting_down"))
    finally:
        st.stop()
        st.disconnect()
        httpd.server_close()
    if _RESTART_PENDING:              # Windows: the port is free now
        try:
            replace_process(_RESTART_CMD, _RESTART_CWD)
        except Exception as exc:
            print(t("srv.restart_failed", error=exc))
            sys.stdout.flush()
            return 1
    return 0
