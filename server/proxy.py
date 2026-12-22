#!/usr/bin/env python3
"""Word Rebirth story proxy. The API key lives ONLY in the server
environment (UNISOUND_API_KEY), never in the page JS or the repo.
Run:  UNISOUND_API_KEY=... python3 proxy.py   (listens on 127.0.0.1:8031)
POST /api/story  {"level":"B2",
                  "words":[{"word":"charge","sense":"a fee or price"}, ...],
                  "avoid":["The Old Cabinet — scene: Fishing boat", ...]}
"level" is the reader's CEFR level (A2/B1/B2/C1, default B2): story
length, vocabulary band and sentence complexity follow it.
-> {"story": "...", "questions": [{question, options, answer_index, word}],
    "questions_text": "...", "counts": {"charge": 2, ...},
    "gate_passed": true, "seconds": 5.6, "attempts": 1,
    "scene": "Fishing boat"}
Scene diversity: each story is assigned a scene drawn at random from a
pool (never the café/bakery/small-shop rut), excluding scenes the server
served recently and any scene/title the page sends in "avoid" (its last
few history entries), so consecutive stories land somewhere new.
Quality gate: every target word >=2 occurrences in the STORY BODY ONLY
(the questions are split off before counting, so a word appearing in a
question does not inflate the count). On failure, retry up to twice more
(3 attempts total) naming the missing words, then return the best attempt
+ gate result so the page can show the panel honestly.
Markdown the model emits (**bold**, # headings) is stripped server-side;
the page strips again defensively.

POST /api/passage  {"level": "B2", "lang": "zh", "exclude": ["charge", ...]}
-> {"title": "...", "level": "B2", "lang": "zh", "scene": "Fishing boat",
    "sentences": ["...", ...],
    "targets": [{"word": "...", "pos": "n.", "sense_en": "...",
                 "sense_zh": "...",
                 "locked": "NOT ...", "locked_zh": "..."} x5],
    "seconds": 6.1, "attempts": 1}
A fresh reading passage at the reader's CEFR level, in a random scene
from the same pool, with 5 new target words (never ones already in
the reader's word bank, sent as "exclude"). Every target must appear
in the passage in its base form. To keep generation fast, each target
carries only the English gloss plus the reader's current language
("lang": zh/ja/es/ko; "en" is English only) and the matching
sense-lock notes; other languages are filled in later via /api/define
when the reader switches language and taps the word. Replies that
fail validation are retried (up to three attempts) naming the problem.

POST /api/define  {"word": "budget", "sentence": "...the sentence...",
                   "lang": "zh"|"en"|"ja"|"es"|"ko"}
-> {"word": "budget", "pos": "n.", "sense_en": "...", "sense_zh": "...",
    "sense_ja": "...", "sense_es": "...", "sense_ko": "..."}
The sense is the one the word carries in that sentence; all five glosses
come back in one call, "lang" says which one the reader needs.

POST /api/translate  {"sentence": "...", "lang": "zh"|"en"|"ja"|"es"|"ko"}
-> {"zh": "...", "structure": "主句：...\\n..."} or
   {"en": "...", "structure": "Main clause: ...\\n..."}
Long-press sentence help: Chinese translation by default, or a
simple-English paraphrase, or a Japanese / Spanish / Korean
translation. The
same single model call also breaks the sentence into main clause /
subordinate clauses / modifiers plus a one-line explanation, in the
reader's language. Cached both sides, per language.
POST /api/tts  {"text": "morning"}  -> audio/mpeg bytes
Pronunciation via Unisound u2-tts over its WebSocket sync API
(wss://maas-api.unisound.com/v1/ws/tts?model=u2-tts, English voice
en_female_jane); there is no OpenAI-style /audio/speech endpoint.
Synthesized audio is cached on disk (tts-cache/ next to this file's
parent directory), so a word or sentence is only synthesized once.
The page needs this because some Android browsers (vivo) have no
speechSynthesis at all.
(Caddy strips /word-rebirth/api, so /passage, /define, /story,
/translate and /tts are accepted too.)
"""
import base64, hashlib, json, os, random, re, socket, ssl, struct
import time, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY = os.environ.get("UNISOUND_API_KEY", "")
BASE = os.environ.get("UNISOUND_BASE", "https://maas-api.unisound.com/v1")
MODEL = os.environ.get("UNISOUND_MODEL", "u2-flash")
MAX_ATTEMPTS = 3
# Insurance: the page already picks at most 6 words (missed first);
# a bigger list makes the quality gate fail and retries double the
# wait, so anything beyond 6 is dropped here too.
MAX_WORDS = 6
TTS_MODEL = os.environ.get("UNISOUND_TTS_MODEL", "u2-tts")
TTS_VOICE = os.environ.get("UNISOUND_TTS_VOICE", "en_female_jane")
TTS_CACHE_DIR = os.environ.get(
    "TTS_CACHE_DIR",
    os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "tts-cache"))

