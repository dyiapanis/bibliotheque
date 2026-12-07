#!/usr/bin/env python3
"""Embedder-stamp contract: first touch claims, mismatches degrade, only reindex heals.

Direct-run: python3 tests/test_stamp.py (exit 0 = all pass).
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from core import store
from core.tools import tool_status

n = 0


def ok(cond, name):
    global n
    if not cond:
        raise SystemExit(f"FAIL ({n} passed before): {name}")
    n += 1


tmp = tempfile.mkdtemp(prefix="bib-stamp-")
c = store.connect(tmp)
try:
    ok(store.stamp_check(c, "A") is False, "first touch claims the stamp")
    ok(store.get_meta(c, "embedder") == "A", "claimed value persisted")
    ok(store.stamp_check(c, "A") is False, "same engine again -> not stale")
    ok(store.stamp_check(c, "B") is True, "different engine -> stale")
    ok(store.get_meta(c, "embedder") == "A", "mismatch never overwrites the stamp")
    store.set_meta(c, "embedder", "B")
    ok(store.stamp_check(c, "B") is False, "reindex rewrite clears staleness")

    st = store.embedder_status(c)
    ok(set(st) == {"store", "engine", "stale"}, "status block shape")
    ok(st["store"] == "B", "status reads the store stamp")
    ok("engine" in st and "stale" in st, "status carries both sides and the verdict")

    from core.engine import embedder_stamp
    stamp = embedder_stamp()
    ok(stamp.startswith("eg2@"), "engine stamp always begins eg2@ (resolved or unresolved)")

    # store stamp 'B' cannot equal a real engine stamp -> stale verdict on live stores
    ok(st.get("stale") is (stamp != "B"), "verdict matches engine-vs-store truth")

    out = tool_status(root=tmp)
    ok(isinstance(out.get("embedder"), dict), "tool_status carries the embedder block")

    # B1 regression: the eg2@unresolved sentinel (model-less lane) must never be
    # claimed — every subsequent real embedder would report stale until a full reindex.
    real = embedder_stamp()
    ok(real != "eg2@unresolved", "sanity: this lane resolves a real stamp")
    import core.engine as eng
    _orig_stamp = eng.embedder_stamp
    eng.embedder_stamp = lambda: "eg2@unresolved"  # plain-run monkeypatch: lazy import binds at call
    try:
        fresh = store.connect(os.path.join(tmp, "sentinel"))
        try:
            store.stamp_touch(fresh)
            ok(store.get_meta(fresh, "embedder") is None, "sentinel never claimed by stamp_touch")
            st2 = store.embedder_status(fresh)
            ok(st2["store"] is None, "status withholds the verdict on an unstamped store")
        finally:
            fresh.close()
    finally:
        eng.embedder_stamp = _orig_stamp
    realstore = store.connect(os.path.join(tmp, "after-sentinel"))
    try:
        store.stamp_touch(realstore)  # real stamp after the sentinel probe: claims normally
        ok(store.get_meta(realstore, "embedder") == real, "real first touch claims as before")
    finally:
        realstore.close()
finally:
    c.close()

print(f"{n} passed, 0 failed")
