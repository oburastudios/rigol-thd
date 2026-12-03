"""Does the web interface's "Restart" button really restart the process?

Run with:  python3 tests/test_restart.py

The server is started as a separate process, a measurement is made,
/api/restart is called, and the process is shown to come back on the same
port with its state reset.  The test also checks that --no-restart closes
the endpoint, and that the stored language survives a restart.
"""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

results = []


def check(ok: bool, label: str, detail: str = "") -> bool:
    print(f"  {'OK  ' if ok else 'FAIL'}  {label:44s} {detail}")
    results.append(bool(ok))
    return ok


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get(url: str, timeout: float = 5.0):
    with urllib.request.urlopen(url, timeout=timeout) as fh:
        return json.load(fh)


def post(url: str, body: dict, timeout: float = 15.0):
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as fh:
        return json.load(fh)


def wait_up(base: str, timeout: float = 45.0) -> float:
    """Wait until the server answers; return how long it took."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with urllib.request.urlopen(base + "/healthz", timeout=2) as fh:
                if fh.status == 200:
                    return time.time() - t0
        except Exception:
            time.sleep(0.2)
    raise TimeoutError(f"the server did not come up within {timeout:.0f} s")


def start(port: int, *extra: str) -> subprocess.Popen:
    cmd = [sys.executable, "-m", "rigol_thd", "--web", str(port),
           "--bind", "127.0.0.1", "--scope", "demo:amp", "--connect", *extra]
    return subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)


def kill_listener(port: int) -> None:
    """Windows: the restart respawns, so the server outlives our child.

    Nothing inherits it (the parent has exited by then), so whatever still
    listens on the test's port is tracked down and ended here.  A no-op
    anywhere else, where the PID survives the exec.
    """
    if not sys.platform.startswith("win"):
        return
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"],
                             capture_output=True, text=True,
                             timeout=20).stdout
    except Exception:
        return
    pids = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[0].upper() == "TCP" \
                and parts[1].endswith(f":{port}") \
                and parts[3].upper() == "LISTENING":
            pids.add(parts[4])
    for pid in pids:
        try:
            subprocess.run(["taskkill", "/F", "/PID", pid],
                           capture_output=True, timeout=20)
        except Exception:
            pass


def main() -> int:
    print("restarting from the web interface")
    print("=" * 84)
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    proc = start(port)
    try:
        wait_up(base)
        pid0 = proc.pid
        st = get(base + "/api/state")
        check(st.get("can_restart") is True,
              "the interface offers a restart", "can_restart=True")

        # build up some state: make a measurement
        post(base + "/api/measure",
             {"ch": 1, "f0": 1000, "cycles": 50, "harmonics": 20,
              "window": "blackmanharris", "sinefit": False,
              "continuous": False})
        t0 = time.time()
        while time.time() - t0 < 60:
            st = get(base + "/api/state")
            if not st["busy"] and st["done"] >= 1:
                break
            time.sleep(0.1)
        check(st["done"] == 1 and st["seq"] >= 0,
              "there is a measurement before the restart",
              f"done={st['done']} seq={st['seq']} {st['status']}")

        out = post(base + "/api/restart", {})
        check(out.get("ok") and out.get("restarting"),
              "/api/restart accepted the request",
              out.get("cmd", "")[-46:])

        # exec keeps the PID, so wait for the state to reset instead
        t0 = time.time()
        fresh = None
        while time.time() - t0 < 60:
            try:
                st = get(base + "/api/state", timeout=2)
                if st["done"] == 0 and st["seq"] < 0:
                    fresh = time.time() - t0
                    break
            except Exception:
                pass
            time.sleep(0.2)
        check(fresh is not None, "the server came back on the same port",
              f"{fresh:.1f} s" if fresh else "it did not within 60 s")
        if fresh is None:
            return 1

        check(st["done"] == 0 and st["seq"] < 0,
              "the measurement state was reset",
              f"done={st['done']} seq={st['seq']}")
        try:
            get(base + "/api/result", timeout=5)
            check(False, "the earlier result was cleared", "it is still there")
        except urllib.error.HTTPError as exc:
            check(exc.code == 404, "the earlier result was cleared",
                  f"HTTP {exc.code}")

        check(st["connected"] and "MSO5104" in st["idn"],
              "--connect was applied again", st["idn"][:38])
        if sys.platform.startswith("win"):
            # Windows has no exec: the process is respawned, so the one
            # started here is gone while the port keeps being served.
            check(True, "the server was respawned (Windows has no exec)",
                  f"first PID {pid0}, exit {proc.poll()}")
        else:
            check(proc.poll() is None and proc.pid == pid0,
                  "the process did not die (os.execv, same PID)",
                  f"PID {proc.pid}")

        # --- the stored language survives a restart -------------------
        post(base + "/api/settings", {"language": "tr"})
        page = urllib.request.urlopen(base + "/", timeout=10).read()
        check(b'<html lang="tr"' in page, "the language was switched to tr",
              f"{len(page) / 1024:.0f} KiB")
        post(base + "/api/restart", {})
        t0 = time.time()
        back = None
        while time.time() - t0 < 60:
            try:
                st = get(base + "/api/state", timeout=2)
                if st["seq"] < 0:
                    back = st
                    break
            except Exception:
                pass
            time.sleep(0.2)
        page = (urllib.request.urlopen(base + "/", timeout=10).read()
                if back else b"")
        check(bool(back) and back.get("language") == "tr"
              and b'<html lang="tr"' in page,
              "the language survived the restart",
              f"language={back.get('language') if back else '-'}")
        post(base + "/api/settings", {"language": "en"})
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        kill_listener(port)

    # does --no-restart close the endpoint?
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    proc = start(port, "--no-restart")
    try:
        wait_up(base)
        st = get(base + "/api/state")
        check(st.get("can_restart") is False,
              "--no-restart hides the button", "can_restart=False")
        try:
            post(base + "/api/restart", {})
            check(False, "--no-restart refuses the endpoint",
                  "the request was accepted")
        except urllib.error.HTTPError as exc:
            check(exc.code == 403, "--no-restart refuses the endpoint",
                  f"HTTP {exc.code}")
        time.sleep(1.5)
        check(proc.poll() is None and get(base + "/api/state")["done"] == 0,
              "the process stayed up", "it was not restarted")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()

    print("=" * 84)
    bad = results.count(False)
    print("all tests passed" if not bad else f"{bad} test(s) failed")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
