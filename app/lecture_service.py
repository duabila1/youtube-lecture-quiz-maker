"""Lecture fetching, chapter parsing, audio transcription fallback, and speech detection."""

from __future__ import annotations

import asyncio
import base64
import html
import json
import os
import re
import tempfile
import uuid
import xml.etree.ElementTree as ET
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

import httpx
import yt_dlp
from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api._errors import (
    NoTranscriptFound,
    TranscriptsDisabled,
    VideoUnavailable,
)
from youtube_transcript_api.proxies import GenericProxyConfig

from app.models import ChapterInfo, LectureFetchResponse, TranscriptSegment
from app.translator import (
    contains_non_english_script,
    looks_like_hinglish_or_non_english,
    needs_english_translation,
    translate_texts_to_english,
)


YOUTUBE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
NON_SPEECH_TAG_RE = re.compile(
    r"\[(?:music|applause|laughter|cheering|silence|sound|instrumental|inaudible|singing)[^\]]*\]"
    r"|♪[^♪]*♪",
    re.IGNORECASE,
)
MUSIC_TITLE_RE = re.compile(
    r"\b(official\s+(?:music\s+)?video|instrumental|lo-?fi\s+beats|ambient\s+music|10\s+hours\s+of\s+rain|white\s+noise|no\s+talking)\b",
    re.IGNORECASE,
)


class LectureFetchError(Exception):
    """Structured error raised during lecture fetching."""

    def __init__(self, status_code: int, detail: dict):
        super().__init__(detail.get("message", "Lecture fetch failed"))
        self.status_code = status_code
        self.detail = detail


class FetchCancelledError(Exception):
    """Raised when the client aborts an in-flight lecture fetch."""


@dataclass
class StoredLecture:
    """In-memory ephemeral lecture state for the current session."""

    lecture_id: str
    video_id: str
    youtube_url: str
    title: str
    channel: Optional[str]
    duration_seconds: int
    chapters: List[ChapterInfo]
    segments: List[TranscriptSegment]
    transcription_source: str
    detected_language: Optional[str] = None


class LectureStore:
    """Bounded in-memory LRU store for fetched lecture transcripts."""

    def __init__(self, max_items: int = 50):
        self._items: OrderedDict[str, StoredLecture] = OrderedDict()
        self._max_items = max_items

    def put(self, lecture: StoredLecture) -> None:
        if lecture.lecture_id in self._items:
            self._items.move_to_end(lecture.lecture_id)
        self._items[lecture.lecture_id] = lecture
        while len(self._items) > self._max_items:
            self._items.popitem(last=False)

    def get(self, lecture_id: str) -> Optional[StoredLecture]:
        item = self._items.get(lecture_id)
        if item is not None:
            self._items.move_to_end(lecture_id)
        return item


lecture_store = LectureStore()
progress_store: Dict[str, Dict[str, str]] = {}
_caption_lang_by_video: Dict[str, str] = {}
_caption_yt_translated: Dict[str, bool] = {}
_caption_error_by_video: Dict[str, str] = {}

YTDLP_CLIENT_PROFILES: Tuple[List[str], ...] = (["android_vr"], ["default"])


def set_progress(request_id: Optional[str], step: str, message: str) -> None:
    """Record current step status for live UI polling."""
    if not request_id:
        return
    progress_store[request_id] = {"step": step, "message": message}
    if len(progress_store) > 200:
        oldest = next(iter(progress_store))
        progress_store.pop(oldest, None)


def extract_video_id(url: str) -> str:
    """Validate a YouTube URL and return its 11-character video ID."""
    raw = (url or "").strip().strip("<>").strip()
    if not raw:
        raise LectureFetchError(
            400,
            {"reason": "invalid_url", "message": "Please enter a YouTube video URL."},
        )

    if not re.match(r"^https?://", raw, re.IGNORECASE):
        raw = f"https://{raw}"

    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    allowed_hosts = {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "youtu.be",
        "www.youtu.be",
        "youtube-nocookie.com",
        "www.youtube-nocookie.com",
    }
    if host not in allowed_hosts:
        raise LectureFetchError(
            400,
            {
                "reason": "invalid_url",
                "message": "Please enter a valid YouTube link (youtube.com or youtu.be).",
            },
        )

    video_id: Optional[str] = None
    if host in {"youtu.be", "www.youtu.be"}:
        parts = [p for p in parsed.path.split("/") if p]
        if parts:
            video_id = parts[0]
    else:
        clean_path = parsed.path.rstrip("/")
        if clean_path in {"/watch", ""}:
            video_id = parse_qs(parsed.query).get("v", [None])[0]
        else:
            parts = [p for p in parsed.path.split("/") if p]
            if len(parts) >= 2 and parts[0] in {"embed", "shorts", "live", "v"}:
                video_id = parts[1]
            elif "v" in parse_qs(parsed.query):
                video_id = parse_qs(parsed.query).get("v", [None])[0]

    if not video_id or not YOUTUBE_ID_RE.match(video_id):
        raise LectureFetchError(
            400,
            {
                "reason": "invalid_url",
                "message": "Could not find a valid YouTube video ID in that link.",
            },
        )

    return video_id


