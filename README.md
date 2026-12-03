# YouTube Lecture Transcript Quiz Maker

A distraction-free, guest-first study web app that converts YouTube lecture videos or pasted study notes into `A–D` multiple-choice quizzes.

## Features
- **Zero-Login Workspace**: Clean light mode default with a manual dark mode toggle (`localStorage`).
- **Dual Input Modes**: Explicit **Fetch Video** for YouTube links and **Or paste transcript / notes** tab.
- **Resilient Fallbacks**: Automatic audio transcription fallback when captions are unavailable (with `GEMINI_API_KEY`), early low/no-speech detection (`422 low_or_no_speech`), and a **"Cancel / Paste Text Instead"** escape hatch during slow fetches.
- **Chapters & Time Ranges**: Select YouTube chapters/sections via checkboxes or add custom `MM:SS` ranges.
- **Exam-Ready Questions**: Presets (`5, 10, 15, 20`) or custom counts up to `30`, balanced/easy/medium/hard difficulty, randomized `A–D` options, unit/format-consistent distractors, KaTeX math rendering, syntax-highlighted code blocks, `1–2` sentence explanations, and clickable `MM:SS` YouTube timestamps.
- **Practice & Exam Modes**: Side-by-side mode selection, optional Exam count-up stopwatch, desktop keyboard shortcuts (`A–D` / `1–4`, `Enter` / `→`, `←`), browser exit warning mid-quiz, `localStorage` Recent Quizzes history, and one-click Plain Text / Markdown export.

## Quick Start

```powershell
# From the project directory
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Then open `http://127.0.0.1:8000` in your browser.

### Optional Gemini API Key
The app works out-of-the-box using YouTube captions and the built-in NLP quiz generator. To enable Gemini LLM question generation and automatic audio transcription fallback for captionless videos, either:
1. Copy `.env.example` to `.env` and set `GEMINI_API_KEY=...`, or
2. Click **AI Key** in the top bar to store your key locally in your browser.

## Run Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```
