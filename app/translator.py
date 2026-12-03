"""Translation and language-check utilities to guarantee English-only quiz output."""

from __future__ import annotations

import asyncio
import json
import re
import unicodedata
from typing import Iterable, List, Optional, Tuple

import httpx

# Common math/science Greek symbols allowed inside English STEM equations
ALLOWED_MATH_GREEK = set("αβγδεζηθικλμνξπρστυφχψωΓΔΘΛΞΠΣΦΨΩ")

# High-frequency Hinglish / Romanized Hindi-Urdu tokens that appear in mislabeled "en" captions
HINGLISH_MARKERS = {
    "hai", "hain", "kya", "kaise", "karna", "karte", "karti", "hota", "hoti", "hote",
    "mein", "hum", "aap", "yeh", "woh", "toh", "aur", "nahi", "nahin", "liye",
    "baare", "samajh", "samjhe", "dekho", "dekhte", "chaliye", "aaj", "abhi",
    "kyunki", "agar", "jab", "tab", "lekin", "matlab", "isko", "usko", "isme",
    "usme", "wala", "wali", "wale", "bahut", "thoda", "zyada", "sakte", "sakta",
}

LATIN_WORD_RE = re.compile(r"\b[a-z]{2,}\b")
CODE_FENCE_RE = re.compile(r"(```[\s\S]*?```)")


def contains_non_english_script(text: str) -> bool:
    """
    Return True if text contains >= 2 non-Latin alphabetic characters
    (e.g., Devanagari, Arabic/Urdu, CJK, Cyrillic, Tamil, Bengali),
    ignoring standard math/science Greek letters.
    """
    if not text:
        return False
    non_latin_letters = 0
    for ch in text:
        if ord(ch) <= 0x024F or ch in ALLOWED_MATH_GREEK:
            continue
        if unicodedata.category(ch).startswith("L"):
            non_latin_letters += 1
            if non_latin_letters >= 2:
                return True
    return False


def looks_like_hinglish_or_non_english(text: str) -> bool:
    """Detect Romanized Hindi/Urdu or non-Latin scripts in caption/note text."""
    if not text:
        return False
    if contains_non_english_script(text):
        return True
    words = set(LATIN_WORD_RE.findall(text.lower()))
    if len(words) < 6:
        return False
    hits = len(words & HINGLISH_MARKERS)
    return hits >= 3


def needs_english_translation(
    texts: Iterable[str], detected_lang: Optional[str] = None
) -> bool:
    """Determine whether a collection of transcript/note segments needs English translation."""
    sample = " ".join(t for t in texts if t)[:2500]
    if not sample.strip():
        return False
    if contains_non_english_script(sample):
        return True
    if looks_like_hinglish_or_non_english(sample):
        return True
    if detected_lang and not detected_lang.lower().startswith("en"):
        return True
    return False


def _google_translate_batch_sync(
    batch: List[str], source_lang: Optional[str] = None
) -> Tuple[List[str], Optional[str]]:
    """Translate a small batch of strings to English via Google Translate public endpoint."""
    if not batch:
        return [], source_lang

    numbered = "\n".join(f"[[{i}]] {text.replace(chr(10), ' ').strip()}" for i, text in enumerate(batch))
    sl = source_lang.split("-")[0].lower() if source_lang and source_lang != "auto" else "auto"

    resp = httpx.post(
        "https://translate.googleapis.com/translate_a/single",
        params={"client": "gtx", "sl": sl, "tl": "en", "dt": "t"},
        data={"q": numbered},
        timeout=20.0,
    )
    resp.raise_for_status()
    payload = resp.json()

    detected = payload[2] if len(payload) > 2 and isinstance(payload[2], str) else source_lang
    raw_translated = "".join(
        seg[0] for seg in (payload[0] or []) if isinstance(seg, list) and seg and seg[0]
    )

    # Parse [[i]] markers back into aligned slots
    results = list(batch)
    pattern = re.compile(r"\[\[(\d+)\]\]\s*")
    matches = list(pattern.finditer(raw_translated))
    if len(matches) == len(batch):
        for idx, match in enumerate(matches):
            slot = int(match.group(1))
            start = match.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(raw_translated)
            if 0 <= slot < len(results):
                cleaned = raw_translated[start:end].strip()
                if cleaned:
                    results[slot] = cleaned
        return results, detected

    # Fallback: split by line if count matches
    lines = [re.sub(r"^\[\[\d+\]\]\s*", "", ln).strip() for ln in raw_translated.splitlines() if ln.strip()]
    if len(lines) == len(batch):
        return lines, detected

    # Safe per-item fallback if batch markers were altered
    out: List[str] = []
    for item in batch:
        if not item.strip():
            out.append(item)
            continue
        single_resp = httpx.post(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": sl, "tl": "en", "dt": "t"},
            data={"q": item},
            timeout=15.0,
        )
        single_resp.raise_for_status()
        s_json = single_resp.json()
        if not detected and len(s_json) > 2 and isinstance(s_json[2], str):
            detected = s_json[2]
        translated_item = "".join(
            seg[0] for seg in (s_json[0] or []) if isinstance(seg, list) and seg and seg[0]
        ).strip()
        out.append(translated_item or item)
    return out, detected


