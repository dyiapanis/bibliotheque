# Security

Report vulnerabilities to d@yiapanis.co. Do not file public issues for security details.

- Tool surface: local-only. No cloud calls after the one-time model download (HF cache, `HF_HUB_OFFLINE=1` at runtime).
- Bundled `ffmpeg` executes as a separate program with argument-list subprocesses, timeouts and no shell expansion. PDF and DOCX/ODT/EPUB/CSV/RTF parsing use isolated Python workers (`pypdf` and anydoc respectively) with 120-second kill/reap boundaries. HTML/RST use direct stdlib text lanes. Invalid converter output and corrupt documents do not create corpus rows or fingerprints; add_source enforces size/time caps. No network conversion path is enabled.
- MCP surface is stdio (client-spawned); there is no network listener.
