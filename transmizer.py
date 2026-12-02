#!/usr/bin/env python3
"""transmizer — local audio transcription + summarization"""

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from textwrap import dedent

import yaml

PROMPTS_DIR = Path(__file__).parent / "prompts"

# ─── constants ────────────────────────────────────────────────────────────────

AUDIO_EXTS = frozenset(
    ".mp3 .mp4 .m4a .wav .ogg .flac .webm .opus .wma .aac .caf .aiff .au".split()
)

# Preferred extension order when the same stem has multiple formats.
# Earlier = higher priority; .opus is last because it often fails to decode.
_EXT_PRIORITY = ".wav .mp3 .m4a .flac .aac .ogg .webm .wma .caf .aiff .au .opus".split()


def dedup_by_stem(files: list[Path]) -> list[Path]:
    """Keep only one file per (directory, stem) pair, preferring higher-priority extensions."""
    best: dict[tuple[Path, str], Path] = {}
    for f in files:
        key = (f.parent, f.stem)
        current = best.get(key)
        if current is None:
            best[key] = f
        else:
            cur_rank = _EXT_PRIORITY.index(current.suffix.lower()) if current.suffix.lower() in _EXT_PRIORITY else len(_EXT_PRIORITY)
            new_rank = _EXT_PRIORITY.index(f.suffix.lower()) if f.suffix.lower() in _EXT_PRIORITY else len(_EXT_PRIORITY)
            if new_rank < cur_rank:
                best[key] = f
    return [best[k] for k in sorted(best, key=lambda k: str(k))]

TYPE_PATTERNS: dict[str, re.Pattern] = {
    "1on1": re.compile(r"1.?on.?1|one[-_]?on[-_]?one", re.I),
    "medical": re.compile(
        r"doctor|medical|clinic|health|dr[._]|appointment|appt|therapy|therapist"
        r"|dentist|physio|hospital|checkup|check[-_]up",
        re.I,
    ),
    # Specific work types come before the catch-all "work" pattern: first match wins.
    "status": re.compile(r"status", re.I),
    "brainstorm": re.compile(r"brainstorm|ideation|requirements", re.I),
    "demo": re.compile(r"demo|tech[-_ ]?talk|show[-_ ]?and[-_ ]?tell", re.I),
    "townhall": re.compile(r"town[-_ ]?hall|all[-_ ]?hands|(?<![a-z])ama(?![a-z])", re.I),
    "review": re.compile(r"review|qbr", re.I),
    "work": re.compile(
        r"meeting|standup|stand[-_]?up|sync|retro|sprint|kickoff|kick[-_]?off"
        r"|team|weekly|monthly|quarterly|planning|grooming|scrum|agile",
        re.I,
    ),
}

# Optional first line of a prompt file: `<!-- classify: one-line description -->`.
# It tells the type classifier what the template is for and is stripped before
# the prompt is sent for summarisation.
_CLASSIFY_RE = re.compile(r"\A\s*<!--\s*classify:\s*(.*?)\s*-->\s*", re.S)

DEFAULT_CONFIG = {
    "whisper": {
        "model": "base.en",  # tiny.en / base.en / small.en / medium.en / large-v3
        "device": "cuda",
        "compute_type": "float16",  # float16 is optimal for NVIDIA
        "device_index": 0,          # GPU for tiny/base models
        "device_index_large": None, # GPU for small/medium/large; falls back to device_index
        "language": None,
        "cache_dir": None,  # override ~/.cache/huggingface/hub
    },
    "ollama": {
        "host": "http://localhost:11434",
        "model": "qwen3-coder:30b",
        "timeout": 600,
        "num_ctx": 32768,
    },
    "output": {
        "include_transcript": True,
        "transcript_collapsible": True,
    },
    "merge": {
        "gap_minutes": 60.0,   # files within this window are grouped
        "llm_check": False,    # double-check relevance with LLM (slower)
    },
}

# ─── prompts ──────────────────────────────────────────────────────────────────

def build_prompt(meeting_type: str, date: str, transcript: str) -> str:
    prompt_file = PROMPTS_DIR / f"{meeting_type}.md"
    if not prompt_file.exists():
        prompt_file = PROMPTS_DIR / "general.md"
    if not prompt_file.exists():
        print(f"ERROR: prompt file not found: {prompt_file}", file=sys.stderr)
        sys.exit(1)
    template = _CLASSIFY_RE.sub("", prompt_file.read_text(encoding="utf-8"), count=1)
    return template.replace("{date}", date).replace("{transcript}", transcript)


def type_descriptions() -> dict[str, str]:
    """Map each prompts/*.md stem to its `<!-- classify: ... -->` hint ('' if none)."""
    out: dict[str, str] = {}
    for p in sorted(PROMPTS_DIR.glob("*.md")):
        m = _CLASSIFY_RE.match(p.read_text(encoding="utf-8"))
        out[p.stem] = " ".join(m.group(1).split()) if m else ""
    return out


# ─── config ───────────────────────────────────────────────────────────────────

def load_config(config_path: Path) -> dict:
    cfg = {k: (v.copy() if isinstance(v, dict) else v) for k, v in DEFAULT_CONFIG.items()}
    if config_path.exists():
        with config_path.open(encoding="utf-8") as f:
            user = yaml.safe_load(f) or {}
        for section, values in user.items():
            if isinstance(values, dict) and section in cfg and isinstance(cfg[section], dict):
                cfg[section].update(values)
            else:
                cfg[section] = values
    return cfg


# ─── meeting type detection ───────────────────────────────────────────────────

def detect_meeting_type(path: Path) -> str:
    name = path.stem
    for mtype, pattern in TYPE_PATTERNS.items():
        if pattern.search(name):
            return mtype
    return "general"


