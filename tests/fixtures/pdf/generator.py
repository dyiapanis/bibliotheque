#!/usr/bin/env python3
"""Deterministic PDF fixture generator for the Bibliotheque extraction quality gate.

Every fixture is built from fixed constants: no clock, no entropy (the only
random use is seeded), and Canvas uses invariant=1 so PDF bytes reproduce
run-to-run. If a fixture itself is wrong, fix it HERE and regenerate; never
weaken the assertions in evaluate.py to make a candidate pass.

Run with reportlab and Pillow installed:
  python generator.py

Writes fixtures/*.pdf and manifest.json next to this file (wipes fixtures/ first).
"""
import hashlib
import io
import json
import os
import random
import shutil

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures")
W, H = A4
X0 = 54
Y0 = H - 84   # first baseline
STEP = 20
DEJAVU = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"

MANIFEST = []


def emit(fid, kind, name, expected, notes=""):
    # kind: normal -> ordered snippets + no replacement chars; scanned -> empty; corrupt -> must raise
    with open(os.path.join(FIXTURES, name), "rb") as fh:
        digest = hashlib.sha256(fh.read()).hexdigest()
    MANIFEST.append({"id": fid, "kind": kind, "file": name, "sha256": digest,
                     "expected": expected, "notes": notes})


def canvas_for(name):
    return Canvas(os.path.join(FIXTURES, name), pagesize=A4,
                  invariant=1, pageCompression=1)


def lines(c, rows, x=X0, y=Y0, step=STEP):
    """rows: [(text, font, size)]; draws top to bottom, returns next y."""
    for text, font, size in rows:
        c.setFont(font, size)
        c.drawString(x, y, text)
        y -= step
    return y


def raster_page_image(texts):
    img = Image.new("RGB", (600, 400), "white")
    d = ImageDraw.Draw(img)
    font = ImageFont.load_default()
    y = 24
    for t in texts:
        d.text((24, y), t, fill="black", font=font)
        y += 24
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf


def place_image(c, buf):
    c.drawImage(ImageReader(buf), X0, 180, width=460, height=306)


# ---------------------------------------------------------------- normal

def f_text_basic():
    n = "text-basic.pdf"
    rows = [
        ("The quick brown fox jumps over the lazy dog.", "Helvetica", 12),
        ("Bibliotheque PDF extraction gate fixture ALPHA.", "Helvetica", 12),
        ("Second paragraph BRAVO: order must be preserved.", "Helvetica", 12),
    ]
    c = canvas_for(n); lines(c, rows); c.save()
    emit("text-basic", "normal", n, [r[0] for r in rows])


def f_multipage_order():
    n = "text-multipage-order.pdf"
    words = ["ALPHA", "BRAVO", "CHARLIE"]
    c = canvas_for(n)
    for i, w in enumerate(words, 1):
        lines(c, [
            (f"PAGE {i} heading marker {w}", "Helvetica-Bold", 14),
            (f"Body text for page {i} continues the fixture.", "Helvetica", 11),
        ])
        c.showPage()
    c.save()
    emit("text-multipage-order", "normal", n,
         [f"PAGE {i} heading marker {w}" for i, w in enumerate(words, 1)],
         notes="cross-page order: pages must come back in index order")


def f_multicolumn():
    n = "text-multicolumn.pdf"
    left = ["LEFT COLUMN SENTENCE ONE ABOUT READING",
            "ORDER CONTINUES HERE IN COLUMN ONE",
            "LEFT COLUMN ENDS AFTER THIS LINE"]
    right = ["RIGHT COLUMN SENTENCE ONE FOLLOWS",
             "AFTER LEFT COMPLETES FULLY"]
    c = canvas_for(n)
    # content stream is column-major: whole left column, then whole right
    for i, t in enumerate(left):
        c.setFont("Helvetica", 11)
        c.drawString(X0, Y0 - i * STEP, t)
    for i, t in enumerate(right):
        c.setFont("Helvetica", 11)
        c.drawString(320, Y0 - i * STEP, t)
    c.save()
    emit("text-multicolumn", "normal", n, left + right,
         notes="stream is column-major; reading order must finish the left column before the right")


