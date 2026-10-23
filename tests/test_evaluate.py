"""Checks for evaluate.py. Whisper, the embedding model and F5-TTS are replaced by stand-ins."""
import csv
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import evaluate as ev  # noqa: E402
from test_matching import FakeEncoder  # noqa: E402


class ScoringTests(unittest.TestCase):
    def test_word_error_rate(self):
        self.assertEqual(ev.word_error_rate("What is Sky?", "what is sky"), 0)
        self.assertAlmostEqual(ev.word_error_rate("Who built you", "who build you"), 1 / 3)
        self.assertAlmostEqual(ev.word_error_rate("Who built you", "who you"), 1 / 3)
        self.assertAlmostEqual(ev.word_error_rate("Who built you", "who really built you"), 1 / 3)
        self.assertEqual(ev.word_error_rate("¿Quién te creó?", "Quién te creó"), 0)
        self.assertEqual(ev.word_error_rate("", ""), 0)

    def test_best_threshold(self):
        pairs = [("sky", 0.9, "sky"), ("voice", 0.7, "voice"), ("sky", 0.3, "none"), ("voice", 0.2, "none")]
        threshold, accuracy = ev.best_threshold(pairs)
        self.assertEqual(accuracy, 1.0)
        self.assertTrue(0.3 < threshold <= 0.7)

    def test_questions_file(self):
        rows = ev.load_questions()
        self.assertEqual(len(rows), 31)
        self.assertEqual({r["language"] for r in rows}, {"en", "es", "ht"})
        topics = {"sky", "languages", "listening", "voice", "location", "builders", "none"}
        self.assertTrue({r["topic"] for r in rows} <= topics)
        self.assertEqual(len({r["id"] for r in rows}), 31)
        self.assertEqual(len(ev.load_questions(languages=["es"])), 8)


class NoiseTests(unittest.TestCase):
    def test_snr_is_what_was_asked(self):
        rng = np.random.default_rng(0)
        speech = (0.3 * np.sin(np.linspace(0, 2000, 32000))).astype(np.float32)
        for snr in (20, 10, 5, 0):
            noise = ev.make_noise("white", len(speech), rng)
            mixed = ev.add_noise(speech, noise, snr)
            self.assertAlmostEqual(ev.measured_snr(speech, mixed), snr, delta=0.2)

    def test_babble_uses_other_voices(self):
        rng = np.random.default_rng(1)
        others = [np.sin(np.linspace(0, 50, 100)).astype(np.float32), np.cos(np.linspace(0, 90, 300)).astype(np.float32)]
        babble = ev.make_noise("babble", 250, rng, others)
        self.assertEqual(len(babble), 250)
        self.assertGreater(np.abs(babble).sum(), 0)

    def test_noise_file_is_looped(self):
        rng = np.random.default_rng(2)
        self.assertEqual(len(ev.make_noise("file", 1000, rng, noise_audio=np.ones(64, dtype=np.float32))), 1000)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.rows = ev.load_questions(languages=["en", "es"])[:4] + [r for r in ev.load_questions() if r["id"] == "es06"]
        # One synthetic "recording" per question, each a different length so the fake Whisper can tell them apart.
        self.by_length = {}
        for n, row in enumerate(self.rows):
            length = 16000 + 1000 * n
            ev.write_wav(self.root / "recordings" / "mariela" / f"{row['id']}.wav",
                         0.2 * np.sin(np.linspace(0, 900 + n, length)))
            self.by_length[length] = row

    def tearDown(self):
        self.tmp.cleanup()

    def fake_whisper(self, clip):
        row = self.by_length[len(clip)]
        if row["id"] == "es06":       # the real Whisper mistranslated this one
            return row["text"], "es", "Who do you think?"
        return row["text"], row["language"], row["english"]

    def test_full_run(self):
        recordings = ev.find_recordings(self.rows, self.root / "recordings")
        self.assertEqual(len(recordings), 5)
        self.assertEqual(recordings[0]["speaker"], "mariela")
        matchers, notes = ev.build_matchers(["tfidf", "embedding"], encoder=FakeEncoder())
        self.assertEqual(notes, [])
        results = ev.evaluate_audio(recordings, self.fake_whisper, matchers, ["clean", 10, 0],
                                    noise_kind="babble", save_dir=self.root / "out")
        self.assertEqual(len(results), 15)
        self.assertEqual(len(list((self.root / "out" / "noisy").glob("*.wav"))), 10)
        es06 = next(r for r in results if r["id"] == "es06" and r["noise"] == "clean")
        self.assertEqual(es06["wer"], 0)
        self.assertEqual(es06["matches"]["tfidf"]["decision"], "none")          # bad translation, exact words fail
        self.assertEqual(es06["matches"]["embedding"]["decision"], "builders")  # the Spanish original rescues it

        summary = ev.summarize(results, matchers, ["a note"], mode="run", whisper_info="Whisper base on the CPU.")
        for heading in ("## Speech to text (Whisper)", "## Finding the right answer", "### Threshold check",
                        "## Time per step", "Embeddings (meaning)", "| 10 dB |"):
            self.assertIn(heading, summary)
        ev.write_csv(self.root / "results.csv", results, matchers)
        with open(self.root / "results.csv", encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 15)
        self.assertIn("embedding_right", rows[0])

    def test_text_mode_compares_matchers(self):
        matchers, _ = ev.build_matchers(["tfidf", "embedding"], encoder=FakeEncoder())
        results = ev.evaluate_text(ev.load_questions(), matchers)
        summary = ev.summarize(results, matchers, mode="text")
        self.assertIn("Written mode assumes perfect hearing", summary)
        self.assertNotIn("## Speech to text", summary)
        en11 = next(r for r in results if r["id"] == "en11")
        self.assertEqual(en11["matches"]["tfidf"]["decision"], "none")
        self.assertEqual(en11["matches"]["embedding"]["decision"], "builders")

    def test_main_text_mode_writes_files(self):
        with patch.object(ev, "RESULTS", self.root / "results"):
            ev.main(["text", "--matchers", "tfidf"])
        folders = list((self.root / "results").iterdir())
        self.assertEqual(len(folders), 1)
        self.assertTrue((folders[0] / "summary.md").is_file())
        self.assertTrue((folders[0] / "results.csv").is_file())

    def test_missing_embedding_model_is_a_note(self):
        with patch("sky_voice_demo.EmbeddingMatcher.load", side_effect=ImportError("No module named x")):
            matchers, notes = ev.build_matchers(["tfidf", "embedding"])
        self.assertEqual(list(matchers), ["tfidf"])
        self.assertIn("Embeddings skipped", notes[0])


class VoiceTimingTests(unittest.TestCase):
    def test_first_sentence_is_timed_separately(self):
        calls = []

        def fake_post(url, json, timeout):
            calls.append(json["text"])
            return MagicMock(status_code=200)

        with patch.object(ev.requests, "post", side_effect=fake_post):
            rows = ev.time_tts([("sky", "I am Sky, the college's virtual concierge. I answer questions about Miami Dade College."),
                                ("voice", "One sentence answer that is long enough to stand alone.")])
        self.assertEqual(calls[0], "Hello, this is a warm-up.")
        self.assertEqual(rows[0]["sentences"], 2)
        self.assertEqual(calls[2], "I am Sky, the college's virtual concierge.")
        self.assertEqual(rows[1]["sentences"], 1)
        self.assertEqual(len(calls), 4)        # warm-up, sky whole, sky first, voice whole


if __name__ == "__main__":
    unittest.main()