def format_timestamp(seconds: float) -> str:
    """Format seconds as MM:SS (or HH:MM:SS for >= 1 hour)."""
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def build_chapters_from_metadata(
    raw_chapters: Optional[list], duration_seconds: int
) -> List[ChapterInfo]:
    """Convert raw YouTube chapters or auto-chunk long videos into sections."""
    chapters: List[ChapterInfo] = []
    if raw_chapters:
        for idx, ch in enumerate(raw_chapters, start=1):
            start = max(0, int(ch.get("start_time") or 0))
            end = int(ch.get("end_time") or 0)
            if end <= start:
                end = duration_seconds if idx == len(raw_chapters) else start + 60
            title = (ch.get("title") or f"Chapter {idx}").strip()
            chapters.append(
                ChapterInfo(
                    id=f"ch_{idx}",
                    title=title[:120],
                    startSec=start,
                    endSec=max(start, end),
                )
            )
        if chapters:
            return chapters

    safe_duration = max(duration_seconds, 1)
    if safe_duration <= 600:
        return [
            ChapterInfo(
                id="ch_1",
                title="Full Lecture",
                startSec=0,
                endSec=safe_duration,
            )
        ]

    # Auto-segment long lectures without explicit chapters into ~10 minute sections
    chunk_size = 600 if safe_duration <= 3600 else 900
    idx = 1
    start = 0
    while start < safe_duration:
        end = min(safe_duration, start + chunk_size)
        chapters.append(
            ChapterInfo(
                id=f"ch_{idx}",
                title=f"Section {idx} ({format_timestamp(start)}–{format_timestamp(end)})",
                startSec=start,
                endSec=end,
            )
        )
        start = end
        idx += 1
    return chapters


