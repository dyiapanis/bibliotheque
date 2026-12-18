"""Bibliothèque ingest: walk → parse → chunk → embed → store.

Ports the validated chunking: text = paragraphs grouped to ~1500-char blocks
(spans 0,0); srt/vtt = consecutive cues grouped to ~600-char blocks with real
[start,end] spans; images = whole file (+256px thumb); audio = 16k mono
(ffmpeg when not a 16k wav) chunked at 179,200 samples (11.2 s) with offsets.
"""
from __future__ import annotations

import base64
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from html.parser import HTMLParser

import numpy as np

from . import store
from .engine import embed_audio, embed_doc, embed_image

import email
import email.header

TEXT_EXT = {"md", "txt"}
SUBS_EXT = {"srt", "vtt"}
IMAGE_EXT = {"jpg", "jpeg", "png", "webp"}
AUDIO_EXT = {"wav", "mp3", "m4a", "ogg", "flac", "aac"}
VIDEO_EXT = {"mp4", "mov", "mkv", "webm", "avi", "m4v"}
EMAIL_MSG_EXT = {"eml"}
EMAIL_MBOX_EXT = {"mbox", "mbx"}
# Document formats through declared Python dependencies (fleet doc-RAG parity):
#   anydoc worker (core/anydoc_worker.py): docx odt epub csv rtf
#   stdlib text lanes (doc_text → _doc_text_lane): html htm / rst
#   isolated pypdf worker: pdf
DOC_ANYDOC_EXT = {"docx", "odt", "epub", "csv", "rtf"}
DOC_HTML_EXT = {"html", "htm"}
DOC_RST_EXT = {"rst"}
DOC_PDF_EXT = {"pdf"}

CHUNK_CHARS = 1500
SUBS_CHUNK_CHARS = 600
AUDIO_CHUNK = 179_200  # 11.2 s @ 16k
SR = 16_000
# ponytail: fixed 0.5 fps and a 240-frame cap — constants, no config surface.
# Upgrade path if a real corpus outgrows them: config key + scene-change sampling.
VIDEO_FPS = 0.5
VIDEO_MAX_FRAMES = 240  # ~8 min of footage fully captured at 0.5 fps
MIN_CONTENT_CHARS = 50  # rag parity: files whose extracted text is shorter are cruft