def f_fonts():
    n = "font-variants.pdf"
    rows = [
        ("HELVETICA-ALPHA plain face", "Helvetica", 12),
        ("HELVETICA-BRAVO bold face", "Helvetica-Bold", 12),
        ("COURIER-CHARLIE monospace", "Courier", 12),
        ("TIMES-DELTA serif face", "Times-Roman", 12),
        ("OBLIQUE-ECHO italic face", "Helvetica-Oblique", 12),
    ]
    c = canvas_for(n); lines(c, rows); c.save()
    emit("font-variants", "normal", n, [r[0] for r in rows])


def f_inline_mixed():
    n = "font-inline-mixed.pdf"
    c = canvas_for(n)
    t = c.beginText(X0, Y0)
    t.setFont("Helvetica", 12); t.textOut("Alpha ")
    t.setFont("Courier", 12); t.textOut("Bravo ")
    t.setFont("Times-Roman", 12); t.textOut("Charlie ")
    t.setFont("Helvetica", 12); t.textOut("Delta-End.")
    c.drawText(t)
    c.save()
    emit("font-inline-mixed", "normal", n,
         ["Alpha", "Bravo", "Charlie", "Delta-End."],
         notes="four font runs on one baseline")


def f_latin1():
    n = "encoding-latin1.pdf"
    rows = [
        ("French: café naïve résumé élite", "Helvetica", 12),
        ("German: Müller straße Größe", "Times-Roman", 12),
        ("Nordic: Øystein Ångström", "Helvetica", 12),
        ("Currency: £50 €75 ¥90", "Helvetica", 12),
        ("Spanish: ¿Qué pasa? ¡Olé! señor niño", "Times-Roman", 12),
    ]
    c = canvas_for(n); lines(c, rows); c.save()
    emit("encoding-latin1", "normal", n, [r[0] for r in rows],
         notes="WinAnsi-encoded accented chars, currency symbols, inverted punctuation")


def f_unicode_ttf():
    n = "encoding-unicode-ttf.pdf"
    if not os.path.exists(DEJAVU):
        raise SystemExit(f"DejaVuSans.ttf not found at {DEJAVU}; needed for a deterministic embedded-TTF fixture")
    try:
        pdfmetrics.registerFont(TTFont("DejaVuSans", DEJAVU))
    except Exception:
        pass  # already registered in this process
    rows = [
        ("Russian: Привет, мир!", "DejaVuSans", 12),
        ("Greek: Γειά σου, κόσμε!", "DejaVuSans", 12),
        ("Mixed: café + Привет + Γειά", "DejaVuSans", 12),
    ]
    c = canvas_for(n); lines(c, rows); c.save()
    emit("encoding-unicode-ttf", "normal", n, [r[0] for r in rows],
         notes="embedded DejaVuSans subset with ToUnicode CMap (Cyrillic, Greek)")


def f_numbers_dates():
    n = "numbers-dates.pdf"
    rows = [
        ("Invoice #2026-0007", "Helvetica", 12),
        ("Date: 2026-12-12", "Courier", 12),
        ("Total: AUD 1,234.56", "Helvetica", 12),
        ("Quantity: 42 units", "Helvetica", 12),
    ]
    c = canvas_for(n); lines(c, rows); c.save()
    emit("numbers-dates", "normal", n, [r[0] for r in rows])


def f_symbols():
    n = "symbols-punctuation.pdf"
    rows = [
        ("Ampersand and brackets: R&D <tag> {set}", "Helvetica", 12),
        ("Quotes: \"double\" 'single'", "Helvetica", 12),
        ("Percent: 50% and 75%", "Times-Roman", 12),
        ("Carets and pipes: ^ ~ | backslash-\\", "Courier", 12),
    ]
    c = canvas_for(n); lines(c, rows); c.save()
    emit("symbols-punctuation", "normal", n, [r[0] for r in rows])


def f_form_textfield():
    n = "form-textfield.pdf"
    c = canvas_for(n)
    lines(c, [("Shipping label form:", "Helvetica-Bold", 13),
              ("Receiver label:", "Helvetica", 11)])
    c.acroForm.textfield(name="receiver", value="Ada Lovelace",
                         x=200, y=Y0 - STEP, width=200, height=18, borderWidth=0)
    c.save()
    emit("form-textfield", "normal", n, ["Shipping label form:", "Receiver label:"],
         notes="acroform textfield, value 'Ada Lovelace'; gate asserts static text; field-value extraction is an informational metric in report.json")


