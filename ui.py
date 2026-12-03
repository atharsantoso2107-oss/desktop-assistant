"""Popup GUI (customtkinter).

Tkinter tidak thread-safe, jadi:
- thread lain (hotkey listener, worker LLM) hanya boleh memasukkan event ke `self._events`;
- event itu diproses di thread GUI lewat polling `after()`.
"""

from __future__ import annotations

import os
import queue
import threading
from pathlib import Path
from typing import Any, Callable

import customtkinter as ctk

from llm_client import AssistantClient, AssistantReply
from tools import open_file

WIDTH, HEIGHT = 640, 460
POLL_MS = 50


class AssistantPopup:
    def __init__(self, assistant: AssistantClient, on_quit: Callable[[], None] | None = None) -> None:
        self.assistant = assistant
        self.on_quit = on_quit
        self._events: "queue.Queue[tuple[str, Any]]" = queue.Queue()
        self._busy = False

        ctk.set_appearance_mode("system")
        ctk.set_default_color_theme("blue")

        self.root = ctk.CTk()
        self.root.title("Desktop Assistant")
        self.root.geometry(self._center_geometry())
        self.root.minsize(420, 260)
        self.root.attributes("-topmost", True)
        self.root.protocol("WM_DELETE_WINDOW", self.hide)  # tombol X = sembunyikan, bukan keluar
        self.root.bind("<Escape>", lambda _e: self.hide())

        self._build_widgets()
        self.root.after(POLL_MS, self._process_events)

    # ------------------------------------------------------------------ layout
    def _build_widgets(self) -> None:
        self.root.grid_columnconfigure(0, weight=1)
        self.root.grid_rowconfigure(2, weight=1)

        top = ctk.CTkFrame(self.root, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 4))
        top.grid_columnconfigure(0, weight=1)

        self.entry = ctk.CTkEntry(
            top, height=40, font=ctk.CTkFont(size=15),
            placeholder_text="Ketik perintah… mis. \"cariin file laporan.pdf\"",
        )
        self.entry.grid(row=0, column=0, sticky="ew")
        self.entry.bind("<Return>", lambda _e: self._submit())

        self.send_btn = ctk.CTkButton(top, text="Kirim", width=70, height=40, command=self._submit)
        self.send_btn.grid(row=0, column=1, padx=(8, 0))

        self.reset_btn = ctk.CTkButton(
            top, text="Baru", width=60, height=40, fg_color="gray40", hover_color="gray30",
            command=self._reset,
        )
        self.reset_btn.grid(row=0, column=2, padx=(8, 0))

        self.status = ctk.CTkLabel(self.root, text="Esc untuk menyembunyikan • Ctrl+Space untuk memanggil",
                                   anchor="w", text_color="gray55", font=ctk.CTkFont(size=12))
        self.status.grid(row=1, column=0, sticky="ew", padx=14)

        self.results = ctk.CTkScrollableFrame(self.root)
        self.results.grid(row=2, column=0, sticky="nsew", padx=12, pady=(4, 12))
        self.results.grid_columnconfigure(0, weight=1)

    def _center_geometry(self) -> str:
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x, y = (sw - WIDTH) // 2, max(40, (sh - HEIGHT) // 3)
        return f"{WIDTH}x{HEIGHT}+{x}+{y}"

    # ------------------------------------------------- API thread-safe (publik)
    def request_toggle(self) -> None:
        """Aman dipanggil dari thread mana pun (mis. hotkey listener)."""
        self._events.put(("toggle", None))

    def request_quit(self) -> None:
        self._events.put(("quit", None))

    # ---------------------------------------------------------- show / hide
    def show(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.focus_force()
        self.entry.focus_set()
        self.entry.select_range(0, "end")

    def hide(self) -> None:
        self.root.withdraw()

    def toggle(self) -> None:
        if self.root.state() == "withdrawn":
            self.show()
        else:
            self.hide()

    # -------------------------------------------------------------- actions
    def _submit(self) -> None:
        text = self.entry.get().strip()
        if not text or self._busy:
            return
        self._busy = True
        self.send_btn.configure(state="disabled")
        self.entry.delete(0, "end")
        self._clear_results()
        self._add_label(f"› {text}", color="gray55")
        self._set_status("Memproses…")

        def worker() -> None:
            reply = self.assistant.ask(text, on_status=lambda s: self._events.put(("status", s)))
            self._events.put(("reply", reply))

        threading.Thread(target=worker, daemon=True).start()

    def _reset(self) -> None:
        if self._busy:
            return
        self.assistant.reset()
        self._clear_results()
        self._set_status("Percakapan baru dimulai.")
        self.entry.focus_set()

    def _open(self, path: str) -> None:
        result = open_file(path)
        self._set_status(result.get("error") or f"Dibuka: {Path(path).name}")

    def _open_folder(self, path: str) -> None:
        result = open_file(str(Path(path).parent))
        self._set_status(result.get("error") or f"Folder dibuka: {Path(path).parent}")

    # ------------------------------------------------------ event processing
    def _process_events(self) -> None:
        try:
            while True:
                kind, payload = self._events.get_nowait()
                if kind == "toggle":
                    self.toggle()
                elif kind == "status":
                    self._set_status(payload)
                elif kind == "reply":
                    self._show_reply(payload)
                elif kind == "quit":
                    self._quit()
                    return
        except queue.Empty:
            pass
        self.root.after(POLL_MS, self._process_events)

    def _show_reply(self, reply: AssistantReply) -> None:
        self._busy = False
        self.send_btn.configure(state="normal")
        self._add_label(reply.text, color="#e05555" if reply.error else None)
        if reply.files:
            self._add_label(f"File ditemukan ({len(reply.files)}):", color="gray55", bold=True)
            for info in reply.files[:30]:
                self._add_file_row(info)
        self._set_status("Selesai.")
        self.entry.focus_set()

    # ---------------------------------------------------------- widgets util
    def _next_row(self) -> int:
        return len(self.results.winfo_children())

    def _add_label(self, text: str, color: str | None = None, bold: bool = False) -> None:
        label = ctk.CTkLabel(
            self.results, text=text, anchor="w", justify="left",
            wraplength=WIDTH - 80,
            font=ctk.CTkFont(size=14, weight="bold" if bold else "normal"),
            **({"text_color": color} if color else {}),
        )
        label.grid(row=self._next_row(), column=0, sticky="ew", padx=6, pady=(6, 2))

    def _add_file_row(self, info: dict[str, Any]) -> None:
        path = info["path"]
        row = ctk.CTkFrame(self.results)
        row.grid(row=self._next_row(), column=0, sticky="ew", padx=4, pady=2)
        row.grid_columnconfigure(0, weight=1)

        folder = os.path.dirname(path)
        meta = " • ".join(x for x in (info.get("modified"), _human_size(info.get("size_bytes"))) if x)
        ctk.CTkLabel(row, text=info.get("name", Path(path).name), anchor="w",
                     font=ctk.CTkFont(size=13, weight="bold")).grid(row=0, column=0, sticky="ew", padx=8, pady=(4, 0))
        ctk.CTkLabel(row, text=f"{folder}   {meta}", anchor="w", text_color="gray55",
                     font=ctk.CTkFont(size=11), wraplength=WIDTH - 220,
                     justify="left").grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 4))
        if info.get("snippet"):
            ctk.CTkLabel(row, text=info["snippet"], anchor="w", justify="left", text_color="gray65",
                         font=ctk.CTkFont(size=11, slant="italic"), wraplength=WIDTH - 220
                         ).grid(row=2, column=0, sticky="ew", padx=8, pady=(0, 4))

        ctk.CTkButton(row, text="Buka", width=60, command=lambda p=path: self._open(p)
                      ).grid(row=0, column=1, rowspan=2, padx=(4, 4), pady=4)
        ctk.CTkButton(row, text="Folder", width=60, fg_color="gray40", hover_color="gray30",
                      command=lambda p=path: self._open_folder(p)
                      ).grid(row=0, column=2, rowspan=2, padx=(0, 8), pady=4)

    def _clear_results(self) -> None:
        for child in self.results.winfo_children():
            child.destroy()

    def _set_status(self, text: str) -> None:
        self.status.configure(text=text)

    def _quit(self) -> None:
        if self.on_quit:
            self.on_quit()
        self.root.quit()
        self.root.destroy()

    def run(self, start_hidden: bool = False) -> None:
        if start_hidden:
            self.hide()
        else:
            self.show()
        self.root.mainloop()


def _human_size(n: int | None) -> str:
    if n is None:
        return ""
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"
