"""
Sky phone app: an installable web app (PWA) served by the Sky server.

The phone only shows the page, records audio and plays audio. Everything heavy
runs on this computer:

    Ask Sky     FAQ first (the matcher the desktop demo uses). If the FAQ has no
                answer, the MDC website search from Assignment 1 + Ollama answers,
                with the source pages, or Sky says it doesn't know.
    Translate   Into English: Whisper (the same model, task "translate").
                Out of English: NLLB + Spanish / Haitian Creole voices, loaded only
                when this tab needs them (translator.py).

Pages and files:  /app  /manifest.webmanifest  /sw.js  /phone/icons/...
API:              /phone/status  /phone/ask  /phone/to_english  /phone/from_english  /phone/speak
"""
import json
import threading
import time
from pathlib import Path

import requests
from flask import Blueprint, Response, jsonify, request, send_from_directory

from translator import LANGUAGES, Translator
from website_answers import DONT_KNOW, WebsiteAnswers

HERE = Path(__file__).resolve().parent
PHONE_DIR = HERE / "phone"
# The browser fetches these before it has the key (install banner, icons).
PUBLIC_PATHS = {"/manifest.webmanifest", "/sw.js"}

phone = Blueprint("phone", __name__)
website = WebsiteAnswers()
translator = Translator()
hooks = {}
LANGUAGE_NAMES = {"en": "English", "es": "Spanish", "ht": "Haitian Creole", "fr": "French", "pt": "Portuguese",
                  "zh": "Chinese", "ru": "Russian", "ar": "Arabic", "it": "Italian", "de": "German",
                  "ja": "Japanese", "ko": "Korean", "vi": "Vietnamese", "hi": "Hindi"}


def init_phone(app, answer_question, transcribe_upload, problem, whisper_loaded,
               access_key, has_key, tts_url, whisper_model):
    """Connect the phone app to the Sky server's FAQ answer, Whisper and access key."""
    hooks.update(answer_question=answer_question, transcribe_upload=transcribe_upload,
                 problem=problem, whisper_loaded=whisper_loaded, access_key=access_key,
                 has_key=has_key, tts_url=tts_url, whisper_model=whisper_model)
    app.register_blueprint(phone)


def start_background_loading():
    """Load the website index once, in the background, when the server starts."""
    threading.Thread(target=website.load, daemon=True).start()


def no_cache(response):
    response.headers["Cache-Control"] = "no-cache"
    return response


def locked_page():
    return ("<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
            "<title>Sky</title><body style='font:17px system-ui;padding:32px;color:#183044'>"
            "<h1 style='color:#135da4'>Sky</h1><p>This Sky server needs its access key.</p>"
            "<p>Open the link that <b>Start-Phone.ps1</b> printed on the computer, or scan its QR code.</p>")


def language_name(code):
    return LANGUAGE_NAMES.get(code, code)


# ------------------------------------------------------------------ app files
@phone.get("/app")
def app_page():
    return no_cache(send_from_directory(PHONE_DIR, "index.html"))


@phone.get("/sw.js")
def service_worker():
    response = send_from_directory(PHONE_DIR, "sw.js", mimetype="text/javascript")
    response.headers["Service-Worker-Allowed"] = "/"
    return no_cache(response)


