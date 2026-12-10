"""Step 1 - EXTRACT: turn a .vtt / .txt / .docx transcript into speaker turns."""
from __future__ import annotations

import io
import re
from dataclasses import dataclass


@dataclass
class Turn:
    index: int
    start: str      # "mm:ss"
    speaker: str    # Agent / Consumer / Third Party / Unknown
    text: str


_VTT_TIME = re.compile(r"(\d{2}:)?(\d{2}):(\d{2})\.\d{3}\s*-->")
_VTT_VOICE = re.compile(r"<v\s+([^>]+)>(.*?)(?:</v>)?$")
_PLAIN_SPEAKER = re.compile(r"^\s*(?:\[?([\d:]+)\]?\s*)?([A-Za-z][A-Za-z .()-]{0,40}?)\s*:\s*(.+)$")


def _mmss(h: str | None, m: str, s: str) -> str:
    minutes = int(m) + (int(h.rstrip(":")) * 60 if h else 0)
    return f"{minutes:02d}:{int(s):02d}"


def _norm_speaker(name: str) -> str:
    n = name.strip().lower()
    if n.startswith("agent") or n.startswith("collector") or n.startswith("rep"):
        return "Agent"
    if n.startswith("consumer") or n.startswith("customer") or n.startswith("debtor"):
        return "Consumer"
    if "third" in n or "relative" in n:
        return "Third Party"
    return name.strip().title() or "Unknown"


def parse_vtt(text: str) -> list[Turn]:
    turns: list[Turn] = []
    current_time = "00:00"
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line == "WEBVTT" or line.isdigit():
            continue
        t = _VTT_TIME.match(line)
        if t:
            current_time = _mmss(t.group(1), t.group(2), t.group(3))
            continue
        v = _VTT_VOICE.match(line)
        if v:
            speaker, body = _norm_speaker(v.group(1)), v.group(2)
        else:  # no voice tag: try "Name: text", else Unknown
            p = _PLAIN_SPEAKER.match(line)
            speaker, body = (_norm_speaker(p.group(2)), p.group(3)) if p else ("Unknown", line)
        body = re.sub(r"</?[^>]+>", "", body).strip()
        if body:
            turns.append(Turn(len(turns) + 1, current_time, speaker, body))
    return turns


def parse_plain(text: str) -> list[Turn]:
    """Lines like 'Agent: hello' or '[01:23] Consumer: hi'."""
    turns: list[Turn] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        p = _PLAIN_SPEAKER.match(line)
        if p:
            stamp = p.group(1) or "00:00"
            turns.append(Turn(len(turns) + 1, stamp[-5:].rjust(5, "0"), _norm_speaker(p.group(2)), p.group(3).strip()))
        elif turns:  # continuation line
            turns[-1].text += " " + line
    return turns


def parse_docx(data: bytes) -> list[Turn]:
    from docx import Document  # python-docx
    doc = Document(io.BytesIO(data))
    return parse_plain("\n".join(p.text for p in doc.paragraphs))


def load_transcript(filename: str, data: bytes) -> list[Turn]:
    name = filename.lower()
    if name.endswith(".docx"):
        return parse_docx(data)
    text = data.decode("utf-8-sig", errors="replace")
    if name.endswith(".vtt") or text.lstrip().startswith("WEBVTT"):
        return parse_vtt(text)
    return parse_plain(text)


def render(turns: list[Turn]) -> str:
    """Format sent to the LLM: one line per turn."""
    return "\n".join(f"[{t.start}] {t.speaker.upper()}: {t.text}" for t in turns)
