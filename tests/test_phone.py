"""Checks for the phone app (phone_app.py, website_answers.py, translator.py helpers).

No models are loaded: a tiny fake encoder stands in for all-MiniLM-L6-v2, a small
FAISS index is built in a temporary folder, and Ollama, Whisper, NLLB and the voices
are replaced with fakes.
"""
import io
import os
import pickle
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import app  # noqa: E402
import phone_app  # noqa: E402
import translator as tr  # noqa: E402
import website_answers as wa  # noqa: E402

WORDS = ["tuition", "parking", "permit", "kendall", "campus", "apply", "admissions", "library", "hours"]


class FakeEncoder:
    """Bag of known words, unit length; unknown text points to an 'other' direction."""

    def encode(self, texts, normalize_embeddings=True):
        rows = []
        for text in texts:
            v = np.zeros(len(WORDS) + 1, dtype=np.float32)
            for word in text.lower().replace("?", " ").split():
                if word in WORDS:
                    v[WORDS.index(word)] += 1
            v[-1] = 0.3
            rows.append(v / np.linalg.norm(v))
        return np.array(rows)


CHUNKS = [
    {"url": "https://www.mdc.edu/parking", "type": "html", "chunk_id": 0,
     "text": "Parking Services Skip to site navigation. Students need a parking permit for every campus."},
    {"url": "https://www.mdc.edu/parking", "type": "html", "chunk_id": 1, "text": "Buy the parking permit online."},
    {"url": "https://www.mdc.edu/kendall", "type": "html", "chunk_id": 0,
     "text": "Kendall Campus Skip to site navigation. The Kendall campus is at 11011 SW 104 St."},
    {"url": "https://www.mdc.edu/docs/tuition-fees.pdf", "type": "pdf", "chunk_id": 0, "text": "Tuition and fees per credit hour."},
]


def build_index(folder):
    import faiss
    vectors = FakeEncoder().encode([c["text"] for c in CHUNKS])
    index = faiss.IndexFlatIP(vectors.shape[1])
    index.add(vectors)
    faiss.write_index(index, str(Path(folder) / "website.index"))
    with open(Path(folder) / "chunks.pkl", "wb") as f:
        pickle.dump(CHUNKS, f)


def ollama_reply(text):
    reply = MagicMock()
    reply.json.return_value = {"message": {"content": text}}
    reply.raise_for_status.return_value = None
    return reply


class WebsiteAnswersTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        build_index(self.folder.name)
        self.web = wa.WebsiteAnswers(self.folder.name, encoder=FakeEncoder(), min_score=0.5).load()

    def tearDown(self):
        self.folder.cleanup()

    def test_loads_and_names_pages(self):
        self.assertEqual(self.web.state, "ready")
        status = self.web.status()
        self.assertEqual(status["chunks"], 4)
        self.assertEqual(status["pages"], 3)
        self.assertEqual(self.web.titles["https://www.mdc.edu/parking"], "Parking Services")
        self.assertEqual(self.web.titles["https://www.mdc.edu/docs/tuition-fees.pdf"], "tuition fees")

    def test_answer_with_sources(self):
        with patch.object(wa.requests, "post", return_value=ollama_reply(
                "**You need a parking permit.** See https://www.mdc.edu/parking for details.")) as post:
            result = self.web.answer("How do I get a parking permit?")
        self.assertTrue(result["found"])
        self.assertEqual(result["answer"], "You need a parking permit. See for details.")
        self.assertEqual(result["sources"][0]["url"], "https://www.mdc.edu/parking")
        self.assertEqual(len({s["url"] for s in result["sources"]}), len(result["sources"]))   # one per page
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["model"], "qwen2.5:3b")
        self.assertIn("ONLY using the supplied website content", payload["messages"][0]["content"])
        self.assertIn("URL: https://www.mdc.edu/parking", payload["messages"][1]["content"])

    def test_low_score_says_dont_know_without_ollama(self):
        with patch.object(wa.requests, "post") as post:
            result = self.web.answer("What is the weather on Mars?")
        post.assert_not_called()
        self.assertFalse(result["found"])
        self.assertEqual(result["answer"], wa.DONT_KNOW)
        self.assertLess(result["top_score"], 0.5)

    def test_model_says_not_found(self):
        with patch.object(wa.requests, "post", return_value=ollama_reply(wa.NOT_FOUND)):
            result = self.web.answer("parking permit price for kendall campus?")
        self.assertFalse(result["found"])
        self.assertEqual(result["answer"], wa.DONT_KNOW)

    def test_ollama_offline(self):
        with patch.object(wa.requests, "post", side_effect=wa.requests.ConnectionError("refused")):
            result = self.web.answer("parking permit")
        self.assertFalse(result["found"])
        self.assertEqual(result["answer"], wa.NO_LLM)
        self.assertTrue(result["sources"])

    def test_missing_index(self):
        web = wa.WebsiteAnswers(Path(self.folder.name) / "nope", encoder=FakeEncoder()).load()
        self.assertEqual(web.state, "missing")
        self.assertFalse(web.answer("parking")["found"])


