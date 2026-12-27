"""One place for the names of the models, and questions the new ones accept."""

import os
import unittest
from pathlib import Path
from unittest.mock import patch

import ai_models

ROOT = Path(ai_models.__file__).parent


class NamesTests(unittest.TestCase):
    def setUp(self):
        ai_models._told.clear()

    def chosen(self, **settings):
        clean = {k: v for k, v in os.environ.items() if not k.startswith("OPENAI_")}
        with patch.dict(os.environ, {**clean, **settings}, clear=True):
            return ai_models.text_model(), ai_models.vision_model()

    def test_the_replacements_openai_names(self):
        self.assertEqual(self.chosen(), ("gpt-6-luna", "gpt-6-luna"))
        self.assertEqual(ai_models.SPEECH, "gpt-realtime-2.1-mini")
        self.assertEqual(ai_models.TRANSCRIPTION, "gpt-transcribe")

    def test_the_server_can_name_another_model(self):
        self.assertEqual(
            self.chosen(OPENAI_MODEL=" gpt-7-nova ", OPENAI_VISION_MODEL="gpt-7-eye"),
            ("gpt-7-nova", "gpt-7-eye"),
        )

    def test_an_old_name_in_the_settings_does_not_stop_the_bot(self):
        for old in ("gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4o-2024-11-20"):
            ai_models._told.clear()
            with self.assertLogs("ai_models", "WARNING") as log:
                self.assertEqual(self.chosen(OPENAI_MODEL=old)[0], "gpt-6-luna")
                self.assertEqual(self.chosen(OPENAI_MODEL=old)[0], "gpt-6-luna")
            self.assertEqual(len(log.output), 1, "said once, not at every message")
            self.assertIn(old, log.output[0])

    def test_no_other_file_names_a_model(self):
        for path in sorted(ROOT.glob("*.py")):
            if path.name != "ai_models.py":
                text = path.read_text(encoding="utf-8")
                self.assertNotRegex(text, r"gpt-4o|gpt-4\.1|whisper-1|\btts-1", path.name)
                self.assertNotRegex(text, r"model\s*=\s*[\"']", path.name)


class QuestionTests(unittest.TestCase):
    def test_gpt_6_is_told_not_to_think_and_takes_the_new_limit(self):
        self.assertEqual(
            ai_models.question("gpt-6-luna", temperature=0, max_tokens=900),
            {"model": "gpt-6-luna", "reasoning_effort": "none", "temperature": 0,
             "max_completion_tokens": 900},
        )

    def test_nothing_is_sent_that_was_not_asked_for(self):
        self.assertEqual(ai_models.question("gpt-6-luna"),
                         {"model": "gpt-6-luna", "reasoning_effort": "none"})

    def test_the_generation_before_does_not_know_the_word(self):
        self.assertEqual(ai_models.question("gpt-4.1-nano", temperature=0.4),
                         {"model": "gpt-4.1-nano", "temperature": 0.4})


if __name__ == "__main__":
    unittest.main()
