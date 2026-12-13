<!-- mcp-name: io.github.dyiapanis/bibliotheque -->

> **Deprecation notice:** This project was formerly **MediaRAG**. The `mediarag` package name stopped advancing at 0.1.26; development continues here as **Bibliothèque** (`bibliotheque`). Existing corpora and stdio installs keep working.


![Bibliothèque — one semantic index over documents, images, audio and video](assets/banner.jpg)

<h2 align="center">Bibliothèque</h2>

<p align="center"><strong>Local, multimodal, semantic search for agents across your documents, notes, bookmarks and media.</strong></p>

<p align="center">
  <a href="https://github.com/dyiapanis/bibliotheque/actions/workflows/tests.yml"><img src="https://github.com/dyiapanis/bibliotheque/actions/workflows/tests.yml/badge.svg" alt="tests" valign="middle"></a>&nbsp;
  <a href="https://github.com/dyiapanis/bibliotheque/blob/main/LICENSE"><img src="https://img.shields.io/github/license/dyiapanis/bibliotheque" alt="license" valign="middle"></a>&nbsp;
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.11%2B-blue" alt="python" valign="middle"></a>&nbsp;
  <a href="https://github.com/dyiapanis/bibliotheque/actions/workflows/tests.yml"><img src="https://img.shields.io/badge/platform-linux%20%7C%20macOS%20%7C%20Windows-informational" alt="platforms" valign="middle"></a>&nbsp;
  <a href="https://agent-plugins.org/"><img src="https://img.shields.io/badge/agent--plugins-1.0%20compatible-8A2BE2" alt="agent plugins" valign="middle"></a>&nbsp;
  <a href="https://hermes-agent.nousresearch.com/marketplace/bibliotheque"><img src="https://img.shields.io/badge/hermes-plugin%20catalog-8A2BE2" alt="hermes" valign="middle"></a>
</p>

---

Bibliothèque indexes documents (pdf, office files, notes, html) and media (images, audio, video) into a local SQLite corpus and offers semantic search from any MCP-capable agent. Video files are indexed natively: frames sampled at
0.5 fps (each frame carries its timestamp and a thumbnail — picture content is
searchable) plus the full audio track (spoken content, 11.2 s windows), so
"which file mentions the landing", "where did I talk about it", and "find the
frame with the logo" are all the same kind of question.

How it runs:

- In-gateway: four native tools (`bibliotheque_search`, `bibliotheque_add_source`,
  `bibliotheque_ingest_dir`, `bibliotheque_status`) register once,
  so one gateway serves all agents and the embedding model loads once.
- Cross-client: `mcp.json` declares a stdio MCP server, so Claude Desktop,
  Cursor, and other Agent Plugins compliant clients load the same package.
  An optional streamable-HTTP server (MCP 2026-07-28) serves the same tools:
  `python3 scripts/mcp_http_server.py` binds loopback :8601 (stateless POST
  `/mcp`; `BIBLIOTHEQUE_HTTP_HOST`/`BIBLIOTHEQUE_HTTP_PORT` override; non-loopback
  binds require `BIBLIOTHEQUE_HTTP_TOKEN`).
  Per the spec the entry uses a plugin-relative `command`
  (`./scripts/mcp_launch.py`), never a bare `python3`: portable plugins must not
  depend on `PATH` or ambient variables for resolution. That launcher is
  stdlib-only and finds an interpreter that can import the engine
  (numpy/onnxruntime/transformers/torch, ~500 MB), which Agent Plugins 1.0 has
  no field to declare — so a client without a provisioned interpreter needs one
  command, once:

  ```bash
  python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt
  ```

  Order of preference: `$BIBLIOTHEQUE_PYTHON`, the package's own `.venv/`, the
  client's `$PLUGIN_DATA/venv`, then the interpreter that started it. With none
  present it exits 3 naming what's missing instead of vanishing mid-handshake.

  If `uv` is installed, it can own the environment instead — same
  `requirements.txt`, resolved and cached by the installer:

  ```bash
  uv run --with-requirements requirements.txt -- python -c pass   # once
  ```

  Set `BIBLIOTHEQUE_AUTO_BOOTSTRAP=1` to have the launcher run that on start. It is
  off by default: the measured Linux x86_64 first run downloads ~879 MB of
  dependencies and model weights, longer than most clients wait.
