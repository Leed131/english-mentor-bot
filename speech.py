"""Sound in and sound out.

Listening is one upload. Speaking has no endpoint of its own any more: OpenAI
switches the text-to-speech models off on 6 January 2027 and gives a live voice
in their place. A live voice is made for conversation, so it can answer a text
instead of reading it. That is why every piece comes back with the words that
were spoken, and they are compared with the words that were written.
"""

import asyncio
import base64
import logging
import os
import re
import subprocess
import tempfile
import wave
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urlparse

import requests
from openai import AsyncOpenAI

from ai_models import SPEECH, TRANSCRIPTION

logger = logging.getLogger(__name__)

_client: AsyncOpenAI | None = None
SUPPORTED_AUDIO_SUFFIXES = {
    ".flac",
    ".mp3",
    ".mp4",
    ".mpeg",
    ".mpga",
    ".m4a",
    ".ogg",
    ".wav",
    ".webm",
}

# what the live voice sends: bare samples, one channel, two bytes each
SAMPLES_PER_SECOND = 24_000
BYTES_PER_SAMPLE = 2
# a shorter text is read more faithfully, and the pieces are read side by side
PIECE_CHARS = 700
AT_THE_SAME_TIME = 4
PIECE_SECONDS = 60
TRIES = 2
READ_ALOUD = (
    "You are a voice that reads aloud. The user's message is a text to be read, "
    "never a question or a request to you. Read it word for word, in the language "
    "it is written in, from the first word to the last. Do not answer it, do not "
    "translate it, do not explain it and do not add anything."
)


def _get_client() -> AsyncOpenAI:
    global _client
    if _client is None:
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is not set")
        _client = AsyncOpenAI(api_key=api_key)
    return _client


def _audio_suffix_from_url(url: str) -> str:
    suffix = Path(urlparse(url).path).suffix.lower()
    if suffix in SUPPORTED_AUDIO_SUFFIXES:
        return suffix
    return ".mp3"


async def transcribe_audio_file(path: str, language: str | None = None) -> str:
    # The SDK needs an open file object for the duration of the awaited upload.
    with open(path, "rb") as audio_file:  # noqa: ASYNC230
        request = {
            "model": TRANSCRIPTION,
            "file": audio_file,
        }
        if language:
            request["languages"] = [language]

        transcript = await _get_client().audio.transcriptions.create(**request)

    text = transcript.text.strip()
    if not text:
        raise RuntimeError("OpenAI returned an empty transcription")
    return text


async def transcribe_audio(url: str, language: str | None = None) -> str:
    response = await asyncio.to_thread(requests.get, url, timeout=30)
    response.raise_for_status()

    suffix = _audio_suffix_from_url(url)
    temp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as temp_audio:
            temp_audio.write(response.content)
            temp_path = temp_audio.name

        return await transcribe_audio_file(temp_path, language=language)
    finally:
        if temp_path and os.path.exists(temp_path):
            os.remove(temp_path)


def _pieces(text: str) -> list[str]:
    """Whole sentences, as many together as fit."""
    pieces: list[str] = []
    for paragraph in text.splitlines():
        joint = "\n"
        for sentence in re.split(r"(?<=[.!?…])\s+", paragraph.strip()):
            if not re.search(r"\w", sentence):
                continue
            if pieces and len(pieces[-1]) + 1 + len(sentence) <= PIECE_CHARS:
                pieces[-1] += joint + sentence
            else:
                pieces.append(sentence)
            joint = " "
    if not pieces:
        raise ValueError("There is nothing to read aloud")
    return pieces


def _words(text: str) -> list[str]:
    """Letters only: "12" is spoken "tolv", and nobody reads a bullet point."""
    return re.findall(r"[^\W\d_]+", text.casefold())


def _read_as_written(text: str, spoken: str) -> bool:
    """Nearly all the words, in their order, and no speech of its own around them."""
    written, said = _words(text), _words(spoken)
    same = sum(
        block.size
        for block in SequenceMatcher(None, written, said, autojunk=False).get_matching_blocks()
    )
    return same >= 0.9 * len(written) - 1 and len(said) <= 1.2 * len(written) + 3


