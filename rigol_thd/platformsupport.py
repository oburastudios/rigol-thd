"""Everything the program has to do differently per operating system.

Linux, Windows and macOS disagree about where settings belong, where fonts
live, how much memory the machine has, how a TCP keepalive is configured and
how a process replaces itself.  Each difference is one function here, so the
rest of the package stays free of ``if sys.platform`` branches.

Every function takes an optional ``plat`` (and sometimes ``env``) so the
other platform's behaviour can be tested from any machine; left out, they
describe the machine the program is running on.
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys

#: ``sys.platform`` of this machine, in one place so tests can pass another.
PLATFORM = sys.platform


def is_windows(plat: str | None = None) -> bool:
    return (plat if plat is not None else PLATFORM).startswith("win")


def is_macos(plat: str | None = None) -> bool:
    return (plat if plat is not None else PLATFORM) == "darwin"


# -- where files belong ----------------------------------------------------
def config_base(plat: str | None = None,
                env: dict | None = None) -> str:
    """The directory per-user configuration goes under.

    Windows: ``%APPDATA%`` (``...\\AppData\\Roaming``), which roams with the
    user and is what every other Windows program uses.  Elsewhere:
    ``$XDG_CONFIG_HOME`` or ``~/.config``.
    """
    env = os.environ if env is None else env
    if is_windows(plat):
        base = env.get("APPDATA") or env.get("LOCALAPPDATA")
        if base:
            return base
        home = env.get("USERPROFILE") or os.path.expanduser("~")
        return os.path.join(home, "AppData", "Roaming")
    base = env.get("XDG_CONFIG_HOME")
    if base:
        return base
    home = env.get("HOME") or os.path.expanduser("~")
    return home.rstrip("/") + "/.config"   # not os.path: plat may be forced


#: The system-wide directory the systemd unit uses; it has no Windows twin.
SERVICE_DIR = "/var/lib/rigol-thd"


def service_dir(plat: str | None = None) -> str:
    """The service's writable directory, or "" where there is none."""
    return "" if is_windows(plat) else SERVICE_DIR


# -- fonts for the PDF report ---------------------------------------------
#: (regular, bold) file names, best first.  Windows spells its bold faces
#: ``arialbd.ttf`` rather than ``Arial-Bold.ttf``, hence the pairs.
FONT_PAIRS = (
    ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf"),
    ("LiberationSans-Regular.ttf", "LiberationSans-Bold.ttf"),
    ("NotoSans-Regular.ttf", "NotoSans-Bold.ttf"),
    ("FreeSans.ttf", "FreeSansBold.ttf"),
    ("segoeui.ttf", "segoeuib.ttf"),          # Windows, the default face
    ("calibri.ttf", "calibrib.ttf"),          # Windows
    ("arial.ttf", "arialbd.ttf"),             # Windows
    ("tahoma.ttf", "tahomabd.ttf"),           # Windows
    ("verdana.ttf", "verdanab.ttf"),          # Windows
    ("Arial.ttf", "Arial Bold.ttf"),          # macOS
    ("Helvetica.ttf", "Helvetica-Bold.ttf"),
)

_UNIX_FONT_DIRS = (
    "/usr/share/fonts/truetype/dejavu",
    "/usr/share/fonts/truetype/liberation",
    "/usr/share/fonts/truetype/liberation2",
    "/usr/share/fonts/truetype/noto",
    "/usr/share/fonts/truetype/freefont",
    "/usr/share/fonts/TTF",
    "/usr/share/fonts",
    "/usr/local/share/fonts",
    "/Library/Fonts",
    "/System/Library/Fonts/Supplemental",
)


def font_dirs(plat: str | None = None, env: dict | None = None) -> list[str]:
    """Directories that may hold a Unicode TrueType font, best first."""
    env = os.environ if env is None else env
    if is_windows(plat):
        out = []
        local = env.get("LOCALAPPDATA")
        if local:          # fonts installed "for me only" land here
            out.append(os.path.join(local, "Microsoft", "Windows", "Fonts"))
        root = env.get("SystemRoot") or env.get("windir") or "C:\\Windows"
        out.append(os.path.join(root, "Fonts"))
        return out
    return list(_UNIX_FONT_DIRS)


# -- how much memory the machine has --------------------------------------
def memory_mb(plat: str | None = None) -> float:
    """Total physical memory in MiB, or 0.0 when it cannot be determined."""
    if is_windows(plat):
        return _memory_mb_windows()
    mb = _memory_mb_proc()
    if mb:
        return mb
    return _memory_mb_sysconf()


def _memory_mb_proc() -> float:
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    return float(line.split()[1]) / 1024.0
    except (OSError, ValueError, IndexError):
        pass
    return 0.0


def _memory_mb_sysconf() -> float:
    """macOS and the BSDs: pages x page size."""
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        size = os.sysconf("SC_PAGE_SIZE")
    except (AttributeError, ValueError, OSError):
        return 0.0
    if not pages or not size or pages < 0 or size < 0:
        return 0.0
    return pages * size / (1024.0 * 1024.0)