class ConverterError(RuntimeError):
    """A converter failure with a stable per-file outcome code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# rag-sources.yaml exclusions, mirrored verbatim (fleet corpus parity)
EXCLUDE_PATTERNS = (
    "*/.obsidian/*", "*/.trash/*", "*/.hub/*", "*/cache/*", "*/cache_documents/*",
    "*/agent-state-exports-flat/*", "*/.DS_Store", "*.tmp", "*.bak", "*.partial",
    "*.db", "*.db-wal", "*.db-shm", "*.enc",
)


def excluded(path: str, root: str | None = None) -> bool:
    """True when path matches the rag-sources exclusion set.

    Matched against the path RELATIVE to root: the patterns mirror
    rag-sources.yaml, where they were authored relative to a source root. Against
    an absolute path, "*/cache/*" silently ate every file under any /cache/ dir on
    the host. Separators are normalised both ways for Windows walks, and each
    pattern is also tried with its leading "*/" stripped so root-level hits
    (.DS_Store, cache/x) still match.
    """
    from fnmatch import fnmatch
    p = path.replace("\\", "/")
    if root:
        try:
            p = os.path.relpath(path, root).replace("\\", "/")
        except ValueError:  # different drives on Windows
            pass
    for pat in EXCLUDE_PATTERNS:
        if fnmatch(p, pat) or fnmatch(p, pat[2:] if pat.startswith("*/") else pat):
            return True
    return False


def ext_of(path: str) -> str:
    return os.path.splitext(path)[1].lower().lstrip(".")


def kind_of(path: str) -> str | None:
    e = ext_of(path)
    if e in TEXT_EXT or e in SUBS_EXT or e in DOC_ANYDOC_EXT or e in DOC_HTML_EXT \
            or e in DOC_RST_EXT or e in DOC_PDF_EXT or e in EMAIL_MSG_EXT or e in EMAIL_MBOX_EXT:
        return "text"
    if e in IMAGE_EXT:
        return "image"
    if e in AUDIO_EXT:
        return "audio"
    if e in VIDEO_EXT:
        return "video"
    return None


# ---------------------------------------------------------------- email text
MAX_EMAIL_TITLE = 200
_MAILDIR_SKIP_TAGS = ("script", "style", "head")
_MAILDIR_BLOCK_TAGS = ("div", "br", "p", "li", "tr", "table", "h1", "h2", "h3", "h4")
# Document profile (.html/.htm files). Only script/style are skipped: title and
# other head text must survive even when the optional </head> tag is omitted.
_DOCUMENT_HTML_SKIP_TAGS = ("script", "style")
_DOCUMENT_HTML_BLOCK_TAGS = (
    "address", "article", "aside", "blockquote", "body", "br", "caption",
    "details", "dialog", "div", "dl", "fieldset", "figcaption", "figure",
    "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "head", "header",
    "hgroup", "hr", "legend", "li", "main", "nav", "ol", "p", "pre",
    "section", "summary", "table", "tbody", "tfoot", "thead", "title", "tr", "ul",
)
_DOCUMENT_HTML_SPACE_TAGS = ("td", "th", "dt", "dd")


class _HTMLStrip(HTMLParser):
    """Small HTML text parser with byte-compatible mail defaults.

    Document callers may supply skip/block tuples, blank-line block separators,
    closing-tag separators, and cell/definition tags that need only spaces.
    """

    def __init__(self, *, skip_tags=_MAILDIR_SKIP_TAGS,
                 block_tags=_MAILDIR_BLOCK_TAGS, block_separator="\n",
                 close_blocks=False, space_tags=()):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self._skip = 0
        self.skip_tags = skip_tags
        self.block_tags = block_tags
        self.block_separator = block_separator
        self.close_blocks = close_blocks
        self.space_tags = space_tags

    def handle_starttag(self, tag, attrs):
        if tag in self.skip_tags:
            self._skip += 1
        elif tag in self.block_tags:
            self.out.append(self.block_separator)
        elif tag in self.space_tags:
            self.out.append(" ")

    def handle_endtag(self, tag):
        if tag in self.skip_tags:
            if self._skip:
                self._skip -= 1
        elif tag in self.block_tags and self.close_blocks:
            self.out.append(self.block_separator)
        elif tag in self.space_tags:
            self.out.append(" ")

    def handle_data(self, data):
        if not self._skip:
            self.out.append(data)


def _doc_ws(text: str) -> str:
    """Collapse source whitespace while retaining paragraph boundaries."""
    return re.sub(
        r"\s+", lambda m: "\n\n" if m.group().count("\n") >= 2 else " ", text
    ).strip()


def _html_text(s: str) -> str:
    """Extract HTML without glue at paragraphs, cells, or closed blocks."""
    p = _HTMLStrip(
        skip_tags=_DOCUMENT_HTML_SKIP_TAGS,
        block_tags=_DOCUMENT_HTML_BLOCK_TAGS,
        block_separator="\n\n",
        close_blocks=True,
        space_tags=_DOCUMENT_HTML_SPACE_TAGS,
    )
    p.feed(s)
    p.close()
    return _doc_ws("".join(p.out))


_RST_ADORNMENT = re.compile(r"^([-=~^\"'`_+*#:.])\1+$")
_RST_DIRECTIVE = re.compile(
    r"\.\.\s+(?:\|[^|\n]+\|\s+)?[A-Za-z][A-Za-z0-9_+-]*::(?:\s+(.*))?$"
)
_RST_TARGET = re.compile(r"\.\.\s+_[^:]+:\s*\S+")
_RST_FOOTNOTE = re.compile(r"\.\.\s+\[[^]\n]+\]\s+(\S.*)$")


def _rst_text(s: str) -> str:
    """Keep RST prose and inline markup; drop comments and directive markers.

    Same-line and indented directive bodies (including notes and code), plus
    footnote/citation text, stay searchable. Explicit hyperlink targets stay
    as well; other explicit-markup forms remain a lightweight-parser shortcut.
    """
    out: list[str] = []
    comment = -1  # indentation of the comment marker being skipped; -1 = none
    for line in s.splitlines():
        t = line.strip()
        indent = len(line) - len(line.lstrip())
        if comment >= 0:
            if not t:
                out.append("")
                continue
            if indent > comment:
                continue
            comment = -1
        if t == ".." or t.startswith(".. "):
            directive = _RST_DIRECTIVE.match(t)
            if directive:
                if directive.group(1):
                    out.append(directive.group(1))
                continue
            if _RST_TARGET.match(t):
                out.append(line)
                continue
            footnote = _RST_FOOTNOTE.match(t)
            if footnote:
                out.append(footnote.group(1))
                continue
            comment = indent
            continue
        out.append("" if _RST_ADORNMENT.match(t) else line)
    return _doc_ws("\n".join(out))


def _email_hdr(msg, name: str) -> str:
    raw = msg.get(name)
    if not raw:
        return ""
    try:
        parts = email.header.decode_header(str(raw))
        val = " ".join(
            b.decode(cs or "utf-8", errors="replace") if isinstance(b, bytes) else b
            for b, cs in parts
        )
    except Exception:
        val = str(raw)
    return re.sub(r"\s+", " ", val).strip()


def _email_body(msg) -> str:
    """First text/plain part; else first text/html stripped; attachments skipped."""
    plain = html = None
    for part in msg.walk():
        if part.is_multipart() or part.get_filename():
            continue
        payload = part.get_payload(decode=True)
        if payload is None:
            continue
        ct = part.get_content_type()
        cs = part.get_content_charset() or "utf-8"
        try:
            s = payload.decode(cs, errors="replace")
        except LookupError:
            s = payload.decode("utf-8", errors="replace")
        if ct == "text/plain" and plain is None and s.strip():
            plain = s
        elif ct == "text/html" and html is None and s.strip():
            html = s
    if plain:
        return plain.strip()
    if not html:
        return ""
    p = _HTMLStrip()
    try:
        p.feed(html)
        p.close()
        text = "".join(p.out)
    except Exception:
        return html
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _email_block(msg) -> str:
    atts = []
    for p in msg.walk():
        fn = p.get_filename()
        if fn and fn not in atts:
            atts.append(fn)
    title = " — ".join(x for x in (_email_hdr(msg, "Subject"),
                                   _email_hdr(msg, "From"),
                                   _email_hdr(msg, "Date")) if x)
    if atts:
        title += f" [{', '.join(atts)}{'…' if len(atts) == 5 else ''}]"
    title = title[:MAX_EMAIL_TITLE]
    body = _email_body(msg)
    if not body and not title:
        return ""
    return f"(mail) {title}\n\n{body}" if title else body


def email_text(path: str) -> str:
    """Extract an email archive file into text. mbox = whole-file document;
    appending mail re-extracts everything (fingerprint is per file)."""
    if ext_of(path) in EMAIL_MBOX_EXT:
        import mailbox
        box = mailbox.mbox(path)
        try:
            blocks = [b for b in (_email_block(m) for m in box) if b]
        finally:
            box.close()
        return "\n\n".join(blocks)
    with open(path, "rb") as fh:
        return _email_block(email.message_from_bytes(fh.read()))


def maildir_child(dirpath: str) -> bool:
    """Extensionless files under a Maildir's cur/ or new/ are messages."""
    if os.path.basename(dirpath) not in ("cur", "new"):
        return False
    return os.path.isdir(os.path.join(os.path.dirname(dirpath), "tmp"))


