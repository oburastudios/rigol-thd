"""SCPI driver for the Rigol MSO5000 series (MSO5074/5102/5104/5204/5354).

Two transports are supported:
  * a raw TCP socket (port 5555) -- no extra package, preferred over LAN
  * pyvisa                       -- for USB-TMC or VXI-11

Usage::

    sc = MSO5000("192.168.1.50")          # raw socket
    sc = MSO5000("USB0::0x1AB1::0x0515::MS5A000000000::INSTR")   # pyvisa
    print(sc.idn)
    fs, v, meta = sc.read_waveform(1)
"""
from __future__ import annotations

import math
import re
import socket
import time
from typing import Iterable

import numpy as np

from .i18n import t
from .platformsupport import tune_keepalive

DEFAULT_PORT = 5555

#: Memory depths an MSO5000 offers (with a single channel enabled).
MEM_DEPTHS = (
    1_000, 10_000, 100_000, 1_000_000, 10_000_000, 25_000_000,
    50_000_000, 100_000_000, 200_000_000,
)

#: Vertical sensitivity steps (V/div), a 1-2-5 sequence.
VOLT_DIVS = tuple(
    m * 10 ** e for e in range(-3, 2) for m in (1.0, 2.0, 5.0)
) + (10.0,)

#: Time base steps (s/div), a 1-2-5 sequence.
TIME_DIVS = tuple(
    m * 10 ** e for e in range(-9, 3) for m in (1.0, 2.0, 5.0)
)

INVALID = 9.9e37  # what Rigol returns for "could not measure"


class ScopeError(RuntimeError):
    """Something went wrong talking to the oscilloscope."""


class ScopeLinkError(ScopeError):
    """A link-level failure: a drop, a timeout, a short or corrupt block.

    These are treated as transient: the link can be re-established and the
    transfer resumed where it stopped.  Protocol and parameter mistakes
    stay plain ScopeError, because retrying those would not help.
    """


