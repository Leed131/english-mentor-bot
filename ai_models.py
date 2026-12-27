"""Every OpenAI model the bots ask, in one place.

OpenAI switches models off, so a name that lives in ten files is ten chances to
miss one. The names here are the replacements OpenAI gives
(https://developers.openai.com/api/docs/deprecations, read on 27 December 2026):

    6 January 2027     gpt-4o-mini-tts        gpt-realtime-2.1-mini
    14 January 2027    gpt-4o, gpt-4o-mini    gpt-6-luna
    26 February 2027   whisper-1              gpt-transcribe
"""

import logging
import os
import re
from typing import Any

logger = logging.getLogger(__name__)

TEXT = "gpt-6-luna"
SPEECH = "gpt-realtime-2.1-mini"
TRANSCRIPTION = "gpt-transcribe"

# A name that was typed into the settings of the server a year ago would stop the
# bot on 14 January, whatever the code says.
_SWITCHED_OFF = re.compile(r"gpt-4(o|\.1)(-mini)?(-\d{4}-\d{2}-\d{2})?")
_told: set[str] = set()


def _chosen(setting: str) -> str:
    name = (os.getenv(setting) or "").strip()
    if not _SWITCHED_OFF.fullmatch(name):
        return name or TEXT
    if setting not in _told:
        _told.add(setting)
        logger.warning(
            "%s=%s is switched off by OpenAI on 14 January 2027. Asking %s instead; "
            "remove the setting.", setting, name, TEXT)
    return TEXT


def text_model() -> str:
    return _chosen("OPENAI_MODEL")


def vision_model() -> str:
    return _chosen("OPENAI_VISION_MODEL")


def question(
    model: str,
    *,
    temperature: float | None = None,
    max_tokens: int | None = None,
) -> dict[str, Any]:
    """The model and its settings for one chat question, in the words it accepts.

    GPT-6 thinks before it answers unless it is told not to, takes a temperature
    only when it does not think, and refuses ``max_tokens``. Without thinking the
    whole limit belongs to the answer, as it did with GPT-4o.
    """
    settings: dict[str, Any] = {"model": model}
    if not model.startswith(("gpt-4", "gpt-3")):
        settings["reasoning_effort"] = "none"
    if temperature is not None:
        settings["temperature"] = temperature
    if max_tokens is not None:
        settings["max_completion_tokens"] = max_tokens
    return settings
