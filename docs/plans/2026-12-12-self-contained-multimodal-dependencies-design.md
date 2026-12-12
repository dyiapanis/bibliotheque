# Design: self-contained multimodal runtime dependencies

Date: 2026-12-12
Base: `dev` at `df20431`
Owner approval: proceed with implementation, branch, verification and PR; no release or publish.

## Product contract

A normal Bibliotheque installation on Linux x86_64, Windows 10+ x86_64 or
macOS 14+ Apple Silicon must ingest PDF, DOCX, audio and video without the
user installing FFmpeg, Pandoc or Poppler through an OS package manager.
The normal Python dependency set supplies the complete core-format runtime.
No optional extras, opt-in converter bootstrap or PATH configuration.

Existing corpora are not automatically reindexed. Existing rows remain
searchable; new and changed files use the new extractors. Upgrade notes will
explain the optional `scripts/reindex.py` path for consistent re-extraction.

## Verified baseline and defects

- `core/ingest.py:223-228` ignores the `pdftotext` return code, allowing a
  failed conversion with empty stdout to become an `empty` result.
- `core/ingest.py:536-545` classifies failures by message substring; a missing
  FFmpeg can consequently be reported as `corrupt_format`.
- `scripts/mcp_launch.py:35` probes only the old dependency modules, so a stale
  venv missing newly declared converter modules is not detected.
- `tests/test_video_lane.py` skips without system FFmpeg and calls bare
  `ffmpeg`; `tests/test_parity_slices.py` calls bare `pandoc`.
- `.github/workflows/tests.yml` installs FFmpeg/Pandoc on Linux and does not
  run the real video/parity lanes on Windows or macOS.
- `tests/test_dependency_sync.py` requires identical dependency names and
  specifiers in `requirements.txt`, `plugin.yaml` and `pyproject.toml`.
- Linux probes by the first independent reviewer verified working binary wheels
  for `imageio-ffmpeg==0.8.2` and `pypandoc-binary==1.17`. Windows/macOS wheel
  behaviour remains a CI acceptance gate.
- Pandoc stays a subprocess. `pypandoc` supplies the binary path; Bibliotheque
  keeps its existing `subprocess.run(..., timeout=120)` boundary.

## Implementation

### 1. Declare and resolve bundled converters

Files: `pyproject.toml`, `requirements.txt`, `plugin.yaml`,
`scripts/mcp_launch.py`, `core/ingest.py`.

- Add `imageio-ffmpeg==0.8.2` and `pypandoc-binary==1.17` unconditionally and
  identically to all three dependency declarations.
- Probe `imageio_ffmpeg` and `pypandoc` (module names, not distribution names)
  in `mcp_launch.py`.
- Resolve FFmpeg through `imageio_ffmpeg.get_ffmpeg_exe()` at every use:
  `wav16_mono` and `_video_frames`, plus video fixture generation.
- Resolve Pandoc through `pypandoc.get_pandoc_path()` in `doc_text` and parity
  fixture generation. Keep argument-list subprocess calls and existing guards.
- Prove the calls work with system converter locations removed from PATH.
  Do not add a second optional system-tool path.

### 2. Type converter failures and preserve safety guards

Files: `core/ingest.py`, `tests/test_ingest_units.py`,
`tests/test_video_lane.py` or a focused direct-run converter regression test.

- Add a small converter exception carrying a stable skip code instead of
  classifying converter failures by message text.
- Missing/broken bundled binaries produce `converter_unavailable`, never
  `corrupt_format`.
- Preserve the Pandoc `PK\x03\x04` zip-binary guard; add a regression test that
  such output raises and is never indexed.
- PDF nonzero exit/corrupt input becomes `read_error`; timeout becomes a
  distinct converter timeout outcome.
- `index_dir` returns a distinct `converter_unavailable` count alongside its
  existing counts and includes the code in `skipped_detail`. CI ingestion
  assertions fail when that count is nonzero.

### 3. Select and integrate the PDF extractor behind a real quality gate

Files: `core/ingest.py`, new `core/pdf_text_worker.py`,
`tests/fixtures/pdf/*`, new direct-run PDF gate test, the three dependency
declarations and `scripts/mcp_launch.py`.

- Commit at least 20 small deterministic PDFs with a manifest of expected text
  snippets and reading-order assertions. Include normal text, multi-column
  layout, font/encoding variation, forms, an image-only scanned PDF and a
  truncated/corrupt PDF.
- Compare current pinned releases of `pypdf` and `pdfminer.six` against the
  manifest, not against an assumption of byte-for-byte Poppler parity.
- Every normal fixture must contain its expected text in the asserted order,
  with no undefined-glyph characters. Scanned input returns empty; corrupt
  input raises. `pypdfium2` is excluded if it emits garbage glyphs; PyMuPDF is
  excluded for its AGPL licensing.
- Choose the smallest candidate that passes the complete gate. Pin the chosen
  distribution identically in all declarations and add its actual import module
  to the launcher probe in the same commit.
- Invoke a sibling Python worker with
  `subprocess.run([sys.executable, worker, path], timeout=120, ...)`. This
  preserves a hard, killable extraction boundary on every OS. Pass only the file
  path; `subprocess.run` reaps the child. Remove `pdftotext` rather than retain
  two optional extraction paths.

### 4. Make CI prove the product contract

Files: `.github/workflows/tests.yml`, `tests/test_video_lane.py`,
`tests/test_parity_slices.py`, the new PDF gate and focused regression tests.

- Remove `apt install ffmpeg pandoc` from CI.
- Reuse the real video and parity suites on Linux, Windows and macOS with the
  bundled executables and no skip-if-missing gate.
- Add the PDF extraction/index lane to all three OS jobs.
- Keep the repository convention: check scripts are direct-run and not
  pytest-collectable.
- Add explicit assertions for zero `converter_unavailable` outcomes and for the
  existing corrupt/timeout/zip-guard regressions.
- Keep unrelated email CI gaps and OCR support out of scope.

### 5. Documentation and measured disclosures

Files: `README.md`, `SECURITY.md`, any plugin metadata that repeats external
converter claims, and this design plan's verification record.

- Replace manual OS installation as the normal path with the self-contained
  dependency guarantee.
- Update every affected converter, shell-out and timeout statement to match the
  implementation.
- Measure Linux download and installed-size deltas from a clean environment;
  update the approximate installation size instead of guessing.
- Disclose that the bundled FFmpeg and Pandoc binaries carry their own GPL
  licences and remain separate programs; Bibliotheque's MIT licence is unchanged.
- Document the no-automatic-reindex decision and optional reindex command.

## Acceptance criteria

1. Clean declared-dependency installs ingest PDF, DOCX, audio and video on all
   three supported OS families without apt/brew/winget or PATH setup.
2. Dependency declarations and launcher probes are complete and synchronized.
3. No core multimodal test skips because a converter is absent.
4. Missing converters are visibly infrastructure failures; corrupt PDFs cannot
   become empty documents; Pandoc binary output cannot enter the corpus.
5. PDF extraction satisfies the labelled fixture gate and retains a killable
   120-second timeout.
6. README and SECURITY claims match the code; size and licensing are disclosed.
7. Full local tests, clean-install three-OS CI, independent specification review
   and independent code-quality review are green on the final delta.

## Deliberate exclusions

- No vendored binary archives in git.
- No OCR support.
- No unrelated email CI repair.
- No automatic corpus-wide reindex.
- No release, tag, fleet deployment, registry or catalog publication without a
  separate owner approval.