# --------------------------------------------------------------------------
# Transports
# --------------------------------------------------------------------------
class SocketTransport:
    """Rigol's raw SCPI socket on port 5555."""

    name = "socket"

    def __init__(self, host: str, port: int = DEFAULT_PORT,
                 timeout: float = 20.0):
        self.host, self.port = host, port
        self._timeout = timeout
        self._buf = bytearray()
        self._dead = False
        self._peer_gone = False   # the socket itself failed, not a timeout
        self._stray_lf = False    # a block terminator that is still in flight
        self.reconnects = 0
        self._sock = self._connect()

    # -- opening the link ------------------------------------------------
    def _connect(self) -> socket.socket:
        try:
            sock = socket.create_connection((self.host, self.port),
                                            timeout=self._timeout)
        except OSError as exc:
            raise ScopeLinkError(t("err.connect_failed", host=self.host,
                                   port=self.port, error=exc)) from exc
        sock.settimeout(self._timeout)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        # Notice a pulled cable or a powered-down instrument; without this
        # a recv can block forever.
        # Windows configures the timings through an ioctl rather than
        # socket options, so the details live in platformsupport.
        tune_keepalive(sock, idle=10, interval=5, count=3)
        self._dead = False
        return sock

    def reconnect(self) -> None:
        """Close and reopen the socket, dropping the buffer (resync)."""
        try:
            self._sock.close()
        except OSError:
            pass
        self._buf.clear()
        self._peer_gone = False
        self._stray_lf = False
        self._sock = self._connect()
        self.reconnects += 1

    # -- basics ------------------------------------------------------------
    def set_timeout(self, seconds: float) -> None:
        self._timeout = seconds
        try:
            self._sock.settimeout(seconds)
        except OSError:
            pass

    def close(self) -> None:
        self._dead = True
        try:
            self._sock.close()
        except OSError:
            pass

    @property
    def alive(self) -> bool:
        return not self._dead

    def _die(self, msg: str,
             exc: BaseException | None = None) -> "ScopeLinkError":
        self._dead = True
        err = ScopeLinkError(msg)
        if exc is not None:
            err.__cause__ = exc
        return err

    def write(self, cmd: str) -> None:
        if self._dead:
            raise ScopeLinkError(t("err.link_down"))
        try:
            self._sock.sendall(cmd.encode("ascii") + b"\n")
        except socket.timeout as exc:
            raise self._die(t("err.write_timeout", cmd=cmd), exc) from exc
        except OSError as exc:
            raise self._die(t("err.write_failed", cmd=cmd, error=exc),
                            exc) from exc

    def _fill(self) -> None:
        if self._dead:
            raise ScopeLinkError(t("err.link_down"))
        try:
            chunk = self._sock.recv(1 << 20)
        except socket.timeout as exc:
            raise self._die(t("err.read_timeout",
                               timeout=f"{self._timeout:.1f}"), exc) from exc
        except OSError as exc:
            self._peer_gone = True
            raise self._die(t("err.read_lost", error=exc), exc) from exc
        if not chunk:
            self._peer_gone = True
            raise self._die(t("err.closed_by_scope"))
        self._buf += chunk

    def drain(self, seconds: float = 0.3) -> int:
        """Drop leftover bytes from the socket; returns how many."""
        dropped = len(self._buf)
        self._buf.clear()
        self._stray_lf = False
        if self._dead:
            return dropped
        old = self._timeout
        deadline = time.time() + seconds
        try:
            self._sock.settimeout(0.05)
            while time.time() < deadline:
                try:
                    chunk = self._sock.recv(1 << 16)
                except socket.timeout:
                    break
                except OSError:
                    self._dead = True
                    break
                if not chunk:
                    self._dead = True
                    break
                dropped += len(chunk)
        finally:
            try:
                self._sock.settimeout(old)
            except OSError:
                pass
        return dropped

    def _read_until_lf(self) -> bytes:
        while True:
            while b"\n" not in self._buf:
                self._fill()
            idx = self._buf.index(b"\n")
            line = bytes(self._buf[:idx])
            del self._buf[: idx + 1]
            line = line.rstrip(b"\r")
            if line or not self._stray_lf:
                return line
            # An empty line while a block terminator was still in flight:
            # this is that terminator, not the answer to our query.  Taking
            # it as the answer would put every later reply one behind.
            self._stray_lf = False

    def _read_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            self._fill()
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _eat_terminator(self) -> None:
        """Swallow the LF after a block, if there is one.

        The block is already complete at this point, so a late (or absent)
        terminator must not condemn the link: only a socket that really
        failed does.  Waiting the full timeout here would also stall every
        read, hence the short grace period.
        """
        if not self._buf:
            if not self._grace_fill(0.4):
                # It is still on its way.  Note that, so the next response
                # read does not mistake it for an empty answer.
                self._stray_lf = True
                return
        self._stray_lf = not self._strip_terminator()

    def _grace_fill(self, seconds: float) -> bool:
        """Wait briefly for more bytes.  A timeout is not a failure here."""
        old = self._timeout
        was_dead = self._dead
        try:
            self._sock.settimeout(seconds)
        except OSError:
            return False
        try:
            self._fill()
            return True
        except ScopeError:
            self._dead = was_dead or self._peer_gone
            return False
        finally:
            try:
                self._sock.settimeout(old)
            except OSError:
                pass

    def _strip_terminator(self) -> bool:
        """Remove leading CR/LF bytes; True if there were any."""
        found = False
        while self._buf[:1] in (b"\n", b"\r"):
            del self._buf[:1]
            found = True
        return found



    # -- SCPI -----------------------------------------------------------
    def query(self, cmd: str) -> str:
        self.write(cmd)
        return self._read_until_lf().decode("ascii", "replace").strip()

    def query_block(self, cmd: str, dtype: str) -> np.ndarray:
        """Read an IEEE 488.2 definite-length block as ``dtype``."""
        self.write(cmd)
        # A block always starts with '#'; anything else in front of it is a
        # terminator left over from the previous one.
        first = self._read_exact(1)
        while first in (b"\n", b"\r"):
            self._stray_lf = False
            first = self._read_exact(1)
        head = first + self._read_exact(1)
        if head[:1] != b"#" or not head[1:2].isdigit():
            # The stream has slipped (leftovers from an earlier transfer),
            # so a resync is needed rather than a retry of this read.
            raise self._die(t("err.block_header", head=head))
        ndig = int(head[1:2])
        if ndig == 0:          # indefinite length: read up to the LF
            payload = self._read_until_lf()
        else:
            digits = self._read_exact(ndig)
            if not digits.isdigit():
                raise self._die(t("err.block_length", digits=digits))
            payload = self._read_exact(int(digits))
            self._eat_terminator()
        item = np.dtype(dtype).itemsize
        if len(payload) % item:
            raise self._die(t("err.block_size", size=len(payload),
                               item=item))
        return np.frombuffer(payload, dtype=np.dtype(dtype).newbyteorder("<"))


