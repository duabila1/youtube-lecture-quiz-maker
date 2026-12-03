"""Quiz generation service supporting Gemini structured output and deterministic NLP fallback."""

from __future__ import annotations

import json
import os
import random
import re
import uuid
from typing import Dict, List, Optional, Tuple

import httpx

from app.lecture_service import StoredLecture, format_timestamp, lecture_store
from app.models import (
    CodeSnippet,
    QuizGenerateRequest,
    QuizGenerateResponse,
    QuizQuestion,
    SectionInput,
    TranscriptSegment,
)
from app.translator import (
    contains_non_english_script,
    looks_like_hinglish_or_non_english,
    needs_english_translation,
    translate_prose_preserving_code,
    translate_texts_to_english,
)


CODE_BLOCK_RE = re.compile(r"```([A-Za-z0-9_+-]*)\n([\s\S]*?)```", re.MULTILINE)
LATEX_INLINE_RE = re.compile(r"\$([^$\n]{2,120})\$")
NUM_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9_])(-?\d+(?:\.\d+)?(?:\s*[×x*]\s*10\^?-?\d+|e[+-]?\d+)?)"
    r"(?:\s*(m/s\^?2|m/s|N·s|N\*s|N\s*s|kg·m/s|km/h|kHz|MHz|GHz|Hz|kW|MW|mV|kV|mA|kΩ|Ω|"
    r"kJ|MJ|mol|rad/s|rad|deg|°C|°F|kPa|MPa|atm|kg|mg|km|cm|mm|nm|μm|ms|μs|ns|min|hr|%)"
    r"|\s+(N|J|W|V|A|C|F|H|T|Wb|K|Pa|g|s|h))(?![A-Za-z0-9_])"
)
COMPLEXITY_RE = re.compile(r"\bO\(([A-Za-z0-9\s\^\+\*\(\)/lognmkVEd]+)\)")
DEFINITION_RE = re.compile(
    r"^([A-Z][A-Za-z0-9\s\-\(\)/]{2,55}?)\s+"
    r"(?:is defined as|refers to|means|represents|describes|measures|equals|is the)\s+"
    r"([^.?!]{12,180})[.?!]?$"
)
EQUATION_RE = re.compile(
    r"([A-Za-z][A-Za-z0-9_]*\s*=\s*[A-Za-z0-9_Δπθωαβγ\s\+\-\*/\^\(\)\.·]{2,45})"
)
STOPWORDS = {
    "the", "and", "that", "this", "with", "from", "into", "which", "where", "when",
    "what", "there", "their", "these", "those", "about", "because", "through", "between",
    "during", "while", "using", "called", "known", "such", "also", "more", "most",
    "very", "some", "each", "both", "than", "then", "only", "just", "like", "have",
    "has", "had", "will", "would", "could", "should", "being", "been", "were", "are",
}


class QuizGenerationError(Exception):
    """Structured error raised when quiz generation cannot proceed."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _shuffle_options(
    correct_text: str, distractors: List[str], rng: random.Random
) -> Tuple[Dict[str, str], str]:
    """Place the correct answer and 3 unique distractors into randomized A-D slots."""
    cleaned_correct = correct_text.strip()
    unique_distractors: List[str] = []
    seen = {cleaned_correct.lower()}
    for d in distractors:
        cand = (d or "").strip()
        if cand and cand.lower() not in seen:
            seen.add(cand.lower())
            unique_distractors.append(cand)
        if len(unique_distractors) == 3:
            break

    while len(unique_distractors) < 3:
        fallback_idx = len(unique_distractors) + 1
        filler = f"None of the above (variant {fallback_idx})"
        if filler.lower() not in seen:
            seen.add(filler.lower())
            unique_distractors.append(filler)

    entries = [(cleaned_correct, True)] + [(d, False) for d in unique_distractors[:3]]
    rng.shuffle(entries)

    labels = ["A", "B", "C", "D"]
    options: Dict[str, str] = {}
    correct_letter = "A"
    for label, (text, is_correct) in zip(labels, entries):
        options[label] = text
        if is_correct:
            correct_letter = label
    return options, correct_letter


def _enforce_concise_explanation(text: str) -> str:
    """Keep explanation concise at 1-2 sentences."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return "This follows directly from the lecture explanation."
    sentences = re.split(r"(?<=[.!?])\s+", cleaned)
    concise = " ".join(sentences[:2]).strip()
    if concise and concise[-1] not in ".!?":
        concise += "."
    return concise


