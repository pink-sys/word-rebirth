#!/usr/bin/env python3
"""Word Rebirth story proxy. The API key lives ONLY in the server
environment (UNISOUND_API_KEY), never in the page JS or the repo.
Run:  UNISOUND_API_KEY=... python3 proxy.py   (listens on 127.0.0.1:8031)
POST /api/story  {"words":[{"word":"charge","sense":"a fee or price"}, ...]}
-> {"story": "...", "questions": [{question, options, answer_index, word}],
    "questions_text": "...", "counts": {"charge": 2, ...},
    "gate_passed": true, "seconds": 5.6, "attempts": 1}
Quality gate: every target word >=2 occurrences in the STORY BODY ONLY
(the questions are split off before counting, so a word appearing in a
question does not inflate the count). On failure, retry up to twice more
(3 attempts total) naming the missing words, then return the best attempt
+ gate result so the page can show the panel honestly.
Markdown the model emits (**bold**, # headings) is stripped server-side;
the page strips again defensively.
"""
import json, os, re, time, urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

KEY = os.environ.get("UNISOUND_API_KEY", "")
BASE = os.environ.get("UNISOUND_BASE", "https://maas-api.unisound.com/v1")
MODEL = os.environ.get("UNISOUND_MODEL", "u2-flash")
MAX_ATTEMPTS = 3

def call_model(words, retry_note=""):
    lines = "\n".join(f"- {w['word']} ({w['sense']})" for w in words)
    prompt = ("You are the story engine of an English vocabulary app. "
              "Write a short story for a CEFR B2 learner.\n\n"
              f"Target words (use each at least twice in the story itself, "
              f"in the exact sense given):\n{lines}\n\n"
              "Rules:\n"
              "- First line: a short title. Then the story, 220-260 words, "
              "at least 95% common B1-B2 vocabulary.\n"
              "- Natural story, a different scene from where the words were met.\n"
              "- Plain text only: no markdown, no asterisks, no bold.\n"
              "- After the story, write a line with exactly: Questions:\n"
              "- Then 3 comprehension questions about the story, each in "
              "exactly this format:\n"
              "1. <question>\n"
              "A) <option>\nB) <option>\nC) <option>\nD) <option>\n"
              "Answer: <letter>\n"
              "Word: <the one target word this question tests>\n"
              "- The questions must be about this story's characters and events."
              + retry_note)
    req = urllib.request.Request(
        BASE + "/chat/completions",
        data=json.dumps({"model": MODEL,
                         "messages": [{"role": "user", "content": prompt}]}).encode(),
        headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=120) as r:
        data = json.load(r)
    return data["choices"][0]["message"]["content"], time.time() - t0

def strip_markdown(text):
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text, flags=re.S)
    text = re.sub(r"(?<!\w)\*([^*\n]+)\*(?!\w)", r"\1", text)
    text = text.replace("**", "").replace("__", "")
    text = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", text)
    return text.strip()

def split_story_questions(text):
    """Return (story_body, questions_text). The questions must not be
    counted toward the quality gate."""
    # Primary: an explicit Questions / Comprehension questions heading line.
    m = re.search(r"(?im)^[ \t>*#-]*(?:comprehension\s+)?questions?\s*:?[ \t]*$",
                  text)
    if m:
        return text[:m.start()].strip(), text[m.end():].strip()
    # Fallback: first numbered question followed by A)/a) options.
    m = re.search(r"(?m)^[ \t]*1[.)]\s+.+\?\s*\n[ \t]*[Aa][.)]\s+", text)
    if m:
        return text[:m.start()].strip(), text[m.start():].strip()
    return text.strip(), ""

def parse_questions(qtext, words):
    """Parse numbered questions with A)-D) options. Returns [] on failure
    so the page can fall back honestly."""
    if not qtext:
        return []
    known = {w["word"].lower() for w in words}
    chunks = re.split(r"(?m)^[ \t]*(?:\d+[.)]|Q\d+[.:])\s+", qtext)
    out = []
    for chunk in chunks:
        chunk = chunk.strip()
        if not chunk:
            continue
        opt_re = re.compile(r"(?m)^[ \t]*([A-Da-d])[.)]\s+(.+?)\s*$")
        opts = [(m.group(1).upper(), m.group(2).strip())
                for m in opt_re.finditer(chunk)]
        if len(opts) < 2:
            continue
        first_opt = opt_re.search(chunk)
        question = " ".join(chunk[:first_opt.start()].split())
        question = strip_markdown(question)
        if not question:
            continue
        options = [strip_markdown(o) for _, o in opts]
        answer_index = None
        am = re.search(r"(?im)^[ \t]*(?:correct\s+)?answer\s*[:\-]?\s*\(?([A-Da-d])\b",
                       chunk)
        if am:
            letter = am.group(1).upper()
            letters = [l for l, _ in opts]
            if letter in letters:
                answer_index = letters.index(letter)
        word = None
        wm = re.search(r"(?im)^[ \t]*word\s*[:\-]\s*([A-Za-z-]+)", chunk)
        if wm and wm.group(1).lower() in known:
            word = wm.group(1).lower()
        out.append({"question": question, "options": options,
                    "answer_index": answer_index, "word": word})
    return out

def counts(text, words):
    return {w["word"]: len(re.findall(r"\b" + re.escape(w["word"]) + r"\b",
                                      text, re.I))
            for w in words}

def generate(words):
    """Up to MAX_ATTEMPTS tries; keep the best (fewest missing words)."""
    best = None
    total_secs = 0.0
    retry_note = ""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        text, secs = call_model(words, retry_note)
        total_secs += secs
        story_raw, qtext = split_story_questions(text)
        story = strip_markdown(story_raw)
        c = counts(story, words)          # story body only, not questions
        missing = [w for w, n in c.items() if n < 2]
        result = {"story": story,
                  "questions": parse_questions(qtext, words),
                  "questions_text": strip_markdown(qtext),
                  "counts": c,
                  "gate_passed": not missing,
                  "seconds": round(total_secs, 1),
                  "attempts": attempt}
        if best is None or len(missing) < len(best[0]):
            best = (missing, result)
        if not missing:
            return result
        retry_note = ("\n- Previous attempt failed the quality gate: use "
                      + ", ".join(missing)
                      + " at least twice each inside the story itself "
                        "(appearances in the questions do not count).")
    return best[1]

class H(BaseHTTPRequestHandler):
    def do_POST(self):
        # /story is what remains after Caddy handle_path /word-rebirth/api/*
        if self.path not in ("/api/story", "/story") or not KEY:
            return self._send(404, {"error": "not found or key not configured"})
        try:
            words = json.loads(
                self.rfile.read(int(self.headers["Content-Length"])))["words"]
            self._send(200, generate(words))
        except Exception as e:  # upstream failure: honest error, no key leak
            self._send(502, {"error": f"story generation failed: {type(e).__name__}"})
    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass

if __name__ == "__main__":
    HTTPServer(("127.0.0.1", 8031), H).serve_forever()
