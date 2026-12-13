"""Non-vacuous native document extraction, chunking, retrieval, and failure gate.

Run: python tests/test_document_gate.py
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from core import ingest, store  # noqa: E402

ROOT = Path(REPO) / "tests" / "fixtures" / "documents"
MANIFEST = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
FIXTURES = MANIFEST["fixtures"]


def fixture_path(entry: dict) -> Path:
    return ROOT / entry["path"]


def require_order(text: str, phrases: list[str]) -> None:
    cursor = 0
    for phrase in phrases:
        position = text.find(phrase, cursor)
        assert position >= 0, f"missing/out-of-order {phrase!r} in {text!r}"
        cursor = position + len(phrase)


def expect_error(path: Path, code: str) -> None:
    try:
        ingest.doc_text(str(path))
    except ingest.ConverterError as ex:
        assert ex.code == code, (path.name, ex.code, str(ex))
    else:
        raise AssertionError(f"{path.name} unexpectedly converted")


def check_reproducible() -> None:
    spec = importlib.util.spec_from_file_location("document_fixture_generator", ROOT / "generator.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with tempfile.TemporaryDirectory(prefix="bibliotheque-document-fixtures-") as tmp:
        regenerated = Path(tmp) / "regenerated"
        module.build(regenerated)
        for entry in FIXTURES:
            expected = fixture_path(entry).read_bytes()
            assert hashlib.sha256(expected).hexdigest() == entry["sha256"], entry["path"]
            assert (regenerated / entry["path"]).read_bytes() == expected, entry["path"]
        assert (regenerated / "manifest.json").read_bytes() == \
            (ROOT / "manifest.json").read_bytes()
    print(f"PASS {len(FIXTURES)} fixtures regenerate byte-for-byte with hashes verified")


def check_extraction() -> None:
    for entry in FIXTURES:
        path = fixture_path(entry)
        outcome = entry["outcome"]
        if outcome in {"corrupt"}:
            expect_error(path, "corrupt_format")
            continue
        text = ingest.doc_text(str(path))
        if outcome == "empty":
            assert not text.strip(), (path.name, repr(text))
            continue
        require_order(text, entry["required_in_order"])
        for phrase in entry.get("excluded", []):
            assert phrase not in text, (path.name, phrase)
        if path.name == "legacy.html":
            assert "Legacy caf\ufffd" in text, repr(text)
        if outcome == "known_limitation":
            assert entry["limitation"] == "mojibake"
            assert "Raw Caf\u00c3\u00a9" in text and "Raw Caf\u00e9" not in text, repr(text)
    indexed_extensions = {
        fixture_path(entry).suffix.lower().lstrip(".")
        for entry in FIXTURES if entry.get("index")
    }
    assert indexed_extensions == (
        ingest.DOC_ANYDOC_EXT | ingest.DOC_HTML_EXT | ingest.DOC_RST_EXT
    ), indexed_extensions
    print("PASS ordered Unicode/markup extraction and every retained extension has an index fixture")


def _counts(c: sqlite3.Connection, uri: str) -> tuple[int, int, int]:
    return (
        c.execute("SELECT COUNT(*) FROM assets WHERE uri=?", (uri,)).fetchone()[0],
        c.execute("SELECT COUNT(*) FROM fingerprints WHERE uri=?", (uri,)).fetchone()[0],
        c.execute("SELECT COUNT(*) FROM kw_fts WHERE uri=?", (uri,)).fetchone()[0],
    )


def check_index_and_retrieval(tmp: Path) -> None:
    corpus = tmp / "corpus"
    c = store.connect(str(corpus))
    try:
        with mock.patch.object(ingest, "embed_doc", side_effect=lambda text: [0.0] * 768):
            for entry in FIXTURES:
                if not entry.get("index"):
                    continue
                path = fixture_path(entry)
                uri = os.path.abspath(str(path))
                n, skips = ingest.index_file(c, str(path))
                assert n > 1 and not skips, (path.name, n, skips)
                rows = c.execute(
                    "SELECT span_start, snippet FROM assets "
                    "WHERE uri=? AND span_start>=0 ORDER BY span_start", (uri,)
                ).fetchall()
                assert len(rows) == n - 1, (path.name, n, len(rows))
                assert len(rows) >= entry["min_chunks"], (path.name, len(rows))
                assert all(0 < len(row[1]) <= ingest.CHUNK_CHARS for row in rows), path.name
                require_order("\n\n".join(row[1] for row in rows), entry["required_in_order"])
                assets, fingerprints, fts = _counts(c, uri)
                assert assets == n and fingerprints == 1 and fts == n, (path.name, assets, fingerprints, fts)
                hits = store.keyword_search(c, entry["retrieval_query"], k=100)
                assert any(hit["uri"] == uri for hit in hits), (path.name, entry["retrieval_query"], hits)

            for entry in FIXTURES:
                if not entry.get("atomic"):
                    continue
                path = fixture_path(entry)
                uri = os.path.abspath(str(path))
                n, skips = ingest.index_file(c, str(path))
                assert n == 0 and len(skips) == 1, (path.name, n, skips)
                expected_code = "corrupt_format" if entry["outcome"] == "corrupt" else entry["outcome"]
                assert skips[0]["code"] == expected_code, (path.name, skips)
                assert _counts(c, uri) == (0, 0, 0), (path.name, _counts(c, uri))

            pdf = Path(REPO) / "tests" / "fixtures" / "pdf" / "fixtures" / "text-basic.pdf"
            for name, prefix in (("disguised.docx", b""),
                                 ("disguised.html", b""),
                                 ("disguised.htm", b""),
                                 ("disguised.rst", b""),
                                 ("disguised-bom.docx", b"\xef\xbb\xbf"),
                                 ("disguised-bom.html", b"\xef\xbb\xbf"),
                                 ("disguised-bom.htm", b"\xef\xbb\xbf"),
                                 ("disguised-newline.rst", b"\n"),
                                 ("disguised-newline.rtf", b"\n")):
                disguised = tmp / name
                disguised.write_bytes(prefix + pdf.read_bytes())
                expect_error(disguised, "corrupt_format")
                n, skips = ingest.index_file(c, str(disguised))
                assert n == 0 and skips[0]["code"] == "corrupt_format", (n, skips)
                assert _counts(c, os.path.abspath(str(disguised))) == (0, 0, 0)
    finally:
        c.close()
    print("PASS real index/FTS retrieval, multi-chunk HTML/RST, and atomic failure accounting")


def main() -> None:
    check_reproducible()
    check_extraction()
    with tempfile.TemporaryDirectory(prefix="bibliotheque-document-gate-") as tmp:
        check_index_and_retrieval(Path(tmp))
    print("PASS document gate")


if __name__ == "__main__":
    main()
