"""The voice, against a small server that speaks the Realtime protocol.

The real library opens a real connection, only not to OpenAI.
"""

import asyncio
import base64
import json
import os
import subprocess
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlparse

from openai import AsyncOpenAI
from websockets.asyncio.server import serve

import speech

SECOND = speech.SAMPLES_PER_SECOND * speech.BYTES_PER_SAMPLE


class Voice:
    """Reads what it gets. ``says`` lets a test make it say something else."""

    def __init__(self):
        self.asked = []
        self.open = self.most_open = 0
        self.says = lambda text, attempt: text
        self.status = "completed"
        self.error = None
        self.attempts = {}

    async def talk(self, connection):
        self.open += 1
        self.most_open = max(self.most_open, self.open)
        asked = {
            "model": parse_qs(urlparse(connection.request.path).query)["model"][0],
            "key": connection.request.headers["Authorization"],
        }
        try:
            async for message in connection:
                event = json.loads(message)
                if event["type"] == "session.update":
                    asked["session"] = event["session"]
                elif event["type"] == "conversation.item.create":
                    asked["text"] = event["item"]["content"][0]["text"]
                elif event["type"] == "response.create":
                    self.asked.append(asked)
                    await asyncio.sleep(0.02)
                    await self.answer(connection, asked["text"])
        finally:
            self.open -= 1

    async def answer(self, connection, text):
        if self.error:
            await connection.send(json.dumps({"type": "error", "event_id": "e", "error": {
                "type": "invalid_request_error", "code": self.error, "message": "secret text"}}))
            return
        attempt = self.attempts[text] = self.attempts.get(text, 0) + 1
        # the loudness is the length of the text, so a test can tell the pieces apart
        sound = bytes([len(text) % 100, 0]) * speech.SAMPLES_PER_SECOND
        for part in (sound[:SECOND // 3 + 1], sound[SECOND // 3 + 1:]):
            await connection.send(json.dumps({
                "type": "response.output_audio.delta", "event_id": "e", "item_id": "i",
                "response_id": "r", "output_index": 0, "content_index": 0,
                "delta": base64.b64encode(part).decode()}))
        await connection.send(json.dumps({
            "type": "response.output_audio_transcript.done", "event_id": "e", "item_id": "i",
            "response_id": "r", "output_index": 0, "content_index": 0,
            "transcript": self.says(text, attempt)}))
        await connection.send(json.dumps({
            "type": "response.done", "event_id": "e",
            "response": {"id": "r", "status": self.status}}))


class SpeechTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.voice = Voice()
        self.server = await serve(self.voice.talk, "127.0.0.1", 0)
        port = self.server.sockets[0].getsockname()[1]
        client = AsyncOpenAI(api_key="test-key", base_url=f"http://127.0.0.1:{port}/v1")
        for name in ("NO_PROXY", "no_proxy"):
            patcher = patch.dict(os.environ, {name: "127.0.0.1"})
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(speech, "_client", client)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.files = []

    async def asyncTearDown(self):
        self.server.close()
        await self.server.wait_closed()
        for path in self.files:
            if os.path.exists(path):
                os.remove(path)

    async def spoken(self, text, **how):
        path = await speech.generate_speech(text, response_format="wav", **how)
        self.files.append(path)
        with wave.open(path) as reader:
            self.assertEqual((reader.getnchannels(), reader.getsampwidth(), reader.getframerate()),
                             (1, 2, 24_000))
            return reader.readframes(reader.getnframes())

    async def test_the_text_goes_to_the_live_voice_and_comes_back_as_sound(self):
        sound = await self.spoken("Hej, hvordan går det?", voice="marin", instructions="Calmly.")
        self.assertEqual(len(sound), SECOND)
        asked = self.voice.asked[0]
        self.assertEqual(asked["model"], "gpt-realtime-2.1-mini")
        self.assertEqual(asked["key"], "Bearer test-key")
        self.assertEqual(asked["text"], "Hej, hvordan går det?")
        session = asked["session"]
        self.assertEqual((session["type"], session["output_modalities"]), ("realtime", ["audio"]))
        self.assertEqual(session["audio"]["output"], {
            "voice": "marin", "format": {"type": "audio/pcm", "rate": 24_000}})
        self.assertIn("word for word", session["instructions"])
        self.assertTrue(session["instructions"].endswith("Calmly."))

    async def test_a_voice_that_answers_the_text_is_asked_again(self):
        self.voice.says = lambda text, attempt: (
            "Hej! Det går godt, tak. Hvad med dig?" if attempt == 1 else text)
        with self.assertLogs("speech", "WARNING") as log:
            await self.spoken("Hej, hvordan går det?")
        self.assertEqual(len(self.voice.asked), 2)
        self.assertNotIn("hvordan", "".join(log.output), "what was read stays out of the log")

    async def test_a_voice_that_never_reads_what_is_written_gives_no_sound(self):
        self.voice.says = lambda text, attempt: "Jeg kan desværre ikke hjælpe med det."
        with self.assertLogs("speech", "WARNING"), self.assertRaisesRegex(RuntimeError, "as it is written"):
            await self.spoken("Bussen kører klokken otte fra stationen.")
        self.assertEqual(len(self.voice.asked), speech.TRIES)

    async def test_a_long_text_is_read_in_pieces_and_put_together_in_order(self):
        paragraphs = [f"Afsnit {'æ' * n} handler om noget. " * 12 for n in range(3, 11)]
        sound = await self.spoken("\n\n".join(paragraphs))
        texts = [asked["text"] for asked in self.voice.asked]
        self.assertGreater(len(texts), 4)
        self.assertTrue(all(len(text) <= speech.PIECE_CHARS for text in texts))
        self.assertLessEqual(self.voice.most_open, speech.AT_THE_SAME_TIME)
        pieces = speech._pieces("\n\n".join(paragraphs))
        self.assertEqual(sorted(texts), sorted(pieces))
        self.assertEqual(" ".join(pieces).split(), "\n\n".join(paragraphs).split())
        pause = SECOND * 350 // 1000
        self.assertEqual(len(sound), len(pieces) * SECOND + (len(pieces) - 1) * pause)
        self.assertEqual([sound[i * (SECOND + pause)] for i in range(len(pieces))],
                         [len(piece) % 100 for piece in pieces])

    async def test_a_dialogue_has_two_voices_in_turn(self):
        path = await speech.generate_dialogue_speech([(0, "Hej Mia."), (1, "Hej Bo!"), (0, "Kl. 8?")])
        self.files.append(path)
        voices = {asked["text"]: asked["session"]["audio"]["output"]["voice"] for asked in self.voice.asked}
        self.assertEqual(voices, {"Hej Mia.": "marin", "Hej Bo!": "cedar", "Kl. 8?": "marin"})
        with wave.open(path) as reader:
            self.assertEqual(reader.getnframes(), 3 * 24_000 + 2 * 6_000)

    async def test_a_refusal_and_a_break_are_errors_without_the_text(self):
        self.voice.error = "invalid_value"
        with self.assertRaisesRegex(RuntimeError, "^The voice refused: invalid_value$"):
            await self.spoken("Hej.")
        self.voice.error, self.voice.status = None, "incomplete"
        with self.assertRaisesRegex(RuntimeError, "^The voice stopped: incomplete$"):
            await self.spoken("Hej.")

    async def test_nothing_to_read_is_said_before_anybody_is_asked(self):
        for empty in ("", "  \n ", "— … !"):
            with self.assertRaises(ValueError):
                await self.spoken(empty)
        self.assertEqual(self.voice.asked, [])

    async def test_the_chat_gets_an_mp3_and_a_wav_when_ffmpeg_is_missing(self):
        def ffmpeg(command, *, input, check, timeout):
            self.assertEqual((command[0], len(input), check), ("ffmpeg", SECOND, True))
            with open(command[-1], "wb") as output:
                output.write(b"ID3")

        with patch.object(speech.subprocess, "run", ffmpeg):
            path = await speech.generate_speech("Hej med dig.")
        self.files.append(path)
        self.assertTrue(path.endswith(".mp3"))
        for trouble in (FileNotFoundError("ffmpeg"), subprocess.CalledProcessError(1, "ffmpeg")):
            with patch.object(speech.subprocess, "run", side_effect=trouble), self.assertLogs("speech", "ERROR"):
                path = await speech.generate_speech("Hej med dig.")
            self.files.append(path)
            with wave.open(path) as reader:
                self.assertEqual(reader.getnframes(), 24_000)


class ReadAsWrittenTests(unittest.TestCase):
    def test_numbers_and_shortened_words_are_forgiven(self):
        for written, spoken in (
            ("Mødet er kl. 12 i dag.", "Mødet er klokken tolv i dag."),
            ("42", "toogfyrre"),
            ("**Godt!** Prøv igen 🙂", "Godt! Prøv igen."),
            ("HUSK MØDET I DAG", "Husk mødet i dag"),
            ("Kl. 8. " + "Jeg har en hund og en kat. " * 40,
             "Klokken otte. " + "Jeg har en hund og en kat. " * 40),
            ("Jeg har boet her siden 2019, og jeg er glad for byen.",
             "Jeg har boet her siden totusindenitten, og jeg er glad for byen."),
        ):
            self.assertTrue(speech._read_as_written(written, spoken), written)

    def test_an_answer_a_remark_and_a_lost_sentence_are_not(self):
        text = "Hun skal med bussen i morgen. Den kører klokken otte fra stationen. Hun tager madpakke med."
        for written, spoken in (
            ("God morgen!", "Godmorgen! Hvordan kan jeg hjælpe dig?"),
            ("God morgen!", "God morgen! Hvad kan jeg hjælpe dig med i dag?"),
            (text, text.split(". ")[0] + "."),
            (text, text + " Skal jeg læse det igen, eller vil du høre noget andet i dag?"),
            (text, "She takes the bus tomorrow. It leaves at eight from the station."),
            (text, ""),
        ):
            self.assertFalse(speech._read_as_written(written, spoken), spoken)


class DiscordTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_file_is_named_by_what_it_is(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}):
            import discord_bot

        channel = SimpleNamespace(send=AsyncMock())
        message = SimpleNamespace(
            author=SimpleNamespace(id=7, bot=True), content="", channel=channel,
            attachments=[SimpleNamespace(filename="Question.OGG", url="https://example.com/q.ogg")])
        path = speech._save_wav(bytes(8))
        self.addCleanup(os.remove, path)
        with (
            patch.object(discord_bot, "transcribe_audio", AsyncMock(return_value="Hi")),
            patch.object(discord_bot, "chat_with_bot", AsyncMock(return_value="Hello")),
            patch.object(discord_bot, "generate_speech", AsyncMock(return_value=path)),
            patch.object(discord_bot, "log_interaction"),
        ):
            await discord_bot.on_message(message)
        files = [call.kwargs["file"] for call in channel.send.await_args_list if call.kwargs]
        self.addCleanup(files[0].close)
        self.assertEqual([file.filename for file in files], ["response.wav"])


class ListeningTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_new_model_gets_a_list_of_languages(self):
        create = AsyncMock(return_value=SimpleNamespace(text=" Hej med dig. "))
        client = SimpleNamespace(audio=SimpleNamespace(transcriptions=SimpleNamespace(create=create)))
        with patch.object(speech, "_client", client):
            self.assertEqual(await speech.transcribe_audio_file(__file__, language="da"), "Hej med dig.")
            await speech.transcribe_audio_file(__file__)
        first, second = (call.kwargs for call in create.await_args_list)
        self.assertEqual((first["model"], first["languages"]), ("gpt-transcribe", ["da"]))
        self.assertNotIn("language", first)
        self.assertNotIn("languages", second)


if __name__ == "__main__":
    unittest.main()
