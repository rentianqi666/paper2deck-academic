"""Small, dependency-light helpers shared by the paper2deck pipeline."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import Any, Iterable, Optional


# ---------------------------------------------------------------------------
# IO
# ---------------------------------------------------------------------------

def read_json(path: Path, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return default
    except Exception:
        return default


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(tmp, path)


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        if not text.endswith("\n"):
            handle.write("\n")
    os.replace(tmp, path)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def relpath(path: Path, start: Path) -> str:
    try:
        return str(path.resolve().relative_to(start.resolve())).replace("\\", "/")
    except Exception:
        return path.name


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


# ---------------------------------------------------------------------------
# Text
# ---------------------------------------------------------------------------

_LIGATURES = {
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
    "\u00ad": "",
    "\u2010": "-",
    "\u2011": "-",
    "\u2012": "-",
    "\u2013": "-",
    "\u2014": "-",
    "\u2212": "-",
    "\u00a0": " ",
    "\u2009": " ",
    "\u202f": " ",
    "\u200b": "",
}


def normalize_text(text: str) -> str:
    """Normalize unicode, ligatures, dashes, and whitespace for matching."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", str(text))
    for old, new in _LIGATURES.items():
        text = text.replace(old, new)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def one_line(text: str) -> str:
    return re.sub(r"\s+", " ", normalize_text(text)).strip()


def text_key(text: str) -> str:
    """Aggressive key for substring matching across PDF line breaks/hyphenation."""
    text = normalize_text(text).lower()
    text = re.sub(r"-\s*\n\s*", "", text)
    text = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", text)
    return text


def sentence_split(text: str) -> list[str]:
    """Sentence splitter that protects common abbreviations and decimals."""
    text = one_line(text)
    if not text:
        return []
    # Protect abbreviations and initials.
    protected = text
    replacements = {
        "e.g.": "e@@g@@",
        "i.e.": "i@@e@@",
        "et al.": "et@@al@@",
        "Fig.": "Fig@@",
        "Figs.": "Figs@@",
        "Eq.": "Eq@@",
        "Eqs.": "Eqs@@",
        "Ref.": "Ref@@",
        "Sec.": "Sec@@",
        "vs.": "vs@@",
        "approx.": "approx@@",
        "No.": "No@@",
        "cf.": "cf@@",
        "resp.": "resp@@",
    }
    for old, new in replacements.items():
        protected = protected.replace(old, new)
    protected = re.sub(r"\b([A-Z])\.", r"\1@@", protected)
    # Protect decimal points: 86.4 must not split into "86." and "4".
    protected = re.sub(r"(\d)\.(\d)", r"\1@@\2", protected)
    parts = re.split(
        r"(?<=[.!?。！？])\s*(?=[A-Z0-9\u4e00-\u9fff\"“”‘’(（])",
        protected,
    )
    out: list[str] = []
    for part in parts:
        part = part.replace("@@", ".")
        part = part.strip()
        if part:
            out.append(part)
    return out


def clip_text(text: str, limit: int, ellipsis: str = "") -> str:
    text = one_line(text)
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    cut = cut.rstrip(" ,;:-")
    return cut + ellipsis


def remove_citations(text: str) -> str:
    text = re.sub(r"\[[0-9,\-–\s]+\]", "", text)
    text = re.sub(r"\([A-Z][A-Za-z.\-]+(?:\s+et\s+al\.?)?,\s*(?:19|20)\d{2}[a-z]?(?:;\s*[^)]*)?\)", "", text)
    text = re.sub(r"\b(?:19|20)\d{2}[a-z]?\b(?=\s*[\).,;])", "", text)
    text = re.sub(r"\s{2,}", " ", text)
    return text.strip(" ,;:")


def detect_language(text: str) -> str:
    sample = text[:12000]
    cjk = len(re.findall(r"[\u4e00-\u9fff]", sample))
    latin = len(re.findall(r"[A-Za-z]", sample))
    if cjk >= 40 and cjk > latin * 0.25:
        return "zh"
    return "en"


def count_cjk(text: str) -> int:
    return len(re.findall(r"[\u4e00-\u9fff]", text))


def slugify(text: str, fallback: str = "paper") -> str:
    text = normalize_text(text).lower()
    text = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "-", text).strip("-")
    return (text[:60] or fallback).strip("-")


