# Desktop Assistant

Popup asisten desktop (Windows/Linux) yang dipanggil dengan global hotkey `Ctrl+Space`.
Ketik perintah natural seperti *"cariin file laporan.pdf"* atau *"cari file yang ada kata 'invoice' di dalamnya"*.
Claude akan memakai tools untuk mencari atau membuka file, lalu hasilnya muncul sebagai daftar
dengan tombol **Buka** dan **Folder**.

## Struktur

```
desktop_assistant/
├── main.py          # entry point + global hotkey listener (pynput)
├── ui.py            # popup GUI (customtkinter)
├── llm_client.py    # Claude API + loop tool calling
├── tools.py         # search_file_by_name, search_file_by_content, open_file, list_recent_files
└── requirements.txt
```

## Instalasi

Butuh Python 3.10+ **dengan Tkinter**.

- **Windows**: installer dari python.org sudah menyertakan Tkinter.
- **Linux (Debian/Ubuntu)**: `sudo apt install python3-tk python3-venv`

```bash
cd desktop_assistant
python -m venv .venv
# Windows: .venv\Scripts\activate      Linux: source .venv/bin/activate
pip install -r requirements.txt
```

## Set API key (environment variable)

Linux / macOS:
```bash
export ANTHROPIC_API_KEY="sk-ant-..."
```

Windows (PowerShell; berlaku permanen, buka terminal baru setelahnya):
```powershell
setx ANTHROPIC_API_KEY "sk-ant-..."
```

API key bisa dibuat di https://platform.claude.com. Sebagai alternatif, `ant auth login` (Anthropic CLI)
juga otomatis terbaca oleh SDK.

## Menjalankan

```bash
python main.py            # popup langsung muncul
python main.py --hidden   # mulai tersembunyi, panggil pakai Ctrl+Space
python main.py --hotkey "<ctrl>+<alt>+a"   # ganti hotkey
python llm_client.py      # mode CLI tanpa GUI (untuk testing)
python tools.py laporan   # test pencarian nama file langsung
```

- `Ctrl+Space`: tampilkan atau sembunyikan popup
- `Enter`: kirim perintah; `Esc`: sembunyikan
- **Baru**: mulai percakapan baru (riwayat disimpan, jadi bisa lanjut, mis. "buka yang kedua")
- `Ctrl+C` di terminal: keluar

## Konfigurasi (environment variable opsional)

| Variable | Default | Keterangan |
|---|---|---|
| `ASSISTANT_MODEL` | `claude-opus-5-5` | Model Claude |
| `ASSISTANT_EFFORT` | `low` | `low` / `medium` / `high`. Makin tinggi makin teliti tapi makin lambat dan mahal |
| `ASSISTANT_HOTKEY` | `<ctrl>+<space>` | Format pynput |

Batas pencarian (folder default, folder yang di-skip, ukuran file maksimum, timeout) ada di bagian atas `tools.py`.

## Catatan per OS

- **Windows**: `Ctrl+Space` kadang dipakai untuk ganti input method (IME). Kalau bentrok, pakai `--hotkey "<ctrl>+<alt>+<space>"`.
- **Linux X11**: hotkey langsung jalan.
- **Linux Wayland**: pynput tidak bisa menangkap hotkey global. Solusinya: login ke sesi "Xorg",
  atau jalankan `python main.py` lewat custom shortcut di pengaturan keyboard desktop
  (GNOME/KDE), lalu tutup popup dengan `Ctrl+C` / Esc.
- Membuka file memakai `os.startfile` (Windows) atau `xdg-open` (Linux). File executable
  (`.exe`, `.bat`, `.sh`, dll.) sengaja diblokir supaya tidak tereksekusi otomatis.
- Pencarian isi file mendukung `.txt .md .pdf .docx .csv .log .json .py`. PDF hasil scan (gambar) tidak terbaca karena tidak ada OCR.
