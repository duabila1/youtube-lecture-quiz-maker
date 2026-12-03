"""Pydantic models for the YouTube Lecture Transcript Quiz Maker API."""

from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field, field_validator


class ChapterInfo(BaseModel):
    """Represents a lecture chapter or auto-segmented section."""

    id: str
    title: str
    startSec: int = Field(ge=0)
    endSec: int = Field(ge=0)


class TranscriptSegment(BaseModel):
    """A timestamped transcript utterance."""

    startSec: float = Field(ge=0.0)
    durationSec: float = Field(ge=0.0)
    text: str


class LectureFetchRequest(BaseModel):
    """Request payload for POST /api/lecture/fetch."""

    youtubeUrl: str = Field(..., min_length=1, max_length=500)
    requestId: Optional[str] = Field(default=None, max_length=80)


class LectureFetchResponse(BaseModel):
    """200 OK payload for POST /api/lecture/fetch."""

    lectureId: str
    videoId: str
    youtubeUrl: str
    title: str
    channel: Optional[str] = None
    durationSeconds: int = Field(ge=0)
    detectedLanguage: Optional[str] = None
    chapters: List[ChapterInfo]
    transcriptionSource: Literal["captions", "audio_fallback"]
    speechDetected: bool = True
    transcriptReady: bool = True
    transcriptPreview: str = ""
    wordCount: int = 0
    segments: List[TranscriptSegment] = Field(default_factory=list)


class LowSpeechError(BaseModel):
    """422 Unprocessable Entity payload for low/no speech videos."""

    speechDetected: bool = False
    reason: Literal["low_or_no_speech"] = "low_or_no_speech"
    message: str = (
        "Little or no spoken lecture was detected. "
        "Try pasting lecture notes or choosing another video."
    )


class SectionInput(BaseModel):
    """Selected chapter or manual time/text section."""

    startSec: int = Field(ge=0)
    endSec: int = Field(ge=0)
    label: str = Field(default="Selected Section", max_length=200)


class CodeSnippet(BaseModel):
    """Optional syntax-highlighted code block attached to a question."""

    language: str = "text"
    code: str


class QuizGenerateRequest(BaseModel):
    """Request payload for POST /api/quiz/generate."""

    sourceType: Literal["youtube", "text"]
    lectureId: Optional[str] = None
    pastedText: Optional[str] = Field(default=None, max_length=250000)
    title: Optional[str] = Field(default=None, max_length=200)
    youtubeUrl: Optional[str] = Field(default=None, max_length=500)
    sourceLanguage: Optional[str] = Field(default=None, max_length=32)
    segments: Optional[List[TranscriptSegment]] = None
    sections: List[SectionInput] = Field(default_factory=list)
    questionCount: int = Field(default=10, ge=1, le=30)
    difficulty: Literal["balanced", "easy", "medium", "hard"] = "balanced"
    outputLanguage: Literal["en"] = "en"

    @field_validator("pastedText")
    @classmethod
    def clean_pasted_text(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        stripped = value.strip()
        return stripped if stripped else None


class QuizQuestion(BaseModel):
    """Single A-D multiple-choice question."""

    id: str
    stem: str
    codeSnippet: Optional[CodeSnippet] = None
    options: Dict[Literal["A", "B", "C", "D"], str]
    correctOption: Literal["A", "B", "C", "D"]
    explanation: str
    timestampSec: Optional[int] = Field(default=None, ge=0)
    timestampLabel: Optional[str] = None
    difficulty: Literal["easy", "medium", "hard"] = "medium"


class QuizGenerateResponse(BaseModel):
    """200 OK payload for POST /api/quiz/generate."""

    quizId: str
    title: str
    sourceType: Literal["youtube", "text"]
    youtubeUrl: Optional[str] = None
    sourceLanguage: Optional[str] = None
    outputLanguage: Literal["en"] = "en"
    language: Literal["en"] = "en"
    generationEngine: Literal["gemini", "local_nlp"] = "local_nlp"
    questions: List[QuizQuestion]
