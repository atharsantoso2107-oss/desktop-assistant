"""Fungsi-fungsi aksi (tools) yang bisa dipanggil oleh LLM.

Semua fungsi mengembalikan dict yang JSON-serializable, supaya gampang
dikirim balik ke Claude sebagai tool_result.
"""

from __future__ import annotations

import difflib
import os
import platform
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Iterator

# --------------------------------------------------------------------------
# Konfigurasi
# --------------------------------------------------------------------------

OS_NAME = platform.system()  # "Windows", "Linux", "Darwin"
HOME = Path.home()

# Folder default yang dicari kalau search_path tidak diberikan.
DEFAULT_SEARCH_DIRS = [HOME / name for name in ("Documents", "Downloads", "Desktop")]

MAX_RESULTS = 20
MAX_FILES_SCANNED = 50_000           # batas jumlah file yang di-walk per pencarian
MAX_CONTENT_FILE_SIZE = 20 * 1024**2  # 20 MB, file lebih besar dilewati saat cari isi
SEARCH_TIMEOUT_SEC = 25

CONTENT_EXTENSIONS = {".txt", ".md", ".pdf", ".docx", ".csv", ".log", ".json", ".py"}

# Folder yang di-skip karena biasanya besar & tidak relevan.
SKIP_DIRS = {
    ".git", ".svn", ".hg", "node_modules", "__pycache__", ".venv", "venv",
    ".cache", ".npm", ".cargo", ".rustup", ".gradle", ".m2", ".local",
    "AppData", "Application Data", "$Recycle.Bin", "System Volume Information",
    "site-packages", "dist-packages", ".Trash", "snap",
}

# Ekstensi yang tidak boleh dibuka otomatis (bisa mengeksekusi kode).
BLOCKED_OPEN_EXTENSIONS = {
    ".exe", ".bat", ".cmd", ".com", ".msi", ".ps1", ".vbs", ".js", ".jse",
    ".wsf", ".scr", ".pif", ".reg", ".sh", ".bash", ".run", ".bin", ".appimage",
    ".desktop", ".jar", ".lnk",
}


# --------------------------------------------------------------------------
# Helper
# --------------------------------------------------------------------------

def _resolve_search_dirs(search_path: str | None) -> list[Path]:
    if search_path:
        p = Path(os.path.expandvars(os.path.expanduser(search_path)))
        return [p] if p.exists() else []
    dirs = [d for d in DEFAULT_SEARCH_DIRS if d.is_dir()]
    return dirs or [HOME]


def _walk_files(roots: list[Path]) -> Iterator[Path]:
    """Walk file secara rekursif, skip folder tersembunyi/berat, dengan batas jumlah & waktu."""
    deadline = time.monotonic() + SEARCH_TIMEOUT_SEC
    count = 0
    for root in roots:
        if root.is_file():
            yield root
            continue
        for dirpath, dirnames, filenames in os.walk(root, onerror=lambda e: None):
            dirnames[:] = [
                d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")
            ]
            for fname in filenames:
                count += 1
                if count > MAX_FILES_SCANNED or time.monotonic() > deadline:
                    return
                yield Path(dirpath) / fname


def _file_info(path: Path, **extra: Any) -> dict[str, Any]:
    try:
        st = path.stat()
        size, mtime = st.st_size, st.st_mtime
    except OSError:
        size, mtime = None, None
    info = {
        "name": path.name,
        "path": str(path),
        "size_bytes": size,
        "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime)) if mtime else None,
    }
    info.update(extra)
    return info


def _name_score(query: str, filename: str) -> float:
    """Skor fuzzy 0..1 antara query dan nama file."""
    q = query.lower().strip()
    name = filename.lower()
    stem = Path(name).stem
    if q == name or q == stem:
        return 1.0
    if q in name:
        # substring match: makin panjang porsi query di nama, makin tinggi
        return 0.85 + 0.15 * (len(q) / max(len(name), 1))
    tokens = [t for t in q.replace("_", " ").replace("-", " ").split() if t]
    if tokens and all(t in name for t in tokens):
        return 0.8
    return max(
        difflib.SequenceMatcher(None, q, name).ratio(),
        difflib.SequenceMatcher(None, q, stem).ratio(),
    )


