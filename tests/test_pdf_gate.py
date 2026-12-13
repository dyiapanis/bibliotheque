#!/usr/bin/env python3
"""Production PDF gate: ordered text, scanned/corrupt behavior, and indexing."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from core import ingest, store, pdf_worker  # noqa: E402
from pypdf import PdfReader, PdfWriter  # noqa: E402

GATE = os.path.join(REPO, "tests", "fixtures", "pdf")
FORBIDDEN = ("\ufffe", "\uffff", "\ufffd")
failures = 0
checks = 0


def check(name, condition, detail=""):
    global failures, checks
    checks += 1
    if condition:
        print(f"PASS {name}")
    else:
        failures += 1
        print(f"FAIL {name}: {detail}")


def norm(text):
    return re.sub(r"\s+", " ", text or "").strip()


def ordered(text, snippets):
    pos = 0
    for snippet in snippets:
        found = text.find(snippet, pos)
        if found < 0:
            return False, f"missing or out of order: {snippet!r}"
        pos = found + len(snippet)
    return True, ""


def converter_code(fn):
    try:
        fn()
    except ingest.ConverterError as ex:
        return ex.code
    return "no error"


def main():
    with open(os.path.join(GATE, "manifest.json"), encoding="utf-8") as fh:
        fixtures = json.load(fh)["fixtures"]
    check("PDF gate has at least 20 fixtures", len(fixtures) >= 20, len(fixtures))

    # No Poppler/PATH fallback: production extraction must work without either.
    with mock.patch.dict(os.environ, {"PATH": os.path.join(GATE, "no-system-tools")}):
        for fx in fixtures:
            path = os.path.join(GATE, "fixtures", fx["file"])
            with open(path, "rb") as fh:
                fixture_hash = hashlib.sha256(fh.read()).hexdigest()
            if fixture_hash != fx["sha256"]:
                check(f"PDF {fx['id']}", False, "fixture SHA-256 mismatch")
                continue
            try:
                text = ingest.doc_text(path)
                if fx["kind"] == "corrupt":
                    ok, detail = False, "corrupt input returned instead of raising"
                elif any(c in text for c in FORBIDDEN):
                    ok, detail = False, "replacement or noncharacter glyph emitted"
                elif fx["kind"] == "scanned":
                    ok, detail = norm(text) == "", repr(norm(text)[:120])
                else:
                    ok, detail = ordered(norm(text), fx["expected"])
            except Exception as ex:
                ok = fx["kind"] == "corrupt" and isinstance(ex, ingest.ConverterError) \
                    and ex.code == "corrupt_format"
                detail = f"{type(ex).__name__}: {ex}"
            check(f"PDF {fx['id']}", ok, detail)

    tmp = tempfile.mkdtemp(prefix="bibliotheque-pdf-gate-")
    try:
        c = store.connect(tmp)
        for fixture_id in ("text-basic", "scanned-image-simple", "corrupt-truncated"):
            shutil.copyfile(os.path.join(GATE, "fixtures", f"{fixture_id}.pdf"),
                            os.path.join(tmp, f"{fixture_id}.pdf"))

        normal = os.path.join(tmp, "text-basic.pdf")
        n, skip = ingest.index_file(c, normal)
        rows = c.execute("SELECT COUNT(*) FROM assets WHERE uri=?", (normal,)).fetchone()[0]
        check("normal PDF indexes text rows", n > 0 and rows > 0 and not skip, (n, rows, skip))

        scanned = os.path.join(tmp, "scanned-image-simple.pdf")
        n, skip = ingest.index_file(c, scanned)
        check("scanned PDF is explicitly empty without OCR",
              n == 0 and skip[0]["code"] == "empty", (n, skip))

        corrupt = os.path.join(tmp, "corrupt-truncated.pdf")
        n, skip = ingest.index_file(c, corrupt)
        rows = c.execute("SELECT COUNT(*) FROM assets WHERE uri=?", (corrupt,)).fetchone()[0]
        fp = c.execute("SELECT COUNT(*) FROM fingerprints WHERE uri=?", (corrupt,)).fetchone()[0]
        check("corrupt PDF raises without rows or fingerprint",
              n == 0 and skip[0]["code"] == "corrupt_format" and rows == 0 and fp == 0,
              (n, skip, rows, fp))

        # A missing ToUnicode map can make pypdf emit C0 controls, not U+FFFD.
        # Reject the whole document rather than indexing plausible-looking garbage.
        no_map = os.path.join(tmp, "corrupt-no-tounicode.pdf")
        reader = PdfReader(os.path.join(GATE, "fixtures", "encoding-unicode-ttf.pdf"))
        writer = PdfWriter()
        writer.clone_document_from_reader(reader)
        removed = 0
        for page in writer.pages:
            for ref in page["/Resources"]["/Font"].values():
                font = ref.get_object()
                if "/ToUnicode" in font:
                    del font["/ToUnicode"]
                    removed += 1
        with open(no_map, "wb") as fh:
            writer.write(fh)
        n, skip = ingest.index_file(c, no_map)
        rows = c.execute("SELECT COUNT(*) FROM assets WHERE uri=?", (no_map,)).fetchone()[0]
        fp = c.execute("SELECT COUNT(*) FROM fingerprints WHERE uri=?", (no_map,)).fetchone()[0]
        check("missing ToUnicode control glyphs are corrupt, never indexed",
              removed > 0 and n == 0 and skip[0]["code"] == "corrupt_format"
              and rows == 0 and fp == 0, (removed, n, skip, rows, fp))

        # Form feed is a legitimate PDF page break, vertical tab is whitespace;
        # NUL and the other C0 controls remain evidence of a broken font map.
        check("PDF form-feed and vertical-tab whitespace are not corruption",
              not pdf_worker.invalid_glyph("\f") and not pdf_worker.invalid_glyph("\v"))
        check("PDF NUL remains a corrupt glyph",
              pdf_worker.invalid_glyph("\x00"))

        # Sparse broken CMaps must retain valid text with visible replacements.
        sparse = os.path.join(tmp, "sparse-bad-glyph.pdf")
        reader = PdfReader(os.path.join(GATE, "fixtures", "encoding-unicode-ttf.pdf"))
        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)
        changed = 0
        for page in writer.pages:
            for ref in page["/Resources"]["/Font"].values():
                cmap = ref.get_object().get("/ToUnicode")
                if cmap is not None:
                    stream = cmap.get_object()
                    data = stream.get_data()
                    if b"<01> <041F>" in data:
                        stream.set_data(data.replace(b"<01> <041F>", b"<01> <D800>"))
                        changed += 1
        with open(sparse, "wb") as fh:
            writer.write(fh)
        text = ingest.doc_text(sparse)
        check("sparse bad glyphs keep valid text with visible replacements",
              changed == 1 and text.count("\ufffd") == 2
              and "Greek: Γειά σου, κόσμε!" in text, repr(text[:100]))
        n, skip = ingest.index_file(c, sparse)
        rows = c.execute("SELECT COUNT(*) FROM assets WHERE uri=?", (sparse,)).fetchone()[0]
        fp = c.execute("SELECT COUNT(*) FROM fingerprints WHERE uri=?", (sparse,)).fetchone()[0]
        check("sparse bad glyphs index without corrupting the store",
              n > 0 and not skip and rows > 0 and fp == 1, (n, skip, rows, fp))

        with mock.patch.object(ingest.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired("pdf_worker", 120)) as run:
            code = converter_code(lambda: ingest.doc_text(normal))
        check("PDF timeout is explicit and bounded",
              code == "timeout" and run.call_args.kwargs["timeout"] == 120
              and run.call_args.args[0][0] == sys.executable, code)

        missing = subprocess.CompletedProcess(args=[], returncode=2,
                                              stdout=b"", stderr=b"pypdf missing")
        with mock.patch.object(ingest.subprocess, "run", return_value=missing):
            code = converter_code(lambda: ingest.doc_text(normal))
        check("missing pypdf is converter_unavailable", code == "converter_unavailable", code)
        c.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n{checks - failures} passed, {failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
