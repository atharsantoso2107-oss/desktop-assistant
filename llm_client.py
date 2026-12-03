"""Komunikasi ke Claude API + tool calling loop."""

from __future__ import annotations

import json
import os
import platform
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import anthropic

from tools import TOOL_SCHEMAS, execute_tool

MODEL = os.environ.get("ASSISTANT_MODEL", "claude-opus-5-5")
# "low" = respons cepat untuk perintah sederhana; naikkan ke "medium"/"high" kalau perlu.
EFFORT = os.environ.get("ASSISTANT_EFFORT", "low")
MAX_TOKENS = 16000
MAX_TOOL_ROUNDS = 8

SYSTEM_PROMPT = f"""Kamu adalah asisten desktop yang membantu user mencari dan membuka file di komputernya.
OS user: {platform.system()}. Home directory: {Path.home()}.

Pedoman:
- Pakai tools yang tersedia untuk menjalankan perintah user; jangan mengarang path file.
- Kalau user menyebut nama file, pakai search_file_by_name. Kalau user menanyakan kata/isi di dalam file, pakai search_file_by_content.
- Kalau user bilang "buka"/"open" dan file-nya jelas (satu hasil yang cocok), langsung panggil open_file. Kalau ada beberapa kandidat, tampilkan daftarnya dan biarkan user memilih.
- Kalau tidak ketemu di folder default, coba cari di home directory ({Path.home()}) sebelum menyerah.
- Jawab singkat dalam bahasa yang dipakai user (default Bahasa Indonesia). Sebut nama file dan folder-nya; UI akan menampilkan tombol untuk membuka setiap file yang ditemukan, jadi tidak perlu menulis ulang semua path lengkap.
"""


@dataclass
class AssistantReply:
    text: str
    files: list[dict[str, Any]] = field(default_factory=list)
    error: bool = False


class AssistantClient:
    """Menyimpan riwayat percakapan dan menjalankan loop tool calling."""

    def __init__(self) -> None:
        # Anthropic() otomatis membaca ANTHROPIC_API_KEY dari environment variable.
        self.client = anthropic.Anthropic()
        self.messages: list[dict[str, Any]] = []

    def reset(self) -> None:
        self.messages = []

    def ask(
        self,
        user_text: str,
        on_status: Callable[[str], None] | None = None,
    ) -> AssistantReply:
        status = on_status or (lambda _msg: None)
        checkpoint = len(self.messages)
        self.messages.append({"role": "user", "content": user_text})
        found_files: dict[str, dict[str, Any]] = {}

        try:
            for _ in range(MAX_TOOL_ROUNDS):
                status("Berpikir…")
                response = self.client.beta.messages.create(
                    model=MODEL,
                    max_tokens=MAX_TOKENS,
                    system=SYSTEM_PROMPT,
                    tools=TOOL_SCHEMAS,
                    messages=self.messages,
                    output_config={"effort": EFFORT},
                    # Kalau classifier keamanan menolak, API otomatis coba ulang di model lain.
                    betas=["server-side-fallback-2026-07-01"],
                    fallbacks="default",
                )

                # Simpan seluruh content (termasuk thinking block) apa adanya.
                self.messages.append({"role": "assistant", "content": response.content})

                if response.stop_reason == "refusal":
                    return AssistantReply("Maaf, permintaan ini tidak bisa diproses.", error=True)

                if response.stop_reason == "pause_turn":
                    continue

                tool_uses = [b for b in response.content if b.type == "tool_use"]
                if response.stop_reason != "tool_use" or not tool_uses:
                    text = "\n".join(b.text for b in response.content if b.type == "text").strip()
                    if response.stop_reason == "max_tokens":
                        text += "\n\n(Jawaban terpotong.)"
                    return AssistantReply(text or "(tidak ada jawaban)", list(found_files.values()))

                # Jalankan semua tool, kirim balik semua hasil dalam SATU user message.
                tool_results = []
                for tu in tool_uses:
                    status(_status_text(tu.name, tu.input))
                    result = execute_tool(tu.name, tu.input)
                    for item in result.get("results", []) or []:
                        if isinstance(item, dict) and "path" in item:
                            found_files.setdefault(item["path"], item)
                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": tu.id,
                        "content": json.dumps(result, ensure_ascii=False),
                        "is_error": "error" in result,
                    })
                self.messages.append({"role": "user", "content": tool_results})

            return AssistantReply(
                "Terlalu banyak langkah, coba perintah yang lebih spesifik.",
                list(found_files.values()),
                error=True,
            )

        except anthropic.AuthenticationError:
            err = "API key tidak valid / belum di-set. Set environment variable ANTHROPIC_API_KEY."
        except anthropic.RateLimitError:
            err = "Kena rate limit API. Coba lagi sebentar lagi."
        except anthropic.APIStatusError as e:
            err = f"Error dari API ({e.status_code}): {e.message}"
        except anthropic.APIConnectionError:
            err = "Tidak bisa terhubung ke Claude API. Cek koneksi internet."

        # Kalau gagal, kembalikan riwayat ke kondisi sebelum perintah ini
        # supaya percakapan berikutnya tetap valid.
        del self.messages[checkpoint:]
        return AssistantReply(err, list(found_files.values()), error=True)


def _status_text(name: str, args: dict[str, Any]) -> str:
    labels = {
        "search_file_by_name": "Mencari nama file",
        "search_file_by_content": "Mencari isi file",
        "open_file": "Membuka file",
        "list_recent_files": "Mengambil file terbaru",
    }
    detail = args.get("query") or args.get("path") or args.get("folder") or ""
    return f"{labels.get(name, name)}… {detail}".strip()


if __name__ == "__main__":  # mode CLI untuk testing tanpa GUI
    bot = AssistantClient()
    while True:
        try:
            q = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not q:
            continue
        reply = bot.ask(q, on_status=lambda s: print(f"  [{s}]"))
        print(reply.text)
        for f in reply.files:
            print("  -", f["path"])
