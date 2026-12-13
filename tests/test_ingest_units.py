#!/usr/bin/env python3
"""P2 unit tests: chunk ports, store integrity, adapter discovery. No model needed.

Direct-run: python3 tests/test_ingest_units.py (exit 0 = all pass).
Adapted from the independent reviewer's probes (review_bibliotheque/probe.py).
"""
import json
import os
import shutil
import subprocess
import sys
import sysconfig
try:  # pre-bind venv copies before engine prepends ~/pylibs2 (fleet env only)
    import regex  # noqa: F401
    import PIL  # noqa: F401 — pylibs2/PIL is a broken shadow (no _imaging)
except ImportError:  # clean envs (CI) have no pylibs2 shadow to guard against
    pass
import tempfile
import wave
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import ingest, store, tools  # noqa: E402  (P3 package layout: core/, adapters/, scripts/)

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASSED = FAILED = 0


def check(name: str, cond: bool, detail: str = ""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"PASS {name}")
    else:
        FAILED += 1
        print(f"FAIL {name}  {detail}")


def main() -> int:
    # OOM regression (2026-10-19 fleet incident): a no-paragraph-break file
    # (81KB calibre csv) produced ONE giant chunk → unbounded token sequence →
    # 12GB attention blowup. Both layers must hold: chunker splits oversized
    # paragraphs; engine caps tokens at MAX_TOK.
    from core import engine  # numpy-only usage; no model load needed for the cap
    giant = "word " * 20000  # 100KB single paragraph, no \n\n
    chunks = ingest.text_chunks(giant)
    check("oversized paragraph splits into many chunks", len(chunks) > 10, f"{len(chunks)} chunks")
    check("every chunk within chunk budget", all(len(c[2]) <= ingest.CHUNK_CHARS + 1200 for c in chunks),
          f"max len {max(len(c[2]) for c in chunks)}")
    joined = " ".join(c[2] for c in chunks)
    check("chunks reconstruct the text losslessly", joined == giant.strip(), f"{len(joined)} vs {len(giant.strip())}")
    feeds = {"input_ids": np.arange(50000).reshape(1, -1), "attention_mask": np.ones((1, 50000))}
    capped = engine._cap_tokens(feeds)
    check("token cap slices to MAX_TOK", capped["input_ids"].shape == (1, engine.MAX_TOK)
          and capped["attention_mask"].shape == (1, engine.MAX_TOK), str(capped["input_ids"].shape))
    small = engine._cap_tokens({"input_ids": np.zeros((1, 5))})
    check("token cap leaves short inputs alone", small["input_ids"].shape == (1, 5), str(small["input_ids"].shape))

    tmp = tempfile.mkdtemp(prefix="mrtest-")
    try:
        # Declared wheels and the anydoc child work without ambient PATH tools.
        docx_fixture = os.path.join(
            REPO, "tests", "fixtures", "documents", "files", "ledger.docx")
        with mock.patch.dict(os.environ, {"PATH": os.path.join(tmp, "no-system-tools")}):
            ffmpeg = ingest._converter_path("ffmpeg")
            ff = subprocess.run([ffmpeg, "-version"], capture_output=True, timeout=30)
            anydoc_unicode = ingest.doc_text(docx_fixture)
        purelib = os.path.realpath(sysconfig.get_paths()["purelib"])
        contained = os.path.commonpath([os.path.realpath(ffmpeg), purelib]) == purelib
        check("bundled FFmpeg executes without PATH",
              ff.returncode == 0 and contained and os.path.isfile(ffmpeg),
              f"ffmpeg={ffmpeg} rc={ff.returncode}")
        check("anydoc child extracts Unicode without PATH",
              "Résumé — naïve" in anydoc_unicode and "Γειά" in anydoc_unicode,
              repr(anydoc_unicode))
        for unknown in ("unknown", "pandoc"):
            try:
                ingest._converter_path(unknown)
                unknown_value_error = False
            except ValueError:
                unknown_value_error = True
            check(f"removed/unknown converter {unknown} is a programming error", unknown_value_error)

        import imageio_ffmpeg
        with mock.patch.object(imageio_ffmpeg, "get_ffmpeg_exe", return_value=sys.executable):
            try:
                ingest._converter_path("ffmpeg")
                external_ffmpeg_code = "no error"
            except ingest.ConverterError as ex:
                external_ffmpeg_code = ex.code
        check("FFmpeg helper cannot escape its bundled package",
              external_ffmpeg_code == "converter_unavailable", external_ffmpeg_code)

        win_pkg = os.path.join(tmp, "win-imageio-ffmpeg")
        win_files = os.path.join(win_pkg, "binaries")
        os.makedirs(win_files)
        win_exe = os.path.join(win_files, "ffmpeg-win.exe")
        open(win_exe, "wb").write(b"Windows executable placeholder")
        with mock.patch.object(imageio_ffmpeg, "__file__", os.path.join(win_pkg, "__init__.py")), \
                mock.patch.object(imageio_ffmpeg, "get_ffmpeg_exe", return_value=win_exe), \
                mock.patch.object(ingest.os, "name", "nt"):
            resolved_win = ingest._converter_path("ffmpeg")
        check("Windows FFmpeg resolves inside its bundled package",
              resolved_win == os.path.realpath(win_exe), resolved_win)

        converter_calls = (
            ("pdf", lambda: ingest.doc_text("broken.pdf")),
            ("anydoc", lambda: ingest.doc_text("broken.docx")),
            ("audio", lambda: ingest.wav16_mono("broken.mp3")),
            ("video", lambda: list(ingest._video_frames("broken.mp4", "file:///broken.mp4"))),
        )
        exec_codes = []
        for _, call in converter_calls:
            with mock.patch.object(ingest, "_converter_path", return_value="/bundle/tool"), \
                    mock.patch.object(ingest.subprocess, "run", side_effect=OSError("exec failed")):
                try:
                    call()
                    exec_codes.append("no error")
                except ingest.ConverterError as ex:
                    exec_codes.append(ex.code)
        check("exec OSError maps every spawned converter to converter_unavailable",
              exec_codes == ["converter_unavailable"] * 4, str(exec_codes))

        for name in ("vanished.pdf", "vanished.docx"):
            try:
                ingest.doc_text(os.path.join(tmp, name))
                missing_code = "no error"
            except ingest.ConverterError as ex:
                missing_code = ex.code
            check(f"missing {name} is read_error, not corrupt_format",
                  missing_code == "read_error", missing_code)
        killed = subprocess.CompletedProcess(args=["pdf_worker"], returncode=-9,
                                             stdout=b"", stderr=b"")
        with mock.patch.object(ingest.subprocess, "run", return_value=killed):
            try:
                ingest.doc_text("killed.pdf")
                killed_pdf_code = "no error"
            except ingest.ConverterError as ex:
                killed_pdf_code = ex.code
        check("signalled PDF worker is read_error, not corrupt_format", killed_pdf_code == "read_error",
              killed_pdf_code)

        for returncode, expected in ((1, "corrupt_format"), (2, "converter_unavailable"),
                                     (3, "read_error"), (-15, "read_error"), (9, "read_error")):
            result = subprocess.CompletedProcess(
                args=["anydoc_worker"], returncode=returncode, stdout=b"", stderr=b"probe")
            with mock.patch.object(ingest.subprocess, "run", return_value=result):
                try:
                    ingest.doc_text("status.docx")
                    code = "no error"
                except ingest.ConverterError as ex:
                    code = ex.code
            check(f"anydoc child status {returncode} maps to {expected}", code == expected, code)

        worker = os.path.join(REPO, "core", "anydoc_worker.py")
        shadow = os.path.join(tmp, "shadow")
        os.makedirs(shadow)
        with open(os.path.join(shadow, "anydoc.py"), "w", encoding="utf-8") as fh:
            fh.write('raise ImportError("deliberate import probe")\n')
        env = os.environ.copy()
        env["PYTHONPATH"] = shadow + os.pathsep + env.get("PYTHONPATH", "")
        imported = subprocess.run([sys.executable, worker, docx_fixture],
                                  capture_output=True, env=env, timeout=30)
        check("real anydoc worker import failure exits 2",
              imported.returncode == 2 and not imported.stdout
              and b"deliberate import probe" in imported.stderr,
              str((imported.returncode, imported.stdout, imported.stderr)))
        absent = subprocess.run([sys.executable, worker, os.path.join(tmp, "absent.docx")],
                                capture_output=True, timeout=30)
        corrupt = subprocess.run([
            sys.executable, worker, os.path.join(REPO, "tests", "fixtures", "documents", "files", "corrupt.docx")
        ], capture_output=True, timeout=30)
        check("real anydoc worker read/conversion failures exit 3/1",
              absent.returncode == 3 and corrupt.returncode == 1
              and not absent.stdout and not corrupt.stdout,
              str((absent.returncode, corrupt.returncode)))

        # A sleeping third-party conversion must be killed, not hang the caller.
        with open(os.path.join(shadow, "anydoc.py"), "w", encoding="utf-8") as fh:
            fh.write("def to_markdown(path, ocr='reject'):\n    import time\n    time.sleep(30)\n    return 'unreachable'\n")
        real_run = subprocess.run

        def short_timeout(*args, **kwargs):
            kwargs["timeout"] = 0.2
            return real_run(*args, **kwargs)

        slow_doc = os.path.join(tmp, "slow.docx")
        open(slow_doc, "wb").write(b"not reached")
        with mock.patch.dict(os.environ, {"PYTHONPATH": env["PYTHONPATH"]}), \
                mock.patch.object(ingest.subprocess, "run", side_effect=short_timeout):
            try:
                ingest.doc_text(slow_doc)
                timeout_code = "no error"
            except ingest.ConverterError as ex:
                timeout_code = ex.code
        check("real anydoc timeout kills the child and maps to timeout", timeout_code == "timeout", timeout_code)

        # --- D1: text chunk spans are real char offsets, distinct per block ---
        t = ingest.text_chunks("x" * 700 + "\n\n" + "y" * 700 + "\n\n" + "z" * 100)
        check("text_chunks groups 3 paras to 2 blocks", len(t) == 2, str([(s, e) for s, e, _ in t]))
        spans = [(s, e) for s, e, _ in t]
        check("text_chunks offsets distinct (D1 fix)", len({s for s, _ in spans}) == 2, str(spans))
        check("text_chunks offsets ordered", spans[0][1] < spans[1][0], str(spans))
        # offsets slice back to the original text
        doc = "a" * 700 + "\n\n" + "b" * 700 + "\n\n" + "c" * 100
        for s, e, text in ingest.text_chunks(doc):
            check("slice(s,e) starts with chunk text", doc[int(s):int(e)].lstrip().startswith(text[:40].lstrip()),
                  f"[{s},{e}] {text[:40]!r}")

        # --- D3: subtitle timestamp fidelity ---
        check("_parse_ts SRT ms", abs(ingest._parse_ts("00:01:23,400") - 83.4) < 1e-6,
              str(ingest._parse_ts("00:01:23,400")))
        check("_parse_ts VTT ms", abs(ingest._parse_ts("00:01:23.400") - 83.4) < 1e-6,
              str(ingest._parse_ts("00:01:23.400")))
        check("_parse_ts mm:ss.m form", abs(ingest._parse_ts("01:23.4") - 83.4) < 1e-6,
              str(ingest._parse_ts("01:23.4")))
        srt = "1\n00:00:01,500 --> 00:00:03,200\nhello\n\n2\n00:00:04,000 --> 00:00:05,500\nsecond cue line\n"
        sc = ingest.subs_chunks(srt)
        check("subs 1 block, ms-accurate span", len(sc) == 1
              and abs(sc[0][0] - 1.5) < 1e-6 and abs(sc[0][1] - 5.5) < 1e-6, str(sc[:1]))

        # --- D4: wav sampwidth guard ---
        p24 = os.path.join(tmp, "pcm24.wav")
        with wave.open(p24, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(3)
            w.setframerate(16000)
            w.writeframes(b"\x00\x00\x00" * 16000)  # 1s @16k 24-bit (3 bytes/sample)
        d = ingest.wav16_mono(p24)
        check("24-bit wav length == 1s, not garbage 1.5x", len(d) == 16000, f"len={len(d)}")

        # --- D2: shipped adapters discovered from repo layout ---
        ad = tools.list_adapters(tmp)
        check("adapters discovered", {"raindrop", "pcloud", "obsidian", "rclone"} <= set(ad), str(ad))
        check("adapter paths exist", all(os.path.isfile(v) for v in ad.values()), str(ad))

        # --- store: D1 store-level regression (multi-chunk uri survives) ---
        c = store.connect(tmp)
        rows = [
            {"uri": "/f.md", "kind": "text", "span_start": 0.0, "span_end": 800.0,
             "snippet": "one", "vec": np.ones(4, dtype=np.float32), "thumb": None},
            {"uri": "/f.md", "kind": "text", "span_start": 1400.0, "span_end": 2000.0,
             "snippet": "two", "vec": -np.ones(4, dtype=np.float32), "thumb": None},
        ]
        added = store.upsert_uri(c, "/f.md", rows)
        n = c.execute("SELECT COUNT(*) FROM assets WHERE uri = ?", ("/f.md",)).fetchone()[0]
        check("multi-chunk uri keeps every block", added == 2 and n == 2, f"added={added} n={n}")
        # re-upsert replaces cleanly
        store.upsert_uri(c, "/f.md", [rows[0]])
        n2 = c.execute("SELECT COUNT(*) FROM assets WHERE uri = ?", ("/f.md",)).fetchone()[0]
        check("re-upsert replaces all rows for uri", n2 == 1, f"n={n2}")
        # upsert failure rolls back the delete
        class Boom(dict):
            pass
        bad = [rows[0], {"uri": "/f.md", "kind": "text", "span_start": 999.0, "span_end": 0.0,
              "snippet": "short", "vec": "not-bytes", "thumb": None}]
        try:
            store.upsert_uri(c, "/f.md", bad)
            rolled = False
        except Exception:
            rolled = True
        n3 = c.execute("SELECT COUNT(*) FROM assets WHERE uri = ?", ("/f.md",)).fetchone()[0]
        check("failed upsert rolls back delete (old rows intact)", rolled and n3 == 1, f"n={n3} rolled={rolled}")
        # knn search returns both-chunk dataset properly ordered
        q = np.ones(4, dtype=np.float32)
        hits = store.search(c, q, k=2)
        check("knn orders matching-first", hits and hits[0]["snippet"] == "one", str(hits[:1]))
        st = store.stats(c)
        check("stats shape", st["total"] == 1 and st["counts"].get("text") == 1, str(st))
        c.close()

        # --- audio chunk boundaries (pure function, no model): tiny 0.5s wav ---
        pw = os.path.join(tmp, "t.wav")
        with wave.open(pw, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes((np.zeros(8000, dtype=np.int16) + 100).tobytes())
        data = ingest.wav16_mono(pw)
        blocks = [(i / ingest.SR, min((i + ingest.AUDIO_CHUNK) / ingest.SR, len(data) / ingest.SR))
                  for i in range(0, len(data), ingest.AUDIO_CHUNK)]
        check("tiny wav = one chunk [0,0.5]", len(blocks) == 1 and abs(blocks[0][1] - 0.5) < 1e-6, str(blocks))

        # --- skip codes from index_file (unsupported/empty paths without model) ---
        c = store.connect(tmp)
        p_bad = os.path.join(tmp, "weird.xyz")
        open(p_bad, "w").write("hello")
        n, skip = ingest.index_file(c, p_bad)
        check("unsupported ext skipped with code", n == 0 and skip[0]["code"] == "unsupported_ext", str(skip))
        p_empty = os.path.join(tmp, "empty.md")
        open(p_empty, "w").write("\n\n")
        n, skip = ingest.index_file(c, p_empty)
        check("empty file skipped with code empty", n == 0 and skip[0]["code"] == "empty", str(skip))

        # Converter failures are typed, visible in bulk reports, and never leave rows.
        p_missing = os.path.join(tmp, "missing-converter.mp4")
        open(p_missing, "wb").write(b"not a real video")
        unavailable = ingest.ConverterError("converter_unavailable", "bundle absent")
        with mock.patch.object(ingest, "_converter_path", side_effect=unavailable):
            n, skip = ingest.index_file(c, p_missing)
        check("missing converter is not corrupt_format",
              n == 0 and skip[0]["code"] == "converter_unavailable", str(skip))

        bulk = os.path.join(tmp, "bulk")
        os.mkdir(bulk)
        open(os.path.join(bulk, "clip.mp4"), "wb").write(b"not a real video")
        bulk_c = store.connect(bulk)
        with mock.patch.object(ingest, "_converter_path", side_effect=unavailable):
            report = ingest.index_dir(bulk_c, bulk)
        check("index_dir surfaces converter_unavailable count",
              report["converter_unavailable"] == 1 and report["skipped"] == 1
              and report["skipped_detail"][0]["code"] == "converter_unavailable", str(report))
        bulk_c.close()

        p_zip = os.path.join(tmp, "zip-output.docx")
        open(p_zip, "wb").write(b"docx placeholder")
        zip_result = subprocess.CompletedProcess(
            args=["anydoc_worker"], returncode=0, stdout=b"PK\x03\x04binary", stderr=b"")
        with mock.patch.object(ingest.subprocess, "run", return_value=zip_result):
            n, skip = ingest.index_file(c, p_zip)
        zip_rows = c.execute("SELECT COUNT(*) FROM assets WHERE uri=?", (p_zip,)).fetchone()[0]
        zip_fps = c.execute("SELECT COUNT(*) FROM fingerprints WHERE uri=?", (p_zip,)).fetchone()[0]
        check("anydoc binary-output guard prevents indexing",
              n == 0 and zip_rows == 0 and zip_fps == 0
              and skip[0]["code"] == "corrupt_format" and "binary output" in skip[0]["detail"], str(skip))

        unicode_text = "Résumé — naïve\n\nПривет — Γειά"
        unicode_result = subprocess.CompletedProcess(
            args=["anydoc_worker"], returncode=0, stdout=unicode_text.encode("utf-8"), stderr=b"")
        with mock.patch.object(ingest.subprocess, "run", return_value=unicode_result) as runner:
            decoded = ingest.doc_text(p_zip)
        argv = runner.call_args.args[0]
        kwargs = runner.call_args.kwargs
        check("anydoc output is strict UTF-8 on every OS", decoded == unicode_text, repr(decoded))
        check("anydoc child uses argv, absolute interpreter, worker path and 120s timeout",
              argv[0] == sys.executable and argv[1].endswith(os.path.join("core", "anydoc_worker.py"))
              and argv[2] == p_zip and kwargs.get("timeout") == 120
              and kwargs.get("capture_output") is True and not kwargs.get("shell", False), str((argv, kwargs)))
        bad_utf8 = subprocess.CompletedProcess(
            args=["anydoc_worker"], returncode=0, stdout=b"\xff", stderr=b"")
        with mock.patch.object(ingest.subprocess, "run", return_value=bad_utf8):
            try:
                ingest.doc_text(p_zip)
                utf8_code = "no error"
            except ingest.ConverterError as ex:
                utf8_code = ex.code
        check("invalid anydoc UTF-8 is corrupt_format", utf8_code == "corrupt_format", utf8_code)
        c.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{PASSED} passed, {FAILED} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    raise SystemExit(main())