def _slice_youtube_segments(
    lecture: StoredLecture, sections: List[SectionInput]
) -> List[TranscriptSegment]:
    """Filter lecture transcript segments to selected chapters or manual time ranges."""
    if not sections:
        return list(lecture.segments)

    selected: List[TranscriptSegment] = []
    for seg in lecture.segments:
        seg_mid = seg.startSec + (seg.durationSec / 2.0)
        for sec in sections:
            start = min(sec.startSec, sec.endSec)
            end = max(sec.startSec, sec.endSec)
            if start <= seg.startSec <= end or start <= seg_mid <= end:
                selected.append(seg)
                break
    return selected


def _build_timestamped_context(
    segments: List[TranscriptSegment], max_chars: int = 42000
) -> str:
    """Format transcript segments with [MM:SS] markers, downsampling evenly if very long."""
    lines = [f"[{format_timestamp(seg.startSec)}] {seg.text}" for seg in segments]
    joined = "\n".join(lines)
    if len(joined) <= max_chars:
        return joined

    # Sample evenly across the selected range so coverage spans the entire selection
    step = max(2, len(lines) // 220)
    sampled = lines[::step]
    result = "\n".join(sampled)
    return result[:max_chars]


def _slice_pasted_text(pasted_text: str, sections: List[SectionInput]) -> str:
    """Optionally slice pasted notes by character/paragraph sections if specified."""
    if not sections:
        return pasted_text
    # If sections carry explicit labels matching headings in text, try extracting those blocks
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", pasted_text) if p.strip()]
    if len(paragraphs) <= 1:
        return pasted_text

    # When sections have startSec/endSec representing percentage or paragraph index bounds:
    matched_chunks: List[str] = []
    labels = {s.label.strip().lower() for s in sections if s.label}
    for para in paragraphs:
        first_line = para.splitlines()[0].lstrip("# ").strip().lower()
        if first_line in labels:
            matched_chunks.append(para)
    if matched_chunks:
        return "\n\n".join(matched_chunks)
    return pasted_text


def _difficulty_schedule(
    question_count: int, difficulty: str
) -> List[str]:
    if difficulty in {"easy", "medium", "hard"}:
        return [difficulty] * question_count
    pattern = ["easy", "medium", "medium", "hard"]
    return [pattern[i % len(pattern)] for i in range(question_count)]


def _make_unit_distractors(num_str: str, unit: str) -> List[str]:
    """Create plausible unit-consistent distractors (shifted exponent, factor of 2/10, flipped sign)."""
    clean_num = num_str.replace(" ", "")
    unit_tex = unit.replace("·", "\\cdot ").replace("*", "\\cdot ")
    if "^" in unit_tex:
        unit_tex = re.sub(r"\^(-?\d+)", r"^{\1}", unit_tex)

    def fmt(val: float) -> str:
        if abs(val) >= 1000 or (0 < abs(val) < 0.01):
            return f"${val:.2g}\\text{{ {unit_tex}}}$"
        rounded = round(val, 3)
        if rounded == int(rounded):
            return f"${int(rounded)}\\text{{ {unit_tex}}}$"
        return f"${rounded:g}\\text{{ {unit_tex}}}$"

    try:
        # Handle scientific notation like 2.5×10^3
        sci_match = re.match(r"^(-?\d+(?:\.\d+)?)[×x*]10\^?(-?\d+)$", clean_num)
        if sci_match:
            base = float(sci_match.group(1))
            exp = int(sci_match.group(2))
            return [
                f"${base:g}\\times 10^{{{exp + 1}}}\\text{{ {unit_tex}}}$",
                f"${base:g}\\times 10^{{{exp - 1}}}\\text{{ {unit_tex}}}$",
                f"${-base:g}\\times 10^{{{exp}}}\\text{{ {unit_tex}}}$",
            ]
        val = float(clean_num)
    except ValueError:
        return [
            f"${num_str}0\\text{{ {unit_tex}}}$",
            f"$-{num_str}\\text{{ {unit_tex}}}$",
            f"$0.5 \\times {num_str}\\text{{ {unit_tex}}}$",
        ]

    if val == 0:
        return [
            f"$1\\text{{ {unit_tex}}}$",
            f"$10\\text{{ {unit_tex}}}$",
            f"$-1\\text{{ {unit_tex}}}$",
        ]

    candidates = [
        fmt(val * 10.0),
        fmt(val / 2.0 if abs(val) >= 2 else val * 2.0),
        fmt(-val),
        fmt(val * 0.1),
        fmt(1.0 / val if abs(val) > 0.05 else val + 5.0),
    ]
    return candidates


def _format_num_unit_latex(num_str: str, unit: str) -> str:
    unit_tex = unit.replace("·", "\\cdot ").replace("*", "\\cdot ")
    if "^" in unit_tex:
        unit_tex = re.sub(r"\^(-?\d+)", r"^{\1}", unit_tex)
    clean_num = num_str.replace(" ", "")
    sci_match = re.match(r"^(-?\d+(?:\.\d+)?)[×x*]10\^?(-?\d+)$", clean_num)
    if sci_match:
        return f"${sci_match.group(1)}\\times 10^{{{sci_match.group(2)}}}\\text{{ {unit_tex}}}$"
    return f"${clean_num}\\text{{ {unit_tex}}}$"


def _make_equation_distractors(lhs: str, rhs: str) -> List[str]:
    """Create plausible algebraic distractors with swapped operations or flipped signs."""
    distractors: List[str] = []
    if "*" in rhs or "·" in rhs:
        op_swapped = re.sub(r"\s*[\*·]\s*", " / ", rhs, count=1)
        distractors.append(f"${lhs} = {op_swapped}$")
    elif "/" in rhs:
        op_swapped = re.sub(r"\s*/\s*", " \\cdot ", rhs, count=1)
        distractors.append(f"${lhs} = {op_swapped}$")
    elif "+" in rhs:
        op_swapped = re.sub(r"\s*\+\s*", " - ", rhs, count=1)
        distractors.append(f"${lhs} = {op_swapped}$")
    elif "-" in rhs:
        op_swapped = re.sub(r"\s*-\s*", " + ", rhs, count=1)
        distractors.append(f"${lhs} = {op_swapped}$")

    distractors.append(f"${lhs} = -{rhs}$")
    distractors.append(f"${lhs} = \\frac{{1}}{{{rhs}}}$")
    if "^2" not in rhs:
        distractors.append(f"${lhs} = ({rhs})^2$")
    else:
        distractors.append(f"${lhs} = {rhs.replace('^2', '')}$")
    return distractors


def _generate_with_local_nlp(
    source_type: str,
    title: str,
    segments: List[TranscriptSegment],
    pasted_text: Optional[str],
    question_count: int,
    difficulty: str,
) -> List[QuizQuestion]:
    """
    Deterministic, high-signal NLP quiz generator used when no external LLM key is set.
    Extracts code snippets, LaTeX/formulas, unit-bearing values, definitions, and concepts.
    """
    rng = random.Random()
    schedule = _difficulty_schedule(question_count, difficulty)
    questions: List[QuizQuestion] = []
    used_stems: set[str] = set()

    # Build unified list of (text, startSec) sentences/chunks
    items: List[Tuple[str, Optional[int]]] = []
    raw_full_text = ""
    if source_type == "youtube":
        raw_full_text = " ".join(s.text for s in segments)
        # Group segments into sentence-like chunks while keeping exact startSec
        buf_text = ""
        buf_sec: Optional[int] = None
        for seg in segments:
            if buf_sec is None:
                buf_sec = int(seg.startSec)
            buf_text = f"{buf_text} {seg.text}".strip()
            if buf_text.endswith((".", "?", "!")) or len(buf_text) >= 160:
                items.append((buf_text, buf_sec))
                buf_text = ""
                buf_sec = None
        if buf_text:
            items.append((buf_text, buf_sec))
    else:
        raw_full_text = pasted_text or ""
        # Extract code blocks first, then split remaining prose into sentences
        clean_prose = CODE_BLOCK_RE.sub(" ", raw_full_text)
        for line in re.split(r"(?<=[.!?])\s+|\n+", clean_prose):
            line_clean = re.sub(r"\s+", " ", line).strip(" -*#")
            if len(line_clean) >= 20:
                items.append((line_clean, None))

    if not items and raw_full_text.strip():
        items.append((raw_full_text.strip()[:300], 0 if source_type == "youtube" else None))

    # Collect concept pool for cross-question distractors
    definitions: List[Tuple[str, str, Optional[int]]] = []
    key_phrases: List[Tuple[str, str, Optional[int]]] = []
    for text, sec in items:
        m = DEFINITION_RE.match(text)
        if m:
            definitions.append((m.group(1).strip(), m.group(2).strip(), sec))
        words = [
            w for w in re.findall(r"\b[A-Za-z][A-Za-z0-9\-]{3,}\b", text)
            if w.lower() not in STOPWORDS
        ]
        if words and len(text) >= 30:
            focus_word = max(words, key=len)
            key_phrases.append((focus_word, text, sec))

    def add_question(
        stem: str,
        correct: str,
        distractors: List[str],
        explanation: str,
        sec: Optional[int],
        code_snippet: Optional[CodeSnippet] = None,
    ) -> None:
        if len(questions) >= question_count:
            return
        norm = stem.strip().lower()
        if norm in used_stems:
            return
        used_stems.add(norm)
        diff = schedule[len(questions)]
        options, correct_opt = _shuffle_options(correct, distractors, rng)
        ts_label = format_timestamp(sec) if sec is not None else None
        questions.append(
            QuizQuestion(
                id=f"q_{len(questions) + 1}",
                stem=stem,
                codeSnippet=code_snippet,
                options=options,
                correctOption=correct_opt,  # type: ignore[arg-type]
                explanation=_enforce_concise_explanation(explanation),
                timestampSec=sec,
                timestampLabel=ts_label,
                difficulty=diff,  # type: ignore[arg-type]
            )
        )

    # 1. Code block questions (if present in pasted notes/transcript)
    for match in CODE_BLOCK_RE.finditer(raw_full_text):
        if len(questions) >= question_count:
            break
        lang = (match.group(1) or "python").strip().lower()
        code = match.group(2).strip()
        if not code:
            continue
        snippet = CodeSnippet(language=lang, code=code[:800])
        comp_match = COMPLEXITY_RE.search(code) or COMPLEXITY_RE.search(raw_full_text)
        if comp_match:
            ans = f"$O({comp_match.group(1).strip()})$"
            pool = ["$O(1)$", "$O(\\log n)$", "$O(n)$", "$O(n \\log n)$", "$O(n^2)$", "$O(2^n)$"]
            distractors = [p for p in pool if p != ans][:3]
            add_question(
                stem="Based on the code snippet below and lecture discussion, what is its primary time complexity?",
                correct=ans,
                distractors=distractors,
                explanation=f"The implementation structure yields {ans} complexity as discussed in the lecture.",
                sec=0 if source_type == "youtube" else None,
                code_snippet=snippet,
            )
        else:
            has_recursion = "return " in code and any(
                fn in code.split("def ")[1].split("(")[0]
                for fn in re.findall(r"def\s+([A-Za-z_]\w*)\(", code)
                if "def " in code
            ) if "def " in code else False
            correct_desc = (
                "It defines a recursive function that breaks the problem into smaller subcalls."
                if has_recursion
                else "It implements the core algorithm/operation demonstrated in this section of the notes."
            )
            add_question(
                stem="What is the primary role of the following code snippet from the lecture?",
                correct=correct_desc,
                distractors=[
                    "It initializes an unrelated configuration parser for external network sockets.",
                    "It intentionally raises an unhandled runtime exception on every valid input.",
                    "It disables all iteration and returns a constant null pointer immediately.",
                ],
                explanation="The snippet directly illustrates the key programming construct covered in this section.",
                sec=0 if source_type == "youtube" else None,
                code_snippet=snippet,
            )

    # 2. Equation / Formula questions
    for text, sec in items:
        if len(questions) >= question_count:
            break
        latex_match = LATEX_INLINE_RE.search(text)
        eq_match = EQUATION_RE.search(text)
        if latex_match and "=" in latex_match.group(1):
            expr = latex_match.group(1).strip()
            lhs, rhs = [part.strip() for part in expr.split("=", 1)]
            if lhs and rhs and len(lhs) <= 20:
                stem_context = LATEX_INLINE_RE.sub("the target formula", text)
                add_question(
                    stem=f"Which expression correctly represents the relationship described here: \"{stem_context[:150]}\"?",
                    correct=f"${lhs} = {rhs}$",
                    distractors=_make_equation_distractors(lhs, rhs),
                    explanation=f"According to the lecture notes, the governing relation is ${lhs} = {rhs}$.",
                    sec=sec,
                )
        elif eq_match:
            expr = eq_match.group(1).strip()
            lhs, rhs = [part.strip() for part in expr.split("=", 1)]
            if lhs and rhs and len(lhs) <= 18 and len(rhs) >= 2:
                masked = text.replace(expr, "[equation]")
                add_question(
                    stem=f"Which formula correctly completes the lecture statement: \"{masked[:160]}\"?",
                    correct=f"${lhs} = {rhs}$",
                    distractors=_make_equation_distractors(lhs, rhs),
                    explanation=f"The lecture establishes ${lhs} = {rhs}$ as the exact mathematical relationship.",
                    sec=sec,
                )

    # 3. Numerical + Unit questions (with unit-consistent distractors)
    for text, sec in items:
        if len(questions) >= question_count:
            break
        num_match = NUM_UNIT_RE.search(text)
        if num_match:
            num_val = num_match.group(1)
            unit = num_match.group(2) or num_match.group(3)
            correct_opt = _format_num_unit_latex(num_val, unit)
            masked = text[:num_match.start()] + "_____" + text[num_match.end():]
            distractors = _make_unit_distractors(num_val, unit)
            add_question(
                stem=f"What value correctly completes this statement from the lecture?\n\"{masked[:190]}\"",
                correct=correct_opt,
                distractors=distractors,
                explanation=f"The lecture specifies {correct_opt} here; watch for sign flips, factor-of-10 shifts, or inverted units.",
                sec=sec,
            )

    # 4. Definition & conceptual questions
    all_def_bodies = [body for _, body, _ in definitions]
    for term, body, sec in definitions:
        if len(questions) >= question_count:
            break
        distractors = [b for b in all_def_bodies if b.lower() != body.lower()]
        if len(distractors) < 3:
            distractors.extend(
                [
                    f"An unrelated boundary condition where {term} remains identically zero regardless of input.",
                    f"A deprecated notation used only when {term} is excluded from the system.",
                    f"A purely visual convention that has no quantitative or conceptual impact on {term}.",
                ]
            )
        add_question(
            stem=f"According to the lecture, what best defines **{term}**?",
            correct=body[0].upper() + body[1:] if body else body,
            distractors=distractors[:3],
            explanation=f"In the lecture, {term} is explicitly introduced as: {body}.",
            sec=sec,
        )

    # 5. Cloze / Context comprehension questions from remaining key sentences
    pool_words = list({w for w, _, _ in key_phrases})
    rng.shuffle(items)
    for text, sec in items:
        if len(questions) >= question_count:
            break
        if len(text) < 40:
            continue
        candidates = [
            w for w in re.findall(r"\b[A-Za-z][A-Za-z0-9\-]{4,}\b", text)
            if w.lower() not in STOPWORDS
        ]
        if not candidates:
            continue
        target = max(candidates, key=len)
        pattern = re.compile(rf"\b{re.escape(target)}\b")
        masked = pattern.sub("_____", text, count=1)
        if masked == text:
            continue
        other_words = [
            w for w in pool_words
            if w.lower() != target.lower() and abs(len(w) - len(target)) <= 6
        ]
        rng.shuffle(other_words)
        distractors = other_words[:3]
        while len(distractors) < 3:
            fallback_terms = ["equilibrium", "gradient", "invariant", "coefficient", "entropy", "abstraction"]
            for ft in fallback_terms:
                if ft.lower() != target.lower() and ft not in distractors:
                    distractors.append(ft)
                if len(distractors) == 3:
                    break
        add_question(
            stem=f"Which term best completes the following concept from the lecture?\n\"{masked[:210]}\"",
            correct=target,
            distractors=distractors,
            explanation=f"The lecture states: \"{text[:170]}\".",
            sec=sec,
        )

    # 6. Guarantee exact requested count up to question_count if source text was very short
    idx = 0
    while len(questions) < question_count and items:
        text, sec = items[idx % len(items)]
        idx += 1
        words = [
            w for w in re.findall(r"\b[A-Za-z][A-Za-z0-9\-]{3,}\b", text)
            if w.lower() not in STOPWORDS
        ]
        summary_snippet = text[:140].rstrip(" ,;:") + ("..." if len(text) > 140 else "")
        key_term = words[0] if words else title
        add_question(
            stem=f"Which statement is directly supported by the lecture discussion around {key_term} (item #{idx})?",
            correct=summary_snippet,
            distractors=[
                f"{key_term} is strictly forbidden and never appears in any valid formulation.",
                f"The speaker concludes that {key_term} is an obsolete myth unrelated to the topic.",
                f"All measurements involving {key_term} must always equal zero under all conditions.",
            ],
            explanation=f"This directly reflects the point covered in the lecture: {summary_snippet}",
            sec=sec,
        )
        if idx > question_count * 3:
            break

    return questions[:question_count]


async def _generate_with_gemini(
    source_type: str,
    title: str,
    context_text: str,
    question_count: int,
    difficulty: str,
    gemini_api_key: str,
) -> List[QuizQuestion]:
    """Generate high-quality MCQs via Gemini 2.5 Flash structured JSON output."""
    rng = random.Random()
    diff_instruction = (
        "Use a balanced mix of easy, medium, and hard questions."
        if difficulty == "balanced"
        else f"Target '{difficulty}' difficulty across all questions."
    )
    timestamp_rule = (
        "Each question MUST include `timestampSec` (integer seconds from the nearest `[MM:SS]` marker in the transcript) "
        "and `timestampLabel` formatted as `MM:SS`."
        if source_type == "youtube"
        else "Set `timestampSec` to null and `timestampLabel` to null."
    )

    prompt = f"""You are an expert university STEM & humanities study assistant creating a high-signal multiple-choice quiz.

SOURCE TITLE: {title}
QUESTION COUNT: {question_count}
DIFFICULTY: {diff_instruction}
OUTPUT LANGUAGE: English ONLY.

REQUIREMENTS:
1. Generate EXACTLY {question_count} multiple-choice questions strictly grounded in the lecture content below.
2. ALWAYS write every question stem, all four options (`correctAnswer` and `distractors`), and every `explanation` strictly in natural academic English—even if the lecture content or title is in another language, translate the concepts accurately into English.
3. Each question must have:
   - `stem`: Clear, unambiguous question text. Use LaTeX (`$...$` inline or `$$...$$` display) for any mathematical expressions or units.
   - `codeSnippet`: Either `null` or `{{ "language": "python|javascript|cpp|sql|...", "code": "..." }}` when code comprehension is tested.
   - `correctAnswer`: The single correct option string.
   - `distractors`: Array of EXACTLY 3 plausible wrong answers. For numerical, unit-bearing, or formula questions, match the exact units/format and use realistic mistakes (shifted exponents, swapped variables, flipped signs, off-by-factor).
   - `explanation`: Concise 1-2 sentence explanation clarifying why the answer is right and why common mistakes fail.
   - `difficulty`: "easy", "medium", or "hard".
   - {timestamp_rule}

Return strict JSON:
{{
  "questions": [
    {{
      "stem": "...",
      "codeSnippet": null,
      "correctAnswer": "...",
      "distractors": ["...", "...", "..."],
      "explanation": "...",
      "difficulty": "medium",
      "timestampSec": 245,
      "timestampLabel": "04:05"
    }}
  ]
}}

LECTURE CONTENT:
{context_text}
"""

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.35,
        },
    }
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.5-flash:generateContent?key={gemini_api_key}"
    )

    async with httpx.AsyncClient(timeout=90.0) as client:
        resp = await client.post(url, json=payload)
        resp.raise_for_status()
        data = resp.json()

    raw_text = (
        data.get("candidates", [{}])[0]
        .get("content", {})
        .get("parts", [{}])[0]
        .get("text", "{}")
    )
    parsed = json.loads(raw_text)
    raw_questions = parsed.get("questions") or []
    if not raw_questions:
        raise ValueError("Gemini returned zero questions.")

    results: List[QuizQuestion] = []
    for idx, q in enumerate(raw_questions[:question_count], start=1):
        correct_ans = str(q.get("correctAnswer") or "").strip()
        distractors = [str(d).strip() for d in (q.get("distractors") or [])]
        if not correct_ans:
            continue
        options, correct_opt = _shuffle_options(correct_ans, distractors, rng)

        raw_code = q.get("codeSnippet")
        code_snippet: Optional[CodeSnippet] = None
        if isinstance(raw_code, dict) and raw_code.get("code"):
            code_snippet = CodeSnippet(
                language=str(raw_code.get("language") or "text"),
                code=str(raw_code["code"]),
            )
        elif isinstance(raw_code, str) and raw_code.strip():
            code_snippet = CodeSnippet(language="text", code=raw_code.strip())

        ts_sec: Optional[int] = None
        ts_label: Optional[str] = None
        if source_type == "youtube":
            raw_ts = q.get("timestampSec")
            if raw_ts is not None:
                try:
                    ts_sec = max(0, int(raw_ts))
                    ts_label = format_timestamp(ts_sec)
                except (TypeError, ValueError):
                    ts_sec = 0
                    ts_label = "00:00"
            else:
                ts_sec = 0
                ts_label = "00:00"

        q_diff = str(q.get("difficulty") or "medium").lower()
        if q_diff not in {"easy", "medium", "hard"}:
            q_diff = "medium"

        results.append(
            QuizQuestion(
                id=f"q_{idx}",
                stem=str(q.get("stem") or "").strip(),
                codeSnippet=code_snippet,
                options=options,
                correctOption=correct_opt,  # type: ignore[arg-type]
                explanation=_enforce_concise_explanation(str(q.get("explanation") or "")),
                timestampSec=ts_sec,
                timestampLabel=ts_label,
                difficulty=q_diff,  # type: ignore[arg-type]
            )
        )

    if not results:
        raise ValueError("No valid questions parsed from Gemini response.")
    return results