# ─── smart merge ──────────────────────────────────────────────────────────────

def parse_filename_timestamp(stem: str) -> datetime | None:
    """Try common timestamp patterns embedded in filenames."""
    candidates = [
        # YYYYMMDDHHmmSS  (e.g. 20240130024338)
        (re.compile(r'(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})'),
         lambda g: datetime(int(g[0]), int(g[1]), int(g[2]), int(g[3]), int(g[4]), int(g[5]))),
        # YYYYMMDDHHmm
        (re.compile(r'(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})'),
         lambda g: datetime(int(g[0]), int(g[1]), int(g[2]), int(g[3]), int(g[4]))),
        # YYYY-MM-DD_HH-MM-SS  or  YYYY-MM-DDTHH:MM:SS
        (re.compile(r'(\d{4})[-_](\d{2})[-_](\d{2})[T_ ](\d{2})[-:_](\d{2})[-:_](\d{2})'),
         lambda g: datetime(int(g[0]), int(g[1]), int(g[2]), int(g[3]), int(g[4]), int(g[5]))),
        # YYYY-MM-DD_HH-MM
        (re.compile(r'(\d{4})[-_](\d{2})[-_](\d{2})[T_ ](\d{2})[-:_](\d{2})'),
         lambda g: datetime(int(g[0]), int(g[1]), int(g[2]), int(g[3]), int(g[4]))),
        # YYYY-MM-DD
        (re.compile(r'(\d{4})[-_](\d{2})[-_](\d{2})'),
         lambda g: datetime(int(g[0]), int(g[1]), int(g[2]))),
    ]
    for pattern, builder in candidates:
        m = pattern.search(stem)
        if m:
            try:
                return builder(m.groups())
            except (ValueError, TypeError):
                continue
    return None


def get_file_time(p: Path) -> float:
    """Best-effort: parse timestamp from filename, fall back to mtime."""
    ts = parse_filename_timestamp(p.stem)
    return ts.timestamp() if ts else p.stat().st_mtime


def group_files(files: list[Path], max_gap_minutes: float) -> list[list[Path]]:
    """Cluster audio files into sessions based on temporal proximity."""
    if not files:
        return []
    sorted_files = sorted(files, key=get_file_time)
    groups: list[list[Path]] = [[sorted_files[0]]]
    for f in sorted_files[1:]:
        gap_mins = (get_file_time(f) - get_file_time(groups[-1][-1])) / 60.0
        if gap_mins <= max_gap_minutes:
            groups[-1].append(f)
        else:
            groups.append([f])
    return groups