# Scene pool: (label returned to the page, setting given to the model,
# keywords that mark the scene as used in an "avoid" title/scene string).
# Deliberately no café, bakery or small shop — that rut is the point.
SCENES = [
    ("Train station at night", "a train station late at night",
     ["train station", "night train"]),
    ("Hospital waiting room", "a hospital waiting room in the early morning",
     ["hospital"]),
    ("Farm at harvest", "a farm during the harvest",
     ["farm", "harvest"]),
    ("Space station", "a small space station orbiting Earth",
     ["space station", "orbit"]),
    ("Football team training", "a school football team's training session",
     ["football"]),
    ("Museum night shift", "a museum during the night guard's shift",
     ["museum"]),
    ("Fishing boat", "a fishing boat out at sea before dawn",
     ["fishing", "fishing boat"]),
    ("School science fair", "a school science fair",
     ["science fair"]),
    ("Mountain weather station", "a weather station on top of a mountain",
     ["weather station"]),
    ("Old bookshop", "an old second-hand bookshop",
     ["bookshop", "bookstore"]),
    ("Community garden", "a community garden shared by neighbours",
     ["community garden", "garden"]),
    ("Airport lost-and-found", "an airport lost-and-found office",
     ["airport", "lost-and-found", "lost and found"]),
    ("Lighthouse", "a lighthouse on a rocky coast during a storm",
     ["lighthouse"]),
    ("Fire station", "a fire station on a quiet afternoon",
     ["fire station", "firefighter"]),
    ("Film set", "a film set shooting a scene in an old street",
     ["film set", "movie set"]),
    ("Observatory", "an observatory on a clear night",
     ["observatory", "telescope"]),
    ("Research ship", "a research ship studying the ocean",
     ["research ship"]),
    ("Mountain rescue team", "a mountain rescue team base",
     ["mountain rescue", "rescue team"]),
    ("Puppet theatre", "a small puppet theatre before a show",
     ["puppet"]),
    ("Robot workshop", "a workshop where students build robots",
     ["robot"]),
    ("Ice rink", "an ice rink during a skating lesson",
     ["ice rink", "skating"]),
    ("Botanical greenhouse", "a botanical garden greenhouse full of rare plants",
     ["greenhouse", "botanical"]),
]

# Scenes this server process served most recently; excluded from the next
# draw so back-to-back generations differ even without a client "avoid".
_recent_scenes = []

def pick_scene(avoid):
    avoid_text = " ".join(avoid).lower()
    pool = [s for s in SCENES
            if s[0] not in _recent_scenes
            and not any(k in avoid_text for k in s[2])]
    if not pool:  # everything excluded: relax the avoid filter, keep recent
        pool = [s for s in SCENES if s[0] not in _recent_scenes] or SCENES
    scene = random.choice(pool)
    _recent_scenes.append(scene[0])
    del _recent_scenes[:-5]
    return scene

# Story difficulty per CEFR level: (learner, length/vocabulary rule).
LEVEL_SPECS = {
    "A2": ("a CEFR A2 learner",
           "150-190 words, at least 95% common A1-A2 vocabulary, "
           "short simple sentences, mostly present and past simple"),
    "B1": ("a CEFR B1 learner",
           "190-230 words, at least 95% common A2-B1 vocabulary, "
           "simple sentences with some linking words "
           "(because, but, so, when)"),
    "B2": ("a CEFR B2 learner",
           "220-260 words, at least 95% common B1-B2 vocabulary"),
    "C1": ("a CEFR C1 learner",
           "260-320 words, rich but clear vocabulary, varied "
           "sentence structures including subordinate clauses"),
}

