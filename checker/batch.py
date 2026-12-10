"""Batch intake: many transcripts at once, from single files, a .zip, or a folder.

Pairing rule: a transcript and its call-metadata file share a name,
e.g.  call_08.vtt  +  call_08.json.  A transcript without metadata still runs;
time-based rules then come back as WARN or not applicable.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .pipeline import run_check

TRANSCRIPT_EXT = {".vtt", ".docx", ".txt"}
_AGENT_INTRO = re.compile(
    r"this is (?:investigator |agent |officer )?([A-Z][a-z]+(?: [A-Z][a-z]+)?)\s+(?:from|with|calling)", re.I)


@dataclass
class CallInput:
    name: str                 # file name of the transcript
    data: bytes
    meta: dict = field(default_factory=dict)
    has_metadata: bool = False


def default_meta(call_id: str) -> dict:
    return {"call_id": call_id, "call_direction": "outbound", "contact_type": "consumer",
            "client_id": "HARBORVIEW", "client_dnd_windows": [], "account_notes": [],
            "litigation_approved_by_client": None}


def _expand(files: list[tuple[str, bytes]]) -> list[tuple[str, bytes]]:
    """Unpack any .zip files; skip hidden/system entries."""
    out = []
    for name, data in files:
        if name.lower().endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for info in z.infolist():
                    base = Path(info.filename).name
                    if info.is_dir() or base.startswith((".", "__")):
                        continue
                    out.append((base, z.read(info)))
        else:
            out.append((Path(name).name, data))
    return out


def collect_inputs(files: list[tuple[str, bytes]]) -> tuple[list[CallInput], list[str]]:
    """Pair transcripts with metadata. Returns (inputs, warnings)."""
    files = _expand(files)
    metas, transcripts, warnings = {}, [], []
    for name, data in files:
        ext = Path(name).suffix.lower()
        if ext == ".json":
            try:
                metas[Path(name).stem] = json.loads(data.decode("utf-8-sig"))
            except (ValueError, UnicodeDecodeError):
                warnings.append(f"{name}: not valid JSON, ignored.")
        elif ext in TRANSCRIPT_EXT:
            transcripts.append((name, data))
        else:
            warnings.append(f"{name}: unsupported file type, skipped.")
    inputs = []
    for name, data in sorted(transcripts):
        stem = Path(name).stem
        meta = metas.get(stem)
        inputs.append(CallInput(name, data, {**default_meta(stem), **(meta or {})}, meta is not None))
        if meta is None:
            warnings.append(f"{name}: no matching {stem}.json - ran with default call facts.")
    return inputs, warnings


def collect_folder(folder: Path | str) -> tuple[list[CallInput], list[str]]:
    paths = [p for p in Path(folder).iterdir() if p.is_file()]
    return collect_inputs([(p.name, p.read_bytes()) for p in paths])


def guess_agent_name(transcript_text: str) -> str | None:
    m = _AGENT_INTRO.search(transcript_text)
    return m.group(1).title() if m else None


def run_batch(inputs: list[CallInput], provider: str, prompt_version: str = "v2.1", model: str | None = None,
              use_cache: bool = True, cache_only: bool = False,
              on_progress: Callable[[int, int, str], None] | None = None) -> list[dict]:
    """Check every call. A call that errors is reported, not fatal for the batch."""
    results = []
    for i, ci in enumerate(inputs, 1):
        if on_progress:
            on_progress(i, len(inputs), ci.name)
        try:
            res = run_check(ci.name, ci.data, ci.meta, provider, prompt_version, model,
                            use_cache=use_cache, cache_only=cache_only)
        except Exception as e:  # keep going; show the error in the report
            res = {"call_id": ci.meta.get("call_id", Path(ci.name).stem), "overall": "ERROR",
                   "rule_results": [], "summary": f"Could not check this call: {e}",
                   "usage": {"input_tokens": 0, "output_tokens": 0, "from_cache": False, "model": model},
                   "prompt_version": prompt_version, "redacted_transcript": "", "masked_items": 0,
                   "prompts": {}}
        res["file"] = ci.name
        res["agent_id"] = ci.meta.get("agent_id", "")
        res["agent_name"] = ci.meta.get("agent_name") or guess_agent_name(res.get("redacted_transcript", "")) or "Unknown"
        res["consumer_name"] = ci.meta.get("consumer_name", "")
        res["call_time"] = ci.meta.get("call_timestamp_local", "")
        res["has_metadata"] = ci.has_metadata
        results.append(res)
    return results
