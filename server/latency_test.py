#!/usr/bin/env python3
"""Day-1 first job: direct-API, short-prompt latency retest.
The 19s seen inside 月溯 carried a ~22k-token system prompt; the product
sends a few hundred tokens, so measure the real number before designing
the waiting UI. Key from env only — never paste it into chat or a file
that gets committed.
Run on the server:  UNISOUND_API_KEY=... python3 latency_test.py
"""
import json, os, time, urllib.request

KEY = os.environ["UNISOUND_API_KEY"]
BASE = os.environ.get("UNISOUND_BASE", "https://maas-api.unisound.com/v1")
PROMPT = ("Write a 220-260 word CEFR B2 story using each word at least twice "
          "in the sense given: charge (a fee), reluctant (unwilling), "
          "allocate (distribute for a purpose), inevitable (certain to "
          "happen), subtle (not obvious). New scene, not a print shop.")

for i in range(3):
    req = urllib.request.Request(
        BASE + "/chat/completions",
        data=json.dumps({"model": "u2-flash",
                         "messages": [{"role": "user", "content": PROMPT}]}).encode(),
        headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=120) as r:
        data = json.load(r)
    text = data["choices"][0]["message"]["content"]
    print(f"run {i+1}: {time.time()-t0:.1f}s, {len(text.split())} words")
print("Decide from this: spinner copy only, or streaming display too?")