# ---- ekstraksi teks per format -------------------------------------------

def _read_text_plain(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="ignore")


def _read_text_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        return ""
    try:
        reader = PdfReader(str(path))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception:
        return ""


def _read_text_docx(path: Path) -> str:
    try:
        import docx  # python-docx
    except ImportError:
        return ""
    try:
        d = docx.Document(str(path))
        parts = [p.text for p in d.paragraphs]
        for table in d.tables:
            for row in table.rows:
                parts.extend(cell.text for cell in row.cells)
        return "\n".join(parts)
    except Exception:
        return ""


_READERS: dict[str, Callable[[Path], str]] = {
    ".pdf": _read_text_pdf,
    ".docx": _read_text_docx,
}


def _extract_text(path: Path) -> str:
    reader = _READERS.get(path.suffix.lower(), _read_text_plain)
    try:
        return reader(path)
    except Exception:
        return ""


def _snippet(text: str, query: str, width: int = 80) -> str:
    idx = text.lower().find(query.lower())
    if idx < 0:
        return ""
    start = max(0, idx - width)
    end = min(len(text), idx + len(query) + width)
    snippet = " ".join(text[start:end].split())
    return ("…" if start > 0 else "") + snippet + ("…" if end < len(text) else "")


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------

def search_file_by_name(query: str, search_path: str | None = None) -> dict[str, Any]:
    """Cari file berdasarkan nama (fuzzy match)."""
    if not query or not query.strip():
        return {"error": "query kosong"}
    roots = _resolve_search_dirs(search_path)
    if not roots:
        return {"error": f"folder tidak ditemukan: {search_path}"}

    threshold = 0.6
    scored: list[tuple[float, Path]] = []
    for path in _walk_files(roots):
        score = _name_score(query, path.name)
        if score >= threshold:
            scored.append((score, path))

    scored.sort(key=lambda x: x[0], reverse=True)
    results = [_file_info(p, match_score=round(s, 2)) for s, p in scored[:MAX_RESULTS]]
    return {
        "query": query,
        "searched_in": [str(r) for r in roots],
        "total_matches": len(scored),
        "results": results,
    }


def search_file_by_content(query: str, search_path: str | None = None) -> dict[str, Any]:
    """Cari file yang isinya mengandung kata/frasa tertentu (case-insensitive)."""
    if not query or not query.strip():
        return {"error": "query kosong"}
    roots = _resolve_search_dirs(search_path)
    if not roots:
        return {"error": f"folder tidak ditemukan: {search_path}"}

    q = query.lower()
    results: list[dict[str, Any]] = []
    scanned = 0
    for path in _walk_files(roots):
        if path.suffix.lower() not in CONTENT_EXTENSIONS:
            continue
        try:
            if path.stat().st_size > MAX_CONTENT_FILE_SIZE:
                continue
        except OSError:
            continue
        scanned += 1
        text = _extract_text(path)
        if q in text.lower():
            results.append(_file_info(path, snippet=_snippet(text, query)))
            if len(results) >= MAX_RESULTS:
                break

    return {
        "query": query,
        "searched_in": [str(r) for r in roots],
        "files_scanned": scanned,
        "supported_types": sorted(CONTENT_EXTENSIONS),
        "results": results,
    }