- Local-only: no cloud services. The corpus lives at `<root>/.corpus/store.db`.

Documents and media are embedded by the same model into the same vector space
(see [Embedding model](#embedding-model)), which is why one index answers both
kinds of question.

## System Requirements

| | |
|---|---|
| **Python** | 3.11 or newer (`requires-python >=3.11`) |
| **OS** | Linux x86_64 · Windows 10+ x86_64 · macOS 14+ on Apple Silicon |
| **Memory** | ~1.5 GB resident once everything is loaded — measured 834 MB after the text trunk, 1.06 GB with vision and audio added, 1.5 GB with the processor |
| **Disk** | ~480 MB of q4 towers on first run (measured 505 MB: 174 MB text + 109 MB vision + 189 MB audio + a 32 MB tokenizer), and up to ~450 MB more if the cache stores them as symlinks and they are materialised into `~/.cache/bibliotheque`; the corpus then grows with whatever you index |

**macOS is Apple Silicon only.** `onnxruntime` and `torch` publish no x86_64
macOS wheels, and their arm64 wheels require macOS 14.0 — an Intel Mac or a
macOS 13 machine cannot install this engine. CI runs the real engine on macOS
(arm64), Windows and Linux, ingest to search, on every commit.

Document readers ship in the normal Python dependencies: `firecrawl-anydoc`
converts DOCX, ODT, EPUB, CSV and RTF locally in an isolated Python worker;
small stdlib-only lanes extract HTML/HTM and RST directly. `imageio-ffmpeg`
provides FFmpeg for audio/video, and `pypdf` extracts PDF text in its existing
isolated worker. There is no `apt`, `winget`, `brew`, Pandoc, Poppler, Rosetta,
hosted conversion or PATH setup step.

Measured from a clean Python 3.12 Linux glibc x86_64 environment with anydoc
0.2.5, the `imageio-ffmpeg` and `firecrawl-anydoc` packages add 181,158,550
bytes (~172.8 MiB) of installed files; those wheels plus `pypdf` total
71,966,294 bytes (~68.6 MiB) of downloads. All 46 resolved runtime packages
total 373,636,503 bytes downloaded and 1,233,150,166 bytes installed (per-wheel
files and installed `RECORD` entries); adding the measured 505,138,653-byte
model snapshot gives ~1.74 GB installed. Sizes vary by platform. The FFmpeg
build reports GPL/version3 build flags; its Python wrapper is BSD-2-Clause,
anydoc is MIT, and pypdf is BSD-3-Clause. Upstream licence and source terms
apply. Bibliotheque's own code remains MIT.

## Install

Two ways in; both end at the same `bibliotheque-mcp` stdio server.

**As a Python package** — any MCP client, no clone:

```bash
uvx --from git+https://github.com/dyiapanis/bibliotheque bibliotheque-mcp   # runs it
pipx install git+https://github.com/dyiapanis/bibliotheque              # or: bibliotheque-mcp on PATH
```

**As a plugin** — for hosts that provision dependencies from the package manifest:

```bash
hermes plugins install dyiapanis/bibliotheque    # Hermes reads python_dependencies
```

The engine and document/media converters are declared Python dependencies
(~1.74 GB installed with the model weights on the measured Linux x86_64
environment); `pipx`/`uvx`/`hermes` install them for you. Running from a bare
checkout instead, see the MCP section below.

Upgrading does not automatically rewrite an existing corpus. Existing
Pandoc-produced rows stay searchable and are not silently replaced; new and
changed files use the new readers. Refreshing old rows requires a complete
`python scripts/reindex.py [--root ROOT] PATH [PATH ...]` walk over every
applicable source root.

Python dependencies: `pip install -r requirements.txt`.

Runs on Linux, Windows and macOS 14+ on Apple Silicon — see [System
Requirements](#system-requirements) for memory, disk and bundled-converter
details. No OS converter installation is needed. The corpus cache lives at
`~/.cache/bibliotheque` (`%USERPROFILE%\.cache\bibliotheque` on Windows);
adapters are python scripts run through the current interpreter, so they need
neither the executable bit nor a shebang.

The embedding weights are not downloaded on startup. Once, before first search:

```bash
python scripts/fetch_model.py
```

That is about 480MB into the Hugging Face cache; what is in it, and why, is
covered under [Embedding model](#embedding-model). After the download everything
runs offline (`HF_HUB_OFFLINE=1`).

## Features

- Hybrid retrieval: semantic vectors plus an FTS5/BM25 keyword lane, fused with
  reciprocal rank fusion. Exact-string lookups and meaning searches both work.
- Documents and media in one index: PDF via an isolated `pypdf` worker;
  DOCX, ODT, EPUB, CSV and RTF through the isolated anydoc worker; HTML/HTM
  and RST through direct stdlib text lanes; plus images, audio, subtitles, and
  video (mp4/mov/mkv/webm/avi/m4v — frames at 0.5 fps + the audio track; >8 min
  of footage is sampled to the first 240 frames and reports `frame_cap`).
  Sparse broken PDF font mappings retain valid text with visible replacement
  characters; predominantly garbled extraction is rejected as `corrupt_format`
  instead of polluting the index.

  Document-lane limits are explicit: HTML/HTM and RST decode as UTF-8 (BOM
  accepted) with visible replacement characters for invalid bytes rather than
  legacy-encoding detection. RST comment blocks are omitted while directive
  bodies remain searchable text. RTF should be ANSI with backslash-u Unicode
  escapes; raw UTF-8 can become mojibake, and BOM or leading-whitespace
  variants can fail as `corrupt_format`.
- Local email archives as ordinary files: `.eml` (or a folder of them), mbox
  (`.mbox`/`.mbx`, or any file starting with a `"From "` separator line), and
  Maildir (`cur/`, `new/`, `tmp/` — messages are extensionless but indexed when the
  walk sees a Maildir layout). Stdlib parsing only: subject/from/date line, first
  `text/plain` part, HTML stripped, attachment names ride the subject. mbox is one
  document per file — appending mail re-embeds that file; Maildir stays incremental.
- Incremental re-indexing: unchanged files are skipped on an mtime+size
  fingerprint.
- Source adapters: external collections through `sources.d` executables (see
  below).
## Embedding model

One model embeds everything: [EmbeddingGemma
2](https://huggingface.co/onnx-community/embeddinggemma-2-ONNX) in its ONNX q4
build, on onnxruntime, on the CPU. It ships three towers — the text trunk, a
vision encoder and an audio encoder — and all three write into the same
768-dimensional space, so a pdf, a photograph and a clip of you talking about
both are directly comparable.

- **Snapshot** `daa72c51243991dfcaf9f9137d2c573d8f7790c0` of
  `onnx-community/embeddinggemma-2-ONNX`. `scripts/fetch_model.py` pulls only the
  q4 towers plus the tokenizer and processor configs — 174 MB text, 109 MB
  vision, 189 MB audio, 32 MB tokenizer, about 505 MB — and never at startup. A
  cache that has also seen other quantisations of this model will be larger
  still, because those blobs are not evicted.
- **768 dimensions**, L2-normalised, stored as f32 blobs (3,072 bytes per row).
  Retrieval is exact cosine over the whole corpus; there is no approximate index.
- **1024-token cap** on the text trunk. Attention is quadratic in sequence
  length, so tool input is sliced at that boundary rather than trusted.
- **Chunking**: documents and notes at 1,500 characters, subtitles at 600,
  audio in 11.2-second windows, video frames at 0.5 fps (one vector per frame
  plus a 256 px thumbnail — indexing runs ~3 s of embed CPU per frame).
- If the Hugging Face cache stores the ONNX shards as symlinks, they are
  materialised once into `~/.cache/bibliotheque/onnx-real`: onnxruntime will not
  load external-data blobs out of a sharded cache.

The three embedders are parity-locked against the reference model — 12/12 golden
vectors at cosine 1.000000 (`tests/fixtures/golden.json`, enforced by
`tests/test_parity_slices.py`).

## What it touches

No telemetry. It uses Python HTTP clients for HTTP sources, shells out to
bundled `ffmpeg` and to `rclone` when those lanes are used, starts isolated
Python workers for `pypdf` and anydoc document conversion, and runs whatever
adapter you drop in `sources.d/`. No hosted document-conversion path is
enabled. It reads the paths you pass plus the corpus at `root`
(`bibliotheque-config.yaml` `root:`, else `BIBLIOTHEQUE_ROOT`, else `~/.bibliotheque`). The Raindrop adapter calls
`api.raindrop.io` with `RAINDROP_API_TOKEN` — optional; inside Hermes the token
is resolved through the profile secret scope, and a missing scope does not
inherit another profile's value.

To run it as a Hermes plugin, point the plugin loader at this directory (or at
the agent plugin catalog entry). The manifests (`mcp.json`, `plugin.yaml`,
`plugin.json`) describe both the stdio MCP server (`scripts/mcp_server.py`,
spawned by the client) and the in-gateway native tools. Neither mode opens a
network listener.

## Configuration

Everything is optional and set through the environment:

- `bibliotheque-config.yaml` — named corpus config in the plugin dir (`root:` key); wins over env and the default (see `bibliotheque-config.example.yaml`)
- `bookmarks: true` in `bibliotheque-config.yaml` — opt-in: each `ingest_dir` call snapshots browser bookmarks (Firefox, Chrome/Edge/Brave/Vivaldi, Safari; strictly read-only) into `<root>/bookmarks/` markdown and indexes them with the normal pipeline. Off by default — nothing is read from any browser store unless enabled. On macOS, Safari additionally requires Full Disk Access for the process doing the read; Safari's Reading List is excluded.
- `BIBLIOTHEQUE_ROOT` — corpus root (default: `~/.bibliotheque`)
- `BIBLIOTHEQUE_ALLOW_PRIVATE_URLS=1` — let `add_source` fetch loopback/private-network URLs (standalone; inside Hermes the host's `security.allow_private_urls` applies). Link-local and cloud-metadata addresses are always refused.
- `RAINDROP_API_TOKEN`, `NOTION_TOKEN`, `PCLOUD_MOUNT`, `OBSIDIAN_VAULT` — adapter inputs

## Adapters

`add_source` accepts `files://` and `file://` URIs (a syntax alias — the native
walk, no adapter process), and source-scheme URIs (`<scheme>://...`) handled by
adapters. Six ship in the box:

- `dropbox://` — Dropbox through the desktop client's local folder, or any mirror
  (`DROPBOX_DIR` env). Skips Dropbox's own `.dropbox/` bookkeeping.
- `rclone://remote:path` — any [rclone](https://rclone.org/) remote. Files copy
  into a persistent cache at `~/.cache/bibliotheque/rclone` and index from there.
- `pcloud://` — walks a locally mounted pCloud drive (`PCLOUD_MOUNT` env).
- `obsidian://` — an Obsidian vault; skips `.obsidian/`, `.trash/`, `.git/`.
- `raindrop://` — Raindrop.io bookmarks through the REST API
  (`RAINDROP_API_TOKEN` env).
- `notion://<page-or-database-id>` — Notion pages through the REST API
  (`NOTION_TOKEN` env, an integration secret). Text only: Notion-hosted files
  carry signed URLs that expire within an hour, so they are not indexed.

To write your own adapter, drop an executable at `sources.d/<scheme>` under the
configured corpus root (`bibliotheque-config.yaml` / `BIBLIOTHEQUE_ROOT` / `~/.bibliotheque`; a
per-call `root` argument never adds adapters) that
accepts `fetch <rest>` and prints one JSON object per line, either
`{"uri","title","text"}` or `{"uri","path"}`. `status` reports the adapters it
found; an unknown scheme fails with the list of what is available.

## Development

Tests are direct-run scripts, not pytest-collectable:

- `python tests/test_contract.py` — tool/store/adapter contracts (no model)
- `python tests/test_ingest_units.py` — chunking, subtitle timings, store integrity
- `python tests/test_engine_deref.py` — sharded-cache materialisation (no model)
- `python tests/test_config_root.py` — corpus-root precedence (no model)
- `python tests/test_parity_slices.py` — FTS lane, RRF fusion, doc bridge (needs the model)

The fixtures under `tests/fixtures/` are synthetic and deterministic, and nothing
contacts the network. `tests/bench_engine.py` and `scripts/bench.sh` are the
local benchmark harness. CI runs the protocol, contract and adapter suites on
Linux, Windows and Apple Silicon. On all three, it builds and installs the wheel,
then exercises the installed package plus the PDF, document and audio/video gates
with `PATH` disabled. Linux additionally checks pinned golden parity. The
`macos-15` runner is asserted to be `arm64`, so no Intel payload can satisfy the
macOS lane.

## Acknowledgements

This project was developed with AI assistance using [Hermes Agent](https://github.com/NousResearch/hermes-agent).
