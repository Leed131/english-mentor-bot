"""Offline request checks using the pinned OpenAI SDK and synthetic responses."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from openai import AsyncOpenAI

import dialogue_generator
import opgave1_generator
import opgave3_generator
import opgave4_generator
import study_evaluator
import vision
from mentor import DANISH_TUTOR_PROMPT, LanguageMentor
from openai_models import DEFAULT_MODEL, complete, text_model, vision_model


class ModelSelectionTests(unittest.TestCase):
    def test_defaults_and_retired_overrides(self):
        for env in (
            {},
            {"OPENAI_MODEL": "  ", "OPENAI_VISION_MODEL": ""},
            {"OPENAI_MODEL": "gpt-4o-mini-2024-07-18", "OPENAI_VISION_MODEL": "gpt-4o"},
            {"OPENAI_MODEL": "gpt-4.1-mini", "OPENAI_VISION_MODEL": "gpt-4.1"},
        ):
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True):
                self.assertEqual(text_model(), DEFAULT_MODEL)
                self.assertEqual(vision_model(), DEFAULT_MODEL)

    def test_text_and_vision_overrides_are_independent(self):
        with patch.dict(os.environ, {"OPENAI_MODEL": "gpt-6.1-terra"}, clear=True):
            self.assertEqual(text_model(), "gpt-6.1-terra")
            self.assertEqual(vision_model(), DEFAULT_MODEL)


class ModelRequestTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.requests = []
        self.reply = "God morgen!"
        settings = patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True)
        settings.start()
        self.addCleanup(settings.stop)
        self.client = AsyncOpenAI(
            api_key="test-key",
            base_url="https://test.invalid/v1",
            max_retries=0,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(self.respond)),
        )
        self.addAsyncCleanup(self.client.close)

    def respond(self, request):
        self.assertEqual(request.url.path, "/v1/chat/completions")
        body = json.loads(request.content)
        self.requests.append(body)
        return httpx.Response(200, json={
            "id": "test",
            "model": body["model"],
            "object": "chat.completion",
            "created": 0,
            "choices": [{
                "index": 0,
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": self.reply},
            }],
        })

    def assert_luna(self, budget=None):
        body = self.requests[-1]
        self.assertEqual(body["model"], DEFAULT_MODEL)
        self.assertEqual(body["reasoning_effort"], "none")
        self.assertNotIn("temperature", body)
        self.assertNotIn("max_tokens", body)
        self.assertEqual(body.get("max_completion_tokens"), budget)
        return body

    async def test_danish_reply_and_writing_assessment(self):
        mentor = LanguageMentor("telegram", DANISH_TUTOR_PROMPT)
        mentor._client = self.client
        self.assertEqual(await mentor.reply("test-user", "God morgen!"), self.reply)
        self.assertIn("Danish", self.assert_luna()["messages"][0]["content"])

        self.reply = '{"feedback_da":"Godt!", "score":85, "grammar_errors":[], "vocabulary_errors":[]}'
        with patch.object(study_evaluator, "AsyncOpenAI", return_value=self.client):
            result = await study_evaluator.evaluate_danish_writing("Jeg læser.", "")
        self.assertEqual(result.score, 85)
        self.assertEqual(self.assert_luna()["response_format"], {"type": "json_object"})

    async def test_du3_json_contracts(self):
        self.reply = '{"items": []}'
        for module, budget in (
            (dialogue_generator, 3400), (opgave1_generator, 6500),
            (opgave3_generator, 7000), (opgave4_generator, 7600),
        ):
            with self.subTest(module=module.__name__), patch.object(
                module, "_get_client", return_value=self.client,
            ):
                self.assertEqual(await module._json_call("Return JSON.", "Practice"), {"items": []})
                body = self.assert_luna(budget)
                self.assertEqual(body["response_format"], {"type": "json_object"})

    async def test_telegram_photo_and_discord_ocr(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(
            vision, "_get_client", return_value=self.client,
        ):
            photo = Path(folder) / "mock.png"
            photo.write_bytes(b"fixture")  # Transport is mocked; no image leaves the test.
            self.assertEqual(await vision.analyze_image_file(str(photo)), self.reply)
            image = self.assert_luna(2200)["messages"][1]["content"][0]
            self.assertTrue(image["image_url"]["url"].startswith("data:image/png;base64,"))
            url = "https://test.invalid/page.png"
            self.assertEqual(await vision.recognize_text_from_image(url), self.reply)
            self.assertEqual(self.assert_luna(1600)["messages"][1]["content"][0]["image_url"]["url"], url)

    async def test_custom_model_preserves_old_parameters(self):
        await complete(self.client, model="custom-model", max_tokens=50, temperature=0,
                       messages=[{"role": "user", "content": "Hej"}])
        body = self.requests[-1]
        self.assertEqual(body["model"], "custom-model")
        self.assertEqual(body["max_tokens"], 50)
        self.assertEqual(body["temperature"], 0)
        self.assertNotIn("reasoning_effort", body)
