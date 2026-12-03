"""Do the parameters the web interface sends actually take effect?

Run with:  python3 tests/test_web_apply.py

tests/test_web_params.py only checks that a control *exists*.  Here every
parameter is exercised against a fake MSO5000 and the result -- or the
commands that reach the instrument -- is shown to really change.
"""
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np                                             # noqa: E402

from rigol_thd.tuning import get_profile                       # noqa: E402
from rigol_thd.webapp import AppState                          # noqa: E402
from tests.mock_mso5000 import MockScope                       # noqa: E402

BASE = {"ch": 1, "acq": "HRESolution", "averages": 16, "coupling": "AC",
        "bwlimit": "auto", "f0": 1000.0, "cycles": 50, "harmonics": 20,
        "window": "blackmanharris", "sinefit": False, "interval": 1.0}

results = []


def check(ok: bool, label: str, detail: str = "") -> bool:
    print(f"  {'OK  ' if ok else 'FAIL'}  {label:40s} {detail}")
    results.append(bool(ok))
    return ok


def measure(st, srv, **over):
    """Make one measurement and return (summary, metadata)."""
    cfg = dict(BASE, continuous=False, **over)
    seq0 = st.state()["seq"]
    st.start(cfg)
    t0 = time.time()
    while time.time() - t0 < 60:
        s = st.state()
        if s["seq"] != seq0 and not s["busy"]:
            break
        if not s["busy"] and s["error"]:
            raise RuntimeError(s["error"])
        time.sleep(0.05)
    else:
        raise TimeoutError(f"the measurement did not finish: "
                           f"{st.state()['status']}")
    p = st.payload
    if p is None:
        raise RuntimeError(f"no result: {st.state()['error']}")
    return p["summary"], p["instrument"]


