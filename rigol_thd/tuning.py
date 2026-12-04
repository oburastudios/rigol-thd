"""Recognise the hardware and pick sensible defaults for it.

An old Raspberry Pi and a desktop differ by up to fifty times in speed; a
ten-megapoint FFT takes minutes on a Pi 1.  Record length, sine-fit size
and spectrum resolution are trimmed per platform here.
"""
from __future__ import annotations

import os
import platform
import time

from .i18n import t
from .platformsupport import memory_mb

PROFILES: dict[str, dict] = {
    # memory depth cap, sine fit, cycles, harmonics, chart pixels
    "pi1": dict(
        label="Raspberry Pi 1 / Zero (ARMv6, single core)",
        max_mem=250_000, sinefit=False, sinefit_max=32_768,
        cycles=100, harmonics=15, spectrum_px=700, wave_px=600,
    ),
    "pi2": dict(
        label="Raspberry Pi 2 (Cortex-A7 x4)",
        max_mem=500_000, sinefit=True, sinefit_max=65_536,
        cycles=150, harmonics=20, spectrum_px=900, wave_px=800,
    ),
    "pi3": dict(
        label="Raspberry Pi 3 / Zero 2 (Cortex-A53 x4)",
        max_mem=1_000_000, sinefit=True, sinefit_max=65_536,
        cycles=200, harmonics=20, spectrum_px=1100, wave_px=900,
    ),
    "pi4": dict(
        label="Raspberry Pi 4 / 5 / CM4",
        max_mem=5_000_000, sinefit=True, sinefit_max=262_144,
        cycles=200, harmonics=20, spectrum_px=1400, wave_px=1200,
    ),
    "desktop": dict(
        label="Desktop / laptop",
        max_mem=10_000_000, sinefit=True, sinefit_max=262_144,
        cycles=200, harmonics=20, spectrum_px=1600, wave_px=1400,
    ),
}

PROFILE_NAMES = list(PROFILES) + ["auto"]


def _dt_model() -> str:
    for path in ("/proc/device-tree/model", "/sys/firmware/devicetree/base/model"):
        try:
            with open(path, "rb") as fh:
                return fh.read().decode("utf-8", "replace").strip("\x00 \n")
        except OSError:
            continue
    return ""


def _mem_mb() -> float:
    """Total memory in MiB; 0.0 when the machine does not say."""
    return memory_mb()


def detect_profile() -> tuple[str, str]:
    """Return (profile name, a description of the detected hardware)."""
    model = _dt_model()
    low = model.lower()
    name = None
    if "raspberry pi" in low:
        if "raspberry pi 5" in low or "raspberry pi 4" in low or "400" in low \
                or "compute module 4" in low or "compute module 5" in low:
            name = "pi4"
        elif "raspberry pi 3" in low or "zero 2" in low:
            name = "pi3"
        elif "raspberry pi 2" in low:
            name = "pi2"
        else:
            name = "pi1"          # Pi 1 A/B, Zero, Zero W, Compute Module 1
    if name is None:
        mach = platform.machine().lower()
        if mach.startswith("armv6"):
            name = "pi1"
        elif mach.startswith("armv7"):
            name = "pi2"
        elif mach in ("aarch64", "arm64") and _mem_mb() < 1500:
            name = "pi3"
        else:
            name = "desktop"

    # Clamp by RAM: ten megapoints of float64 is 80 MB, and intermediate
    # arrays push that to three or four times as much.  A 1 GB board shows
    # only ~900 MiB (the GPU takes its share), so the pi2 cap starts below
    # 800 -- with 1200 the Pi 3 never got its own profile.
    mb = _mem_mb()
    order = ["pi1", "pi2", "pi3", "pi4", "desktop"]
    cap = None
    if 0 < mb < 600:
        cap = "pi1"
    elif 0 < mb < 800:
        cap = "pi2"
    elif 0 < mb < 2500:
        cap = "pi3"
    if cap and order.index(name) > order.index(cap):
        name = cap

    desc = model or f"{platform.machine()} / {platform.system()}"
    if mb:
        desc += t("tuning.ram", mb=f"{mb:.0f}")
    try:
        desc += t("tuning.cores", n=os.cpu_count())
    except Exception:
        pass
    return name, desc


def get_profile(name: str = "auto") -> dict:
    """Return a profile dict; "auto" picks one from the hardware."""
    if name in (None, "", "auto"):
        key, desc = detect_profile()
    else:
        key, desc = name, t("tuning.manual", name=name)
        if key not in PROFILES:
            raise ValueError(t("err.unknown_profile", name=name,
                               options=", ".join(PROFILE_NAMES)))
    p = dict(PROFILES[key])
    p["name"] = key
    p["hardware"] = desc
    return p


# --------------------------------------------------------------------------
def benchmark(points: int = 1_000_000, harmonics: int = 20) -> dict:
    """Time what a measurement costs on this machine.

    Needs no instrument: it runs the analysis path over synthetic data.
    """
    import numpy as np

    from .analysis import analyze, power_spectrum

    prof = get_profile("auto")
    fs = 120_000.0
    t = np.arange(points) / fs
    rng = np.random.default_rng(1)
    v = (np.sin(2 * np.pi * 1000 * t)
         + 1e-3 * np.sin(2 * np.pi * 3000 * t)
         + rng.normal(0, 3e-5, points))

    t0 = time.perf_counter()
    power_spectrum(v, fs)
    t_fft = time.perf_counter() - t0

    t0 = time.perf_counter()
    analyze(v, fs, max_harmonic=harmonics, sinefit=False)
    t_nofit = time.perf_counter() - t0

    t0 = time.perf_counter()
    analyze(v, fs, max_harmonic=harmonics, sinefit=True,
            sinefit_max=prof["sinefit_max"])
    t_fit = time.perf_counter() - t0

    return {
        "profile": prof["name"], "hardware": prof["hardware"],
        "points": points, "harmonics": harmonics,
        "fft_s": t_fft, "analyze_s": t_nofit, "analyze_with_fit_s": t_fit,
        "sinefit_max": prof["sinefit_max"],
        "recommended_max_mem": prof["max_mem"],
    }
