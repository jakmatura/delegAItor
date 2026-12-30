#!/usr/bin/env python3
"""Summarize bench/out ledgers: per arm rounds, seconds, winner, and a diff-similarity measure of diversity."""
import glob, json, os, re, subprocess, sys, difflib, collections
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
rows = collections.defaultdict(list)
for f in sorted(glob.glob(os.path.join(OUT, "ledger-*.jsonl"))):
    arm = re.match(r"ledger-(.+)-\d+\.jsonl", os.path.basename(f)).group(1)
    ev = [json.loads(l) for l in open(f) if l.strip()]
    rr = next((e for e in ev if e["event"] == "race_result"), None)
    ver = [e for e in ev if e["event"] == "verify" and e.get("round") == 1]
    done = next((e for e in ev if e["event"] == "done"), {})
    rows[arm].append(dict(ledger=os.path.basename(f), state=done.get("state"), rounds=rr and rr["rounds"],
                          seconds=rr and rr["seconds"], winner=rr and rr["winner"],
                          r1_fail=sum(1 for e in ver if not e["ok"]), r1_n=len(ver),
                          claims=[e.get("claim") for e in ev if e["event"] == "claim"]))
for arm, rs in rows.items():
    print(f"== {arm}  (n={len(rs)})")
    for r in rs:
        print("  ", {k: v for k, v in r.items() if k != "claims"})
        if r["claims"]:
            c = r["claims"]
            sim = [difflib.SequenceMatcher(None, a, b).ratio() for i, a in enumerate(c) for b in c[i + 1:] if a and b]
            print("     claims:", c, "similarity", [round(x, 2) for x in sim])