def _clean_caption_text(raw_text: str) -> str:
    text = html.unescape(raw_text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("\n", " ")
    return re.sub(r"\s+", " ", text).strip()


CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")


def _count_spoken_words(text: str) -> int:
    """Count spoken words across Latin, Arabic/Urdu/Hindi, Cyrillic, and CJK scripts."""
    tokens = re.findall(r"[^\W_]+", text, re.UNICODE)
    count = 0
    for tok in tokens:
        cjk_chars = len(CJK_CHAR_RE.findall(tok))
        if cjk_chars > 0:
            # CJK scripts often omit spaces; approximate ~2 chars per word
            count += max(1, (cjk_chars + 1) // 2)
        else:
            count += 1
    return count


def evaluate_speech_presence(
    segments: List[TranscriptSegment], duration_seconds: int
) -> Tuple[bool, int, List[TranscriptSegment]]:
    """
    Detect low/no speech early to avoid wasted processing on silent or music videos.
    Returns (speech_detected, spoken_word_count, cleaned_segments).
    """
    cleaned_segments: List[TranscriptSegment] = []
    raw_tag_chars = 0
    spoken_chars = 0
    spoken_words = 0

    for seg in segments:
        raw = _clean_caption_text(seg.text)
        if not raw:
            continue
        for match in NON_SPEECH_TAG_RE.finditer(raw):
            raw_tag_chars += len(match.group(0))
        spoken_only = NON_SPEECH_TAG_RE.sub(" ", raw)
        spoken_only = re.sub(r"\s+", " ", spoken_only).strip()
        if spoken_only:
            spoken_words += _count_spoken_words(spoken_only)
            spoken_chars += len(spoken_only)
            cleaned_segments.append(
                TranscriptSegment(
                    startSec=max(0.0, float(seg.startSec)),
                    durationSec=max(0.0, float(seg.durationSec)),
                    text=spoken_only,
                )
            )

    total_chars = raw_tag_chars + spoken_chars
    if total_chars == 0 or spoken_words < 15:
        return False, spoken_words, cleaned_segments

    non_speech_ratio = raw_tag_chars / max(1, total_chars)
    if non_speech_ratio > 0.72 and spoken_words < 60:
        return False, spoken_words, cleaned_segments

    if duration_seconds > 180:
        words_per_min = spoken_words / (duration_seconds / 60.0)
        if words_per_min < 1.0 and spoken_words < 25:
            return False, spoken_words, cleaned_segments

    return True, spoken_words, cleaned_segments


def _record_caption_state(
    video_id: str, detected_lang: Optional[str], yt_translated: bool
) -> None:
    """Store bounded per-video caption language and translation metadata."""
    _caption_yt_translated[video_id] = yt_translated
    if len(_caption_yt_translated) > 200:
        _caption_yt_translated.pop(next(iter(_caption_yt_translated)), None)

    if detected_lang:
        normalized = detected_lang.split("-")[0].lower()
        _caption_lang_by_video[video_id] = normalized
        if len(_caption_lang_by_video) > 200:
            _caption_lang_by_video.pop(next(iter(_caption_lang_by_video)), None)


def _record_caption_error(video_id: str, reason: str) -> None:
    """Store bounded per-video caption failure classification."""
    _caption_error_by_video[video_id] = reason
    if len(_caption_error_by_video) > 200:
        _caption_error_by_video.pop(next(iter(_caption_error_by_video)), None)


def _get_yt_proxy_url() -> Optional[str]:
    """Return optional residential proxy URL configured for cloud deployments."""
    proxy = (os.getenv("YT_PROXY_URL") or os.getenv("YOUTUBE_PROXY_URL") or "").strip()
    return proxy or None


def _ytdlp_extract_info_sync(
    video_id: str,
    download: bool = False,
    extra_opts: Optional[dict] = None,
    profiles: Tuple[List[str], ...] = YTDLP_CLIENT_PROFILES,
) -> Tuple[dict, Optional[Path]]:
    """Run yt-dlp across resilient YouTube player client profiles."""
    last_exc: Optional[Exception] = None
    url = f"https://www.youtube.com/watch?v={video_id}"
    proxy_url = _get_yt_proxy_url()
    for clients in profiles:
        opts: dict = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": not download,
            "noplaylist": True,
            "socket_timeout": 15,
            "extractor_args": {"youtube": {"player_client": clients}},
        }
        if proxy_url:
            opts["proxy"] = proxy_url
        if not download:
            opts["ignore_no_formats_error"] = True
        if extra_opts:
            opts.update(extra_opts)
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=download)
                prepared = Path(ydl.prepare_filename(info)) if download else None
                return info, prepared
        except Exception as exc:
            last_exc = exc
            continue
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("yt-dlp failed without an error.")


def _fetch_metadata_sync(video_id: str, youtube_url: str) -> dict:
    """Extract video title, channel, duration, chapters, and caption tracks using yt-dlp."""
    try:
        info, _ = _ytdlp_extract_info_sync(video_id, download=False)
        return {
            "title": info.get("title") or f"YouTube Lecture ({video_id})",
            "channel": info.get("uploader") or info.get("channel"),
            "durationSeconds": int(info.get("duration") or 0),
            "rawChapters": info.get("chapters") or [],
            "description": info.get("description") or "",
            "subtitles": info.get("subtitles") or {},
            "automaticCaptions": info.get("automatic_captions") or {},
        }
    except Exception:
        # Lightweight oEmbed fallback if yt-dlp metadata extraction hits a temporary block
        try:
            resp = httpx.get(
                "https://www.youtube.com/oembed",
                params={"url": youtube_url, "format": "json"},
                timeout=8.0,
            )
            if resp.status_code == 200:
                data = resp.json()
                return {
                    "title": data.get("title") or f"YouTube Lecture ({video_id})",
                    "channel": data.get("author_name"),
                    "durationSeconds": 0,
                    "rawChapters": [],
                    "description": "",
                }
        except Exception:
            pass
        return {
            "title": f"YouTube Lecture ({video_id})",
            "channel": None,
            "durationSeconds": 0,
            "rawChapters": [],
            "description": "",
        }