def f_form_checkbox():
    n = "form-checkbox.pdf"
    c = canvas_for(n)
    lines(c, [("Preferences form:", "Helvetica-Bold", 13)])
    c.acroForm.checkbox(name="newsletter", checked=True, x=200, y=Y0 - STEP, size=14)
    c.acroForm.checkbox(name="sms", checked=False, x=240, y=Y0 - STEP, size=14)
    c.save()
    emit("form-checkbox", "normal", n, ["Preferences form:"],
         notes="checkboxes: newsletter=checked, sms=unchecked")


def f_form_mixed():
    n = "form-mixed.pdf"
    c = canvas_for(n)
    lines(c, [("Employee review form:", "Helvetica-Bold", 13),
              ("Fields: name, remote, band", "Helvetica", 11)])
    c.acroForm.textfield(name="name", value="Grace Hopper",
                         x=200, y=Y0 - STEP, width=160, height=18, borderWidth=0)
    c.acroForm.checkbox(name="remote", checked=True, x=200, y=Y0 - 2 * STEP, size=14)
    c.acroForm.radio(name="band", value="senior", selected=True,
                     x=200, y=Y0 - 3 * STEP, size=14)
    c.acroForm.radio(name="band", value="junior", selected=False,
                     x=240, y=Y0 - 3 * STEP, size=14)
    c.save()
    emit("form-mixed", "normal", n, ["Employee review form:", "Fields: name, remote, band"],
         notes="textfield + checkbox + radio field")


def f_bullets():
    n = "list-bullets.pdf"
    rows = [
        ("- First item alpha", "Helvetica", 12),
        ("- Second item bravo", "Helvetica", 12),
        ("  - Sub item bravo-one", "Helvetica", 12),
        ("- Third item charlie", "Helvetica", 12),
    ]
    c = canvas_for(n); lines(c, rows); c.save()
    emit("list-bullets", "normal", n,
         ["- First item alpha", "- Second item bravo",
          "Sub item bravo-one", "- Third item charlie"],
         notes="ASCII bullets: reportlab encodes U+2022 in standard fonts as byte 0x7F (nonstandard WinAnsi), which is not decodable ground truth")


def f_table():
    n = "table-rows.pdf"
    rows = [
        ("SKU        QTY   PRICE", "Courier", 11),
        ("ABC-1      3     9.99", "Courier", 11),
        ("DEF-2      1     15.00", "Courier", 11),
        ("GHI-3      7     129.50", "Courier", 11),
    ]
    c = canvas_for(n); lines(c, rows); c.save()
    emit("table-rows", "normal", n,
         ["SKU QTY PRICE", "ABC-1 3 9.99", "DEF-2 1 15.00", "GHI-3 7 129.50"],
         notes="fixed-width rows drawn as single strings; whitespace collapses in normalization")


def f_long_text():
    n = "long-text.pdf"
    rows = [
        ("SENT-01 alpha introduces the fixture with plain words.", "Helvetica", 11),
        ("SENT-02 bravo adds arithmetic like 12 + 30 = 42.", "Helvetica", 11),
        ("SENT-03 charlie mentions accents: café, naïve.", "Helvetica", 11),
        ("SENT-04 delta quotes \"the gate\" in double quotes.", "Helvetica", 11),
        ("SENT-05 echo closes the paragraph for order checks.", "Helvetica", 11),
    ]
    c = canvas_for(n); lines(c, rows); c.save()
    emit("long-text", "normal", n, [r[0] for r in rows])


