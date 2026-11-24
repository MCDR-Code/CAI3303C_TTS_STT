# Credits and licenses

- **Whisper** (speech to text): OpenAI, https://github.com/openai/whisper. Installed as the `openai-whisper` package. MIT license.
- **F5-TTS** (text to speech): Yushen Chen and co-authors, https://github.com/SWivid/F5-TTS. Code is MIT-licensed; the pretrained models are CC-BY-NC (non-commercial use only). Used through the TTS assignment's server, not included here.
- **TTS server** (`imv_api.py`) and the Java clients: supplied for the CAI3303C Week 4 exercise, repaired by the student. They live in the TTS assignment folder.
- **scikit-learn** (TF-IDF and cosine similarity), Flask, Requests, NumPy, sounddevice: their own open-source licenses.
- **Sentence-Transformers** (embeddings for matching by meaning): https://www.sbert.net, Apache 2.0. Model: `paraphrase-multilingual-MiniLM-L12-v2` (Reimers and Gurevych, 2019 and 2020), Apache 2.0, downloaded on first use.
- **Phone app models**: the Assignment 1 website index uses `all-MiniLM-L6-v2` (Sentence-Transformers, Apache 2.0) and **FAISS** (Meta, MIT). Website answers are written by **Qwen2.5 3B** (Alibaba, Qwen Research license) through **Ollama** (MIT). Translation uses **NLLB-200 distilled 600M** (Meta, CC-BY-NC 4.0), and the Spanish and Haitian Creole voices are **MMS-TTS** `facebook/mms-tts-spa` and `facebook/mms-tts-hat` (Meta, CC-BY-NC 4.0), through Hugging Face **Transformers** (Apache 2.0). Non-commercial use only, like F5-TTS.
- **MDC website content** comes from the Assignment 1 crawl of mdc.edu (850 documents, August 2026); answers show the source pages.
- **This project's code** (`app.py`, `sky_voice_demo.py`, `evaluate.py`, the phone app, scripts, tests) and the web page were written for the team project with help from AI assistants (Claude).
- **Sky** is Miami Dade College's planned virtual concierge as described in class. This repository is a student prototype, not an official college service.
