"""Checks for the two matchers, sentence splitting and saved-answer joining.

The real embedding model (about 470 MB) is not downloaded here. A tiny stand-in
encoder maps synonyms to the same "concept", which is enough to test the matcher's
mechanics: unit vectors, cosine similarity, its own threshold, and using the
original (untranslated) question as a second chance.
"""
import io
import os
import re
import sys
import unittest
import wave

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import app  # noqa: E402
import sky_voice_demo as sky  # noqa: E402

FAQ = os.path.join(HERE, "faq.json")

CONCEPTS = {
    "built": "make", "made": "make", "developed": "make", "created": "make", "creó": "make", "build": "make",
    "who": "who", "quién": "who", "kiyès": "who",
    "sky": "sky", "concierge": "sky",
    "language": "lang", "languages": "lang", "idiomas": "lang", "lang": "lang", "spanish": "lang", "creole": "lang",
    "speak": "speak", "hablas": "speak", "pale": "speak", "talk": "speak",
    "find": "where", "located": "where", "campus": "where", "where": "where", "dónde": "where",
    "tuition": "money", "cost": "money", "matrícula": "money",
}


class FakeEncoder:
    """Bag of concepts: questions that share a concept point the same way."""
    vocab = sorted(set(CONCEPTS.values()) | {"other"})

    def encode(self, texts, normalize_embeddings=True):
        rows = []
        for text in texts:
            v = np.zeros(len(self.vocab), dtype=np.float32)
            for word in re.findall(r"[\wáéíóúñèò]+", text.lower()):
                v[self.vocab.index(CONCEPTS.get(word, "other"))] += 1 if word in CONCEPTS else 0.15
            rows.append(v)
        return np.array(rows)


def embedding_matcher(threshold=0.6):
    return sky.EmbeddingMatcher(FAQ, threshold=threshold, encoder=FakeEncoder())


def wav_bytes(samples, rate=24000):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(np.asarray(samples, dtype=np.int16).tobytes())
    return out.getvalue()


class MatcherTests(unittest.TestCase):
    def test_faq_entries_have_topics(self):
        faq, _, _ = sky.load_faq(FAQ)
        self.assertEqual([e["topic"] for e in faq], ["sky", "languages", "listening", "voice", "location", "builders"])

    def test_embedding_finds_synonym_that_tfidf_misses(self):
        tfidf = sky.make_matcher("tfidf", FAQ)
        _, _, tfidf_score = tfidf.best_match("Who developed you?")
        self.assertLess(tfidf_score, tfidf.threshold)
        entry, _, score = embedding_matcher().best_match("Who developed you?")
        self.assertEqual(entry["topic"], "builders")
        self.assertGreaterEqual(score, 0.6)

    def test_embedding_uses_original_when_translation_is_wrong(self):
        matcher = embedding_matcher()
        bad_entry, _, bad_score = matcher.best_match("Who do you think?")
        entry, _, score = matcher.best_match("Who do you think?", original="¿Quién te creó?")
        self.assertEqual(entry["topic"], "builders")
        self.assertGreater(score, bad_score)

    def test_embedding_scores_are_cosines(self):
        _, _, score = embedding_matcher().best_match("Who built you?")
        self.assertAlmostEqual(score, 1.0, places=5)
        _, _, low = embedding_matcher().best_match("How much is tuition?")
        self.assertLess(low, 0.6)

    def test_threshold_per_matcher(self):
        entry, _, score = embedding_matcher(threshold=1.01).best_match("Who developed you?")
        self.assertEqual(sky.choose_answer(entry, score, "en", 1.01), sky.FALLBACK_EN)
        self.assertEqual(sky.choose_answer(entry, score, "en", 0.5), entry["answer_en"])

    def test_unknown_matcher(self):
        with self.assertRaises(ValueError):
            sky.make_matcher("bert", FAQ)

    def test_split_sentences(self):
        self.assertEqual(sky.split_sentences("One short. Two."), ["One short. Two."])
        parts = sky.split_sentences("I am Sky, Miami Dade College's virtual concierge. "
                                    "I can understand questions about the college. Ask me.")
        self.assertEqual(parts, ["I am Sky, Miami Dade College's virtual concierge.",
                                 "I can understand questions about the college. Ask me."])
        self.assertEqual(sky.split_sentences("No punctuation at all"), ["No punctuation at all"])


