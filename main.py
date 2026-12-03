"""Entry point: jalankan popup + global hotkey listener."""

from __future__ import annotations

import argparse
import os
import platform
import signal
import sys

DEFAULT_HOTKEY = "<ctrl>+<space>"


def check_environment() -> None:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print(
            "[peringatan] ANTHROPIC_API_KEY belum di-set. Set dulu, contoh:\n"
            "  Linux  : export ANTHROPIC_API_KEY=sk-ant-...\n"
            '  Windows: setx ANTHROPIC_API_KEY "sk-ant-..."  (lalu buka terminal baru)',
            file=sys.stderr,
        )
    if platform.system() == "Linux" and os.environ.get("XDG_SESSION_TYPE") == "wayland":
        print(
            "[peringatan] Sesi Wayland terdeteksi: global hotkey pynput hanya bekerja di "
            "aplikasi XWayland. Lihat README untuk alternatifnya.",
            file=sys.stderr,
        )


def start_hotkey_listener(hotkey: str, callback):
    """Daftarkan global hotkey. Mengembalikan listener, atau None kalau gagal."""
    try:
        from pynput import keyboard
    except Exception as e:  # noqa: BLE001 - mis. tidak ada X display
        print(f"[peringatan] Global hotkey nonaktif ({e}).", file=sys.stderr)
        return None
    try:
        listener = keyboard.GlobalHotKeys({hotkey: callback})
        listener.daemon = True
        listener.start()
        return listener
    except Exception as e:  # noqa: BLE001
        print(f"[peringatan] Gagal mendaftarkan hotkey {hotkey!r}: {e}", file=sys.stderr)
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Desktop assistant berbasis Claude.")
    parser.add_argument("--hidden", action="store_true",
                        help="Mulai tersembunyi; panggil dengan hotkey.")
    parser.add_argument("--hotkey", default=os.environ.get("ASSISTANT_HOTKEY", DEFAULT_HOTKEY),
                        help=f"Format pynput, default {DEFAULT_HOTKEY!r} (mis. '<ctrl>+<alt>+a').")
    args = parser.parse_args()

    check_environment()

    # Import di sini supaya pesan peringatan di atas tetap tampil walau import GUI gagal.
    from llm_client import AssistantClient
    from ui import AssistantPopup

    popup = AssistantPopup(AssistantClient())
    listener = start_hotkey_listener(args.hotkey, popup.request_toggle)
    popup.on_quit = (lambda: listener.stop()) if listener else None

    # Ctrl+C di terminal -> tutup aplikasi dengan rapi.
    signal.signal(signal.SIGINT, lambda *_: popup.request_quit())

    print(f"Desktop Assistant jalan ({platform.system()}). Hotkey: {args.hotkey}. "
          "Ctrl+C di terminal untuk keluar.")
    popup.run(start_hidden=args.hidden and listener is not None)


if __name__ == "__main__":
    main()
