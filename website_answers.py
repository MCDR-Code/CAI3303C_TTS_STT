"""
MDC website answers for Sky (phone app, step 3).

Reuses Assignment 1 (Website_Chatbot) without crawling again:
    - the saved FAISS index (IndexFlatIP) and chunks.pkl from website_rag\\index
    - the same embedding model, all-MiniLM-L6-v2 with normalized embeddings,
      so the index score is cosine similarity
    - top 5 chunks, the same "answer only from the website data" prompt,
      and the same Ollama model, qwen2.5:3b

The text comes from chunks.pkl (each chunk has url, type, chunk_id, text). The file
paths saved in documents.json are out of date, so they are not used.

If the best search score is below SKY_WEB_MIN_SCORE, Sky says it doesn't know
instead of asking the language model (which would only guess).
"""
import os
import pickle
import re
import threading
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import requests

HERE = Path(__file__).resolve().parent
# Three places this index can come from, checked in order:
#   1. website_crawler/website_rag/index  -- the crawler bundled in this repo (website_crawler/),
#      so cloning just this repo and running it is enough; no course folder layout needed.
#   2. the course folder layout: ...\CAI3303C_NaturalLang\01_Assignments\Class_Project\TTS_STT,
#      reusing the Assignment 1 crawl instead of crawling again.
#   3. website_rag/index next to this file, if neither of the above applies.
BUNDLED_CRAWLER_INDEX = HERE / "website_crawler" / "website_rag" / "index"
if BUNDLED_CRAWLER_INDEX.is_dir():
    COURSE_INDEX = BUNDLED_CRAWLER_INDEX
elif len(HERE.parents) > 2:
    COURSE_INDEX = (HERE.parents[2] / "03_Development_Environment" / "source_code" / "Website_Chatbot"
                     / "website_rag" / "index")
else:
    COURSE_INDEX = HERE / "website_rag" / "index"
INDEX_DIR = Path(os.getenv("SKY_WEBSITE_INDEX", COURSE_INDEX))
EMBED_MODEL = "all-MiniLM-L6-v2"                 # must match the model that built the index
EMBED_DEVICE = os.getenv("SKY_WEB_EMBED_DEVICE", "cpu")   # small model: keep the graphics card free
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("SKY_OLLAMA_MODEL", "qwen2.5:3b")
OLLAMA_KEEP_ALIVE = os.getenv("SKY_OLLAMA_KEEP_ALIVE", "10m")   # how long Ollama keeps the model in memory
TOP_K = int(os.getenv("SKY_WEB_TOP_K", "5"))
# Below this cosine similarity the closest page is probably about something else.
# check_website.py prints the scores for on-topic and off-topic questions to tune it.
MIN_SCORE = float(os.getenv("SKY_WEB_MIN_SCORE", "0.40"))

NOT_FOUND = "I could not find that information in the website data that was downloaded."
DONT_KNOW = ("I don't know. I couldn't find that on the MDC website pages I have. "
             "Please ask a college staff member.")
NO_LLM = ("I found MDC website pages that look related, but the language model (Ollama) is not "
          "running, so I can't write the answer. The pages are listed below.")

SYSTEM_PROMPT = f"""
You are Sky, Miami Dade College's virtual concierge.

Answer questions ONLY using the supplied website content.

If the answer cannot be found in the supplied website content, say:

"{NOT_FOUND}"

Do not invent facts.

Your answer will be read aloud, so answer in at most three short sentences of plain text:
no lists, no markdown, and no URLs (the app shows the source links).
"""


def page_title(chunk):
    """A readable name for a source: the page title (the text before the site menu) or the file name."""
    url = chunk["url"].rstrip("/")
    if chunk.get("type") == "html":
        title = re.split(r"\s+Skip to ", chunk["text"], maxsplit=1)[0].strip()
        title = re.sub(r"\s*[|\-–]\s*Miami Dade College$", "", title).strip()
        if 3 <= len(title) <= 120:
            return title
    name = url.rsplit("/", 1)[-1] or url
    return re.sub(r"[-_]+", " ", re.sub(r"\.\w+$", "", name)).strip() or url


def clean_answer(text):
    """Plain text for the screen and the voice: no markdown marks, no URLs."""
    text = re.sub(r"https?://[^\s)\]]+", "", text)
    text = re.sub(r"[*_`#>]+", "", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)
    text = re.sub(r"\(\s*\)|\[\s*\]", "", text)
    text = re.sub(r"\s+", " ", text)
    return re.sub(r"\s+([.,;:!?])", r"\1", text).strip()