def call_model(words, scene, avoid, retry_note="", level="B2"):
    lines = "\n".join(f"- {w['word']} ({w['sense']})" for w in words)
    avoid_note = ""
    if avoid:
        avoid_note = ("- Do not reuse the setting, characters, or title "
                      "pattern of these recent stories: "
                      + "; ".join(f'"{a}"' for a in avoid) + ".\n")
    learner, band = LEVEL_SPECS.get(level, LEVEL_SPECS["B2"])
    prompt = ("You are the story engine of an English vocabulary app. "
              f"Write a short story for {learner}.\n\n"
              f"Target words (use each at least twice in the story itself, "
              f"in the exact sense given):\n{lines}\n\n"
              "Rules:\n"
              f"- First line: a short title. Then the story, {band}.\n"
              f"- Set the whole story in this scene: {scene[1]}. It must be "
              "a different scene from where the words were met, and it must "
              "not be a café, a bakery, or a small shop.\n"
              + avoid_note +
              "- Plain text only: no markdown, no asterisks, no bold.\n"
              "- After the story, write a line with exactly: Questions:\n"
              "- Then 3 comprehension questions about the story, each in "
              "exactly this format:\n"
              "1. <question>\n"
              "A) <option>\nB) <option>\nC) <option>\nD) <option>\n"
              "Answer: <letter>\n"
              "Word: <the one target word this question tests>\n"
              "- The questions must be about this story's characters and events, "
              "at the same level as the story."
              + retry_note)
    return chat(prompt, timeout=120)

