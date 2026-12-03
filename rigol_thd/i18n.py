"""Translation layer.

Every string the user ever sees -- command line output, reports, the web
interface -- is looked up by key in a locale file.  Locale files are plain
JSON and live in two places:

1. ``rigol_thd/locales/*.json``            shipped with the package
2. ``<config dir>/locales/*.json``         added by the user

The second directory sits next to ``settings.json`` (see
:func:`rigol_thd.settings.default_path`), so adding a language means
dropping one file there -- no code change, no reinstall.  A user file with
the same code as a built-in one is merged over it key by key, which is the
easiest way to reword a single string without patching the package.

A locale file looks like this::

    {
      "_meta": {"code": "fr", "name": "Francais", "english_name": "French"},
      "app.name": "THD meter",
      "cli.points_read": "{n} points read at {rate}"
    }

Placeholders use :meth:`str.format` syntax.  Anything missing falls back to
English, and a key with no English text either falls back to the key, so a
half-translated file still produces a usable interface.
"""
from __future__ import annotations

import json
import os
import threading

#: Language used when nothing else is configured.  Also the fallback for
#: keys a translation does not define.
DEFAULT_LANGUAGE = "en"

#: Environment variable that overrides the stored preference.
ENV_VAR = "RIGOL_THD_LANG"

_PKG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "locales")

_lock = threading.RLock()
_current = DEFAULT_LANGUAGE
_strings: dict[str, str] = {}
_fallback: dict[str, str] = {}
_meta: dict[str, dict] = {}
_missing: set[str] = set()


class LocaleError(ValueError):
    """A locale file could not be read or is not valid JSON."""


# -- discovery -----------------------------------------------------------
def user_dir() -> str:
    """Directory the user may drop extra locale files into."""
    from .settings import default_path
    return os.path.join(os.path.dirname(default_path()), "locales")


def locale_dirs() -> list[str]:
    """Where locale files are looked for, lowest priority first."""
    dirs = [_PKG_DIR]
    try:
        extra = user_dir()
    except Exception:
        extra = ""
    if extra and extra not in dirs:
        dirs.append(extra)
    return dirs