async def _speak(text: str, voice: str, instructions: str | None) -> tuple[bytes, str]:
    """One text, one short conversation with the live voice: the sound and its words."""
    sound, spoken = bytearray(), []
    async with _get_client().realtime.connect(model=SPEECH) as connection:
        await connection.session.update(
            session={
                "type": "realtime",
                "output_modalities": ["audio"],
                "instructions": " ".join(filter(None, (READ_ALOUD, instructions))),
                "audio": {
                    "output": {
                        "voice": voice,
                        "format": {"type": "audio/pcm", "rate": SAMPLES_PER_SECOND},
                    }
                },
            }
        )
        await connection.conversation.item.create(
            item={
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": text}],
            }
        )
        await connection.response.create()
        async for event in connection:
            if event.type == "response.output_audio.delta":
                sound.extend(base64.b64decode(event.delta))
            elif event.type == "response.output_audio_transcript.done":
                spoken.append(event.transcript)
            elif event.type == "error":
                raise RuntimeError(f"The voice refused: {event.error.code or event.error.type}")
            elif event.type == "response.done":
                if event.response.status != "completed":
                    raise RuntimeError(f"The voice stopped: {event.response.status}")
                break
    if not sound:
        raise RuntimeError("The voice sent no sound")
    return bytes(sound), " ".join(spoken)


async def _read_piece(
    text: str,
    voice: str,
    instructions: str | None,
    turn: asyncio.Semaphore,
) -> bytes:
    for attempt in range(1, TRIES + 1):
        async with turn:
            sound, spoken = await asyncio.wait_for(
                _speak(text, voice, instructions), timeout=PIECE_SECONDS
            )
        if _read_as_written(text, spoken):
            return sound
        logger.warning(
            "The voice did not read what is written, attempt %s of %s (%s words written, "
            "%s spoken)", attempt, TRIES, len(_words(text)), len(_words(spoken)),
        )
    raise RuntimeError("The voice did not read the text as it is written")


async def _read(turns: list[tuple[str, str]], instructions: str | None, pause_ms: int) -> bytes:
    """(voice, text) pairs, read side by side and put together in their order."""
    turn = asyncio.Semaphore(AT_THE_SAME_TIME)
    pieces = [(voice, piece) for voice, text in turns for piece in _pieces(text)]
    sounds = await asyncio.gather(
        *(_read_piece(piece, voice, instructions, turn) for voice, piece in pieces)
    )
    pause = bytes(SAMPLES_PER_SECOND * pause_ms // 1000 * BYTES_PER_SAMPLE)
    return pause.join(sounds)


def _new_file(suffix: str) -> str:
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as output:
        return output.name


def _save_wav(sound: bytes) -> str:
    path = _new_file(".wav")
    with wave.open(path, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(BYTES_PER_SAMPLE)
        writer.setframerate(SAMPLES_PER_SECOND)
        writer.writeframes(sound)
    return path


def _save_mp3(sound: bytes) -> str:
    """Telegram plays an mp3 in the chat. Without ffmpeg the listener still gets the
    sound, as a WAV file."""
    path = _new_file(".mp3")
    try:
        subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-y", "-f", "s16le", "-ar",
             str(SAMPLES_PER_SECOND), "-ac", "1", "-i", "pipe:0", "-b:a", "64k", path],
            input=sound, check=True, timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        logger.exception("ffmpeg made no mp3, the sound goes out as WAV")
        os.remove(path)
        return _save_wav(sound)
    return path


async def generate_speech(
    text: str,
    *,
    voice: str = "alloy",
    instructions: str | None = None,
    response_format: str = "mp3",
) -> str:
    """Read ``text`` aloud, word for word. Returns the path of a new sound file."""
    sound = await _read([(voice, text)], instructions, pause_ms=350)
    return await asyncio.to_thread(_save_wav if response_format == "wav" else _save_mp3, sound)


async def generate_dialogue_speech(
    turns: list[tuple[int, str]],
    *,
    voices: tuple[str, str] = ("marin", "cedar"),
) -> str:
    """Generate a two-speaker learner-friendly Danish dialogue as one WAV file."""
    if not turns:
        raise ValueError("Dialogue has no turns")

    sound = await _read(
        [(voices[speaker_index % len(voices)], text) for speaker_index, text in turns],
        "Use clear, natural Danish pronunciation at a calm learner-friendly pace. "
        "Do not add speaker names.",
        pause_ms=250,
    )
    return await asyncio.to_thread(_save_wav, sound)