def chat(prompt, timeout=60):
    req = urllib.request.Request(
        BASE + "/chat/completions",
        data=json.dumps({"model": MODEL,
                         "messages": [{"role": "user", "content": prompt}]}).encode(),
        headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    return data["choices"][0]["message"]["content"], time.time() - t0

# In-memory define cache: same word in the same sentence is never asked
# twice while the service runs (the page caches in localStorage too).
_define_cache = {}

def define(word, sentence, lang="zh"):
    word = word.strip().lower()
    sentence = " ".join(str(sentence or "").split())[:500]
    if not re.fullmatch(r"[a-z][a-z'-]{0,40}", word):
        raise ValueError("bad word")
    key = (word, sentence)
    if key in _define_cache:
        return _define_cache[key]
    if lang not in ("zh", "en", "ja", "es", "ko"):
        lang = "zh"
    prompt = ("You are the dictionary of an English vocabulary app for a "
              "CEFR B2 learner.\n"
              f'In this sentence: "{sentence}"\n'
              f'What does the word "{word}" mean here, in this exact '
              "context (not its other senses)?\n"
              "Reply with ONLY a JSON object, no markdown, in this shape:\n"
              '{"pos": "n.", "sense_en": "a short simple-English meaning", '
              '"sense_zh": "简短中文释义", "sense_ja": "短い日本語の意味", '
              '"sense_es": "significado breve en español", '
              '"sense_ko": "짧은 한국어 뜻"}\n'
              "pos is one of n. / v. / adj. / adv. / prep. / pron. / "
              "conj. / det. / interj. Keep sense_en under 12 words; "
              "sense_zh, sense_ja, sense_es and sense_ko are short "
              "glosses of the same sense.")
    text, _ = chat(prompt, timeout=60)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no JSON in model reply")
    d = json.loads(m.group(0))
    out = {"word": word,
           "pos": str(d.get("pos", "")).strip()[:12],
           "sense_en": strip_markdown(str(d.get("sense_en", "")))[:160],
           "sense_zh": strip_markdown(str(d.get("sense_zh", "")))[:80],
           "sense_ja": strip_markdown(str(d.get("sense_ja", "")))[:80],
           "sense_es": strip_markdown(str(d.get("sense_es", "")))[:80],
           "sense_ko": strip_markdown(str(d.get("sense_ko", "")))[:80]}
    # The gloss the reader asked for must be there; the others ride
    # along for language switching but may be empty on a bad reply.
    need = {"zh": "sense_zh", "ja": "sense_ja",
            "es": "sense_es", "ko": "sense_ko"}.get(lang)
    if not out["sense_en"] or (need and not out[need]):
        raise ValueError("incomplete definition")
    _define_cache[key] = out
    return out

_translate_cache = {}

def translate(sentence, lang="zh"):
    sentence = " ".join(str(sentence or "").split())[:500]
    if not sentence or not re.search(r"[A-Za-z]", sentence):
        raise ValueError("bad sentence")
    if lang not in ("zh", "en", "ja", "es", "ko"):
        lang = "zh"
    key = (sentence, lang)
    if key in _translate_cache:
        return _translate_cache[key]
    # One call returns both the translation/paraphrase and a structure
    # breakdown (main clause / subordinate clauses / modifiers + a
    # one-line explanation), so the long-press card needs no second
    # request. The explanation follows the reader's language.
    if lang == "en":
        # For readers who do not read Chinese: restate the sentence in
        # simpler English instead of translating it.
        prompt = ("You help a CEFR B2 learner read English sentences.\n"
                  f'Sentence: "{sentence}"\n'
                  "Reply with ONLY a JSON object, no markdown, in this "
                  "shape:\n"
                  '{"text": "the sentence rewritten in simpler English, '
                  'same meaning, common words", '
                  '"structure": "Main clause: <exact words from the '
                  'sentence> (what it does)\\n'
                  'Clause/modifier: <exact words> (what it adds)\\n'
                  'In short: <one simple sentence explaining how the '
                  'parts fit together>"}\n'
                  "Structure rules: 2-4 lines, quote exact fragments of "
                  "the sentence, name each part (main clause, relative "
                  "clause, time clause, reason clause, participle "
                  "phrase, prepositional phrase...). If it is one "
                  "simple clause, say so in one line instead of "
                  "inventing parts. Simple English only, under 60 words "
                  "for the whole structure.")
    elif lang == "ja":
        prompt = ("あなたはCEFR B2の英語学習者が英文を読むのを助けます。\n"
                  f'文："{sentence}"\n'
                  "JSONオブジェクトだけを返してください。markdownは不要です。形式：\n"
                  '{"text": "自然で分かりやすい日本語訳", '
                  '"structure": "主節：<文の原文の断片>（役割の説明）\\n'
                  '従属節／修飾：<文の原文の断片>（何を補っているか）\\n'
                  'まとめ：<各部分がどう組み合わさるかを一文で>"}\n'
                  "構造のルール：2〜4行で、文の原文の断片を引用し、"
                  "各部分の種類を示してください（主節、関係詞節、"
                  "時を表す副詞節、理由を表す副詞節、分詞句、"
                  "前置詞句など）。単純な一文なら、無理に分けず"
                  "主語＋動詞を一行で説明してください。日本語で説明し、"
                  "構造部分は全体で180字以内にしてください。")
    elif lang == "es":
        prompt = ("Ayudas a un estudiante de inglés de nivel CEFR B2 "
                  "a leer frases en inglés.\n"
                  f'Frase: "{sentence}"\n'
                  "Responde SOLO con un objeto JSON, sin markdown, "
                  "con esta forma:\n"
                  '{"text": "traducción natural y sencilla al español", '
                  '"structure": "Oración principal: <fragmento exacto '
                  'de la frase> (qué hace)\\n'
                  'Subordinada/modificador: <fragmento exacto> '
                  '(qué añade)\\n'
                  'En resumen: <una frase sencilla que explique cómo '
                  'encajan las partes>"}\n'
                  "Reglas de estructura: 2-4 líneas, cita fragmentos "
                  "exactos de la frase y nombra cada parte (oración "
                  "principal, subordinada de relativo, de tiempo, de "
                  "causa, participio, sintagma preposicional...). Si "
                  "es una sola oración simple, dilo en una línea en "
                  "vez de inventar partes. Explica en español, con "
                  "un máximo de 90 palabras para toda la estructura.")
    elif lang == "ko":
        prompt = ("CEFR B2 영어 학습자가 영어 문장을 읽는 것을 "
                  "돕습니다.\n"
                  f'문장: "{sentence}"\n'
                  "마크다운 없이 JSON 객체만 반환하세요. 형식:\n"
                  '{"text": "자연스럽고 쉬운 한국어 번역", '
                  '"structure": "주절: <문장의 정확한 부분> '
                  '(역할 설명)\\n'
                  '종속절/수식어: <문장의 정확한 부분> '
                  '(무엇을 보충하는지)\\n'
                  '한마디로: <각 부분이 어떻게 맞물리는지 한 문장으로>"}\n'
                  "구조 규칙: 2~4줄로 쓰고, 문장의 정확한 부분을 "
                  "인용하며, 각 부분의 종류를 밝히세요(주절, 관계절, "
                  "시간 부사절, 이유 부사절, 분사구, 전치사구 등). "
                  "단순한 한 문장이면 억지로 나누지 말고 주어+동사를 "
                  "한 줄로 설명하세요. 한국어로 설명하고 구조 전체는 "
                  "220자 이내로 하세요.")
    else:
        prompt = ("你帮助一位 CEFR B2 英语学习者读懂英文句子。\n"
                  f'句子："{sentence}"\n'
                  "只回复一个 JSON 对象，不要 markdown，格式：\n"
                  '{"text": "自然、简单的中文翻译", '
                  '"structure": "主句：<句子原文片段>（作用说明）\\n'
                  '从句/修饰：<句子原文片段>（补充说明什么）\\n'
                  '一句话：<一句话讲清各部分怎么拼在一起>"}\n'
                  "结构规则：2-4 行，引用句子原文片段，每部分标明类型"
                  "（主句、定语从句、时间状语从句、原因状语从句、"
                  "分词短语、介词短语等）。如果只是一个简单句，"
                  "一行说明主语+谓语即可，不要硬拆。中文说明，"
                  "结构部分总共不超过 180 字。")
    text, _ = chat(prompt, timeout=60)
    result, structure = "", ""
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            d = json.loads(m.group(0))
            result = strip_markdown(str(d.get("text", ""))).strip()[:300]
            structure = strip_markdown(
                str(d.get("structure", ""))).strip()[:600]
        except (ValueError, AttributeError):
            result, structure = "", ""
    if not result:
        # Model ignored the JSON shape: fall back to treating the whole
        # reply as the translation, with no structure, rather than
        # failing the long-press card outright.
        result = strip_markdown(text).strip().strip('"').strip("“”")[:300]
        structure = ""
    if not result:
        raise ValueError("empty translation")
    out = {lang: result, "structure": structure}
    _translate_cache[key] = out
    return out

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

def generate(words, avoid=None, level="B2"):
    """Up to MAX_ATTEMPTS tries; keep the best (fewest missing words).
    One scene is drawn per request and kept across quality-gate retries."""
    words = list(words)[:MAX_WORDS]
    avoid = [str(a).strip()[:120] for a in (avoid or [])
             if str(a).strip()][:5]
    if level not in LEVEL_SPECS:
        level = "B2"
    scene = pick_scene(avoid)
    best = None
    total_secs = 0.0
    retry_note = ""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        text, secs = call_model(words, scene, avoid, retry_note, level)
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
                  "attempts": attempt,
                  "scene": scene[0], "level": level}
        if best is None or len(missing) < len(best[0]):
            best = (missing, result)
        if not missing:
            return result
        retry_note = ("\n- Previous attempt failed the quality gate: use "
                      + ", ".join(missing)
                      + " at least twice each inside the story itself "
                        "(appearances in the questions do not count).")
    return best[1]

