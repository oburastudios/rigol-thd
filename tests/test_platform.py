#!/usr/bin/env python3
"""The per-operating-system behaviour, checked from any machine.

Run with:  python3 tests/test_platform.py

Every function in rigol_thd.platformsupport takes the platform (and where
it matters the environment) as an argument, so the Windows branches can be
exercised on Linux and the Linux ones on Windows.  What cannot be tested
this way is anything that calls into the operating system itself -- the
ctypes paths and the real exec -- so those are only checked for not
exploding on the machine running the test.
"""
from __future__ import annotations

import os
import socket
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rigol_thd import platformsupport as ps                   # noqa: E402

results: list[bool] = []

WIN_ENV = {
    "APPDATA": r"C:\Users\ali\AppData\Roaming",
    "LOCALAPPDATA": r"C:\Users\ali\AppData\Local",
    "USERPROFILE": r"C:\Users\ali",
    "SystemRoot": r"C:\Windows",
    "COMSPEC": r"C:\Windows\system32\cmd.exe",
}
NIX_ENV = {"HOME": "/home/ali"}


def check(ok: bool, what: str, detail: str = "") -> bool:
    results.append(bool(ok))
    print(f"  {'OK  ' if ok else 'FAIL'}  {what:44s} {detail}")
    return bool(ok)


def test_platform_detection() -> None:
    check(ps.is_windows("win32") and not ps.is_windows("cygwin"),
          "win32 is Windows, cygwin (POSIX) is not")
    check(not ps.is_windows("linux") and not ps.is_windows("darwin"),
          "Linux and macOS are not Windows")
    check(ps.is_macos("darwin") and not ps.is_macos("linux"),
          "macOS is recognised")
    check(ps.is_windows(None) == sys.platform.startswith("win"),
          "with no argument it describes this machine",
          f"{sys.platform} -> {ps.is_windows(None)}")


def test_config_dir() -> None:
    win = ps.config_base("win32", WIN_ENV)
    check(win == WIN_ENV["APPDATA"], "Windows config dir is %APPDATA%", win)

    no_appdata = {k: v for k, v in WIN_ENV.items() if k != "APPDATA"}
    check(ps.config_base("win32", no_appdata) == WIN_ENV["LOCALAPPDATA"],
          "it falls back to %LOCALAPPDATA%")
    bare = ps.config_base("win32", {"USERPROFILE": r"C:\Users\ali"})
    check("AppData" in bare and "Roaming" in bare,
          "and to the profile directory", bare)

    check(ps.config_base("linux", NIX_ENV) == "/home/ali/.config",
          "Unix config dir is ~/.config")
    check(ps.config_base("linux", {"XDG_CONFIG_HOME": "/cfg",
                                   "HOME": "/home/ali"}) == "/cfg",
          "XDG_CONFIG_HOME wins where it is set")

    check(ps.service_dir("win32") == "",
          "there is no /var/lib service directory on Windows")
    check(ps.service_dir("linux") == "/var/lib/rigol-thd",
          "and there is one on Unix", ps.service_dir("linux"))


def test_settings_path() -> None:
    """settings.default_path must land in the right place per platform."""
    from rigol_thd import settings as st
    keep = dict(os.environ)
    try:
        os.environ.pop("RIGOL_THD_STATE", None)
        path = st.default_path()
        ok = path.endswith(os.path.join("rigol-thd", "settings.json"))
        check(ok, "the settings file is named per platform", path)
        os.environ["RIGOL_THD_STATE"] = os.path.join("x", "y", "own.json")
        check(st.default_path() == os.path.join("x", "y", "own.json"),
              "RIGOL_THD_STATE overrides it", st.default_path())
    finally:
        os.environ.clear()
        os.environ.update(keep)


def test_font_dirs() -> None:
    win = ps.font_dirs("win32", WIN_ENV)
    check(any("Windows" in d and "Fonts" in d for d in win),
          "the Windows font directory is searched", win[-1])
    check(any("Microsoft" in d for d in win),
          "so is the per-user font directory", win[0])
    nix = ps.font_dirs("linux", NIX_ENV)
    check(any(d.startswith("/usr/share/fonts") for d in nix)
          and not any("Windows" in d for d in nix),
          "Unix searches /usr/share/fonts only", nix[0])

    names_r = [p[0] for p in ps.FONT_PAIRS]
    names_b = [p[1] for p in ps.FONT_PAIRS]
    check("segoeui.ttf" in names_r and "segoeuib.ttf" in names_b,
          "the Windows faces are in the name list")
    check("arial.ttf" in names_r and "arialbd.ttf" in names_b,
          "including Arial, whose bold file is named differently")
    check(len(set(names_r)) == len(names_r)
          and len(set(names_b)) == len(names_b),
          "no name is listed twice", f"{len(names_r)} pairs")

    from rigol_thd.pdfwriter import _font_names
    check(_font_names(False) == names_r and _font_names(True) == names_b,
          "the PDF writer takes its names from here")