def _select_ytdlp_caption_track(
    subtitles: dict, automatic_captions: dict
) -> Tuple[Optional[list], Optional[str], bool]:
    """Select best caption format list, detected language, and yt_translated flag."""
    en_codes = ["en", "en-US", "en-GB", "en-CA", "en-AU"]
    for code in en_codes:
        if subtitles.get(code):
            return subtitles[code], "en", False

    if automatic_captions.get("en-orig"):
        return automatic_captions["en-orig"], "en", False

    other_orig = [
        k[:-5]
        for k in automatic_captions
        if k.endswith("-orig") and not k.startswith("en")
    ]
    for code in en_codes:
        if automatic_captions.get(code):
            if other_orig:
                return automatic_captions[code], other_orig[0], True
            return automatic_captions[code], "en", False

    if subtitles:
        first_lang = next(iter(subtitles))
        return subtitles[first_lang], first_lang, False

    if automatic_captions:
        orig_keys = [k for k in automatic_captions if k.endswith("-orig")]
        first_lang = orig_keys[0] if orig_keys else next(iter(automatic_captions))
        base_lang = first_lang[:-5] if first_lang.endswith("-orig") else first_lang
        return automatic_captions[first_lang], base_lang, False

    return None, None, False


def _parse_json3_captions(raw_json: str) -> List[TranscriptSegment]:
    """Parse YouTube json3 caption payload into TranscriptSegment entries."""
    payload = json.loads(raw_json)
    segments: List[TranscriptSegment] = []
    for ev in payload.get("events") or []:
        segs = ev.get("segs")
        if not segs:
            continue
        text = "".join(str(s.get("utf8", "")) for s in segs)
        cleaned = re.sub(r"\s+", " ", text).strip()
        if not cleaned:
            continue
        start_sec = max(0.0, float(ev.get("tStartMs", 0)) / 1000.0)
        dur_sec = max(0.0, float(ev.get("dDurationMs", 0)) / 1000.0)
        segments.append(
            TranscriptSegment(startSec=start_sec, durationSec=dur_sec, text=cleaned)
        )
    return segments


def _parse_srv_xml_captions(raw_xml: str) -> List[TranscriptSegment]:
    """Parse YouTube srv1 XML caption payload into TranscriptSegment entries."""
    root = ET.fromstring(raw_xml)
    segments: List[TranscriptSegment] = []
    for elem in root.findall(".//text"):
        text = "".join(elem.itertext())
        cleaned = re.sub(r"\s+", " ", html.unescape(text)).strip()
        if not cleaned:
            continue
        start_sec = max(0.0, float(elem.attrib.get("start", 0.0)))
        dur_sec = max(0.0, float(elem.attrib.get("dur", 0.0)))
        segments.append(
            TranscriptSegment(startSec=start_sec, durationSec=dur_sec, text=cleaned)
        )
    return segments


def _parse_vtt_time(ts: str) -> float:
    parts = ts.strip().replace(",", ".").split(":")
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    if len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    return 0.0


def _parse_vtt_captions(raw_vtt: str) -> List[TranscriptSegment]:
    """Parse WebVTT caption text into TranscriptSegment entries, skipping duplicates."""
    segments: List[TranscriptSegment] = []
    blocks = re.split(r"\r?\n\r?\n", raw_vtt.strip())
    last_text = ""
    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        time_idx = next((i for i, ln in enumerate(lines) if "-->" in ln), -1)
        if time_idx < 0:
            continue
        times = lines[time_idx].split("-->")
        start_sec = _parse_vtt_time(times[0])
        end_sec = _parse_vtt_time(times[1].split()[0]) if len(times) > 1 else start_sec
        cue_lines = [re.sub(r"<[^>]+>", "", ln).strip() for ln in lines[time_idx + 1 :]]
        text = re.sub(r"\s+", " ", " ".join(c for c in cue_lines if c)).strip()
        if not text or text == last_text:
            continue
        last_text = text
        segments.append(
            TranscriptSegment(
                startSec=max(0.0, start_sec),
                durationSec=max(0.0, end_sec - start_sec),
                text=text,
            )
        )
    return segments


def _fetch_captions_from_ytdlp_tracks(
    video_id: str, subtitles: dict, automatic_captions: dict
) -> Optional[List[TranscriptSegment]]:
    """Download and parse captions from yt-dlp subtitle/automatic_captions dictionaries."""
    formats, detected_lang, yt_translated = _select_ytdlp_caption_track(
        subtitles or {}, automatic_captions or {}
    )
    if not formats:
        return None

    by_ext = {str(f.get("ext", "")).lower(): f for f in formats if f.get("url")}
    proxy_url = _get_yt_proxy_url()
    for ext in ("json3", "srv1", "vtt"):
        fmt = by_ext.get(ext)
        if not fmt:
            continue
        try:
            get_kwargs: dict = {"timeout": 15.0, "follow_redirects": True}
            if proxy_url:
                get_kwargs["proxy"] = proxy_url
            resp = httpx.get(fmt["url"], **get_kwargs)
            resp.raise_for_status()
            if ext == "json3":
                segments = _parse_json3_captions(resp.text)
            elif ext == "srv1":
                segments = _parse_srv_xml_captions(resp.text)
            else:
                segments = _parse_vtt_captions(resp.text)
            if segments:
                _record_caption_state(video_id, detected_lang, yt_translated)
                return segments
        except Exception:
            continue
    return None


