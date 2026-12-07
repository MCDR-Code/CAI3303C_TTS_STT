# Giving Sky a Voice — TTS + STT team project

CAI3303C Natural Language Processing, Fall 2026 — team project demo.

Sky is Miami Dade College's planned virtual concierge (described by Professor Gabb in class). This project is a small working model of Sky's voice loop:

    microphone or recording -> Whisper (speech to text) -> FAQ answer (TF-IDF or embeddings) -> F5-TTS (text to speech, sentence by sentence) -> speaker

It also includes an evaluation (`evaluate.py`) that measures each step on recorded test questions in English, Spanish and Haitian Creole, with and without background noise.

## What you need

The demo runs on your own Windows computer; there is no hosted version. It uses two repositories that work together:

| Repository | What it is |
| --- | --- |
| [CAI3303C_F5-TTS](https://github.com/MCDR-Code/CAI3303C_F5-TTS) | The class exercise: the fixed F5-TTS server (`imv_api.py`). It makes the voice and runs on port 5000. It also holds the shared Python environment. |
| CAI3303C_TTS_STT (this repository) | The team project: Whisper speech recognition, the FAQ "brain" and the web page. It runs on port 5001 and asks the TTS server for each spoken answer. |

Requirements:

- Windows 10 or 11, and about 10 GB of free disk space
- **Python 3.12**. Check in PowerShell with `python --version`. If it is missing, install it from python.org and tick **"Add python.exe to PATH"**, or run `winget install Python.Python.3.12`.
- **Git**: `winget install Git.Git`
- **ffmpeg** (Whisper uses it to read recordings): nothing to do. If it is not installed, the demo uses a copy that Setup-Demo.ps1 installs with pip (`imageio-ffmpeg`)
- A microphone, to speak to Sky (optional: you can also type or upload a recording)
- **Recommended: an NVIDIA graphics card.** Each new spoken answer takes about 7 seconds on an RTX 2080 Super, but much longer on a CPU or a power-limited laptop graphics card.

After installing anything with winget, close PowerShell and open a new window so it finds the new programs.

## Install (once, about 20 to 30 minutes)

Open PowerShell in the folder where you keep projects and run these steps in order.

1. **Allow the setup scripts to run** (once per Windows account):

   ```powershell
   Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
   ```

2. **Download both repositories into the same folder.** Use `git clone`, not "Download ZIP": the ZIP leaves out the F5-TTS source, which is linked as a submodule.

   ```powershell
   git clone --recurse-submodules https://github.com/MCDR-Code/CAI3303C_F5-TTS.git
   git clone https://github.com/MCDR-Code/CAI3303C_TTS_STT.git
   ```

3. **Set up the TTS server** (creates the Python environment and installs F5-TTS):

   ```powershell
   cd CAI3303C_F5-TTS
   .\Setup-TTS.ps1
   ```

4. **Only with an NVIDIA graphics card:** switch PyTorch to the graphics-card build (about 2 GB):

   ```powershell
   .\Enable-GPU.ps1
   ```

   It should end with `graphics card in use: True`.

5. **Set up the Sky demo** (adds Whisper, Sentence-Transformers and the demo's packages, and downloads the Whisper model and the embedding model, about 470 MB):

   ```powershell
   cd ..\CAI3303C_TTS_STT
   .\Setup-Demo.ps1
   ```

## Run the demo

```powershell
.\Start-Demo.ps1
```

It opens the TTS server in a second window, then starts the demo. Open **http://localhost:5001** in Chrome or Edge. Leave both windows open while you use it; Ctrl+C in each window stops them.

The TTS window shows **"Loading F5-TTS into memory (once)..."** and then **"F5-TTS is loaded"**. The very first time, this also downloads the F5-TTS model (about 1.3 GB) and can take several minutes; after that it takes about 15 to 30 seconds. Wait for "F5-TTS is loaded" before asking. Then a new answer takes about 7 seconds on a desktop graphics card. Ask one practice question before showing it to anyone.

## Using the page

- **Ask:** type a question in English and press **Ask Sky**, click one of the six topic buttons, press **Record a question** (press again to stop and send), or upload a recording. Spoken and uploaded questions can be in many languages: Whisper writes down what you said and translates it to English to find the answer.
- **The answer** appears first as text, with **"Behind the answer"**: the closest FAQ question, the similarity score, the language heard and the timings. Below the 0.5 threshold, Sky says it does not know instead of guessing.
- **The voice:** **F5-TTS, sentence by sentence** is the default: Sky starts speaking as soon as the first sentence is ready, while F5-TTS makes the rest. **F5-TTS, whole answer at once** waits for the complete answer, so you can compare the two. While it is being made, **Stop, wrong question** cancels it; while it plays, **■ Stop playing** stops it. The line under the answer keeps the time it took (made live by F5-TTS, or played from a saved answer). **Browser voice (not the model)** uses Windows' built-in voice instead; it is instant but it is not F5-TTS.
- **Save this answer's voice** keeps the WAV, so the next time that answer comes up it plays instantly. **Clear saved answers** removes them, so F5-TTS makes every answer live again.

Good questions to try: "What is Sky?" (typed), "¿Hablas criollo?" (spoken; Sky understands Spanish and answers in English), and "How much is tuition?" (outside the FAQ, so Sky says it does not know).

## Two ways to find the answer

Every question is matched by both methods. One gives the answer; the other is shown under **"Other method, for comparison"**, with its pick, score and whether it made the same decision.

| Method | How it works | Good at | Weak at |
| --- | --- | --- | --- |
| **TF-IDF (exact words)**, the default | Week 6: word counts weighted by rarity, compared by cosine similarity. Threshold 0.5 | Fast, easy to explain, rarely answers a question it shouldn't | Different words with the same meaning: "Who developed you?" shares no word with "Who built you?" |
| **Embeddings (meaning)** | A multilingual sentence model (`paraphrase-multilingual-MiniLM-L12-v2`) turns each question into a vector; similar meanings are close. Threshold 0.6 to start | Rewordings, and Spanish: it also compares the original Spanish, which helps when Whisper's translation goes wrong | Can pick a related but wrong topic for out-of-scope questions ("Where can I park?" sounds like "Where are you located?"), so its threshold matters |

To let embeddings answer: `.\Start-Demo.ps1 -Matcher embedding`. Run the evaluation first and set the threshold it recommends, for example `$env:SKY_EMBED_THRESHOLD = "0.55"` before starting.

## Sentence by sentence (Sky starts speaking sooner)

F5-TTS makes a whole answer before anything can play, and a longer answer takes longer. In sentence-by-sentence mode the page asks for the first sentence alone, plays it, and gets the next one while the first is playing. The line under the answer shows both times: when Sky started speaking and when all sentences were ready. One-sentence answers and saved answers play whole, as before. **Save this answer's voice** joins the sentences into one WAV.

## Evaluation

`Run-Eval.ps1` measures how well Sky hears, understands and answers. The test questions are in `eval/questions.csv`: 16 English questions worded differently from the FAQ (12 in scope, 4 out of scope), 8 Spanish and 7 Haitian Creole. Out-of-scope questions have topic `none`: the right behavior is to say "I don't know."

1. **Quick check, no audio** (matching only, assumes perfect hearing):

   ```powershell
   .\Run-Eval.ps1
   ```

2. **Record the questions.** Each teammate records the list once with their own voice and name. It shows each question; press Enter, read it aloud, and it saves 4 seconds:

   ```powershell
   .\Run-Eval.ps1 record -Speaker mariela
   ```

   Ask a Haitian Creole speaker to check and record the Creole lines if possible. Add `-Languages en,es` to skip Creole. The recordings stay in `eval\recordings\` and are not uploaded to GitHub, because they are people's voices.

3. **Run the full test** (Whisper on every recording, at clean, 20, 10, 5 and 0 dB of background noise, both matchers):

   ```powershell
   .\Run-Eval.ps1 run
   .\Run-Eval.ps1 run -Tts            # also time F5-TTS: whole answer vs first sentence (start the TTS server first)
   .\Run-Eval.ps1 run -Noise C:\path\lobby.wav   # use a real background recording instead of mixed voices
   ```

   The default noise is "babble": other test recordings mixed together, like people talking nearby. `-Noise white` uses hiss. 20 dB is a quiet office; 0 dB means the noise is as loud as the voice.

Results go to `eval\results\<date-time>\`:

- `summary.md`: the tables for the presentation (word error rate and language detection by language and noise level, accuracy of both methods, in scope vs out of scope, the best threshold for each method, the questions they got wrong, time per step, and voice timings)
- `results.csv`: one row per recording and noise level, to open in Excel
- `noisy\`: the noisy versions of each recording, so you can play what Whisper heard

The test set is small (31 questions per speaker), so treat the numbers as a first measurement, not a benchmark.

## Use it from another device (phone, classroom, another computer)

The demo runs on one Windows computer, but you can open the page from any device with a browser.

**Speaking to Sky (the Record button) needs https.** Browsers only allow the microphone on `localhost` or on an `https://` address. On a plain `http://` address from another device, typing, the topic buttons, uploading a recording and Sky's spoken answers all work, but **Record** is blocked.

### With https: Cloudflare quick tunnel (recommended)

A Cloudflare quick tunnel gives the demo a temporary `https://` address that works from anywhere, including a phone on mobile data. It is free, needs no account and no router changes, and the address only works while the tunnel is running.

1. Download `cloudflared-windows-amd64.exe` from https://github.com/cloudflare/cloudflared/releases/latest (under Assets) and save it, for example, as `C:\Tools\cloudflared.exe`.
2. Start the demo as usual (`.\Start-Demo.ps1`) and wait for **"F5-TTS is loaded"** in the TTS window.
3. In a second PowerShell window:

   ```powershell
   C:\Tools\cloudflared.exe tunnel --url http://localhost:5001
   ```

4. After a few seconds it prints a box with an address like `https://some-random-words.trycloudflare.com`. Open that address on the other device. The **Record** button works there, because the address is https.
5. Press **Ctrl+C** in that window when you are done. The address stops working right away.

Notes:

- The address is different every time you start the tunnel, so copy it after each start (for example, text it to yourself).
- While the tunnel runs, anyone with the address can use the demo, so turn it off afterwards.
- Keep the computer awake (no sleep, no Windows Update restart) while you present remotely.
- Quick tunnels are meant for testing and demos and have no uptime guarantee. Try it once before the day you need it.

### Without https: same Wi-Fi or a router port (typing only)

To open the page from another device on the same network, start the demo so it accepts outside connections, in the same PowerShell window:

```powershell
$env:SKY_HOST = "0.0.0.0"
.\Start-Demo.ps1
```

Then open `http://<this computer's IP>:5001` on the other device (`ipconfig` shows the IP). From outside the building you would also need a port forward on the router to port 5001. The demo has no password, so only open it for the time you need it. The Record button does not work this way; use the tunnel above for that.

## Phone app (Ask Sky + Translate)

An installable web app (PWA) for the phone, served by this same Sky server at `/app`. The phone only shows the page, records and plays audio; Whisper, the FAQ, the website search, Ollama, F5-TTS and translation all run on the computer, so the phone loads nothing heavy.

**Ask Sky.** Type or tap the microphone. Questions about Sky go to the FAQ, exactly as on the desktop page. If the FAQ has no answer, Sky searches the MDC website (the Assignment 1 crawl of mdc.edu: FAISS index, all-MiniLM-L6-v2, top 5 chunks) and `qwen2.5:3b` in Ollama writes a short answer only from those pages. The source pages are listed under the answer. If the best page scores below `SKY_WEB_MIN_SCORE`, Sky says it doesn't know without asking Ollama. Spoken questions in other languages are translated to English by Whisper for matching. **FAQ answers** come back in the language the question was spoken in when that is Spanish or Haitian Creole (the FAQ's written Spanish answers, otherwise an NLLB translation, read by that language's MMS voice), and in English otherwise. **Settings → Sky answers in** can also fix the FAQ answer language, including for typed questions, and if the translation fails the answer comes back in English with a note. **Website answers** are generated fresh by Ollama from the crawled pages and always come back in English for now; translating those is not wired up yet (see Scope below).

**Translate.**
- *Into English*: speak any language; Whisper writes down what was said and translates it (the same Whisper model, no new models). Sky reads the English with F5-TTS.
- *Out of English*: type or say English, pick Español or Kreyòl ayisyen. NLLB-200 (distilled 600M) translates it and an MMS-TTS voice reads it. These models load the first time the tab needs them (about half a minute) and unload after 10 idle minutes, so the 8 GB graphics card stays free for Whisper, F5-TTS and Ollama. NLLB goes on the graphics card only if at least 2 GB is free, otherwise on the processor; the voices run on the processor.

### Set up (once)

1. Sky needs a crawled copy of mdc.edu (`website.index` and `chunks.pkl`). Three ways to get it, checked in this order by `website_answers.py`:
   - **Just this repository** (e.g. the instructor running it standalone): run the crawler bundled in `website_crawler/` (see **Crawling the MDC website** below). It writes to `website_crawler\website_rag\index`, which Sky finds automatically.
   - **The full course folder layout**: reuse Assignment 1's crawl at `03_Development_Environment\source_code\Website_Chatbot\website_rag\index`, so the crawler does not need to run again.
   - **Anywhere else**: set `SKY_WEBSITE_INDEX` to wherever that `index` folder is.

   The text comes from `chunks.pkl`; the old paths in `documents.json` are not used.
2. Install Ollama (https://ollama.com/download).
3. Run `.\Setup-Phone.ps1`. It installs `faiss-cpu`, `transformers`, `sentencepiece` and `qrcode`, downloads the website search model, checks the index, pulls `qwen2.5:3b`, and downloads NLLB and the two voices (about 2.8 GB; `-SkipTranslation` leaves that for the first use).

### Start it

```powershell
.\Start-Phone.ps1
```

It starts the TTS server and Ollama if needed, the Sky server in its own window, then the Cloudflare tunnel (`G:\Tools\cloudflared.exe`; another location: `-Cloudflared <path>`). It prints a link like `https://some-words.trycloudflare.com/app?key=...`, copies it to the clipboard and opens a QR code. Open it on the phone, then add it to the home screen (Android Chrome: menu, then **Install app**; iPhone Safari: **Share**, then **Add to Home Screen**). Press Enter in that window to close the tunnel.

- **Access key.** The tunnel address is public while it runs, so the server only answers tunnel visitors who have the key in the link (it is then kept in a cookie). The key is stored in `.phone_key`, which is not uploaded. On this computer, `http://localhost:5001/app` needs no key. Delete `.phone_key` to make a new key.
- **The quick tunnel address changes every start**, and a home-screen app belongs to one address. After each start, open the new link (or QR code) and add it to the home screen again. A named Cloudflare tunnel (free account plus a domain) would give a fixed address.
- The status dot in the app's header shows what is ready: Whisper, F5-TTS, the website index, Ollama, and whether the translation models are loaded. **Settings** picks the voice: Sky's voices, the phone's own voice (instant, but not the model), or none, and can free the translation memory right away.
- `.\Start-Phone.ps1 -Fp32` runs Whisper in fp32 on the graphics card, if `check_whisper.py` shows fp16 mishears on this card.

### Tune the "I don't know" score

```powershell
& "..\..\TTS\.venv\Scripts\python.exe" check_website.py
& "..\..\TTS\.venv\Scripts\python.exe" check_website.py "How do I get a parking permit?"
```

The first prints the best search score for questions the website should answer and questions it should not, and suggests a threshold between them. Set it with `$env:SKY_WEB_MIN_SCORE = "0.45"` before `Start-Phone.ps1`. The second runs one question all the way through Ollama.

## Crawling the MDC website

`website_crawler/website_chatbot.py` is a copy of our Assignment 1 crawler, included here so this
repository is self-contained: anyone who clones just `TTS_STT` (the instructor, for example) can
build the website data Sky needs without also having our course folder's Assignment 1 project.

To build the data, open `website_chatbot.py`, set `RUN_INTERACTIVE_ONLY = False` near the top
(batch mode), then run it:

```powershell
cd website_crawler
python website_chatbot.py
```

The first run installs its own Python packages if missing, downloads and reads pages from
`mdc.edu` (up to `MAX_PAGES`, currently 10000, half a second apart; a full crawl of the site took
about 75 minutes in December 2026), and builds a local search index under
`website_crawler\website_rag\` (raw pages, extracted text, and the FAISS index
`website_answers.py` reads). In batch mode it exits when the index is saved, without opening the
question box. **Restart the Sky server afterward** -- `website_answers.py` loads the index once
when the server starts and does not re-check it, so a fresh crawl only takes effect on the next
start.

Set `RUN_INTERACTIVE_ONLY = True` again to use the crawler's own question box with the saved
index; that mode never crawls or rebuilds.

To re-crawl later (the data is a dated snapshot, not live), set `DOWNLOAD_EVERYTHING_AGAIN = True`
and `RUN_INTERACTIVE_ONLY = False`, run it again, then set `DOWNLOAD_EVERYTHING_AGAIN` back to
`False` so a later run does not wipe and redo it by accident.

## Without an NVIDIA graphics card

Everything works, but each new voice takes several minutes on the CPU. To keep the demo moving, save the answers once (**Save this answer's voice**) before presenting, or choose **Browser voice** and say that it is not the model.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| "running scripts is disabled on this system" | Run step 1 again, or start a script with `powershell -ExecutionPolicy Bypass -File .\Start-Demo.ps1` |
| `python` is not recognized, or the version is not 3.12 | Install Python 3.12 with "Add python.exe to PATH", then open a new PowerShell |
| Setup-TTS fails at the F5-TTS step, or the `F5-TTS` folder is empty | The repository was downloaded as a ZIP. Delete it and use `git clone --recurse-submodules` (step 2) |
| "The TTS environment was not found" | Keep both repositories in the same parent folder, or set `SKY_TTS_ROOT` to the CAI3303C_F5-TTS folder |
| Recordings fail with an ffmpeg error ("No such file or directory: 'ffmpeg'") | Run `.\Setup-Demo.ps1` again (it installs a bundled ffmpeg) and restart the demo. If it still fails, install ffmpeg yourself (`winget install Gyan.FFmpeg`, or `brew install ffmpeg` on a Mac), then close and reopen PowerShell or VS Code completely |
| The microphone button does nothing | The microphone needs `localhost` or https. On the demo computer use http://localhost:5001; from another device use the Cloudflare tunnel address. Also allow microphone access in the browser |
| Voice takes minutes | PyTorch is on the CPU. Run `.\Enable-GPU.ps1` in CAI3303C_F5-TTS (NVIDIA cards only) |
| Voice is slow on a laptop even with the GPU | Run `nvidia-smi -q -d PERFORMANCE` while it speaks. If **SW Power Cap** is Active, the laptop's power mode limits the card: set the maker's thermal mode to Performance (Dell: Thermal Management → Ultra Performance) |
| "TTS server at http://localhost:5000 is not reachable" | Start it with `.\Start-TTS.ps1` in CAI3303C_F5-TTS, or just run `.\Start-Demo.ps1` again |
| Page looks old after an update | Refresh with Ctrl+F5 |

## Saved answers (faster replies)

F5-TTS takes a few seconds to speak a new answer (longer on a slower graphics card). Because Sky's six FAQ answers are fixed, the page offers **Save this answer's voice** after F5-TTS makes one. The next time any question leads to that answer, the saved WAV plays right away. **Clear saved answers** removes them so F5-TTS makes every answer live again. Saved files go in `saved_answers/`, which is not uploaded to GitHub.

This only works because the answers never change. If Sky looked answers up on the college website or used an LLM, every answer would be new text, and the voice would have to be made live each time.

## Run the command-line version

```powershell
.\Run-CLI.ps1 -Text "What is Sky?" -NoTts     # quick check, no servers needed
.\Run-CLI.ps1 -Text "What is Sky?"            # spoken answer (TTS server must be running)
.\Run-CLI.ps1                                 # record 5 seconds from the microphone
.\Run-CLI.ps1 -Audio C:\path\question.wav     # use a recording
```

It prints what Whisper heard, the matched FAQ question and score, and the time each step took.

## Files

| File | Purpose |
| --- | --- |
| `app.py` | Web server: page, Whisper transcription, FAQ answers, forwards voice requests to the TTS server |
| `sky_voice_demo.py` | The loop's building blocks (both matchers, sentence splitting), plus the command-line demo |
| `evaluate.py`, `Run-Eval.ps1` | The evaluation: record test questions, run them with and without noise, write the summary |
| `eval/questions.csv` | The test questions, with the expected topic for each |
| `faq.json` | Six FAQ topics (each with a `topic` name and several rewordings), answers in English (Spanish answers are kept for a future Spanish voice model) |
| `index.html` | The browser page |
| `phone_app.py`, `phone/` | The phone app: its page, icons, manifest and service worker, and its API (`/phone/...`) |
| `website_answers.py`, `check_website.py` | MDC website answers from the Assignment 1 index + Ollama, and the threshold check |
| `translator.py` | NLLB translation and the Spanish / Haitian Creole voices, loaded only when needed |
| `Setup-Phone.ps1`, `Start-Phone.ps1` | Phone app setup, and start with the Cloudflare tunnel |
| `check_whisper.py` | Compares Whisper fp16 and fp32 on the graphics card |
| `website_crawler/` | Self-contained copy of the Assignment 1 crawler, so this repository alone can build the website data Sky needs (see **Crawling the MDC website**) |
| `Setup-Demo.ps1`, `Start-Demo.ps1`, `Run-CLI.ps1`, `_tts_env.ps1` | Windows scripts |
| `tests/` | Automated checks (no models needed) |
| `docs/` | Classroom demo guide, credits, screenshot |

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `TTS_URL` | `http://localhost:5000` | Where the TTS server is |
| `SKY_PORT` | `5001` | Port for this demo |
| `SKY_HOST` | `127.0.0.1` | Only this PC can open the demo. Use `0.0.0.0` to allow other devices on the network |
| `WHISPER_MODEL` | `base` | Whisper size. Whisper's translation can miss short questions: both `base` and `small` turned "¿Quién te creó?" into "Who do you think?" |
| `SKY_MATCHER` | `tfidf` | Which method answers: `tfidf` (exact words) or `embedding` (meaning). `Start-Demo.ps1 -Matcher embedding` sets it |
| `SKY_EMBED_THRESHOLD` | `0.6` | Below this embedding score, Sky says it doesn't know. Use the value the evaluation recommends |
| `SKY_EMBED_MODEL` | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | The embedding model |
| `WHISPER_FP16` | `auto` | `0` runs Whisper in fp32 on the graphics card (`Start-Phone.ps1 -Fp32`) |
| `SKY_ACCESS_KEY` | (none) | Key tunnel visitors need. `Start-Phone.ps1` sets it from `.phone_key` |
| `SKY_WEBSITE_INDEX` | `..\..\..\03_Development_Environment\source_code\Website_Chatbot\website_rag\index` | The Assignment 1 index folder |
| `SKY_WEB_MIN_SCORE` | `0.40` | Below this website search score, Sky says it doesn't know. `check_website.py` suggests a value |
| `SKY_OLLAMA_MODEL` | `qwen2.5:3b` | Ollama model for website answers |
| `SKY_OLLAMA_KEEP_ALIVE` | `10m` | How long Ollama keeps the model in memory after a question |
| `SKY_NLLB_DEVICE` | `auto` | `cpu` or `cuda` to force where NLLB runs |
| `SKY_TRANSLATE_IDLE_MINUTES` | `10` | Unload NLLB and the voices after this many idle minutes |
| `SKY_TTS_ROOT` | `..\CAI3303C_F5-TTS`, or `..\..\TTS` | Location of the TTS project folder |

## Scope

Six FAQ topics; matching uses TF-IDF (threshold 0.5) or embeddings (threshold 0.6 until the evaluation suggests another value). Spoken non-English questions are translated to English by Whisper for matching. On the desktop page all answers are in English, because the F5-TTS base model was trained on English and Chinese speech only; the phone app's FAQ answers also come back in Spanish and Haitian Creole with NLLB and the MMS voices — website answers stay in English for now, since translating those is not yet built. This is a school prototype, not an official Miami Dade College service, and the FAQ answers are presentation content.

See [docs/THIRD_PARTY.md](docs/THIRD_PARTY.md) for credits and licenses.
