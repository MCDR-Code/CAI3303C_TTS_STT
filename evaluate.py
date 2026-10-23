"""
Evaluation for the Sky voice demo: how well does it hear, understand and answer?

    python evaluate.py text      Matching only, from the questions' written text. No audio, no Whisper.
                                 Compares TF-IDF (exact words) with embeddings (meaning).
    python evaluate.py record    Record each test question with the microphone
                                 (saved in eval/recordings/<speaker>/<id>.wav).
    python evaluate.py run       The full test on the recordings: Whisper speech to text,
                                 word error rate, language detection, matching with both
                                 methods, time per step, and the same again with background
                                 noise added at several levels.
    python evaluate.py run --tts Also time F5-TTS: the whole answer, and the first sentence only
                                 (what sentence-by-sentence playback waits for).

The test questions are in eval/questions.csv: English rewordings that are NOT copied
from the FAQ, plus Spanish, Haitian Creole and out-of-scope questions (topic "none",
where the right behaviour is to say "I don't know").

Results go to eval/results/<date-time>/: results.csv (one row per recording and noise
level) and summary.md (the tables for the presentation). Noisy copies of the
recordings are saved there too, so you can listen to what Whisper heard.

Credits: Whisper (OpenAI), Sentence-Transformers; written for the CAI3303C team project
with help from an AI assistant (Claude).
"""
import argparse
import csv
import datetime as dt
import os
import re
import statistics
import sys
import time
import unicodedata
import wave
from pathlib import Path

import numpy as np
import requests

import sky_voice_demo as sky

HERE = Path(__file__).resolve().parent
EVAL_DIR = HERE / "eval"
QUESTIONS = EVAL_DIR / "questions.csv"
RECORDINGS = EVAL_DIR / "recordings"
RESULTS = EVAL_DIR / "results"
SAMPLE_RATE = sky.SAMPLE_RATE
LANG_NAMES = {"en": "English", "es": "Spanish", "ht": "Haitian Creole"}


# ---------------------------------------------------------------- the questions
def load_questions(path=QUESTIONS, languages=None):
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        row["topic"] = row["topic"].strip() or "none"
    if languages:
        rows = [r for r in rows if r["language"] in languages]
    return rows


def find_recordings(rows, folder=RECORDINGS):
    """Every recording of a question: eval/recordings/<speaker>/<id>.wav (or <id>.wav at the top)."""
    found = []
    speakers = sorted(p for p in folder.iterdir() if p.is_dir()) if folder.is_dir() else []
    for row in rows:
        for speaker_dir in [folder] + speakers:
            path = speaker_dir / f"{row['id']}.wav"
            if path.is_file():
                speaker = "" if speaker_dir == folder else speaker_dir.name
                found.append({**row, "speaker": speaker, "file": path})
    return found


# ---------------------------------------------------------------- scoring
def normalize(text):
    """Lowercase, drop punctuation (including ¿ and ¡), keep accents, one space between words."""
    text = unicodedata.normalize("NFC", text.lower())
    text = re.sub(r"[^\w\s']", " ", text)
    return text.split()


def word_error_rate(reference, hypothesis):
    """(substituted + deleted + inserted words) / words in the reference."""
    ref, hyp = normalize(reference), normalize(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i] + [0] * len(hyp)
        for j, h in enumerate(hyp, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h))
        prev = cur
    return prev[-1] / len(ref)


def decide(entry, score, threshold):
    """The topic Sky answers with, or "none" when it says it doesn't know."""
    return entry.get("topic", "?") if score >= threshold else "none"