def short_title(title: str, limit: int = 58) -> str:
    title = one_line(title)
    title = re.sub(r"^arxiv:\s*[0-9.]+v?\d*\s*", "", title, flags=re.I)
    if len(title) <= limit:
        return title
    # Prefer a colon / dash boundary if it leaves a meaningful title.
    for sep in (": ", " - ", " — "):
        if sep in title:
            head = title.split(sep, 1)[0].strip()
            if 12 <= len(head) <= limit:
                return head
    return clip_text(title, limit)


# ---------------------------------------------------------------------------
# Numbers
# ---------------------------------------------------------------------------

NUMBER_RE = re.compile(
    r"(?<![\w.])"
    r"([-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[-+]?\d+(?:\.\d+)?)"
    r"\s*"
    r"(%|‰|×|x|X|ms|us|µs|ns|s|sec|seconds?|min|minutes?|h|hours?|"
    r"GB|MB|KB|TB|PB|K|M|B|bn|million|billion|trillion|"
    r"°C|K|dB|dBi|Hz|kHz|MHz|GHz|"
    r"F1|BLEU|ROUGE(?:-[12L])?|AUROC|AUC|IoU|mAP|RMSE|MAE|MSE|"
    r"FLOPs?|params?|tokens?|samples?|images?|examples?|cases?|"
    r"percentage points?|个百分点|百分点|pp|points?|times?)"
    r"(?![A-Za-z])",
    re.IGNORECASE,
)


def numeric_tokens(text: str) -> list[str]:
    out = []
    for match in NUMBER_RE.finditer(text):
        out.append(match.group(0).strip())
    return out


def canonical_number(token: str) -> tuple[str, str]:
    match = NUMBER_RE.search(token)
    if not match:
        return token.strip(), ""
    value = match.group(1).replace(",", "")
    unit = (match.group(2) or "").strip().lower()
    try:
        number = float(value)
        if number.is_integer():
            value = str(int(number))
        else:
            value = ("%.10f" % number).rstrip("0").rstrip(".")
    except ValueError:
        pass
    return value, unit


def number_in_text(token: str, text: str) -> bool:
    value, unit = canonical_number(token)
    if not value:
        return False
    haystack = normalize_text(text).lower().replace(",", "")
    escaped = re.escape(value)
    if re.search(r"(?<![\d.])" + escaped + r"(?![\d])", haystack):
        return True
    # Allow a rounded/percent variant only for the same unit.
    if unit in ("%", "percent"):
        return bool(re.search(r"(?<![\d.])" + escaped + r"\s*(?:%|percent)", haystack))
    return False


# ---------------------------------------------------------------------------
# Subprocess / environment
# ---------------------------------------------------------------------------

def which(*names: str) -> Optional[str]:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def run_command(
    command: list[str],
    cwd: Optional[Path] = None,
    timeout: int = 180,
    env: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    try:
        completed = subprocess.run(
            command,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
        )
        return {
            "ok": completed.returncode == 0,
            "returncode": completed.returncode,
            "stdout": (completed.stdout or "")[-8000:],
            "stderr": (completed.stderr or "")[-8000:],
            "command": command,
        }
    except FileNotFoundError:
        return {"ok": False, "returncode": 127, "stdout": "", "stderr": "command not found", "command": command}
    except subprocess.TimeoutExpired:
        return {"ok": False, "returncode": 124, "stdout": "", "stderr": "timeout", "command": command}
    except Exception as exc:  # pragma: no cover - defensive
        return {"ok": False, "returncode": 1, "stdout": "", "stderr": str(exc), "command": command}


def python_package_available(name: str) -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def safe_float(value: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def safe_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def unique(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = item.strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(item.strip())
    return out


def jaccard(a: str, b: str) -> float:
    words_a = set(re.findall(r"[a-z0-9\u4e00-\u9fff]{2,}", a.lower()))
    words_b = set(re.findall(r"[a-z0-9\u4e00-\u9fff]{2,}", b.lower()))
    if not words_a or not words_b:
        return 0.0
    return len(words_a & words_b) / len(words_a | words_b)


def human_bytes(value: int) -> str:
    if value < 1024:
        return f"{value} B"
    if value < 1024 * 1024:
        return f"{value / 1024:.1f} KB"
    return f"{value / (1024 * 1024):.2f} MB"