class VisaTransport:
    """USB-TMC / VXI-11 / TCPIP through pyvisa."""

    name = "visa"

    def __init__(self, resource: str, timeout: float = 20.0):
        try:
            import pyvisa
        except ImportError as exc:  # pragma: no cover
            raise ScopeError(t("err.pyvisa_missing")) from exc
        self._resource = resource
        self._timeout = timeout
        self.reconnects = 0
        self._rm = pyvisa.ResourceManager()
        self._inst = None
        self._open()

    def _open(self) -> None:
        try:
            self._inst = self._rm.open_resource(self._resource)
        except Exception as exc:
            raise ScopeLinkError(t("err.visa_open", resource=self._resource,
                                   error=exc)) from exc
        self._inst.timeout = self._timeout * 1000.0
        self._inst.chunk_size = 1 << 20
        self._inst.read_termination = "\n"
        self._inst.write_termination = "\n"

    def reconnect(self) -> None:
        try:
            if self._inst is not None:
                self._inst.close()
        except Exception:
            pass
        self._inst = None
        self._open()
        self.reconnects += 1

    @property
    def alive(self) -> bool:
        return self._inst is not None

    def set_timeout(self, seconds: float) -> None:
        self._timeout = seconds
        if self._inst is not None:
            self._inst.timeout = seconds * 1000.0

    def close(self) -> None:
        try:
            if self._inst is not None:
                self._inst.close()
            self._rm.close()
        except Exception:
            pass
        self._inst = None

    def drain(self, seconds: float = 0.3) -> int:
        """Drop whatever VISA still has buffered."""
        if self._inst is None:
            return 0
        dropped = 0
        old = self._inst.timeout
        try:
            self._inst.timeout = max(50.0, seconds * 1000.0)
            while True:
                try:
                    dropped += len(self._inst.read_raw())
                except Exception:
                    break
        finally:
            try:
                self._inst.timeout = old
            except Exception:
                pass
        return dropped

    def _check(self):
        if self._inst is None:
            raise ScopeLinkError(t("err.visa_closed"))
        return self._inst

    def write(self, cmd: str) -> None:
        try:
            self._check().write(cmd)
        except ScopeError:
            raise
        except Exception as exc:
            self._inst = None
            raise ScopeLinkError(t("err.visa_write", cmd=cmd,
                                   error=exc)) from exc

    def query(self, cmd: str) -> str:
        try:
            return self._check().query(cmd).strip()
        except ScopeError:
            raise
        except Exception as exc:
            self._inst = None
            raise ScopeLinkError(t("err.visa_query", cmd=cmd,
                                   error=exc)) from exc

    def query_block(self, cmd: str, dtype: str) -> np.ndarray:
        try:
            data = self._check().query_binary_values(
                cmd, datatype=dtype, is_big_endian=False,
                container=lambda x: np.asarray(x), header_fmt="ieee",
            )
        except ScopeError:
            raise
        except Exception as exc:
            self._inst = None
            raise ScopeLinkError(t("err.visa_block", error=exc)) from exc
        return np.asarray(data)


def open_transport(resource: str, timeout: float = 20.0):
    """Pick the right transport for a resource string."""
    res = resource.strip()
    if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}(:\d+)?", res):
        host, _, port = res.partition(":")
        return SocketTransport(host, int(port or DEFAULT_PORT), timeout)
    low = res.lower()
    if (low.startswith(("usb", "gpib", "asrl"))
            or "::instr" in low or "::socket" in low):
        return VisaTransport(res, timeout)
    # a bare name or host name -> raw socket
    host, _, port = res.partition(":")
    return SocketTransport(host, int(port or DEFAULT_PORT), timeout)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def _snap_up(value: float, steps: Iterable[float]) -> float:
    steps = sorted(steps)
    for s in steps:
        if s >= value * (1 - 1e-9):
            return s
    return steps[-1]


def _snap_down(value: float, steps: Iterable[float]) -> float:
    steps = sorted(steps)
    out = steps[0]
    for s in steps:
        if s <= value * (1 + 1e-9):
            out = s
    return out