def infer_meeting_type(transcript: str, cfg: dict) -> str:
    """Classify the recording type from transcript excerpts via LLM."""
    types = type_descriptions()
    if not types:
        return "general"
    available = list(types)

    # Openings are mostly greetings, so sample the start, middle and end.
    words = transcript.split()
    head, middle, tail = 250, 200, 100
    if len(words) <= head + middle + tail:
        excerpt = " ".join(words)
    else:
        mid = len(words) // 2
        excerpt = "\n[...]\n".join([
            " ".join(words[:head]),
            " ".join(words[mid - middle // 2: mid + middle // 2]),
            " ".join(words[-tail:]),
        ])

    types_str = ", ".join(available)
    types_block = "\n".join(f"- {n}: {d}" if d else f"- {n}" for n, d in types.items())
    prompt = (
        "/no_think\n"
        "Classify the recording below into exactly one type. The excerpts are from the\n"
        "start, middle and end of the same recording.\n\n"
        f"Available types:\n{types_block}\n\n"
        f"TRANSCRIPT EXCERPTS:\n{excerpt}\n\n"
        f"Reply with ONLY the type name ({types_str})."
    )
    result = _ollama_quick(prompt, cfg, num_ctx=4096).strip().lower()
    answer = re.sub(r"[^a-z0-9]", "", result.split()[0]) if result else ""
    if answer in available:
        return answer
    for t in available:
        if t in answer:
            return t
    return "general"


def resolve_meeting_type(
    path: Path,
    transcript: str,
    explicit: str | None,
    cfg: dict,
) -> str:
    """Explicit flag > filename pattern > LLM inference."""
    if explicit:
        return explicit
    detected = detect_meeting_type(path)
    if detected != "general":
        return detected
    print("  Inferring type from transcript...", end=" ", flush=True)
    inferred = infer_meeting_type(transcript, cfg)
    print(inferred)
    return inferred


def _ollama_quick(prompt: str, cfg: dict, num_ctx: int = 4096) -> str:
    """Fire a short Ollama request; returns empty string on failure."""
    oc = cfg["ollama"]
    payload = json.dumps({
        "model": oc["model"],
        "prompt": prompt,
        "stream": False,
        "keep_alive": "10m",
        "options": {"num_ctx": num_ctx, "temperature": 0},  # same answer every run
    }).encode()
    req = urllib.request.Request(
        f"{oc['host']}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read())["response"].strip()
    except Exception:
        return ""


def check_content_relevance(transcript_a: str, transcript_b: str, cfg: dict) -> bool:
    """Ask the LLM whether two transcript excerpts are from the same session."""
    a = " ".join(transcript_a.split()[:200])
    b = " ".join(transcript_b.split()[:200])
    prompt = (
        "/no_think\n"
        "Do the following two audio transcript excerpts come from the same meeting or session? "
        "Consider topic continuity, participants, and conversational flow.\n\n"
        f"EXCERPT A:\n{a}\n\n"
        f"EXCERPT B:\n{b}\n\n"
        "Reply with ONLY 'yes' or 'no'."
    )
    answer = _ollama_quick(prompt, cfg)
    return answer.lower().startswith("y") if answer else True  # assume same on failure


def concat_audio(files: list[Path]) -> Path | None:
    """Use ffmpeg to concatenate audio files into one temp file. Returns path or None on failure."""
    import subprocess
    import tempfile

    list_file = Path(tempfile.mktemp(suffix=".txt"))
    tmp_audio = Path(tempfile.mktemp(suffix=files[0].suffix))
    try:
        list_file.write_text(
            "\n".join(f"file '{f.resolve()}'" for f in files), encoding="utf-8"
        )
        result = subprocess.run(
            ["ffmpeg", "-f", "concat", "-safe", "0", "-i", str(list_file),
             "-c", "copy", str(tmp_audio), "-y", "-loglevel", "error"],
            capture_output=True,
        )
        if result.returncode != 0:
            print(f"  ffmpeg error: {result.stderr.decode().strip()}", file=sys.stderr)
            return None
        return tmp_audio
    except FileNotFoundError:
        print("  ffmpeg not found — falling back to per-file transcription.", file=sys.stderr)
        return None
    finally:
        list_file.unlink(missing_ok=True)


def merge_transcripts(pairs: list[tuple[Path, str]]) -> str:
    """Join transcripts with recorder-break markers."""
    if len(pairs) == 1:
        return pairs[0][1]
    total = len(pairs)
    parts = []
    for i, (path, text) in enumerate(pairs, 1):
        ts = parse_filename_timestamp(path.stem)
        ts_str = ts.strftime("%H:%M") if ts else path.name
        parts.append(f"[Recording {i}/{total} - {path.name} ({ts_str})]\n{text}")
    return "\n\n[--- Recording break (recorder limit reached) ---]\n\n".join(parts)


# ─── transcription ────────────────────────────────────────────────────────────

_SMALL_MODELS = {"tiny", "tiny.en", "base", "base.en"}


def _pick_device_index(cfg: dict) -> int:
    """Route tiny/base to device_index; small/medium/large to device_index_large."""
    w = cfg["whisper"]
    model = w.get("model", "base.en")
    idx_small = w.get("device_index", 0)
    idx_large = w.get("device_index_large")
    if idx_large is None or model in _SMALL_MODELS:
        return idx_small
    return idx_large


def load_whisper(cfg: dict):
    """Load a WhisperModel and return it. Reuse across multiple transcribe_file() calls."""
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        print(
            "\nERROR: faster-whisper is not installed.\n"
            "Install it with:  pip install faster-whisper\n"
            "Also ensure ffmpeg is on your PATH:  winget install ffmpeg",
            file=sys.stderr,
        )
        sys.exit(1)

    import warnings
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    os.environ.setdefault("HF_HUB_DISABLE_IMPLICIT_TOKEN", "1")

    w = cfg["whisper"]
    device_index = _pick_device_index(cfg)
    print(f"  Loading Whisper '{w['model']}' (GPU {device_index})...", end=" ", flush=True)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        model = WhisperModel(
            w["model"],
            device=w["device"],
            device_index=device_index,
            compute_type=w["compute_type"],
            download_root=w.get("cache_dir") or None,
        )
    print("ready.")
    return model


def transcribe_file(audio_path: Path, model, cfg: dict) -> tuple[str, float]:
    """Transcribe a single audio file with an already-loaded WhisperModel."""
    w = cfg["whisper"]
    kwargs: dict = {"beam_size": 5, "condition_on_previous_text": False}
    if w.get("language"):
        kwargs["language"] = w["language"]
    if w.get("task") == "translate":
        # Speech in any language → English text. Needs a multilingual model (no ".en").
        # multilingual=True re-detects the language per segment, for mixed-language audio.
        kwargs.update(task="translate", multilingual=True)

    print(f"  Transcribing {audio_path.name}...", end=" ", flush=True)
    t0 = time.time()
    segments, info = model.transcribe(str(audio_path), **kwargs)
    transcript = " ".join(seg.text.strip() for seg in segments)
    elapsed = time.time() - t0
    print(f"done. ({info.duration / 60:.1f} min audio, {elapsed:.0f}s, lang: {info.language})")
    return transcript, info.duration


def _transcribe_parallel(
    files: list[Path], cfg: dict, device_indices: list[int]
) -> list[tuple[Path, str]]:
    """Load one Whisper model per GPU; transcribe files concurrently."""
    import warnings
    from concurrent.futures import ThreadPoolExecutor, as_completed

    try:
        from faster_whisper import WhisperModel
    except ImportError:
        print("ERROR: faster-whisper not installed.", file=sys.stderr)
        sys.exit(1)

    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    w = cfg["whisper"]
    n = len(device_indices)

    print(f"  Loading {n} Whisper models (GPU {device_indices})...", end=" ", flush=True)
    models: list[WhisperModel] = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for idx in device_indices:
            models.append(WhisperModel(
                w["model"],
                device=w["device"],
                device_index=idx,
                compute_type=w["compute_type"],
                download_root=w.get("cache_dir") or None,
            ))
    print("ready.")

    kwargs: dict = {"beam_size": 5}
    if w.get("language"):
        kwargs["language"] = w["language"]
    if w.get("task") == "translate":
        # Speech in any language → English text. Needs a multilingual model (no ".en").
        # multilingual=True re-detects the language per segment, for mixed-language audio.
        kwargs.update(task="translate", multilingual=True)

    def _run(slot: int, path: Path) -> tuple[Path, str]:
        t0 = time.time()
        segments, info = models[slot % n].transcribe(str(path), **kwargs)
        text = " ".join(seg.text.strip() for seg in segments)
        elapsed = time.time() - t0
        print(f"  ✓ {path.name} ({info.duration / 60:.1f} min, {elapsed:.0f}s, GPU {device_indices[slot % n]})")
        return path, text

    ordered: dict[Path, str] = {}
    with ThreadPoolExecutor(max_workers=n) as pool:
        futures = {pool.submit(_run, i, f): f for i, f in enumerate(files)}
        for fut in as_completed(futures):
            path, text = fut.result()
            ordered[path] = text

    # preserve original file order
    return [(f, ordered[f]) for f in files if f in ordered]


# ─── summarisation ────────────────────────────────────────────────────────────

def summarize(transcript: str, meeting_type: str, date: str, cfg: dict) -> str:
    oc = cfg["ollama"]
    host, model = oc["host"], oc["model"]
    timeout = oc.get("timeout", 600)
    num_ctx = oc.get("num_ctx", 32768)

    prompt = build_prompt(meeting_type, date, transcript)
    est_tokens = len(transcript) // 4
    if est_tokens > num_ctx * 0.75:
        print(
            f"  ⚠ Transcript ~{est_tokens:,} tokens — consider raising num_ctx in config.yaml.",
            file=sys.stderr,
        )

    payload = json.dumps({
        "model": model,
        "prompt": prompt,
        "stream": False,
        "keep_alive": "10m",
        "options": {"num_ctx": num_ctx},
    }).encode()

    print(f"  Summarising with {model}...", end=" ", flush=True)
    t0 = time.time()

    req = urllib.request.Request(
        f"{host}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            result = json.loads(resp.read())
        print(f"done. ({time.time() - t0:.0f}s)")
        return no_em_dashes(result["response"].strip())
    except urllib.error.HTTPError as e:
        # Ollama is up but rejected the request — most often a model that isn't pulled.
        try:
            detail = json.loads(e.read()).get("error", "")
        except Exception:
            detail = ""
        if e.code == 404:
            print(
                f"\nERROR: Ollama has no model '{model}'.  {detail}\n"
                f"  Run `ollama list` and set ollama.model in config.yaml (or `ollama pull {model}`).",
                file=sys.stderr,
            )
        else:
            print(f"\nERROR: Ollama returned HTTP {e.code}.  {detail}", file=sys.stderr)
        return ""
    except urllib.error.URLError as e:
        print(f"\nERROR: Cannot reach Ollama at {host}.\n  Is Ollama running?  {e}", file=sys.stderr)
        return ""
    except Exception as e:
        print(f"\nERROR during summarisation: {e}", file=sys.stderr)
        return ""


# ─── output assembly ──────────────────────────────────────────────────────────

def no_em_dashes(text: str) -> str:
    """Notes never contain em dashes (user preference); prompts ask for this too."""
    return text.replace(" — ", " - ").replace("—", "-")


def assemble_output(summary: str, transcript: str, cfg: dict) -> str:
    summary, transcript = no_em_dashes(summary), no_em_dashes(transcript)
    parts = [summary]
    if cfg["output"]["include_transcript"]:
        if cfg["output"]["transcript_collapsible"]:
            parts.append(
                "\n\n---\n\n"
                "<details>\n<summary>📜 Full Transcript</summary>\n\n"
                f"{transcript}\n\n"
                "</details>"
            )
        else:
            parts.append(f"\n\n---\n\n## 📜 Full Transcript\n\n{transcript}")
    return "".join(parts)


def dated_name(date_str: str, stem: str) -> str:
    """'<date> <stem>', without doubling a date the stem already starts with."""
    return stem if stem.startswith(date_str) else f"{date_str} {stem}"


def derive_output_path(summary: str, anchor: Path, date_str: str, output_dir: Path) -> Path:
    m = re.search(r"^#\s+(.{6,})", summary, re.MULTILINE)
    if m:
        title = no_em_dashes(m.group(1).strip())
        safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", title)[:100].rstrip(". ")
        base = f"{safe}.md"
    else:
        stem = anchor.stem
        for _, p in TYPE_PATTERNS.items():
            stem = p.sub("", stem).strip("_- ")
        base = f"{dated_name(date_str, stem)}.md"

    path = output_dir / base
    if path.exists():
        for i in range(1, 100):
            candidate = output_dir / f"{base[:-3]} ({i}).md"
            if not candidate.exists():
                return candidate
    return path


# ─── processed-file ledger ────────────────────────────────────────────────────

LEDGER_PATH = Path(__file__).parent / "processed.json"
_FP_CHUNK = 1 << 20
# Statuses that mean "do not process again". "transcript" (transcribed but not
# summarised) only counts when the run itself is transcript-only.
_SKIP_STATUSES = {"done", "empty", "marked"}


def file_fingerprint(path: Path) -> str:
    """Identify an audio file by content, so renaming or moving it changes nothing."""
    size = path.stat().st_size
    h = hashlib.sha1(str(size).encode())
    with path.open("rb") as f:
        if size <= 2 * _FP_CHUNK:
            h.update(f.read())
        else:
            h.update(f.read(_FP_CHUNK))
            f.seek(-_FP_CHUNK, os.SEEK_END)
            h.update(f.read(_FP_CHUNK))
    return h.hexdigest()


def load_ledger() -> dict:
    try:
        return json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError:
        aside = LEDGER_PATH.with_name(f"processed.corrupt-{int(time.time())}.json")
        LEDGER_PATH.replace(aside)
        print(f"WARNING: {LEDGER_PATH.name} was unreadable; moved to {aside.name}.", file=sys.stderr)
        return {}


def save_ledger(ledger: dict) -> None:
    tmp = LEDGER_PATH.with_name(LEDGER_PATH.name + ".tmp")
    tmp.write_text(json.dumps(ledger, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(LEDGER_PATH)


def _format_twins(f: Path) -> list[Path]:
    """Other audio files with the same stem (e.g. the .opus next to a converted .wav)."""
    try:
        return [p for p in f.parent.iterdir()
                if p != f and p.stem == f.stem and p.suffix.lower() in AUDIO_EXTS]
    except OSError:
        return []


def record_processed(
    files: list[Path],
    status: str,
    output: Path | None = None,
    mtype: str | None = None,
    transcript: Path | None = None,
) -> None:
    """Remember the outcome for each audio file. Best effort: never fails a run."""
    try:
        ledger = load_ledger()
        now = datetime.now().isoformat(timespec="seconds")
        for f in files:
            entry = {
                "name": f.name,
                "path": str(f.resolve()),
                "size": f.stat().st_size,
                "status": status,
                "type": mtype,
                "output": str(output.resolve()) if output else None,
                "transcript": str(transcript.resolve()) if transcript else None,
                "processed_at": now,
            }
            if len(files) > 1:
                entry["merged_with"] = [o.name for o in files if o != f]
            ledger[file_fingerprint(f)] = entry
            # Only one format per stem is ever processed; remember the others too
            # so they are not picked up later if the processed copy is removed.
            for twin in _format_twins(f):
                ledger[file_fingerprint(twin)] = {
                    **entry, "name": twin.name, "path": str(twin.resolve()),
                    "size": twin.stat().st_size, "twin_of": f.name,
                }
        save_ledger(ledger)
    except OSError as exc:
        print(f"  WARNING: could not update {LEDGER_PATH.name}: {exc}", file=sys.stderr)


def processed_entry(path: Path, ledger: dict, transcript_only: bool = False) -> dict | None:
    """Return the ledger entry if this file should be skipped, else None."""
    try:
        entry = ledger.get(file_fingerprint(path))
    except OSError:
        return None
    if entry and (
        entry.get("status") in _SKIP_STATUSES
        or (transcript_only and entry.get("status") == "transcript")
    ):
        return entry
    return None


def _same_file_name(stored: str | None, name: str) -> bool:
    return bool(stored) and Path(stored).name == name


def promote_transcript(transcript_path: Path, note_path: Path, mtype: str) -> None:
    """A saved transcript became a note: record it, and update the audio behind it."""
    try:
        ledger = load_ledger()
        now = datetime.now().isoformat(timespec="seconds")
        done = {
            "status": "done", "type": mtype, "output": str(note_path.resolve()),
            "transcript": str(transcript_path.resolve()), "processed_at": now,
        }
        for e in ledger.values():
            if (_same_file_name(e.get("transcript"), transcript_path.name)
                    or _same_file_name(e.get("output"), transcript_path.name)):
                e.update(done)
        ledger[f"transcript:{transcript_path.name}"] = {"name": transcript_path.name, **done}
        save_ledger(ledger)
    except OSError as exc:
        print(f"  WARNING: could not update {LEDGER_PATH.name}: {exc}", file=sys.stderr)


def transcript_summarised(name: str, ledger: dict) -> bool:
    """True if a note has already been written from this transcript file."""
    return any(
        e.get("status") == "done" and _same_file_name(e.get("transcript"), name)
        for e in ledger.values()
    )


# ─── transcript files ─────────────────────────────────────────────────────────

TRANSCRIPTS_SUBDIR = "transcripts"


def transcripts_dir(output_dir: Path) -> Path:
    """Transcripts live in their own subfolder so the output dir holds only notes."""
    return output_dir / TRANSCRIPTS_SUBDIR


def save_transcript(text: str, output_dir: Path, date_str: str, stem: str, merged: bool = False) -> Path:
    folder = transcripts_dir(output_dir)
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{dated_name(date_str, stem)}{' (merged)' if merged else ''}.transcript.txt"
    out.write_text(text, encoding="utf-8")
    print(f"  Transcript saved: {out}")
    return out


def adopt_loose_transcripts(output_dir: Path) -> None:
    """Move *.transcript.txt files left in the output dir itself into the subfolder."""
    for loose in sorted(output_dir.glob("*.transcript.txt")):
        target = transcripts_dir(output_dir) / loose.name
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        loose.replace(target)
        print(f"Moved {loose.name} → {TRANSCRIPTS_SUBDIR}/")


def recording_date(path: Path) -> str:
    """Date from the filename timestamp, else the file's modified time."""
    ts = parse_filename_timestamp(path.stem)
    if ts is None:
        try:
            ts = datetime.fromtimestamp(path.stat().st_mtime)
        except OSError:
            ts = datetime.now()
    return ts.strftime("%Y-%m-%d")


def print_processed() -> None:
    ledger = load_ledger()
    if not ledger:
        print(f"No processed files recorded yet ({LEDGER_PATH.name} does not exist).")
        return
    rows = sorted(ledger.values(), key=lambda e: (e.get("processed_at", ""), e.get("name", "")))
    for e in rows:
        out = Path(e["output"]).name if e.get("output") else "-"
        print(f"{e.get('processed_at', '?'):19}  {e.get('status', '?'):10}  "
              f"{e.get('type') or '-':10}  {e.get('name', '?')}  →  {out}")
    counts: dict[str, int] = {}
    for e in rows:
        counts[e.get("status", "?")] = counts.get(e.get("status", "?"), 0) + 1
    print(f"\n{len(rows)} file(s): " + ", ".join(f"{n} {s}" for s, n in sorted(counts.items())))


# ─── processing pipelines ─────────────────────────────────────────────────────

def process_file(
    audio_path: Path,
    output_dir: Path,
    cfg: dict,
    meeting_type: str | None = None,
    transcript_only: bool = False,
    model=None,
) -> Path | None:
    print(f"\n{'─' * 60}")
    print(f"▶ {audio_path.name}")

    if not audio_path.exists():
        print("  ERROR: file not found", file=sys.stderr)
        return None

    date_str = recording_date(audio_path)

    transcript, _ = transcribe_file(audio_path, model or load_whisper(cfg), cfg)
    if not transcript.strip():
        print("  WARNING: empty transcript — check the audio file.", file=sys.stderr)
        record_processed([audio_path], "empty")
        return None

    # Save the transcript first: it is kept either way, and it survives a failed summary.
    tpath = save_transcript(transcript, output_dir, date_str, audio_path.stem)

    mtype = resolve_meeting_type(audio_path, transcript, meeting_type, cfg)
    print(f"  Type: {mtype}")

    if transcript_only:
        record_processed([audio_path], "transcript", tpath, mtype, tpath)
        return tpath

    summary = summarize(transcript, mtype, date_str, cfg)
    if not summary:
        print(f"  Summarisation failed — transcript kept at {tpath}", file=sys.stderr)
        record_processed([audio_path], "transcript", tpath, mtype, tpath)
        return tpath

    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = derive_output_path(summary, audio_path, date_str, output_dir)
    out_path.write_text(assemble_output(summary, transcript, cfg), encoding="utf-8")
    print(f"  ✓ {out_path}")
    record_processed([audio_path], "done", out_path, mtype, tpath)
    return out_path


def process_group(
    files: list[Path],
    output_dir: Path,
    cfg: dict,
    meeting_type: str | None = None,
    transcript_only: bool = False,
    llm_check: bool = False,
) -> Path | None:
    """Transcribe a group of related files, (optionally) verify, merge, then summarise."""
    if len(files) == 1:
        return process_file(files[0], output_dir, cfg, meeting_type, transcript_only)

    print(f"\n{'─' * 60}")
    print(f"▶ Merging {len(files)} files into one session:")
    for f in files:
        ts = parse_filename_timestamp(f.stem)
        ts_str = f"  {ts.strftime('%H:%M')}" if ts else ""
        print(f"    {f.name}{ts_str}")

    # Load model once, transcribe each file in turn
    model = load_whisper(cfg)
    raw_pairs: list[tuple[Path, str]] = []
    for f in files:
        print(f"\n  [{len(raw_pairs)+1}/{len(files)}] {f.name}")
        transcript, _ = transcribe_file(f, model, cfg)
        raw_pairs.append((f, transcript))

    pairs: list[tuple[Path, str]] = []
    for f, transcript in raw_pairs:
        if transcript.strip():
            pairs.append((f, transcript))
        else:
            print(f"  WARNING: empty transcript for {f.name}", file=sys.stderr)
            record_processed([f], "empty")
    files = [f for f, _ in pairs]  # only these contribute to the merged session

    if not pairs:
        print("  ERROR: all transcripts empty.", file=sys.stderr)
        return None

    # Optional LLM relevance check on adjacent pairs — only meaningful for fallback path
    if llm_check and len(pairs) > 1:
        print("\n  Checking content relevance between segments...", flush=True)
        split_before: list[int] = []
        for i in range(len(pairs) - 1):
            _, ta = pairs[i]
            _, tb = pairs[i + 1]
            same = check_content_relevance(ta, tb, cfg)
            status = "✓ same" if same else "✗ different session"
            print(f"    segments {i+1}↔{i+2}: {status}")
            if not same:
                split_before.append(i + 1)

        if split_before:
            # Re-split into sub-groups and recurse
            boundaries = [0] + split_before + [len(pairs)]
            results = []
            for a, b in zip(boundaries, boundaries[1:]):
                subfiles = [p for p, _ in pairs[a:b]]
                results.append(
                    process_group(subfiles, output_dir, cfg, meeting_type, transcript_only, False)
                )
            return results[-1]

    merged = merge_transcripts(pairs)
    # Session date: timestamp of the first file if parseable, else its modified time
    date_str = recording_date(files[0])
    tpath = save_transcript(merged, output_dir, date_str, files[0].stem, merged=len(pairs) > 1)

    mtype = resolve_meeting_type(files[0], merged, meeting_type, cfg)
    print(f"\n  Type: {mtype} | Session date: {date_str}")

    if transcript_only:
        record_processed(files, "transcript", tpath, mtype, tpath)
        return tpath

    summary = summarize(merged, mtype, date_str, cfg)
    if not summary:
        print(f"  Summarisation failed — transcript kept at {tpath}", file=sys.stderr)
        record_processed(files, "transcript", tpath, mtype, tpath)
        return tpath

    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = derive_output_path(summary, files[0], date_str, output_dir)
    out_path.write_text(assemble_output(summary, merged, cfg), encoding="utf-8")
    print(f"  ✓ {out_path}")
    record_processed(files, "done", out_path, mtype, tpath)
    return out_path


# ─── summarize existing transcripts ──────────────────────────────────────────

def process_transcript_file(
    transcript_path: Path,
    output_dir: Path,
    cfg: dict,
    meeting_type: str | None = None,
) -> Path | None:
    """Summarise a saved .transcript.txt file. The transcript itself is kept."""
    print(f"\n{'─' * 60}")
    print(f"▶ {transcript_path.name}")

    transcript = transcript_path.read_text(encoding="utf-8").strip()
    if not transcript:
        print("  WARNING: empty transcript file.", file=sys.stderr)
        return None

    # Derive a plausible anchor path and date from the filename
    # Expected pattern: "YYYY-MM-DD <stem>.transcript.txt"
    m = re.match(r"(\d{4}-\d{2}-\d{2})\s+(.+?)(?:\s*\(merged\))?\.transcript\.txt$",
                 transcript_path.name, re.I)
    if m:
        date_str, stem = m.group(1), m.group(2)
        # A timestamp in the recording's own name beats the date prefix
        ts = parse_filename_timestamp(stem)
        if ts:
            date_str = ts.strftime("%Y-%m-%d")
    else:
        date_str = datetime.now().strftime("%Y-%m-%d")
        stem = transcript_path.stem

    anchor = transcript_path.with_name(stem)

    mtype = meeting_type or detect_meeting_type(anchor)
    if mtype == "general":
        print("  Inferring type from transcript...", end=" ", flush=True)
        mtype = infer_meeting_type(transcript, cfg)
        print(mtype)
    print(f"  Type: {mtype}")

    summary = summarize(transcript, mtype, date_str, cfg)
    if not summary:
        print("  Summarisation failed — transcript file unchanged.", file=sys.stderr)
        return None

    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = derive_output_path(summary, anchor, date_str, output_dir)
    out_path.write_text(assemble_output(summary, transcript, cfg), encoding="utf-8")
    promote_transcript(transcript_path, out_path, mtype)
    print(f"  ✓ {out_path}")
    return out_path


# ─── watch mode ───────────────────────────────────────────────────────────────

def watch_mode(
    input_dir: Path,
    output_dir: Path,
    cfg: dict,
    meeting_type: str | None,
    transcript_only: bool,
    force: bool = False,
) -> None:
    try:
        from watchdog.observers import Observer
        from watchdog.events import FileSystemEventHandler
    except ImportError:
        print("ERROR: watchdog not installed.  pip install watchdog", file=sys.stderr)
        sys.exit(1)

    in_flight: set[Path] = set()

    class _Handler(FileSystemEventHandler):
        def on_created(self, event):
            if event.is_directory:
                return
            path = Path(event.src_path).resolve()
            if path.suffix.lower() not in AUDIO_EXTS or path in in_flight:
                return
            in_flight.add(path)
            time.sleep(1.0)
            try:
                if not force and processed_entry(path, load_ledger(), transcript_only):
                    print(f"  Skipping {path.name} — already processed (--force to redo).")
                    return
                process_file(path, output_dir, cfg, meeting_type, transcript_only)
            except Exception as exc:
                print(f"  ERROR: {exc}", file=sys.stderr)
            finally:
                in_flight.discard(path)

    input_dir.mkdir(parents=True, exist_ok=True)
    print(f"Watching {input_dir}/ for audio files... (Ctrl+C to stop)")
    observer = Observer()
    observer.schedule(_Handler(), str(input_dir), recursive=False)
    observer.start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        observer.stop()
        observer.join()


# ─── CLI ──────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        prog="transmizer",
        description="Transcribe and summarize audio recordings locally",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=dedent("""\
            Examples:
              python transmizer.py                         # process what is new in input/
              python transmizer.py meeting.mp3             # process a specific file
              python transmizer.py --processed             # list what has been processed
              python transmizer.py --force meeting.mp3     # process again anyway
              python transmizer.py --type medical appt.m4a
              python transmizer.py --watch                 # watch input/ for new files
              python transmizer.py --transcript-only       # transcribe without summarising
              python transmizer.py --no-merge              # process each file separately
              python transmizer.py --merge-gap 30         # tighten grouping to 30 min
              python transmizer.py --merge-llm-check      # verify with LLM before merging

            Meeting type is auto-detected from the filename:
              1on1_*, oneone_*    → 1on1
              doctor_*, medical_* → medical
              meeting_*, sync_*   → work
              (anything else)     → general

            Add your own type by dropping a .md file in prompts/.
            Use {date} and {transcript} as placeholders.
        """),
    )
    parser.add_argument("files", nargs="*", type=Path, help="Audio file(s) to process")
    parser.add_argument(
        "--type", "-t",
        help="Override meeting type (must match a prompts/*.md stem)",
    )
    parser.add_argument("--watch", "-w", action="store_true", help="Watch input/ for new files")
    parser.add_argument(
        "--output", "-o",
        type=Path,
        default=Path("output"),
        help="Output directory (default: ./output/)",
    )
    parser.add_argument(
        "--whisper-model",
        metavar="MODEL",
        help="Whisper model: tiny.en / base.en / small.en / medium.en / large-v3",
    )
    parser.add_argument(
        "--translate",
        action="store_true",
        help="Translate non-English speech to English while transcribing "
             "(use with a multilingual model, e.g. --whisper-model large-v3)",
    )
    parser.add_argument(
        "--language",
        metavar="CODE",
        help="Spoken language code (e.g. hi, gu, es); default is auto-detect",
    )
    parser.add_argument(
        "--ollama-model",
        metavar="MODEL",
        help="Ollama model (e.g. qwen3-coder:30b, llava-llama3)",
    )
    parser.add_argument(
        "--config", "-c",
        type=Path,
        default=Path("config.yaml"),
        help="Config file (default: ./config.yaml)",
    )
    parser.add_argument(
        "--transcript-only",
        action="store_true",
        help="Only transcribe; skip summarisation",
    )
    parser.add_argument(
        "--no-transcript",
        action="store_true",
        help="Exclude transcript from output markdown",
    )
    # merge flags
    parser.add_argument(
        "--no-merge",
        action="store_true",
        help="Process each file independently instead of grouping by session",
    )
    parser.add_argument(
        "--merge-gap",
        type=float,
        metavar="MINS",
        help="Max gap in minutes between files in the same group (default from config, 60)",
    )
    parser.add_argument(
        "--merge-llm-check",
        action="store_true",
        help="Use LLM to verify content relevance before merging adjacent files",
    )
    parser.add_argument(
        "--summarize-transcripts",
        action="store_true",
        help="Summarise saved transcripts in <output>/transcripts that have no note yet "
             "(no re-transcription)",
    )
    parser.add_argument(
        "--skip-processed",
        action="store_true",
        help="Also skip input files whose name appears in an output filename "
             "(for files processed before processed.json existed)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Process files even if processed.json says they are already done",
    )
    parser.add_argument(
        "--mark-processed",
        action="store_true",
        help="Record the given files (or everything in input/) as processed without running them",
    )
    parser.add_argument(
        "--processed",
        action="store_true",
        help="List the files recorded in processed.json and exit",
    )
    args = parser.parse_args()

    if args.processed:
        print_processed()
        return

    cfg = load_config(args.config)
    if args.whisper_model:
        cfg["whisper"]["model"] = args.whisper_model
    if args.translate:
        if cfg["whisper"]["model"].endswith(".en"):
            parser.error("--translate needs a multilingual model, e.g. --whisper-model large-v3")
        cfg["whisper"]["task"] = "translate"
    if args.language:
        cfg["whisper"]["language"] = args.language
    if args.ollama_model:
        cfg["ollama"]["model"] = args.ollama_model
    if args.no_transcript:
        cfg["output"]["include_transcript"] = False
    if args.merge_gap is not None:
        cfg["merge"]["gap_minutes"] = args.merge_gap
    if args.merge_llm_check:
        cfg["merge"]["llm_check"] = True
    do_merge = not args.no_merge

    if args.watch:
        watch_mode(Path("input"), args.output, cfg, args.type, args.transcript_only, args.force)
        return

    # Re-summarize existing transcripts without re-transcribing
    if args.summarize_transcripts:
        adopt_loose_transcripts(args.output)
        tdir = transcripts_dir(args.output)
        transcript_files = sorted(tdir.glob("*.transcript.txt"))
        if not transcript_files:
            print(f"No *.transcript.txt files found in {tdir}/")
            sys.exit(0)
        if not args.force:
            ledger = load_ledger()
            todo = [t for t in transcript_files if not transcript_summarised(t.name, ledger)]
            if len(todo) < len(transcript_files):
                print(f"Skipping {len(transcript_files) - len(todo)} transcript(s) that "
                      "already have a note (--force to redo).")
            transcript_files = todo
            if not transcript_files:
                print("Nothing new to summarise.")
                sys.exit(0)
        print(f"Found {len(transcript_files)} transcript file(s) to summarise.")
        errors: list[tuple] = []
        for tf in transcript_files:
            try:
                process_transcript_file(tf, args.output, cfg, args.type)
            except Exception as exc:
                print(f"  ERROR on {tf.name}: {exc}", file=sys.stderr)
                errors.append((tf, exc))
        print(f"\n{'─' * 60}")
        print(f"Done. Output → {args.output}/")
        if errors:
            sys.exit(1)
        return

    # Collect files
    if args.files:
        audio_files = [f for f in args.files if f.suffix.lower() in AUDIO_EXTS]
        for f in args.files:
            if f.suffix.lower() not in AUDIO_EXTS:
                print(f"Skipping {f} — unsupported extension", file=sys.stderr)
    else:
        input_dir = Path("input")
        if not input_dir.exists():
            input_dir.mkdir()
            print("Created input/ — drop audio files there and re-run.")
            sys.exit(0)
        audio_files = sorted(
            f for f in input_dir.iterdir() if f.suffix.lower() in AUDIO_EXTS
        )

    audio_files = dedup_by_stem(audio_files)

    if args.mark_processed:
        present = [f for f in audio_files if f.exists()]
        for f in present:
            record_processed([f], "marked")
        print(f"Marked {len(present)} file(s) as processed in {LEDGER_PATH.name}.")
        return

    # Skip files that processed.json already has an outcome for
    skipped_known = 0
    if not args.force:
        ledger = load_ledger()
        fresh = [
            f for f in audio_files
            if not (f.exists() and processed_entry(f, ledger, args.transcript_only))
        ]
        skipped_known = len(audio_files) - len(fresh)
        audio_files = fresh
        if skipped_known:
            print(f"Skipping {skipped_known} already-processed file(s) "
                  "(--processed to list, --force to redo).")

    # Skip files whose stem already appears in any output filename
    if args.skip_processed and args.output.exists():
        existing = {f.name for f in args.output.iterdir()}
        def _already_processed(f: Path) -> bool:
            return any(f.stem in name for name in existing)
        before = len(audio_files)
        audio_files = [f for f in audio_files if not _already_processed(f)]
        skipped = before - len(audio_files)
        if skipped:
            print(f"Skipping {skipped} already-processed file(s).")

    if not audio_files:
        print("Nothing new to process." if skipped_known else "No audio files found.")
        sys.exit(0)

    errors: list[tuple] = []
    gap = cfg["merge"]["gap_minutes"]
    llm_check = cfg["merge"]["llm_check"]

    if do_merge and len(audio_files) > 1:
        groups = group_files(audio_files, gap)
        print(
            f"Found {len(audio_files)} file(s) → {len(groups)} session group(s)"
            f" (gap ≤ {gap:.0f} min). Use --no-merge to process files individually."
        )
        for i, group in enumerate(groups, 1):
            ts = parse_filename_timestamp(group[0].stem)
            label = ts.strftime("%Y-%m-%d %H:%M") if ts else group[0].name
            print(f"\nGroup {i}/{len(groups)}: {len(group)} file(s) starting {label}")
            try:
                process_group(group, args.output, cfg, args.type, args.transcript_only, llm_check)
            except Exception as exc:
                print(f"  ERROR: {exc}", file=sys.stderr)
                errors.append((group, exc))
    else:
        print(f"Processing {len(audio_files)} file(s) individually...")
        for af in audio_files:
            try:
                process_file(af, args.output, cfg, args.type, args.transcript_only)
            except Exception as exc:
                print(f"  ERROR on {af.name}: {exc}", file=sys.stderr)
                errors.append((af, exc))

    print(f"\n{'─' * 60}")
    print(f"Done. Output → {args.output}/")
    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
