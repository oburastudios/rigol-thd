"""rigol-thd: harmonic distortion measurement for the Rigol MSO5000 series.

Quick start::

    from rigol_thd import MSO5000, analyze, format_text
    with MSO5000("192.168.1.50") as sc:
        sc.auto_setup(1, cycles=200, max_harmonic=20)
        fs, v, meta = sc.read_waveform(1)
    r = analyze(v, fs, meta=meta)
    print(format_text(r, meta))

The reports and the web interface are translated; ``set_language("tr")``
switches them, and dropping a JSON file into the locale directory adds a
language (see :mod:`rigol_thd.i18n`).
"""
__version__ = "2.4.2"

from .analysis import (DEFAULT_WINDOW, Harmonic, ThdResult, analyze,
                       available_windows, harmonic_sine_fit, make_window,
                       power_spectrum)
from .i18n import set_language, t
from .i18n import available as available_languages
from .report import (append_trend, format_text, write_csv, write_html,
                     write_json, write_pdf)

__all__ = [
    "__version__", "analyze", "ThdResult", "Harmonic", "power_spectrum",
    "harmonic_sine_fit", "make_window", "available_windows", "DEFAULT_WINDOW",
    "format_text", "write_csv", "write_json", "write_html", "write_pdf",
    "append_trend", "set_language", "available_languages", "t",
    "MSO5000", "SimScope", "DemoScope", "load_demo", "list_demos",
]


def __getattr__(name):            # load the heavy/optional modules lazily
    if name in ("MSO5000", "ScopeError", "open_transport"):
        from . import scope as _s
        return getattr(_s, name)
    if name == "SimScope":
        from .simulate import SimScope
        return SimScope
    if name in ("DemoScope", "load_demo", "list_demos"):
        from . import demo
        return getattr(demo, name)
    raise AttributeError(name)
