# -*- coding: utf-8 -*-
"""
Local Windows website RAG chatbot.

Objective:  This program crawls a website indicated by a global variable,
            downloads readable pages/documents, builds a
            local FAISS search index, and answers questions using a local Ollama model.
"""

from __future__ import annotations

import importlib.util
import json
import os
import pickle
import platform
import re
import shutil
import subprocess
import sys
import time
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import urldefrag, urljoin, urlparse


# ============================================================
# GLOBAL CONFIGURATION
# ============================================================

START_URL = "https://www.mdc.edu/"
OLLAMA_BASE = "http://127.0.0.1:11434/api"
MODEL = "qwen2.5:3b"

MAX_PAGES = 10000
CRAWL_DELAY = 0.5
REQUEST_TIMEOUT = 60
SHOW_CRAWL_URLS = False

# Use saved local crawl/index data when it already exists.
# If saved data is missing, the program downloads and builds it.
USE_EXISTING_LOCAL_DATA = True

# True:  ask questions only, using the saved local index (a question box opens
#        for each question). This mode never crawls, downloads, or rebuilds data.
# False: batch mode. Crawl and build the index if needed, then exit without
#        opening the question box, so nothing is left waiting.
RUN_INTERACTIVE_ONLY = True

# When this is True, changing START_URL or MAX_PAGES causes the crawl/index
# to rebuild the next time RUN_INTERACTIVE_ONLY is False.
REBUILD_WHEN_CRAWL_SETTINGS_CHANGE = True

# Change this to True when you want to delete the local crawl/index data
# and download/build everything again from START_URL.
DOWNLOAD_EVERYTHING_AGAIN = False

# Some Windows editors/debuggers hide console input as if it were a password.
# Keep this True if your questions do not show while typing.
USE_POPUP_QUESTION_BOX = True


# ============================================================
# LOCAL DIRECTORIES
# ============================================================

BASE_DIR = Path(__file__).resolve().parent / "website_rag"
RAW_DIR = BASE_DIR / "raw"
TEXT_DIR = BASE_DIR / "text"
INDEX_DIR = BASE_DIR / "index"
DOCUMENTS_FILE = INDEX_DIR / "documents.json"
INDEX_FILE = INDEX_DIR / "website.index"
CHUNKS_FILE = INDEX_DIR / "chunks.pkl"


# ============================================================
# REQUIRED SOFTWARE
# ============================================================

REQUIRED_PACKAGES = {
    "requests": "requests",
    "bs4": "beautifulsoup4",
    "lxml": "lxml",
    "pypdf": "pypdf",
    "pandas": "pandas",
    "openpyxl": "openpyxl",
    "xlrd": "xlrd",
    "faiss": "faiss-cpu",
    "sentence_transformers": "sentence-transformers",
    "tqdm": "tqdm",
    "numpy": "numpy",
}


def install_python_packages() -> None:
    """Install missing Python packages before importing them."""
    for import_name, package_name in REQUIRED_PACKAGES.items():
        if importlib.util.find_spec(import_name) is not None:
            continue

        print(f"Installing missing Python package: {package_name}")

        try:
            subprocess.check_call(
                [sys.executable, "-m", "pip", "install", package_name]
            )
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(
                "\nCould not install a required Python package.\n\n"
                f"Package: {package_name}\n\n"
                "Install it manually, then run this program again:\n\n"
                f"    python -m pip install {package_name}\n"
            ) from exc


install_python_packages()

faiss = importlib.import_module("faiss")
np = importlib.import_module("numpy")
pd = importlib.import_module("pandas")
requests = importlib.import_module("requests")
BeautifulSoup = importlib.import_module("bs4").BeautifulSoup
PdfReader = importlib.import_module("pypdf").PdfReader
SentenceTransformer = importlib.import_module(
    "sentence_transformers"
).SentenceTransformer


# ============================================================
# CRAWLER SETTINGS
# ============================================================

USER_AGENT = (
    "Mozilla/5.0 "
    "(compatible; LocalWebsiteRAG/1.0; educational research crawler)"
)

DOCUMENT_EXTENSIONS = {
    ".pdf",
    ".txt",
    ".csv",
    ".xlsx",
    ".xls",
}


