# Word Rebirth — 生词重生

Words come back in stories.

Tap a word while reading; it returns in a new AI story, sense locked,
quality gate visible, every priority explained. Built for ForgeHacks
December 2026 (AI + Education).

## The loop
1. **Read** a short passage. Tap any target word — it is saved with the
   exact sense it had in that sentence (charge = a fee, not electricity).
2. **Long-press** a sentence for its translation when every word is known
   but the sentence still won't parse.
3. **Generate**: saved words return in a new scene. A visible quality
   gate checks each word appears at least twice, in the locked sense,
   in mostly B1–B2 vocabulary — and retries once, naming what failed.
4. **Answer** three questions. Missed words jump the queue and return
   first in a different scene; words you know sink, stretch their
   interval, and graduate after three good rounds. Only misses hurry back.

No account. Everything lives in your browser's localStorage.

## Run it
Open `index.html` — the day-1 skeleton runs the full loop with a mock
story so the flow can be demoed before the API is wired.

For real generation, run the proxy (key stays on the server, never in
page JS or this repo):

    UNISOUND_API_KEY=... python3 server/proxy.py

then point the page's generate step at `POST /api/story`.
`server/latency_test.py` measures direct-API latency with the short
product prompt.
