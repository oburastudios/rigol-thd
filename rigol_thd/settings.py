"""Persistence for everything the web interface can change.

The instrument address, the measurement settings and the interface
language live in one JSON file, so the service comes back with the same
configuration after a restart or a power cut and nobody has to SSH in and
edit anything.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading

from .platformsupport import config_base, service_dir

#: Fields managed from the interface rather than from /etc/default.
DEFAULTS: dict = {
    "resource": "",
    "recent": [],
    "autoconnect": False,
    "language": "",              # "" -> English, the built-in default
    "measure": {
        "ch": 1,
        "acq": "HRESolution",
        "averages": 16,
        "coupling": "AC",
        "bwlimit": "auto",
        "f0": None,
        "cycles": None,          # None -> the profile's default
        "harmonics": None,
        "window": None,
        "hp": None,
        "bw": None,
        "limit": None,
        "sinefit": None,
        "interval": 5.0,
        # --- advanced command-line options (None -> default/profile) ---
        "auto": True,            # --auto
        "oversample": None,      # --oversample
        "vdiv": None,            # --vdiv
        "autoscale": True,       # --no-autoscale
        "probe": None,           # --probe
        "max_mem": None,         # --max-mem
        "mode": "RAW",           # --mode
        "fmt": "WORD",           # --fmt
        "points": None,          # --points
        "kaiser_beta": None,     # --kaiser-beta
        "exclude": None,         # --exclude
        "sinefit_max": None,     # --sinefit-max
        "timeout": None,         # --timeout
        "retries": None,         # --retries
        "max_fail": None,        # --max-fail
        "count": None,           # --count
        "trend": None,           # --trend
        "fs": None,              # --fs (file analysis)
    },
}

MAX_RECENT = 8
_ENV = "RIGOL_THD_STATE"


def default_path() -> str:
    """Where the settings file lives.

    1. the RIGOL_THD_STATE environment variable
    2. /var/lib/rigol-thd  (the systemd unit makes this writable; Unix only)
    3. the per-user configuration directory:
       ~/.config/rigol-thd/settings.json, or
       %APPDATA%\\rigol-thd\\settings.json on Windows
    """
    env = os.environ.get(_ENV)
    if env:
        return env
    svc = service_dir()
    if svc and os.path.isdir(svc) and os.access(svc, os.W_OK):
        return os.path.join(svc, "settings.json")
    return os.path.join(config_base(), "rigol-thd", "settings.json")


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


class Settings:
    """A small thread-safe store backed by a file."""

    def __init__(self, path: str | None = None):
        self.path = path or default_path()
        self._lock = threading.Lock()
        self.data = dict(DEFAULTS)
        self.error = ""           # surfaced in the interface if unwritable
        self.load()

    # -- read / write ----------------------------------------------------
    def load(self) -> dict:
        from .i18n import t
        try:
            with open(self.path, encoding="utf-8") as fh:
                disk = json.load(fh)
            if isinstance(disk, dict):
                with self._lock:
                    self.data = _merge(DEFAULTS, disk)
        except FileNotFoundError:
            pass
        except Exception as exc:
            self.error = t("err.settings_read", path=self.path, error=exc)
        return self.snapshot()

    def save(self) -> bool:
        """Write atomically; on failure the program carries on regardless."""
        from .i18n import t
        try:
            d = os.path.dirname(self.path)
            if d:
                os.makedirs(d, exist_ok=True)
            with self._lock:
                payload = json.dumps(self.data, ensure_ascii=False, indent=2)
            fd, tmp = tempfile.mkstemp(dir=d or ".", prefix=".settings-")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(payload + "\n")
                os.replace(tmp, self.path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
            self.error = ""
            return True
        except Exception as exc:
            self.error = t("err.settings_write", path=self.path, error=exc)
            return False

    # -- access ----------------------------------------------------------
    def snapshot(self) -> dict:
        with self._lock:
            return json.loads(json.dumps(self.data))

    def get(self, key: str, default=None):
        with self._lock:
            return self.data.get(key, default)

    def update(self, patch: dict, save: bool = True) -> dict:
        with self._lock:
            self.data = _merge(self.data, patch or {})
        if save:
            self.save()
        return self.snapshot()

    def remember_resource(self, resource: str, save: bool = True) -> dict:
        """Update the address and the recent list after a good connection."""
        resource = (resource or "").strip()
        if not resource:
            return self.snapshot()
        with self._lock:
            recent = [r for r in self.data.get("recent", []) if r != resource]
            recent.insert(0, resource)
            self.data["recent"] = recent[:MAX_RECENT]
            self.data["resource"] = resource
        if save:
            self.save()
        return self.snapshot()

    def remember_measure(self, cfg: dict, save: bool = True) -> dict:
        keep = {k: cfg.get(k) for k in DEFAULTS["measure"] if k in cfg}
        return self.update({"measure": keep}, save=save)