async def _gemini_translate_batch(
    batch: List[str], gemini_api_key: str
) -> Tuple[List[str], Optional[str]]:
    """Translate a batch of strings to natural academic English via Gemini."""
    prompt = (
        "Translate each numbered item into clear, accurate academic English. "
        "Preserve all numbers, units, and LaTeX math symbols ($...$). "
        "Return strict JSON: "
        '{"detectedLanguage": "iso-639-1 code", "translations": ["..."]} '
        f"with EXACTLY {len(batch)} items in the same order.\n\n"
        + json.dumps(batch, ensure_ascii=False)
    )
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.5-flash:generateContent?key={gemini_api_key}"
    )
    async with httpx.AsyncClient(timeout=45.0) as client:
        resp = await client.post(
            url,
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
            },
        )
        resp.raise_for_status()
        data = resp.json()

    raw_text = (
        data.get("candidates", [{}])[0]
        .get("content", {})
        .get("parts", [{}])[0]
        .get("text", "{}")
    )
    parsed = json.loads(raw_text)
    translations = parsed.get("translations") or []
    detected = parsed.get("detectedLanguage")
    if len(translations) != len(batch):
        raise ValueError("Gemini translation batch length mismatch")
    return [str(t).strip() or orig for t, orig in zip(translations, batch)], detected


async def translate_texts_to_english(
    texts: List[str],
    source_lang: Optional[str] = None,
    gemini_api_key: Optional[str] = None,
) -> Tuple[List[str], Optional[str]]:
    """
    Translate a list of strings to English in size-bounded batches.
    Uses Gemini when an API key is provided, with Google Translate HTTP fallback.
    """
    if not texts:
        return [], source_lang

    translated = list(texts)
    detected_lang = source_lang

    # Chunk into batches up to 24 items and ~2,600 chars
    batches: List[List[int]] = []
    cur_indices: List[int] = []
    cur_chars = 0
    for idx, text in enumerate(texts):
        t_len = len(text)
        if cur_indices and (len(cur_indices) >= 24 or cur_chars + t_len > 2600):
            batches.append(cur_indices)
            cur_indices = []
            cur_chars = 0
        cur_indices.append(idx)
        cur_chars += t_len
    if cur_indices:
        batches.append(cur_indices)

    for indices in batches:
        batch_inputs = [texts[i] for i in indices]
        batch_out: Optional[List[str]] = None
        batch_lang: Optional[str] = None

        if gemini_api_key:
            try:
                batch_out, batch_lang = await _gemini_translate_batch(batch_inputs, gemini_api_key)
            except Exception:
                batch_out = None

        if batch_out is None:
            try:
                batch_out, batch_lang = await asyncio.to_thread(
                    _google_translate_batch_sync, batch_inputs, source_lang
                )
            except Exception:
                batch_out = batch_inputs

        if not detected_lang and batch_lang:
            detected_lang = batch_lang.split("-")[0].lower()

        for slot_idx, original_idx in enumerate(indices):
            translated[original_idx] = batch_out[slot_idx]

    return translated, detected_lang


async def translate_prose_preserving_code(
    text: str,
    source_lang: Optional[str] = None,
    gemini_api_key: Optional[str] = None,
) -> Tuple[str, Optional[str]]:
    """Translate prose paragraphs to English while keeping fenced code blocks intact."""
    parts = CODE_FENCE_RE.split(text)
    prose_indices = [i for i, part in enumerate(parts) if i % 2 == 0 and part.strip()]
    if not prose_indices:
        return text, source_lang

    prose_chunks = [parts[i] for i in prose_indices]
    translated_chunks, detected = await translate_texts_to_english(
        prose_chunks, source_lang=source_lang, gemini_api_key=gemini_api_key
    )
    for idx, translated in zip(prose_indices, translated_chunks):
        parts[idx] = translated
    return "".join(parts), detected