def _memory_mb_windows() -> float:
    """GlobalMemoryStatusEx through ctypes; no extra package needed."""
    try:
        import ctypes

        class _MemoryStatusEx(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        st = _MemoryStatusEx()
        st.dwLength = ctypes.sizeof(_MemoryStatusEx)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return 0.0
        return st.ullTotalPhys / (1024.0 * 1024.0)
    except Exception:
        return 0.0


# -- sockets ---------------------------------------------------------------
def tune_keepalive(sock: socket.socket, idle: float = 10.0,
                   interval: float = 5.0, count: int = 3,
                   plat: str | None = None) -> str:
    """Ask the kernel to notice a pulled cable within a few seconds.

    Returns which mechanism was used ("ioctl", "sockopt", "keepalive" or
    "" when even SO_KEEPALIVE was refused), which makes it testable.
    """
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    except OSError:
        return ""
    how = "keepalive"
    if is_windows(plat) and hasattr(socket, "SIO_KEEPALIVE_VALS"):
        try:
            sock.ioctl(socket.SIO_KEEPALIVE_VALS,
                       (1, int(idle * 1000), int(interval * 1000)))
            return "ioctl"
        except (OSError, ValueError, AttributeError, NotImplementedError):
            pass
    for name, val in (("TCP_KEEPIDLE", idle), ("TCP_KEEPINTVL", interval),
                      ("TCP_KEEPCNT", count)):
        num = getattr(socket, name, None)
        if num is None:
            continue
        try:
            sock.setsockopt(socket.IPPROTO_TCP, num, int(val))
            how = "sockopt"
        except OSError:
            pass
    return how


def port_in_use(host: str, port: int, plat: str | None = None,
                timeout: float = 0.4) -> bool:
    """Whether something already answers on this address.

    SO_REUSEADDR has to stay on so that a restart can take the port back
    while the connection that asked for the restart is still in TIME_WAIT --
    but on Windows that same option lets a second program bind a port that
    is *being served*, and the two then split the incoming connections
    between them.  Asking first turns that into a clear refusal.

    A probe, not a guarantee: between this and the bind the port could be
    taken by someone else, and bind still reports that.
    """
    addr = "127.0.0.1" if host in ("", "0.0.0.0", "::") else host
    try:
        with socket.create_connection((addr, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


# -- console ---------------------------------------------------------------
def fix_console(streams=None, plat: str | None = None) -> list[str]:
    """Make sure the reports can be printed, whatever the code page.

    A Windows console itself takes any character, but as soon as the output
    is piped or redirected Python falls back to the legacy code page (cp1252,
    cp857...) and the report's box-drawing lines, "±" and "µ" raise
    UnicodeEncodeError.  Switching those streams to UTF-8 avoids it.

    Returns the names of the streams that were changed.
    """
    if not is_windows(plat):
        return []
    changed = []
    for name, stream in (streams or (("stdout", sys.stdout),
                                     ("stderr", sys.stderr))):
        if stream is None:
            continue
        enc = (getattr(stream, "encoding", "") or "").lower()
        if enc.replace("-", "").replace("_", "") in ("utf8", "utf8sig"):
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
            changed.append(name)
        except Exception:
            pass
    return changed


# -- the desktop window ----------------------------------------------------
def enable_dpi_awareness(plat: str | None = None) -> bool:
    """Tell Windows the window scales itself, so Tk is not drawn blurred."""
    if not is_windows(plat):
        return False
    try:
        import ctypes
        try:
            # 1 = system DPI aware, which is as much as Tk 8.6 can honour
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
            return True
        except Exception:
            return bool(ctypes.windll.user32.SetProcessDPIAware())
    except Exception:
        return False


def screen_scaling(plat: str | None = None) -> float:
    """The display scaling (1.0 = 96 dpi), or 1.0 when it is unknown."""
    if not is_windows(plat):
        return 1.0
    try:
        import ctypes
        dpi = 0
        try:
            dpi = int(ctypes.windll.user32.GetDpiForSystem())
        except Exception:
            dc = ctypes.windll.user32.GetDC(0)
            if dc:
                dpi = int(ctypes.windll.gdi32.GetDeviceCaps(dc, 88))
                ctypes.windll.user32.ReleaseDC(0, dc)
        if 48 <= dpi <= 480:
            return dpi / 96.0
    except Exception:
        pass
    return 1.0


# -- restarting the process ------------------------------------------------
def restart_command(argv: list[str], executable: str | None = None,
                    plat: str | None = None,
                    env: dict | None = None) -> list[str]:
    """The command that starts this program again, exactly as it was.

    ``python -m rigol_thd ...`` has to be rebuilt as such, because
    ``sys.argv[0]`` is then the package's ``__main__.py`` and running that
    file directly breaks the relative imports.  An installed console script
    is a native ``.exe`` on Windows, which must be run on its own rather
    than handed to the interpreter.
    """
    env = os.environ if env is None else env
    executable = executable or sys.executable
    argv0 = argv[0] if argv else ""
    rest = list(argv[1:])
    base = os.path.basename(argv0).lower()
    if base == "__main__.py" or not argv0:
        return [executable, "-m", "rigol_thd"] + rest
    ext = os.path.splitext(base)[1]
    if is_windows(plat):
        if ext in (".exe", ".com"):
            return [os.path.abspath(argv0)] + rest
        if ext in (".cmd", ".bat"):
            comspec = env.get("COMSPEC") or "cmd.exe"
            return [comspec, "/c", os.path.abspath(argv0)] + rest
    return [executable, os.path.abspath(argv0)] + rest


def replace_process(cmd: list[str], cwd: str = "",
                    plat: str | None = None) -> None:
    """Start the program again in place of this process.  Never returns.

    Unix: ``os.execv``, which keeps the PID, so systemd does not count the
    restart against ``Restart=`` and the terminal stays attached.

    Windows has no real exec -- the C runtime's version starts a *new*
    process whose PID differs and mangles arguments that contain spaces --
    so the replacement is spawned explicitly and this process then exits.
    The listening socket must already be closed by the caller; it is not
    inherited (PEP 446), but the port is only free once it is gone.
    """
    if cwd:
        try:
            os.chdir(cwd)
        except OSError:
            pass
    if is_windows(plat):
        subprocess.Popen(cmd, cwd=cwd or None, close_fds=True)
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(0)
    os.execv(cmd[0], cmd)