# Passage length per CEFR level: shorter than a story (it is the
# reading the words are met in, not the rebirth), 5-7 sentences.
PASSAGE_SPECS = {
    "A2": "90-120 words in 5-6 short simple sentences, at least 95% "
          "common A1-A2 vocabulary apart from the 5 target words",
    "B1": "110-140 words in 5-6 sentences, at least 95% common "
          "A2-B1 vocabulary apart from the 5 target words, some "
          "linking words (because, but, so, when)",
    "B2": "130-170 words in 5-7 sentences, at least 95% common "
          "B1-B2 vocabulary apart from the 5 target words",
    "C1": "160-200 words in 5-7 sentences, rich but clear "
          "vocabulary, varied sentence structures including "
          "subordinate clauses",
}
# Gloss language for a fresh passage: English always, plus the
# reader's current language only. Generating all five glosses and
# lock notes up front made the reply (and the wait) much longer;
# switching language later backfills a word via /api/define on tap.
PASSAGE_LANGS = {
    "zh": ("Chinese", "简短中文释义", "中文义项锁定说明"),
    "ja": ("Japanese", "短い日本語の意味", "日本語の意味固定の説明"),
    "es": ("Spanish", "significado breve en español",
           "nota de significado fijado en español"),
    "ko": ("Korean", "짧은 한국어 뜻", "한국어 뜻 고정 설명"),
}