class AppComparisonTests(unittest.TestCase):
    def setUp(self):
        self.client = app.app.test_client()
        self.saved = (app.matchers["embedding"], app.PRIMARY, dict(app.embedding_status))
        app.matchers["embedding"] = embedding_matcher().load()
        app.embedding_status.update(state="ready", error=None)

    def tearDown(self):
        app.matchers["embedding"], app.PRIMARY, status = self.saved
        app.embedding_status.clear(); app.embedding_status.update(status)

    def ask(self, text):
        return self.client.post("/demo/answer", json={"text": text}).json

    def test_comparison_is_reported(self):
        data = self.ask("Who developed you?")
        self.assertEqual(data["matcher"], "tfidf")
        self.assertTrue(data["fallback"])
        comparison = data["comparison"]
        self.assertEqual(comparison["matcher"], "embedding")
        self.assertEqual(comparison["topic"], "builders")
        self.assertFalse(comparison["fallback"])
        self.assertFalse(comparison["agrees"])

    def test_methods_agree_on_easy_question(self):
        data = self.ask("Who built you?")
        self.assertEqual(data["topic"], "builders")
        self.assertTrue(data["comparison"]["agrees"])

    def test_embedding_as_primary(self):
        app.PRIMARY = "embedding"
        data = self.ask("Who developed you?")
        self.assertEqual(data["matcher"], "embedding")
        self.assertFalse(data["fallback"])
        self.assertIn("students", data["answer"])
        self.assertEqual(data["comparison"]["matcher"], "tfidf")

    def test_falls_back_to_tfidf_when_model_unavailable(self):
        app.PRIMARY = "embedding"
        app.embedding_status.update(state="unavailable")
        app.matchers["embedding"] = sky.EmbeddingMatcher(FAQ, encoder=None)
        data = self.ask("Who built you?")
        self.assertEqual(data["matcher"], "tfidf")
        self.assertEqual(data["comparison"]["status"], "unavailable")

    def test_comparison_waits_for_model(self):
        app.matchers["embedding"] = sky.EmbeddingMatcher(FAQ, encoder=FakeEncoder())   # not loaded yet
        app.embedding_status.update(state="loading")
        data = self.ask("Who built you?")
        self.assertEqual(data["comparison"]["status"], "loading")


class SavedAnswerTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.client = app.app.test_client()
        self.folder = tempfile.TemporaryDirectory()
        self.old_dir = app.SAVED_DIR
        app.SAVED_DIR = app.Path(self.folder.name)

    def tearDown(self):
        app.SAVED_DIR = self.old_dir
        self.folder.cleanup()

    def test_parts_are_joined_and_found(self):
        text = "First sentence of the answer. Second sentence of the answer."
        self.assertFalse(self.client.post("/demo/is_saved", json={"username": "default", "text": text}).json["saved"])
        form = {"username": "default", "text": text,
                "file": [(io.BytesIO(wav_bytes([1] * 100)), "p1.wav"), (io.BytesIO(wav_bytes([2] * 50)), "p2.wav")]}
        response = self.client.post("/demo/save_answer", data=form, content_type="multipart/form-data")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.client.post("/demo/is_saved", json={"username": "default", "text": text}).json["saved"])
        with wave.open(str(app.saved_path("default", text))) as w:
            self.assertEqual(w.getnframes(), 150)

    def test_mismatched_parts_rejected(self):
        form = {"username": "default", "text": "x",
                "file": [(io.BytesIO(wav_bytes([1] * 10)), "a.wav"), (io.BytesIO(wav_bytes([1] * 10, rate=16000)), "b.wav")]}
        response = self.client.post("/demo/save_answer", data=form, content_type="multipart/form-data")
        self.assertEqual(response.status_code, 400)

    def test_is_saved_validation(self):
        self.assertEqual(self.client.post("/demo/is_saved", json=[]).status_code, 400)


if __name__ == "__main__":
    unittest.main()
