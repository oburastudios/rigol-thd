"""The frequency response: steps, the gain arithmetic, SCPI, web and CLI.

Run with:  python3 tests/test_fresp.py

No hardware: the simulation puts an amplifier of known response in front
of channel 1 (``amp=G``, ``amp_fl``, ``amp_fh``) and feeds channel 2 the
generator itself; the mock MSO5000 checks the commands the real driver
sends; an in-process web server the endpoints.
"""
import cmath
import json
import math
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from rigol_thd import freqresp as fr                           # noqa: E402
from rigol_thd.i18n import set_language                       # noqa: E402
from rigol_thd.scope import MSO5000                           # noqa: E402
from rigol_thd.simulate import SimScope                       # noqa: E402
from tests.mock_mso5000 import MockScope                      # noqa: E402

FAILS = []
SIM = "sim:amp=2,amp_fl=10,amp_fh=40000,h2=-80,noise=1e-4"
ATTEN = 10.0                       # the sim's x2 read through a 1/10 divider


def check(ok: bool, label: str, detail: str = "") -> None:
    print(f"  {'OK  ' if ok else 'FAIL'}  {label:52s} {detail}")
    if not ok:
        FAILS.append(label)


def raises(fn, exc=Exception) -> bool:
    try:
        fn()
    except exc:
        return True
    return False


def model(sc, f):
    """The sim amplifier's true response at f, as the sweep should read it."""
    return sc._gain(1, f) * ATTEN


# --------------------------------------------------------------------------
def test_basics() -> None:
    print("steps, ranges and the tone fit")
    f = fr.freq_steps(20, 20000, 31)
    check(len(f) == 31 and f[0] == 20 and f[-1] == 20000
          and abs(f[15] / 632.5 - 1) < 0.01,
          "20 Hz - 20 kHz in 31 log steps", f"middle {f[15]:g}")
    check(fr.freq_steps(20000, 20, 3) == [20.0, 632.5, 20000.0],
          "a reversed range still runs upwards")
    check(fr.parse_range("20:20000:31") == (20.0, 20000.0, 31),
          "--fresp 20:20000:31 parses")
    check(raises(lambda: fr.parse_range("20-20000"), fr.FreqRespError)
          and raises(lambda: fr.freq_steps(0.1, 100, 5), fr.FreqRespError)
          and raises(lambda: fr.freq_steps(10, 10, 5), fr.FreqRespError)
          and raises(lambda: fr.freq_steps(10, 100, 1), fr.FreqRespError)
          and raises(lambda: fr.freq_steps(10, 100, 500), fr.FreqRespError),
          "bad specs, ranges and point counts are refused")
    check(raises(lambda: fr.check_level(20), fr.FreqRespError)
          and fr.check_level("0.25") == 0.25, "the level is bounded")

    fs, n = 48000.0, 4800
    k = np.arange(n)
    v = 0.3 + 1.5 * np.sin(2 * np.pi * 997.0 * k / fs + 0.7) \
        + 0.01 * np.sin(2 * np.pi * 1994.0 * k / fs)
    p = fr.tone(v, fs, 997.0)          # 99.7 cycles: not a whole number
    check(abs(abs(p) - 1.5) < 1e-4 and abs(cmath.phase(p) - 0.7) < 1e-4,
          "the fit finds amplitude and phase, DC and H2 aside",
          f"{abs(p):.5f} V, {cmath.phase(p):.5f} rad")


