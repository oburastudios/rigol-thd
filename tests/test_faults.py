"""Behaviour when a transfer breaks (no hardware needed).

Run with:  python3 tests/test_faults.py
"""
import os
import socket
import struct
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rigol_thd.analysis import analyze                        # noqa: E402
from rigol_thd.scope import MSO5000, ScopeError               # noqa: E402
from rigol_thd.scope import SocketTransport                   # noqa: E402
from tests.mock_mso5000 import MockScope                      # noqa: E402

POINTS, CHUNK = 200_000, 50_000


def _measure(srv, retries, timeout=4.0):
    sc = MSO5000(f"127.0.0.1:{srv.port}", timeout=timeout)
    try:
        fs, v, meta = sc.read_waveform(1, chunk=CHUNK, retries=retries)
        r = analyze(v, fs, max_harmonic=10, sinefit=False, meta=meta)
        return r, meta, None
    except ScopeError as exc:
        return None, None, exc
    finally:
        sc.close()


def case(label, *, mode=None, times=1, retries=2, after=20_000,
         expect_ok=True, timeout=4.0):
    srv = MockScope(points=POINTS, srate=1e6, f0=1000.0, thd_h3_dbc=-55.0)
    srv.start()
    try:
        if mode:
            srv.inject(on_data_request=2, after_bytes=after, times=times,
                       mode=mode, cumulative=True)
        t0 = time.time()
        r, meta, exc = _measure(srv, retries, timeout)
        dt = time.time() - t0
        want = srv.expected_thd_pct()
        if expect_ok:
            ok = r is not None and abs(r.thd_f_pct - want) < 1e-3
            detail = (f"{r.n:,} pts, THD {r.thd_f_pct:.5f} % "
                      f"(want {want:.5f} %), "
                      f"recoveries {meta['transfer_recoveries']}" if r
                      else f"FAILED: {exc}")
        else:
            ok = r is None
            detail = (f"failed as expected: {str(exc)[:60]}" if exc
                      else "A FAILURE WAS EXPECTED but the read succeeded")
        print(f"  {'OK  ' if ok else 'FAIL'}  {label:34s} {detail}  [{dt:.1f} s]")
        return ok
    finally:
        srv.stop()


def late_terminator(delay: float = 1.0) -> bool:
    """A block whose trailing LF is slow must not condemn the link.

    The data is already complete when the terminator is waited for, so a
    timeout there says nothing about the link -- and the LF that turns up
    afterwards must not be read as the answer to the next query.
    """
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]

    def serve():
        conn, _ = srv.accept()
        fh = conn.makefile("rb")
        try:
            while True:
                line = fh.readline()
                if not line:
                    break
                cmd = line.decode("ascii", "replace").strip()
                if cmd == ":WAVeform:DATA?":
                    payload = struct.pack("<4H", 1, 2, 3, 4)
                    conn.sendall(b"#8%08d" % len(payload) + payload)
                    time.sleep(delay)              # the LF is late
                    conn.sendall(b"\n")
                else:
                    conn.sendall(b"RIGOL,MSO5104,TEST,1.0\n")
        except OSError:
            pass
        finally:
            conn.close()

    threading.Thread(target=serve, daemon=True).start()
    io = SocketTransport("127.0.0.1", port, timeout=5.0)
    try:
        block = io.query_block(":WAVeform:DATA?", "u2")
        alive = io.alive
        idn = io.query("*IDN?")
        ok = (list(block) == [1, 2, 3, 4] and alive
              and idn.startswith("RIGOL"))
        detail = (f"block {list(block)}, link alive {alive}, "
                  f"next reply {idn[:24]!r}")
    except Exception as exc:
        ok, detail = False, f"{type(exc).__name__}: {exc}"
    finally:
        io.close()
        srv.close()
    print(f"  {'OK  ' if ok else 'FAIL'}  "
          f"{'late block terminator':34s} {detail}")
    return ok


def disconnect_stops_measuring() -> bool:
    """Disconnect must end a continuous run, not silently reconnect it."""
    from rigol_thd.settings import Settings
    from rigol_thd.tuning import get_profile
    from rigol_thd.webapp import AppState

    import tempfile
    srv = MockScope(points=20_000, srate=1e6, f0=1000.0, thd_h3_dbc=-55.0)
    srv.start()
    try:
        with tempfile.TemporaryDirectory() as d:
            st = AppState(get_profile("desktop"),
                          settings=Settings(os.path.join(d, "s.json")))
            st.connect(f"127.0.0.1:{srv.port}")
            st.start({"continuous": True, "interval": 1, "auto": False,
                      "harmonics": 10, "sinefit": False, "ch": 1})
            time.sleep(2.5)
            st.disconnect()
            seq = st.seq
            time.sleep(4.0)
            extra_results = st.seq - seq
            alive = st.worker is not None and st.worker.is_alive()
            ok = extra_results == 0 and not alive
            detail = (f"{extra_results} further measurement(s), "
                      f"worker alive {alive}")
    finally:
        srv.stop()
    print(f"  {'OK  ' if ok else 'FAIL'}  "
          f"{'disconnect stops a continuous run':34s} {detail}")
    return ok


def main() -> int:
    print("rigol-thd transfer dropout tests")
    print("=" * 78)
    results = [
        case("clean read"),
        case("closed mid-transfer", mode="close"),
        case("TCP RST (cable pulled)", mode="reset"),
        case("short block + close", mode="truncate"),
        case("short block, link still up", mode="short", timeout=3.0),
        case("extra junk bytes (stream slip)", mode="noise"),
        case("2 dropouts in a row, retries=2", mode="reset", times=2),
        case("3 dropouts in a row, retries=2", mode="reset", times=3,
             expect_ok=False),
        case("3 dropouts in a row, retries=5", mode="reset", times=3,
             retries=5),
        case("recovery off (retries=0)", mode="reset", retries=0,
             expect_ok=False),
        late_terminator(),
        disconnect_stops_measuring(),
    ]
    print("=" * 78)
    bad = results.count(False)
    print("all tests passed" if not bad else f"{bad} test(s) failed")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
