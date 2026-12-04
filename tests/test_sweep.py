"""The level sweep: steps, verdicts, the SCPI it sends, web and command line.

Run with:  python3 tests/test_sweep.py

No hardware: the simulation for the analysis side, the mock MSO5000 for
the generator commands the real driver sends, and an in-process web server
for the endpoints.
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from rigol_thd import sweep as sw                              # noqa: E402
from rigol_thd.analysis import analyze                        # noqa: E402
from rigol_thd.i18n import set_language                       # noqa: E402
from rigol_thd.scope import MSO5000, ScopeError               # noqa: E402
from rigol_thd.simulate import SimScope                       # noqa: E402
from tests.mock_mso5000 import MockScope                      # noqa: E402

FAILS = []


def check(ok: bool, label: str, detail: str = "") -> None:
    print(f"  {'OK  ' if ok else 'FAIL'}  {label:46s} {detail}")
    if not ok:
        FAILS.append(label)


def raises(fn, exc=Exception) -> bool:
    try:
        fn()
    except exc:
        return True
    return False


def verdicts(points) -> dict:
    return {row["order"]: row["verdict"] for row in sw.summarize(points)}


# --------------------------------------------------------------------------
def test_steps() -> None:
    print("steps and their limits")
    lv = sw.level_steps(0.1, 1.0, 3)
    check(lv == [0.1, 0.3162, 1.0], "logarithmic by default", str(lv))
    lv = sw.level_steps(0.1, 0.3, 3, "lin")
    check(lv == [0.1, 0.2, 0.3], "linear on request", str(lv))
    check(sw.level_steps(1.0, 0.1, 2) == [1.0, 0.1],
          "a falling sweep keeps its order")
    check(raises(lambda: sw.level_steps(0.1, 20, 4), sw.SweepError),
          "a level beyond 10 Vrms is refused")
    check(raises(lambda: sw.level_steps(0.1, 1, 1), sw.SweepError),
          "one step is not a sweep")
    check(raises(lambda: sw.level_steps(0.1, 1, 99), sw.SweepError),
          "nor are 99")
    check(sw.parse_range("0.1:2:8") == (0.1, 2.0, 8),
          "--sweep-level START:STOP:STEPS")
    check(raises(lambda: sw.parse_range("0.1-2"), sw.SweepError),
          "a malformed --sweep-level is refused")


def test_verdicts() -> None:
    print("\nwhere a harmonic comes from")
    for s, want in ((0.02, "fixed"), (0.5, "mixed"), (1.0, "tracks"),
                    (2.1, "grows"), (float("nan"), "unknown")):
        check(sw.classify_slope(s) == want, f"slope {s} -> {want}")

    def run(spec, levels=(0.1, 0.3, 1.0)):
        sc = SimScope(spec)
        return sw.run_level_sweep(
            sc, list(levels), lambda f0: _sim_measure(sc, f0),
            freq=1000.0, settle=0.0)

    pts = run("sim:h3=-70,a2=2e-4,noise=2e-6,bits=0")
    v = verdicts(pts)
    check(v[2] == "fixed", "a fixed-amplitude H2 is the measurement", v[2])
    check(v[3] == "tracks", "a constant-dBc H3 follows the signal", v[3])
    check(v[4] == "unknown", "H4 in the noise is not judged", v[4])

    # half fixed, half proportional at the middle of the sweep: mixed
    pts = run("sim:h2=-70,a2=1e-4,noise=2e-6,bits=0", (0.05, 0.2, 0.8, 3.2))
    v = verdicts(pts)
    check(v[2] == "mixed", "fixed + proportional H2 is mixed", v[2])

    # A clean generator and an 8-bit ADC: all there is is quantisation.
    # With the scale following the level it scales with the signal and
    # passes for the generator's; with the scale held it does not.
    def quant(scale):
        sc = SimScope("sim:h2=-200,noise=2e-5,bits=8")
        hold = scale == "fixed"

        # (quantisation spurs are erratic in a short record: 200 cycles
        # and five levels keep the verdict stable)
        def setup(f0, autoscale):
            sc.auto_setup(1, f0=f0, cycles=200, max_harmonic=10,
                          max_mem=1_000_000, autoscale=autoscale)

        def measure(f0):
            setup(f0, not hold)
            fs, v, meta = sc.read_waveform(1)
            return (analyze(v, fs, meta=meta, max_harmonic=10,
                            sinefit=False), v, meta)

        pts = sw.run_level_sweep(
            sc, sw.level_steps(0.1, 1.5, 5), measure, settle=0.0,
            fix_scale=(lambda f0: setup(f0, True)) if hold else None)
        return verdicts(pts)[3], pts

    v, pts = quant("follow")
    check(v == "tracks", "scale following: quantisation H3 looks like "
          "the generator's", v)
    v, pts = quant("fixed")
    check(v == "fixed", "scale held: it is the measurement", v)
    vd = {p["vdiv"] for p in pts}
    check(len(vd) == 1, "and the scale really stayed put",
          f"{vd.pop():g} V/div" if len(vd) == 1 else str(vd))
    check(sw.notes("follow") and not sw.notes("fixed"),
          "following the level comes with a warning")

    # clipped points stay in the table but out of the fit: the real sweep
    # of 4 December, whose top two levels clipped at 0.2 V/div, read
    # H3 and H5 as "grows (slope 2)"
    def pt(level, h3, clipped=False):
        return {"set_vrms": level, "v1_rms": level, "clipped": clipped,
                "harmonics": {"3": {"vrms": h3, "dbc": 0.0,
                                    "measured": True}}}
    pts = [pt(0.1, 1e-4), pt(0.2, 1e-4), pt(0.4, 1e-4),
           pt(0.63, 4e-4, True), pt(1.0, 3e-2, True)]
    row = sw.summarize(pts, orders=(3,))[0]
    check(row["verdict"] == "fixed" and row["points"] == 3,
          "clipped levels are left out of the verdict",
          f"{row['verdict']}, {row['points']} of {row['of']}")
    check(any("0.63, 1" in n for n in sw.notes("fixed", pts)),
          "and the notes name them")

    # the real sweep of 4 December 14:14: the first level read the top
    # level's record (clipped), the next five one and the same record
    def rec(level, v1, thd, clipped=False):
        return {"set_vrms": level, "v1_rms": v1, "thd_f_pct": thd,
                "clipped": clipped,
                "harmonics": {"2": {"vrms": 1e-4, "dbc": -60.0,
                                    "measured": True}}}
    real = [rec(0.1, 0.8369, 10.4691, True)] + [
        rec(x, 0.1562, 0.2925) for x in (0.1585, 0.2512, 0.3981, 0.631, 1.0)]
    check(sw.suspect(real) == {2, 3, 4, 5},
          "a repeated record is caught, its first reading kept",
          str(sorted(sw.suspect(real))))
    good = [rec(x, x * 0.5, 0.1 + x) for x in (0.1, 0.2, 0.4, 0.8)]
    check(not sw.suspect(good),
          "a divider between generator and input is not suspect")
    good[1]["v1_rms"] = 0.2
    check(sw.suspect(good) == {1}, "a level off the common ratio is")
    check(any("?" in n for n in sw.notes("fixed", real)), "and noted")

    # a harmonic growing as the square of the level: synthetic points
    fake = [{"v1_rms": x, "harmonics": {"2": {"vrms": 1e-4 * x * x,
                                              "dbc": 0, "measured": True}}}
            for x in (0.1, 0.3, 1.0)]
    row = sw.summarize(fake, orders=(2,))[0]
    check(row["verdict"] == "grows", "a square-law H2 grows",
          f"slope {row['slope']:.2f}")
    narrow = [{"v1_rms": x, "harmonics": {"2": {"vrms": 1e-4, "dbc": 0,
                                                "measured": True}}}
              for x in (1.0, 1.2)]
    row = sw.summarize(narrow, orders=(2,))[0]
    check(row["verdict"] == "unknown" and row["slope"] is None,
          "a sweep narrower than x1.5 is not judged")
    check("H2" in sw.verdict_text(row), "and says so", sw.verdict_text(row)[:40])


def _sim_measure(sc, f0):
    sc.auto_setup(1, f0=f0, cycles=100, max_harmonic=8, max_mem=50_000)
    fs, v, meta = sc.read_waveform(1)
    return analyze(v, fs, meta=meta, max_harmonic=8, sinefit=False), v, meta


def test_scpi() -> None:
    print("\nthe real driver against the mock instrument")
    srv = MockScope(points=100_000, srate=1e6, f0=1000.0, ampl=0.5,
                    thd_h3_dbc=-60.0, h2_abs=3e-4, noise=5e-6,
                    track_scale=True)
    srv.start()
    sc = MSO5000(f"127.0.0.1:{srv.port}", timeout=5.0)
    try:
        before = dict(srv.gen)

        def measure(f0):
            sc.auto_setup(1, f0=f0, cycles=50, max_harmonic=8,
                          max_mem=100_000)
            fs, v, meta = sc.read_waveform(1, max_points=100_000)
            return (analyze(v, fs, meta=meta, max_harmonic=8,
                            sinefit=False), v, meta)

        t0 = time.time()
        pts = sw.run_level_sweep(sc, [0.1, 0.3, 1.0], measure, source=2,
                                 freq=2000.0, settle=0.0)
        dt = time.time() - t0
        cmds = [c.upper() for c in srv.commands]
        check(len(pts) == 3, "three levels measured", f"{dt:.1f} s")
        check(any(c.startswith(":SOURCE2:FUNCTION SIN") for c in cmds),
              "generator 2 set to a sine")
        check(any(c.startswith(":SOURCE2:FREQUENCY 2000") for c in cmds),
              "at the requested frequency")
        check(any(c.startswith(":SOURCE2:OUTPUT ON") for c in cmds),
              "and its output switched on")
        vpps = [c.split()[-1] for c in cmds
                if c.startswith(":SOURCE2:VOLTAGE ")]
        check("0.848528" in vpps and "2.82843" in vpps,
              "Vrms sent as Vpp", ", ".join(vpps[:4]))
        check(any(c.startswith(":SYSTEM:ERROR?") for c in cmds),
              "the error queue is checked")
        f0s = [round(p["f0_hz"]) for p in pts]
        check(f0s == [2000, 2000, 2000], "the channel saw 2 kHz", str(f0s))
        v1 = [round(p["v1_rms"], 3) for p in pts]
        check(v1 == [0.1, 0.3, 1.0], "and the levels that were set", str(v1))
        v = verdicts(pts)
        check(v[2] == "fixed" and v[3] == "tracks",
              "crosstalk H2 vs generator H3 told apart",
              f"H2 {v[2]}, H3 {v[3]}")
        check(srv.gen["output"] == before["output"]
              and abs(srv.gen["vpp"] - before["vpp"]) < 1e-9
              and abs(srv.gen["freq"] - before["freq"]) < 1e-9,
              "the generator is put back afterwards",
              f"output {srv.gen['output']}, {srv.gen['vpp']} Vpp")
    finally:
        sc.close()
        srv.stop()

    # Seen on the real instrument (4 December, 14:14): with the scale held,
    # a short RUN/STOP did not renew the deep-memory record, and every
    # level read an older one.  The mock renews it only on :SINGle.
    srv = MockScope(points=100_000, srate=1e6, ampl=0.5, vdiv=0.5,
                    noise=5e-6, track_scale=True, capture_on_single=True)
    srv.start()
    sc = MSO5000(f"127.0.0.1:{srv.port}", timeout=5.0)
    try:
        def held(f0, autoscale=False):
            sc.auto_setup(1, f0=f0, cycles=50, max_harmonic=8,
                          max_mem=100_000, autoscale=autoscale)
            fs, v, meta = sc.read_waveform(1, max_points=100_000)
            return (analyze(v, fs, meta=meta, max_harmonic=8,
                            sinefit=False), v, meta)

        levels = [0.1, 0.2, 0.4, 0.8]
        pts = sw.run_level_sweep(sc, levels, held, settle=0.0,
                                 fix_scale=lambda f0: held(f0, True))
        ratios = [p["v1_rms"] / p["set_vrms"] for p in pts]
        check(all(abs(r - 1.0) < 0.05 for r in ratios),
              "every level reads its own record (fresh capture)",
              " ".join(f"{r:.2f}" for r in ratios))
        check(not sw.suspect(pts), "and none is suspect")
    finally:
        sc.close()
        srv.stop()

    # Seen on the real instrument: from a sensitive scale a big signal
    # clips, measures no bigger than the screen, and the autoscale crept
    # up one step per round, to stop at 0.2 V/div for 2.83 Vpp.
    srv = MockScope(points=20_000, ampl=1.414, vdiv=0.01, track_scale=True)
    srv.start()
    sc = MSO5000(f"127.0.0.1:{srv.port}", timeout=5.0)
    try:
        sc.vertical_autoscale(1, settle=0.0)
        check(8 * srv.vdiv >= 2 * 1.414,
              "autoscale climbs out of an overrange (2.83 Vpp from 10 mV/div)",
              f"{srv.vdiv:g} V/div")
    finally:
        sc.close()
        srv.stop()

    # an instrument without the generator option
    srv = MockScope(points=20_000, reject_source=True)
    srv.start()
    sc = MSO5000(f"127.0.0.1:{srv.port}", timeout=5.0)
    try:
        try:
            sw.run_level_sweep(sc, [0.1, 1.0], lambda f0: None, settle=0.0)
            check(False, "a missing generator is a clear error", "no error")
        except ScopeError as exc:
            check("-113" in str(exc), "a missing generator is a clear error",
                  str(exc)[:60])
    finally:
        sc.close()
        srv.stop()


# --------------------------------------------------------------------------
def _http(base, path, body=None):
    req = urllib.request.Request(base + path, method="POST" if body is not None
                                 else "GET")
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, data=data, timeout=10) as fh:
        raw = fh.read()
        return (json.loads(raw) if fh.headers.get_content_type()
                == "application/json" else raw.decode("utf-8"))


def test_web() -> None:
    print("\nthe web interface")
    from http.server import ThreadingHTTPServer

    from rigol_thd import webapp
    from rigol_thd.settings import Settings
    from rigol_thd.tuning import get_profile

    tmp = tempfile.mkdtemp(prefix="rigol-thd-sweep-")
    st = webapp.AppState(get_profile("desktop"),
                         settings=Settings(os.path.join(tmp, "s.json")))
    webapp.Handler.state = st
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), webapp.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        try:
            _http(base, "/api/sweep")
            check(False, "no sweep yet is a 404")
        except urllib.error.HTTPError as exc:
            check(exc.code == 404, "no sweep yet is a 404")

        _http(base, "/api/connect", {"resource": "demo:amp"})
        s = _http(base, "/api/state")
        check(s["can_sweep"] is False, "a demo recording cannot sweep")
        try:
            _http(base, "/api/sweep", {"sweep": {"start": 0.1, "stop": 1}})
            check(False, "and the endpoint refuses it")
        except urllib.error.HTTPError as exc:
            check(exc.code == 400, "and the endpoint refuses it",
                  exc.read().decode()[:50])

        _http(base, "/api/connect",
              {"resource": "sim:h3=-70,a2=2e-4,noise=2e-6,bits=0"})
        s = _http(base, "/api/state")
        check(s["can_sweep"] is True, "the simulation can")
        _http(base, "/api/sweep", {
            "harmonics": 8, "cycles": 100, "max_mem": 50_000,
            "sinefit": True,           # asked for, and still left out
            "sweep": {"start": 0.1, "stop": 1.0, "steps": 4, "freq": 500,
                      "settle": 0}})
        t0 = time.time()
        while time.time() - t0 < 30:
            s = _http(base, "/api/state")
            if not s["busy"]:
                break
            time.sleep(0.1)
        d = _http(base, "/api/sweep")
        check(len(d["points"]) == 4 and not d["active"] and not d["error"],
              "four levels measured", f"{time.time() - t0:.1f} s, "
              f"status: {s['status']}")
        check(round(d["points"][0]["f0_hz"]) == 500, "at the generator's f0")
        v = {r["order"]: r["verdict"] for r in d["summary"]}
        check(v[2] == "fixed" and v[3] == "tracks", "verdicts in the payload",
              f"H2 {v[2]}, H3 {v[3]}")
        check(len(d["verdicts"]) == len(d["summary"])
              and d["verdicts"][0].startswith("H2"), "with their sentences")
        check(s["sweep"]["i"] == 4 and s["seq"] >= 3,
              "/api/state follows it, and each level is a result",
              f"seq {s['seq']}")
        check(s["task"] is None and s["task_id"] >= 1,
              "the progress dialog's job is cleared when it ends",
              f"task_id {s['task_id']}")
        r = _http(base, "/api/result")
        res = r.get("result", r) if isinstance(r, dict) else {}
        check(not res.get("fit"), "a sweep skips the sine fit",
              "no fit" if not res.get("fit") else "fit present")
        csv = _http(base, "/api/download/sweep")
        check(csv.startswith("set_vrms,") and csv.count("\n") == 5,
              "the CSV download", f"{csv.count(chr(10))} lines")
        page = _http(base, "/")
        check('id="bsweep"' in page and "Level sweep" in page,
              "the page carries the sweep card")
    finally:
        st.disconnect()
        httpd.shutdown()
        httpd.server_close()


def test_cli() -> None:
    print("\nthe command line")
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "run")
        p = subprocess.run(
            [sys.executable, "-m", "rigol_thd", "--lang", "en",
             "--sim", "sim:h3=-70,a2=2e-4,noise=2e-6,bits=0",
             "--sweep-level", "0.1:1:3", "--gen-freq", "800",
             "--harmonics", "8", "--no-sinefit", "--sweep-settle", "0",
             "--out", out],
            cwd=ROOT, capture_output=True, text=True, timeout=120)
        check(p.returncode == 0, "--sweep-level runs", f"exit {p.returncode}")
        check("does not follow the level" in p.stdout
              and "follows the level (slope" in p.stdout,
              "and prints the verdicts")
        check(os.path.exists(out + "_sweep.csv")
              and os.path.exists(out + "_sweep.json"),
              "--out writes the CSV and the JSON")
        if os.path.exists(out + "_sweep.json"):
            with open(out + "_sweep.json", encoding="utf-8") as fh:
                j = json.load(fh)
            check(j["freq"] == 800 and len(j["points"]) == 3,
                  "with the frequency and every level")
        p = subprocess.run(
            [sys.executable, "-m", "rigol_thd", "--lang", "en", "--demo",
             "--sweep-level", "0.1:1:3"],
            cwd=ROOT, capture_output=True, text=True, timeout=60)
        check(p.returncode != 0 and "no generator" in (p.stdout + p.stderr),
              "a demo recording is refused", f"exit {p.returncode}")


def main() -> int:
    set_language("en")
    test_steps()
    test_verdicts()
    test_scpi()
    test_web()
    test_cli()
    print("=" * 84)
    print("all tests passed" if not FAILS
          else f"{len(FAILS)} check(s) failed: {', '.join(FAILS)}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