def _fetch_captions_via_ytdlp_sync(video_id: str) -> Optional[List[TranscriptSegment]]:
    """Extract caption tracks via yt-dlp when youtube-transcript-api is blocked or fails."""
    try:
        info, _ = _ytdlp_extract_info_sync(video_id, download=False)
    except Exception:
        return None
    return _fetch_captions_from_ytdlp_tracks(
        video_id,
        info.get("subtitles") or {},
        info.get("automatic_captions") or {},
    )


def _fetch_captions_sync(video_id: str) -> Optional[List[TranscriptSegment]]:
    """Fetch YouTube captions via youtube-transcript-api, with yt-dlp caption fallback."""
    proxy_url = _get_yt_proxy_url()
    api = (
        YouTubeTranscriptApi(
            proxy_config=GenericProxyConfig(http_url=proxy_url, https_url=proxy_url)
        )
        if proxy_url
        else YouTubeTranscriptApi()
    )
    try:
        transcript_list = api.list(video_id)
    except VideoUnavailable as exc:
        raise LectureFetchError(
            404,
            {
                "reason": "video_unavailable",
                "message": "This YouTube video is unavailable or private.",
            },
        ) from exc
    except (TranscriptsDisabled, NoTranscriptFound):
        _record_caption_error(video_id, "no_captions")
        return None
    except Exception as exc:
        err_name = type(exc).__name__
        if "Blocked" in err_name or "TooManyRequests" in err_name or "429" in str(exc):
            _record_caption_error(video_id, "youtube_blocked")
        return _fetch_captions_via_ytdlp_sync(video_id)

    chosen = None
    detected_lang: Optional[str] = None
    yt_translated = False
    preferred_langs = ["en", "en-US", "en-GB", "en-CA", "en-AU"]
    try:
        chosen = transcript_list.find_manually_created_transcript(preferred_langs)
        detected_lang = getattr(chosen, "language_code", "en")
    except Exception:
        try:
            chosen = transcript_list.find_generated_transcript(preferred_langs)
            detected_lang = getattr(chosen, "language_code", "en")
        except Exception:
            # Prefer any translatable transcript and translate it into English
            available = list(transcript_list)
            translatable = [tr for tr in available if getattr(tr, "is_translatable", False)]
            chosen = translatable[0] if translatable else (available[0] if available else None)
            if chosen is not None:
                detected_lang = getattr(chosen, "language_code", None)
                if detected_lang and not detected_lang.lower().startswith("en"):
                    try:
                        if chosen.is_translatable:
                            chosen = chosen.translate("en")
                            yt_translated = True
                    except Exception:
                        yt_translated = False

    if chosen is None:
        return _fetch_captions_via_ytdlp_sync(video_id)

    _record_caption_state(video_id, detected_lang, yt_translated)

    try:
        fetched = chosen.fetch()
    except Exception as exc:
        err_name = type(exc).__name__
        if "Blocked" in err_name or "TooManyRequests" in err_name or "429" in str(exc):
            _record_caption_error(video_id, "youtube_blocked")
        return _fetch_captions_via_ytdlp_sync(video_id)

    segments: List[TranscriptSegment] = []
    for item in fetched:
        text = getattr(item, "text", None)
        start = getattr(item, "start", 0.0)
        duration = getattr(item, "duration", 0.0)
        if text is None and isinstance(item, dict):
            text = item.get("text", "")
            start = item.get("start", 0.0)
            duration = item.get("duration", 0.0)
        if text:
            segments.append(
                TranscriptSegment(
                    startSec=float(start or 0.0),
                    durationSec=float(duration or 0.0),
                    text=str(text),
                )
            )
    if segments:
        return segments
    return _fetch_captions_via_ytdlp_sync(video_id)