def test_summary() -> None:
    print("\nthe summary")

    def row(f, db, clipped=False):
        return {"freq_hz": f, "gain_db": db, "gain": 10 ** (db / 20),
                "clipped": clipped}
    rows = [row(10, 20.0), row(100, 26.0), row(1000, 26.0),
            row(10000, 25.5), row(100000, 20.0)]
    s = fr.summarize(rows)
    check(s["ref_freq_hz"] == 1000 and abs(s["ref_gain_db"] - 26) < 1e-9,
          "the gain is referred to the point at 1 kHz")
    # 26 -> 20 dB from 10 Hz to 100 Hz: -3 dB halfway on the log axis
    check(s["low_reached"] and abs(s["f_low_hz"] / math.sqrt(1000) - 1) < 1e-6,
          "-3 dB low interpolated on the log axis", f"{s['f_low_hz']:.2f} Hz")
    check(s["high_reached"] and 1e4 < s["f_high_hz"] < 1e5,
          "-3 dB high between its neighbours", f"{s['f_high_hz']:.0f} Hz")
    check(abs(s["dev_min_db"] + 6) < 1e-9 and abs(s["dev_max_db"]) < 1e-9,
          "and the deviation over the range")
    flat = fr.summarize([row(20, 26), row(1000, 26), row(20000, 25.9)])
    check(not flat["low_reached"] and not flat["high_reached"],
          "a flat response reaches neither corner")
    txt = " ".join(fr.summary_lines(flat))
    check("below 20 Hz" in txt and "above 20 kHz" in txt,
          "and says the band reaches past the sweep", txt)
    rows[3] = row(10000, 5.0, clipped=True)
    s = fr.summarize(rows)
    check(s["excluded"] == 1 and s["dev_min_db"] == -6.0,
          "a clipped point is left out")


# --------------------------------------------------------------------------
def _sim_measure(sc, inp=2, atten=ATTEN, level=0.5):
    def measure(f):
        sc.auto_setup(1, f0=f, cycles=fr.CYCLES, max_harmonic=fr.HARMONICS,
                      max_mem=1_000_000, extra=(inp,) if inp else ())
        o = sc.read_waveform(1)
        r = sc.read_waveform(inp) if inp else None
        row, res = fr.point_from(o, r, f, level=level, atten=atten)
        return row, res, o[1], o[2]
    return measure


def test_sim() -> None:
    print("\nthe simulated amplifier (x2, 10 Hz / 40 kHz)")
    sc = SimScope(SIM)
    before = sc.gen_state(1)
    freqs = fr.freq_steps(5, 200000, 41)
    rows = fr.run_freq_sweep(sc, freqs, _sim_measure(sc), level=0.5,
                             settle=0)
    check(sc.gen_state(1) == before, "the generator is put back")
    err_db = max(abs(r["gain_db"] - 20 * math.log10(abs(model(sc, r["freq_hz"]))))
                 for r in rows)
    err_ph = max(abs(r["phase_deg"] - math.degrees(cmath.phase(
        model(sc, r["freq_hz"])))) for r in rows)
    check(err_db < 0.02, "gain within 0.02 dB at every point",
          f"worst {err_db:.4f} dB")
    check(err_ph < 0.5, "phase within 0.5 degrees", f"worst {err_ph:.3f} deg")
    s = fr.summarize(rows)
    check(abs(s["ref_gain_db"] - 20 * math.log10(20)) < 0.02,
          "the attenuator is multiplied back (x20 = 26 dB)",
          f"{s['ref_gain_db']:.3f} dB")
    check(abs(s["f_low_hz"] / 10 - 1) < 0.05
          and abs(s["f_high_hz"] / 40000 - 1) < 0.05,
          "corners within 5 %", f"{s['f_low_hz']:.2f} Hz, "
          f"{s['f_high_hz'] / 1e3:.2f} kHz")

    sc = SimScope(SIM)
    rows = fr.run_freq_sweep(sc, [1000.0, 30000.0],
                             _sim_measure(sc, inp=None), level=0.5, settle=0)
    g = [r["gain_db"] for r in rows]
    check(all(r["phase_deg"] is None and r["vin_rms"] == 0.5 for r in rows)
          and abs(g[0] - 26.02) < 0.02,
          "no input channel: the set level is the input, no phase",
          f"{g[0]:.3f} dB")

    # a record from before the generator moved is read again
    calls = []
    sc = SimScope(SIM)
    m = _sim_measure(sc)

    def stale_once(f):
        calls.append(f)
        row, r, v, meta = m(f)
        if len(calls) == 1:                 # as if the old frequency's
            row["f_meas_hz"] = f * 1.3      # record had been read
        return row, r, v, meta
    rows = fr.run_freq_sweep(sc, [1000.0], stale_once, level=0.5, settle=0)
    check(len(calls) == 2 and abs(rows[0]["f_meas_hz"] - 1000) < 1,
          "a stale record is read again")

    sc = SimScope(SIM)
    before = sc.gen_state(1)

    def boom(f):
        raise RuntimeError("link lost")
    check(raises(lambda: fr.run_freq_sweep(sc, [100.0, 200.0], boom,
                                           level=0.5, settle=0), RuntimeError)
          and sc.gen_state(1) == before,
          "a failure half-way still puts the generator back")