def test_memory() -> None:
    mb = ps.memory_mb()
    check(mb > 64, "this machine's memory is detected", f"{mb:.0f} MB")
    other = "linux" if sys.platform.startswith("win") else "win32"
    val = ps.memory_mb(other)
    check(isinstance(val, float) and val >= 0.0,
          f"the {other} branch returns a number without raising",
          f"{val:.0f} MB")
    check(ps._memory_mb_sysconf() >= 0.0, "the sysconf fallback is safe")


def test_keepalive() -> None:
    s = socket.socket()
    try:
        how = ps.tune_keepalive(s)
        check(how in ("ioctl", "sockopt", "keepalive"),
              "keepalive is configured on this machine", how)
        how = ps.tune_keepalive(s, plat="win32")
        check(how in ("ioctl", "sockopt", "keepalive"),
              "the Windows branch does not raise here", how)
    finally:
        s.close()
    closed = socket.socket()
    closed.close()
    check(ps.tune_keepalive(closed) == "",
          "a closed socket is reported, not raised")

    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)     # never accepted: with 1, Windows refuses the second probe
    taken = srv.getsockname()[1]
    try:
        check(ps.port_in_use("127.0.0.1", taken) is True,
              "a port being listened on is seen as taken", str(taken))
        check(ps.port_in_use("0.0.0.0", taken) is True,
              "0.0.0.0 is probed as 127.0.0.1")
    finally:
        srv.close()
    check(ps.port_in_use("127.0.0.1", taken) is False,
          "and free again once the listener is gone")


def test_restart_command() -> None:
    py = "/usr/bin/python3"
    cmd = ps.restart_command(["/x/rigol_thd/__main__.py", "--web", "80"],
                             py, "linux")
    check(cmd == [py, "-m", "rigol_thd", "--web", "80"],
          "python -m rigol_thd is rebuilt as such", " ".join(cmd[:3]))
    cmd = ps.restart_command([], py, "linux")
    check(cmd[:3] == [py, "-m", "rigol_thd"],
          "an empty argv falls back to the module")

    cmd = ps.restart_command(["./rigol-thd", "--gui"], py, "linux")
    check(cmd[0] == py and cmd[1].endswith("rigol-thd") and cmd[2] == "--gui",
          "a script is handed to the interpreter", " ".join(cmd[1:]))

    exe = ps.restart_command([r"C:\py\Scripts\rigol-thd.exe", "--web", "80"],
                             "py.exe", "win32")
    check(exe[0].endswith("rigol-thd.exe") and "py.exe" not in exe,
          "an installed .exe is run on its own", " ".join(exe))
    bat = ps.restart_command(["rigol-thd.cmd", "--web", "80"],
                             "py.exe", "win32", WIN_ENV)
    check(bat[0].lower().endswith("cmd.exe") and bat[1] == "/c"
          and bat[2].endswith("rigol-thd.cmd"),
          "a .cmd launcher goes through the shell", " ".join(bat[:2]))
    same = ps.restart_command([r"C:\py\Scripts\rigol-thd.exe", "--web"],
                              "py.exe", "linux")
    check(same[0] == "py.exe",
          "on Unix the same name is still given to the interpreter")

    import rigol_thd.webapp as wa
    wa._capture_restart_cmd()
    check(bool(wa._RESTART_CMD) and wa._RESTART_CWD == os.getcwd(),
          "the web server captures a command at start-up",
          " ".join(wa._RESTART_CMD[:3]))


def test_console_and_display() -> None:
    check(ps.fix_console(plat="linux") == [],
          "the console is left alone outside Windows")

    class FakeStream:
        def __init__(self, enc):
            self.encoding = enc
            self.calls = []

        def reconfigure(self, **kw):
            self.calls.append(kw)
            self.encoding = kw.get("encoding", self.encoding)

    cp = FakeStream("cp1252")
    utf = FakeStream("utf-8")
    done = ps.fix_console([("out", cp), ("err", utf)], plat="win32")
    check(done == ["out"] and cp.encoding == "utf-8"
          and cp.calls[0]["errors"] == "replace",
          "a legacy code page is switched to UTF-8", str(cp.calls))
    check(utf.calls == [], "a UTF-8 stream is left as it is")

    class Stubborn(FakeStream):
        def reconfigure(self, **kw):
            raise OSError("detached")

    check(ps.fix_console([("out", Stubborn("cp437"))], plat="win32") == [],
          "a stream that refuses is not fatal")
    check(ps.fix_console([("out", None)], plat="win32") == [],
          "a missing stream is not fatal")

    check(ps.enable_dpi_awareness("linux") is False,
          "DPI awareness is a no-op outside Windows")
    check(ps.screen_scaling("linux") == 1.0,
          "and the display scale is then 1.0")
    check(isinstance(ps.enable_dpi_awareness(), bool)
          and ps.screen_scaling() >= 1.0,
          "both are safe on this machine", f"{ps.screen_scaling():.2f}x")