def main() -> int:
    print("are the web parameters really applied?")
    print("=" * 84)
    srv = MockScope(points=200_000, srate=1e6, f0=1000.0, thd_h3_dbc=-40.0)
    srv.start()
    try:
        prof = dict(get_profile("desktop"))
        prof["max_mem"] = 200_000
        st = AppState(prof)
        st.settings.path = ""          # do not write to disk
        st.connect(f"127.0.0.1:{srv.port}", timeout=10.0)
        check(st.state()["connected"], "connected", st.state()["idn"][:40])

        # --- --harmonics -------------------------------------------------
        a, _ = measure(st, srv, harmonics=3)
        b, _ = measure(st, srv, harmonics=20)
        check(a["n_harmonics"] != b["n_harmonics"]
              if "n_harmonics" in a else a["thd_f_pct"] != b["thd_f_pct"],
              "--harmonics changes the result",
              f"3 -> {a['thd_f_pct']:.5f} %, 20 -> {b['thd_f_pct']:.5f} %")

        # --- --window ----------------------------------------------------
        w1, _ = measure(st, srv, window="rect")
        w2, _ = measure(st, srv, window="flattop")
        check(w1["thd_f_pct"] != w2["thd_f_pct"], "--window takes effect",
              f"rect {w1['thd_f_pct']:.5f} % / flattop {w2['thd_f_pct']:.5f} %")

        # --- --points ----------------------------------------------------
        # the auto=True measurements may have lowered the instrument's
        # memory depth; open it up again before testing the cap.
        srv.set_depth(200_000)
        p1, m1 = measure(st, srv, auto=False, points=20_000)
        p2, m2 = measure(st, srv, auto=False, points=100_000)
        check(m1["points"] == 20_000 and m2["points"] == 100_000,
              "--points sets how many points are read",
              f"{m1['points']:,} and {m2['points']:,}")

        # --- --max-mem ---------------------------------------------------
        srv.set_depth(200_000)
        _, m3 = measure(st, srv, auto=False, max_mem=50_000)
        check(m3["points"] == 50_000, "--max-mem caps the read",
              f"{m3['points']:,} points")

        # --- --fmt / --mode ----------------------------------------------
        _, mb = measure(st, srv, fmt="BYTE", points=20_000)
        _, mw = measure(st, srv, fmt="WORD", points=20_000)
        check(mb["format"] == "BYTE" and mw["format"] == "WORD"
              and mb["code_fullscale"] == 255
              and mw["code_fullscale"] == 65535,
              "--fmt changes the data format",
              f"BYTE full scale {mb['code_fullscale']}, "
              f"WORD {mw['code_fullscale']}")
        _, mn = measure(st, srv, mode="NORM", points=20_000)
        check(mn["mode"] == "NORM", "--mode changes the read mode",
              mn["mode"])

        # --- --auto (is the setup run at all?) ---------------------------
        srv.commands.clear()
        measure(st, srv, auto=True, points=20_000)
        auto_cmds = [c for c in srv.commands if "TIM" in c.upper()
                     or "MDEP" in c.upper()]
        srv.commands.clear()
        measure(st, srv, auto=False, points=20_000)
        noauto_cmds = [c for c in srv.commands if "TIM" in c.upper()
                       or "MDEP" in c.upper()]
        check(len(auto_cmds) > len(noauto_cmds),
              "--auto decides which setup commands are sent",
              f"auto {len(auto_cmds)} commands, off {len(noauto_cmds)}")

        # --- --probe / --vdiv --------------------------------------------
        srv.commands.clear()
        measure(st, srv, auto=False, probe=10.0, vdiv=0.2, points=20_000)
        sent = " ".join(srv.commands).upper()
        check("PROBE 10" in sent and "SCALE 0.2" in sent,
              "--probe and --vdiv reach the instrument",
              ":CHANnel1:PROBe 10 + :SCALe 0.2")

        # --- --coupling / --bwlimit --------------------------------------
        srv.commands.clear()
        measure(st, srv, auto=False, coupling="DC", bwlimit="OFF",
                points=20_000)
        sent = " ".join(srv.commands).upper()
        check("COUPLING DC" in sent and "BWLIMIT OFF" in sent,
              "--coupling and --bwlimit reach the instrument",
              "CHANnel1:COUPling DC + :BWLimit OFF")

        # --- --acq / --averages ------------------------------------------
        srv.commands.clear()
        measure(st, srv, auto=False, acq="AVERages", averages=8,
                points=20_000)
        sent = " ".join(srv.commands).upper()
        check("AVERAGES 8" in sent and "TYPE AVER" in sent,
              "--acq AVER + --averages reach the instrument",
              ":ACQuire:TYPE AVERages + :AVERages 8")

        # --- --hp / --bw / --exclude --------------------------------------
        base, _ = measure(st, srv, points=50_000)
        band, _ = measure(st, srv, points=50_000, hp=20.0, bw=20_000.0)
        check(base["noise_vrms"] != band["noise_vrms"],
              "--hp / --bw narrow the measurement band",
              f"{base['noise_vrms']:.3e} -> {band['noise_vrms']:.3e} Vrms")
        # h3 is already taken out of the noise as a harmonic, so a plain
        # noise band is chosen to see what excluding does.
        exc, _ = measure(st, srv, points=50_000, exclude="100000:400000")
        check(exc["noise_vrms"] != base["noise_vrms"],
              "--exclude changes the noise figure",
              f"{base['noise_vrms']:.3e} -> {exc['noise_vrms']:.3e} Vrms")

        # --- --kaiser-beta -------------------------------------------------
        k1, _ = measure(st, srv, points=50_000, window="kaiser",
                        kaiser_beta=4.0)
        k2, _ = measure(st, srv, points=50_000, window="kaiser",
                        kaiser_beta=20.0)
        check(k1["thd_f_pct"] != k2["thd_f_pct"],
              "--kaiser-beta takes effect",
              f"beta 4 -> {k1['thd_f_pct']:.5f} %, "
              f"20 -> {k2['thd_f_pct']:.5f} %")

        # --- --no-sinefit / --sinefit-max ---------------------------------
        st.start(dict(BASE, continuous=False, points=20_000, sinefit=True,
                      sinefit_max=8192))
        t0 = time.time()
        while st.state()["busy"] and time.time() - t0 < 60:
            time.sleep(0.05)
        fit = st.payload.get("fit")
        check(bool(fit) and fit.get("samples_used") == 8192,
              "--sinefit-max caps the sample count",
              f"fit {'present' if fit else 'absent'}, "
              f"samples {fit.get('samples_used') if fit else '-'}")
        measure(st, srv, points=20_000, sinefit=False)
        check(st.payload.get("fit") in (None, {}, False),
              "--no-sinefit skips the fit",
              f"fit {st.payload.get('fit')}")

        # --- --count (measurements in continuous mode) --------------------
        st.start(dict(BASE, continuous=True, interval=1.0, points=20_000,
                      count=3))
        t0 = time.time()
        while st.state()["busy"] and time.time() - t0 < 60:
            time.sleep(0.1)
        check(st.state()["done"] == 3, "--count caps the measurements",
              f"stopped after {st.state()['done']} measurements")

        # --- --trend ------------------------------------------------------
        import tempfile
        tp = os.path.join(tempfile.mkdtemp(), "trend.csv")
        st.start(dict(BASE, continuous=True, interval=1.0, points=20_000,
                      count=2, trend=tp))
        t0 = time.time()
        while st.state()["busy"] and time.time() - t0 < 60:
            time.sleep(0.1)
        n_lines = (sum(1 for _ in open(tp)) if os.path.exists(tp) else 0)
        check(n_lines >= 3, "--trend writes to the CSV",
              f"{n_lines} lines ({os.path.basename(tp)})")

        # --- --retries / --max-fail ---------------------------------------
        srv.inject(on_data_request=2, after_bytes=5_000, times=1,
                   mode="reset", cumulative=True)
        _, mr = measure(st, srv, points=100_000, retries=3)
        check(mr.get("transfer_recoveries", 0) >= 1,
              "--retries recovers a dropout",
              f"{mr.get('transfer_recoveries')} recoveries")

        # --- --timeout ------------------------------------------------------
        st.connect(f"127.0.0.1:{srv.port}", timeout=7.0)
        check(abs(st.state()["timeout"] - 7.0) < 1e-9,
              "--timeout is applied to the link",
              f"{st.state()['timeout']} s")

        # --- analysis from a file (--from-csv / --from-npy / --fs) --------
        fs = 1e6
        t = np.arange(20_000) / fs
        v = np.sin(2 * np.pi * 1000 * t) + 0.01 * np.sin(2 * np.pi * 3000 * t)
        csv_bytes = ("time,volt\n" + "\n".join(
            f"{a:.9e},{b:.9e}" for a, b in zip(t, v))).encode()
        out = st.analyze_file("sample.csv", csv_bytes,
                              dict(BASE, harmonics=10))
        check(abs(out["thd_f_pct"] - 1.0) < 0.05 and out["points"] == 20_000,
              "--from-csv (file upload) works",
              f"THD {out['thd_f_pct']:.4f} % (expected ~1.0)")

        import io as _io
        buf = _io.BytesIO()
        np.save(buf, v)
        out = st.analyze_file("sample.npy", buf.getvalue(),
                              dict(BASE, harmonics=10, fs=fs))
        check(abs(out["thd_f_pct"] - 1.0) < 0.05,
              "--from-npy + --fs works",
              f"THD {out['thd_f_pct']:.4f} %")

        try:
            st.analyze_file("sample.npy", buf.getvalue(),
                            dict(BASE, harmonics=10))   # no fs
            check(False, "an NPY without fs fails clearly", "it did not fail")
        except Exception as exc:
            check("sample.npy" in str(exc) and "sample rate" in str(exc),
                  "an NPY without fs fails clearly", str(exc)[:46])

        # --- HTTP layer: does /api/upload read the raw body? --------------
        # (regression: if do_POST eats the body as JSON the upload hangs)
        from http.server import ThreadingHTTPServer
        from rigol_thd.webapp import Handler

        Handler.state = st
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        httpd.daemon_threads = True
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        try:
            def post(path, body, hdr=None, ctype="application/octet-stream"):
                req = urllib.request.Request(base + path, data=body,
                                             method="POST")
                req.add_header("Content-Type", ctype)
                for k, val in (hdr or {}).items():
                    req.add_header(k, val)
                t0 = time.time()
                try:
                    with urllib.request.urlopen(req, timeout=30) as fh:
                        return time.time() - t0, json.load(fh)
                except urllib.error.HTTPError as exc:
                    return time.time() - t0, {
                        "HTTP": exc.code,
                        "error": exc.read().decode("utf-8", "replace")}

            dt, out = post("/api/upload", csv_bytes,
                           {"X-Filename": "sample.csv",
                            "X-Config": json.dumps(dict(BASE, harmonics=10))})
            check(out.get("points") == 20_000
                  and abs(out.get("thd_f_pct", 0) - 1.0) < 0.05,
                  "/api/upload reads the raw body",
                  f"{dt:.2f} s, THD {out.get('thd_f_pct', float('nan')):.4f} %"
                  f"{'  ' + str(out.get('error', ''))[:40] if 'HTTP' in out else ''}")

            # the charts must have been published after the upload too
            with urllib.request.urlopen(base + "/api/result",
                                        timeout=10) as fh:
                pay = json.load(fh)
            check(pay["instrument"]["source_file"] == "sample.csv"
                  and len(pay["wave"]["v"]) > 100
                  and len(pay["spectrum"]["db"]) > 100,
                  "the uploaded file reaches the charts",
                  f"{len(pay['wave']['v'])} wave points, "
                  f"{len(pay['spectrum']['db'])} spectrum points")

            dt, out = post("/api/upload", b"hello world\n" * 8,
                           {"X-Filename": "broken.csv",
                            "X-Config": json.dumps({"fs": 1e6})})
            check(out.get("HTTP") == 400, "a broken file returns 400",
                  str(out.get("error", ""))[:52])

            # are JSON-bodied requests still sound after a raw-bodied one?
            dt, out = post("/api/stop", json.dumps({}).encode(),
                           ctype="application/json")
            check("status" in out and "connected" in out,
                  "POSTs after an upload are sound",
                  f"no stream slip ({dt:.2f} s)")

            # --- the PDF report is downloadable -----------------------
            with urllib.request.urlopen(base + "/api/download/pdf",
                                        timeout=30) as fh:
                pdf = fh.read()
                ctype = fh.headers.get("Content-Type")
            check(pdf.startswith(b"%PDF-") and len(pdf) > 10_000
                  and ctype == "application/pdf",
                  "/api/download/pdf returns a PDF",
                  f"{len(pdf) / 1024:.0f} KiB, {ctype}")

            # --- the language can be switched from the interface ------
            _, out = post("/api/settings", json.dumps({"language": "tr"})
                          .encode(), ctype="application/json")
            tr_page = urllib.request.urlopen(base + "/", timeout=10).read()
            _, out2 = post("/api/settings", json.dumps({"language": "en"})
                           .encode(), ctype="application/json")
            en_page = urllib.request.urlopen(base + "/", timeout=10).read()
            check(out.get("language") == "tr" and out2.get("language") == "en"
                  and b'<html lang="tr"' in tr_page
                  and b'<html lang="en"' in en_page
                  and "Ölçüm ayarları".encode() in tr_page
                  and b"Measurement settings" in en_page,
                  "the language can be switched from the interface",
                  f"{len(tr_page) / 1024:.0f} KiB tr / "
                  f"{len(en_page) / 1024:.0f} KiB en")

            # --- an unknown language code falls back to English -------
            _, out = post("/api/settings",
                          json.dumps({"language": "zz"}).encode(),
                          ctype="application/json")
            check(out.get("language") == "en",
                  "an unknown language falls back to English",
                  f"zz -> {out.get('language')}")
        finally:
            httpd.shutdown()
            httpd.server_close()

        st.disconnect()
    finally:
        srv.stop()

    print("=" * 84)
    bad = results.count(False)
    print("every parameter takes effect" if not bad
          else f"{bad} test(s) failed")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