class WebsiteAnswers:
    """Loads the Assignment 1 index once, then answers questions from it with Ollama."""

    def __init__(self, index_dir=INDEX_DIR, encoder=None, min_score=MIN_SCORE, top_k=TOP_K,
                 ollama_url=OLLAMA_URL, ollama_model=OLLAMA_MODEL):
        self.index_dir = Path(index_dir)
        self.encoder = encoder              # tests pass a small fake encoder
        self.min_score = min_score
        self.top_k = top_k
        self.ollama_url = ollama_url
        self.ollama_model = ollama_model
        self.index = None
        self.chunks = None
        self.titles = {}
        self.state = "not loaded"
        self.error = None
        self.crawled = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------ loading
    def load(self):
        with self._lock:
            if self.state == "ready":
                return self
            index_file = self.index_dir / "website.index"
            chunks_file = self.index_dir / "chunks.pkl"
            if not index_file.is_file() or not chunks_file.is_file():
                self.state = "missing"
                self.error = (f"The Assignment 1 index was not found in {self.index_dir}. "
                              "Set SKY_WEBSITE_INDEX to the website_rag\\index folder.")
                return self
            self.state = "loading"
            try:
                import faiss
                index = faiss.read_index(str(index_file))
                with open(chunks_file, "rb") as f:     # our own file from Assignment 1
                    chunks = pickle.load(f)
                if index.ntotal != len(chunks):
                    raise ValueError(f"the index has {index.ntotal} vectors but chunks.pkl has {len(chunks)} chunks")
                if self.encoder is None:
                    from sentence_transformers import SentenceTransformer
                    self.encoder = SentenceTransformer(EMBED_MODEL, device=EMBED_DEVICE)
                width = self._encode(["test"]).shape[1]
                if width != index.d:
                    raise ValueError(f"the embedding model gives {width} numbers but the index expects {index.d}")
                self.index, self.chunks = index, chunks
                self.titles = {}
                for chunk in chunks:
                    if chunk["url"] not in self.titles or chunk.get("chunk_id") == 0:
                        self.titles[chunk["url"]] = page_title(chunk)
                self.crawled = datetime.fromtimestamp(chunks_file.stat().st_mtime).strftime("%b %d, %Y").replace(" 0", " ")
                self.state, self.error = "ready", None
            except ImportError as error:
                self.state, self.error = "unavailable", f"{error}. Run Setup-Phone.ps1 to install faiss-cpu."
            except Exception as error:
                self.state, self.error = "unavailable", str(error)[:300]
        return self

    def status(self):
        info = {"state": self.state, "error": self.error, "min_score": self.min_score,
                "ollama_model": self.ollama_model}
        if self.state == "ready":
            info.update(chunks=len(self.chunks), pages=len(self.titles), crawled=self.crawled)
        return info

    def ollama_status(self):
        """'ready', 'model missing' (run: ollama pull qwen2.5:3b) or 'offline'."""
        try:
            tags = requests.get(f"{self.ollama_url}/api/tags", timeout=3).json()
        except (requests.RequestException, ValueError):
            return "offline"
        names = {m.get("name", "") for m in tags.get("models", [])}
        return "ready" if self.ollama_model in names or f"{self.ollama_model}:latest" in names else "model missing"

    # ------------------------------------------------------------ search
    def _encode(self, texts):
        vectors = self.encoder.encode(list(texts), normalize_embeddings=True)
        return np.asarray(vectors, dtype="float32")

    def search(self, question):
        scores, ids = self.index.search(self._encode([question]), self.top_k)
        results = []
        for score, i in zip(scores[0], ids[0]):
            if i >= 0:
                results.append(dict(self.chunks[i], score=float(score)))
        return results

    def sources(self, results, limit=3):
        """One entry per page (a page can match with several chunks), best score first."""
        seen, out = set(), []
        for r in results:
            if r["url"] not in seen:
                seen.add(r["url"])
                out.append({"url": r["url"], "title": self.titles.get(r["url"], r["url"]),
                            "type": r.get("type"), "score": round(r["score"], 3)})
        return out[:limit]

    # ------------------------------------------------------------ answer
    def ask_llm(self, question, results):
        context = "\n".join(
            f"\nSOURCE {n}\nURL: {r['url']}\nTYPE: {r.get('type')}\nRELEVANCE: {r['score']:.3f}\n\n{r['text']}\n"
            for n, r in enumerate(results, start=1))
        user_prompt = (f"\nWEBSITE DATA:\n\n{context}\n\n--------------------------------\n\n"
                       f"QUESTION:\n\n{question}\n\nAnswer using only the website data above.\n")
        payload = {
            "model": self.ollama_model,
            "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                         {"role": "user", "content": user_prompt}],
            "stream": False,
            "keep_alive": OLLAMA_KEEP_ALIVE,
            "options": {"temperature": 0.2, "num_ctx": 4096, "num_predict": 220},
        }
        reply = requests.post(f"{self.ollama_url}/api/chat", json=payload, timeout=120)
        reply.raise_for_status()
        return reply.json()["message"]["content"]

    def answer(self, question):
        """Returns a dict: found, answer, reason, sources, top_score, threshold, seconds."""
        started = time.monotonic()
        if self.state == "not loaded":
            self.load()
        result = {"found": False, "answer": DONT_KNOW, "sources": [], "top_score": None,
                  "threshold": self.min_score, "website": self.state}
        if self.state != "ready":
            result["reason"] = "website search is still loading" if self.state == "loading" else \
                f"website search is not available ({self.error or self.state})"
            return result
        results = self.search(question)
        top = results[0]["score"] if results else 0.0
        result.update(top_score=round(top, 3), sources=self.sources(results), search_seconds=round(time.monotonic() - started, 3))
        if top < self.min_score:
            result["reason"] = f"closest page scored {top:.2f}, below {self.min_score:.2f}"
            return result
        try:
            text = self.ask_llm(question, results)
        except (requests.RequestException, KeyError, ValueError) as error:
            result.update(answer=NO_LLM, reason=f"Ollama did not answer ({str(error)[:200]})", ollama="offline")
            return result
        text = clean_answer(text)
        result["llm_seconds"] = round(time.monotonic() - started - result["search_seconds"], 3)
        if not text or "could not find that information" in text.lower():
            result["reason"] = "the pages found do not contain the answer"
            return result
        result.update(found=True, answer=text, reason="answered from the website pages")
        return result