def _passage_fields(lang):
    fields = ["pos", "sense_en"]
    if lang in PASSAGE_LANGS:
        fields.append("sense_" + lang)
    fields.append("locked")
    if lang in PASSAGE_LANGS:
        fields.append("locked_" + lang)
    return tuple(fields)

def _clean_passage(d, exclude, lang="zh"):
    """Validate one model reply; return (passage, problems). The page
    trusts this shape completely (gold highlight, auto-save, locked
    sense), so anything short of it is a retry. Only the fields for
    English + the reader's language are kept, even if the model
    volunteers the other languages."""
    problems = []
    title = strip_markdown(str(d.get("title", ""))).strip()[:80]
    sentences = [strip_markdown(str(s)).strip()
                 for s in d.get("sentences") or []]
    sentences = [s for s in sentences if re.search(r"[A-Za-z]", s)]
    if not title:
        problems.append("the title is missing")
    if not 4 <= len(sentences) <= 8:
        problems.append(f"the passage has {len(sentences)} sentences, "
                        "it needs 5-7")
    body = " ".join(sentences)
    targets, seen = [], set()
    for t in d.get("targets") or []:
        if not isinstance(t, dict):
            continue
        word = str(t.get("word", "")).strip().lower()
        if not re.fullmatch(r"[a-z][a-z'-]{1,30}", word):
            problems.append(f'"{word}" is not a usable target word')
            continue
        if word in seen:
            problems.append(f'target word "{word}" is repeated')
            continue
        seen.add(word)
        if word in exclude:
            problems.append(f'target word "{word}" is already in the '
                            "reader's word bank and must be replaced")
        if not re.search(r"\b" + re.escape(word) + r"\b", body, re.I):
            problems.append(f'target word "{word}" does not appear in '
                            "the passage in its base form")
        entry = {"word": word}
        for f in _passage_fields(lang):
            entry[f] = strip_markdown(str(t.get(f, ""))).strip()[:160]
            if not entry[f]:
                problems.append(f'target word "{word}" is missing '
                                f'"{f}"')
        targets.append(entry)
    if len(targets) != 5:
        problems.append(f"there are {len(targets)} target words, "
                        "exactly 5 are needed")
    return {"title": title, "sentences": sentences,
            "targets": targets}, problems

