#!/usr/bin/env python3
"""Re-embed a store with the currently-loaded embedder (embedder-stamp migration).

Clears all fingerprints, then walks every given path through the normal indexer
(same semantics as ingest_dir — the cleared fingerprints force every supported
file to re-embed instead of skipping as unchanged). On completion the store's
embedder stamp is rewritten, which clears status's stale_embedder flag.

Retrieval stays live during the walk: index commits are per-file, so a crash
mid-walk leaves a consistent, partially re-embedded store whose status still
reports stale_embedder=true until the next run completes. Orphaned URIs (source
deleted) are only purged from walked roots (reap_missing). The store's stamp is
rewritten ONLY when the walk covered every stored URI: a partial re-walk leaves
old-embedder vectors outside the supplied roots, and stamping those as current
would be a lie — status stays stale until the remaining roots are re-walked.

Direct-run: python3 scripts/reindex.py [--root ROOT] PATH [PATH ...]
"""
import argparse
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from core import ingest as ing  # noqa: E402
from core import store  # noqa: E402
from core.engine import embedder_stamp  # noqa: E402
from core.tools import DEFAULT_ROOT  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="Re-embed the given source roots "
                                             "with the currently-loaded embedder.")
    ap.add_argument("paths", nargs="+", help="source roots to re-walk (required: the "
                                             "store does not remember them)")
    ap.add_argument("--root", default=None, help="corpus root (default: config/env)"
                    )
    a = ap.parse_args()
    root = a.root or DEFAULT_ROOT
    roots = [os.path.expanduser(p) for p in a.paths]
    bad = [p for p in roots if not os.path.exists(p)]
    if bad:
        print("no such path:", ", ".join(bad), file=sys.stderr)
        return 1
    c = store.connect(root)
    try:
        # Nothing is deleted before the roots check: a typo'd run must not
        # fingerprint-wipe a healthy store.
        c.execute("DELETE FROM fingerprints")
        c.commit()
        total_added = 0
        for p in roots:
            res = ing.index_dir(c, p)
            total_added += res["added"]
            print(f"[{p}]", res)
        # The one-fact check per URI: fingerprints were wiped at the start, so a
        # stored URI without one was never visited by this walk.
        uncovered = c.execute(
            "SELECT COUNT(*) FROM assets WHERE uri NOT IN (SELECT uri FROM fingerprints)"
        ).fetchone()[0]
        if uncovered:
            print(f"WARNING: {uncovered} URI(s) outside the supplied roots still carry "
                  "old-embedder vectors; stamp NOT rewritten (status stays stale until "
                  "they are re-walked).", file=sys.stderr)
            print(f"reindex partial: {total_added} rows added; no embedder stamp written")
            return 0
        stamp = embedder_stamp()
        store.set_meta(c, "embedder", stamp)
        print(f"reindex complete: {total_added} rows added; embedder stamp -> {stamp}")
        return 0
    finally:
        c.close()


if __name__ == "__main__":
    raise SystemExit(main())