def test_no_unix_only_imports() -> None:
    """A module that only exists on Unix would break the import on Windows."""
    import pathlib
    pkg = pathlib.Path(__file__).resolve().parent.parent / "rigol_thd"
    banned = ("fcntl", "termios", "pwd", "grp", "resource", "posix", "tty",
              "pty", "syslog", "crypt")
    bad = []
    for path in sorted(pkg.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for name in banned:
            if f"import {name}" in text:
                bad.append(f"{path.name}: {name}")
    check(not bad, "no module imports a Unix-only library",
          ", ".join(bad) or f"{len(list(pkg.glob('*.py')))} files")


#: A server started through this file takes every Windows branch, which is
#: how the Windows-only restart path is tested on a Unix machine.
_WIN_SERVER = """import sys
sys.path.insert(0, {root!r})
import rigol_thd.platformsupport as ps
ps.PLATFORM = "win32"
from rigol_thd.cli import main
sys.exit(main(sys.argv[1:]))
"""


def test_windows_restart() -> None:
    """The Windows restart: spawn a replacement, exit, keep the port.

    Windows has no exec, so the running process cannot be replaced in
    place; it has to give up the listening socket, start a copy of itself
    and die.  Here that whole path runs on this machine, with
    platformsupport.PLATFORM set to "win32" in the server process.
    """
    import json
    import shutil
    import signal
    import subprocess
    import tempfile
    import urllib.request

    if sys.platform.startswith("win"):
        check(True, "the real restart is covered by test_restart.py",
              "skipped on Windows")
        return

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    tmp = tempfile.mkdtemp(prefix="rigol-thd-win-")
    script = os.path.join(tmp, "winserver.py")
    with open(script, "w", encoding="utf-8") as fh:
        fh.write(_WIN_SERVER.format(root=root))

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ,
               RIGOL_THD_STATE=os.path.join(tmp, "settings.json"))
    log = open(os.path.join(tmp, "server.log"), "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, script, "--web", str(port), "--bind", "127.0.0.1",
         "--scope", "demo:amp", "--connect"],
        cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT,
        start_new_session=True)      # so the replacement can be cleaned up

    def state(timeout=4.0):
        with urllib.request.urlopen(base + "/api/state", timeout=timeout) as f:
            return json.load(f)

    try:
        t0 = up = None
        t0 = time.time()
        while time.time() - t0 < 40:
            try:
                up = state(2.0)
                break
            except Exception:
                time.sleep(0.2)
        check(up is not None, "the server starts with the Windows branches",
              f"{time.time() - t0:.1f} s")
        if up is None:
            return

        def post(path, body):
            req = urllib.request.Request(
                base + path, data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=20) as f:
                return json.load(f)

        # Measure first, so that the state the replacement comes up with
        # (nothing measured yet) really tells the two processes apart.
        post("/api/measure", {"ch": 1, "f0": 1000, "cycles": 50,
                              "harmonics": 20, "window": "blackmanharris",
                              "sinefit": False, "continuous": False})
        st, t0 = {}, time.time()
        while time.time() - t0 < 60:
            st = state()
            if not st["busy"] and st["done"] >= 1:
                break
            time.sleep(0.1)
        check(st.get("done") == 1 and st.get("seq", -1) >= 0,
              "a measurement is made before the restart",
              f"done={st.get('done')} seq={st.get('seq')}")

        check(post("/api/restart", {}).get("ok") is True,
              "/api/restart accepts the request")

        back, t0 = None, time.time()
        while time.time() - t0 < 60:
            try:
                st = state(2.0)
                if st.get("done") == 0 and st.get("seq", 0) < 0:
                    back = st
                    break
            except Exception:
                pass
            time.sleep(0.2)
        check(back is not None, "the replacement took the port back",
              f"{time.time() - t0:.1f} s")
        if back is None:
            return
        time.sleep(1.0)
        check(proc.poll() is not None,
              "the first process exited, as Windows requires",
              f"exit {proc.poll()}")
        check(bool(back) and back.get("connected")
              and "MSO5104" in back.get("idn", ""),
              "and reconnected to the instrument",
              (back or {}).get("idn", "")[:34])
    finally:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except Exception:
            pass
        try:
            proc.wait(timeout=10)
        except Exception:
            pass
        log.close()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    print("platform support")
    print("=" * 78)
    test_platform_detection()
    test_config_dir()
    test_settings_path()
    test_font_dirs()
    test_memory()
    test_keepalive()
    test_restart_command()
    test_console_and_display()
    test_no_unix_only_imports()
    test_windows_restart()
    print("=" * 78)
    bad = results.count(False)
    print(f"{len(results) - bad}/{len(results)} checks passed"
          if bad else "all tests passed")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