def passage(level="B2", exclude=None, lang="zh"):
    """Up to MAX_ATTEMPTS tries; a reply only ships when every target
    word is new, present in the text, and glossed in English plus
    the reader's language (English only when lang is "en")."""
    if level not in PASSAGE_SPECS:
        level = "B2"
    if lang not in PASSAGE_LANGS and lang != "en":
        lang = "zh"
    exclude = {str(w).strip().lower() for w in (exclude or [])
               if re.fullmatch(r"[A-Za-z][A-Za-z'-]{0,40}",
                               str(w).strip())}
    exclude = set(sorted(exclude)[:300])
    scene = pick_scene([])
    learner, _ = LEVEL_SPECS[level]
    if lang in PASSAGE_LANGS:
        lang_name, sense_example, locked_example = PASSAGE_LANGS[lang]
        gloss_shape = '"sense_%s": "%s", ' % (lang, sense_example)
        locked_shape = '"locked_%s": "%s"' % (lang, locked_example)
        gloss_rule = ("- pos is one of n. / v. / adj. / adv. Keep "
                      "sense_en under 12 words; "
                      "sense_%s is a short gloss of the same "
                      "sense in %s. Do not add glosses in "
                      "any other language.\n" % (lang, lang_name))
        locked_rule = ('- Each "locked" note says which sense the '
                       "word carries here and which common other "
                       'sense it is NOT (like "a fee, NOT '
                       'electricity"); locked_%s says the same '
                       "in %s.\n" % (lang, lang_name))
    else:  # English only
        gloss_shape = ""
        locked_shape = ""
        gloss_rule = ("- pos is one of n. / v. / adj. / adv. Keep "
                      "sense_en under 12 words. English only: do not "
                      "add glosses in any other language.\n")
        locked_rule = ('- Each "locked" note says which sense the '
                       "word carries here and which common other "
                       'sense it is NOT (like "a fee, NOT '
                       'electricity").\n')
    retry_note = ""
    total_secs = 0.0
    for attempt in range(1, MAX_ATTEMPTS + 1):
        prompt = (
            "You are the passage writer of an English vocabulary app. "
            f"Write a fresh reading passage for {learner}, set in "
            f"this scene: {scene[1]}.\n\n"
            "Reply with ONLY a JSON object, no markdown, in this "
            "shape:\n"
            '{"title": "a short title", '
            '"sentences": ["First sentence.", "Second sentence."], '
            '"targets": [{"word": "example", "pos": "n.", '
            '"sense_en": "a short simple-English meaning", '
            + gloss_shape +
            '"locked": "the sense here, NOT the other sense"'
            + (", " + locked_shape if locked_shape else "")
            + "}]}\n\n"
            "Rules:\n"
            f"- The passage is {PASSAGE_SPECS[level]}. One sentence "
            "per entry in \"sentences\", plain text, no markdown.\n"
            "- Exactly 5 target words: useful words at or just above "
            f"the {level} level, each used naturally in the passage "
            "in its exact base form (the same spelling as \"word\"), "
            "each in one clear sense.\n"
            + gloss_rule
            + locked_rule
            + ("- Never use these words as target words (the reader "
               "already has them): "
               + ", ".join(sorted(exclude)) + ".\n" if exclude else "")
            + retry_note)
        text, secs = chat(prompt, timeout=120)
        total_secs += secs
        m = re.search(r"\{.*\}", text, re.S)
        d = {}
        if m:
            try:
                d = json.loads(m.group(0))
            except ValueError:
                d = {}
        out, problems = _clean_passage(d, exclude, lang)
        if not problems:
            out.update({"level": level, "lang": lang,
                        "scene": scene[0],
                        "seconds": round(total_secs, 1),
                        "attempts": attempt})
            return out
        retry_note = ("- Previous attempt was rejected: "
                      + "; ".join(problems[:6])
                      + ". Fix every one of these and reply with the "
                        "complete JSON again.\n")
    raise ValueError("passage failed validation after retries")

