"""Model selection and request compatibility for the tutor's Chat Completions."""

import os

DEFAULT_MODEL = "gpt-6-luna"
# Exact text/vision IDs scheduled to shut down together. Do not match by
# prefix: audio, realtime, and fine-tuned IDs have different migration paths.
_RETIRED_2027_01_14 = frozenset({
    "gpt-4o", "gpt-4o-2024-08-06", "gpt-4o-2024-11-20",
    "gpt-4o-mini", "gpt-4o-mini-2024-07-18",
    "gpt-4.1", "gpt-4.1-2025-04-14",
    "gpt-4.1-mini", "gpt-4.1-mini-2025-04-14",
})


def _configured_model(env_name: str) -> str:
    model = os.getenv(env_name, "").strip()
    if not model or model in _RETIRED_2027_01_14:
        return DEFAULT_MODEL
    return model


def text_model() -> str:
    return _configured_model("OPENAI_MODEL")


def vision_model() -> str:
    return _configured_model("OPENAI_VISION_MODEL")


async def complete(client, *, model: str, max_tokens: int | None = None,
                   temperature: float | None = None, **request):
    """Use Luna's request settings without changing custom model overrides."""
    if model == DEFAULT_MODEL or model.startswith(f"{DEFAULT_MODEL}-"):
        request["reasoning_effort"] = "none"
        if max_tokens is not None:
            request["max_completion_tokens"] = max_tokens
    else:
        if max_tokens is not None:
            request["max_tokens"] = max_tokens
        if temperature is not None:
            request["temperature"] = temperature

    return await client.chat.completions.create(model=model, **request)
