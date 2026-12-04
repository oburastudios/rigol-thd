"""A fake MSO5000 SCPI server, for end-to-end tests without hardware.

It speaks the part of the real instrument's raw-socket (5555) protocol a
measurement needs: *IDN?, :WAVeform:PREamble?, block-framed
:WAVeform:DATA?, :MEASure:ITEM? and so on.  It can also **inject faults**:
drop the link in the middle of a transfer, stall it, or send a short
block.

Usage::

    srv = MockScope(points=200_000, f0=1000.0, thd_h3_dbc=-55.0)
    srv.start()                       # srv.port
    ...                               # MSO5000(f"127.0.0.1:{srv.port}")
    srv.stop()
"""
from __future__ import annotations

import math
import socket
import struct
import threading
import time

import numpy as np


class MockScope:
    def __init__(self, host: str = "127.0.0.1", port: int = 0, *,
                 points: int = 100_000, srate: float = 1e6,
                 f0: float = 1000.0, ampl: float = 1.0,
                 thd_h3_dbc: float = -55.0, vdiv: float = 0.35,
                 noise: float = 2e-5, idn: str | None = None,
                 h2_abs: float = 0.0, track_scale: bool = False,
                 reject_source: bool = False,
                 capture_on_single: bool = False):
        self.host, self.port = host, port
        self.points, self.srate = int(points), float(srate)
        self.f0, self.ampl, self.vdiv = f0, ampl, vdiv
        self.thd_h3_dbc, self.noise = thd_h3_dbc, noise
        # H2 of a fixed amplitude [V peak], whatever the level: what
        # crosstalk inside the instrument looks like to a level sweep.
        self.h2_abs = h2_abs
        # Honour :CHANnel:SCALe writes (off by default: the older tests
        # were written against a fixed 0.35 V/div).
        self.track_scale = track_scale
        # Answer :SOURce commands with an error, like an instrument
        # without the generator option.
        self.reject_source = reject_source
        # Like a deep-memory capture that a short RUN/STOP does not
        # renew: the record only follows the generator after :SINGle,
        # and the trigger status says WAIT once before STOP.
        self.capture_on_single = capture_on_single
        self._armed = 0
        self._captured = ampl            # the amplitude in the record
        self.errors: list[str] = []
        self.gen = {"func": "SIN", "freq": f0, "vpp": 2 * ampl,
                    "offset": 0.0, "output": 0}
        self.idn = idn or "RIGOL TECHNOLOGIES,MSO5104,MOCK00000001,00.01.03.00.03"

        # --- fault injection ----------------------------------------
        self.fail_on_data_request: int | None = None   # which DATA? request
        self.fail_after_bytes: int = 0                 # bytes into the block
        self.fail_remaining: int = 0                   # how many faults left
        self.fail_mode: str = "close"   # close | reset | truncate | stall
        self.stall_seconds: float = 30.0

        # --- counters -------------------------------------------------
        self.connections = 0
        self.data_requests = 0
        self.commands: list[str] = []   # the SCPI commands received
        self.total_data_requests = 0
        self.fail_cumulative = False
        self.faults_injected = 0

        self._state = {
            "wav_source": "CHANnel1", "wav_mode": "RAW", "wav_format": "WORD",
            "wav_start": 1, "wav_stop": 0, "mdepth": self.points,
            "acq_type": "HRES", "averages": 1, "tdiv": 0.1,
        }
        self._srv: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._codes = None

    # -- dalga formu ---------------------------------------------------
    @property
    def yinc(self) -> float:
        return (8.0 * self.vdiv) / 65536.0

    YREF = 32768.0

    def codes(self) -> np.ndarray:
        if self._codes is None:
            n = self.points
            t = np.arange(n) / self.srate
            amp = self._captured if self.capture_on_single else self.ampl
            a3 = amp * 10 ** (self.thd_h3_dbc / 20.0)
            v = amp * np.sin(2 * np.pi * self.f0 * t)
            v += a3 * np.sin(2 * np.pi * 3 * self.f0 * t + 0.4)
            if self.h2_abs:
                v += self.h2_abs * np.sin(2 * np.pi * 2 * self.f0 * t + 1.0)
            if self.noise:
                v += np.random.default_rng(7).normal(0, self.noise, n)
            c = np.round(v / self.yinc) + self.YREF
            self._codes = np.clip(c, 0, 65535).astype(np.uint16)
        return self._codes

    def expected_thd_pct(self) -> float:
        return 100.0 * 10 ** (self.thd_h3_dbc / 20.0)

    # -- server ---------------------------------------------------------
    def start(self) -> int:
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind((self.host, self.port))
        self._srv.listen(4)
        self._srv.settimeout(0.3)
        self.port = self._srv.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        return self.port

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
        if self._srv:
            try:
                self._srv.close()
            except OSError:
                pass

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()

    def inject(self, *, on_data_request: int = 1, after_bytes: int = 4096,
               times: int = 1, mode: str = "close",
               cumulative: bool = False) -> None:
        """Make the next reads fail."""
        with self._lock:
            self.fail_on_data_request = on_data_request
            self.fail_after_bytes = after_bytes
            self.fail_remaining = times
            self.fail_mode = mode
            self.fail_cumulative = cumulative

    def set_depth(self, points: int) -> None:
        """Set the memory depth directly (to arrange a test)."""
        with self._lock:
            self._state["mdepth"] = int(points)
            self.points = int(points)
            self._codes = None

    def clear_faults(self) -> None:
        with self._lock:
            self.fail_remaining = 0
            self.fail_on_data_request = None

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with self._lock:
                self.connections += 1
                self.data_requests = 0        # reset on every connection
            threading.Thread(target=self._handle, args=(conn,),
                             daemon=True).start()

    # -- istemci oturumu -------------------------------------------------
    def _handle(self, conn: socket.socket) -> None:
        conn.settimeout(5.0)
        buf = bytearray()
        try:
            while not self._stop.is_set():
                try:
                    chunk = conn.recv(65536)
                except socket.timeout:
                    continue
                except OSError:
                    return
                if not chunk:
                    return
                buf += chunk
                while b"\n" in buf:
                    i = buf.index(b"\n")
                    line = bytes(buf[:i]).decode("ascii", "replace").strip()
                    del buf[: i + 1]
                    if not line:
                        continue
                    if not self._dispatch(conn, line):
                        return
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _abort(self, conn: socket.socket) -> None:
        """Baglantiyi RST ile kopar (kablo cekilmis gibi)."""
        try:
            conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER,
                            struct.pack("ii", 1, 0))
            conn.close()
        except OSError:
            pass

    def _dispatch(self, conn: socket.socket, line: str) -> bool:
        """Handle one command.  Returning False closes the link."""
        s = self._state
        up = line.upper()
        with self._lock:
            self.commands.append(line)
            if len(self.commands) > 5000:
                del self.commands[:2500]

        def reply(txt: str) -> bool:
            try:
                conn.sendall(txt.encode("ascii") + b"\n")
            except OSError:
                return False
            return True

        if up.startswith("*IDN?"):
            return reply(self.idn)
        if up.startswith("*OPC?"):
            return reply("1")
        if up.startswith("*CLS") or up.startswith(":CLE"):
            return True
        if up.startswith(("*RST",)):
            return True
        if up.startswith(":SING"):
            if self.capture_on_single:
                self._captured = self.ampl
                self._codes = None
                self._armed = 1
            return True
        if up.startswith((":RUN", ":STOP")):
            return True
        if up.startswith(":TRIG:STAT") or up.startswith(":TRIGGER:STATUS"):
            if self._armed:
                self._armed -= 1
                return reply("WAIT")
            return reply("STOP")

        # --- configuration writes --------------------------------------
        if up.startswith(":WAV"):
            # CAREFUL: ":WAVEFORM" contains the substring "FORM", so the
            # leading mnemonic is dropped and only the sub-command is
            # matched.
            head = up.split(None, 1)[0]            # ":WAVEFORM:STOP"
            sub = head.split(":")[2] if head.count(":") >= 2 else ""
            arg = line.split(None, 1)[1].strip() if " " in line else ""
            query = "?" in head
            if sub.startswith("SOUR") and not query:
                s["wav_source"] = arg; return True
            if sub.startswith("MODE") and not query:
                s["wav_mode"] = arg; return True
            if sub.startswith("FORM") and not query:
                s["wav_format"] = arg.upper(); return True
            if sub.startswith("STAR") and not query:
                s["wav_start"] = int(float(arg)); return True
            if sub.startswith("STOP") and not query:
                s["wav_stop"] = int(float(arg)); return True
            if "PRE" in up and s["wav_mode"].upper().startswith("NORM"):
                # the screen: 1000 BYTE points, 25 codes a division
                return reply(f"0,0,1000,1,{1.0/self.srate:.10e},"
                             f"0.000000e+00,0,{self.vdiv/25.0:.10e},0,128")
            if "PRE" in up:
                fmt = 0 if s["wav_format"] == "BYTE" else 1
                return reply(
                    f"{fmt},1,{self.points},1,"
                    f"{1.0/self.srate:.10e},0.000000e+00,0,"
                    f"{self.yinc:.10e},0.000000e+00,{int(self.YREF)}")
            if "DATA" in up:
                return self._send_data(conn)
            if "XINC" in up:
                return reply(f"{1.0/self.srate:.10e}")
            return True

        if up.startswith(":ACQ"):
            if "SRAT" in up:
                return reply(f"{self.srate:.6e}")
            if "MDEP" in up:
                if "?" in up:
                    return reply(str(int(s["mdepth"])))
                val = line.split()[-1]
                if val.upper() != "AUTO":
                    s["mdepth"] = int(float(val))
                    self.points = s["mdepth"]
                    self._codes = None
                return True
            if "TYPE" in up:
                if "?" in up:
                    return reply(s["acq_type"])
                s["acq_type"] = line.split()[-1][:4].upper(); return True
            if "AVER" in up:
                if "?" in up:
                    return reply(str(s["averages"]))
                s["averages"] = int(float(line.split()[-1])); return True
            return True

        if up.startswith(":TIM"):
            if "?" in up:
                return reply(f"{s['tdiv']:.6e}")
            try:
                if "SCAL" in up:
                    s["tdiv"] = float(line.split()[-1])
            except ValueError:
                pass
            return True

        if up.startswith(":SYST:ERR") or up.startswith(":SYSTEM:ERROR"):
            return reply(self.errors.pop(0) if self.errors
                         else '0,"No error"')

        if up.startswith(":SOUR"):
            return self._source(line, up, reply)

        if up.startswith(":CHAN"):
            if "?" not in up:
                if self.track_scale and "SCAL" in up:
                    try:
                        self.vdiv = float(line.split()[-1])
                        self._codes = None
                    except ValueError:
                        pass
                return True
            if "SCAL" in up:
                return reply(f"{self.vdiv:.6e}")
            if "OFFS" in up:
                return reply("0.000000e+00")
            if "COUP" in up:
                return reply("AC")
            if "BWL" in up:
                return reply("20M")
            if "PROB" in up:
                return reply("1.000000e+00")
            if "IMP" in up:
                return reply("OMEG")
            if "UNIT" in up:
                return reply("VOLT")
            if "DISP" in up:
                return reply("1")
            return reply("0")

        if up.startswith(":MEAS"):
            if "FREQ" in up:
                return reply(f"{self.f0:.6e}")
            # like the real thing, the measurements see only the screen
            # (when the scale is tracked): a clipped sine measures 8 div
            top = (min(self.ampl, 4.0 * self.vdiv) if self.track_scale
                   else self.ampl)
            if "VPP" in up:
                return reply(f"{2*top:.6e}")
            if "VTOP" in up or "VMAX" in up:
                return reply(f"{top:.6e}")
            if "VBAS" in up or "VMIN" in up:
                return reply(f"{-top:.6e}")
            return reply("9.9E37")

        if "?" in up:
            return reply("0")
        return True

    def _source(self, line: str, up: str, reply) -> bool:
        """The built-in generator: :SOURce<n>:FUNC/FREQ/VOLT/OUTP."""
        if self.reject_source:
            self.errors.append('-113,"Undefined header"')
            return reply("0") if "?" in up else True
        head = up.split(None, 1)[0]
        parts = head.rstrip("?").split(":")
        sub = ":".join(parts[2:])                 # e.g. VOLTAGE:OFFSET
        g = self.gen
        key = ("offset" if "OFFS" in sub else
               "vpp" if sub.startswith("VOLT") else
               "freq" if sub.startswith("FREQ") else
               "func" if sub.startswith("FUNC") else
               "output" if sub.startswith("OUTP") else None)
        if key is None:
            return reply("0") if "?" in up else True
        if "?" in head:
            val = g[key]
            if key == "func":
                return reply(str(val))
            if key == "output":
                return reply("1" if val else "0")
            return reply(f"{float(val):.6e}")
        arg = line.split(None, 1)[1].strip() if " " in line else ""
        if key == "func":
            g["func"] = arg.upper()[:3]
        elif key == "output":
            g["output"] = 1 if arg.upper() in ("ON", "1") else 0
        else:
            try:
                g[key] = float(arg)
            except ValueError:
                self.errors.append('-104,"Data type error"')
                return True
        # what the channel sees follows the generator
        self.f0, self.ampl = float(g["freq"]), float(g["vpp"]) / 2.0
        if not self.capture_on_single:
            self._codes = None
        return True

    # -- data block + faults -------------------------------------------
    def screen_codes(self) -> np.ndarray:
        """What :WAV:MODE NORM, BYTE returns: off the screen pins 0/255.
        The screen of a running scope is live, whatever the deep record."""
        amp = self.ampl
        t = np.arange(1000) / self.srate
        v = amp * np.sin(2 * np.pi * self.f0 * t)
        c = np.round(v / (self.vdiv / 25.0)) + 128
        return np.clip(c, 0, 255).astype(np.uint8)

    def _send_data(self, conn: socket.socket) -> bool:
        s = self._state
        if s["wav_mode"].upper().startswith("NORM"):
            payload = self.screen_codes().tobytes()
            conn.sendall(f"#9{len(payload):09d}".encode("ascii")
                         + payload + b"\n")
            return True
        a = max(1, int(s["wav_start"]))
        b = int(s["wav_stop"]) or self.points
        b = min(b, self.points)
        if b < a:
            return True
        codes = self.codes()[a - 1:b]
        if s["wav_format"] == "BYTE":
            payload = (codes >> 8).astype(np.uint8).tobytes()
        else:
            payload = codes.astype("<u2").tobytes()

        with self._lock:
            self.data_requests += 1
            self.total_data_requests += 1
            n_req = (self.total_data_requests if self.fail_cumulative
                     else self.data_requests)
            fault = (self.fail_remaining > 0
                     and self.fail_on_data_request is not None
                     and n_req >= self.fail_on_data_request)
            mode, after = self.fail_mode, self.fail_after_bytes
            if fault:
                self.fail_remaining -= 1
                self.faults_injected += 1

        header = f"#9{len(payload):09d}".encode("ascii")
        if fault and mode == "stall":
            time.sleep(self.stall_seconds)
            return False
        if fault and mode == "short":
            # Less data than the header promised, but the link STAYS UP:
            # the client waits for the rest -> timeout plus a stream slip.
            try:
                conn.sendall(header + payload[: max(0, after)])
            except OSError:
                return False
            return True
        if fault and mode == "noise":
            # A correct block plus junk bytes: the next answer slips.
            try:
                conn.sendall(header + payload + b"\n" + b"\x00\xff" * 64)
            except OSError:
                return False
            return True
        if fault and mode == "truncate":
            # send less than the header promised, then close cleanly
            try:
                conn.sendall(header + payload[: max(0, after)])
            except OSError:
                pass
            return False
        try:
            conn.sendall(header)
            sent = 0
            step = 65536
            while sent < len(payload):
                piece = payload[sent:sent + step]
                if fault and sent + len(piece) > after:
                    conn.sendall(piece[: max(0, after - sent)])
                    if mode == "reset":
                        self._abort(conn)
                    else:
                        conn.close()
                    return False
                conn.sendall(piece)
                sent += len(piece)
            conn.sendall(b"\n")
        except OSError:
            return False
        return True
