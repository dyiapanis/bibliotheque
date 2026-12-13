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
  for `imageio-ffmpeg==0.8.2` and `pypandoc-binary==1.16.2`. Windows/macOS wheel
  behaviour remains a CI acceptance gate.
- Pandoc stays a subprocess. `pypandoc` supplies the binary path; Bibliotheque
  keeps its existing `subprocess.run(..., timeout=120)` boundary.

## Implementation

### 1. Declare and resolve bundled converters

Files: `pyproject.toml`, `requirements.txt`, `plugin.yaml`,
`scripts/mcp_launch.py`, `core/ingest.py`.

- Add `imageio-ffmpeg==0.8.2` and `pypandoc-binary==1.16.2` unconditionally and
  identically to all three dependency declarations.
- Probe `imageio_ffmpeg` and `pypandoc` (module names, not distribution names)
  in `mcp_launch.py`.
- Resolve FFmpeg through `imageio_ffmpeg.get_ffmpeg_exe()` at every use:
  `wav16_mono` and `_video_frames`, plus video fixture generation.
- Resolve Pandoc through `pypandoc.get_pandoc_path()` in `doc_text` and parity
  fixture generation, but prefer the package's own `files/pandoc` payload when
  the helper reports an outside path. Upstream deliberately prefers a newer
  system Pandoc; that result must never displace the declared wheel.
- Accept only a resolved file inside the helper package's own `binaries`/`files`
  directory. Both upstream helpers can otherwise select PATH executables or
  environment overrides; those escapes become `converter_unavailable`.
- Prove the calls work with system converter locations removed from PATH and
  with a fake newer system Pandoc on PATH. Do not add a system-tool fallback.

### 2. Type converter failures and preserve safety guards

Files: `core/ingest.py`, `tests/test_ingest_units.py`,
`tests/test_video_lane.py` or a focused direct-run converter regression test.

- Add a small converter exception carrying a stable skip code instead of
  classifying converter failures by message text.
- Missing/broken bundled binaries produce `converter_unavailable`, never
  `corrupt_format`. One shared execution wrapper also maps `OSError` from every
  PDF/Pandoc/FFmpeg spawn to that infrastructure code.
- Preserve the Pandoc `PK\x03\x04` zip-binary guard; add a regression test that
  such output raises and is never indexed.
- PDF worker exit 1 becomes `corrupt_format`; exit 2 remains
  `converter_unavailable`; exit 3 or a POSIX signal becomes `read_error`;
  timeout becomes a distinct converter timeout outcome.
- `index_dir` returns a distinct `converter_unavailable` count alongside its
  existing counts and includes the code in `skipped_detail`. CI ingestion
  assertions fail when that count is nonzero.

### 3. Select and integrate the PDF extractor behind a real quality gate

Files: `core/ingest.py`, new `core/pdf_worker.py`,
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
- Keep valid documents with sparse broken font maps: up to four invalid glyphs,
  or at most 1% of extracted characters, become visible U+FFFD replacements.
  Denser corruption fails as `corrupt_format`; this still rejects the synthetic
  missing-ToUnicode garbage case instead of indexing it.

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

## Measured PDF selection

The independent fixture run and a parent rerun both selected `pypdf==7.3.1`.
The corpus contains 21 deterministic PDFs (16 text-bearing, two raster-only,
three corrupt) plus ordered-snippet assertions, SHA-256 fixture hashes,
generator and comparison script under `tests/fixtures/pdf/`.

- `pypdf`: zero failing fixtures.
- `pdfminer.six==20260107`: one failure (`text-multicolumn` order).
- Poppler `pdftotext` reference: the same multi-column failure; not a candidate.
- Production `tests/test_pdf_gate.py` exercises `doc_text`, real indexing,
  scanned-empty behavior, corrupt rollback, timeout and missing-library codes.
- Form fixtures assert labels and layout text, not AcroForm field-value
  extraction. OCR, encrypted/rotated/CJK/RTL and adversarial PDFs remain outside
  this gate rather than being implied by it.
- A 60-document real TeX documentation probe produced 43 text-bearing results,
  15 image-only/empty results and two corrupt outcomes. Nine valid manuals that
  previously failed on 1-4 sparse glyph defects now retain 44,462-88,828 bytes
  of extracted text with visible replacements. The remaining failures are one
  malformed file and one short math document with broadly garbled equations.

## Portability corrections after independent review

- `pypandoc-binary==1.17` ships the same x86_64 Mach-O payload in both macOS
  wheels (119,565,632 bytes; SHA-256
  `d7b1e75cd20ee6a788a1399492be07d4559949e18e55f34cfc5c91807fdfa90d`), also
  reported upstream as issue #447. Pinning 1.16.2 globally provides matching
  native Linux x86-64, Windows AMD64 and macOS ARM64 payloads without Rosetta or
  platform-marker dependency drift.
- A fake `pandoc 99.0` on PATH reproduced upstream's system preference. The
  resolver still selected the wheel payload and converted an RST document; the
  fake executable was never used for conversion.
- Final clean-environment gates: all 23 repository test scripts pass with
  `PATH=/nonexistent`; ingest units 38, PDF gate 32, video lane 29. Linux
  installed bytes for the two binary wheels: 333,282,882; glibc Linux x86_64
  wheel downloads plus pypdf: 102,485,380 bytes.
- GitHub's standard `macos-15` runner is ARM64; CI asserts `uname -m` is
  `arm64` so a future label change cannot silently turn into an Intel run.
- The rebuilt wheel was installed and exercised from outside the checkout with
  no PATH. It extracted PDF text, preserved Unicode through Pandoc, decoded
  4,000 audio samples, and retained one frame from a 0.6-second H.264 clip.
  Explicit `out_range=full,format=yuvj420p` conversion preserves colour: the
  blue fixture decodes as RGB 0,0,254 rather than limited-range 16,15,239.
- All three CI jobs build and install the wheel, run the installed-package smoke
  with no PATH, and run the document, PDF and video gates with no PATH. Workflow
  YAML and gate presence are validated locally; the remote three-OS run remains
  a publication gate, not a claimed local result.
- PDF filesystem errors and terminated workers are `read_error`, not corrupt
  documents. Bundled Pandoc resolution returns before system discovery, so even
  `pandoc --version` is not executed when the payload exists.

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
