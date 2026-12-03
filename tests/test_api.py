"""Automated API and logic tests for YouTube Lecture Transcript Quiz Maker."""

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.lecture_service import extract_video_id
from app.models import TranscriptSegment
from main import app

client = TestClient(app)


def test_health_and_static_assets():
    assert client.get("/api/health").json() == {"status": "ok"}

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert "QUIZ MANIA ByDuaBilal" in index_resp.text
    assert "Fetch Video" in index_resp.text
    assert "Or paste transcript / notes" in index_resp.text
    assert "For personal study and educational review." in index_resp.text

    assert client.get("/static/styles.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200


def test_youtube_url_validation():
    assert extract_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_video_id("https://www.youtube.com/watch/?v=dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_video_id("https://www.youtube.com/?v=dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_video_id("https://youtu.be/dQw4w9WgXcQ?t=42") == "dQw4w9WgXcQ"
    assert extract_video_id("https://www.youtube.com/live/dQw4w9WgXcQ") == "dQw4w9WgXcQ"

    resp = client.post("/api/lecture/fetch", json={"youtubeUrl": "https://example.com/not-youtube"})
    assert resp.status_code == 400
    assert resp.json()["reason"] == "invalid_url"


def test_lecture_fetch_with_captions_and_sectioned_quiz():
    mock_meta = {
        "title": "Introduction to Linear Momentum",
        "channel": "Physics OpenCourse",
        "durationSeconds": 1800,
        "rawChapters": [
            {"title": "Impulse Basics", "start_time": 0, "end_time": 900},
            {"title": "Momentum Conservation", "start_time": 900, "end_time": 1800},
        ],
        "description": "Lecture on impulse and linear momentum.",
    }
    mock_segments = [
        TranscriptSegment(
            startSec=120,
            durationSec=10,
            text="Impulse is defined as the product of net force and the time interval.",
        ),
        TranscriptSegment(
            startSec=245,
            durationSec=12,
            text="When a force of 12 N acts for 0.5 s, the delivered impulse is 6.0 N·s.",
        ),
        TranscriptSegment(
            startSec=1100,
            durationSec=15,
            text="Conservation of Momentum states that total momentum stays constant in isolated collisions.",
        ),
    ]

    with (
        patch("app.lecture_service._fetch_metadata_sync", return_value=mock_meta),
        patch("app.lecture_service._fetch_captions_sync", return_value=mock_segments),
    ):
        fetch_resp = client.post(
            "/api/lecture/fetch",
            json={"youtubeUrl": "https://www.youtube.com/watch?v=lec12345678"},
        )

    assert fetch_resp.status_code == 200
    lec = fetch_resp.json()
    assert lec["title"] == "Introduction to Linear Momentum"
    assert lec["transcriptionSource"] == "captions"
    assert lec["speechDetected"] is True
    assert lec["detectedLanguage"] == "en"
    assert len(lec["chapters"]) == 2

    # Generate quiz scoped ONLY to chapter 1 (0 - 900s)
    quiz_resp = client.post(
        "/api/quiz/generate",
        json={
            "sourceType": "youtube",
            "lectureId": lec["lectureId"],
            "sections": [{"startSec": 0, "endSec": 900, "label": "Impulse Basics"}],
            "questionCount": 5,
            "difficulty": "balanced",
            "outputLanguage": "en",
        },
    )
    assert quiz_resp.status_code == 200
    quiz = quiz_resp.json()
    assert quiz["outputLanguage"] == "en"
    assert quiz["sourceLanguage"] == "en"
    assert len(quiz["questions"]) == 5
    for q in quiz["questions"]:
        assert set(q["options"].keys()) == {"A", "B", "C", "D"}
        assert q["correctOption"] in {"A", "B", "C", "D"}
        assert q["timestampSec"] is not None
        assert 0 <= q["timestampSec"] <= 900
        assert q["timestampLabel"] is not None


def test_low_speech_detection_returns_422():
    mock_meta = {
        "title": "Study Beats Instrumental",
        "channel": "LoFi",
        "durationSeconds": 600,
        "rawChapters": [],
        "description": "",
    }
    mock_segments = [
        TranscriptSegment(startSec=0, durationSec=120, text="[Music]"),
        TranscriptSegment(startSec=120, durationSec=120, text="[Applause] [Music]"),
    ]

    with (
        patch("app.lecture_service._fetch_metadata_sync", return_value=mock_meta),
        patch("app.lecture_service._fetch_captions_sync", return_value=mock_segments),
    ):
        resp = client.post(
            "/api/lecture/fetch",
            json={"youtubeUrl": "https://www.youtube.com/watch?v=music123456"},
        )

    assert resp.status_code == 422
    body = resp.json()
    assert body["speechDetected"] is False
    assert body["reason"] == "low_or_no_speech"


def test_audio_fallback_when_captions_unavailable(tmp_path: Path):
    dummy_audio = tmp_path / "lec.m4a"
    dummy_audio.write_bytes(b"fake-audio-bytes")

    mock_meta = {
        "title": "Thermodynamics Lecture 2",
        "channel": "MIT OCW",
        "durationSeconds": 300,
        "rawChapters": [],
        "description": "",
    }
    transcribed_segments = [
        TranscriptSegment(
            startSec=30,
            durationSec=15,
            text="Entropy measures the number of microscopic configurations corresponding to a macrostate.",
        ),
        TranscriptSegment(
            startSec=90,
            durationSec=15,
            text="In a reversible isothermal expansion at 300 K, heat added equals work done by the ideal gas.",
        ),
    ]

    with (
        patch("app.lecture_service._fetch_metadata_sync", return_value=mock_meta),
        patch("app.lecture_service._fetch_captions_sync", return_value=None),
        patch(
            "app.lecture_service._download_audio_sync",
            return_value=(dummy_audio, "audio/mp4"),
        ),
        patch(
            "app.lecture_service._transcribe_audio_with_gemini",
            new=AsyncMock(return_value=(True, transcribed_segments)),
        ),
    ):
        resp = client.post(
            "/api/lecture/fetch",
            headers={"X-Gemini-Api-Key": "test-key"},
            json={"youtubeUrl": "https://www.youtube.com/watch?v=thermo12345"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["transcriptionSource"] == "audio_fallback"
    assert body["speechDetected"] is True


def test_quiz_generate_from_text_math_code_and_bounds():
    notes = """
    Impulse $J$ is defined as the product of net force and time interval: $J = F \\Delta t$.
    When a force of 12 N acts for 0.5 s, the delivered impulse is 6.0 N·s.

    ```python
    def binary_search(arr, target):
        lo, hi = 0, len(arr) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            if arr[mid] == target:
                return mid
            elif arr[mid] < target:
                lo = mid + 1
            else:
                hi = mid - 1
        return -1
    ```

    Binary search runs in O(log n) worst-case time complexity on sorted arrays.
    """

    # Boundary validation > 30 and < 1
    assert (
        client.post(
            "/api/quiz/generate",
            json={"sourceType": "text", "pastedText": notes, "questionCount": 31},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/quiz/generate",
            json={"sourceType": "text", "pastedText": notes, "questionCount": 0},
        ).status_code
        == 422
    )

    # Valid custom count = 12
    resp = client.post(
        "/api/quiz/generate",
        json={
            "sourceType": "text",
            "pastedText": notes,
            "questionCount": 12,
            "difficulty": "balanced",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["language"] == "en"
    assert len(data["questions"]) == 12
    assert any(q["codeSnippet"] is not None for q in data["questions"])
    assert any("$" in q["stem"] or "$" in str(q["options"].values()) for q in data["questions"])

    # Verify correctOption is not hardcoded to a single letter across questions
    correct_slots = {q["correctOption"] for q in data["questions"]}
    assert len(correct_slots) >= 2


def test_non_english_transcript_is_translated_to_english():
    from youtube_transcript_api._errors import NoTranscriptFound
    from app.lecture_service import _fetch_captions_sync

    class FakeTranscript:
        def __init__(self, lang, translatable, text):
            self.language_code = lang
            self.is_translatable = translatable
            self._text = text
            self.translated_to = None

        def translate(self, target):
            self.translated_to = target
            return FakeTranscript("en", False, "Translated English physics lecture segment.")

        def fetch(self):
            return [{"text": self._text, "start": 5.0, "duration": 4.0}]

    class FakeTranscriptList:
        def __init__(self, items):
            self._items = items

        def find_manually_created_transcript(self, langs):
            raise NoTranscriptFound("vid", langs, {})

        def find_generated_transcript(self, langs):
            raise NoTranscriptFound("vid", langs, {})

        def __iter__(self):
            return iter(self._items)

    non_translatable = FakeTranscript("es", False, "Segmento en espanol")
    translatable = FakeTranscript("fr", True, "Segment en francais")
    fake_list = FakeTranscriptList([non_translatable, translatable])

    with patch("app.lecture_service.YouTubeTranscriptApi.list", return_value=fake_list):
        segments = _fetch_captions_sync("vid12345678")

    assert segments is not None
    assert translatable.translated_to == "en"
    assert segments[0].text == "Translated English physics lecture segment."


def test_gemini_prompt_enforces_english_only():
    captured_payloads = []

    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": (
                                        '{"questions": [{"stem": "What is Newton second law?", '
                                        '"codeSnippet": null, "correctAnswer": "$F = ma$", '
                                        '"distractors": ["$F = m/a$", "$F = -ma$", "$F = ma^2$"], '
                                        '"explanation": "Force equals mass times acceleration.", '
                                        '"difficulty": "easy", "timestampSec": null, "timestampLabel": null}]}'
                                    )
                                }
                            ]
                        }
                    }
                ]
            }

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None):
            captured_payloads.append(json)
            return FakeResponse()

    with patch("app.quiz_service.httpx.AsyncClient", FakeAsyncClient):
        resp = client.post(
            "/api/quiz/generate",
            headers={"X-Gemini-Api-Key": "fake-key"},
            json={
                "sourceType": "text",
                "pastedText": "La segunda ley de Newton establece que F = m * a en mecanica clasica.",
                "questionCount": 1,
                "difficulty": "easy",
            },
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["language"] == "en"
    assert body["outputLanguage"] == "en"
    assert body["generationEngine"] == "gemini"
    prompt_sent = captured_payloads[0]["contents"][0]["parts"][0]["text"]
    assert "OUTPUT LANGUAGE: English ONLY" in prompt_sent


def test_non_latin_speech_detection_and_detected_language():
    from app.lecture_service import _caption_lang_by_video, evaluate_speech_presence

    arabic_segments = [
        TranscriptSegment(
            startSec=0,
            durationSec=15,
            text="قانون نيوتن الثاني ينص على أن القوة تساوي الكتلة مضروبة في التسارع في الميكانيكا الكلاسيكية الحديثة.",
        ),
        TranscriptSegment(
            startSec=15,
            durationSec=15,
            text="كما أن الزخم الخطي يساوي حاصل ضرب الكتلة في السرعة المتجهة للجسم المتحرك في نظام معزول.",
        ),
    ]
    speech_ok, word_count, cleaned = evaluate_speech_presence(arabic_segments, 120)
    assert speech_ok is True
    assert word_count >= 20
    assert len(cleaned) == 2

    # Check _caption_lang_by_video recording from non-English caption fetch
    from youtube_transcript_api._errors import NoTranscriptFound
    from app.lecture_service import _fetch_captions_sync

    class FakeTr:
        def __init__(self, lang, translatable, text):
            self.language_code = lang
            self.is_translatable = translatable
            self._text = text

        def translate(self, target):
            return FakeTr("en", False, "Translated English lecture segment.")

        def fetch(self):
            return [{"text": self._text, "start": 1.0, "duration": 3.0}]

    class FakeList:
        def find_manually_created_transcript(self, langs):
            raise NoTranscriptFound("vid", langs, {})

        def find_generated_transcript(self, langs):
            raise NoTranscriptFound("vid", langs, {})

        def __iter__(self):
            return iter([FakeTr("es-MX", True, "Hola mundo")])

    with patch("app.lecture_service.YouTubeTranscriptApi.list", return_value=FakeList()):
        _fetch_captions_sync("vid_es_12345")

    assert _caption_lang_by_video.get("vid_es_12345") == "es"


def test_plural_digits_not_parsed_as_seconds():
    from app.quiz_service import NUM_UNIT_RE

    assert NUM_UNIT_RE.search("Recognizing handwritten 3s and 4s in pixels.") is None
    assert NUM_UNIT_RE.search("A force of 12 Neutrons.") is None
    m = NUM_UNIT_RE.search("A force of 12 N acts for 0.5 s.")
    assert m is not None
    assert m.group(1) == "12"
    assert (m.group(2) or m.group(3)) == "N"
    pct = NUM_UNIT_RE.search("Accuracy reached 95% on the test set.")
    assert pct is not None
    assert pct.group(1) == "95"
    assert pct.group(2) == "%"


def test_hindi_and_hinglish_transcripts_produce_english_only_quiz():
    from app.translator import contains_non_english_script, looks_like_hinglish_or_non_english

    assert contains_non_english_script("न्यूटन का दूसरा नियम बल बराबर द्रव्यमान गुणा त्वरण है।") is True
    assert contains_non_english_script("Calculate $J = F \\Delta t$ with $\\Delta t = 0.5\\text{ s}$.") is False
    assert looks_like_hinglish_or_non_english("Aaj hum baat karenge ki momentum kya hota hai aur yeh kaise kaam karta hai") is True

    mock_meta = {
        "title": "न्यूटन के गति के नियम",
        "channel": "Hindi Science",
        "durationSeconds": 600,
        "rawChapters": [],
        "description": "",
    }
    hindi_segments = [
        TranscriptSegment(
            startSec=10,
            durationSec=15,
            text="न्यूटन का दूसरा नियम बताता है कि बल द्रव्यमान और त्वरण का गुणनफल होता है।",
        ),
        TranscriptSegment(
            startSec=30,
            durationSec=15,
            text="संवेग संरक्षण के नियम के अनुसार किसी बंद प्रणाली का कुल संवेग स्थिर रहता है।",
        ),
    ]

    async def fake_translate(texts, source_lang=None, gemini_api_key=None):
        mapping = {
            "न्यूटन का दूसरा नियम बताता है कि बल द्रव्यमान और त्वरण का गुणनफल होता है।":
                "Newton's second law states that force is the product of mass and acceleration.",
            "संवेग संरक्षण के नियम के अनुसार किसी बंद प्रणाली का कुल संवेग स्थिर रहता है।":
                "According to conservation of momentum, total momentum of an isolated system stays constant.",
            "न्यूटन के गति के नियम": "Newton's Laws of Motion",
        }
        return [mapping.get(t, "Translated English lecture content.") for t in texts], "hi"

    with (
        patch("app.lecture_service._fetch_metadata_sync", return_value=mock_meta),
        patch("app.lecture_service._fetch_captions_sync", return_value=hindi_segments),
        patch("app.lecture_service.translate_texts_to_english", side_effect=fake_translate),
    ):
        fetch_resp = client.post(
            "/api/lecture/fetch",
            json={"youtubeUrl": "https://www.youtube.com/watch?v=hindi123456"},
        )

    assert fetch_resp.status_code == 200
    lec = fetch_resp.json()
    assert lec["title"] == "Newton's Laws of Motion"
    assert lec["detectedLanguage"] == "hi"
    assert not contains_non_english_script(lec["transcriptPreview"])

    quiz_resp = client.post(
        "/api/quiz/generate",
        json={
            "sourceType": "youtube",
            "lectureId": lec["lectureId"],
            "questionCount": 5,
            "difficulty": "balanced",
            "outputLanguage": "en",
        },
    )
    assert quiz_resp.status_code == 200
    quiz = quiz_resp.json()
    assert quiz["outputLanguage"] == "en"
    for q in quiz["questions"]:
        assert not contains_non_english_script(q["stem"])
        assert not contains_non_english_script(q["explanation"])
        for opt_val in q["options"].values():
            assert not contains_non_english_script(opt_val)


def test_ytdlp_json3_fallback_when_transcript_api_blocked():
    from youtube_transcript_api._errors import RequestBlocked

    json3_payload = (
        '{"events": ['
        '{"tStartMs": 1000, "dDurationMs": 4000, "segs": [{"utf8": "Neural networks "}, {"utf8": "learn hierarchical representations "}]},'
        '{"tStartMs": 5000, "dDurationMs": 4000, "segs": [{"utf8": "of input data through gradient descent optimization across multiple hidden layers in deep learning."}]}'
        "]}"
    )

    class FakeJson3Resp:
        status_code = 200
        text = json3_payload

        def raise_for_status(self):
            return None

    mock_meta = {
        "title": "Deep Learning Intro",
        "channel": "3Blue1Brown",
        "durationSeconds": 600,
        "rawChapters": [],
        "description": "",
        "subtitles": {"en": [{"ext": "json3", "url": "https://example.com/subs.json3"}]},
        "automaticCaptions": {},
    }

    with (
        patch("app.lecture_service._fetch_metadata_sync", return_value=mock_meta),
        patch("app.lecture_service.YouTubeTranscriptApi.list", side_effect=RequestBlocked("blocked1234")),
        patch("app.lecture_service._ytdlp_extract_info_sync", side_effect=RuntimeError("skip extra extract")),
        patch("app.lecture_service.httpx.get", return_value=FakeJson3Resp()),
    ):
        resp = client.post(
            "/api/lecture/fetch",
            json={"youtubeUrl": "https://www.youtube.com/watch?v=blocked1234"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["title"] == "Deep Learning Intro"
    assert body["transcriptionSource"] == "captions"
    assert body["wordCount"] >= 15
    assert "Neural networks" in body["transcriptPreview"]
    assert len(body["segments"]) == 2


def test_direct_gemini_youtube_url_fallback_on_cloud_block(monkeypatch):
    from youtube_transcript_api._errors import RequestBlocked

    monkeypatch.setenv("VERCEL", "1")
    captured_payloads = []

    class FakeGeminiResp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": (
                                        '{"speechDetected": true, "detectedLanguage": "hi", "segments": ['
                                        '{"startSec": 0, "text": "Algebraic identities express equations that hold true for all values of the variables."},'
                                        '{"startSec": 20, "text": "For example the square of a plus b equals a squared plus two a b plus b squared."}'
                                        "]}"
                                    )
                                }
                            ]
                        }
                    }
                ]
            }

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None):
            captured_payloads.append(json)
            return FakeGeminiResp()

    mock_meta = {
        "title": "Algebraic Identities",
        "channel": "NCERT Math",
        "durationSeconds": 600,
        "rawChapters": [],
        "description": "",
    }

    with (
        patch("app.lecture_service._fetch_metadata_sync", return_value=mock_meta),
        patch("app.lecture_service.YouTubeTranscriptApi.list", side_effect=RequestBlocked("cloudblk123")),
        patch("app.lecture_service._ytdlp_extract_info_sync", side_effect=RuntimeError("cloud blocked")),
        patch("app.lecture_service.httpx.AsyncClient", FakeAsyncClient),
    ):
        resp = client.post(
            "/api/lecture/fetch",
            headers={"X-Gemini-Api-Key": "fake-key"},
            json={"youtubeUrl": "https://www.youtube.com/watch?v=cloudblk123"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["transcriptionSource"] == "audio_fallback"
    assert body["detectedLanguage"] == "hi"
    assert len(body["segments"]) == 2
    parts = captured_payloads[0]["contents"][0]["parts"]
    assert parts[1]["file_data"]["file_uri"] == "https://www.youtube.com/watch?v=cloudblk123"


def test_stateless_youtube_quiz_generation_without_lecture_store():
    resp = client.post(
        "/api/quiz/generate",
        json={
            "sourceType": "youtube",
            "lectureId": "lec_missing_serverless_instance",
            "youtubeUrl": "https://www.youtube.com/watch?v=stateless12",
            "title": "Stateless Serverless Lecture",
            "sourceLanguage": "en",
            "segments": [
                {
                    "startSec": 10,
                    "durationSec": 15,
                    "text": "Impulse is defined as the product of net force and the time interval during collision.",
                },
                {
                    "startSec": 35,
                    "durationSec": 15,
                    "text": "When a net force of 12 N acts for 0.5 s, the resulting impulse is 6.0 N·s.",
                },
            ],
            "questionCount": 5,
            "difficulty": "balanced",
        },
    )
    assert resp.status_code == 200
    quiz = resp.json()
    assert quiz["youtubeUrl"] == "https://www.youtube.com/watch?v=stateless12"
    assert len(quiz["questions"]) == 5