def _download_audio_sync(video_id: str, temp_dir: str) -> Tuple[Path, str]:
    """Download lightweight audio track via yt-dlp for fallback transcription."""
    out_template = str(Path(temp_dir) / f"{video_id}.%(ext)s")
    extra_opts = {
        "format": "worstaudio[ext=m4a]/worstaudio/bestaudio/worst[acodec!=none]/best[acodec!=none]",
        "outtmpl": out_template,
        "max_filesize": 24 * 1024 * 1024,
        "socket_timeout": 20,
    }
    _, filename = _ytdlp_extract_info_sync(
        video_id,
        download=True,
        extra_opts=extra_opts,
        profiles=(["default"], ["android_vr"]),
    )
    if filename is None or not filename.exists():
        matches = list(Path(temp_dir).glob(f"{video_id}.*"))
        if not matches:
            raise RuntimeError("Audio download did not produce a file.")
        filename = matches[0]

    ext = filename.suffix.lower().lstrip(".")
    mime_map = {
        "m4a": "audio/mp4",
        "mp4": "video/mp4",
        "webm": "audio/webm",
        "ogg": "audio/ogg",
        "opus": "audio/ogg",
        "mp3": "audio/mpeg",
        "wav": "audio/wav",
    }
    return filename, mime_map.get(ext, "audio/mp4")


_TRANSCRIBE_PROMPT = (
    "You are transcribing an educational lecture video or audio track. "
    "Detect whether there is substantial spoken lecture content (vs silence, pure music, or noise). "
    "Identify the primary spoken ISO-639-1 language code (e.g. 'en', 'es', 'ur', 'hi', 'ar'). "
    "Always output all segment text in clear English—if the speaker uses another language, translate their speech accurately into English. "
    "Return strict JSON matching: "
    '{"speechDetected": boolean, "detectedLanguage": string, "segments": [{"startSec": number, "text": string}]}. '
    "Keep segments roughly 15-30 seconds each with accurate startSec timestamps. "
    "If there is little or no spoken lecture, set speechDetected to false and segments to []."
)


async def _run_gemini_transcription(
    media_part: dict, gemini_api_key: str
) -> Tuple[bool, List[TranscriptSegment], Optional[str]]:
    """Call Gemini multimodal API to transcribe lecture speech into English segments."""
    payload = {
        "contents": [{"parts": [{"text": _TRANSCRIBE_PROMPT}, media_part]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.1,
        },
    }

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.5-flash:generateContent?key={gemini_api_key}"
    )
    async with httpx.AsyncClient(timeout=120.0) as client:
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
    speech_detected = bool(parsed.get("speechDetected", False))
    detected_lang = parsed.get("detectedLanguage")
    if isinstance(detected_lang, str) and detected_lang.strip():
        detected_lang = detected_lang.strip().split("-")[0].lower()
    else:
        detected_lang = None
    raw_segments = parsed.get("segments") or []
    segments = [
        TranscriptSegment(
            startSec=max(0.0, float(seg.get("startSec", 0.0))),
            durationSec=15.0,
            text=str(seg.get("text", "")).strip(),
        )
        for seg in raw_segments
        if str(seg.get("text", "")).strip()
    ]
    return speech_detected, segments, detected_lang


async def _transcribe_youtube_url_with_gemini(
    youtube_url: str, gemini_api_key: str
) -> Tuple[bool, List[TranscriptSegment], Optional[str]]:
    """Transcribe a public YouTube URL directly via Gemini without downloading audio locally."""
    media_part = {"file_data": {"mime_type": "video/mp4", "file_uri": youtube_url}}
    return await _run_gemini_transcription(media_part, gemini_api_key)


async def _transcribe_audio_with_gemini(
    audio_path: Path, mime_type: str, gemini_api_key: str
) -> Tuple[bool, List[TranscriptSegment], Optional[str]]:
    """Transcribe downloaded lecture audio via Gemini multimodal API."""
    audio_bytes = audio_path.read_bytes()
    if len(audio_bytes) > 19 * 1024 * 1024:
        # Respect inline payload ceiling cleanly
        raise LectureFetchError(
            422,
            {
                "reason": "audio_too_large",
                "message": (
                    "Captions are disabled and this video's audio exceeds the inline "
                    "transcription limit. Try pasting the lecture transcript or notes instead."
                ),
            },
        )

    b64_audio = base64.b64encode(audio_bytes).decode("ascii")
    media_part = {"inline_data": {"mime_type": mime_type, "data": b64_audio}}
    return await _run_gemini_transcription(media_part, gemini_api_key)


async def _check_cancelled(
    cancel_check: Optional[Callable[[], Awaitable[bool]]],
) -> None:
    if cancel_check is not None and await cancel_check():
        raise FetchCancelledError()


