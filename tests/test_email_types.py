#!/usr/bin/env python3
"""Contract tests for local email archives as native file types (ingest lane).

Run:  python3 tests/test_email_types.py
Real store + real walk + real fingerprint/reap; only embed_doc is swapped for a
deterministic fake (same shape as test_contract).
"""
from __future__ import annotations

import os
import shutil
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import numpy as np

from core import ingest, store

DIM = 16

failures: list[str] = []


def check(label: str, cond, detail: str = "") -> None:
    if cond:
        print(f"ok        {label}")
    else:
        print(f"FAIL      {label} — {detail}")
        failures.append(label)


ingest.embed_doc = lambda text: np.ones(DIM, dtype=np.float32) * (len(text) % 7)

BASE = os.path.join(REPO, "build", "test-fixtures", "email-types")
if os.path.isdir(BASE):
    shutil.rmtree(BASE)
MD = os.path.join(BASE, "Mail", "Work")          # a Maildir root
os.makedirs(os.path.join(MD, "cur"), exist_ok=True)
os.makedirs(os.path.join(MD, "new"), exist_ok=True)
os.makedirs(os.path.join(MD, "tmp"), exist_ok=True)

with open(os.path.join(MD, "new", "plain"), "w", encoding="utf-8") as fh:
    fh.write("From: a <a@example.com>\n"
             "Subject: =?utf-8?q?Invoicen_f=C3=B6r_november?=\n"
             "Message-ID: <plain-1@example.com>\n\n"
             "The invoice total is 3.400 kr, see attached.\n")

with open(os.path.join(MD, "cur", "rich"), "w", encoding="utf-8") as fh:
    fh.write("From: B <b@example.com>\n"
             "Subject: Newsletter\n"
             'Content-Type: multipart/mixed; boundary="XX"\n\n'
             "--XX\n"
             'Content-Type: text/html; charset="utf-8"\n\n'
             "<html><head><style>body{color:red}</style></head>"
             "<body><p>Hello<br>World</p></body></html>\n"
             "--XX\n"
             'Content-Disposition: attachment; filename="report.pdf"\n\n'
             "binary\n"
             "--XX--\n")

MBOX = os.path.join(BASE, "work.mbox")
with open(MBOX, "w", encoding="utf-8") as fh:
    fh.write("From a@example.com Mon Nov 02 09:00:00 2026\n"
             "From: a@example.com\nSubject: Alpha\nMessage-ID: <m1>\n\n"
             "body alpha, project kickoff tomorrow\n\n"
             "From b@example.com Tue Nov 03 09:00:00 2026\n"
             "From: b@example.com\nSubject: Beta\n\n"
             "body beta without a message id\n\n")

EMLDIR = os.path.join(BASE, "export")
os.makedirs(EMLDIR, exist_ok=True)
with open(os.path.join(EMLDIR, "m0.eml"), "w", encoding="utf-8") as fh:
    fh.write("From: c <c@example.com>\nSubject: Dir zero\n\n"
             "body zero with padding prose well past the fifty-character minimum gate\n")
with open(os.path.join(EMLDIR, "m1.eml"), "w", encoding="utf-8") as fh:
    fh.write("From: d <d@example.com>\nSubject: Dir one\n\n"
             "body one with padding prose well past the fifty-character minimum gate\n")

with open(os.path.join(BASE, "notes.txt"), "w", encoding="utf-8") as fh:
    fh.write("plain txt control file, long enough for the min-char gate\n" * 2)
# decoy: extensionless file OUTSIDE cur/new must NOT be treated as email
with open(os.path.join(BASE, "decoy-plain"), "w", encoding="utf-8") as fh:
    fh.write("decoy extensionless file outside any maildir\n" * 4)

root = os.path.join(BASE, "corpus")
c = store.connect(root)
res = ingest.index_dir(c, BASE)

expected_files = 6  # 2 maildir msgs + mbox + 2 eml + txt (decoy excluded)
check("walk indexes all six email/txt files", res["processed"] == expected_files,
      str(res))
check("decoy extensionless file skipped (outside cur/new)", res["skipped"] == 0
      and len(res["skipped_detail"]) == 0, str(res["skipped_detail"]))