def create_directories() -> None:
    for directory in [BASE_DIR, RAW_DIR, TEXT_DIR, INDEX_DIR]:
        directory.mkdir(parents=True, exist_ok=True)

    print("Project directory:", BASE_DIR)
    print("Downloaded data and indexes will stay on this computer.")


def clear_local_data() -> None:
    for directory in [RAW_DIR, TEXT_DIR, INDEX_DIR]:
        if directory.exists():
            shutil.rmtree(directory)
        directory.mkdir(parents=True, exist_ok=True)

    print("Local website data was cleared. The site will be downloaded again.")


def save_crawl_manifest(
    documents: list[dict[str, str]],
    visited_count: int,
    queue_count: int,
) -> None:
    manifest = {
        "start_url": START_URL,
        "model": MODEL,
        "max_pages": MAX_PAGES,
        "visited_count": visited_count,
        "queue_count": queue_count,
        "documents": documents,
    }

    DOCUMENTS_FILE.write_text(
        json.dumps(manifest, indent=2),
        encoding="utf-8",
    )


def load_crawl_manifest() -> tuple[list[dict[str, str]], int, int] | None:
    if not DOCUMENTS_FILE.exists():
        return None

    try:
        manifest = json.loads(DOCUMENTS_FILE.read_text(encoding="utf-8"))
        documents = manifest.get("documents", [])

        if not documents:
            return None

        missing_files = [
            document["path"]
            for document in documents
            if not Path(document["path"]).exists()
        ]

        if missing_files:
            print("Saved crawl data is incomplete. The website will be downloaded again.")
            return None

        return (
            documents,
            int(manifest.get("visited_count", len(documents))),
            int(manifest.get("queue_count", 0)),
        )
    except Exception as exc:
        print("Could not read saved crawl data:", exc)
        return None


def saved_index_exists() -> bool:
    return INDEX_FILE.exists() and CHUNKS_FILE.exists()


def crawl_settings_changed() -> bool:
    if not DOCUMENTS_FILE.exists():
        return False

    try:
        manifest = json.loads(DOCUMENTS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return False

    return (
        manifest.get("start_url") != START_URL
        or int(manifest.get("max_pages", MAX_PAGES)) != MAX_PAGES
    )


def load_vector_index() -> tuple[faiss.IndexFlatIP, list[dict[str, Any]]]:
    index = faiss.read_index(str(INDEX_FILE))

    with open(CHUNKS_FILE, "rb") as file:
        chunks = pickle.load(file)

    print(f"Loaded saved vector index with {index.ntotal} chunks.")
    return index, chunks


def ollama_url(path: str) -> str:
    return f"{OLLAMA_BASE.rstrip('/')}/{path.lstrip('/')}"


def ollama_api_is_running() -> bool:
    try:
        response = requests.get(ollama_url("tags"), timeout=5)
        return response.status_code == 200
    except requests.RequestException:
        return False


def find_ollama_command() -> str | None:
    command = shutil.which("ollama")

    if command:
        return command

    possible_paths = []

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        possible_paths.append(Path(local_app_data) / "Programs" / "Ollama" / "ollama.exe")

    possible_paths.append(Path.home() / "AppData" / "Local" / "Programs" / "Ollama" / "ollama.exe")

    for path in possible_paths:
        if path.exists():
            return str(path)

    return None


def install_ollama_on_windows() -> None:
    if platform.system().lower() != "windows":
        raise RuntimeError(
            "\nOllama was not found.\n\n"
            "Install Ollama manually before running this program again:\n"
            "https://ollama.com/download\n"
        )

    print("Ollama was not found.")
    print("Attempting to install Ollama for Windows...")

    try:
        subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                "irm https://ollama.com/install.ps1 | iex",
            ],
            check=True,
        )
    except Exception as exc:
        raise RuntimeError(
            "\nAutomatic Ollama installation failed.\n\n"
            "Please download and install Ollama for Windows before running "
            "this program again:\n"
            "https://ollama.com/download/windows\n"
        ) from exc

    time.sleep(3)

    if find_ollama_command() is None:
        raise RuntimeError(
            "\nOllama appears to have been installed, but the 'ollama' command "
            "is not available in this terminal yet.\n\n"
            "Close this terminal, open a new one, and run the program again.\n"
        )

    print("Ollama installed successfully.")


