#!/usr/bin/env python3
"""Contract tests for the shipped maildir:// archive adapter.

Run:  python3 tests/test_maildir.py
No model, no network: the adapter is executed directly through the runner's
spawn shape ([sys.executable, adapter, "fetch", rest]) and only its JSON-lines
stdout is asserted.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADAPTER = os.path.join(REPO, "adapters", "maildir")

failures: list[str] = []


def check(label: str, cond, detail: str = "") -> None:
    if cond:
        print(f"ok        {label}")
    else:
        print(f"FAIL      {label} — {detail}")
        failures.append(label)


def run(fetch: str):
    r = subprocess.run([sys.executable, ADAPTER, "fetch", fetch],
                       capture_output=True, timeout=60)
    items = []
    for line in r.stdout.decode().splitlines():
        if line.strip():
            items.append(json.loads(line))
    return r.returncode, items


def read_all(items):
    return [(i["uri"], i["text"]) for i in items]


# ---- fixtures -------------------------------------------------------------
MD = os.path.join(REPO, "build", "test-fixtures", "maildir-smoke")
os.makedirs(os.path.join(MD, "cur"), exist_ok=True)
os.makedirs(os.path.join(MD, "new"), exist_ok=True)
os.makedirs(os.path.join(MD, "tmp"), exist_ok=True)

# plain message (RFC2047 subject) in new/
with open(os.path.join(MD, "new", "plain"), "w", encoding="utf-8") as fh:
    fh.write("From: =?utf-8?q?Anders_Andersson?= <a@example.com>\n"
             "Subject: =?utf-8?q?Invoicen_f=C3=B6r_november?=\n"
             "Message-ID: <plain-1@example.com>\n"
             "Date: Mon, 02 Nov 2026 09:00:00 +0100\n\n"
             "The invoice is attached, total is 3.400 kr.\n")

# html-only multipart with an attachment name in cur/
with open(os.path.join(MD, "cur", "rich"), "w", encoding="utf-8") as fh:
    fh.write("From: B <b@example.com>\n"
             "Subject: Newsletter\n"
             "Message-ID: <rich-1@example.com>\n"
             "MIME-Version: 1.0\n"
             'Content-Type: multipart/mixed; boundary="XX"\n\n'
             "--XX\n"
             'Content-Type: text/html; charset="utf-8"\n\n'
             "<html><head><style>body{color:red}</style></head>"
             "<body><p>Hello<br>World</p></body></html>\n"
             "--XX\n"
             'Content-Disposition: attachment; filename="report.pdf"\n\n'
             "binary\n"
             "--XX--\n")

# mbox: 2 messages, one without Message-ID (content-hash path)
MBOX = os.path.join(MD, "work.mbox")
with open(MBOX, "w", encoding="utf-8") as fh:
    fh.write("From a@example.com Mon Nov 02 09:00:00 2026\n"
             "From: a@example.com\nSubject: Alpha\n"
             "Message-ID: <mbox-1@example.com>\n\nbody alpha\n\n"
             "From b@example.com Tue Nov 03 09:00:00 2026\n"
             "From: b@example.com\nSubject: Beta\nDate: Tue, 3 Nov 2026\n\n"
             "body beta no msgid\n\n")

# single .eml + a folder of .eml
EML = os.path.join(MD, "one.eml")
BARE = os.path.join(MD, "bare-msg")   # single message, no .eml extension
with open(EML, "w", encoding="utf-8") as fh, open(BARE, "w", encoding="utf-8") as fb:
    fh.write("From: c <c@example.com>\nSubject: Single\n\nsingle body\n")
    fb.write("From: c <c@example.com>\nSubject: Single\n\nsingle body\n")
EMLDIR = os.path.join(MD, "export")
os.makedirs(EMLDIR, exist_ok=True)
for i in range(2):
    with open(os.path.join(EMLDIR, f"m{i}.eml"), "w", encoding="utf-8") as fh:
        fh.write(f"From: d <d@example.com>\nSubject: Dir{i}\n\nbody {i}\n")

# ---- assertions -----------------------------------------------------------
rc, md_items = run(MD)
check("maildir dir detected", rc == 0 and len(md_items) == 2, f"rc={rc} n={len(md_items)}")
check("maildir URIs keyed on Message-ID",
      any("#plain-1@example.com" in i["uri"] for i in md_items)
      and any("#rich-1@example.com" in i["uri"] for i in md_items),
      str([i["uri"] for i in md_items]))
rich = [t for u, t in read_all(md_items) if "rich-1" in u][0]
check("attachment name rides the title", "report.pdf" in rich.split("\n")[0], rich[:80])
check("html part stripped to text", "<p>" not in rich and "Hello" in rich and "World" in rich, rich[:120])
check("style content dropped", "body{color:red}" not in rich, rich[:120])
check("RFC2047 subject decoded",
      "Invoicen för november" in [t.split("\n")[0] for u, t in read_all(md_items) if "plain-1" in u][0],
      "")

rc2, md_items2 = run(MD)
check("maildir re-run stable uris", read_all(md_items) == read_all(md_items2), "unstable")

rc, mb_items = run(MBOX)
check("mbox detected by From_ line", rc == 0 and len(mb_items) == 2, f"rc={rc} n={len(mb_items)}")
uris = [u for u, _ in read_all(mb_items)]
check("mbox Message-ID in uri", any("mbox-1@example.com" in u for u in uris), str(uris))
check("mbox no-Message-ID uses content hash",
      all("@" not in u.split("#")[1] or "mbox-1" in u for u in uris if "work.mbox" in u)
      and len({u.split("#")[1] for u in uris}) == 2, str(uris))
check("every mail uri is maildir:// prefixed",
      all(u.startswith("maildir://") for u in uris), str(uris[:1]))

# hash stability for the no-Message-ID message across runs
_, mb_items2 = run(MBOX)
check("mbox re-run stable uris", read_all(mb_items) == read_all(mb_items2), "unstable")

rc, eml_items = run(EML)
check("single .eml recognized", rc == 0 and len(eml_items) == 1, f"rc={rc} n={len(eml_items)}")

rc, edir_items = run(EMLDIR)
check("folder of .eml recognized", rc == 0 and len(edir_items) == 2, f"rc={rc} n={len(edir_items)}")

rc, none_items = run(os.path.join(MD, "does-not-exist"))
check("missing path errors", rc == 1 and not none_items, f"rc={rc}")

rc, txt_items = run(BARE)
check("bare file without From_/eml ext still parsed as single message",
      rc == 0 and len(txt_items) == 1, f"rc={rc} n={len(txt_items)}")

print(f"\n{'ALL PASS' if not failures else 'FAILURES: ' + ', '.join(failures)}")
sys.exit(1 if failures else 0)