rows = c.execute("SELECT DISTINCT uri FROM assets").fetchall()
uris = {r[0] for r in rows}
check("maildir cur/new child indexed by its path",
      os.path.join(MD, "new", "plain") in uris, str(sorted(uris)))
check("maildir rich child indexed", os.path.join(MD, "cur", "rich") in uris, "")
rich = "\n".join(s for (s,) in c.execute(
    "SELECT snippet FROM assets WHERE uri = ? ORDER BY span_start",
    (os.path.join(MD, "cur", "rich"),)))
check("mail title line carries subject", "(mail) Newsletter" in rich, rich[:80])
check("attachment name rides the title", "report.pdf" in rich.split("\n")[1], rich[:100])
check("html body stripped of tags", "<p>" not in rich and "Hello" in rich, rich[:120])
check("style content dropped", "body{color:red}" not in rich, rich[:120])
plain = "\n".join(s for (s,) in c.execute(
    "SELECT snippet FROM assets WHERE uri = ? ORDER BY span_start",
    (os.path.join(MD, "new", "plain"),)))
check("RFC2047 subject decoded", "Invoicen för november" in plain, plain[:80])

mb = "\n".join(s for (s,) in c.execute(
    "SELECT snippet FROM assets WHERE uri = ? ORDER BY span_start", (MBOX,)))
check("mbox indexed as one document at its file path", MBOX in uris, "")
check("mbox contains both messages", "Alpha" in mb and "Beta" in mb, mb[:120])

res2 = ingest.index_dir(c, BASE)
check("second run fully incremental (unchanged, no re-embed)",
      res2["added"] == 0 and res2["unchanged"] == expected_files
      and res2["processed"] == 0, str(res2))

# mbox append = fingerprint change = full re-extract (documented cost)
with open(MBOX, "a", encoding="utf-8") as fh:
    fh.write("From c@example.com Wed Nov 04 09:00:00 2026\n"
             "From: c@example.com\nSubject: Gamma\n\nbody gamma appended\n\n")
res3 = ingest.index_dir(c, BASE)
check("mbox append re-extracts the file", res3["processed"] == 1
      and res3["added"] > 0, str(res3))
mb3 = "\n".join(s for (s,) in c.execute(
    "SELECT snippet FROM assets WHERE uri = ? ORDER BY span_start", (MBOX,)))
check("mbox re-extract replaced rows cleanly (no stale Alpha/Beta dupes)",
      mb3.count("Alpha") == 1 and "Gamma" in mb3, mb3[:200])

# eml incremental: edit one file, only it re-indexes
with open(os.path.join(EMLDIR, "m0.eml"), "w", encoding="utf-8") as fh:
    fh.write("From: c <c@example.com>\nSubject: Dir zero amended\n\n"
             "body zero, amended with more detail and padding past the min gate\n")
res4 = ingest.index_dir(c, BASE)
check("edited eml re-indexes alone", res4["processed"] == 1, str(res4))

gone = shutil.rmtree(EMLDIR, ignore_errors=True)
res5 = ingest.index_dir(c, BASE)
check("deleted eml folder reaped", res5["reaped"] == 2
      and all(not u.startswith(EMLDIR) for u, in c.execute(
          "SELECT DISTINCT uri FROM assets")), str(res5["reaped_uris"]))

check("*.eml no longer in exclusion set", not ingest.excluded(
    os.path.join(BASE, "export", "m0.eml"), BASE), "")

# single-file lane: tool-style index_file on one .eml
one = os.path.join(EMLDIR, "restored.eml")
os.makedirs(EMLDIR, exist_ok=True)
with open(one, "w", encoding="utf-8") as fh:
    fh.write("From: e <e@example.com>\nSubject: Restored\n\n"
             "body restored with padding prose well past the fifty-character gate\n")
n, skip = ingest.index_file(c, one)
check("index_file handles a single .eml directly",
      n > 0 and not skip, f"n={n} skip={skip}")
check("extensionless junk outside maildir stays unsupported",
      ingest.index_file(c, os.path.join(BASE, "decoy-plain"))[0] == 0, "")

print(f"\n{'ALL PASS' if not failures else 'FAILURES: ' + ', '.join(failures)}")
sys.exit(1 if failures else 0)