def f_kitchen_sink():
    n = "kitchen-sink.pdf"
    c = canvas_for(n)
    p1 = [
        ("Kitchen sink fixture page one:", "Helvetica-Bold", 13),
        ("HELVETICA-BRAVO in bold", "Helvetica-Bold", 11),
        ("COURIER-CHARLIE mono", "Courier", 11),
        ("Accents: é è ê ñ ü ö ß", "Helvetica", 11),
    ]
    p2 = [
        ("Symbols: 50% & £40 €12", "Times-Roman", 11),
        ("- bullet delta", "Times-Roman", 11),
        ("Table-ish: X=1 Y=2 Z=3", "Times-Roman", 11),
    ]
    lines(c, p1); c.showPage(); lines(c, p2); c.save()
    emit("kitchen-sink", "normal", n,
         [r[0] for r in p1] + [r[0] for r in p2],
         notes="mixed fonts, accents, symbols and bullets over two pages")


# ---------------------------------------------------------------- scanned

def f_scanned_simple():
    n = "scanned-image-simple.pdf"
    c = canvas_for(n)
    place_image(c, raster_page_image([
        "SCANNED DOCUMENT ONE",
        "This page contains only a raster image.",
        "There is no text layer anywhere.",
        "GATE-SCAN-001",
    ]))
    c.save()
    emit("scanned-image-simple", "scanned", n, [],
         notes="raster-only page; extraction must return empty text")


def f_scanned_multipage():
    n = "scanned-image-multipage.pdf"
    c = canvas_for(n)
    place_image(c, raster_page_image(["SCANNED PAGE ALPHA", "raster only, no text layer"]))
    c.showPage()
    place_image(c, raster_page_image(["SCANNED PAGE BRAVO", "still raster only"]))
    c.save()
    emit("scanned-image-multipage", "scanned", n, [],
         notes="two raster-only pages; extraction must return empty text")


# ---------------------------------------------------------------- corrupt

def f_corrupt():
    base_path = os.path.join(FIXTURES, "text-basic.pdf")
    with open(base_path, "rb") as fh:
        base = fh.read()

    n = "corrupt-truncated.pdf"
    with open(os.path.join(FIXTURES, n), "wb") as fh:
        fh.write(base[: int(len(base) * 0.30)])
    emit("corrupt-truncated", "corrupt", n, [],
         notes="first 30% of text-basic.pdf; no xref, no trailer, no EOF")

    n = "corrupt-garbage.pdf"
    noisy = bytearray(base)
    mid = len(noisy) // 2
    rnd = random.Random(424242)
    for i in range(mid, mid + 64):
        noisy[i] = rnd.randrange(256)
    tail = len(noisy) - 128
    for i in range(tail, len(noisy)):
        noisy[i] = rnd.randrange(256)
    with open(os.path.join(FIXTURES, n), "wb") as fh:
        fh.write(bytes(noisy))
    emit("corrupt-garbage", "corrupt", n, [],
         notes="text-basic.pdf with 64 noise bytes mid-file and the xref/trailer/EOF region overwritten with seeded noise")

    n = "corrupt-empty.pdf"
    with open(os.path.join(FIXTURES, n), "wb") as fh:
        fh.write(b"")
    emit("corrupt-empty", "corrupt", n, [], notes="zero-byte file")


def main():
    if os.path.isdir(FIXTURES):
        shutil.rmtree(FIXTURES)
    os.makedirs(FIXTURES)
    f_text_basic(); f_multipage_order(); f_multicolumn(); f_fonts()
    f_inline_mixed(); f_latin1(); f_unicode_ttf(); f_numbers_dates()
    f_symbols(); f_form_textfield(); f_form_checkbox(); f_form_mixed()
    f_bullets(); f_table(); f_long_text(); f_kitchen_sink()
    f_scanned_simple(); f_scanned_multipage()
    f_corrupt()
    with open(os.path.join(HERE, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump({
            "generator": "generator.py",
            "determinism": "reportlab Canvas(invariant=1) + seeded noise + fixed constants; no timestamps",
            "fixtures": MANIFEST,
        }, fh, ensure_ascii=False, indent=2)
    total = 0
    for fx in MANIFEST:
        path = os.path.join(FIXTURES, fx["file"])
        size = os.path.getsize(path)
        total += size
        flag = " [LARGE]" if size > 100_000 else ""
        print(f"{fx['kind']:8s} {size:7d}B  {fx['file']}{flag}")
    print(f"wrote {len(MANIFEST)} fixtures, {total} bytes total -> {FIXTURES}")


if __name__ == "__main__":
    main()
