r"""Check Whisper on a clean audio file, on the graphics card in fp16 and fp32.

If fp16 gives nonsense and fp32 gives the right words, the problem is
half precision on this PyTorch + graphics card, not the microphone.

Run from the TTS_STT folder:
  & "..\..\TTS\.venv\Scripts\python.exe" check_whisper.py              (newest WAV from the TTS project)
  & "..\..\TTS\.venv\Scripts\python.exe" check_whisper.py my_file.m4a  (any recording)
"""
import glob
import os
import sys
import time

import torch
import whisper

from sky_voice_demo import ensure_ffmpeg

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = os.getenv("WHISPER_MODEL", "base")


def pick_file():
    if len(sys.argv) > 1:
        return sys.argv[1]
    pattern = os.path.join(HERE, "..", "..", "TTS", "gen_audio", "**", "*.wav")
    files = glob.glob(pattern, recursive=True)
    if not files:
        sys.exit("No WAV found in ..\\..\\TTS\\gen_audio. Pass a file: check_whisper.py <file>")
    return max(files, key=os.path.getmtime)


def run(model, audio, fp16, label):
    started = time.monotonic()
    mel = whisper.log_mel_spectrogram(whisper.pad_or_trim(audio), n_mels=model.dims.n_mels).to(model.device)
    if fp16:
        mel = mel.half()
    _, probs = model.detect_language(mel)
    top = sorted(probs.items(), key=lambda item: item[1], reverse=True)[:3]
    result = model.transcribe(audio, fp16=fp16)
    seconds = time.monotonic() - started
    print(f"\n[{label}] {seconds:.1f} s")
    print("  top languages:", ", ".join(f"{lang} {p:.2f}" for lang, p in top))
    print("  text:", result["text"].strip())


def main():
    path = pick_file()
    print("File:", os.path.abspath(path))
    print("PyTorch", torch.__version__, "| CUDA", torch.version.cuda,
          "| GPU:", torch.cuda.get_device_name(0) if torch.cuda.is_available() else "none")
    ensure_ffmpeg()
    audio = whisper.load_audio(path)
    print(f"Audio: {len(audio) / 16000:.1f} s, peak level {abs(audio).max():.2f} (near 0 means silent)")

    if torch.cuda.is_available():
        gpu = whisper.load_model(MODEL, device="cuda")
        run(gpu, audio, True, f"{MODEL}, graphics card, fp16 (what the demo uses)")
        gpu = whisper.load_model(MODEL, device="cuda")
        run(gpu, audio, False, f"{MODEL}, graphics card, fp32")
        del gpu
        torch.cuda.empty_cache()
    cpu = whisper.load_model(MODEL, device="cpu")
    run(cpu, audio, False, f"{MODEL}, processor (CPU), fp32")


if __name__ == "__main__":
    main()