def start_ollama_if_needed() -> subprocess.Popen | None:
    if ollama_api_is_running():
        print("Ollama is already running.")
        return None

    ollama_command = find_ollama_command()

    if ollama_command is None:
        install_ollama_on_windows()
        ollama_command = find_ollama_command()

    if ollama_command is None:
        raise RuntimeError(
            "\nOllama could not be found after installation.\n\n"
            "Please download and install Ollama for Windows, then run this "
            "program again:\n"
            "https://ollama.com/download/windows\n"
        )

    print("Starting Ollama...")
    process = subprocess.Popen(
        [ollama_command, "serve"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    for _ in range(30):
        if ollama_api_is_running():
            print("Ollama is running.")
            return process
        time.sleep(1)

    raise RuntimeError(
        "\nOllama was found, but the local API did not start.\n\n"
        "Open Ollama from the Windows Start menu or run this in a terminal:\n\n"
        "    ollama serve\n\n"
        "Then run this program again.\n"
    )


def installed_ollama_models() -> set[str]:
    response = requests.get(ollama_url("tags"), timeout=REQUEST_TIMEOUT)
    response.raise_for_status()

    models = response.json().get("models", [])
    names = set()

    for model in models:
        name = model.get("name")
        model_id = model.get("model")
        if name:
            names.add(name)
        if model_id:
            names.add(model_id)

    return names


def ensure_ollama_model() -> None:
    model_names = installed_ollama_models()

    if MODEL in model_names:
        print(f"{MODEL} is ready.")
        return

    print(f"Downloading {MODEL}. This can take a while the first time...")

    response = requests.post(
        ollama_url("pull"),
        json={"name": MODEL, "stream": False},
        timeout=None,
    )
    response.raise_for_status()

    print(f"{MODEL} is ready.")


def ensure_ollama_ready() -> subprocess.Popen | None:
    process = start_ollama_if_needed()
    ensure_ollama_model()
    return process


def normalize_url(url: str) -> str:
    url, _ = urldefrag(url)
    return url.rstrip("/")


def plain_domain(url_or_domain: str) -> str:
    domain = urlparse(url_or_domain).netloc or url_or_domain
    domain = domain.lower()

    if domain.startswith("www."):
        domain = domain[4:]

    return domain


def is_same_domain(url: str, base_domain: str) -> bool:
    return plain_domain(url) == plain_domain(base_domain)


def get_extension(url: str) -> str:
    path = urlparse(url).path.lower()
    match = re.search(r"(\.[a-z0-9]+)$", path)
    return match.group(1) if match else ""


def is_document(url: str) -> bool:
    return get_extension(url) in DOCUMENT_EXTENSIONS


def safe_filename(url: str, existing_names: set[str]) -> str:
    parsed = urlparse(url)
    name = Path(parsed.path).name or "index.html"
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)

    if name in existing_names:
        stem = Path(name).stem
        suffix = Path(name).suffix
        counter = 2

        while f"{stem}_{counter}{suffix}" in existing_names:
            counter += 1

        name = f"{stem}_{counter}{suffix}"

    existing_names.add(name)
    return name


def make_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})
    return session


def save_download(
    url: str,
    response: requests.Response,
    document_type: str,
    existing_names: set[str],
) -> dict[str, str]:
    filename = safe_filename(url, existing_names)

    if document_type == "pdf" and not filename.lower().endswith(".pdf"):
        filename += ".pdf"

    output = RAW_DIR / filename
    output.write_bytes(response.content)

    return {
        "url": url,
        "path": str(output),
        "type": document_type,
    }


