"""
Translate out of English for the phone app (step 4).

    English text -> NLLB-200 (distilled 600M) -> Spanish or Haitian Creole text
                 -> MMS-TTS voice for that language -> WAV

Nothing here loads when the server starts. The translation model loads the first
time the Translate tab needs it, and each voice loads the first time that language
is spoken. After SKY_TRANSLATE_IDLE_MINUTES without use they are unloaded again, so
the 8 GB graphics card stays free for Whisper, F5-TTS and Ollama.

The first use downloads the models from Hugging Face (NLLB about 2.5 GB, each voice
about 150 MB); Setup-Phone.ps1 can download them ahead of time.
"""
import gc
import io
import os
import re
import threading
import time
import wave

import numpy as np

NLLB_MODEL = os.getenv("SKY_NLLB_MODEL", "facebook/nllb-200-distilled-600M")
# "auto": the graphics card if it has room (fp16, about 1.3 GB), otherwise the processor.
NLLB_DEVICE = os.getenv("SKY_NLLB_DEVICE", "auto").strip().lower()
NLLB_MIN_FREE_GB = float(os.getenv("SKY_NLLB_MIN_FREE_GB", "2.0"))
IDLE_MINUTES = float(os.getenv("SKY_TRANSLATE_IDLE_MINUTES", "10"))

LANGUAGES = {
    "es": {"name": "Spanish", "nllb": "spa_Latn", "voice": os.getenv("SKY_VOICE_ES", "facebook/mms-tts-spa")},
    "ht": {"name": "Haitian Creole", "nllb": "hat_Latn", "voice": os.getenv("SKY_VOICE_HT", "facebook/mms-tts-hat")},
}


def split_for_translation(text, max_chars=400):
    """NLLB works best one sentence at a time; long sentences are cut at commas."""
    pieces = [p.strip() for p in re.split(r"(?<=[.!?])\s+|\n+", text.strip()) if p.strip()]
    out = []
    for piece in pieces:
        while len(piece) > max_chars:
            cut = piece.rfind(",", 0, max_chars)
            cut = cut + 1 if cut > 0 else max_chars
            out.append(piece[:cut].strip())
            piece = piece[cut:].strip()
        if piece:
            out.append(piece)
    return out


def to_wav(samples, rate):
    samples = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(rate))
        w.writeframes((samples * 32767).astype(np.int16).tobytes())
    return out.getvalue()


class Translator:
    def __init__(self, idle_minutes=IDLE_MINUTES):
        self.idle_seconds = idle_minutes * 60
        self._lock = threading.Lock()
        self._nllb = None            # (tokenizer, model, device)
        self._voices = {}            # language -> (tokenizer, model)
        self.last_used = 0.0
        self.state = "not loaded"
        self.error = None
        self._watcher = None

    # ------------------------------------------------------------ loading
    @staticmethod
    def _pick_device():
        import torch
        if NLLB_DEVICE in ("cpu", "cuda"):
            return NLLB_DEVICE if NLLB_DEVICE == "cpu" or torch.cuda.is_available() else "cpu"
        if not torch.cuda.is_available():
            return "cpu"
        free, _total = torch.cuda.mem_get_info()
        return "cuda" if free / 1024 ** 3 >= NLLB_MIN_FREE_GB else "cpu"

    def _load_nllb(self):
        if self._nllb is None:
            import torch
            from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
            self.state = "loading translation model"
            device = self._pick_device()
            tokenizer = AutoTokenizer.from_pretrained(NLLB_MODEL, src_lang="eng_Latn")
            # "dtype" is the transformers 5 name (it was "torch_dtype" before 4.56).
            model = AutoModelForSeq2SeqLM.from_pretrained(
                NLLB_MODEL, dtype=torch.float16 if device == "cuda" else torch.float32)
            model.to(device).eval()
            self._nllb = (tokenizer, model, device)
        return self._nllb

    def _load_voice(self, lang):
        if lang not in self._voices:
            from transformers import AutoTokenizer, VitsModel
            self.state = f"loading {LANGUAGES[lang]['name']} voice"
            name = LANGUAGES[lang]["voice"]
            # Small models (about 36M parameters): the processor is fast enough and keeps the card free.
            self._voices[lang] = (AutoTokenizer.from_pretrained(name), VitsModel.from_pretrained(name).eval())
        return self._voices[lang]

    def _touch(self):
        self.last_used = time.monotonic()
        if self._watcher is None:
            self._watcher = threading.Thread(target=self._unload_when_idle, daemon=True)
            self._watcher.start()

    def _unload_when_idle(self):
        while True:
            time.sleep(30)
            if (self._nllb or self._voices) and time.monotonic() - self.last_used > self.idle_seconds:
                self.unload()

    def unload(self):
        with self._lock:
            had_gpu = self._nllb is not None and self._nllb[2] == "cuda"
            self._nllb = None
            self._voices = {}
            self.state = "not loaded"
            gc.collect()
            if had_gpu:
                import torch
                torch.cuda.empty_cache()

    def status(self):
        return {
            "state": self.state if self.state != "ready" else "ready",
            "error": self.error,
            "translation": f"loaded ({'graphics card' if self._nllb[2] == 'cuda' else 'processor'})"
                           if self._nllb else "not loaded",
            "voices": sorted(LANGUAGES[l]["name"] for l in self._voices),
            "idle_minutes": self.idle_seconds / 60,
            "languages": {code: info["name"] for code, info in LANGUAGES.items()},
        }

    # ------------------------------------------------------------ work
    def translate(self, text, lang):
        if lang not in LANGUAGES:
            raise ValueError(f"Unknown language {lang!r}")
        import torch
        with self._lock:
            self._touch()
            try:
                tokenizer, model, device = self._load_nllb()
                self.state = "translating"
                pieces = split_for_translation(text)
                batch = tokenizer(pieces, return_tensors="pt", padding=True, truncation=True, max_length=256).to(device)
                with torch.inference_mode():
                    tokens = model.generate(**batch, num_beams=4, max_new_tokens=300,
                                            forced_bos_token_id=tokenizer.convert_tokens_to_ids(LANGUAGES[lang]["nllb"]))
                self.state, self.error = "ready", None
                return " ".join(t.strip() for t in tokenizer.batch_decode(tokens, skip_special_tokens=True))
            except Exception as error:
                self.state, self.error = "error", str(error)[:300]
                raise
            finally:
                self._touch()

    def speak(self, text, lang):
        """WAV bytes of `text` read by the MMS voice for `lang`."""
        if lang not in LANGUAGES:
            raise ValueError(f"Unknown language {lang!r}")
        import torch
        with self._lock:
            self._touch()
            try:
                tokenizer, model = self._load_voice(lang)
                self.state = "speaking"
                rate = model.config.sampling_rate
                pause = np.zeros(int(rate * 0.3), dtype=np.float32)
                parts = []
                for piece in split_for_translation(text, max_chars=250):
                    inputs = tokenizer(piece, return_tensors="pt")
                    if inputs["input_ids"].shape[-1] == 0:
                        continue
                    with torch.inference_mode():
                        parts += [model(**inputs).waveform[0].float().cpu().numpy(), pause]
                if not parts:
                    raise ValueError("There is nothing to read aloud in this text.")
                self.state, self.error = "ready", None
                return to_wav(np.concatenate(parts), rate)
            except Exception as error:
                self.state, self.error = "error", str(error)[:300]
                raise
            finally:
                self._touch()
