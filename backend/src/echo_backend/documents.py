"""Read only explicitly selected local documents, with source anchors and bounded extraction."""

import csv
import hashlib
import io
import multiprocessing
import os
import re
from collections import Counter
from dataclasses import dataclass
from multiprocessing.connection import Connection
from pathlib import Path
from time import monotonic

import psutil

from echo_backend.tools.policy import SENSITIVE

MAX_BYTES = 8 * 1024 * 1024
MAX_TEXT = 48_000
TYPES = {".md", ".txt", ".csv", ".pdf"}


def read_selected(value: str) -> tuple[Path, bytes]:
    path = Path(value)
    if (
        not path.is_absolute()
        or value.startswith(("\\\\", "//"))
        or SENSITIVE.search(value)
        or path.suffix.lower() not in TYPES
        or path.resolve(strict=True) != path
    ):
        raise ValueError("Select a regular local TXT, Markdown, CSV or PDF file.")
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError("Select a file of at most 8 MiB.")
    with path.open("rb") as f:
        before = os.fstat(f.fileno())
        content = f.read(MAX_BYTES + 1)
        after = path.stat()
    if (
        len(content) > MAX_BYTES
        or before.st_size != len(content)
        or (before.st_ino, before.st_mtime_ns) != (after.st_ino, after.st_mtime_ns)
    ):
        raise ValueError("Source changed during reading.")
    return path, content


def _pdf(data: bytes, pipe: Connection) -> None:
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data), strict=True)
        if reader.is_encrypted or len(reader.pages) > 80:
            raise ValueError("Encrypted or exceeds the 80-page limit")
        parts = []
        length = 0
        for page_no, page in enumerate(reader.pages, 1):
            text = (page.extract_text() or "").strip()
            length += len(text)
            if length > MAX_TEXT:
                raise ValueError("Extraction exceeds the text limit")
            parts.append((f"page {page_no}", text))
        pipe.send(("readable" if all(t for _, t in parts) and parts else "OCR needed", parts))
    except Exception:
        pipe.send(("unreadable", []))
    finally:
        pipe.close()


def pdf_pages(data: bytes) -> tuple[str, list[tuple[str, str]]]:
    ctx = multiprocessing.get_context("spawn")
    with_pipe, sender = ctx.Pipe(duplex=False)
    child = ctx.Process(target=_pdf, args=(data, sender), daemon=True)
    try:
        child.start()
        sender.close()
        deadline = monotonic() + 8
        while monotonic() < deadline:
            if with_pipe.poll(0.05):
                status, pages = with_pipe.recv()
                return str(status), list(pages)
            if not child.is_alive() or psutil.Process(child.pid).memory_info().rss > 256 * 1024**2:
                break
    except (OSError, EOFError, psutil.Error):
        pass
    finally:
        if child.is_alive():
            child.kill()
        if child.pid is not None:
            child.join(2)
            child.close()
        sender.close()
        with_pipe.close()
    return "unreadable (worker limit)", []


@dataclass(frozen=True)
class Document:
    path: Path
    sha: str
    status: str
    anchors: list[tuple[str, str]]

    @classmethod
    def load(cls, value: str) -> "Document":
        path, data = read_selected(value)
        sha = hashlib.sha256(data).hexdigest()
        if path.suffix.lower() == ".pdf":
            status, anchors = pdf_pages(data)
            return cls(path, sha, status, anchors)
        try:
            text = data.decode("utf-8-sig")
            if "\0" in text or len(text) > MAX_TEXT:
                raise ValueError("Document exceeds the text limit")
            if path.suffix.lower() == ".csv":
                rows = csv.reader(io.StringIO(text), strict=True)
                anchors = [(f"row {n}", ", ".join(row)) for n, row in enumerate(rows, 1)]
            else:
                anchors = [(f"line {n}", line) for n, line in enumerate(text.splitlines(), 1)]
            return cls(path, sha, "readable", anchors)
        except (UnicodeError, ValueError, csv.Error):
            return cls(path, sha, "unreadable", [])


MONTH = (
    r"(?:jan(?:uary|vier)?|feb(?:ruary)?|fév(?:rier)?|mar(?:ch|s)?|apr(?:il)?|avril|"
    r"may|mai|juin|june|juillet|july|août|aug(?:ust)?|sept(?:ember|embre)?|"
    r"oct(?:ober|obre)?|nov(?:ember|embre)?|déc(?:embre)?|dec(?:ember)?)"
)
FACT = re.compile(
    r"https?://[^\s<>\"']+|"
    + rf"\b(?:{MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,\s*\d{{4}})?|"
    + rf"\d{{1,2}}(?:er)?\s+{MONTH}(?:\s+\d{{4}})?)\b|"
    + r"(?:(?:CAD|USD|EUR|GBP|[$€£])\s*)?\b\d+(?:[./:,-]\d+)*"
    + r"(?:[ \u00a0]?(?:[%$€£]|CAD\b|USD\b|EUR\b|GBP\b))?",
    re.I,
)


def facts(text: str) -> Counter[str]:
    return Counter(m.group().rstrip(".,;") for m in FACT.finditer(text))


def validate_draft(original: str, draft: str, literals: list[str], csv_file: bool) -> None:
    if not draft.strip() or len(draft) > MAX_TEXT:
        raise ValueError("Draft is empty or exceeds the text limit.")
    if facts(original) != facts(draft) or any(
        term not in original or original.count(term) != draft.count(term) for term in literals
    ):
        raise ValueError("Protected values differ from the reviewed source.")
    if csv_file:

        def structure(text: str) -> list[tuple[int, list[tuple[int, str]]]]:
            return [
                (len(row), [(i, cell) for i, cell in enumerate(row) if facts(cell)])
                for row in csv.reader(io.StringIO(text), strict=True)
            ]

        if structure(original) != structure(draft):
            raise ValueError("CSV rows, columns or numeric cell positions changed.")