def test_scpi() -> None:
    print("\nthe real driver against the mock instrument")
    srv = MockScope(points=100_000, srate=1e6, f0=1000.0, ampl=0.5,
                    thd_h3_dbc=-60.0, noise=5e-6, track_scale=True)
    srv.start()
    sc = MSO5000(f"127.0.0.1:{srv.port}", timeout=5.0)
    try:
        before = dict(srv.gen)

        def measure(f):
            sc.auto_setup(1, f0=f, cycles=fr.CYCLES,
                          max_harmonic=fr.HARMONICS, max_mem=100_000,
                          extra=(2,))
            o = sc.read_waveform(1, max_points=100_000)
            r = sc.read_waveform(2, max_points=100_000)
            row, res = fr.point_from(o, r, f, level=0.2)
            return row, res, o[1], o[2]

        # the mock samples at a fixed 1 MSa/s into 1000 points: 5 kHz and
        # up gives it whole cycles enough (a real instrument slows down)
        rows = fr.run_freq_sweep(sc, [5000.0, 20000.0, 50000.0], measure,
                                 source=2, level=0.2, settle=0)
        cmds = [c.upper() for c in srv.commands]
        freqs = [c.split()[-1] for c in cmds
                 if c.startswith(":SOURCE2:FREQUENCY ")]
        check(freqs[:3] == ["5000", "20000", "50000"],
              "generator 2 stepped through the frequencies", str(freqs))
        check(any(c.startswith(":SOURCE2:VOLTAGE 0.565685") for c in cmds),
              "0.2 Vrms sent as Vpp")
        check(any(c.startswith(":CHANNEL2:DISPLAY") for c in cmds)
              and any(c.startswith(":WAVEFORM:SOURCE CHANNEL2") for c in cmds),
              "the input channel is switched on and read")
        got = [round(r["f_meas_hz"]) for r in rows]
        check(got == [5000, 20000, 50000], "the channel followed", str(got))
        check(all(abs(r["gain_db"]) < 0.01 and abs(r["phase_deg"]) < 0.1
                  for r in rows),
              "same signal on both channels: 0 dB, 0 degrees")
        check(srv.gen["output"] == before["output"]
              and abs(srv.gen["freq"] - before["freq"]) < 1e-9,
              "the generator is put back")
    finally:
        sc.close()
        srv.stop()


# --------------------------------------------------------------------------
def _http(base, path, body=None, raw=False):
    req = urllib.request.Request(base + path, method="POST" if body is not None
                                 else "GET")
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, data=data, timeout=20) as fh:
        b = fh.read()
        return b if raw else json.loads(b)


def _wait(base, limit=120.0):
    t0 = time.time()
    while time.time() - t0 < limit:
        s = _http(base, "/api/state")
        if not s["busy"]:
            return s
        time.sleep(0.1)
    return s