# --------------------------------------------------------------------------
# Instrument
# --------------------------------------------------------------------------
class MSO5000:
    """An MSO5000-series oscilloscope."""

    def __init__(self, resource: str, timeout: float = 20.0,
                 verbose: bool = False):
        self.resource = resource
        self.verbose = verbose
        self.io = open_transport(resource, timeout)
        self._timeout = timeout
        try:
            self.idn = self.io.query("*IDN?")
        except ScopeError:
            raise
        if "RIGOL" not in self.idn.upper():
            # Carry on, but say so: it may well still speak the same SCPI.
            print(t("cli.warn_prefix") + " "
                  + t("warn.unexpected_idn", idn=self.idn))
        self.model = self.idn.split(",")[1].strip() if "," in self.idn else "?"

    # -- basic io ----------------------------------------------------------
    def write(self, cmd: str) -> None:
        if self.verbose:
            print(f"  -> {cmd}")
        self.io.write(cmd)

    def query(self, cmd: str) -> str:
        if self.verbose:
            print(f"  -> {cmd}")
        out = self.io.query(cmd)
        if self.verbose:
            print(f"  <- {out[:80]}")
        return out

    def query_float(self, cmd: str) -> float:
        try:
            return float(self.query(cmd))
        except ValueError:
            return float("nan")

    def close(self) -> None:
        self.io.close()

    # -- link recovery -------------------------------------------------
    @property
    def alive(self) -> bool:
        return bool(getattr(self.io, "alive", True))

    @property
    def reconnects(self) -> int:
        return int(getattr(self.io, "reconnects", 0))

    def reconnect(self, attempts: int = 3, delay: float = 0.5,
                  notify=None) -> None:
        """Re-establish the link and check we got the same instrument.

        Instrument state (memory depth, channel, trigger) lives in the
        scope and survives this; reopening the socket also resynchronises
        the protocol, because the buffer is dropped with it.
        """
        last: Exception | None = None
        for i in range(max(1, attempts)):
            if i:
                time.sleep(delay * (2 ** (i - 1)))
            try:
                self.io.reconnect()
                idn = self.io.query("*IDN?")
            except ScopeError as exc:
                last = exc
                if notify:
                    notify(t("link.reconnect_failed", n=i + 1,
                             total=attempts, error=exc))
                continue
            if idn.strip() and idn.strip() != self.idn.strip():
                # We may have reached a different instrument (DHCP moved
                # the address), and silently measuring that would be worse
                # than failing here.
                raise ScopeError(t("err.different_device", idn=idn,
                                   previous=self.idn))
            if notify:
                notify(t("link.reconnected", resource=self.resource))
            return
        raise ScopeLinkError(t("err.reconnect_failed", resource=self.resource,
                               error=last)) from last

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def wait(self) -> None:
        """Block until pending operations finish (*OPC?)."""
        self.query("*OPC?")

    # -- running ---------------------------------------------------------
    def run(self) -> None:
        self.write(":RUN")

    def stop(self) -> None:
        self.write(":STOP")

    def single(self) -> None:
        self.write(":SINGle")

    def clear_sweeps(self) -> None:
        self.write(":CLEar")

    def trigger_status(self) -> str:
        return self.query(":TRIGger:STATus?").upper()

    def acquire_single(self, timeout: float = 10.0,
                       min_wait: float = 0.0) -> bool:
        """Take one trigger and wait for the capture to finish.

        Right after :SINGle the status can still say STOP from before, so a
        STOP only counts once the scope has been seen armed, or after
        ``min_wait`` (the record's own length, at least).
        """
        self.write(":SINGle")
        t0 = time.time()
        armed = False
        while time.time() - t0 < timeout:
            st = self.trigger_status()
            if not st.startswith("STOP"):
                armed = True
            elif armed or time.time() - t0 >= min_wait:
                return True
            time.sleep(0.05)
        self.stop()
        return False

    def average_settle(self, averages: int, extra: float = 0.3) -> None:
        """Wait for the averaging statistics to fill."""
        self.clear_sweeps()
        self.run()
        tdiv = self.query_float(":TIMebase:MAIN:SCALe?")
        frame = max(tdiv * 10.0, 1e-3)
        time.sleep(min(30.0, averages * frame * 1.4 + extra))
        self.stop()

    # -- channel -----------------------------------------------------------
    def channel_display(self, ch: int, on: bool = True) -> None:
        self.write(f":CHANnel{ch}:DISPlay {'ON' if on else 'OFF'}")

    def configure_channel(
        self, ch: int, *, coupling: str | None = None, bwlimit: str | None = None,
        scale: float | None = None, offset: float | None = None,
        probe: float | None = None, impedance: str | None = None,
        invert: bool | None = None, units: str | None = None,
    ) -> None:
        self.channel_display(ch, True)
        if probe is not None:
            self.write(f":CHANnel{ch}:PROBe {probe:g}")
        if impedance is not None:
            self.write(f":CHANnel{ch}:IMPedance {impedance}")
        if coupling is not None:
            self.write(f":CHANnel{ch}:COUPling {coupling}")
        if bwlimit is not None:
            self.write(f":CHANnel{ch}:BWLimit {bwlimit}")
        if units is not None:
            self.write(f":CHANnel{ch}:UNITs {units}")
        if invert is not None:
            self.write(f":CHANnel{ch}:INVert {'ON' if invert else 'OFF'}")
        if scale is not None:
            self.write(f":CHANnel{ch}:SCALe {scale:g}")
        if offset is not None:
            self.write(f":CHANnel{ch}:OFFSet {offset:g}")

    def channel_info(self, ch: int) -> dict:
        return {
            "channel": ch,
            "scale_v_div": self.query_float(f":CHANnel{ch}:SCALe?"),
            "offset_v": self.query_float(f":CHANnel{ch}:OFFSet?"),
            "coupling": self.query(f":CHANnel{ch}:COUPling?"),
            "bwlimit": self.query(f":CHANnel{ch}:BWLimit?"),
            "probe": self.query_float(f":CHANnel{ch}:PROBe?"),
            "impedance": self.query(f":CHANnel{ch}:IMPedance?"),
            "units": self.query(f":CHANnel{ch}:UNITs?"),
        }

    # -- acquisition and time base -----------------------------------------
    def configure_acquire(
        self, atype: str = "HRESolution", averages: int | None = None,
        mem_depth: int | str | None = None,
    ) -> None:
        self.write(f":ACQuire:TYPE {atype}")
        if averages:
            self.write(f":ACQuire:AVERages {int(averages)}")
        if mem_depth is not None:
            val = (mem_depth if isinstance(mem_depth, str)
                   else str(int(mem_depth)))
            self.write(f":ACQuire:MDEPth {val}")

    def set_timebase(self, scale: float, offset: float = 0.0) -> None:
        self.write(f":TIMebase:MAIN:SCALe {scale:g}")
        self.write(f":TIMebase:MAIN:OFFSet {offset:g}")

    def sample_rate(self) -> float:
        return self.query_float(":ACQuire:SRATe?")

    def mem_depth(self) -> float:
        txt = self.query(":ACQuire:MDEPth?")
        try:
            return float(txt)
        except ValueError:
            return float("nan")

    # -- automatic measurements --------------------------------------------
    def measure(self, item: str, ch: int) -> float:
        val = self.query_float(f":MEASure:ITEM? {item},CHANnel{ch}")
        return (float("nan")
                if (not math.isfinite(val) or abs(val) > 1e30) else val)

    # -- the screen record: fast, and it sees an overrange ---------------
    # On an MSO5104 (firmware 00.01.03) every :MEASure:ITEM? takes 4-8 s,
    # answers 9.9E37 once the trace leaves the screen and may give a value
    # from before the last change.  The 1000-point screen record reads in
    # about half a second, and its BYTE codes pin at 0 / 255 when the
    # signal is off the screen.
    def screen(self, ch: int) -> tuple[float, np.ndarray, bool]:
        """(sample rate, volts, off the screen?) of the displayed trace."""
        fs, v, meta = self.read_waveform(ch, mode="NORMal", fmt="BYTE",
                                         retries=1)
        cmin, cmax = meta.get("code_min"), meta.get("code_max")
        over = (cmin is not None and cmax is not None
                and (cmin <= 1 or cmax >= 254))
        return fs, v, bool(over)

    @staticmethod
    def screen_frequency(fs: float, v: np.ndarray) -> float:
        """The strongest tone of a screen record; nan when it cannot tell
        (fewer than 4 cycles, or fewer than 8 points per cycle)."""
        n = len(v)
        if n < 64 or not (fs > 0):
            return float("nan")
        x = (v - v.mean()) * np.hanning(n)
        mag = np.abs(np.fft.rfft(x))
        mag[0] = 0.0
        k = int(np.argmax(mag))
        if k < 4 or k > n / 8 or k + 1 >= len(mag):
            return float("nan")
        a, b, c = np.log(mag[k - 1:k + 2] + 1e-30)
        d = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) != 0 else 0.0
        return float((k + d) * fs / n)

    def measure_frequency(self, ch: int, retries: int = 3) -> float:
        try:
            fs, v, _ = self.screen(ch)
            f = self.screen_frequency(fs, v)
            if math.isfinite(f) and f > 0:
                return f
        except ScopeError:
            pass
        for _ in range(retries):
            f = self.measure("FREQuency", ch)
            if math.isfinite(f) and f > 0:
                return f
            time.sleep(0.25)
        return float("nan")

    # -- built-in generator (the AWG option, :SOURce<n>) --------------------
    # Amplitudes are peak-to-peak, as the instrument's own menu has them.
    def gen_errors(self) -> list[str]:
        """Drain the instrument's error queue; [] when it is empty."""
        out = []
        for _ in range(10):
            txt = self.query(":SYSTem:ERRor?").strip()
            code = txt.split(",", 1)[0].strip()
            try:
                if int(float(code)) == 0:
                    break
            except ValueError:
                break
            out.append(txt)
        return out

    def _gen_check(self, what: str) -> None:
        errs = self.gen_errors()
        if errs:
            raise ScopeError(t("err.gen_rejected", what=what,
                               error="; ".join(errs)))

    def gen_state(self, src: int = 1) -> dict:
        """What the generator is doing now, to put it back afterwards."""
        self.gen_errors()                         # start from a clean queue
        out = {}
        for key, cmd in (("func", "FUNCtion"), ("freq", "FREQuency"),
                         ("vpp", "VOLTage"), ("offset", "VOLTage:OFFSet"),
                         ("output", "OUTPut")):
            out[key] = self.query(f":SOURce{src}:{cmd}?").strip()
        self._gen_check(t("sweep.gen_read"))
        return out

    def gen_setup(self, src: int = 1, *, freq: float, vpp: float,
                  offset: float = 0.0) -> None:
        """A sine of ``vpp`` at ``freq`` on generator ``src``, output on."""
        self.write(f":SOURce{src}:FUNCtion SINusoid")
        self.write(f":SOURce{src}:FREQuency {freq:.6g}")
        self.write(f":SOURce{src}:VOLTage {vpp:.6g}")
        self.write(f":SOURce{src}:VOLTage:OFFSet {offset:.6g}")
        self.write(f":SOURce{src}:OUTPut ON")
        self.wait()
        self._gen_check(t("sweep.gen_setup"))

    def gen_amplitude(self, src: int, vpp: float) -> float:
        """Set the amplitude; returns what the instrument reports back."""
        self.write(f":SOURce{src}:VOLTage {vpp:.6g}")
        self.wait()
        self._gen_check(t("sweep.gen_level", vpp=f"{vpp:.4g}"))
        return self.query_float(f":SOURce{src}:VOLTage?")

    def gen_restore(self, src: int, state: dict) -> None:
        """Put back what gen_state saw (each setting that could be read)."""
        if state.get("func"):
            self.write(f":SOURce{src}:FUNCtion {state['func']}")
        for key, cmd in (("freq", "FREQuency"), ("vpp", "VOLTage"),
                         ("offset", "VOLTage:OFFSet")):
            if state.get(key):
                self.write(f":SOURce{src}:{cmd} {state[key]}")
        out = str(state.get("output", "")).upper()
        if out:
            on = out in ("1", "ON")
            self.write(f":SOURce{src}:OUTPut {'ON' if on else 'OFF'}")
        self.wait()
        self.gen_errors()

    # -- vertical autoscale ------------------------------------------------
    def vertical_autoscale(self, ch: int, fill: float = 0.80,
                           iterations: int = 8, settle: float = 0.35) -> dict:
        """Fill about ``fill`` of the screen, for the best use of the ADC.

        Works on the screen record: about half a second a round where the
        :MEASure items took half a minute, and an overrange shows as codes
        pinned at the ends, where the measurements just answer 9.9E37.
        An overrange zeroes the offset (a clipped trace has no meaningful
        middle) and opens the scale 2.5x.  Falls back on the measurements
        if the screen cannot be read.
        """
        tdiv = self.query_float(":TIMebase:MAIN:SCALe?")
        frame = tdiv * 10.0 if math.isfinite(tdiv) and tdiv > 0 else 0.1
        wait = max(settle, min(3.0, frame * 1.5 + 0.1))
        for _ in range(iterations):
            time.sleep(wait)
            cur_scale = self.query_float(f":CHANnel{ch}:SCALe?")
            cur_off = self.query_float(f":CHANnel{ch}:OFFSet?")
            try:
                _fs, v, over = self.screen(ch)
            except ScopeError:
                return self._autoscale_measure(ch, fill, iterations, settle)
            if not (math.isfinite(cur_scale) and cur_scale > 0):
                break
            if over:
                new_scale = _snap_up(cur_scale * 2.5, VOLT_DIVS)
                new_off = 0.0
            else:
                vmax, vmin = float(np.max(v)), float(np.min(v))
                new_scale = _snap_up(max(vmax - vmin, 1e-6) / (8.0 * fill),
                                     VOLT_DIVS)
                new_off = -(vmax + vmin) / 2.0
            step = new_scale / 50.0
            new_off = round(new_off / step) * step if step > 0 else new_off
            same_scale = abs(new_scale - cur_scale) < 1e-12
            same_off = abs(new_off - cur_off) <= abs(step)
            if not same_scale:
                self.write(f":CHANnel{ch}:SCALe {new_scale:g}")
            if not same_off:
                self.write(f":CHANnel{ch}:OFFSet {new_off:g}")
            if same_scale and same_off and not over:
                break
            if over and same_scale and same_off:
                break                      # at the coarsest scale already
        return self.channel_info(ch)

    def _autoscale_measure(self, ch: int, fill: float = 0.80,
                           iterations: int = 8, settle: float = 0.35) -> dict:
        """Fill about ``fill`` of the screen, for the best use of the ADC.

        A clipped signal measures no larger than the screen, so its Vpp
        cannot say how far to go: from 10 mV/div a 2.8 Vpp sine would only
        creep up one 1-2-5 step per round.  A signal that fills the screen
        is taken as an overrange instead, and the scale jumps by 2.5x.
        """
        for _ in range(iterations):
            time.sleep(settle)
            vpp = self.measure("VPP", ch)
            vtop = self.measure("VTOP", ch)
            vbase = self.measure("VBASe", ch)
            if not math.isfinite(vpp) or vpp <= 0:
                vmax, vmin = self.measure("VMAX", ch), self.measure("VMIN", ch)
                if not (math.isfinite(vmax) and math.isfinite(vmin)):
                    break
                vpp, vtop, vbase = vmax - vmin, vmax, vmin
            mid = ((vtop + vbase) / 2.0
                   if math.isfinite(vtop) and math.isfinite(vbase) else 0.0)
            need = vpp / (8.0 * fill)              # eight vertical divisions
            new_scale = _snap_up(need, VOLT_DIVS)
            cur_scale = self.query_float(f":CHANnel{ch}:SCALe?")
            cur_off = self.query_float(f":CHANnel{ch}:OFFSet?")
            if (math.isfinite(cur_scale) and cur_scale > 0
                    and vpp >= 0.95 * 8.0 * cur_scale):
                new_scale = max(new_scale, _snap_up(cur_scale * 2.5, VOLT_DIVS))
                mid = 0.0                        # a clipped mid means nothing
            new_off = -mid
            # round the offset to a step the sensitivity can express
            step = new_scale / 50.0
            new_off = round(new_off / step) * step if step > 0 else new_off
            done = (abs(new_scale - cur_scale) < 1e-12
                    and abs(new_off - cur_off) <= abs(step))
            if abs(new_scale - cur_scale) > 1e-12:
                self.write(f":CHANnel{ch}:SCALe {new_scale:g}")
            if abs(new_off - cur_off) > abs(step):
                self.write(f":CHANnel{ch}:OFFSet {new_off:g}")
            if done:
                break
        return self.channel_info(ch)

    # -- full automatic setup for a THD measurement ------------------------
    def auto_setup(
        self, ch: int = 1, *, f0: float | None = None, cycles: int = 200,
        max_harmonic: int = 20, oversample: float = 6.0,
        acq: str = "HRESolution", averages: int | None = None,
        coupling: str = "AC", bwlimit: str | None = "auto",
        max_mem: int = 10_000_000, autoscale: bool = True,
        extra: tuple[int, ...] = (),
    ) -> dict:
        """Set channel, time base and memory depth for a THD measurement.

        The goal: a record of at least ``cycles`` whole cycles, sampled at
        ``oversample`` times the frequency of harmonic ``max_harmonic``.
        ``extra`` channels (a frequency response's input) are switched on,
        coupled and band-limited the same way, and scaled on their own;
        the frequency comes from ``ch``.
        """
        for c in (ch, *extra):
            self.channel_display(c, True)
            self.configure_channel(c, coupling=coupling)
        self.configure_acquire(atype=acq, averages=averages, mem_depth="AUTO")
        self.run()
        time.sleep(0.4)

        if f0 is None or not math.isfinite(f0) or f0 <= 0:
            f0 = self.measure_frequency(ch)
        if not math.isfinite(f0) or f0 <= 0:
            raise ScopeError(t("err.no_frequency"))

        if bwlimit == "auto":
            fmax = f0 * max_harmonic
            bwlimit = ("20M" if fmax < 8e6
                       else ("250M" if fmax < 100e6 else "OFF"))
        if bwlimit:
            for c in (ch, *extra):
                self.configure_channel(c, bwlimit=bwlimit)

        # time base: ten divisions should hold `cycles` cycles
        want_T = cycles / f0
        tdiv = _snap_up(want_T / 10.0, TIME_DIVS)
        self.set_timebase(tdiv, 0.0)

        # memory depth: fs >= oversample * max_harmonic * f0
        want_fs = oversample * max_harmonic * f0
        want_pts = want_fs * tdiv * 10.0
        depth = _snap_up(want_pts, [d for d in MEM_DEPTHS if d <= max_mem])
        self.configure_acquire(atype=acq, mem_depth=depth)

        if autoscale:
            for c in (ch, *extra):
                self.vertical_autoscale(c)

        if averages and acq.upper().startswith("AVER"):
            self.average_settle(averages)
        else:
            # A capture taken after every change above.  RUN, a short
            # sleep and STOP is not one: at a deep memory the scope may not
            # have finished a new frame in that time, and the RAW read then
            # returns the previous one -- in a level sweep with the scale
            # held, the previous level's (seen on the real instrument).
            record = tdiv * 10.0
            if not self.acquire_single(timeout=max(10.0, record * 4 + 5.0),
                                       min_wait=record + 0.3):
                self.run()
                time.sleep(max(0.3, min(2.0, tdiv * 12)))
                self.stop()

        fs = self.sample_rate()
        depth_actual = self.mem_depth()
        info = {
            "f0_measured": f0,
            "timebase_s_div": self.query_float(":TIMebase:MAIN:SCALe?"),
            "mem_depth": depth_actual,
            "sample_rate": fs,
            "record_s": depth_actual / fs if fs else float("nan"),
            "cycles": (depth_actual / fs) * f0 if fs else float("nan"),
            "fs_per_fmax": fs / (f0 * max_harmonic) if f0 else float("nan"),
            "acq_type": self.query(":ACQuire:TYPE?"),
            "bwlimit": self.query(f":CHANnel{ch}:BWLimit?"),
        }
        info.update(self.channel_info(ch))
        return info

    # -- reading the waveform ----------------------------------------------
    def _wave_setup(self, ch: int, mode: str, fmt: str) -> None:
        self.write(f":WAVeform:SOURce CHANnel{ch}")
        self.write(f":WAVeform:MODE {mode}")
        self.write(f":WAVeform:FORMat {fmt}")

    def _wave_preamble(self) -> list[float]:
        pre = self.query(":WAVeform:PREamble?").split(",")
        if len(pre) < 10:
            raise ScopeError(t("err.preamble", value=pre))
        try:
            return [float(x) for x in pre[:10]]
        except ValueError as exc:
            raise ScopeError(t("err.preamble_nonnumeric",
                               value=pre[:10])) from exc

    def _recover_transfer(self, ch: int, mode: str, fmt: str,
                          ref: tuple[float, float, float, float]) -> None:
        """Put the link and the protocol back in order after a failure.

        If the socket is still up, a light resync is tried first by
        dropping leftover bytes; otherwise the link is rebuilt.  Then the
        scale factors are read again and compared with the earlier ones:
        if they differ the acquisition has changed underneath us, and the
        measurement is abandoned rather than splicing two captures.
        """
        healthy = False
        if getattr(self.io, "alive", True):
            try:
                self.io.drain(0.3)
                if self.io.query("*IDN?").strip():
                    healthy = True
            except ScopeError:
                healthy = False
        if not healthy:
            self.reconnect()
            self.io.set_timeout(max(self._timeout, 30.0))
            if mode.startswith("RAW"):
                self.stop()

        self._wave_setup(ch, mode, fmt)
        pre = self._wave_preamble()
        now = (pre[4], pre[7], pre[8], pre[9])     # xinc, yinc, yorig, yref

        def same(a: float, b: float) -> bool:
            if not (math.isfinite(a) and math.isfinite(b)):
                return False
            return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))

        if not all(same(a, b) for a, b in zip(ref, now)):
            raise ScopeError(t("err.settings_changed", before=ref,
                               after=now))

    def read_waveform(
        self, ch: int = 1, *, mode: str = "RAW", fmt: str = "WORD",
        max_points: int | None = None, chunk: int | None = None,
        progress=None, retries: int = 2, on_retry=None,
    ) -> tuple[float, np.ndarray, dict]:
        """Read a channel.

        mode: RAW (deep memory, the scope is stopped) | NORMal (screen,
              1000 points)
        fmt : WORD (16 bit, required for HRES) | BYTE (8 bit, faster)

        retries: per-block retries after a drop or a timeout.  In RAW mode
                 the scope is stopped, so its memory does not change and
                 the transfer resumes at the block that failed.
        on_retry(attempt, limit, got, total, message) reports each recovery.

        Returns ``(fs, volts, metadata)``.
        """
        fmt = fmt.upper()
        mode = mode.upper()
        if fmt not in ("WORD", "BYTE"):
            raise ValueError(t("err.fmt_invalid"))
        if mode.startswith("RAW"):
            self.stop()

        self._wave_setup(ch, mode, fmt)

        (_fmt, _typ, pts, _cnt, xinc, xorig, _xref, yinc, yorig, yref) = \
            self._wave_preamble()
        if mode.startswith("RAW"):
            depth = self.mem_depth()
            if math.isfinite(depth) and depth > 0:
                pts = depth
        npts = int(pts)
        if max_points:
            npts = min(npts, int(max_points))
        if npts <= 0:
            raise ScopeError(t("err.no_points"))

        itemsize = 2 if fmt == "WORD" else 1
        if chunk is None:
            chunk = 125_000 if fmt == "WORD" else 250_000
        dtype = "u2" if fmt == "WORD" else "u1"

        # give deep-memory reads a longer timeout
        old_timeout = self._timeout
        self.io.set_timeout(max(old_timeout, 30.0))
        raw = np.empty(npts, dtype=np.uint16 if fmt == "WORD" else np.uint8)
        got = 0
        t0 = time.time()
        recovered = 0
        ref = (xinc, yinc, yorig, yref)
        try:
            attempt = 0
            while got < npts:
                start = got + 1
                stop = min(got + chunk, npts)
                try:
                    self.write(f":WAVeform:STARt {start}")
                    self.write(f":WAVeform:STOP {stop}")
                    block = self.io.query_block(":WAVeform:DATA?", dtype)
                    if block.size == 0:
                        raise ScopeLinkError(t("err.empty_block"))
                except ScopeLinkError as exc:
                    attempt += 1
                    if attempt > max(0, retries):
                        raise ScopeLinkError(t(
                            "err.transfer_gave_up", error=exc,
                            got=f"{got:,}", total=f"{npts:,}",
                            retries=max(0, retries))) from exc
                    if on_retry:
                        on_retry(attempt, max(0, retries), got, npts, str(exc))
                    self._recover_transfer(ch, mode, fmt, ref)
                    recovered += 1
                    continue
                attempt = 0
                take = min(block.size, npts - got)
                raw[got:got + take] = block[:take]
                got += take
                if progress and npts > chunk:
                    progress(got, npts)
        finally:
            self.io.set_timeout(old_timeout)

        volts = (raw.astype(np.float64) - yorig - yref) * yinc
        fs = 1.0 / xinc if xinc else float("nan")
        meta = {
            "idn": self.idn,
            "model": self.model,
            "channel": ch,
            "mode": mode,
            "format": fmt,
            "points": int(got),
            "sample_rate": fs,
            "x_increment": xinc,
            "x_origin": xorig,
            "y_increment": yinc,
            "y_origin": yorig,
            "y_reference": yref,
            "read_seconds": time.time() - t0,
            "transfer_recoveries": recovered,
            "reconnects": self.reconnects,
            "code_min": int(raw.min()),
            "code_max": int(raw.max()),
            "code_fullscale": (1 << (8 * itemsize)) - 1,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        # The data is in hand: no informational query from here on should
        # be allowed to throw the measurement away.
        try:
            meta.update({f"ch_{k}": v
                         for k, v in self.channel_info(ch).items()})
            meta["acq_type"] = self.query(":ACQuire:TYPE?")
            meta["acq_averages"] = self.query_float(":ACQuire:AVERages?")
            meta["timebase_s_div"] = self.query_float(":TIMebase:MAIN:SCALe?")
        except ScopeError as exc:
            meta["meta_warning"] = t("warn.meta_unreadable", error=exc)
        return fs, volts, meta
