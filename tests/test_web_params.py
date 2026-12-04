"""Does every command-line measurement option have a web control?

Run with:  python3 tests/test_web_params.py

Four layers are checked at once:
  1. is there a field in the HTML form?
  2. does cfg() send that field to the server?
  3. does settings.py store it permanently?
  4. does the server (_run) actually use the value?
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rigol_thd.cli import build_parser                        # noqa: E402
from rigol_thd.settings import DEFAULTS                       # noqa: E402
from rigol_thd.webpage import PAGE                            # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
WEBAPP = open(os.path.join(os.path.dirname(HERE), "rigol_thd", "webapp.py"),
              encoding="utf-8").read()

#: command-line option -> the cfg key the web interface uses
MAPPED = {
    "--from-csv": "__upload__", "--from-npy": "__upload__",
    "--ch": "ch", "--acq": "acq", "--averages": "averages",
    "--coupling": "coupling", "--bwlimit": "bwlimit", "--f0": "f0",
    "--cycles": "cycles", "--harmonics": "harmonics", "--window": "window",
    "--hp": "hp", "--bw": "bw", "--limit": "limit", "--watch": "interval",
    "--auto": "auto", "--oversample": "oversample", "--vdiv": "vdiv",
    "--no-autoscale": "autoscale", "--probe": "probe", "--max-mem": "max_mem",
    "--mode": "mode", "--fmt": "fmt", "--points": "points",
    "--kaiser-beta": "kaiser_beta", "--exclude": "exclude",
    "--no-sinefit": "sinefit", "--sinefit-max": "sinefit_max",
    "--timeout": "timeout", "--retries": "retries", "--max-fail": "max_fail",
    "--count": "count", "--trend": "trend", "--fs": "fs",
}

#: evaluated in the browser rather than on the server
CLIENT_SIDE = {"limit": "the PASS/FAIL box is drawn in the browser"}

#: options with their own control, or that only mean something while the
#: server is starting; each one carries its justification.
EXEMPT = {
    "-h": "argparse", "--help": "argparse", "--version": "argparse",
    "--scope": "the address box in the top bar",
    "--sim": "the Simulation button in the top bar",
    "--demo": "the bundled-data menu in the top bar",
    "--list-demos": "the bundled-data menu already lists them",
    "--verbose": "a server log, not an interface setting",
    "--out": "the download buttons (/api/download)",
    "--format": "the download buttons (/api/download)",
    "--dark": "the theme button",
    "--quiet": "command-line output only",
    "--json-stdout": "command-line output only",
    "--lang": "the language picker in the top bar",
    "--list-languages": "the language picker already lists them",
    "--web": "an option that starts the server",
    "--bind": "an option that starts the server",
    "--connect": "an option that starts the server",
    "--profile": "an option that starts the server",
    "--state-file": "an option that starts the server",
    "--no-restart": "a safety switch; it hides the button in the interface",
    "--benchmark": "the /api/benchmark endpoint",
    "--gui": "a separate interface",
    "--selftest": "a command-line check",
    "--sweep-level": "the Level sweep card (from, to, steps)",
    "--gen-freq": "the Level sweep card (frequency)",
    "--gen-source": "the Level sweep card (generator)",
    "--sweep-settle": "the Level sweep card (settle)",
    "--sweep-scale": "the Level sweep card (vertical scale)",
    "--fresp": "the Frequency response card (from, to, points)",
    "--fresp-level": "the Frequency response card (level)",
    "--fresp-in": "the Frequency response card (input channel)",
    "--fresp-atten": "the Frequency response card (output attenuator)",
}

#: The sweep options are not measurement settings: they have their own
#: card, whose fields have to exist all the same.
SWEEP_FIELDS = {
    "--sweep-level": ("swa", "swb", "swn"), "--gen-freq": ("swf",),
    "--gen-source": ("swsrc",), "--sweep-settle": ("sws",),
    "--sweep-scale": ("swscale",),
    "--fresp": ("fra", "frb", "frn", "frout", "frsrc", "frs", "bfr"),
    "--fresp-level": ("frlvl",), "--fresp-in": ("frin",),
    "--fresp-atten": ("fratt",),
}


def form_ids() -> set:
    return set(re.findall(r"id=['\"]([a-zA-Z0-9_]+)['\"]", PAGE))


def cfg_keys() -> set:
    """The keys in the body of cfg()."""
    m = re.search(r"function cfg\(\)\{(.*?)\n\n", PAGE, re.S)
    body = m.group(1) if m else ""
    return set(re.findall(r"(?:^|[,{\s])([a-z_][a-z0-9_]*)\s*:", body))


def main() -> int:
    print("command line <-> web interface parameter check")
    print("=" * 76)
    parser = build_parser()
    # argparse %-formats every help text: a bare % (as in %APPDATA%) made
    # --help crash from the first release on
    try:
        parser.format_help()
        help_ok = True
    except (ValueError, TypeError) as exc:
        help_ok = False
        print(f"  FAIL  --help crashes: {exc}")
    opts = [a.option_strings[0] for g in parser._action_groups
            for a in g._group_actions if a.option_strings]

    keys = cfg_keys()
    ids = form_ids()
    saved = set(DEFAULTS["measure"])
    fails = 0 if help_ok else 1

    unknown = [o for o in opts if o not in MAPPED and o not in EXEMPT]
    if unknown:
        print(f"  FAIL  option(s) missing from the map: {unknown}")
        print("        (a new --option has to go into MAPPED or EXEMPT)")
        fails += 1

    print(f"\n  settable in the interface ({len(MAPPED)}):")
    for opt in opts:
        key = MAPPED.get(opt)
        if not key:
            continue
        problems, how = [], ""
        if key == "__upload__":
            # analysis from a file: the /api/upload endpoint plus the form
            if "/api/upload" not in WEBAPP:
                problems.append("no /api/upload endpoint")
            if "/api/upload" not in PAGE or "wfile" not in ids:
                problems.append("no file field in the form")
            how = "file upload (/api/upload)"
        else:
            if key not in keys:
                problems.append("cfg() does not send it")
            if key not in saved:
                problems.append("not stored permanently")
            if key in CLIENT_SIDE:
                how = CLIENT_SIDE[key]
                if f"$('{'lim' if key == 'limit' else key}')" not in PAGE:
                    problems.append("the browser does not use it either")
            elif (f'cfg.get("{key}"' not in WEBAPP
                  and f"cfg.get('{key}'" not in WEBAPP):
                problems.append("the server does not use it")
        ok = not problems
        fails += 0 if ok else 1
        print(f"    {'OK  ' if ok else 'FAIL'}  {opt:18s} -> "
              f"{('cfg.' + key) if key != '__upload__' else 'file upload':22s}"
              f"{('  ' + how) if (ok and how) else ''}"
              f"{'' if ok else '  !! ' + ', '.join(problems)}")

    print(f"\n  own control, or belongs to the server start-up "
          f"({len(EXEMPT)}):")
    for opt in opts:
        if opt in EXEMPT:
            print(f"    --    {opt:18s}  {EXEMPT[opt]}")

    for opt, fields in SWEEP_FIELDS.items():
        gone = [f for f in fields if f not in ids]
        if gone:
            print(f"\n  FAIL  {opt}: no field {gone} on the sweep card")
            fails += 1

    # are the form fields really on the page (the ids cfg() uses)?
    missing = [m for m in re.findall(r"\$\('([a-z_][a-z0-9_]*)'\)", PAGE)
               if m not in ids]
    if missing:
        print(f"\n  FAIL  ids used but not on the page: {sorted(set(missing))}")
        fails += 1

    # every {{marker}} the template uses has to resolve to a real string
    from rigol_thd.i18n import codes, has, set_language
    marks = sorted(set(re.findall(r"\{\{([a-zA-Z0-9_.]+)\}\}", PAGE)))
    unresolved = [m for m in marks if not has(m)]
    if unresolved:
        print(f"\n  FAIL  template markers with no English text: "
              f"{unresolved}")
        fails += 1
    else:
        print(f"\n  OK    {len(marks)} template markers all translate")

    # and every shipped language has to define every key English does
    from rigol_thd.i18n import coverage
    for code in codes():
        cov = coverage(code)
        ok = not cov["missing"]
        fails += 0 if ok else 1
        print(f"    {'OK  ' if ok else 'FAIL'}  locale {code:4s} "
              f"{cov['translated']}/{cov['total']} keys"
              f"{'' if ok else '  !! missing: ' + ', '.join(cov['missing'][:5])}")
    set_language("en")

    # the header shows the running version, and /api/state reports it
    from rigol_thd import __version__
    from rigol_thd.webpage import render
    page = render(languages=[])
    ok = (f">v{__version__}<" in page and "<!--VERSION-->" not in page
          and '"version": __version__' in WEBAPP)
    fails += 0 if ok else 1
    print(f"\n  {'OK  ' if ok else 'FAIL'}  the version is shown "
          f"(v{__version__}) and reported by /api/state")

    print("=" * 76)
    print("every parameter can be set from the interface" if not fails
          else f"{fails} problem(s) found")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
