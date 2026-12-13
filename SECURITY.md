# Security

Report vulnerabilities to d@yiapanis.co. Do not file public issues for security details.

- Tool surface: local-only. No cloud calls after the one-time model download (HF cache, `HF_HUB_OFFLINE=1` at runtime).
- Bundled `pandoc` and `ffmpeg` execute as separate programs with argument-list subprocesses, timeouts and no shell expansion. PDF extraction uses an isolated `pypdf` worker with a 120-second kill/reap boundary. Invalid converter output and corrupt PDFs do not create corpus rows or fingerprints; add_source enforces size/time caps.
- MCP surface is stdio (client-spawned); there is no network listener.