class PhoneEndpointTests(unittest.TestCase):
    def setUp(self):
        self.client = app.app.test_client()
        self.folder = tempfile.TemporaryDirectory()
        build_index(self.folder.name)
        self.web = wa.WebsiteAnswers(self.folder.name, encoder=FakeEncoder(), min_score=0.5).load()
        patcher = patch.object(phone_app, "website", self.web)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.folder.cleanup()

    def test_app_files(self):
        for path in ["/app", "/sw.js", "/manifest.webmanifest", "/phone/icons/icon-192.png"]:
            with self.client.get(path) as response:
                self.assertEqual(response.status_code, 200, path)
        manifest = self.client.get("/manifest.webmanifest").json
        self.assertEqual(manifest["start_url"], "/app")
        self.assertEqual(manifest["display"], "standalone")
        with self.client.get("/sw.js") as sw:
            self.assertEqual(sw.headers["Service-Worker-Allowed"], "/")

    def test_faq_question_stays_in_faq(self):
        with patch.object(wa.requests, "post") as post:
            data = self.client.post("/phone/ask", json={"text": "What is Sky?"}).json
        post.assert_not_called()
        self.assertEqual(data["source"], "faq")
        self.assertIn("I am Sky", data["answer"])

    def test_other_questions_go_to_the_website(self):
        with patch.object(wa.requests, "post", return_value=ollama_reply("Buy a parking permit online.")):
            data = self.client.post("/phone/ask", json={"text": "How do I get a parking permit?"}).json
        self.assertEqual(data["source"], "website")
        self.assertEqual(data["answer"], "Buy a parking permit online.")
        self.assertEqual(data["sources"][0]["title"], "Parking Services")

    def test_unknown_question(self):
        data = self.client.post("/phone/ask", json={"text": "Who won the World Cup?"}).json
        self.assertEqual(data["source"], "none")
        self.assertEqual(data["answer"], wa.DONT_KNOW)
        self.assertEqual(data["sources"], [])

    def spoken(self, heard, reply=None, ollama="Online."):
        fake = MagicMock()
        fake.translate.side_effect = lambda text, lang: f"[{lang}] {text}"
        form = {"file": (io.BytesIO(b"audio"), "speech.m4a")}
        if reply:
            form["reply"] = reply
        with patch.object(app, "speech_to_text", return_value=heard), patch.object(app, "whisper_model", MagicMock()), \
             patch.dict(sys.modules, {"whisper": MagicMock()}), patch.object(phone_app, "translator", fake), \
             patch.object(wa.requests, "post", return_value=ollama_reply(ollama)):
            return self.client.post("/phone/ask", content_type="multipart/form-data", data=form).json, fake

    def test_spoken_question_answered_in_english_from_website(self):
        # Website answers are generated fresh by Ollama from the crawled pages and are not
        # translated yet, even when the question came in Spanish.
        heard = ("¿Dónde compro el permiso de parking?", "es", "Where do I buy the parking permit?")
        data, fake = self.spoken(heard)
        self.assertEqual(data["spoken_language_name"], "Spanish")
        self.assertEqual(data["english"], heard[2])
        self.assertEqual(data["source"], "website")
        self.assertIsNotNone(data["transcribe_seconds"])
        self.assertEqual(data["answer_language"], "en")
        self.assertEqual(data["answer"], "Online.")
        fake.translate.assert_not_called()

    def test_spanish_faq_uses_written_spanish(self):
        data, fake = self.spoken(("¿Qué es Sky?", "es", "What is Sky?"))
        fake.translate.assert_not_called()
        self.assertTrue(data["answer"].startswith("Soy Sky"))
        self.assertEqual(data["translated_by"], "FAQ (written in Spanish)")

    def test_creole_faq_uses_nllb(self):
        data, fake = self.spoken(("Kisa Sky ye?", "ht", "What is Sky?"))
        self.assertEqual(data["source"], "faq")
        self.assertEqual(data["answer_language_name"], "Haitian Creole")
        self.assertTrue(data["answer"].startswith("[ht] I am Sky"))

    def test_other_languages_and_english_choice_stay_english(self):
        data, fake = self.spoken(("Qu'est-ce que Sky?", "fr", "What is Sky?"))
        self.assertEqual(data["answer_language"], "en")
        data, fake = self.spoken(("¿Qué es Sky?", "es", "What is Sky?"), reply="en")
        self.assertEqual(data["answer_language"], "en")
        fake.translate.assert_not_called()

    def test_typed_question_in_chosen_language(self):
        fake = MagicMock()
        fake.translate.return_value = "Sky se yon konsyèj."
        with patch.object(phone_app, "translator", fake):
            typed = self.client.post("/phone/ask", json={"text": "What is Sky?"}).json
            chosen = self.client.post("/phone/ask", json={"text": "What is Sky?", "reply": "ht"}).json
        self.assertEqual(typed["answer_language"], "en")
        self.assertEqual(chosen["answer"], "Sky se yon konsyèj.")
        self.assertEqual(self.client.post("/phone/ask", json={"text": "Hi", "reply": "fr"}).status_code, 400)

    def test_reply_auto_is_not_an_override(self):
        # The Settings page's default radio sends reply="auto", meaning "whatever
        # language was heard" — not a literal language code, so it must not 400.
        heard = ("¿Qué es Sky?", "es", "What is Sky?")
        data, fake = self.spoken(heard, reply="auto")
        self.assertEqual(data["answer_language"], "es")
        fake.translate.assert_not_called()
        typed = self.client.post("/phone/ask", json={"text": "What is Sky?", "reply": "auto"})
        self.assertEqual(typed.status_code, 200)
        self.assertEqual(typed.json["answer_language"], "en")

    def test_translation_failure_still_answers_in_english(self):
        fake = MagicMock()
        fake.translate.side_effect = RuntimeError("CUDA out of memory")
        with patch.object(phone_app, "translator", fake):
            data = self.client.post("/phone/ask", json={"text": "What is Sky?", "reply": "ht"}).json
        self.assertEqual(data["answer_language"], "en")
        self.assertIn("I am Sky", data["answer"])
        self.assertIn("out of memory", data["translation_error"])

    def test_to_english(self):
        heard = ("Bonjou, ki jan ou ye?", "ht", "Hello, how are you?")
        with patch.object(app, "speech_to_text", return_value=heard), patch.object(app, "whisper_model", MagicMock()), \
             patch.dict(sys.modules, {"whisper": MagicMock()}):
            data = self.client.post("/phone/to_english", content_type="multipart/form-data",
                                    data={"file": (io.BytesIO(b"audio"), "speech.webm")}).json
        self.assertEqual(data["english"], "Hello, how are you?")
        self.assertEqual(data["language_name"], "Haitian Creole")
        self.assertFalse(data["already_english"])
        self.assertEqual(self.client.post("/phone/to_english", json={"text": "hi"}).status_code, 400)

    def test_from_english_and_speak(self):
        fake = MagicMock()
        fake.translate.return_value = "Hola."
        fake.speak.return_value = tr.to_wav(np.zeros(1600), 16000)
        fake.status.return_value = {"translation": "not loaded"}
        with patch.object(phone_app, "translator", fake):
            data = self.client.post("/phone/from_english", json={"text": "Hello.", "target": "es"}).json
            self.assertEqual(data["translation"], "Hola.")
            self.assertEqual(data["target_name"], "Spanish")
            self.assertTrue(data["loaded_now"])
            fake.translate.assert_called_with("Hello.", "es")
            bad = self.client.post("/phone/from_english", json={"text": "Hello.", "target": "fr"})
            self.assertEqual(bad.status_code, 400)
            with self.client.post("/phone/speak", json={"text": "Bonjou", "target": "ht"}) as audio:
                self.assertEqual(audio.status_code, 200)
                self.assertEqual(audio.data[:4], b"RIFF")
            fake.speak.assert_called_with("Bonjou", "ht")

    def test_translation_missing_package(self):
        fake = MagicMock()
        fake.translate.side_effect = ImportError("No module named 'transformers'")
        fake.status.return_value = {"translation": "not loaded"}
        with patch.object(phone_app, "translator", fake):
            response = self.client.post("/phone/from_english", json={"text": "Hello.", "target": "ht"})
        self.assertEqual(response.status_code, 503)
        self.assertIn("Setup-Phone.ps1", response.json["error"])

    def test_status(self):
        with patch.object(phone_app.requests, "get", side_effect=phone_app.requests.ConnectionError()), \
             patch.object(wa.requests, "get", side_effect=wa.requests.ConnectionError()):
            data = self.client.get("/phone/status").json
        self.assertEqual(data["tts"], "offline")
        self.assertEqual(data["ollama"], "offline")
        self.assertEqual(data["website"]["state"], "ready")
        self.assertEqual(data["translate"]["translation"], "not loaded")


