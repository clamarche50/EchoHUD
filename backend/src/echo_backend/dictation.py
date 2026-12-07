"""Local microphone session. Dictated content is data, including command-like sentences."""

import asyncio
import re

from echo_backend.audio.capture import PCM

DEFAULT_STOP = "Stop transcribing"
WORDS = r"[^\W_]+"
STOP_CLAUSE = re.compile(
    r"(?:until I say(?: the (?:stop )?(?:word|phrase))?|"
    r"(?:stop (?:word|phrase)|stop when I say)(?: is| will be)?|"
    r"jusqu['’]à ce que je dise)\s*[,=:]?\s*(.+)$", re.I,
)


def stop_phrase(value: str) -> str:
    phrase = value.strip(" \t\n.,:;!?\"'“”‘’«»")
    if not re.findall(WORDS, phrase) or len(phrase) > 100:
        raise ValueError("Choose a spoken stop phrase of 1 to 100 characters.")
    return phrase


def dictation_request(prompt: str) -> str | None:
    request = prompt.strip().rstrip(" .!?")
    clause = STOP_CLAUSE.search(request)
    subject = request[:clause.start()].rstrip(" ,") if clause else request
    if not re.fullmatch(
        r"(?:(?:please|can you|could you|would you) )?(?:please )?"
        r"(?:(?:start|begin|enable) (?:voice |live )?(?:dictation|transcription)(?: mode)?|"
        r"take dictation|(?:transcribe|write down) (?:what I (?:say|dictate|am about to say)|"
        r"(?:my|this|the next|the|a) (?:speech|paragraph|dictation|next words)"
        r"(?: (?:that )?I(?:'m| am|'ll| will) (?:going to |about to )?say(?: out loud)?)?)|"
        r"(?:commence|démarre|lance) la dictée)", subject, re.I,
    ):
        return None
    return stop_phrase(clause[1]) if clause else DEFAULT_STOP


class Dictation:
    def __init__(self, phrase: str) -> None:
        self.phrase = stop_phrase(phrase)
        words = re.findall(WORDS, self.phrase)
        self.stop = re.compile(r"(?<!\w)" + r"[\W_]+".join(map(re.escape, words)) + r"(?!\w)", re.I)
        self.text = ""
        self.audio: asyncio.Queue[PCM | None] = asyncio.Queue(maxsize=12)
        self.closing = False
        self.notice = ""

    def finish(self, notice: str = "") -> None:
        self.closing = True
        self.notice = notice
        if self.audio.empty():
            self.audio.put_nowait(None)

    def enqueue(self, pcm: PCM) -> None:
        if self.closing:
            return
        if self.audio.full():
            self.finish("Recognition fell behind. Captured segments were retained.")
        else:
            self.audio.put_nowait(pcm)

    def append(self, segment: str) -> bool:
        self.text = " ".join(filter(None, (self.text, segment.strip())))
        match = self.stop.search(self.text)
        if match:
            self.text = self.text[:match.start()].rstrip(" ,;:")
        return match is not None