def crawl_website(
    start_url: str,
    max_pages: int = 100,
    delay: float = 0.5,
) -> tuple[list[dict[str, str]], int, int]:
    start_url = normalize_url(start_url)
    parsed = urlparse(start_url)

    if parsed.scheme not in ("http", "https"):
        raise ValueError("START_URL must begin with http:// or https://")

    base_domain = parsed.netloc.lower()
    queue = deque([start_url])
    queued = {start_url}
    visited = set()
    downloaded = []
    existing_names = set()
    session = make_session()

    while queue and len(visited) < max_pages:
        url = queue.popleft()

        if url in visited or not is_same_domain(url, base_domain):
            continue

        visited.add(url)

        if SHOW_CRAWL_URLS:
            print(f"[{len(visited)}/{max_pages}] {url}")

        try:
            response = session.get(
                url,
                timeout=REQUEST_TIMEOUT,
                allow_redirects=True,
            )
            response.raise_for_status()
        except Exception as exc:
            print("  ERROR:", exc)
            continue

        content_type = response.headers.get("Content-Type", "").lower()
        extension = get_extension(url)

        if "application/pdf" in content_type or extension == ".pdf":
            downloaded.append(save_download(url, response, "pdf", existing_names))
            print("  Downloaded PDF")
            continue

        if "text/plain" in content_type or extension == ".txt":
            downloaded.append(save_download(url, response, "txt", existing_names))
            print("  Downloaded text")
            continue

        if "text/csv" in content_type or extension == ".csv":
            downloaded.append(save_download(url, response, "csv", existing_names))
            print("  Downloaded CSV")
            continue

        if extension in {".xlsx", ".xls"}:
            downloaded.append(
                save_download(url, response, "spreadsheet", existing_names)
            )
            print("  Downloaded spreadsheet")
            continue

        if "text/html" not in content_type:
            continue

        html_name = safe_filename(url, existing_names)
        if Path(html_name).suffix.lower() not in {".html", ".htm"}:
            html_name = f"{html_name}.html"

        html_file = RAW_DIR / html_name
        html_file.write_bytes(response.content)

        downloaded.append(
            {
                "url": url,
                "path": str(html_file),
                "type": "html",
            }
        )

        soup = BeautifulSoup(response.text, "lxml")

        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()

        for link in soup.find_all("a", href=True):
            next_url = normalize_url(urljoin(url, link["href"]))

            if not is_same_domain(next_url, base_domain):
                continue

            if next_url not in visited and next_url not in queued:
                queued.add(next_url)
                queue.append(next_url)

        time.sleep(delay)

    return downloaded, len(visited), len(queued - visited)


def extract_pdf(path: Path) -> str:
    reader = PdfReader(path)
    pages = []

    for page in reader.pages:
        try:
            text = page.extract_text()
            if text:
                pages.append(text)
        except Exception as exc:
            print("PDF page error:", exc)

    return "\n".join(pages)


def extract_html(path: Path) -> str:
    html = path.read_text(encoding="utf-8", errors="ignore")
    soup = BeautifulSoup(html, "lxml")

    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()

    return soup.get_text(separator=" ", strip=True)


def extract_text_file(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="ignore")


def extract_csv(path: Path) -> str:
    dataframe = pd.read_csv(path, dtype=str, on_bad_lines="skip")
    return dataframe.fillna("").to_string(index=False)


def extract_spreadsheet(path: Path) -> str:
    workbook = pd.ExcelFile(path)
    output = []

    for sheet in workbook.sheet_names:
        dataframe = pd.read_excel(path, sheet_name=sheet, dtype=str)

        output.append(f"\n--- SHEET: {sheet} ---\n")
        output.append(dataframe.fillna("").to_string(index=False))

    return "\n".join(output)


def extract_document(item: dict[str, str]) -> str:
    path = Path(item["path"])
    document_type = item["type"]

    try:
        if document_type == "pdf":
            return extract_pdf(path)
        if document_type == "html":
            return extract_html(path)
        if document_type == "txt":
            return extract_text_file(path)
        if document_type == "csv":
            return extract_csv(path)
        if document_type == "spreadsheet":
            return extract_spreadsheet(path)
    except Exception as exc:
        print(f"Could not extract {path}: {exc}")

    return ""


def build_text_corpus(documents: list[dict[str, str]]) -> list[dict[str, str]]:
    corpus = []

    for number, document in enumerate(documents):
        print(f"Extracting {number + 1}/{len(documents)}: {document['url']}")

        text = extract_document(document)

        if not text.strip():
            continue

        output_file = TEXT_DIR / f"document_{number:05d}.txt"
        output_file.write_text(
            f"URL: {document['url']}\n"
            f"TYPE: {document['type']}\n\n"
            f"{text}",
            encoding="utf-8",
        )

        corpus.append(
            {
                "url": document["url"],
                "type": document["type"],
                "text": text,
            }
        )

    return corpus