def test_web() -> None:
    print("\nthe web interface")
    from http.server import ThreadingHTTPServer

    from rigol_thd import webapp
    from rigol_thd.settings import Settings
    from rigol_thd.tuning import get_profile

    tmp = tempfile.mkdtemp(prefix="rigol-thd-fresp-")
    st = webapp.AppState(get_profile("desktop"),
                         settings=Settings(os.path.join(tmp, "s.json")))
    webapp.Handler.state = st
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), webapp.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    job = {"start": 10, "stop": 100000, "points": 21, "level": 0.5,
           "out": 1, "inp": 2, "atten": ATTEN, "settle": 0}
    try:
        try:
            _http(base, "/api/fresp")
            check(False, "no response yet is a 404")
        except urllib.error.HTTPError as exc:
            check(exc.code == 404, "no response yet is a 404")
        _http(base, "/api/connect", {"resource": SIM})
        for bad, label in ((dict(job, inp=1), "input = output is refused"),
                           (dict(job, atten=0.5), "an attenuator below 1 too"),
                           (dict(job, points=1), "and a single point")):
            try:
                _http(base, "/api/fresp", {"fresp": bad})
                check(False, label)
            except urllib.error.HTTPError as exc:
                check(exc.code == 400, label, f"HTTP {exc.code}")
        s = _http(base, "/api/fresp", {"harmonics": 10, "fresp": job})
        check(s["task"] == "fresp" and s["fresp"]["n"] == 21,
              "the response runs as its own task")
        s = _wait(base)
        d = _http(base, "/api/fresp")
        check(not s["error"] and len(d["points"]) == 21 and not d["active"],
              "every point measured", s["status"])
        sm = d["summary"]
        check(abs(sm["ref_gain_db"] - 26.02) < 0.03
              and abs(sm["f_low_hz"] / 10 - 1) < 0.08
              and abs(sm["f_high_hz"] / 40000 - 1) < 0.08,
              "gain and corners", f"{sm['ref_gain_db']:.2f} dB, "
              f"{sm['f_low_hz']:.1f} Hz, {sm['f_high_hz'] / 1e3:.1f} kHz")
        check(any("-3 dB" in x for x in d["summary_text"]),
              "with the summary in words")
        csv_ = _http(base, "/api/download/fresp", raw=True).decode()
        check(csv_.startswith("freq_hz,") and csv_.count("\n") == 22,
              "the CSV download")
        js = _http(base, "/api/download/fresp_json")
        check(js["points"][0]["freq_hz"] == 10, "the JSON download")
        try:
            png = _http(base, "/api/download/fresp_png", raw=True)
            check(png[:4] == b"\x89PNG", "the PNG download")
        except urllib.error.HTTPError as exc:
            check(exc.code == 503, "the PNG download (no matplotlib: 503)")

        _http(base, "/api/connect", {"resource": "demo"})
        try:
            _http(base, "/api/fresp", {"fresp": job})
            check(False, "a demo recording has no generator")
        except urllib.error.HTTPError as exc:
            check(exc.code == 400 and "generator" in exc.read().decode(),
                  "a demo recording has no generator", f"HTTP {exc.code}")
    finally:
        try:
            _http(base, "/api/disconnect", {})
        except Exception:
            pass
        httpd.shutdown()


def test_cli() -> None:
    print("\nthe command line")
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "amp")
        base = [sys.executable, "-m", "rigol_thd", "--lang", "en",
                "--sim", SIM, "--fresp", "20:40000:12", "--fresp-in", "2",
                "--fresp-atten", "10", "--fresp-level", "0.5",
                "--sweep-settle", "0"]
        p = subprocess.run(base + ["--out", out], cwd=ROOT,
                           capture_output=True, text=True, timeout=180)
        check(p.returncode == 0, "--fresp runs", f"exit {p.returncode} "
              f"{p.stderr[-200:]}")
        check("gain at" in p.stdout and "-3 dB band" in p.stdout,
              "and prints the summary")
        check(os.path.exists(out + "_fresp.csv")
              and os.path.exists(out + "_fresp.json"),
              "--out writes the CSV and the JSON")
        p = subprocess.run(base + ["--json-stdout"], cwd=ROOT,
                           capture_output=True, text=True, timeout=180)
        try:
            j = json.loads(p.stdout)
            ok = (len(j["points"]) == 12 and j["input"] == 2
                  and abs(j["summary"]["ref_gain_db"] - 26.02) < 0.03)
        except Exception:
            ok = False
        check(ok, "--json-stdout carries points and summary")
        p = subprocess.run(base[:-6] + ["--fresp-in", "1"], cwd=ROOT,
                           capture_output=True, text=True, timeout=60)
        check(p.returncode != 0 and "same channel" in (p.stdout + p.stderr),
              "--fresp-in equal to --ch is refused", f"exit {p.returncode}")


def main() -> int:
    set_language("en")
    test_basics()
    test_summary()
    test_sim()
    test_scpi()
    test_web()
    test_cli()
    print("=" * 88)
    print("all tests passed" if not FAILS
          else f"{len(FAILS)} check(s) failed: {', '.join(FAILS)}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
