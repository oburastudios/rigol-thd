"""Tests for the translation layer and the locale files.

Run with:  python3 tests/test_i18n.py

The point of these checks is that a wrong or half-finished translation
must never break the program: a missing key falls back to English, an
unknown language falls back to English, and a bad placeholder prints the
unformatted text rather than raising.
"""
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

results = []


def check(ok: bool, label: str, detail: str = "") -> bool:
    print(f"  {'OK  ' if ok else 'FAIL'}  {label:46s} {detail}")
    results.append(bool(ok))
    return ok


def placeholders(text: str) -> set:
    return set(re.findall(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}", text))


def main() -> int:
    # The user locale directory sits next to settings.json, so the test
    # points RIGOL_THD_STATE at a scratch directory of its own.
    tmp = tempfile.mkdtemp(prefix="rigol-thd-i18n-")
    os.environ["RIGOL_THD_STATE"] = os.path.join(tmp, "settings.json")
    os.environ.pop("RIGOL_THD_LANG", None)

    from rigol_thd import i18n
    from rigol_thd.webpage import PAGE, render

    print("rigol-thd translation tests")
    print("=" * 84)
    try:
        # --- what ships with the package ------------------------------
        codes = i18n.codes()
        check("en" in codes and "tr" in codes, "English and Turkish ship",
              ", ".join(codes))

        pkg = os.path.join(ROOT, "rigol_thd", "locales")
        en = json.load(open(os.path.join(pkg, "en.json"), encoding="utf-8"))
        tr = json.load(open(os.path.join(pkg, "tr.json"), encoding="utf-8"))
        en_keys = set(en) - {"_meta"}
        tr_keys = set(tr) - {"_meta"}
        check(en_keys == tr_keys, "the two files hold the same keys",
              f"{len(en_keys)} keys"
              if en_keys == tr_keys
              else f"only en: {sorted(en_keys - tr_keys)[:3]}, "
                   f"only tr: {sorted(tr_keys - en_keys)[:3]}")

        # A Turkish string with a placeholder English does not have would
        # silently print nothing, so the sets have to match exactly.
        mismatch = [k for k in sorted(en_keys & tr_keys)
                    if placeholders(en[k]) != placeholders(tr[k])]
        check(not mismatch, "placeholders line up in both languages",
              "all match" if not mismatch else f"{mismatch[:4]}")

        meta_ok = all(isinstance(d.get("_meta"), dict)
                      and d["_meta"].get("code") and d["_meta"].get("name")
                      for d in (en, tr))
        check(meta_ok, "both files carry a _meta block",
              f"{en['_meta']['name']} / {tr['_meta']['name']}")

        # --- selection -------------------------------------------------
        check(i18n.set_language("tr") == "tr", "set_language('tr')",
              i18n.current_meta()["name"])
        check(i18n.t("verdict.pass") == tr["verdict.pass"],
              "a translated key comes back in Turkish",
              i18n.t("verdict.pass"))
        check(i18n.set_language("zz") == "en",
              "an unknown code falls back to English", "zz -> en")
        check(i18n.set_language(None) == "en", "an empty code means English")

        # --- lookups never raise ---------------------------------------
        check(i18n.t("no.such.key") == "no.such.key",
              "an unknown key returns the key itself")
        check(i18n.t("err.file_open") == i18n.t("err.file_open"),
              "a missing placeholder does not raise",
              i18n.t("err.file_open")[:34])
        check(i18n.t("err.file_open", name="a.csv", error="x", extra=1)
              .startswith("a.csv"), "extra arguments are ignored")

        # --- a language the user drops in ------------------------------
        user = i18n.user_dir()
        os.makedirs(user, exist_ok=True)
        with open(os.path.join(user, "xx.json"), "w", encoding="utf-8") as fh:
            json.dump({"_meta": {"code": "xx", "name": "Testish",
                                 "english_name": "Testish"},
                       "verdict.pass": "YEP"}, fh)
        found = {d["code"]: d for d in i18n.available()}
        check("xx" in found and not found["xx"]["builtin"],
              "a locale file dropped in by the user is found",
              found.get("xx", {}).get("name", "-"))
        i18n.set_language("xx")
        check(i18n.t("verdict.pass") == "YEP",
              "the user file's own string is used")
        check(i18n.t("verdict.fail") == en["verdict.fail"],
              "everything else falls back to English",
              i18n.t("verdict.fail"))
        cov = i18n.coverage("xx")
        check(cov["translated"] == 1 and cov["total"] == len(en_keys),
              "coverage() reports how complete it is",
              f"{cov['translated']}/{cov['total']}")

        # --- a user file may also replace a built-in language ----------
        with open(os.path.join(user, "en.json"), "w", encoding="utf-8") as fh:
            json.dump({"_meta": {"code": "en", "name": "English"},
                       "verdict.pass": "OKAY"}, fh)
        i18n.set_language("en")
        check(i18n.t("verdict.pass") == "OKAY",
              "a user file overrides the built-in language")
        os.remove(os.path.join(user, "en.json"))

        # --- a broken file must not break the menu ---------------------
        with open(os.path.join(user, "bad.json"), "w", encoding="utf-8") as fh:
            fh.write("{ this is not json")
        codes_now = i18n.codes()
        check("bad" not in codes_now and "en" in codes_now,
              "an unparsable file is skipped, not fatal",
              ", ".join(codes_now))

        # --- the page is rendered per language --------------------------
        i18n.set_language("en")
        page_en = render()
        i18n.set_language("tr")
        page_tr = render()
        i18n.set_language("en")
        check("{{" not in page_en and "{{" not in page_tr,
              "no unreplaced markers are left in the page")
        check('<html lang="en"' in page_en and '<html lang="tr"' in page_tr,
              "the html lang attribute follows the language")
        check(tr["web.measure_settings"] in page_tr
              and en["web.measure_settings"] in page_en,
              "the page text follows the language",
              tr["web.measure_settings"])
        check('"web.spsub"' in page_en and '"plot.level"' in page_en,
              "the strings the JavaScript needs are injected")
        check("{{" in PAGE, "PAGE itself is still the raw template")

        # --- numbers -----------------------------------------------------
        i18n.set_language("tr")
        check(i18n.current_meta()["number_locale"] == "tr-TR",
              "the locale carries a number format", "tr-TR")
    finally:
        i18n.set_language("en")
        os.environ.pop("RIGOL_THD_STATE", None)
        shutil.rmtree(tmp, ignore_errors=True)

    print("=" * 84)
    bad = results.count(False)
    print("all tests passed" if not bad else f"{bad} test(s) failed")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