def build_chunks(
    corpus: list[dict[str, str]],
    chunk_size: int = 800,
    chunk_overlap: int = 100,
) -> list[dict[str, Any]]:
    chunks = []

    if chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap must be smaller than chunk_size")

    for document in corpus:
        text = document["text"]

        if not text.strip():
            continue

        start = 0
        chunk_id = 0

        while start < len(text):
            end = start + chunk_size
            chunk_text = text[start:end].strip()

            if chunk_text:
                chunks.append(
                    {
                        "url": document["url"],
                        "type": document["type"],
                        "chunk_id": chunk_id,
                        "text": chunk_text,
                    }
                )
                chunk_id += 1

            start += chunk_size - chunk_overlap

    return chunks


def load_embedding_model() -> SentenceTransformer:
    print("Loading embedding model...")
    embedding_model = SentenceTransformer("all-MiniLM-L6-v2")
    print("Embedding model ready.")
    return embedding_model


def build_vector_index(
    chunks: list[dict[str, Any]],
    embedding_model: SentenceTransformer,
) -> tuple[faiss.IndexFlatIP, list[dict[str, Any]]]:
    texts = [chunk["text"] for chunk in chunks]

    if not texts:
        raise RuntimeError("No text chunks were created, so the index cannot be built.")

    print(f"Creating embeddings for {len(texts)} chunks...")

    embeddings = embedding_model.encode(
        texts,
        show_progress_bar=True,
        normalize_embeddings=True,
    )

    embeddings = np.asarray(embeddings, dtype="float32")
    dimension = embeddings.shape[1]

    index = faiss.IndexFlatIP(dimension)
    index.add(embeddings)

    faiss.write_index(index, str(INDEX_FILE))

    with open(CHUNKS_FILE, "wb") as file:
        pickle.dump(chunks, file)

    print(f"Vector index contains {index.ntotal} chunks.")

    return index, chunks


def search_website(
    question: str,
    index: faiss.IndexFlatIP,
    chunks: list[dict[str, Any]],
    embedding_model: SentenceTransformer,
    top_k: int = 5,
) -> list[dict[str, Any]]:
    query_embedding = embedding_model.encode(
        [question],
        normalize_embeddings=True,
    )
    query_embedding = np.asarray(query_embedding, dtype="float32")

    scores, indices = index.search(query_embedding, top_k)

    results = []

    for score, index_number in zip(scores[0], indices[0]):
        if index_number < 0:
            continue

        result = chunks[index_number].copy()
        result["score"] = float(score)
        results.append(result)

    return results