async def _ensure_questions_in_english(
    questions: List[QuizQuestion], gemini_api_key: Optional[str] = None
) -> List[QuizQuestion]:
    """Final safety pass: translate any non-English stem, option, or explanation to English."""
    targets: List[Tuple[int, str, str]] = []
    texts_to_translate: List[str] = []

    def check_field(q_idx: int, field_name: str, value: str) -> None:
        if value and (contains_non_english_script(value) or looks_like_hinglish_or_non_english(value)):
            targets.append((q_idx, field_name, value))
            texts_to_translate.append(value)

    for idx, q in enumerate(questions):
        check_field(idx, "stem", q.stem)
        check_field(idx, "explanation", q.explanation)
        for opt_key in ("A", "B", "C", "D"):
            check_field(idx, f"opt_{opt_key}", q.options.get(opt_key, ""))

    if not texts_to_translate:
        return questions

    translated, _ = await translate_texts_to_english(
        texts_to_translate, source_lang=None, gemini_api_key=gemini_api_key
    )
    for (q_idx, field_name, _), new_val in zip(targets, translated):
        q = questions[q_idx]
        if field_name == "stem":
            q.stem = new_val
        elif field_name == "explanation":
            q.explanation = _enforce_concise_explanation(new_val)
        elif field_name.startswith("opt_"):
            letter = field_name.split("_", 1)[1]
            q.options[letter] = new_val  # type: ignore[index]
    return questions


