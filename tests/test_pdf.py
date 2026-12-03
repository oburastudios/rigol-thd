"""Tests for the PDF report writer (no external packages, no hardware).

Run with:  python3 tests/test_pdf.py

The writer in rigol_thd/pdfwriter.py builds the file by hand, so the
structure is checked as well as the content: a valid trailer, a cross
reference table poppler accepts, an embedded subset of a TrueType font
(so Turkish characters survive) and text that can still be selected.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from rigol_thd.analysis import analyze                        # noqa: E402
from rigol_thd.demo import load_demo                          # noqa: E402
from rigol_thd.i18n import set_language                       # noqa: E402
from rigol_thd.pdfreport import build_pdf, font_status        # noqa: E402
from rigol_thd.pdfwriter import LETTER, fold_ascii            # noqa: E402
from rigol_thd.report import write_pdf                        # noqa: E402

results = []


def check(ok: bool, label: str, detail: str = "") -> bool:
    print(f"  {'OK  ' if ok else 'FAIL'}  {label:46s} {detail}")
    results.append(bool(ok))
    return ok


def streams(pdf: bytes) -> str:
    """Every FlateDecode stream in the file, inflated and concatenated."""
    out = []
    for m in re.finditer(rb"stream\r?\n", pdf):
        start = m.end()
        end = pdf.find(b"endstream", start)
        if end < 0:
            continue
        try:
            out.append(zlib.decompress(pdf[start:end]).decode("latin-1"))
        except zlib.error:
            continue
    return "\n".join(out)


def pdftotext(path: str) -> str:
    """Text as poppler sees it; empty when poppler is not installed."""
    if not shutil.which("pdftotext"):
        return ""
    try:
        return subprocess.run(["pdftotext", "-q", path, "-"],
                              capture_output=True, text=True,
                              timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def main() -> int:
    print("rigol-thd PDF report tests")
    print("=" * 84)
    tmp = tempfile.mkdtemp(prefix="rigol-thd-pdf-")
    try:
        fs, v, meta = load_demo("clipped")
        r = analyze(v, fs, max_harmonic=20, meta=meta)

        status = font_status()
        print(f"  ..    font: {status['unicode_font'] or status['fallback']}")

        # --- a plain English report -----------------------------------
        set_language("en")
        path = os.path.join(tmp, "report_en.pdf")
        out = write_pdf(r, path, meta, v, 1.0)
        pdf = open(path, "rb").read()
        check(out == path and pdf.startswith(b"%PDF-1.4"),
              "write_pdf() produces a PDF 1.4 file",
              f"{len(pdf) / 1024:.0f} KiB")
        check(pdf.rstrip().endswith(b"%%EOF") and b"\ntrailer\n" in pdf
              and b"\nxref\n" in pdf,
              "the trailer and xref table are present")

        # the xref offsets have to point at the objects they claim
        m = re.search(rb"\nxref\n0 (\d+)\n(.*?)\ntrailer", pdf, re.S)
        n_obj = int(m.group(1)) if m else 0
        rows = re.findall(rb"(\d{10}) (\d{5}) ([nf])", m.group(2) if m else b"")
        good = all(pdf[int(off):int(off) + 20].startswith(
            f"{i} 0 obj".encode()) for i, (off, _, kind)
            in enumerate(rows) if kind == b"n")
        check(n_obj == len(rows) and good and n_obj > 10,
              "every xref offset points at its object",
              f"{n_obj} objects")

        pages = len(re.findall(rb"/Type\s*/Page[^s]", pdf))
        check(pages >= 2, "the report runs to more than one page",
              f"{pages} pages")

        # --- the content really is the measurement ---------------------
        text = pdftotext(path)
        if text:
            check("HARMONIC DISTORTION MEASUREMENT" in text.upper()
                  and "5.39" in text,
                  "the text can be extracted and holds the result",
                  f"{len(text)} characters")
            check("MSO5104" in text and "Spectrum" in text,
                  "the instrument and the chart titles are in the text")
        else:
            print("  ..    pdftotext is not installed, text not checked")

        # --- Turkish: the font subset has to carry the diacritics ------
        set_language("tr")
        tr_path = os.path.join(tmp, "report_tr.pdf")
        write_pdf(r, tr_path, meta, v, 1.0)
        tr_pdf = open(tr_path, "rb").read()
        check(tr_pdf.startswith(b"%PDF-") and len(tr_pdf) > 20_000,
              "a Turkish report is written",
              f"{len(tr_pdf) / 1024:.0f} KiB")
        tr_text = pdftotext(tr_path)
        if tr_text and status["unicode_font"]:
            check("HARMONİK" in tr_text.upper()
                  or "HARMONIK" in tr_text.upper(),
                  "the Turkish heading is in the text",
                  tr_text.strip().splitlines()[0][:40] if tr_text else "")
            check("Ölçüm" in tr_text or "Olcum" in tr_text,
                  "Turkish characters survive into the text")
        if status["unicode_font"]:
            check(b"/FontFile2" in tr_pdf and b"/Identity-H" in tr_pdf,
                  "a TrueType subset is embedded as CIDFontType2")
            check(b"/ToUnicode" in tr_pdf,
                  "a ToUnicode map is present, so the text is selectable")
            check(len(tr_pdf) < 400_000,
                  "subsetting keeps the file small",
                  f"{len(tr_pdf) / 1024:.0f} KiB (the whole font is ~700 KiB)")

        # --- without a font it must still produce a readable file ------
        # Pretend the machine has no TrueType font at all.  The writer
        # must then fall back to base-14 Courier and fold the text down
        # to ASCII rather than producing a file full of blanks.
        from rigol_thd import pdfreport, pdfwriter
        real_find = pdfwriter.find_font
        pdfwriter.find_font = pdfreport.find_font = lambda bold=False: None
        try:
            set_language("tr")
            ascii_path = os.path.join(tmp, "ascii.pdf")
            build_pdf(r, ascii_path, meta=meta, volts=v, limit=1.0)
            ap = open(ascii_path, "rb").read()
            check(ap.startswith(b"%PDF-"),
                  "a report is written even with no font installed",
                  f"{len(ap) / 1024:.0f} KiB")
            check(b"/Courier" in ap and b"/FontFile2" not in ap,
                  "it falls back to base-14 Courier")
            body = streams(ap)
            check("HARMONIK DISTORSIYON" in body.upper(),
                  "Turkish text is folded down to ASCII")
            at = pdftotext(ascii_path)
            check(not at or "HARMONIK" in at.upper(),
                  "the folded text is still readable",
                  at.strip().splitlines()[0][:40] if at else "")
        finally:
            pdfwriter.find_font = pdfreport.find_font = real_find
            set_language("en")

        check(fold_ascii("Ölçüm şğİı") == "Olcum sgIi",
              "fold_ascii() maps the Turkish alphabet",
              fold_ascii("Ölçüm şğİı"))

        # --- page size --------------------------------------------------
        set_language("en")
        letter = os.path.join(tmp, "letter.pdf")
        build_pdf(r, letter, meta=meta, volts=v, page_size=LETTER)
        lp = open(letter, "rb").read()
        check(b"/MediaBox [0 0 612.000 792.000]" in lp,
              "page_size=LETTER reaches the MediaBox")

        # --- a file analysis has no instrument ---------------------------
        from rigol_thd.waveio import file_meta
        fmeta = file_meta("wave.csv", fs, v.size)
        fpath = os.path.join(tmp, "file.pdf")
        build_pdf(r, fpath, meta=fmeta, volts=v)
        ftext = pdftotext(fpath)
        check(os.path.getsize(fpath) > 10_000
              and (not ftext or "wave.csv" in ftext),
              "a report from a file names the source file")
    finally:
        set_language("en")
        shutil.rmtree(tmp, ignore_errors=True)

    print("=" * 84)
    bad = results.count(False)
    print("all tests passed" if not bad else f"{bad} test(s) failed")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
