"""Reading saved waveform files (CSV / NPY).

The command line (``--from-csv``, ``--from-npy``, ``--fs``) and the web
interface's file upload share this code, so the same file gives the same
answer whichever way it is fed in.
"""
from __future__ import annotations

import csv as _csv
import io
import math
import os
import time

import numpy as np

from .i18n import t


class WaveFileError(ValueError):
    """The file could not be read, or its contents made no sense."""


def load_npy(path: str, fs: float | None) -> tuple[float, np.ndarray]:
    try:
        v = np.load(path, allow_pickle=False)
    except Exception as exc:
        raise WaveFileError(t("err.file_unreadable",
                              name=os.path.basename(path),
                              error=exc)) from exc
    return _need_fs(fs, path), np.asarray(v, dtype=float).ravel()


def load_csv(source, fs: float | None,
             name: str = "data.csv") -> tuple[float, np.ndarray]:
    """Read a CSV of ``time,volt`` or a single volt column.

    ``source`` may be a path or the text itself.  When there is a time
    column and no ``fs`` was given, the sample rate comes from the median
    of the time differences.
    """
    if isinstance(source, (bytes, bytearray)):
        source = source.decode("utf-8", "replace")
    if isinstance(source, str) and ("\n" in source or "," in source):
        fh, close = io.StringIO(source), False
    else:
        name = os.path.basename(str(source))
        try:
            fh, close = open(source, newline="", encoding="utf-8"), True
        except OSError as exc:
            raise WaveFileError(t("err.file_open", name=name,
                                  error=exc)) from exc

    rows: list[list[float]] = []
    tcol = None
    try:
        rd = _csv.reader(fh)
        first = True
        for row in rd:
            if not row or row[0].lstrip().startswith("#"):
                continue
            try:
                vals = [float(x) for x in row if x.strip() != ""]
            except ValueError:
                if first:
                    low = [c.strip().lower() for c in row]
                    tcol = 0 if any("time" in c or "zaman" in c
                                    for c in low) else None
                    first = False
                continue
            first = False
            rows.append(vals)
    finally:
        if close:
            fh.close()

    if not rows:
        raise WaveFileError(t("err.file_no_numbers", name=name))
    width = max(len(r) for r in rows)
    rows = [r for r in rows if len(r) == width]
    arr = np.asarray(rows, dtype=float)
    if arr.ndim == 1:
        arr = arr[:, None]
    if arr.shape[1] >= 2:
        tcol = 0 if tcol is None else tcol
        time_col = arr[:, tcol]
        v = arr[:, 1 if tcol == 0 else 0]
        if fs is None and time_col.size > 1:
            dt = float(np.median(np.diff(time_col)))
            fs = 1.0 / dt if dt > 0 else None
    else:
        v = arr[:, 0]
    return _need_fs(fs, name), np.asarray(v, dtype=float).ravel()


def _need_fs(fs: float | None, name: str) -> float:
    if fs is None or not math.isfinite(float(fs)) or float(fs) <= 0:
        raise WaveFileError(t("err.file_no_rate",
                              name=os.path.basename(str(name))))
    return float(fs)


def file_meta(name: str, fs: float, n: int) -> dict:
    """Measurement metadata for data that came from a file."""
    return {
        "idn": t("file.source", name=os.path.basename(name)),
        "model": t("file.model"), "channel": "-", "format": "-", "mode": "-",
        "points": int(n), "sample_rate": float(fs), "acq_type": "-",
        "source_file": os.path.basename(name),
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def load_wave(path: str, fs: float | None = None
              ) -> tuple[float, np.ndarray, dict]:
    """Read CSV or NPY by extension; return (fs, volts, metadata)."""
    if str(path).lower().endswith(".npy"):
        fs_out, v = load_npy(path, fs)
    else:
        fs_out, v = load_csv(path, fs)
    if v.size < 16:
        raise WaveFileError(t("err.file_too_short",
                              name=os.path.basename(str(path)), n=v.size))
    return fs_out, v, file_meta(path, fs_out, v.size)