def _converter_path(name: str) -> str:
    """Return FFmpeg from its declared wheel, never an ambient PATH lookup."""
    if name != "ffmpeg":
        raise ValueError(f"unknown converter: {name}")
    try:
        import imageio_ffmpeg
        path = imageio_ffmpeg.get_ffmpeg_exe()
        bundle_dir = os.path.join(
            os.path.dirname(os.path.realpath(imageio_ffmpeg.__file__)), "binaries")
        candidates = [path] if path else []
        for candidate in candidates:
            candidate = os.path.realpath(candidate)
            try:
                contained = os.path.commonpath([candidate, bundle_dir]) == bundle_dir
            except ValueError:  # different Windows drives
                contained = False
            if contained and os.path.isfile(candidate):
                return candidate
        raise OSError("resolved converter is outside its bundled package")
    except Exception as ex:
        raise ConverterError(
            "converter_unavailable", f"ffmpeg bundled binary unavailable: {ex}") from ex


def _converter_env(path: str) -> dict | None:
    """Bundled ffmpeg runs clean without ambient env; Windows still needs loader paths."""
    try:
        if path != _converter_path("ffmpeg"):
            return None
    except ConverterError:
        return None
    keys = ("PATH", "SYSTEMROOT", "WINDIR", "SYSTEM32", "COMSPEC", "PATHEXT",
            "TMP", "TEMP", "HOME", "USERPROFILE", "SYSTEMDRIVE")
    return {k: os.environ[k] for k in keys if k in os.environ}