def ask_llm(question: str, context: str) -> str:
    system_prompt = """
You are a website research assistant.

Answer questions ONLY using the supplied website content.

If the answer cannot be found in the supplied website content, say:

"I could not find that information in the website data that was downloaded."

Do not invent facts.

When possible, mention the source URL associated with the information.
"""

    user_prompt = f"""
WEBSITE DATA:

{context}

--------------------------------

QUESTION:

{question}

Answer using only the website data above.
"""

    payload = {
        "model": MODEL,
        "messages": [
            {
                "role": "system",
                "content": system_prompt,
            },
            {
                "role": "user",
                "content": user_prompt,
            },
        ],
        "stream": False,
    }

    response = requests.post(
        ollama_url("chat"),
        json=payload,
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()

    data = response.json()
    return data["message"]["content"]


def answer_question(
    question: str,
    index: faiss.IndexFlatIP,
    chunks: list[dict[str, Any]],
    embedding_model: SentenceTransformer,
    top_k: int = 5,
) -> str:
    results = search_website(
        question,
        index,
        chunks,
        embedding_model,
        top_k=top_k,
    )

    context_parts = []

    for number, result in enumerate(results, start=1):
        context_parts.append(
            f"""
SOURCE {number}
URL: {result['url']}
TYPE: {result['type']}
RELEVANCE: {result['score']:.3f}

{result['text']}
"""
        )

    context = "\n".join(context_parts)
    answer = ask_llm(question, context)

    print("\n" + "=" * 80)
    print("ANSWER")
    print("=" * 80)
    print(answer)

    print("\n" + "-" * 80)
    print("SOURCES USED")
    print("-" * 80)

    for result in results:
        print(f"{result['score']:.3f} {result['url']}")

    print("=" * 80)
    return answer


def print_crawl_summary(
    documents: list[dict[str, str]],
    visited_count: int,
    queue_count: int,
) -> None:
    print()
    print("=" * 80)
    print("CRAWL SUMMARY")
    print("=" * 80)
    print("URLs visited:", visited_count)
    print("Documents/pages downloaded:", len(documents))
    print("URLs discovered but not visited:", queue_count)

    for document in documents[:20]:
        print(document["type"], document["url"])


def read_user_question() -> str:
    if USE_POPUP_QUESTION_BOX:
        try:
            import tkinter as tk
            from tkinter import simpledialog

            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            question = simpledialog.askstring(
                "Local Website AI Assistant",
                "Ask a question about the website.\n\nType quit or exit to stop:",
                parent=root,
            )
            root.destroy()

            if question is None:
                return "quit"

            print("\nYou:", question)
            return question.strip()

        except Exception as exc:
            print("Popup question box is unavailable:", exc)
            print("Using console input instead.")

    return input("\nYou: ").strip()


def interactive_loop(
    index: faiss.IndexFlatIP,
    chunks: list[dict[str, Any]],
    embedding_model: SentenceTransformer,
) -> None:
    print("=" * 80)
    print("LOCAL WEBSITE AI ASSISTANT")
    print("=" * 80)
    print("Website:", START_URL)
    print("Model:", MODEL)
    print()
    print("Ask questions about the website.")
    print("Type 'quit' or 'exit' to stop.")
    if USE_POPUP_QUESTION_BOX:
        print("A small question box will open for each question.")
    print()

    while True:
        question = read_user_question()

        if question.lower() in {"quit", "exit", "q"}:
            print("Goodbye!")
            break

        if not question:
            continue

        try:
            answer_question(question, index, chunks, embedding_model)
        except Exception as exc:
            print("\nERROR:", exc)


def main() -> None:
    create_directories()

    if DOWNLOAD_EVERYTHING_AGAIN:
        clear_local_data()

    if RUN_INTERACTIVE_ONLY:
        ensure_ollama_ready()
        if not saved_index_exists():
            raise RuntimeError(
                "\nRUN_INTERACTIVE_ONLY is True, but no saved website index was found.\n\n"
                "To build the data first, set:\n\n"
                "    RUN_INTERACTIVE_ONLY = False\n\n"
                "Then run the program once. After the index is built, set it back "
                "to True for Q&A-only runs.\n"
            )

        index, chunks = load_vector_index()
        embedding_model = load_embedding_model()
        interactive_loop(index, chunks, embedding_model)
        return

    settings_changed = (
        REBUILD_WHEN_CRAWL_SETTINGS_CHANGE
        and not DOWNLOAD_EVERYTHING_AGAIN
        and crawl_settings_changed()
    )

    if settings_changed:
        print("START_URL or MAX_PAGES changed. The website data will be rebuilt.")
        clear_local_data()

    if (
        USE_EXISTING_LOCAL_DATA
        and not DOWNLOAD_EVERYTHING_AGAIN
        and not settings_changed
        and saved_index_exists()
    ):
        print("The saved website index is already up to date. Nothing to rebuild.")
        print("Set RUN_INTERACTIVE_ONLY = True to ask questions.")
        return

    saved_crawl = None

    if USE_EXISTING_LOCAL_DATA and not DOWNLOAD_EVERYTHING_AGAIN and not settings_changed:
        saved_crawl = load_crawl_manifest()

    if saved_crawl:
        documents, visited_count, queue_count = saved_crawl
        print("Using saved downloaded website files.")
    else:
        documents, visited_count, queue_count = crawl_website(
            START_URL,
            max_pages=MAX_PAGES,
            delay=CRAWL_DELAY,
        )
        save_crawl_manifest(documents, visited_count, queue_count)

    print_crawl_summary(documents, visited_count, queue_count)

    corpus = build_text_corpus(documents)

    print()
    print("=" * 80)
    print("TEXT EXTRACTION COMPLETE")
    print("=" * 80)
    print("Documents with extracted text:", len(corpus))

    chunks = build_chunks(corpus)
    print(f"Created {len(chunks)} text chunks.")

    embedding_model = load_embedding_model()
    build_vector_index(chunks, embedding_model)

    print()
    print("Website index built and saved. Set RUN_INTERACTIVE_ONLY = True to ask questions.")


if __name__ == "__main__":
    main()