def _read(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise LocaleError(f"{os.path.basename(path)}: {exc}") from exc
    if not isinstance(data, dict):
        raise LocaleError(f"{os.path.basename(path)}: expected a JSON object")
    return data


def _scan() -> dict[str, list[str]]:
    """Map language code -> the files that define it, lowest priority first.

    A code can have two files: the one in the package and one the user
    dropped next to ``settings.json``.  Both are kept, so the user file
    can override a single string without having to repeat the rest.
    """
    found: dict[str, list[str]] = {}
    for d in locale_dirs():
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for name in names:
            if not name.endswith(".json") or name.startswith("_"):
                continue
            code = os.path.splitext(name)[0].lower()
            found.setdefault(code, []).append(os.path.join(d, name))
    return found


def _read_merged(paths: list[str]) -> dict:
    """Read every file for one language, later files winning."""
    out: dict = {}
    for path in paths:
        try:
            data = _read(path)
        except LocaleError:
            continue              # a broken file must not hide a good one
        meta = dict(out.get("_meta") or {})
        meta.update(data.get("_meta") or {})
        out.update(data)
        if meta:
            out["_meta"] = meta
    return out


def available() -> list[dict]:
    """Languages that can be selected, English first then alphabetical.

    Each entry has ``code``, ``name`` (in that language), ``english_name``,
    ``builtin`` and ``path``.  A file that cannot be parsed is skipped
    rather than breaking the menu.
    """
    out = []
    for code, paths in _scan().items():
        merged = _read_merged(paths)
        if not merged:
            continue              # every file for this code was unreadable
        meta = merged.get("_meta") or {}
        out.append({
            "code": code,
            "name": str(meta.get("name") or code),
            "english_name": str(meta.get("english_name")
                                or meta.get("name") or code),
            "number_locale": str(meta.get("number_locale") or code),
            "builtin": all(os.path.dirname(p) == _PKG_DIR for p in paths),
            "path": paths[-1],
        })
    out.sort(key=lambda d: (d["code"] != DEFAULT_LANGUAGE, d["code"]))
    return out


def codes() -> list[str]:
    return [d["code"] for d in available()]


# -- selection -----------------------------------------------------------
def set_language(code: str | None) -> str:
    """Load a language.  Returns the code actually in use.

    An unknown code falls back to English instead of raising, because a
    stale ``settings.json`` or a removed locale file must not stop the
    program from starting.
    """
    global _current, _strings, _fallback
    want = (code or "").strip().lower() or DEFAULT_LANGUAGE
    files = _scan()
    with _lock:
        # Re-read English every time: it is small, and a user file added
        # since the last call has to be picked up.
        _fallback = _read_merged(files.get(DEFAULT_LANGUAGE) or [])
        if want not in files:
            want = DEFAULT_LANGUAGE
        _strings = (_fallback if want == DEFAULT_LANGUAGE
                    else _read_merged(files[want]))
        _current = want
        _missing.clear()
    return _current


def current() -> str:
    with _lock:
        if not _strings:
            set_language(os.environ.get(ENV_VAR) or DEFAULT_LANGUAGE)
        return _current


def current_meta() -> dict:
    code = current()
    for entry in available():
        if entry["code"] == code:
            return entry
    return {"code": code, "name": code, "english_name": code,
            "number_locale": code, "builtin": True, "path": ""}


def init_from_settings(store=None, override: str | None = None) -> str:
    """Pick the language from, in order: override, env var, settings file."""
    if override:
        return set_language(override)
    env = os.environ.get(ENV_VAR)
    if env:
        return set_language(env)
    stored = ""
    if store is not None:
        try:
            stored = store.get("language") or ""
        except Exception:
            stored = ""
    return set_language(stored or DEFAULT_LANGUAGE)


# -- lookup --------------------------------------------------------------
def t(key: str, /, **kw) -> str:
    """Translate ``key``, filling in ``{placeholders}`` from ``kw``.

    Never raises: an unknown key returns the key itself, and a bad
    placeholder returns the unformatted text.  A report must still print
    when a translation is wrong.
    """
    with _lock:
        if not _strings:
            set_language(os.environ.get(ENV_VAR) or DEFAULT_LANGUAGE)
        text = _strings.get(key)
        if text is None:
            text = _fallback.get(key)
            if text is None:
                _missing.add(key)
                return key
    if not kw:
        return text
    try:
        return text.format(**kw)
    except (KeyError, IndexError, ValueError):
        return text


def has(key: str) -> bool:
    """Is the key defined, in the current language or in English?

    Loads the default language first if nothing has been selected yet, so
    a caller that only asks ``has()`` does not get False for every key.
    """
    with _lock:
        if not _strings:
            set_language(os.environ.get(ENV_VAR) or DEFAULT_LANGUAGE)
        return key in _strings or key in _fallback


def strings(prefix: str = "") -> dict[str, str]:
    """All strings (English merged with the current language).

    Used to hand the web page its text in one go.  ``prefix`` limits the
    result, e.g. ``strings("web.")`` for the browser-side strings only.
    """
    with _lock:
        if not _strings:
            set_language(os.environ.get(ENV_VAR) or DEFAULT_LANGUAGE)
        merged = dict(_fallback)
        merged.update(_strings)
    merged.pop("_meta", None)
    if prefix:
        return {k: v for k, v in merged.items()
                if isinstance(v, str) and k.startswith(prefix)}
    return {k: v for k, v in merged.items() if isinstance(v, str)}


def missing_keys() -> list[str]:
    """Keys asked for that no locale file defines (helps while translating)."""
    with _lock:
        return sorted(_missing)


def coverage(code: str) -> dict:
    """How complete a translation is, compared with English."""
    files = _scan()
    base = set(_read_merged(files.get(DEFAULT_LANGUAGE) or []))
    base.discard("_meta")
    if code not in files:
        raise LocaleError(f"unknown language: {code}")
    have = set(_read_merged(files[code]))
    have.discard("_meta")
    return {
        "code": code,
        "total": len(base),
        "translated": len(base & have),
        "missing": sorted(base - have),
        "extra": sorted(have - base),
    }