def _run_converter(args, **kwargs):
    """Keep exec failures distinct from malformed converter input/output."""
    kwargs.setdefault("env", _converter_env(args[0]))
    try:
        return subprocess.run(args, **kwargs)
    except OSError as ex:
        raise ConverterError(
            "converter_unavailable", f"could not execute {args[0]}: {ex}") from ex


def _doc_text_lane(path: str) -> str:
    """Decode HTML/RST as UTF-8 (BOM tolerated), replacing invalid bytes."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
        # ISO 32000 permits the header within the first 1024 bytes. Renamed
        # PDFs belong to the pypdf lane, not the stdlib markup readers.
        if b"%PDF-" in raw[:1024]:
            raise ConverterError("corrupt_format", "PDF signature rejected by markup reader")
        source = raw.decode("utf-8-sig", errors="replace")
    except OSError as ex:
        raise ConverterError("read_error", f"could not read {path}: {ex}") from ex
    return _html_text(source) if ext_of(path) in DOC_HTML_EXT else _rst_text(source)


def _anydoc_text(path: str) -> str:
    """Run anydoc out of process so conversion failures stay per-file."""
    worker = os.path.join(os.path.dirname(__file__), "anydoc_worker.py")
    try:
        r = subprocess.run([sys.executable, worker, path],
                           capture_output=True, timeout=120)
    except subprocess.TimeoutExpired as ex:
        raise ConverterError("timeout", "anydoc extraction exceeded 120s") from ex
    except OSError as ex:
        raise ConverterError("converter_unavailable", f"could not execute anydoc worker: {ex}") from ex
    if r.stdout.startswith(b"PK\x03\x04") or b"\x00" in r.stdout:
        raise ConverterError("corrupt_format", "anydoc worker emitted binary output")
    detail = r.stderr.decode("utf-8", "replace").strip()[:200]
    if r.returncode == 1:
        raise ConverterError("corrupt_format", detail or "anydoc conversion failed")
    if r.returncode == 2:
        raise ConverterError("converter_unavailable", detail or "anydoc import failed")
    if r.returncode == 3:
        raise ConverterError("read_error", detail or "anydoc could not read the document")
    if r.returncode != 0:
        raise ConverterError(
            "read_error", detail or f"anydoc worker terminated with status {r.returncode}")
    try:
        return r.stdout.decode("utf-8")
    except UnicodeDecodeError as ex:
        raise ConverterError("corrupt_format", "anydoc worker emitted invalid UTF-8") from ex


def doc_text(path: str) -> str:
    """Extract a document through pypdf, anydoc, or the stdlib markup lanes.

    Returns "" when extraction yields nothing (caller records `empty`).
    Raises ConverterError with a stable outcome code on failure.
    """
    e = ext_of(path)
    if e in DOC_PDF_EXT:
        worker = os.path.join(os.path.dirname(__file__), "pdf_worker.py")
        try:
            r = _run_converter([sys.executable, worker, path],
                               capture_output=True, timeout=120)
        except subprocess.TimeoutExpired as ex:
            raise ConverterError("timeout", "pdf extraction exceeded 120s") from ex
        if r.returncode == 2:
            raise ConverterError(
                "converter_unavailable", r.stderr.decode("utf-8", "replace").strip()[:200])
        if r.returncode == 3 or r.returncode < 0:
            raise ConverterError(
                "read_error", r.stderr.decode("utf-8", "replace").strip()[:200]
                or f"pdf worker terminated with status {r.returncode}")
        if r.returncode != 0:
            raise ConverterError(
                "corrupt_format", r.stderr.decode("utf-8", "replace").strip()[:200])
        try:
            text = r.stdout.decode("utf-8")
        except UnicodeDecodeError as ex:
            raise ConverterError("corrupt_format", "pdf worker emitted invalid UTF-8") from ex
        return text
    if e in DOC_ANYDOC_EXT:
        return _anydoc_text(path)
    if e in DOC_HTML_EXT or e in DOC_RST_EXT:
        return _doc_text_lane(path)
    return ""


def text_chunks(s: str) -> list[tuple[float, float, str]]:
    """Paragraph blocks (~1500 chars) with real char offsets [start, end) in s.

    A single paragraph longer than CHUNK_CHARS is split on whitespace
    boundaries — otherwise a no-paragraph-break file (csv/plain dumps)
    yields one giant chunk and the embedder sees an unbounded sequence."""
    out: list[tuple[float, float, str]] = []
    buf, buf_start, buf_end = "", None, 0
    pos = 0
    for p in s.split("\n\n"):
        start = s.find(p, pos)
        if start >= 0:
            pos = start  # paragraphs are non-overlapping in order
        t = p.strip()
        if not t:
            continue
        if len(t) > CHUNK_CHARS:  # split the oversized paragraph itself
            off = start if start >= 0 else pos
            words = t.split(" ")
            sub = ""
            sub_start = off
            for w in words:
                if sub and len(sub) + len(w) + 1 > CHUNK_CHARS:
                    out.append((float(sub_start), float(sub_start + len(sub)), sub))
                    sub_start = sub_start + len(sub) + 1  # skip the joining space
                    sub = ""
                sub = w if not sub else sub + " " + w
            if sub:
                out.append((float(sub_start), float(sub_start + len(sub)), sub))
            continue
        if buf and len(buf) + len(t) > CHUNK_CHARS:
            assert buf_start is not None
            out.append((float(buf_start), float(buf_end), buf))
            buf, buf_start = "", None
        if buf:
            buf += "\n\n" + t
        else:
            buf, buf_start = t, start
        buf_end = start + len(t)
    if buf:
        assert buf_start is not None
        out.append((float(buf_start), float(buf_end), buf))
    return out


def _parse_ts(t: str) -> float | None:
    """'00:01:23,400' | '00:01:23.400' | '01:23.4' → seconds."""
    t = t.replace(",", ".")
    m = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", t)]
    if len(m) >= 3:
        return m[0] * 3600 + m[1] * 60 + m[2]
    if len(m) == 2:
        return m[0] * 60 + m[1]
    return m[0] if m else None


def subs_chunks(s: str) -> list[tuple[float, float, str]]:
    out: list[tuple[float, float, str]] = []
    cur, cur_start, cur_end = "", None, 0.0
    for block in s.split("\n\n"):
        text: list[str] = []
        start = None
        end = 0.0
        for line in block.splitlines():
            if "-->" in line:
                parts = line.split("-->")
                st, en = _parse_ts(parts[0]), _parse_ts(parts[-1])
                if st is not None and en is not None:
                    start = start if start is not None else st
                    end = en
            elif start is not None and line.strip():
                text.append(line.strip())
        if start is None or not text:
            continue
        t = "\n".join(text)
        if cur and len(cur) + len(t) > SUBS_CHUNK_CHARS:
            out.append((cur_start, cur_end, cur))
            cur, cur_start = "", None
        if cur:
            cur += "\n"
        cur += t
        cur_start = cur_start if cur_start is not None else start
        cur_end = end
    if cur:
        out.append((cur_start, cur_end, cur))
    return out


def wav16_mono(path: str) -> np.ndarray:
    """16k mono f32. Direct wave read when already 16k mono; else ffmpeg."""
    e = ext_of(path)
    if e == "wav":
        with wave.open(path, "rb") as w:
            sr, n, ch, sw = w.getframerate(), w.getnframes(), w.getnchannels(), w.getsampwidth()
            sw_ok = sw == 2  # only 16-bit pcm reads as int16; anything else → ffmpeg
            if sw_ok:
                data = np.frombuffer(w.readframes(n), dtype=np.int16).astype(np.float32) / 32768.0
            else:
                data = None
        if data is not None and sr == SR and ch == 1:
            return data
    ffmpeg = _converter_path("ffmpeg")
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False, dir=cache_dir()) as f:
        tmp = f.name
    try:
        _run_converter(
            [ffmpeg, "-y", "-v", "error", "-i", path, "-ac", "1", "-ar", str(SR),
             "-acodec", "pcm_s16le", tmp],
            check=True, capture_output=True, timeout=1200,
        )
        with wave.open(tmp, "rb") as w:
            n = w.getnframes()
            data = np.frombuffer(w.readframes(n), dtype=np.int16).astype(np.float32) / 32768.0
        return data
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _audio_rows(path: str, uri: str) -> list[dict]:
    """The audio track of any ffmpeg-decodable file, chunked at 11.2 s with spans.

    Raises ValueError when the decoded track is below 0.1 s (caller decides
    whether that is a skip (pure audio file) or ignorable (video frames remain))."""
    data = wav16_mono(path)
    if len(data) < SR // 10:
        raise ValueError("audio track below 0.1 s")
    base = os.path.basename(path)
    rows = []
    for i in range(0, len(data), AUDIO_CHUNK):
        seg = data[i:i + AUDIO_CHUNK]
        if len(seg) < SR // 10:
            break
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False, dir=cache_dir()) as f:
            tmp = f.name
        try:
            with wave.open(tmp, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(SR)
                w.writeframes((np.clip(seg, -1, 1) * 32767).astype("<i2").tobytes())
            start = i / SR
            end = start + len(seg) / SR
            rows.append({"uri": uri, "kind": "audio", "span_start": start, "span_end": end,
                         "snippet": f"{base} [{start:.1f}-{end:.1f}s]",
                         "vec": embed_audio(tmp), "thumb": None})
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    return rows


def _video_frames(path: str, uri: str) -> tuple[list[dict], list[dict]]:
    """ffmpeg-sampled frames → image-lane rows with timestamps and thumbnails.

    fps filter re-stamps output frames, so frame i sits at t = i / VIDEO_FPS.
    Returns (rows, warnings) — warnings holds a frame_cap entry when the cap cut
    sampling short."""
    ffmpeg = _converter_path("ffmpeg")
    out = tempfile.mkdtemp(dir=cache_dir())
    period = 1.0 / VIDEO_FPS
    try:
        # MJPEG is full-range: convert camera YUV explicitly, preserving colour.
        _run_converter(
            [ffmpeg, "-y", "-v", "error", "-i", path,
             "-vf", f"fps={VIDEO_FPS:g},scale=512:-2:out_range=full,format=yuvj420p",
             "-frames:v", str(VIDEO_MAX_FRAMES),  # cap decode+disk, not just embedding
             os.path.join(out, "%05d.jpg")],
            check=True, capture_output=True, timeout=1200,
        )
        if not os.listdir(out):
            # A clip shorter than one sampling interval still has a useful first
            # frame, even though no periodic sample is due.
            _run_converter(
                [ffmpeg, "-y", "-v", "error", "-i", path,
                 "-vf", "scale=512:-2:out_range=full,format=yuvj420p",
                 "-frames:v", "1", os.path.join(out, "%05d.jpg")],
                check=True, capture_output=True, timeout=1200,
            )
        base = os.path.basename(path)
        rows, warns = [], []
        for i, fn in enumerate(sorted(os.listdir(out))):  # %05d → chronological
            if i >= VIDEO_MAX_FRAMES:  # unreachable under -frames:v; belt and braces
                break
            fp = os.path.join(out, fn)
            thumb = thumb256(fp)
            if thumb is None:
                continue
            t = i * period
            rows.append({"uri": uri, "kind": "video", "span_start": t, "span_end": t + period,
                         "snippet": f"{base} frame [{t:.1f}s]",
                         "vec": embed_image(fp), "thumb": thumb})
        if len(rows) >= VIDEO_MAX_FRAMES:  # -frames:v stopped sampling == cap reached
            warns.append({"uri": path, "code": "frame_cap", "detail":
                          f"first {VIDEO_MAX_FRAMES} frames indexed at {VIDEO_FPS:g} fps"})
        return rows, warns
    finally:
        shutil.rmtree(out, ignore_errors=True)


def thumb256(path: str) -> bytes | None:
    from PIL import Image
    try:
        img = Image.open(path).convert("RGB")
        img.thumbnail((256, 256))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    except Exception:
        return None


def cache_dir() -> str:
    d = os.path.expanduser("~/.cache/bibliotheque")
    os.makedirs(d, exist_ok=True)
    return d


def _fingerprint(path: str) -> str:
    """mtime+size signature for incremental skip (no content reads)."""
    try:
        st = os.stat(path)
        return f"{int(st.st_mtime_ns)}:{st.st_size}"
    except OSError:
        return ""


def index_file(c, path: str, incremental: bool = True,
               ext: str | None = None) -> tuple[int, list[dict]]:
    """Index one file into the corpus. Returns (rows_added, skipped[entries]);
    rows_added == -1 means unchanged-since-last-ingest (incremental skip).
    ext override exists for Maildir messages — cur/new children are
    extensionless, callers pass 'eml' so ext_of() doesn't bounce them."""
    e = ext or ext_of(path)
    kind = "text" if ext else kind_of(path)
    if kind is None:
        return 0, [{"uri": path, "code": "unsupported_ext"}]
    uri = os.path.abspath(path)
    if incremental:
        fp = _fingerprint(path)
        row = c.execute("SELECT fp FROM fingerprints WHERE uri = ?", (uri,)).fetchone()
        if row and fp and row[0] == fp:
            return -1, []  # unchanged since last ingest — skip, no re-embed
    rows: list[dict] = []
    extra_skips: list[dict] = []  # non-fatal warnings on a successfully indexed file (frame_cap)
    try:
        if e in SUBS_EXT or e in TEXT_EXT or e in EMAIL_MSG_EXT or e in EMAIL_MBOX_EXT:
            size = os.path.getsize(path)
            if size > 50 * 1024 * 1024:  # ponytail: plain-text >50MB = OOM bait; skip, don't read
                return 0, [{"uri": path, "code": "too_large", "size": size}]
        if e in SUBS_EXT:
            with open(path, encoding="utf-8", errors="replace") as f:
                chunks = subs_chunks(f.read())
            if not chunks:
                return 0, [{"uri": path, "code": "empty"}]
            for s, e2, text in chunks:
                rows.append({"uri": uri, "kind": "text", "span_start": s, "span_end": e2,
                             "snippet": text, "vec": embed_doc(text), "thumb": None})
        elif e in TEXT_EXT or e in DOC_ANYDOC_EXT or e in DOC_HTML_EXT or e in DOC_RST_EXT \
                or e in DOC_PDF_EXT or e in EMAIL_MSG_EXT or e in EMAIL_MBOX_EXT:
            if e in EMAIL_MSG_EXT or e in EMAIL_MBOX_EXT:
                raw = email_text(path)
            elif e in TEXT_EXT:
                with open(path, encoding="utf-8", errors="replace") as f:
                    raw = f.read()
            else:
                raw = doc_text(path)
            if len(raw) < MIN_CONTENT_CHARS:
                return 0, [{"uri": path, "code": "empty"}]  # rag parity: min_content_chars
            chunks = text_chunks(raw)
            if not chunks:
                return 0, [{"uri": path, "code": "empty"}]
            for s, e2, text in chunks:
                rows.append({"uri": uri, "kind": "text", "span_start": s, "span_end": e2,
                             "snippet": text, "vec": embed_doc(text), "thumb": None})
        elif kind == "image":
            thumb = thumb256(path)
            if thumb is None:
                return 0, [{"uri": path, "code": "corrupt_format"}]
            rows.append({"uri": uri, "kind": "image", "span_start": 0.0, "span_end": 0.0,
                         "snippet": os.path.basename(path), "vec": embed_image(path),
                         "thumb": thumb})
        elif kind == "audio":
            try:
                rows.extend(_audio_rows(path, uri))
            except ValueError:
                return 0, [{"uri": path, "code": "empty"}]
        else:  # kind == "video": sampled frames + audio track (absent track → frames only)
            frame_rows, extra_skips = _video_frames(path, uri)
            rows.extend(frame_rows)
            try:
                rows.extend(_audio_rows(path, uri))
            except (ValueError, subprocess.CalledProcessError):
                pass  # no/undecodable audio stream in the container — frames cover the file
                # (embedder/model failures are RuntimeError/TimeoutExpired: they propagate
                # so the whole file fails loudly and re-ingests after the infra heals)
    except ConverterError as ex:
        return 0, [{"uri": path, "code": ex.code, "detail": str(ex)[:200]}]
    except ImportError as ex:
        # Engine deps gone (no torch/torchvision, stale model cache): every file
        # fails identically, so it gets its own code — the nightly lane has to
        # fail loudly rather than report success with added=0.
        return 0, [{"uri": path, "code": "engine_unavailable", "detail": str(ex)[:200]}]
    except Exception as ex:
        code = "corrupt_format" if "decode" in str(ex).lower() or "wave" in str(ex).lower() else "read_error"
        return 0, [{"uri": path, "code": code, "detail": str(ex)[:200]}]
    if not rows:
        return 0, [{"uri": path, "code": "empty"}]
    # Label row: filename + parent dir as its own embedded text row, so exact
    # producer-label lookups ("C6", "narration_take3") resolve in BOTH lanes
    # (dogfood structural miss). span_start=-1 avoids collision w/ content spans.
    label_rows_kind = rows[0]["kind"] if rows else "text"  # label rides the file's kind: kind=audio filters include it
    label = f"{os.path.basename(path)} — {os.path.basename(os.path.dirname(path))}"
    rows.append({"uri": uri, "kind": label_rows_kind, "span_start": -1.0, "span_end": -1.0,
                 "snippet": label, "vec": embed_doc(label), "thumb": None})
    store.upsert_uri(c, uri, rows, fp=_fingerprint(path))
    return len(rows), extra_skips