def open_file(path: str) -> dict[str, Any]:
    """Buka file/folder pakai aplikasi default OS."""
    p = Path(os.path.expandvars(os.path.expanduser(path)))
    if not p.exists():
        return {"error": f"file tidak ditemukan: {p}"}
    if p.is_file() and p.suffix.lower() in BLOCKED_OPEN_EXTENSIONS:
        return {"error": f"demi keamanan, file executable ({p.suffix}) tidak dibuka otomatis: {p}"}
    try:
        if OS_NAME == "Windows":
            os.startfile(str(p))  # type: ignore[attr-defined]
        elif OS_NAME == "Darwin":
            subprocess.Popen(["open", str(p)])
        else:
            subprocess.Popen(
                ["xdg-open", str(p)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
    except Exception as e:  # noqa: BLE001
        return {"error": f"gagal membuka file: {e}"}
    return {"opened": str(p)}


def list_recent_files(folder: str | None = None, n: int = 10) -> dict[str, Any]:
    """List n file terbaru (berdasarkan waktu modifikasi) di folder tertentu, rekursif."""
    roots = _resolve_search_dirs(folder)
    if not roots:
        return {"error": f"folder tidak ditemukan: {folder}"}
    n = max(1, min(int(n or 10), 50))

    entries: list[tuple[float, Path]] = []
    for path in _walk_files(roots):
        try:
            entries.append((path.stat().st_mtime, path))
        except OSError:
            continue
    entries.sort(key=lambda x: x[0], reverse=True)
    return {
        "folder": [str(r) for r in roots],
        "results": [_file_info(p) for _, p in entries[:n]],
    }


# --------------------------------------------------------------------------
# Skema tool untuk Claude + dispatcher
# --------------------------------------------------------------------------

_PATH_HINT = (
    "Opsional. Folder untuk dicari (boleh pakai ~). Kalau kosong, cari di "
    "Documents, Downloads, dan Desktop milik user."
)

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "search_file_by_name",
        "description": (
            "Cari file di komputer user berdasarkan NAMA file (fuzzy match, tidak case-sensitive). "
            "Pakai ini kalau user menyebut nama file atau sebagian nama file. "
            "Mengembalikan daftar file dengan path lengkap, ukuran, dan waktu modifikasi."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Nama atau sebagian nama file, mis. 'laporan.pdf' atau 'laporan'."},
                "search_path": {"type": "string", "description": _PATH_HINT},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_file_by_content",
        "description": (
            "Cari file yang ISINYA mengandung kata atau frasa tertentu. Mendukung .txt, .md, .pdf, "
            ".docx, .csv, .log, .json, .py. Lebih lambat dari pencarian nama; pakai kalau user "
            "bertanya tentang isi/kata di dalam file."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Kata atau frasa yang dicari di dalam isi file."},
                "search_path": {"type": "string", "description": _PATH_HINT},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "open_file",
        "description": (
            "Buka file atau folder dengan aplikasi default OS. Hanya panggil kalau user memang "
            "minta membuka file, dan path-nya sudah pasti (dari hasil pencarian sebelumnya)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path lengkap file/folder yang akan dibuka."},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_recent_files",
        "description": "Tampilkan file yang paling baru diubah di sebuah folder (rekursif).",
        "input_schema": {
            "type": "object",
            "properties": {
                "folder": {"type": "string", "description": _PATH_HINT},
                "n": {"type": "integer", "description": "Jumlah file (1-50). Default 10."},
            },
            "required": [],
            "additionalProperties": False,
        },
    },
]

TOOL_FUNCTIONS: dict[str, Callable[..., dict[str, Any]]] = {
    "search_file_by_name": search_file_by_name,
    "search_file_by_content": search_file_by_content,
    "open_file": open_file,
    "list_recent_files": list_recent_files,
}


def execute_tool(name: str, tool_input: dict[str, Any]) -> dict[str, Any]:
    """Jalankan tool berdasarkan nama. Error dikembalikan sebagai dict, tidak di-raise."""
    func = TOOL_FUNCTIONS.get(name)
    if func is None:
        return {"error": f"tool tidak dikenal: {name}"}
    if not isinstance(tool_input, dict):
        return {"error": "input tool harus berupa object"}
    try:
        return func(**tool_input)
    except TypeError as e:
        return {"error": f"argumen tidak valid untuk {name}: {e}"}
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {e}"}


if __name__ == "__main__":  # quick manual test: python tools.py <query>
    import json

    q = sys.argv[1] if len(sys.argv) > 1 else "readme"
    print(json.dumps(search_file_by_name(q), indent=2, ensure_ascii=False))
