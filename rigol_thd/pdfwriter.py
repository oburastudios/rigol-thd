"""A very small PDF writer -- enough for a measurement report, nothing more.

Why not a library: the program is meant to run on a bare Raspberry Pi where
``pip install`` is often blocked (PEP 668) and every extra package is one
more thing to break after an image update.  Everything here is standard
library plus the font file already present on the machine.

What it supports
  * A4/Letter pages, text, lines, rectangles, polylines, clipping
  * the base-14 Courier family, which needs no font file at all
  * embedding a TrueType font as CIDFontType2/Identity-H, so Turkish --
    and any other language someone adds a locale for -- renders correctly
  * FlateDecode on every stream, including the embedded font
  * a ToUnicode CMap, so text in the PDF can still be selected and searched

What it does not support: images, transparency, annotations, encryption.
The report draws its charts as vector graphics, so none of that is needed.
"""
from __future__ import annotations

import os
import struct
import zlib

from .platformsupport import FONT_PAIRS, font_dirs

#: Page sizes in PostScript points (1/72 inch).
A4 = (595.276, 841.890)
LETTER = (612.0, 792.0)

#: Characters CP1252 cannot represent, mapped to something it can.  Only
#: used when no TrueType font is available at all.
_ASCII_FOLD = {
    "ğ": "g", "Ğ": "G", "ş": "s", "Ş": "S", "ı": "i", "İ": "I",
    "ç": "c", "Ç": "C", "ö": "o", "Ö": "O", "ü": "u", "Ü": "U",
    "â": "a", "î": "i", "û": "u", "—": "-", "–": "-", "’": "'",
    "“": '"', "”": '"', "…": "...", "·": "-", "→": "->", "≤": "<=",
    "≥": ">=", "±": "+/-", "µ": "u", "Ω": "ohm",
}


def fold_ascii(s: str) -> str:
    out = []
    for ch in s:
        if ch in _ASCII_FOLD:
            out.append(_ASCII_FOLD[ch])
        elif ord(ch) < 128:
            out.append(ch)
        else:
            out.append("?")
    return "".join(out)