def reap_missing(c, d: str) -> list[str]:
    """Delete index rows for local files under d that no longer exist.

    Removing a file (or a whole source directory) used to leave its chunks and
    FTS rows behind forever, so search kept surfacing documents that were gone.
    Only absolute local paths are considered — remote URIs (pcloud://, notion://,
    https://) are not filesystem paths and must never be reaped here.
    """
    base = os.path.abspath(d)
    gone = []
    for (uri,) in c.execute("SELECT DISTINCT uri FROM assets"):
        if not os.path.isabs(uri):
            continue
        if uri != base and not uri.startswith(base + os.sep):
            continue
        if not os.path.exists(uri):
            gone.append(uri)
    for uri in gone:
        c.execute("DELETE FROM assets WHERE uri = ?", (uri,))
        c.execute("DELETE FROM kw_fts WHERE uri = ?", (uri,))
        c.execute("DELETE FROM fingerprints WHERE uri = ?", (uri,))
    if gone:
        c.commit()
    return gone


def index_dir(c, d: str, incremental: bool = True) -> dict:
    """Walk d, index every supported file. Per-file errors collected, never fatal."""
    processed = skipped = added = unchanged = warned = 0
    converter_unavailable = 0
    skip_entries: list[dict] = []
    for dirpath, dirnames, filenames in os.walk(d, followlinks=False):  # explicit: no symlink loops
        dirnames[:] = sorted(x for x in dirnames if not x.startswith("."))
        for fn in sorted(filenames):
            p = os.path.join(dirpath, fn)
            mchild = maildir_child(dirpath) and not fn.startswith(".")
            if kind_of(p) is None and not mchild:
                continue
            if excluded(p, d):
                continue
            n, skip = index_file(c, p, incremental=incremental,
                                 ext="eml" if mchild else None)
            converter_unavailable += sum(
                entry.get("code") == "converter_unavailable" for entry in skip)
            if n == -1:
                unchanged += 1
            else:
                if n:
                    added += n
                    processed += 1
                    if skip:
                        warned += 1
                elif skip:
                    skipped += 1
                # warnings ride on a successful index (video frame_cap) — visible in
                # the detail list and counted in skips_total, but not "skipped" files
                skip_entries.extend(skip)
    # counts and lists must never disagree: the first 20 ride along, the totals
    # say whether anything was cut (a consumer printing only the list under-
    # reports skips, which is how 49 skips read as 20 in build.log).
    reaped = reap_missing(c, d)
    return {"processed": processed, "added": added, "skipped": skipped,
            "unchanged": unchanged, "skipped_detail": skip_entries[:20],
            "skips_total": skipped + warned, "warnings": warned,
            "skips_truncated": skipped + warned > 20,
            "converter_unavailable": converter_unavailable,
            "reaped": len(reaped), "reaped_uris": reaped[:20]}