def best_threshold(pairs, low=0.0, high=1.0, step=0.01):
    """pairs = (top topic, score, expected topic). The threshold with the most right
    decisions; ties are broken by taking the middle of the best range."""
    if not pairs:
        return None, None
    grid = np.round(np.arange(low, high + step / 2, step), 4)
    accuracy = [sum((t if s >= th else "none") == want for t, s, want in pairs) / len(pairs) for th in grid]
    best = max(accuracy)
    winners = [th for th, a in zip(grid, accuracy) if a == best]
    return float(winners[len(winners) // 2]), best


# ---------------------------------------------------------------- noise
def read_wav(path):
    """Mono float32 audio at 16 kHz. Uses Whisper's loader (ffmpeg) when available,
    so phone recordings in other formats work too."""
    try:
        import whisper
        sky.ensure_ffmpeg()
        return whisper.load_audio(str(path))
    except ImportError:
        with wave.open(str(path)) as w:
            if w.getframerate() != SAMPLE_RATE or w.getsampwidth() != 2:
                raise SystemExit(f"{path}: install Whisper (Setup-Demo.ps1) to read audio that is not 16 kHz 16-bit WAV.")
            data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
            return data.reshape(-1, w.getnchannels()).mean(axis=1)


def write_wav(path, audio, rate=SAMPLE_RATE):
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(pcm.tobytes())


def fit_length(noise, length, rng):
    """Loop or cut the noise to the speech length, starting at a random point."""
    if len(noise) == 0:
        return np.zeros(length, dtype=np.float32)
    reps = int(np.ceil((length + len(noise)) / len(noise)))
    looped = np.tile(noise, reps)
    start = rng.integers(0, len(noise))
    return looped[start:start + length]


def make_noise(kind, length, rng, others=(), noise_audio=None):
    """white: hiss. babble: several other recorded questions mixed together, like people
    talking nearby (competing speech). file: a recording such as a busy lobby."""
    if kind == "white":
        return rng.standard_normal(length).astype(np.float32)
    if kind == "babble":
        voices = [fit_length(o / (np.sqrt(np.mean(o ** 2)) or 1), length, rng) for o in others]
        return np.sum(voices, axis=0) if voices else rng.standard_normal(length).astype(np.float32)
    return fit_length(noise_audio, length, rng)


def add_noise(speech, noise, snr_db):
    """Mix noise in so that speech power / noise power = snr_db decibels.
    20 dB is a quiet office, 10 dB a busy room, 0 dB noise as loud as the voice."""
    speech_power = np.mean(speech ** 2)
    noise_power = np.mean(noise ** 2)
    if speech_power == 0 or noise_power == 0:
        return speech
    scale = np.sqrt(speech_power / (noise_power * 10 ** (snr_db / 10)))
    return np.clip(speech + scale * noise, -1, 1).astype(np.float32)


def measured_snr(speech, mixed):
    noise = mixed - speech
    return 10 * np.log10(np.mean(speech ** 2) / np.mean(noise ** 2))


# ---------------------------------------------------------------- the matchers
def build_matchers(kinds, encoder=None):
    matchers, notes = {}, []
    for kind in kinds:
        kwargs = {"encoder": encoder} if kind == "embedding" and encoder is not None else {}
        matcher = sky.make_matcher(kind, HERE / "faq.json", **kwargs)
        if kind == "embedding":
            try:
                matcher.load()
            except Exception as error:
                notes.append(f"Embeddings skipped: the model could not be loaded ({str(error)[:150]}). "
                             "Run Setup-Demo.ps1 to install sentence-transformers.")
                continue
        matchers[kind] = matcher
    return matchers, notes


def match_all(matchers, english, original):
    out = {}
    for kind, matcher in matchers.items():
        entry, phrasing, score = matcher.best_match(english, original=original)
        out[kind] = {"top": entry.get("topic"), "phrasing": phrasing, "score": score,
                     "decision": decide(entry, score, matcher.threshold)}
    return out


# ---------------------------------------------------------------- text mode
def evaluate_text(rows, matchers):
    """Matching as if Whisper heard and translated perfectly: English rows use their
    text; Spanish and Creole rows use the reference English plus the original text."""
    results = []
    for row in rows:
        t = time.perf_counter()
        matches = match_all(matchers, row["english"], row["text"])
        seconds = time.perf_counter() - t
        results.append({**row, "noise": "written", "matches": matches, "match_seconds": seconds})
    return results


# ---------------------------------------------------------------- run mode
def evaluate_audio(recordings, transcribe, matchers, levels, noise_kind="white", noise_audio=None,
                   save_dir=None, seed=7):
    """levels: list such as ["clean", 20, 10, 5, 0] (decibels)."""
    rng = np.random.default_rng(seed)
    audio = {id(r): read_wav(r["file"]) for r in recordings}
    results = []
    for r in recordings:
        speech = audio[id(r)]
        others = [audio[id(o)] for o in recordings if o["id"] != r["id"]][:6]
        for level in levels:
            if level == "clean":
                clip, label = speech, "clean"
            else:
                noise = make_noise(noise_kind, len(speech), rng, others, noise_audio)
                clip, label = add_noise(speech, noise, float(level)), f"{float(level):g} dB"
                if save_dir:
                    tag = f"{r['speaker']}_" if r["speaker"] else ""
                    write_wav(save_dir / "noisy" / f"{tag}{r['id']}_{float(level):g}dB.wav", clip)
            t = time.perf_counter()
            heard, lang, english = transcribe(clip)
            stt_seconds = time.perf_counter() - t
            t = time.perf_counter()
            matches = match_all(matchers, english, heard)
            match_seconds = time.perf_counter() - t
            results.append({**r, "noise": label, "heard": heard, "detected": lang, "english_heard": english,
                            "wer": word_error_rate(r["text"], heard), "stt_seconds": stt_seconds,
                            "match_seconds": match_seconds, "matches": matches})
    return results


def time_tts(answers, tts_url=sky.TTS_URL, voice="default"):
    """Seconds for F5-TTS to make each whole answer, and its first sentence alone."""
    def generate(text):
        t = time.perf_counter()
        r = requests.post(f"{tts_url}/tts", json={"username": voice, "text": text}, timeout=600)
        if r.status_code != 200:
            raise RuntimeError(f"TTS server error {r.status_code}: {r.text[:200]}")
        return time.perf_counter() - t

    generate("Hello, this is a warm-up.")         # the first request may still be loading the model
    rows = []
    for topic, text in answers:
        parts = sky.split_sentences(text)
        whole = generate(text)
        first = generate(parts[0]) if len(parts) > 1 else whole
        rows.append({"topic": topic, "sentences": len(parts), "whole_seconds": whole, "first_seconds": first,
                     "characters": len(text)})
    return rows


# ---------------------------------------------------------------- reports
def mean(values):
    values = [v for v in values if v is not None]
    return statistics.mean(values) if values else None


def pct(values):
    values = list(values)
    return f"{100 * sum(values) / len(values):.0f}%" if values else "-"


def fmt(value, digits=2, suffix=""):
    return "-" if value is None else f"{value:.{digits}f}{suffix}"


def table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def summarize(results, matchers, notes=(), tts_rows=None, mode="run", whisper_info=""):
    kinds = list(matchers)
    labels = {k: matchers[k].label for k in kinds}
    out = [f"# Sky evaluation ({'matching only, from text' if mode == 'text' else 'recordings'})",
           f"Run on {dt.datetime.now():%B %d, %Y at %H:%M}. {len({r['id'] for r in results})} questions, "
           f"{len(results)} test cases. {whisper_info}".strip(), ""]
    for n in notes:
        out += [f"> {n}", ""]
    levels = list(dict.fromkeys(r["noise"] for r in results))
    langs = [l for l in ("en", "es", "ht") if any(r["language"] == l for r in results)]

    if mode == "run":
        out += ["## Speech to text (Whisper)", "",
                "Word error rate: wrong, missing or extra words divided by the words said. Lower is better.", ""]
        rows = []
        for level in levels:
            for lang in langs:
                sel = [r for r in results if r["noise"] == level and r["language"] == lang]
                if sel:
                    rows.append([level, LANG_NAMES[lang], len(sel), fmt(100 * mean(r["wer"] for r in sel), 0, "%"),
                                 pct(r["detected"] == lang for r in sel), fmt(mean(r["stt_seconds"] for r in sel), 2, " s")])
        out += [table(["Noise", "Language", "Cases", "Word error rate", "Language detected", "STT time"], rows), ""]

    out += ["## Finding the right answer", "",
            "Right = Sky picked the expected topic, or said it doesn't know for an out-of-scope question."]
    if mode == "text":
        out += ["", "Written mode assumes perfect hearing: Spanish and Creole questions use their reference "
                    "English translation (plus the original text for embeddings). The run mode tests real Whisper output."]
    out += [""]
    rows = []
    for level in levels:
        for lang in langs + ["all"]:
            sel = [r for r in results if r["noise"] == level and (lang == "all" or r["language"] == lang)]
            if not sel:
                continue
            row = [level, "All" if lang == "all" else LANG_NAMES[lang], len(sel)]
            row += [pct(r["matches"][k]["decision"] == r["topic"] for r in sel) for k in kinds]
            rows.append(row)
    out += [table(["Noise", "Language", "Cases"] + [labels[k] for k in kinds], rows), ""]

    base = [r for r in results if r["noise"] in ("clean", "written")]
    inscope = [r for r in base if r["topic"] != "none"]
    outscope = [r for r in base if r["topic"] == "none"]
    rows = [["In-scope questions answered with the right topic", len(inscope)]
            + [pct(r["matches"][k]["decision"] == r["topic"] for r in inscope) for k in kinds],
            ["Out-of-scope questions where Sky said it doesn't know", len(outscope)]
            + [pct(r["matches"][k]["decision"] == "none" for r in outscope) for k in kinds]]
    out += ["### In scope vs out of scope (no added noise)", "", table(["", "Cases"] + [labels[k] for k in kinds], rows), ""]

    rows = []
    for k in kinds:
        th, acc = best_threshold([(r["matches"][k]["top"], r["matches"][k]["score"], r["topic"]) for r in base])
        rows.append([labels[k], fmt(matchers[k].threshold), pct(r["matches"][k]["decision"] == r["topic"] for r in base),
                     fmt(th), fmt(None if acc is None else 100 * acc, 0, "%")])
    out += ["### Threshold check (no added noise)", "",
            "The threshold decides when Sky says it doesn't know. Best = the value that gets the most "
            "questions right on this test set (a small set, so treat it as a starting point).", "",
            table(["Method", "Threshold used", "Right", "Best threshold", "Right at best"], rows), ""]

    misses = [r for r in base if any(r["matches"][k]["decision"] != r["topic"] for k in kinds)]
    if misses:
        rows = []
        for r in misses:
            said = r.get("heard", r["text"])
            row = [r["id"] + (f" ({r['speaker']})" if r.get("speaker") else ""), said, r["topic"]]
            row += [f"{r['matches'][k]['decision']} ({r['matches'][k]['score']:.2f})" for k in kinds]
            rows.append(row)
        out += ["### Questions at least one method got wrong (no added noise)", "",
                table(["Question", "Heard" if mode == "run" else "Text", "Expected"] + [labels[k] for k in kinds], rows), ""]

    if mode == "run":
        rows = [[level, fmt(mean(r["stt_seconds"] for r in results if r["noise"] == level), 2, " s")]
                + [fmt(1000 * mean(r["match_seconds"] for r in results if r["noise"] == level) / max(len(kinds), 1), 1, " ms")]
                for level in levels]
        out += ["## Time per step", "", table(["Noise", "Speech to text", "Find answer (per method)"], rows), ""]

    if tts_rows:
        rows = [[t["topic"], t["sentences"], fmt(t["whole_seconds"], 1, " s"), fmt(t["first_seconds"], 1, " s"),
                 fmt(t["whole_seconds"] - t["first_seconds"], 1, " s")] for t in tts_rows]
        out += ["## Voice (F5-TTS)", "",
                "Sentence by sentence, Sky starts speaking when the first sentence is ready instead of the whole answer.", "",
                table(["Answer", "Sentences", "Whole answer", "First sentence", "Starts sooner by"], rows), ""]
    return "\n".join(out) + "\n"


def write_csv(path, results, matchers):
    kinds = list(matchers)
    fields = ["id", "speaker", "language", "topic", "noise", "text", "heard", "detected", "english_heard", "wer", "stt_seconds"]
    for k in kinds:
        fields += [f"{k}_decision", f"{k}_top", f"{k}_score", f"{k}_matched_question", f"{k}_right"]
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for r in results:
            row = {k: r.get(k, "") for k in fields}
            for k in kinds:
                m = r["matches"][k]
                row.update({f"{k}_decision": m["decision"], f"{k}_top": m["top"], f"{k}_score": round(m["score"], 4),
                            f"{k}_matched_question": m["phrasing"], f"{k}_right": m["decision"] == r["topic"]})
            for key in ("wer", "stt_seconds"):
                if isinstance(row.get(key), float):
                    row[key] = round(row[key], 4)
            writer.writerow(row)


# ---------------------------------------------------------------- record mode
def record_questions(rows, speaker, seconds, overwrite=False):
    import sounddevice as sd
    folder = RECORDINGS / speaker if speaker else RECORDINGS
    print(f"Recording {len(rows)} questions into {folder}. Speak naturally, about 30 cm from the microphone.")
    print("Press Enter to record each one, s + Enter to skip it, q + Enter to stop.\n")
    for row in rows:
        path = folder / f"{row['id']}.wav"
        if path.exists() and not overwrite:
            print(f"  {row['id']}: already recorded (use --overwrite to redo)")
            continue
        choice = input(f"[{row['id']}] {LANG_NAMES.get(row['language'], row['language'])}: \"{row['text']}\"  > ").strip().lower()
        if choice == "q":
            break
        if choice == "s":
            continue
        print(f"     recording {seconds:.0f} s... speak now")
        audio = sd.rec(int(seconds * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1, dtype="float32")
        sd.wait()
        write_wav(path, audio.flatten())
        print(f"     saved {path.name}")


# ---------------------------------------------------------------- main
def parse_levels(text):
    levels = []
    for part in text.split(","):
        part = part.strip().lower()
        if part:
            levels.append("clean" if part == "clean" else float(part))
    return levels


def main(argv=None):
    p = argparse.ArgumentParser(description="Evaluate the Sky voice demo.")
    p.add_argument("mode", choices=["text", "record", "run"])
    p.add_argument("--languages", default="en,es,ht", help="which languages to include, e.g. en,es")
    p.add_argument("--matchers", default="tfidf,embedding")
    p.add_argument("--speaker", default="", help="record: your name, so each teammate's recordings stay separate")
    p.add_argument("--seconds", type=float, default=4, help="record: seconds per question")
    p.add_argument("--overwrite", action="store_true", help="record: redo questions already recorded")
    p.add_argument("--snr", default="clean,20,10,5,0", help="run: noise levels in dB ('clean' = none)")
    p.add_argument("--noise", default="babble", help="run: white, babble (other voices), or a WAV file of background noise")
    p.add_argument("--whisper", default=os.getenv("WHISPER_MODEL", "base"))
    p.add_argument("--tts", action="store_true", help="run: also time F5-TTS (the TTS server must be running)")
    args = p.parse_args(argv)

    rows = load_questions(languages=[l.strip() for l in args.languages.split(",") if l.strip()])
    if args.mode == "record":
        record_questions(rows, args.speaker.strip(), args.seconds, args.overwrite)
        return

    matchers, notes = build_matchers([k.strip() for k in args.matchers.split(",") if k.strip()])
    if not matchers:
        raise SystemExit("No matcher could be loaded.")
    out_dir = RESULTS / dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    tts_rows, whisper_info = None, ""

    if args.mode == "text":
        results = evaluate_text(rows, matchers)
    else:
        recordings = find_recordings(rows)
        if not recordings:
            raise SystemExit(f"No recordings found in {RECORDINGS}. Record them first: python evaluate.py record --speaker yourname")
        missing = sorted({r["id"] for r in rows} - {r["id"] for r in recordings})
        if missing:
            notes.append(f"No recording yet for: {', '.join(missing)}.")
        import whisper
        t = time.perf_counter()
        model = whisper.load_model(args.whisper)
        device = getattr(getattr(model, "device", None), "type", "cpu")
        whisper_info = (f"Whisper {args.whisper} on {'the graphics card' if device == 'cuda' else 'the CPU'}, "
                        f"loaded in {time.perf_counter() - t:.1f} s.")
        noise_kind, noise_audio = args.noise, None
        if args.noise not in ("white", "babble"):
            noise_kind, noise_audio = "file", read_wav(args.noise)
        levels = parse_levels(args.snr)
        print(f"Testing {len(recordings)} recordings at {len(levels)} noise levels ({noise_kind} noise)...")
        results = evaluate_audio(recordings, lambda clip: sky.speech_to_text(model, clip), matchers, levels,
                                 noise_kind, noise_audio, save_dir=out_dir)
        notes.append(f"Noise type: {noise_kind}{'' if noise_kind != 'file' else ' (' + args.noise + ')'}.")
        if args.tts:
            faq, _, _ = sky.load_faq(HERE / "faq.json")
            try:
                tts_rows = time_tts([(e["topic"], e["answer_en"]) for e in faq])
            except (requests.RequestException, RuntimeError) as error:
                notes.append(f"Voice timing skipped: {error}")

    write_csv(out_dir / "results.csv", results, matchers)
    summary = summarize(results, matchers, notes, tts_rows, args.mode, whisper_info)
    (out_dir / "summary.md").write_text(summary, encoding="utf-8")
    print(summary)
    print(f"Saved: {out_dir / 'summary.md'} and results.csv")


if __name__ == "__main__":
    main()