class AccessKeyTests(unittest.TestCase):
    TUNNEL = {"Cf-Connecting-Ip": "203.0.113.5", "Cf-Ray": "abc"}

    def setUp(self):
        self.client = app.app.test_client()
        for patcher in (patch.object(app, "ACCESS_KEY", "secret-key"), patch.dict(phone_app.hooks, access_key="secret-key")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_tunnel_needs_key(self):
        self.assertEqual(self.client.get("/app", headers=self.TUNNEL).status_code, 401)
        self.assertEqual(self.client.post("/phone/ask", json={"text": "What is Sky?"}, headers=self.TUNNEL).status_code, 401)
        self.assertEqual(self.client.post("/demo/clear_saved", headers=self.TUNNEL).status_code, 401)
        # the browser fetches these without the key
        self.assertEqual(self.client.get("/manifest.webmanifest", headers=self.TUNNEL).json["start_url"], "/app")
        with self.client.get("/phone/icons/icon-192.png", headers=self.TUNNEL) as icon:
            self.assertEqual(icon.status_code, 200)

    def test_key_link_sets_cookie(self):
        with self.client.get("/app?key=secret-key", headers=self.TUNNEL) as first:
            self.assertEqual(first.status_code, 200)
            self.assertIn("sky_key=secret-key", first.headers["Set-Cookie"])
            self.assertIn("Secure", first.headers["Set-Cookie"])
        later = self.client.post("/phone/ask", json={"text": "What is Sky?"}, headers=self.TUNNEL)
        self.assertEqual(later.status_code, 200)
        self.assertEqual(self.client.get("/manifest.webmanifest", headers=self.TUNNEL).json["start_url"], "/app?key=secret-key")

    def test_wrong_key_and_header_key(self):
        self.assertEqual(self.client.get("/app?key=wrong", headers=self.TUNNEL).status_code, 401)
        ok = self.client.post("/phone/ask", json={"text": "What is Sky?"}, headers={**self.TUNNEL, "X-Sky-Key": "secret-key"})
        self.assertEqual(ok.status_code, 200)

    def test_this_computer_needs_no_key(self):
        self.assertEqual(self.client.post("/phone/ask", json={"text": "What is Sky?"}).status_code, 200)


class HelperTests(unittest.TestCase):
    def test_split_for_translation(self):
        self.assertEqual(tr.split_for_translation("Hi there. How are you?\nFine!"), ["Hi there.", "How are you?", "Fine!"])
        long = "word, " * 120
        self.assertTrue(all(len(p) <= 400 for p in tr.split_for_translation(long)))

    def test_wav(self):
        data = tr.to_wav(np.linspace(-2, 2, 800), 16000)
        with wave.open(io.BytesIO(data)) as w:
            self.assertEqual((w.getframerate(), w.getnframes(), w.getsampwidth()), (16000, 800, 2))

    def test_clean_answer(self):
        self.assertEqual(wa.clean_answer("- **Yes**, see (https://mdc.edu).\n# Done"), "Yes, see. Done")

    def test_whisper_fp32_switch(self):
        import sky_voice_demo as sky
        model = MagicMock()
        model.device.type = "cuda"
        model.transcribe.return_value = {"text": "Hello", "language": "en"}
        sky.speech_to_text(model, np.zeros(16000, dtype=np.float32))
        self.assertTrue(model.transcribe.call_args.kwargs["fp16"])
        with patch.object(sky, "WHISPER_FP16", "0"):
            sky.speech_to_text(model, np.zeros(16000, dtype=np.float32))
        self.assertFalse(model.transcribe.call_args.kwargs["fp16"])


if __name__ == "__main__":
    unittest.main()