async def generate_quiz(
    req: QuizGenerateRequest,
    gemini_api_key: Optional[str] = None,
) -> QuizGenerateResponse:
    """Generate an A-D quiz from a fetched YouTube lecture or pasted notes."""
    quiz_id = f"quiz_{uuid.uuid4().hex[:10]}"
    segments: List[TranscriptSegment] = []
    youtube_url: Optional[str] = None
    source_language: Optional[str] = None
    title = (req.title or "").strip()
    effective_key = (gemini_api_key or os.getenv("GEMINI_API_KEY") or "").strip()

    if req.sourceType == "youtube":
        if not req.lectureId and not req.segments:
            raise QuizGenerationError(400, "Missing lectureId for YouTube quiz generation.")
        stored = lecture_store.get(req.lectureId) if req.lectureId else None
        if stored is None and req.segments:
            stored = StoredLecture(
                lecture_id=req.lectureId or f"lec_{uuid.uuid4().hex[:10]}",
                video_id="",
                youtube_url=req.youtubeUrl or "",
                title=title or "YouTube Lecture",
                channel=None,
                duration_seconds=0,
                chapters=[],
                segments=list(req.segments),
                transcription_source="captions",
                detected_language=req.sourceLanguage,
            )
        if stored is None:
            raise QuizGenerationError(
                404,
                "This lecture session expired or was not found. Please fetch the video again.",
            )
        segments = _slice_youtube_segments(stored, req.sections)
        if not segments:
            raise QuizGenerationError(
                400,
                "No spoken transcript was found inside the selected chapters or time ranges. "
                "Please select additional sections or widen your time range.",
            )
        title = title or stored.title
        youtube_url = stored.youtube_url
        source_language = stored.detected_language
        if needs_english_translation((s.text for s in segments), detected_lang=None):
            translated_segs, det = await translate_texts_to_english(
                [s.text for s in segments],
                source_lang=source_language if source_language and source_language != "en" else None,
                gemini_api_key=effective_key or None,
            )
            segments = [
                TranscriptSegment(startSec=s.startSec, durationSec=s.durationSec, text=t)
                for s, t in zip(segments, translated_segs)
            ]
            if det and (not source_language or source_language == "en"):
                source_language = det
        context_text = _build_timestamped_context(segments)
        pasted_text = None
    else:
        if not req.pastedText or len(req.pastedText.strip()) < 25:
            raise QuizGenerationError(
                400,
                "Please paste at least a short paragraph of lecture transcript or study notes (25+ characters).",
            )
        pasted_text = _slice_pasted_text(req.pastedText, req.sections)
        if contains_non_english_script(pasted_text) or looks_like_hinglish_or_non_english(pasted_text):
            pasted_text, det_lang = await translate_prose_preserving_code(
                pasted_text,
                gemini_api_key=effective_key or None,
            )
            source_language = det_lang
        if not title:
            first_line = pasted_text.splitlines()[0].lstrip("# ").strip()
            title = (first_line[:75] + "...") if len(first_line) > 75 else (first_line or "Study Notes Quiz")
        elif contains_non_english_script(title) or looks_like_hinglish_or_non_english(title):
            t_list, _ = await translate_texts_to_english([title], gemini_api_key=effective_key or None)
            if t_list and t_list[0].strip():
                title = t_list[0].strip()
        context_text = pasted_text[:42000]

    generation_engine = "local_nlp"
    questions: List[QuizQuestion]

    if effective_key:
        try:
            questions = await _generate_with_gemini(
                source_type=req.sourceType,
                title=title,
                context_text=context_text,
                question_count=req.questionCount,
                difficulty=req.difficulty,
                gemini_api_key=effective_key,
            )
            generation_engine = "gemini"
        except Exception:
            # Graceful fallback so study sessions never crash on external API errors
            questions = _generate_with_local_nlp(
                source_type=req.sourceType,
                title=title,
                segments=segments,
                pasted_text=pasted_text,
                question_count=req.questionCount,
                difficulty=req.difficulty,
            )
    else:
        questions = _generate_with_local_nlp(
            source_type=req.sourceType,
            title=title,
            segments=segments,
            pasted_text=pasted_text,
            question_count=req.questionCount,
            difficulty=req.difficulty,
        )

    questions = await _ensure_questions_in_english(
        questions, gemini_api_key=effective_key or None
    )

    return QuizGenerateResponse(
        quizId=quiz_id,
        title=title,
        sourceType=req.sourceType,
        youtubeUrl=youtube_url,
        sourceLanguage=source_language,
        outputLanguage=req.outputLanguage,
        language=req.outputLanguage,
        generationEngine=generation_engine,  # type: ignore[arg-type]
        questions=questions,
    )
