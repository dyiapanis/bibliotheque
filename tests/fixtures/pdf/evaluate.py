#!/usr/bin/env python3
"""Evaluate the Bibliotheque PDF extraction quality gate: pypdf vs pdfminer.six
(+ system pdftotext as reference metrics only, excluded from selection).

Assertion rules from manifest.json:
  normal  -> extraction succeeds, every expected snippet found in required order,
             zero U+FFFE/U+FFFF/U+FFFD
  scanned -> extraction succeeds with normalized text empty
  corrupt -> extraction must raise

Run with the candidate libraries installed:
  python evaluate.py
Writes report.json next to this file. Optional: --dump <fixture-id> prints the
raw extracted text of that fixture per candidate (for diagnosing fixture bugs).
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
FORBIDDEN = ("\ufffe", "\uffff", "\ufffd")


def norm(s):
    return re.sub(r"\s+", " ", s or "").strip()


def order_ok(text, snippets):
    pos = 0
    for s in snippets:
        i = text.find(s, pos)
        if i < 0:
            return False, f"snippet missing or out of required order: {s!r}"
        pos = i + len(s)
    return True, ""


def ex_pypdf(path):
    try:
        import logging
        logging.getLogger("pypdf").setLevel(logging.ERROR)  # suppress recoverable-parse warnings for corrupt fixtures
        from pypdf import PdfReader
    except Exception as e:
        return None, f"import failed: {e}"
    try:
        r = PdfReader(path)
        text = "\n".join((p.extract_text() or "") for p in r.pages)
        return text, None
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


def ex_pdfminer(path):
    try:
        from pdfminer.high_level import extract_text
    except Exception as e:
        return None, f"import failed: {e}"
    try:
        return extract_text(path), None
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


def ex_pdftotext(path):
    try:
        p = subprocess.run(["pdftotext", "-enc", "UTF-8", path, "-"],
                           capture_output=True, timeout=60)
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"
    if p.returncode != 0:
        return None, f"exit {p.returncode}: {p.stderr.decode('utf-8', 'replace').strip()[:200]}"
    return p.stdout.decode("utf-8", "replace"), None


def evaluate(fn, fixtures):
    results = []
    failures = 0
    t_all = time.time()
    for fx in fixtures:
        path = os.path.join(HERE, "fixtures", fx["file"])
        if not os.path.exists(path):
            results.append({"id": fx["id"], "kind": fx["kind"], "ok": False,
                            "detail": "fixture file missing", "seconds": 0.0})
            failures += 1
            continue
        t0 = time.time()
        text, err = fn(path)
        dt = round(time.time() - t0, 3)
        ok, detail = True, ""
        if fx["kind"] == "corrupt":
            if err is None:
                ok, detail = False, f"expected extraction to raise, got text length {len(norm(text))}"
        elif err is not None:
            ok, detail = False, f"unexpected error: {err}"
        else:
            bad = [f"U+{ord(ch):04X}" for ch in text if ch in FORBIDDEN]
            if bad:
                ok, detail = False, f"forbidden replacement chars: {bad[:5]}"
            elif fx["kind"] == "normal":
                ok, detail = order_ok(norm(text), fx["expected"])
            elif fx["kind"] == "scanned":
                if norm(text) != "":
                    ok, detail = False, f"expected empty text, got {norm(text)[:120]!r}"
        if not ok:
            failures += 1
        results.append({"id": fx["id"], "kind": fx["kind"], "ok": ok,
                        "detail": detail, "seconds": dt})
    return {"results": results, "failures": failures, "seconds": round(time.time() - t_all, 2)}


def versions():
    v = {}
    try:
        import pypdf
        v["pypdf"] = pypdf.__version__
    except Exception:
        pass
    try:
        import pdfminer
        v["pdfminer.six"] = pdfminer.__version__
    except Exception:
        pass
    w = shutil.which("pdftotext")
    if w:
        try:
            p = subprocess.run(["pdftotext", "-v"], capture_output=True)
            first = p.stderr.decode().strip().splitlines()
            v["pdftotext"] = first[0] if first else w
        except Exception:
            v["pdftotext"] = w
    return v


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dump", metavar="FIXTURE_ID", help="print raw extracted text for one fixture")
    args = ap.parse_args()

    with open(os.path.join(HERE, "manifest.json"), encoding="utf-8") as fh:
        fixtures = json.load(fh)["fixtures"]

    candidates = {
        "pypdf": (ex_pypdf, {}),
        "pdfminer.six": (ex_pdfminer, {}),
    }
    if shutil.which("pdftotext"):
        candidates["pdftotext (reference only)"] = (ex_pdftotext, {})

    if args.dump:
        fx = next((f for f in fixtures if f["id"] == args.dump), None)
        if not fx:
            raise SystemExit(f"no such fixture id: {args.dump}")
        path = os.path.join(HERE, "fixtures", fx["file"])
        for name, (fn, _) in candidates.items():
            text, err = fn(path)
            print(f"===== {name} / {fx['id']} ({fx['kind']}) =====")
            print("ERROR: " + err if err else repr(norm(text)))
        return

    results = {name: evaluate(fn, fixtures) for name, (fn, _) in candidates.items()}

    # informational metric: does the candidates' TEXT extraction surface acroform values?
    fval = {}
    form_path = os.path.join(HERE, "fixtures", "form-textfield.pdf")
    if os.path.exists(form_path):
        for name, (fn, _) in candidates.items():
            text, err = fn(form_path)
            fval[name] = (err is None and "Ada Lovelace" in text)

    sha = {fx["id"]: hashlib.sha256(open(os.path.join(HERE, "fixtures", fx["file"]), "rb").read()).hexdigest()
           for fx in fixtures if os.path.exists(os.path.join(HERE, "fixtures", fx["file"]))}

    # selection: fewest failing fixtures among library candidates; pdftotext is reference-only
    lib_fail = {k: v["failures"] for k, v in results.items() if "reference only" not in k}
    best = min(lib_fail.values())
    winners = [k for k, n in lib_fail.items() if n == best]
    winner = winners[0] if len(winners) == 1 else "tie"

    report = {
        "gate": "bibliotheque-pdf-extraction-quality",
        "fixture_count": len(fixtures),
        "fixture_sha256": sha,
        "versions": versions(),
        "candidates": {},
        "form_field_value_in_extracted_text": fval,
        "selection": {
            "winner": winner,
            "failures_by_candidate": lib_fail,
            "rule": "fewest failing fixtures across all assertions; pdftotext excluded (reference only)",
        },
    }
    for name, res in results.items():
        failed_ids = [r["id"] for r in res["results"] if not r["ok"]]
        report["candidates"][name] = {**res, "failed_ids": failed_ids}
    reference = report["candidates"].get("pdftotext (reference only)")
    if reference is not None:
        reference["note"] = "reference metrics only, not a selection candidate"

    with open(os.path.join(HERE, "report.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)

    print(f"gate: {len(fixtures)} fixtures")
    for name, res in results.items():
        ver = report["versions"].get(name.split(" (")[0], "?")
        fid = report["candidates"][name]["failed_ids"]
        print(f"{name:28s} v{ver:<12} failures: {res['failures']:2d}  "
              f"failed: {fid or 'none'}  extraction+checks: {res['seconds']}s")
    print(f"selection: {winner}  (rule: {report['selection']['rule']})")
    for name, res in results.items():
        for r in res["results"]:
            if not r["ok"]:
                print(f"  FAILURE {name}/{r['id']} [{r['kind']}]: {r['detail']}")


if __name__ == "__main__":
    main()
