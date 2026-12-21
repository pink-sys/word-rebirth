#!/usr/bin/env python3
"""Word Rebirth story proxy — template. The API key lives ONLY in the
server environment (UNISOUND_API_KEY), never in the page JS or the repo.
Run:  UNISOUND_API_KEY=... python3 proxy.py   (listens on 127.0.0.1:8031)
POST /api/story  {"words":[{"word":"charge","sense":"a fee or price"}, ...]}
-> {"story": "...", "counts": {"charge": 2, ...}, "gate_passed": true}
Quality gate: every target word >=2 occurrences; on failure, one retry
with the missing words named, then return the best attempt + gate result
so the page can show the panel honestly instead of hiding a failure.
"""
import json, os, re, time, urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

KEY = os.environ.get("UNISOUND_API_KEY", "")
BASE = os.environ.get("UNISOUND_BASE", "https://maas-api.unisound.com/v1")
MODEL = os.environ.get("UNISOUND_MODEL", "u2-flash")

def call_model(words, retry_note=""):
    lines = "\n".join(f"- {w['word']} ({w['sense']})" for w in words)
    prompt = ("You are the story engine of an English vocabulary app. "
              "Write a short story for a CEFR B2 learner.\n\n"
              f"Target words (use each at least twice, in the exact sense given):\n{lines}\n\n"
              "Rules:\n- 220-260 words, at least 95% common B1-B2 vocabulary.\n"
              "- Natural story, a different scene from where the words were met.\n"
              "- After the story, 3 comprehension questions, 4 options each, answer marked."
              + retry_note)
    req = urllib.request.Request(
        BASE + "/chat/completions",
        data=json.dumps({"model": MODEL,
                         "messages": [{"role": "user", "content": prompt}]}).encode(),
        headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=120) as r:
        data = json.load(r)
    return data["choices"][0]["message"]["content"], round(time.time() - t0, 1)

def counts(text, words):
    return {w["word"]: len(re.findall(r"\b" + re.escape(w["word"]) + r"\b", text, re.I))
            for w in words}

class H(BaseHTTPRequestHandler):
    def do_POST(self):
        # /story is what remains after Caddy handle_path /word-rebirth/api/*
        if self.path not in ("/api/story", "/story") or not KEY:
            return self._send(404, {"error": "not found or key not configured"})
        words = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["words"]
        text, secs = call_model(words)
        c = counts(text, words)
        missing = [w for w, n in c.items() if n < 2]
        if missing:  # one honest retry, naming what failed the gate
            text, secs = call_model(words, "\n- Previous attempt failed: use "
                                    + ", ".join(missing) + " at least twice each.")
            c = counts(text, words)
            missing = [w for w, n in c.items() if n < 2]
        self._send(200, {"story": text, "counts": c,
                         "gate_passed": not missing, "seconds": secs})
    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass

if __name__ == "__main__":
    HTTPServer(("127.0.0.1", 8031), H).serve_forever()
