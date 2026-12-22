# Word Rebirth — 生词重生

Words come back in stories.

Tap a word while reading; it returns in a new AI story, sense locked,
quality gate visible, every priority explained.
Built for ForgeHacks December 2026 (AI + Education).

You don't need to tell the AI what you don't know—every word you tap
into its meaning will become the next story written just for you.

**Try it:** https://yuesu-relay.duckdns.org/word-rebirth/

## The loop

1. **Read** a passage at your CEFR level — A2, B1, B2, or C1,
   three passages each (twelve included), chosen on Home — in the
   Read view. Or tap **Generate a new passage with AI**: the proxy
   writes a fresh passage at your level in a random scene, with
   five new target words your word bank doesn't have yet; it is
   kept on the device, and "next passage" still rotates the
   presets. Tap **any**
   word to see what it means *in this sentence*. Target words save
   automatically with that sense locked (charge = a fee, not electricity,
   not an accusation); any other word joins the word bank only if you
   tap "Add".
2. **Long-press** a sentence for a full-sentence translation (Chinese,
   Japanese, Spanish, or Korean; in English-only mode, a
   simple-English paraphrase) plus a structure
   breakdown (main clause, subordinate clauses, modifiers, and how they
   fit together), for the moments when every word is familiar but the
   sentence still won't parse.
3. **Generate**: saved words return inside a brand-new story
   written at your chosen level (length, vocabulary band, and
   sentence complexity follow it). Scenes come
   from a pool of 22 settings, avoiding your recent stories; at most six
   words per story, missed words first. A visible quality gate checks
   every target word appears at least twice in the story body (quiz
   questions don't count) and shows each word's count and locked sense.
   If the gate still fails after retries, the app says so instead of
   hiding it.
4. **Answer** comprehension questions. A missed word is marked and jumps
   the queue — it returns first in the next story, in yet another scene.
   Three correct answers in a row, or "I know this now", and the word
   graduates out of the pool, progress (●●○ 2/3) visible the whole way.

Plus: hear any word, sentence, or the full text read aloud; keep your
last 20 generated stories to re-read; export the word bank as CSV or
Anki cards; definitions in Chinese, English-only, Japanese, Spanish,
or Korean (UI copy follows in Japanese, Spanish, and Korean modes),
chosen on first open and switchable anytime.

No account. Your word bank, progress, story history, and the latest
AI passage, plus one pre-generated in the background so the next
AI passage opens instantly, live in your browser's localStorage. Passage and story
generation, in-context definitions,
sentence translation, and pronunciation go through a small server proxy,
so no API key ever reaches the page or this repo.

Tap-to-save readers and AI-generated stories both exist already. This
project is the loop between them, with three things made explicit: the
sense is locked to the sentence where you met the word, the quality
gate is visible instead of a black box, and every priority change is
explained ("missed → comes back first") rather than hidden in a
scheduler.

## How it works

- `index.html` — the whole app: vanilla HTML/CSS/JS, no framework,
  three views (Home / Read / Words), twelve preset passages
  (A2/B1/B2/C1 × 3) with five-language glosses and translations.
- `server/proxy.py` — a small Python proxy. It calls the Unisound
  u2-flash model (OpenAI-compatible) for passages, stories,
  definitions, and translations, and u2-tts for pronunciation
  (disk-cached), reading the key from a server environment variable.
  The quality gate is enforced server-side: occurrences are counted
  in the story body only, and the proxy retries (up to three
  attempts) naming the missing words. AI passages are validated the
  same way: every target word must be new to the reader's bank,
  appear in the text, and carry an English gloss plus the reader's
  current definition language (only that one, for speed; other
  languages backfill via the define endpoint when the reader
  switches language and taps the word) plus a sense-lock note, or
  the reply is retried.

## Run it

Open `index.html` in a browser. For live generation, run the proxy with
your own key and serve the page next to it:

    UNISOUND_API_KEY=... python3 server/proxy.py

The page expects the proxy at `/word-rebirth/api/*`
(`passage`, `story`, `define`, `translate`, `tts`).