def _ws_synthesize(text):
    """One Unisound u2-tts sync session: send a start frame, collect
    binary MP3 chunks until the control frame says end. Stdlib-only
    WebSocket client (the proxy has no third-party dependencies)."""
    parsed = urllib.parse.urlparse(BASE)
    host = parsed.hostname or "maas-api.unisound.com"
    secure = parsed.scheme != "http"
    port = parsed.port or (443 if secure else 80)
    path = "/v1/ws/tts?model=" + urllib.parse.quote(TTS_MODEL)
    sock = socket.create_connection((host, port), timeout=30)
    if secure:
        sock = ssl.create_default_context().wrap_socket(
            sock, server_hostname=host)
    buf = b""
    try:
        ws_key = base64.b64encode(os.urandom(16)).decode()
        sock.sendall((
            f"GET {path} HTTP/1.1\r\nHost: {host}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {ws_key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            f"Authorization: Bearer {KEY}\r\n\r\n").encode())
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise ConnectionError("tts handshake closed")
            buf += chunk
        head, buf = buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError("tts handshake failed: "
                                  + head.split(b"\r\n", 1)[0]
                                  .decode(errors="replace"))
        def send_frame(opcode, payload):
            mask = os.urandom(4)
            masked = bytes(c ^ mask[i % 4] for i, c in enumerate(payload))
            ln = len(payload)
            if ln < 126:
                hdr = bytes([0x80 | opcode, 0x80 | ln])
            elif ln < 65536:
                hdr = bytes([0x80 | opcode, 0x80 | 126]) + struct.pack(">H", ln)
            else:
                hdr = bytes([0x80 | opcode, 0x80 | 127]) + struct.pack(">Q", ln)
            sock.sendall(hdr + mask + masked)
        def recvn(n):
            nonlocal buf
            while len(buf) < n:
                chunk = sock.recv(65536)
                if not chunk:
                    raise EOFError("tts stream closed")
                buf += chunk
            out, buf = buf[:n], buf[n:]
            return out
        send_frame(1, json.dumps({
            "type": "start", "text": text,
            "voice_setting": {"voice_id": TTS_VOICE, "language": "en"},
            "audio_setting": {"audio_sample_rate": 32000,
                              "format": "mp3"}}).encode())
        audio, frag, frag_op = b"", b"", None
        while True:
            b0, b1 = recvn(2)
            fin, op, ln = b0 & 0x80, b0 & 0x0F, b1 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", recvn(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", recvn(8))[0]
            payload = recvn(ln) if ln else b""
            if op == 9:      # ping -> pong
                send_frame(10, payload)
                continue
            if op == 8:      # close
                break
            if op != 0:
                frag_op = op
            frag += payload
            if not fin:
                continue
            data, cur, frag, frag_op = frag, frag_op, b"", None
            if cur == 1:     # control frame (JSON)
                ctrl = json.loads(data.decode(errors="replace"))
                code = (ctrl.get("base_resp") or {}).get("status_code", 0)
                if code != 0:
                    raise ConnectionError(f"tts status_code {code}")
                if ctrl.get("end"):
                    break
            elif cur == 2:   # binary audio chunk
                audio += data
    finally:
        try:
            sock.close()
        except Exception:
            pass
    if not audio:
        raise ConnectionError("tts returned no audio")
    return audio

def tts(text):
    """MP3 bytes for text, disk-cached so repeats are instant and do
    not burn the TTS character quota again."""
    text = " ".join(str(text or "").split())[:500]
    if not text or not re.search(r"[A-Za-z]", text):
        raise ValueError("bad text")
    name = hashlib.sha256(
        (TTS_MODEL + "\n" + TTS_VOICE + "\n" + text).encode()
    ).hexdigest() + ".mp3"
    path = os.path.join(TTS_CACHE_DIR, name)
    try:
        with open(path, "rb") as f:
            data = f.read()
        if data:
            return data
    except OSError:
        pass
    data = _ws_synthesize(text)
    try:
        os.makedirs(TTS_CACHE_DIR, exist_ok=True)
        tmp = path + f".tmp{os.getpid()}"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except OSError:
        pass  # cache is best-effort; still serve the audio
    return data

class H(BaseHTTPRequestHandler):
    def do_POST(self):
        # /story, /define are what remains after Caddy
        # handle_path /word-rebirth/api/*
        if self.path not in ("/api/story", "/story",
                             "/api/passage", "/passage",
                             "/api/define", "/define",
                             "/api/translate", "/translate",
                             "/api/tts", "/tts") or not KEY:
            return self._send(404, {"error": "not found or key not configured"})
        try:
            body = json.loads(
                self.rfile.read(int(self.headers["Content-Length"])))
        except Exception:
            return self._send(400, {"error": "bad request body"})
        try:
            if self.path.endswith("passage"):
                exclude = body.get("exclude")
                self._send(200, passage(
                    str(body.get("level", "B2")),
                    exclude if isinstance(exclude, list) else [],
                    str(body.get("lang", "zh"))))
            elif self.path.endswith("tts"):
                self._send_audio(tts(body.get("text", "")))
            elif self.path.endswith("translate"):
                self._send(200, translate(body.get("sentence", ""),
                                          body.get("lang", "zh")))
            elif self.path.endswith("define"):
                self._send(200, define(str(body.get("word", "")),
                                       body.get("sentence", ""),
                                       body.get("lang", "zh")))
            else:
                avoid = body.get("avoid")
                self._send(200, generate(
                    body["words"],
                    avoid if isinstance(avoid, list) else [],
                    str(body.get("level", "B2"))))
        except ValueError:
            self._send(400, {"error": "bad input or unusable reply"})
        except Exception as e:  # upstream failure: honest error, no key leak
            self._send(502, {"error": f"request failed: {type(e).__name__}"})
    def _send_audio(self, data):
        self.send_response(200)
        self.send_header("Content-Type", "audio/mpeg")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "public, max-age=86400")
        self.end_headers(); self.wfile.write(data)
    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass

if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 8031), H).serve_forever()