async def fetch_lecture(
    youtube_url: str,
    request_id: Optional[str] = None,
    gemini_api_key: Optional[str] = None,
    cancel_check: Optional[Callable[[], Awaitable[bool]]] = None,
) -> LectureFetchResponse:
    """
    Fetch lecture metadata, chapters, and transcript (with automatic audio
    transcription fallback and early low/no-speech detection).
    """
    set_progress(request_id, "validating", "Validating YouTube link...")
    video_id = extract_video_id(youtube_url)
    canonical_url = f"https://www.youtube.com/watch?v={video_id}"

    await _check_cancelled(cancel_check)
    set_progress(request_id, "metadata", "Fetching video metadata and chapters...")
    meta = await asyncio.to_thread(_fetch_metadata_sync, video_id, canonical_url)

    await _check_cancelled(cancel_check)
    set_progress(request_id, "captions", "Retrieving lecture captions...")
    _caption_lang_by_video.pop(video_id, None)
    _caption_yt_translated.pop(video_id, None)
    _caption_error_by_video.pop(video_id, None)
    raw_segments = await asyncio.to_thread(_fetch_captions_sync, video_id)
    if raw_segments is None and (meta.get("subtitles") or meta.get("automaticCaptions")):
        raw_segments = await asyncio.to_thread(
            _fetch_captions_from_ytdlp_tracks,
            video_id,
            meta.get("subtitles") or {},
            meta.get("automaticCaptions") or {},
        )
    transcription_source = "captions"
    detected_language: Optional[str] = _caption_lang_by_video.get(video_id, "en") if raw_segments else None
    yt_translated = _caption_yt_translated.get(video_id, False)
    effective_key = (gemini_api_key or os.getenv("GEMINI_API_KEY") or "").strip()

    duration_seconds = int(meta.get("durationSeconds") or 0)
    if duration_seconds == 0 and raw_segments:
        last_seg = raw_segments[-1]
        duration_seconds = int(last_seg.startSec + last_seg.durationSec)

    if raw_segments is None:
        # Early music/no-speech hint before spending audio download/transcription compute
        title_text = meta.get("title") or ""
        if MUSIC_TITLE_RE.search(title_text):
            raise LectureFetchError(
                422,
                {
                    "speechDetected": False,
                    "reason": "low_or_no_speech",
                    "message": (
                        "Little or no spoken lecture was detected. "
                        "Try pasting lecture notes or choosing another video."
                    ),
                },
            )

        await _check_cancelled(cancel_check)
        set_progress(
            request_id,
            "audio_fallback",
            "Captions unavailable — running automatic audio transcription fallback...",
        )
        if not effective_key:
            if _caption_error_by_video.get(video_id) == "youtube_blocked":
                raise LectureFetchError(
                    422,
                    {
                        "speechDetected": False,
                        "reason": "youtube_rate_limited",
                        "message": (
                            "YouTube temporarily rate-limited caption requests from this network. "
                            "Wait a moment and retry, add a Gemini API key in AI Settings, or paste your lecture notes instead."
                        ),
                    },
                )
            raise LectureFetchError(
                422,
                {
                    "speechDetected": False,
                    "reason": "captions_unavailable_no_transcriber",
                    "message": (
                        "This video has no captions available. Add a Gemini API key in "
                        "AI Settings for automatic audio transcription, or paste your lecture notes instead."
                    ),
                },
            )

        transcribe_result = None
        prefer_direct_gemini = bool(os.getenv("VERCEL")) or (
            _caption_error_by_video.get(video_id) == "youtube_blocked"
        )
        if prefer_direct_gemini:
            set_progress(
                request_id,
                "transcribing_audio",
                "Transcribing YouTube lecture directly with Gemini...",
            )
            try:
                transcribe_result = await _transcribe_youtube_url_with_gemini(
                    canonical_url, effective_key
                )
            except Exception:
                transcribe_result = None

        if transcribe_result is None:
            with tempfile.TemporaryDirectory(prefix="lec_audio_") as tmp_dir:
                try:
                    audio_path, mime_type = await asyncio.to_thread(
                        _download_audio_sync, video_id, tmp_dir
                    )
                    await _check_cancelled(cancel_check)
                    set_progress(
                        request_id,
                        "transcribing_audio",
                        "Transcribing lecture audio and checking speech clarity...",
                    )
                    transcribe_result = await _transcribe_audio_with_gemini(
                        audio_path, mime_type, effective_key
                    )
                except LectureFetchError:
                    raise
                except Exception as exc:
                    if not prefer_direct_gemini:
                        try:
                            set_progress(
                                request_id,
                                "transcribing_audio",
                                "Transcribing YouTube lecture directly with Gemini...",
                            )
                            transcribe_result = await _transcribe_youtube_url_with_gemini(
                                canonical_url, effective_key
                            )
                        except Exception:
                            transcribe_result = None
                    if transcribe_result is None:
                        raise LectureFetchError(
                            422,
                            {
                                "speechDetected": False,
                                "reason": "audio_fallback_failed",
                                "message": (
                                    "Captions were unavailable and automatic audio download could not complete. "
                                    "Try pasting lecture notes or choosing another video."
                                ),
                            },
                        ) from exc

        if len(transcribe_result) == 3:
            speech_ok, audio_segments, audio_lang = transcribe_result
        else:
            speech_ok, audio_segments = transcribe_result
            audio_lang = None
        if not speech_ok or not audio_segments:
            raise LectureFetchError(
                422,
                {
                    "speechDetected": False,
                    "reason": "low_or_no_speech",
                    "message": (
                        "Little or no spoken lecture was detected. "
                        "Try pasting lecture notes or choosing another video."
                    ),
                },
            )
        raw_segments = audio_segments
        transcription_source = "audio_fallback"
        detected_language = audio_lang or "en"

    await _check_cancelled(cancel_check)
    set_progress(request_id, "speech_check", "Verifying spoken lecture content...")
    speech_detected, word_count, cleaned_segments = evaluate_speech_presence(
        raw_segments, duration_seconds
    )
    if not speech_detected:
        raise LectureFetchError(
            422,
            {
                "speechDetected": False,
                "reason": "low_or_no_speech",
                "message": (
                    "Little or no spoken lecture was detected. "
                    "Try pasting lecture notes or choosing another video."
                ),
            },
        )

    # Guarantee transcript & title are translated into English if non-English/Hinglish text remains
    lang_hint = None if yt_translated else detected_language
    if needs_english_translation((seg.text for seg in cleaned_segments), detected_lang=lang_hint):
        await _check_cancelled(cancel_check)
        set_progress(request_id, "translating", "Translating lecture transcript into English...")
        translated_texts, detected_by_translator = await translate_texts_to_english(
            [seg.text for seg in cleaned_segments],
            source_lang=lang_hint,
            gemini_api_key=effective_key or None,
        )
        cleaned_segments = [
            TranscriptSegment(
                startSec=seg.startSec,
                durationSec=seg.durationSec,
                text=new_text,
            )
            for seg, new_text in zip(cleaned_segments, translated_texts)
        ]
        if detected_by_translator and (not detected_language or detected_language == "en"):
            detected_language = detected_by_translator

    lecture_title = meta["title"]
    if contains_non_english_script(lecture_title) or looks_like_hinglish_or_non_english(lecture_title):
        translated_titles, _ = await translate_texts_to_english(
            [lecture_title],
            source_lang=detected_language if detected_language != "en" else None,
            gemini_api_key=effective_key or None,
        )
        if translated_titles and translated_titles[0].strip():
            lecture_title = translated_titles[0].strip()

    if duration_seconds == 0 and cleaned_segments:
        last = cleaned_segments[-1]
        duration_seconds = max(1, int(last.startSec + max(last.durationSec, 5.0)))

    chapters = build_chapters_from_metadata(meta.get("rawChapters"), duration_seconds)
    lecture_id = f"lec_{uuid.uuid4().hex[:10]}"
    stored = StoredLecture(
        lecture_id=lecture_id,
        video_id=video_id,
        youtube_url=canonical_url,
        title=lecture_title,
        channel=meta.get("channel"),
        duration_seconds=duration_seconds,
        chapters=chapters,
        segments=cleaned_segments,
        transcription_source=transcription_source,
        detected_language=detected_language,
    )
    lecture_store.put(stored)

    preview_text = " ".join(seg.text for seg in cleaned_segments[:18])
    if len(preview_text) > 520:
        preview_text = preview_text[:517].rstrip() + "..."

    set_progress(request_id, "ready", "Transcript ready!")
    return LectureFetchResponse(
        lectureId=lecture_id,
        videoId=video_id,
        youtubeUrl=canonical_url,
        title=lecture_title,
        channel=meta.get("channel"),
        durationSeconds=duration_seconds,
        detectedLanguage=detected_language,
        chapters=chapters,
        transcriptionSource=transcription_source,
        speechDetected=True,
        transcriptReady=True,
        transcriptPreview=preview_text,
        wordCount=word_count,
        segments=cleaned_segments,
    )
