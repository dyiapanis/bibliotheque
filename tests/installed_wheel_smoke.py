"""Smoke the installed wheel with no ambient converter on PATH.

Run from a checkout after installing the built wheel:
    python -I tests/installed_wheel_smoke.py
"""
import importlib.metadata
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from PIL import Image

from bibliotheque.core import ingest

REPO = Path(__file__).resolve().parents[1]
installed = Path(ingest.__file__).resolve()
assert not installed.is_relative_to(REPO), installed
assert importlib.metadata.version("firecrawl-anydoc").startswith("0.2.")
assert all(shutil.which(tool) is None for tool in ("ffmpeg", "pandoc", "pdftotext"))

pdf = REPO / "tests" / "fixtures" / "pdf" / "fixtures" / "text-basic.pdf"
text = ingest.doc_text(str(pdf))
assert text.strip(), "installed-wheel PDF extraction returned empty text"
assert not any(char in text for char in ("\ufffd", "\ufffe", "\uffff"))

with tempfile.TemporaryDirectory(prefix="bibliotheque-wheel-smoke-") as tmp:
    root = Path(tmp)
    docx = root / "ledger.docx"
    docx.write_bytes((REPO / "tests" / "fixtures" / "documents" / "files" / "ledger.docx").read_bytes())
    assert not docx.is_relative_to(REPO)
    document = ingest.doc_text(str(docx))
    assert "quarterly reconciliation is due Friday" in document
    assert "Résumé — naïve" in document and "Γειά" in document

    rst = root / "unicode.rst"
    rst.write_text("Résumé — naïve\n\nΓειά\n", encoding="utf-8")
    rendered = ingest.doc_text(str(rst))
    assert "Résumé — naïve" in rendered and "Γειά" in rendered, repr(rendered)

    ffmpeg = ingest._converter_path("ffmpeg")
    mp3 = root / "tone.mp3"
    ingest._run_converter(
        [ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i",
         "sine=frequency=1000:duration=0.25", "-ac", "1", "-ar", "16000", str(mp3)],
        check=True, capture_output=True, timeout=30,
    )
    samples = ingest.wav16_mono(str(mp3))
    assert 3900 <= len(samples) <= 4100, len(samples)

    video = root / "short.mp4"
    ingest._run_converter(
        [ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i",
         "color=c=blue:s=64x64:d=0.6:r=5", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", str(video)],
        check=True, capture_output=True, timeout=30,
    )
    ingest.embed_image = lambda path: [0.0] * 768
    frames, warnings = ingest._video_frames(str(video), "file:///short.mp4")
    assert len(frames) == 1 and frames[0]["thumb"] and not warnings, (len(frames), warnings)
    with Image.open(io.BytesIO(frames[0]["thumb"])) as image:
        rgb = image.convert("RGB").getpixel((0, 0))
    assert rgb[0] < 8 and rgb[1] < 8 and rgb[2] > 245, rgb

print(json.dumps({
    "package": str(installed.parent.parent),
    "bibliotheque": importlib.metadata.version("bibliotheque"),
    "firecrawl-anydoc": importlib.metadata.version("firecrawl-anydoc"),
    "docx_chars": len(document),
    "pdf_chars": len(text),
    "audio_samples": len(samples),
    "video_frames": len(frames),
    "video_rgb": rgb,
    "path": os.environ.get("PATH"),
}, ensure_ascii=False, indent=2))
