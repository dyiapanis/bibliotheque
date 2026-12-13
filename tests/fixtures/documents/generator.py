"""Deterministic, stdlib-only fixtures for the native document gate.

Run without arguments to regenerate this directory, or pass an output directory
for the reproducibility test. No document converters are used by this module.
"""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import sys
from typing import Any
import zipfile

FIXED_ZIP_DATE = (1980, 1, 1, 0, 0, 0)
COMMON_ORDER = [
    "Quarterly Ledger",
    "quarterly reconciliation is due Friday",
    "Résumé — naïve",
    "Alpha cell",
    "Beta cell",
]
QUERY = "quarterly reconciliation"


def _zip_bytes(entries: list[tuple[str, bytes, int]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data, compression in entries:
            info = zipfile.ZipInfo(name, date_time=FIXED_ZIP_DATE)
            info.compress_type = compression
            info.create_system = 3
            info.external_attr = 0o600 << 16
            zf.writestr(info, data)
    return buf.getvalue()


def docx_bytes() -> bytes:
    content_types = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""
    rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""
    document = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>
<w:p><w:r><w:t>Quarterly Ledger</w:t></w:r></w:p>
<w:p><w:r><w:t>The quarterly reconciliation is due Friday.</w:t></w:r></w:p>
<w:p><w:r><w:t>Résumé — naïve; Γειά.</w:t></w:r></w:p>
<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Alpha cell</w:t></w:r></w:p></w:tc>
<w:tc><w:p><w:r><w:t>Beta cell</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
</w:body></w:document>"""
    entries = [
        ("[Content_Types].xml", content_types.encode(), zipfile.ZIP_STORED),
        ("_rels/.rels", rels.encode(), zipfile.ZIP_STORED),
        ("word/document.xml", document.encode(), zipfile.ZIP_STORED),
    ]
    return _zip_bytes(entries)


def write_docx(path: str | Path) -> None:
    """Write the DOCX used by both the fixture gate and the DOCX parity slice."""
    Path(path).write_bytes(docx_bytes())


def _odt_bytes() -> bytes:
    manifest = """<?xml version="1.0" encoding="UTF-8"?>
<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2">
<manifest:file-entry manifest:full-path="/" manifest:media-type="application/vnd.oasis.opendocument.text"/>
<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>
</manifest:manifest>"""
    content = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" office:version="1.2"><office:body><office:text>
<text:h text:outline-level="1">Quarterly Ledger</text:h>
<text:p>The quarterly reconciliation is due Friday.</text:p>
<text:p>Résumé — naïve; Γειά.</text:p>
<table:table table:name="Ledger"><table:table-row>
<table:table-cell office:value-type="string" xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"><text:p>Alpha cell</text:p></table:table-cell>
<table:table-cell office:value-type="string" xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"><text:p>Beta cell</text:p></table:table-cell>
</table:table-row></table:table>
</office:text></office:body></office:document-content>"""
    return _zip_bytes([
        ("mimetype", b"application/vnd.oasis.opendocument.text", zipfile.ZIP_STORED),
        ("META-INF/manifest.xml", manifest.encode(), zipfile.ZIP_STORED),
        ("content.xml", content.encode(), zipfile.ZIP_STORED),
    ])


def _epub_bytes() -> bytes:
    container = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>
<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
</rootfiles></container>"""
    package = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="bookid" version="3.0">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="bookid">fixture-ledger</dc:identifier><dc:title>Quarterly Ledger</dc:title><dc:language>en</dc:language></metadata>
<manifest><item id="chapter" href="chapter.xhtml" media-type="application/xhtml+xml"/></manifest>
<spine><itemref idref="chapter"/></spine></package>"""
    chapter = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Quarterly Ledger</title></head><body>
<h1>Quarterly Ledger</h1><p>The quarterly reconciliation is due Friday.</p>
<p>Résumé — naïve; Γειά.</p><table><tr><td>Alpha cell</td><td>Beta cell</td></tr></table>
</body></html>"""
    return _zip_bytes([
        ("mimetype", b"application/epub+zip", zipfile.ZIP_STORED),
        ("META-INF/container.xml", container.encode(), zipfile.ZIP_STORED),
        ("OEBPS/content.opf", package.encode(), zipfile.ZIP_STORED),
        ("OEBPS/chapter.xhtml", chapter.encode(), zipfile.ZIP_STORED),
    ])


def _html_bytes() -> bytes:
    filler = "\n".join(
        f"<p>Ledger paragraph {i:02d} retains a unique searchable token token{i:02d} "
        "and enough ordinary prose to exercise paragraph chunking.</p>"
        for i in range(24)
    )
    return ("""<!doctype html><html><head><title>Quarterly Ledger</title>
<meta charset="utf-8"><body><script>hidden script token</script>
<style>hidden style token</style>
<p>The quarterly reconciliation is due Friday.
<p>Résumé — naïve; Γειά.
<table><tr><td>Alpha cell<td>Beta cell</table>
<div>Block ending</div>Trailing text must stay separate.
<dl><dt>Definition term<dd>Definition detail</dl>
""" + filler + "\n</body></html>").encode()


def _rst_bytes() -> bytes:
    filler = "\n\n".join(
        f"Ledger paragraph {i:02d} retains a unique searchable token token{i:02d} "
        "and enough ordinary prose to exercise paragraph chunking."
        for i in range(24)
    )
    return ("""Quarterly Ledger
================

The quarterly reconciliation is due Friday with an *emphasised milestone* and a
`Project link <https://example.com/quarterly>`_.

.. This is a hidden comment marker
   hidden comment continuation token

.. note::
   Note body stays searchable with résumé detail.

.. code-block:: text

   code_token_stays_searchable()

.. warning:: Same-line directive body stays searchable.

Footnote reference [1]_.

.. [1] Footnote body stays searchable.

.. _Quarterly target: https://example.com/target

Alpha cell and Beta cell remain in this ordinary text.

""" + filler + "\n").encode()


def _rtf_bytes() -> bytes:
    # RTF Unicode escapes use signed 16-bit values followed by one fallback char.
    return (b"{\\rtf1\\ansi\\deff0 Quarterly Ledger\\par "
            b"The quarterly reconciliation is due Friday.\\par "
            b"R\\u233?sum\\u233? \\u8212? na\\u239?ve; "
            b"\\u915?\\u949?\\u953?\\u940?.\\par Alpha cell and Beta cell.\\par}")


def build(root: str | Path) -> dict:
    root = Path(root)
    files = root / "files"
    files.mkdir(parents=True, exist_ok=True)
    payloads = {
        "ledger.docx": docx_bytes(),
        "ledger.odt": _odt_bytes(),
        "ledger.epub": _epub_bytes(),
        "ledger.csv": (
            "name,status,due\nQuarterly Ledger,quarterly reconciliation is due Friday,Friday\n"
            "Résumé — naïve,Alpha cell,Beta cell\n"
        ).encode(),
        "ledger.rtf": _rtf_bytes(),
        "layout.html": _html_bytes(),
        "layout.htm": _html_bytes(),
        "markup.rst": _rst_bytes(),
        "legacy.html": (
            b"<html><head><title>Legacy caf\xe9</title></head><body><p>"
            b"Invalid UTF-8 is replaced while this ordinary paragraph remains searchable."
            b"</p></body></html>"
        ),
        "raw-unicode.rtf": (
            b"{\\rtf1\\ansi Raw Caf\xc3\xa9 \\u8212? \\u915?\\u949?\\u953?\\u940? "
            b"and enough padding prose to pass the minimum gate.\\par}"
        ),
        "bom.rtf": (
            b"\xef\xbb\xbf{\\rtf1\\ansi BOM prefix with enough padding prose "
            b"to pass the minimum gate.\\par}"
        ),
        "leading-whitespace.rtf": (
            b" \n{\\rtf1\\ansi Leading whitespace with enough padding prose "
            b"to pass the minimum gate.\\par}"
        ),
        "corrupt.docx": b"This is not an OOXML zip package and must fail atomically.\n",
        "empty.html": (
            b"<html><head><script>hidden</script><style>hidden</style></head>"
            b"<body><p>   </p></body></html>"
        ),
    }
    for name, data in payloads.items():
        (files / name).write_bytes(data)

    def entry(path: str, outcome: str = "ok", **extra) -> dict:
        data = payloads[path]
        return {
            "path": f"files/{path}",
            "sha256": hashlib.sha256(data).hexdigest(),
            "outcome": outcome,
            **extra,
        }

    common: dict[str, Any] = {
        "required_in_order": COMMON_ORDER, "excluded": [],
        "retrieval_query": QUERY, "index": True, "min_chunks": 1,
    }
    fixtures = [
        entry("ledger.docx", **common),
        entry("ledger.odt", **common),
        entry("ledger.epub", **common),
        entry("ledger.csv", **common),
        entry("ledger.rtf", **common),
        entry("layout.html", required_in_order=COMMON_ORDER + [
            "Trailing text must stay separate.", "Definition term", "Definition detail",
        ], excluded=["hidden script token", "hidden style token"],
            retrieval_query="token23", index=True, min_chunks=2),
        entry("layout.htm", required_in_order=COMMON_ORDER + [
            "Trailing text must stay separate.", "Definition term", "Definition detail",
        ], excluded=["hidden script token", "hidden style token"],
            retrieval_query="token23", index=True, min_chunks=2),
        entry("markup.rst", required_in_order=[
            "Quarterly Ledger", "quarterly reconciliation is due Friday",
            "*emphasised milestone*", "https://example.com/quarterly",
            "Note body stays searchable", "code_token_stays_searchable()",
            "Same-line directive body stays searchable", "Footnote body stays searchable",
            "https://example.com/target", "Alpha cell", "Beta cell",
        ], excluded=["hidden comment marker", "hidden comment continuation token", ".. note::",
                     ".. code-block::", ".. warning::"], retrieval_query="token23", index=True, min_chunks=2),
        entry("legacy.html", required_in_order=[
            "Legacy caf", "ordinary paragraph remains searchable",
        ], excluded=[], retrieval_query="ordinary paragraph remains searchable"),
        entry("raw-unicode.rtf", "known_limitation", limitation="mojibake",
              required_in_order=["Raw CafÃ©", "Γειά"], excluded=["Raw Café"]),
        entry("bom.rtf", "corrupt", limitation="leading BOM rejected"),
        entry("leading-whitespace.rtf", "corrupt", limitation="leading whitespace rejected"),
        entry("corrupt.docx", "corrupt", atomic=True),
        entry("empty.html", "empty", atomic=True),
    ]
    manifest = {
        "format": 1,
        "generator": "generator.py",
        "decoding": "HTML/RST use UTF-8 with BOM support and replacement on invalid bytes",
        "fixtures": fixtures,
    }
    (root / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return manifest


if __name__ == "__main__":
    destination = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent
    result = build(destination)
    print(f"generated {len(result['fixtures'])} document fixtures in {destination}")