@phone.get("/manifest.webmanifest")
def manifest():
    # When the request carries the key (cookie), the home-screen icon opens with it,
    # so the installed app keeps working (iPhone home-screen apps don't share Safari's cookies).
    start = "/app"
    if hooks["access_key"] and hooks["has_key"]():
        start = f"/app?key={hooks['access_key']}"
    data = {
        "name": "Sky · MDC virtual concierge",
        "short_name": "Sky",
        "description": "Ask Sky and translate, running on the Sky server.",
        "id": "/app",
        "start_url": start,
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#f3f7fa",
        "theme_color": "#135da4",
        "icons": [
            {"src": "/phone/icons/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/phone/icons/icon-512.png", "sizes": "512x512", "type": "image/png"},
            {"src": "/phone/icons/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }
    return no_cache(Response(json.dumps(data), mimetype="application/manifest+json"))


@phone.get("/phone/icons/<path:name>")
def icons(name):
    return send_from_directory(PHONE_DIR / "icons", name, max_age=86400)


# ------------------------------------------------------------------ status
@phone.get("/phone/status")
def status():
    try:
        tts = requests.get(f"{hooks['tts_url']}/health", timeout=3).json().get("status", "unknown")
    except (requests.RequestException, ValueError, AttributeError):
        tts = "offline"
    return jsonify(
        server="running",
        whisper={"model": hooks["whisper_model"], "loaded": bool(hooks["whisper_loaded"]())},
        tts=tts,
        website=website.status(),
        ollama=website.ollama_status(),
        translate=translator.status(),
    )


# ------------------------------------------------------------------ helpers
def heard_from_request():
    """(question, language, english, transcribe_seconds) from JSON text or an uploaded recording."""
    if request.files:
        started = time.monotonic()
        question, lang, english = hooks["transcribe_upload"](request.files.get("file"))
        return question, lang, english, round(time.monotonic() - started, 3)
    payload = request.get_json(silent=True)
    text = payload.get("text") if isinstance(payload, dict) else None
    if not isinstance(text, str) or not text.strip() or len(text) > 2000:
        raise hooks["problem"]("Type a question between 1 and 2000 characters, or record one.")
    return text.strip(), "en", text.strip(), None


def field(name):
    payload = request.get_json(silent=True) if request.is_json else None
    value = payload.get(name) if isinstance(payload, dict) else request.form.get(name)
    return value.strip() if isinstance(value, str) else ""


def handle_problems(view):
    def wrapper(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except hooks["problem"] as problem:
            return jsonify(error=str(problem)), problem.status
    wrapper.__name__ = view.__name__
    return wrapper


# ------------------------------------------------------------------ Ask Sky
def ask_sky(question, english, heard, reply=None):
    """FAQ first; questions the FAQ can't answer go to the MDC website search + Ollama.

    The FAQ can answer back in Spanish (we wrote those answers ourselves) or, through NLLB,
    any other language Sky supports (translator.LANGUAGES) — pass reply to ask for a specific
    language instead of the one Whisper heard. Website answers are generated fresh by Ollama
    from the crawled pages and always come back in English; we do not translate those yet.
    """
    started = time.monotonic()
    target_lang = reply if reply else (heard if heard in LANGUAGES else "en")
    faq_answer_lang = "es" if target_lang == "es" else "en"
    faq = hooks["answer_question"](question, english, heard, answer_lang=faq_answer_lang)
    result = {"question": question, "english": english, "spoken_language": heard,
              "spoken_language_name": language_name(heard),
              "faq": {"matched": faq["matched"], "score": faq["score"], "threshold": faq["threshold"],
                      "matcher": faq["matcher_label"]}}

    answer_language, translated_by, translation_error, answer_english = "en", None, None, None

    if not faq["fallback"]:
        result.update(source="faq", topic=faq.get("topic"), sources=[])
        answer_text = faq["answer"]
        if target_lang == "es" and faq_answer_lang == "es":
            answer_language, translated_by = "es", "FAQ (written in Spanish)"
        elif target_lang in LANGUAGES:
            answer_english = answer_text   # faq_answer_lang was "en" here, so this is the English FAQ answer
            try:
                answer_text = translator.translate(answer_english, target_lang)
                answer_language, translated_by = target_lang, "NLLB"
            except Exception as error:
                translation_error = str(error)[:300]
                answer_text, answer_language = answer_english, "en"
        result["answer"] = answer_text
    else:
        web = website.answer(english)
        # Pages are shown when they back the answer (or Ollama was offline), not when nothing matched.
        result.update(source="website" if web["found"] else "none", answer=web["answer"],
                      sources=web["sources"] if web["answer"] != DONT_KNOW else [], website=web)

    result["answer_language"] = answer_language
    result["answer_language_name"] = language_name(answer_language)
    if translated_by:
        result["translated_by"] = translated_by
    if translation_error:
        result["translation_error"] = translation_error
    if answer_english is not None:
        result["answer_english"] = answer_english
    result["answer_seconds"] = round(time.monotonic() - started, 3)
    return result


@phone.post("/phone/ask")
@handle_problems
def ask():
    question, heard, english, transcribe_seconds = heard_from_request()
    reply = field("reply") or None
    if reply == "auto":
        reply = None   # the Settings page's default: use whatever language was heard
    elif reply and reply != "en" and reply not in LANGUAGES:
        raise hooks["problem"]("Choose English, Spanish (es), or Haitian Creole (ht) to reply in.")
    result = ask_sky(question, english, heard, reply=reply)
    result["transcribe_seconds"] = transcribe_seconds
    return jsonify(result)


# ------------------------------------------------------------------ Translate into English
@phone.post("/phone/to_english")
@handle_problems
def to_english():
    """Speak in any language: Whisper writes what was said and translates it to English."""
    if not request.files:
        raise hooks["problem"]("Record or upload what to translate.")
    heard, lang, english, seconds = heard_from_request()
    return jsonify(heard=heard, language=lang, language_name=language_name(lang),
                   english=english, already_english=lang == "en", seconds=seconds)


# ------------------------------------------------------------------ Translate out of English
@phone.post("/phone/from_english")
@handle_problems
def from_english():
    """English (typed, or spoken and transcribed by Whisper) -> NLLB -> Spanish or Haitian Creole."""
    target = field("target") or request.args.get("target", "")
    if target not in LANGUAGES:
        raise hooks["problem"]("Choose Spanish (es) or Haitian Creole (ht).")
    english, spoken = None, None
    if request.files:
        heard, lang, english, _ = heard_from_request()
        spoken = {"heard": heard, "language": lang, "language_name": language_name(lang)}
    else:
        english = field("text")
        if not english or len(english) > 2000:
            raise hooks["problem"]("Type English text between 1 and 2000 characters.")
    started = time.monotonic()
    was_loaded = translator.status()["translation"] != "not loaded"
    try:
        translation = translator.translate(english, target)
    except ImportError as error:
        raise hooks["problem"](f"Translation needs the transformers package ({error}). Run Setup-Phone.ps1.", 503)
    except Exception as error:
        raise hooks["problem"](f"Translation failed: {str(error)[:300]}", 500)
    return jsonify(english=english, spoken=spoken, target=target, target_name=LANGUAGES[target]["name"],
                   translation=translation, seconds=round(time.monotonic() - started, 3),
                   loaded_now=not was_loaded)


@phone.post("/phone/speak")
@handle_problems
def speak():
    """Read Spanish or Haitian Creole text with its MMS voice (loaded on first use)."""
    target, text = field("target"), field("text")
    if target not in LANGUAGES:
        raise hooks["problem"]("Choose Spanish (es) or Haitian Creole (ht).")
    if not text or len(text) > 2000:
        raise hooks["problem"]("Send text between 1 and 2000 characters.")
    try:
        audio = translator.speak(text, target)
    except ImportError as error:
        raise hooks["problem"](f"The voices need the transformers package ({error}). Run Setup-Phone.ps1.", 503)
    except Exception as error:
        raise hooks["problem"](f"The {LANGUAGES[target]['name']} voice failed: {str(error)[:300]}", 500)
    response = Response(audio, mimetype="audio/wav")
    response.headers["X-Sky-Source"] = "mms"
    return response


@phone.post("/phone/unload")
def unload():
    """Free the translation model and voices now instead of waiting for the idle timer."""
    translator.unload()
    return jsonify(translate=translator.status())