# --------------------------------------------------------------------------
# TrueType parsing -- only the tables a PDF needs
# --------------------------------------------------------------------------
class TrueTypeFont:
    """Just enough of a TTF to embed it and measure a string."""

    def __init__(self, path: str):
        with open(path, "rb") as fh:
            self.data = fh.read()
        self.path = path
        self.name = os.path.splitext(os.path.basename(path))[0]
        self.tables = self._table_dir()
        for need in ("head", "hhea", "hmtx", "maxp", "cmap"):
            if need not in self.tables:
                raise ValueError(f"{self.name}: missing '{need}' table")
        self._head()
        self._metrics()
        self.cmap = self._cmap()
        if not self.cmap:
            raise ValueError(f"{self.name}: no usable Unicode cmap")

    # -- tables ----------------------------------------------------------
    def _table_dir(self) -> dict:
        tag = self.data[:4]
        if tag == b"ttcf":                       # font collection
            off = struct.unpack(">I", self.data[12:16])[0]
        elif tag in (b"\x00\x01\x00\x00", b"true", b"OTTO"):
            off = 0
        else:
            raise ValueError("not a TrueType font")
        if tag == b"OTTO":
            raise ValueError("CFF/OpenType fonts are not supported")
        n = struct.unpack(">H", self.data[off + 4:off + 6])[0]
        out = {}
        for i in range(n):
            p = off + 12 + 16 * i
            name, _, toff, tlen = struct.unpack(">4sIII",
                                                self.data[p:p + 16])
            out[name.decode("latin-1").strip()] = (toff, tlen)
        return out

    def _slice(self, name: str) -> bytes:
        off, ln = self.tables[name]
        return self.data[off:off + ln]

    def _head(self) -> None:
        h = self._slice("head")
        self.units_per_em = struct.unpack(">H", h[18:20])[0] or 1000
        self.bbox = [struct.unpack(">h", h[36 + 2 * i:38 + 2 * i])[0]
                     for i in range(4)]
        self.index_to_loc = struct.unpack(">h", h[50:52])[0]

    def _metrics(self) -> None:
        hhea = self._slice("hhea")
        self.ascent = struct.unpack(">h", hhea[4:6])[0]
        self.descent = struct.unpack(">h", hhea[6:8])[0]
        n_hm = struct.unpack(">H", hhea[34:36])[0]
        self.num_glyphs = struct.unpack(">H", self._slice("maxp")[4:6])[0]
        hmtx = self._slice("hmtx")
        widths = []
        for i in range(min(n_hm, len(hmtx) // 4)):
            widths.append(struct.unpack(">H", hmtx[4 * i:4 * i + 2])[0])
        if not widths:
            widths = [self.units_per_em // 2]
        self._widths = widths
        self.cap_height = self.ascent
        self.italic_angle = 0.0
        self.weight = 400
        if "OS/2" in self.tables:
            os2 = self._slice("OS/2")
            if len(os2) >= 6:
                self.weight = struct.unpack(">H", os2[4:6])[0]
            ver = struct.unpack(">H", os2[0:2])[0]
            if ver >= 2 and len(os2) >= 90:
                self.cap_height = struct.unpack(">h", os2[88:90])[0] \
                    or self.ascent
        if "post" in self.tables:
            post = self._slice("post")
            if len(post) >= 8:
                raw = struct.unpack(">i", post[4:8])[0]
                self.italic_angle = raw / 65536.0

    def _cmap(self) -> dict:
        c = self._slice("cmap")
        n = struct.unpack(">H", c[2:4])[0]
        best = None
        for i in range(n):
            pid, eid, off = struct.unpack(">HHI", c[4 + 8 * i:12 + 8 * i])
            rank = {(3, 10): 0, (3, 1): 1, (0, 4): 2, (0, 3): 3,
                    (0, 6): 2, (3, 0): 4, (1, 0): 5}.get((pid, eid))
            if rank is None:
                continue
            if best is None or rank < best[0]:
                best = (rank, off)
        if best is None:
            return {}
        sub = c[best[1]:]
        fmt = struct.unpack(">H", sub[0:2])[0]
        if fmt == 4:
            return self._cmap4(sub)
        if fmt == 12:
            return self._cmap12(sub)
        if fmt == 6:
            first, cnt = struct.unpack(">HH", sub[6:10])
            return {first + i: struct.unpack(
                ">H", sub[10 + 2 * i:12 + 2 * i])[0] for i in range(cnt)}
        if fmt == 0:
            return {i: sub[6 + i] for i in range(256)}
        return {}

    @staticmethod
    def _cmap4(sub: bytes) -> dict:
        seg2 = struct.unpack(">H", sub[6:8])[0]
        seg = seg2 // 2
        def arr(base):
            return [struct.unpack(">H", sub[base + 2 * i:base + 2 * i + 2])[0]
                    for i in range(seg)]
        end = arr(14)
        start = arr(16 + seg2)
        delta = arr(16 + 2 * seg2)
        ro_base = 16 + 3 * seg2
        ro = arr(ro_base)
        out = {}
        for i in range(seg):
            if start[i] > end[i] or start[i] == 0xFFFF:
                continue
            for ch in range(start[i], min(end[i], 0xFFFE) + 1):
                if ro[i] == 0:
                    g = (ch + delta[i]) & 0xFFFF
                else:
                    p = ro_base + 2 * i + ro[i] + 2 * (ch - start[i])
                    if p + 2 > len(sub):
                        continue
                    g = struct.unpack(">H", sub[p:p + 2])[0]
                    if g:
                        g = (g + delta[i]) & 0xFFFF
                if g:
                    out[ch] = g
        return out

    @staticmethod
    def _cmap12(sub: bytes) -> dict:
        ngroups = struct.unpack(">I", sub[12:16])[0]
        out = {}
        for i in range(ngroups):
            p = 16 + 12 * i
            s, e, g = struct.unpack(">III", sub[p:p + 12])
            if e - s > 0x10FFFF:
                continue
            for k, ch in enumerate(range(s, min(e, 0x10FFFF) + 1)):
                out[ch] = g + k
        return out

    # -- use -------------------------------------------------------------
    def gid(self, ch: str) -> int:
        return self.cmap.get(ord(ch), 0)

    def glyph_width(self, gid: int) -> int:
        """Advance width in 1/1000 em."""
        if gid < len(self._widths):
            raw = self._widths[gid]
        else:
            raw = self._widths[-1]
        return int(round(raw * 1000.0 / self.units_per_em))

    def text_width(self, s: str, size: float) -> float:
        total = sum(self.glyph_width(self.gid(ch)) for ch in s)
        return total * size / 1000.0

    def scaled(self, value: int) -> int:
        return int(round(value * 1000.0 / self.units_per_em))

    # -- subsetting ------------------------------------------------------
    def _loca(self) -> list[int]:
        raw = self._slice("loca")
        n = self.num_glyphs + 1
        if self.index_to_loc == 0:
            vals = struct.unpack(f">{min(n, len(raw) // 2)}H",
                                 raw[:2 * min(n, len(raw) // 2)])
            return [v * 2 for v in vals]
        cnt = min(n, len(raw) // 4)
        return list(struct.unpack(f">{cnt}I", raw[:4 * cnt]))

    def _components(self, gid: int, loca: list[int], glyf: bytes) -> set:
        """Glyphs a composite glyph is built from (recursively)."""
        out: set = set()
        if gid + 1 >= len(loca) or loca[gid] >= loca[gid + 1]:
            return out
        d = glyf[loca[gid]:loca[gid + 1]]
        if len(d) < 10 or struct.unpack(">h", d[0:2])[0] >= 0:
            return out                      # simple glyph
        p = 10
        while p + 4 <= len(d):
            flags, idx = struct.unpack(">HH", d[p:p + 4])
            out.add(idx)
            p += 4
            p += 4 if flags & 1 else 2      # ARG_1_AND_2_ARE_WORDS
            if flags & 8:
                p += 2                      # WE_HAVE_A_SCALE
            elif flags & 0x40:
                p += 4                      # X_AND_Y_SCALE
            elif flags & 0x80:
                p += 8                      # TWO_BY_TWO
            if not flags & 0x20:            # MORE_COMPONENTS
                break
        return out

    def subset(self, gids) -> bytes:
        """A TrueType file holding only the glyphs in ``gids``.

        Glyph ids are preserved, so the PDF can keep ``/CIDToGIDMap
        /Identity`` and nothing downstream has to be remapped.  Unused
        glyphs become empty outlines, which is what makes the file small:
        the whole of DejaVu Sans is about 700 kB, a report's worth of
        glyphs about 20 kB.
        """
        if "glyf" not in self.tables or "loca" not in self.tables:
            return self.data                # CFF or stripped: embed as is
        loca = self._loca()
        glyf = self._slice("glyf")
        if len(loca) < self.num_glyphs + 1:
            return self.data
        keep = {0} | {g for g in gids if 0 <= g < self.num_glyphs}
        pending = set(keep)
        while pending:                      # composites pull in their parts
            gid = pending.pop()
            for comp in self._components(gid, loca, glyf):
                if comp not in keep and comp < self.num_glyphs:
                    keep.add(comp)
                    pending.add(comp)

        new_glyf = bytearray()
        new_loca = []
        for gid in range(self.num_glyphs):
            new_loca.append(len(new_glyf))
            if gid in keep and gid + 1 < len(loca):
                piece = glyf[loca[gid]:loca[gid + 1]]
                new_glyf += piece
                if len(new_glyf) % 4:       # glyphs stay long-aligned
                    new_glyf += b"\0" * (4 - len(new_glyf) % 4)
        new_loca.append(len(new_glyf))

        long_loca = new_loca[-1] > 0x1FFFF
        if long_loca:
            loca_bytes = struct.pack(f">{len(new_loca)}I", *new_loca)
        else:
            loca_bytes = struct.pack(f">{len(new_loca)}H",
                                     *[v // 2 for v in new_loca])

        head = bytearray(self._slice("head"))
        struct.pack_into(">I", head, 8, 0)          # checkSumAdjustment
        struct.pack_into(">h", head, 50, 1 if long_loca else 0)

        out_tables = {
            "head": bytes(head),
            "hhea": self._slice("hhea"),
            "maxp": self._slice("maxp"),
            "hmtx": self._slice("hmtx"),
            "loca": loca_bytes,
            "glyf": bytes(new_glyf),
        }
        if "OS/2" in self.tables:
            out_tables["OS/2"] = self._slice("OS/2")
        # post 2.0 carries a name for every glyph (60 kB in DejaVu) and the
        # PDF never looks at them, so a version 3.0 stub goes in instead.
        out_tables["post"] = struct.pack(
            ">IIhhIIIIII", 0x00030000, 0, 0, 0, 0, 0, 0, 0, 0, 0)
        # Hinting (cvt/fpgm/prep), kerning and layout tables are dropped:
        # the report is laid out here, and print resolution does not need
        # hinting.  That is most of what is left after the glyph pruning.
        return _build_ttf(out_tables)


def _build_ttf(tables: dict) -> bytes:
    """Assemble a TrueType file from a table name -> bytes mapping."""
    names = sorted(tables)
    n = len(names)
    search = 1
    entry = 0
    while search * 2 <= n:
        search *= 2
        entry += 1
    out = bytearray(struct.pack(">IHHHH", 0x00010000, n, search * 16,
                                entry, (n - search) * 16))
    offset = 12 + 16 * n
    records = bytearray()
    body = bytearray()
    for name in names:
        data = tables[name]
        pad = (-len(data)) % 4
        records += struct.pack(">4sIII", name.encode("latin-1").ljust(4),
                               _checksum(data), offset + len(body), len(data))
        body += data + b"\0" * pad
    return bytes(out + records + body)


def _checksum(data: bytes) -> int:
    data = data + b"\0" * ((-len(data)) % 4)
    total = 0
    for i in range(0, len(data), 4):
        total = (total + struct.unpack(">I", data[i:i + 4])[0]) & 0xFFFFFFFF
    return total


#: Candidate file names and the directories to look in come from
#: platformsupport, because they differ per operating system.
_FONT_PAIRS = FONT_PAIRS


def _font_names(bold: bool) -> list[str]:
    """The file names to try, in order, for the regular or the bold face."""
    return [pair[1 if bold else 0] for pair in _FONT_PAIRS]


def _matplotlib_fonts() -> list[str]:
    """matplotlib ships DejaVu; if it is installed we already have a font."""
    try:
        import matplotlib
    except Exception:
        return []
    d = os.path.join(os.path.dirname(matplotlib.__file__),
                     "mpl-data", "fonts", "ttf")
    return [d] if os.path.isdir(d) else []


def find_font(bold: bool = False) -> str | None:
    """Locate a Unicode TrueType font, or None if the system has none."""
    names = _font_names(bool(bold))
    env = os.environ.get("RIGOL_THD_FONT" + ("_BOLD" if bold else ""))
    if env and os.path.isfile(env):
        return env
    for d in font_dirs() + _matplotlib_fonts():
        for n in names:
            p = os.path.join(d, n)
            if os.path.isfile(p):
                return p
    return None


# --------------------------------------------------------------------------
# PDF document
# --------------------------------------------------------------------------
def _esc(s: str) -> bytes:
    out = bytearray()
    for ch in s:
        b = ch.encode("cp1252", "replace")
        if b in (b"(", b")", b"\\"):
            out += b"\\" + b
        else:
            out += b
    return bytes(out)


class PdfDocument:
    """Builds a PDF in memory and writes it out in one go."""

    def __init__(self, page_size=A4, margin: float = 42.0,
                 unicode_font: str | None = None,
                 unicode_font_bold: str | None = None,
                 compress: bool = True):
        self.w, self.h = page_size
        self.margin = margin
        self.compress = compress
        self.pages: list[bytearray] = []
        self._cur: bytearray | None = None
        self.fonts: dict[str, dict] = {}
        self._used: dict[str, set[int]] = {}

        self.ttf: TrueTypeFont | None = None
        self.ttf_bold: TrueTypeFont | None = None
        try:
            if unicode_font:
                self.ttf = TrueTypeFont(unicode_font)
            if unicode_font_bold:
                self.ttf_bold = TrueTypeFont(unicode_font_bold)
        except (OSError, ValueError, struct.error):
            self.ttf = self.ttf_bold = None
        if self.ttf and not self.ttf_bold:
            self.ttf_bold = self.ttf

    # -- properties ------------------------------------------------------
    @property
    def unicode_ok(self) -> bool:
        return self.ttf is not None

    @property
    def body_width(self) -> float:
        return self.w - 2 * self.margin

    # -- pages -----------------------------------------------------------
    def add_page(self) -> None:
        self._cur = bytearray()
        self.pages.append(self._cur)

    def _emit(self, s: str) -> None:
        if self._cur is None:
            self.add_page()
        self._cur.extend(s.encode("latin-1"))
        self._cur.extend(b"\n")

    # -- text ------------------------------------------------------------
    def _font_key(self, bold: bool, mono: bool) -> str:
        if mono or not self.unicode_ok:
            return "FCB" if bold else "FC"
        return "FTB" if bold else "FT"

    def text_width(self, s: str, size: float, *, bold: bool = False,
                   mono: bool = False) -> float:
        key = self._font_key(bold, mono)
        if key.startswith("FT"):
            f = self.ttf_bold if bold else self.ttf
            return f.text_width(s, size)
        return len(fold_ascii(s)) * size * 0.6      # Courier is 600/1000 em

    def text(self, x: float, y: float, s: str, size: float = 9.0, *,
             bold: bool = False, mono: bool = False, gray: float | None = None,
             rgb: tuple | None = None, align: str = "left") -> None:
        """Draw one line of text.  ``y`` is the baseline, measured from the
        bottom of the page as PDF does it."""
        if not s:
            return
        key = self._font_key(bold, mono)
        if align in ("right", "center"):
            wdt = self.text_width(s, size, bold=bold, mono=mono)
            x = x - wdt if align == "right" else x - wdt / 2.0
        self._emit("BT")
        if rgb:
            self._emit(f"{rgb[0]:.3f} {rgb[1]:.3f} {rgb[2]:.3f} rg")
        elif gray is not None:
            self._emit(f"{gray:.3f} g")
        else:
            self._emit("0 g")
        self._emit(f"/{key} {size:g} Tf")
        self._emit(f"1 0 0 1 {x:.2f} {y:.2f} Tm")
        if key.startswith("FT"):
            f = self.ttf_bold if bold else self.ttf
            used = self._used.setdefault(key, set())
            hexs = []
            for ch in s:
                g = f.gid(ch)
                if g == 0 and ch not in (" ",):
                    g = f.gid("?")
                used.add(g)
                hexs.append(f"{g:04X}")
            self._emit("<" + "".join(hexs) + "> Tj")
        else:
            self._cur.extend(b"(" + _esc(fold_ascii(s)) + b") Tj\n")
        self._emit("ET")

    # -- graphics --------------------------------------------------------
    def _color(self, rgb, stroke: bool) -> None:
        op = "RG" if stroke else "rg"
        self._emit(f"{rgb[0]:.3f} {rgb[1]:.3f} {rgb[2]:.3f} {op}")

    def line(self, x1, y1, x2, y2, width: float = 0.6,
             rgb=(0, 0, 0), dash: str = "") -> None:
        self._emit("q")
        self._color(rgb, True)
        self._emit(f"{width:g} w")
        self._emit(f"[{dash}] 0 d" if dash else "[] 0 d")
        self._emit(f"{x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S")
        self._emit("Q")

    def rect(self, x, y, w, h, *, fill=None, stroke=None,
             width: float = 0.6, radius: float = 0.0) -> None:
        if fill is None and stroke is None:
            return
        self._emit("q")
        if fill:
            self._color(fill, False)
        if stroke:
            self._color(stroke, True)
            self._emit(f"{width:g} w")
        if radius > 0:
            self._round_rect(x, y, w, h, radius)
        else:
            self._emit(f"{x:.2f} {y:.2f} {w:.2f} {h:.2f} re")
        if fill and stroke:
            self._emit("B")
        elif fill:
            self._emit("f")
        else:
            self._emit("S")
        self._emit("Q")

    def _round_rect(self, x, y, w, h, r) -> None:
        r = min(r, w / 2, h / 2)
        k = r * 0.5523
        self._emit(f"{x + r:.2f} {y:.2f} m")
        self._emit(f"{x + w - r:.2f} {y:.2f} l")
        self._emit(f"{x + w - r + k:.2f} {y:.2f} {x + w:.2f} "
                   f"{y + r - k:.2f} {x + w:.2f} {y + r:.2f} c")
        self._emit(f"{x + w:.2f} {y + h - r:.2f} l")
        self._emit(f"{x + w:.2f} {y + h - r + k:.2f} {x + w - r + k:.2f} "
                   f"{y + h:.2f} {x + w - r:.2f} {y + h:.2f} c")
        self._emit(f"{x + r:.2f} {y + h:.2f} l")
        self._emit(f"{x + r - k:.2f} {y + h:.2f} {x:.2f} "
                   f"{y + h - r + k:.2f} {x:.2f} {y + h - r:.2f} c")
        self._emit(f"{x:.2f} {y + r:.2f} l")
        self._emit(f"{x:.2f} {y + r - k:.2f} {x + r - k:.2f} {y:.2f} "
                   f"{x + r:.2f} {y:.2f} c")
        self._emit("h")

    def polyline(self, pts, width: float = 0.7, rgb=(0, 0, 0),
                 close: bool = False, fill=None) -> None:
        pts = [p for p in pts if p is not None]
        if len(pts) < 2:
            return
        self._emit("q")
        if fill:
            self._color(fill, False)
        self._color(rgb, True)
        self._emit(f"{width:g} w 1 J 1 j")
        self._emit(f"{pts[0][0]:.2f} {pts[0][1]:.2f} m")
        for x, y in pts[1:]:
            self._emit(f"{x:.2f} {y:.2f} l")
        if close:
            self._emit("h")
        self._emit("B" if fill else "S")
        self._emit("Q")

    def clip_begin(self, x, y, w, h) -> None:
        self._emit("q")
        self._emit(f"{x:.2f} {y:.2f} {w:.2f} {h:.2f} re W n")

    def clip_end(self) -> None:
        self._emit("Q")

    # -- output ----------------------------------------------------------
    def _stream(self, data: bytes, extra: str = "") -> bytes:
        if self.compress:
            packed = zlib.compress(data, 9)
            head = (f"<< /Length {len(packed)} /Filter /FlateDecode{extra} >>")
            return head.encode("latin-1") + b"\nstream\n" + packed \
                + b"\nendstream"
        head = f"<< /Length {len(data)}{extra} >>"
        return head.encode("latin-1") + b"\nstream\n" + data + b"\nendstream"

    def save(self, path: str) -> str:
        objects: list[bytes] = []

        def add(obj: bytes) -> int:
            objects.append(obj)
            return len(objects)            # 1-based object number

        font_res: list[str] = []
        # base-14 Courier always exists: it needs no font program at all
        for key, base in (("FC", "Courier"), ("FCB", "Courier-Bold")):
            num = add(f"<< /Type /Font /Subtype /Type1 /BaseFont /{base} "
                      f"/Encoding /WinAnsiEncoding >>".encode("latin-1"))
            font_res.append(f"/{key} {num} 0 R")

        for key, font in (("FT", self.ttf), ("FTB", self.ttf_bold)):
            if font is None:
                continue
            num = self._embed_ttf(add, font, self._used.get(key, {0}))
            font_res.append(f"/{key} {num} 0 R")

        res = ("<< /Font << " + " ".join(font_res)
               + " >> /ProcSet [/PDF /Text] >>")

        content_nums = [add(self._stream(bytes(p))) for p in self.pages]
        pages_num = len(objects) + len(self.pages) + 1
        page_nums = []
        for cn in content_nums:
            page_nums.append(add(
                f"<< /Type /Page /Parent {pages_num} 0 R "
                f"/MediaBox [0 0 {self.w:.3f} {self.h:.3f}] "
                f"/Resources {res} /Contents {cn} 0 R >>".encode("latin-1")))
        kids = " ".join(f"{n} 0 R" for n in page_nums)
        add(f"<< /Type /Pages /Kids [{kids}] /Count {len(page_nums)} >>"
            .encode("latin-1"))
        cat = add(f"<< /Type /Catalog /Pages {pages_num} 0 R >>"
                  .encode("latin-1"))

        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = [0]
        for i, obj in enumerate(objects, start=1):
            offsets.append(len(out))
            out += f"{i} 0 obj\n".encode("latin-1") + obj + b"\nendobj\n"
        xref = len(out)
        out += f"xref\n0 {len(objects) + 1}\n".encode("latin-1")
        out += b"0000000000 65535 f \n"
        for off in offsets[1:]:
            out += f"{off:010d} 00000 n \n".encode("latin-1")
        out += (f"trailer\n<< /Size {len(objects) + 1} /Root {cat} 0 R >>\n"
                f"startxref\n{xref}\n%%EOF\n").encode("latin-1")
        with open(path, "wb") as fh:
            fh.write(out)
        return path

    def _embed_ttf(self, add, font: TrueTypeFont, used: set) -> int:
        try:
            blob = font.subset(used)
        except (struct.error, ValueError, IndexError):
            blob = font.data            # subsetting is an optimisation only
        file_num = add(self._stream(blob, f" /Length1 {len(blob)}"))
        flags = 32 if font.italic_angle == 0 else 96
        bbox = [font.scaled(v) for v in font.bbox]
        desc = (f"<< /Type /FontDescriptor /FontName /{font.name} "
                f"/Flags {flags} /FontBBox [{bbox[0]} {bbox[1]} {bbox[2]} "
                f"{bbox[3]}] /ItalicAngle {font.italic_angle:g} "
                f"/Ascent {font.scaled(font.ascent)} "
                f"/Descent {font.scaled(font.descent)} "
                f"/CapHeight {font.scaled(font.cap_height)} "
                f"/StemV {80 if font.weight >= 600 else 60} "
                f"/FontFile2 {file_num} 0 R >>")
        desc_num = add(desc.encode("latin-1"))

        gids = sorted(g for g in used if g < font.num_glyphs) or [0]
        parts = []
        run_start = None
        run: list[int] = []
        for g in gids + [None]:
            if run_start is not None and g == run_start + len(run):
                run.append(font.glyph_width(g))
                continue
            if run_start is not None:
                parts.append(f"{run_start} [{' '.join(str(x) for x in run)}]")
            if g is None:
                break
            run_start, run = g, [font.glyph_width(g)]
        w_array = " ".join(parts)

        tou = add(self._stream(_to_unicode_cmap(font, gids).encode("latin-1")))
        cid = add((f"<< /Type /Font /Subtype /CIDFontType2 "
                   f"/BaseFont /{font.name} /CIDSystemInfo << /Registry "
                   f"(Adobe) /Ordering (Identity) /Supplement 0 >> "
                   f"/FontDescriptor {desc_num} 0 R /DW 1000 /W [{w_array}] "
                   f"/CIDToGIDMap /Identity >>").encode("latin-1"))
        return add((f"<< /Type /Font /Subtype /Type0 /BaseFont /{font.name} "
                    f"/Encoding /Identity-H /DescendantFonts [{cid} 0 R] "
                    f"/ToUnicode {tou} 0 R >>").encode("latin-1"))


def _to_unicode_cmap(font: TrueTypeFont, gids: list[int]) -> str:
    """So that text copied out of the PDF comes back as readable text."""
    rev: dict[int, int] = {}
    for cp, g in font.cmap.items():
        rev.setdefault(g, cp)
    pairs = [(g, rev[g]) for g in gids if g in rev and rev[g] <= 0xFFFF]
    head = ("/CIDInit /ProcSet findresource begin\n12 dict begin\n"
            "begincmap\n/CIDSystemInfo << /Registry (Adobe) "
            "/Ordering (UCS) /Supplement 0 >> def\n"
            "/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
            "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n")
    body = []
    for i in range(0, len(pairs), 100):
        chunk = pairs[i:i + 100]
        body.append(f"{len(chunk)} beginbfchar\n")
        for g, cp in chunk:
            body.append(f"<{g:04X}> <{cp:04X}>\n")
        body.append("endbfchar\n")
    return head + "".join(body) + "endcmap\nCMapName currentdict /CMap " \
        "defineresource pop\nend\nend\n"
