"""Desktop window for the playlist downloader."""
from __future__ import annotations

import io
import json
import os
import queue
import sys
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from . import __version__
from .downloader import download_track, output_path, safe_name, write_m3u
from .spotify import UA, Collection, SpotifyError, fetch

APP_NAME = "Spotify Playlist Downloader"
CONFIG_DIR = Path(os.environ.get("APPDATA", Path.home())) / "SpotifyPlaylistDownloader"
CONFIG_FILE = CONFIG_DIR / "settings.json"
GREEN = "#1DB954"
GREEN_DARK = "#169c46"

STATUS_COLORS = {
    "Done": GREEN, "Already downloaded": GREEN,
    "Failed": "#e5534b", "Cancelled": "#9a9a9a", "Waiting": "#9a9a9a",
}


def resource(name: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "assets" / name


def load_settings() -> dict:
    default = {
        "folder": str(Path.home() / "Music" / "Spotify Downloads"),
        "format": "mp3", "bitrate": "320k", "threads": "3", "subfolder": True,
    }
    try:
        default.update(json.loads(CONFIG_FILE.read_text("utf-8")))
    except Exception:  # noqa: BLE001
        pass
    return default


def save_settings(data: dict) -> None:
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(data, indent=2), "utf-8")
    except Exception:  # noqa: BLE001
        pass


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        self.title(APP_NAME)
        self.geometry("860x680")
        self.minsize(720, 520)
        try:
            self.iconbitmap(str(resource("icon.ico")))
        except Exception:  # noqa: BLE001
            pass

        self.settings = load_settings()
        self.events: queue.Queue = queue.Queue()
        self.collection: Collection | None = None
        self.rows: list[tuple[ctk.CTkLabel, ctk.CTkLabel]] = []
        self.cancel = threading.Event()
        self.busy = False
        self.cover_img = None

        self._build()
        self.after(100, self._poll)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------- layout ----------
    def _build(self):
        pad = {"padx": 16}
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(4, weight=1)

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", pady=(14, 6), **pad)
        ctk.CTkLabel(head, text=APP_NAME, font=ctk.CTkFont(size=22, weight="bold")).pack(side="left")
        ctk.CTkLabel(head, text=f"v{__version__}", text_color="#8a8a8a").pack(side="left", padx=8, pady=(6, 0))

        link = ctk.CTkFrame(self, fg_color="transparent")
        link.grid(row=1, column=0, sticky="ew", pady=6, **pad)
        link.grid_columnconfigure(0, weight=1)
        self.url = ctk.CTkEntry(link, height=38,
                                placeholder_text="Paste a Spotify playlist, album or track link")
        self.url.grid(row=0, column=0, sticky="ew")
        self.url.bind("<Return>", lambda e: self.load())
        self.load_btn = ctk.CTkButton(link, text="Load", width=100, height=38,
                                      fg_color=GREEN, hover_color=GREEN_DARK,
                                      text_color="black", command=self.load)
        self.load_btn.grid(row=0, column=1, padx=(8, 0))

        opts = ctk.CTkFrame(self)
        opts.grid(row=2, column=0, sticky="ew", pady=6, **pad)
        opts.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(opts, text="Save to").grid(row=0, column=0, padx=(12, 8), pady=10)
        self.folder = ctk.CTkEntry(opts)
        self.folder.insert(0, self.settings["folder"])
        self.folder.grid(row=0, column=1, sticky="ew", pady=10)
        ctk.CTkButton(opts, text="Browse", width=80, command=self.browse).grid(row=0, column=2, padx=8)

        row2 = ctk.CTkFrame(opts, fg_color="transparent")
        row2.grid(row=1, column=0, columnspan=3, sticky="w", padx=12, pady=(0, 10))
        ctk.CTkLabel(row2, text="Format").pack(side="left")
        self.fmt = ctk.CTkOptionMenu(row2, values=["mp3", "m4a"], width=80)
        self.fmt.set(self.settings["format"])
        self.fmt.pack(side="left", padx=(6, 16))
        ctk.CTkLabel(row2, text="Quality").pack(side="left")
        self.bitrate = ctk.CTkOptionMenu(row2, values=["320k", "256k", "192k", "128k"], width=90)
        self.bitrate.set(self.settings["bitrate"])
        self.bitrate.pack(side="left", padx=(6, 16))
        ctk.CTkLabel(row2, text="At once").pack(side="left")
        self.threads = ctk.CTkOptionMenu(row2, values=[str(i) for i in range(1, 7)], width=70)
        self.threads.set(str(self.settings["threads"]))
        self.threads.pack(side="left", padx=(6, 16))
        self.subfolder = ctk.CTkCheckBox(row2, text="Own folder per playlist")
        if self.settings.get("subfolder", True):
            self.subfolder.select()
        self.subfolder.pack(side="left")

        info = ctk.CTkFrame(self, fg_color="transparent")
        info.grid(row=3, column=0, sticky="ew", pady=(8, 4), **pad)
        self.cover = ctk.CTkLabel(info, text="", width=64, height=64)
        self.cover.pack(side="left")
        txt = ctk.CTkFrame(info, fg_color="transparent")
        txt.pack(side="left", padx=10)
        self.name_lbl = ctk.CTkLabel(txt, text="No playlist loaded", anchor="w",
                                     font=ctk.CTkFont(size=16, weight="bold"))
        self.name_lbl.pack(anchor="w")
        self.sub_lbl = ctk.CTkLabel(txt, text="Paste a link above and press Load.",
                                    anchor="w", text_color="#9a9a9a")
        self.sub_lbl.pack(anchor="w")

        self.list = ctk.CTkScrollableFrame(self)
        self.list.grid(row=4, column=0, sticky="nsew", pady=6, **pad)
        self.list.grid_columnconfigure(0, weight=1)

        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.grid(row=5, column=0, sticky="ew", pady=(6, 14), **pad)
        foot.grid_columnconfigure(0, weight=1)
        self.progress = ctk.CTkProgressBar(foot, progress_color=GREEN)
        self.progress.set(0)
        self.progress.grid(row=0, column=0, columnspan=4, sticky="ew", pady=(0, 8))
        self.status = ctk.CTkLabel(foot, text="Ready", anchor="w", text_color="#9a9a9a")
        self.status.grid(row=1, column=0, sticky="w")
        ctk.CTkButton(foot, text="Open folder", width=110, fg_color="transparent",
                      border_width=1, command=self.open_folder).grid(row=1, column=1, padx=4)
        self.stop_btn = ctk.CTkButton(foot, text="Stop", width=80, fg_color="#444",
                                      hover_color="#555", state="disabled", command=self.stop)
        self.stop_btn.grid(row=1, column=2, padx=4)
        self.dl_btn = ctk.CTkButton(foot, text="Download all", width=140, height=36,
                                    fg_color=GREEN, hover_color=GREEN_DARK, text_color="black",
                                    state="disabled", command=self.start)
        self.dl_btn.grid(row=1, column=3, padx=(4, 0))

    # ---------- actions ----------
    def browse(self):
        d = filedialog.askdirectory(initialdir=self.folder.get() or str(Path.home()))
        if d:
            self.folder.delete(0, "end")
            self.folder.insert(0, d)

    def target_folder(self) -> Path:
        base = Path(self.folder.get().strip() or self.settings["folder"])
        if self.subfolder.get() and self.collection and self.collection.kind != "track":
            return base / safe_name(self.collection.name)
        return base

    def open_folder(self):
        p = self.target_folder() if self.collection else Path(self.folder.get())
        if not p.exists():
            p = Path(self.folder.get())
        p.mkdir(parents=True, exist_ok=True)
        os.startfile(p)  # noqa: S606

    def load(self):
        if self.busy:
            return
        link = self.url.get().strip()
        if not link:
            return
        self.load_btn.configure(state="disabled", text="Loading…")
        self.status.configure(text="Reading track list from Spotify…")

        def work():
            try:
                col = fetch(link)
                cover = None
                if col.cover_url:
                    req = urllib.request.Request(col.cover_url, headers={"User-Agent": UA})
                    with urllib.request.urlopen(req, timeout=15) as r:
                        cover = r.read()
                self.events.put(("loaded", col, cover))
            except SpotifyError as e:
                self.events.put(("load_error", str(e)))
            except Exception as e:  # noqa: BLE001
                self.events.put(("load_error", f"Something went wrong: {e}"))

        threading.Thread(target=work, daemon=True).start()

    def _show_collection(self, col: Collection, cover: bytes | None):
        self.collection = col
        for w in self.list.winfo_children():
            w.destroy()
        self.rows.clear()
        kind = {"playlist": "Playlist", "album": "Album", "track": "Track"}[col.kind]
        self.name_lbl.configure(text=col.name)
        extra = f" · {col.owner}" if col.owner and col.kind != "track" else ""
        self.sub_lbl.configure(text=f"{kind}{extra} · {len(col.tracks)} songs")
        if cover:
            try:
                from PIL import Image

                img = Image.open(io.BytesIO(cover))
                self.cover_img = ctk.CTkImage(img, size=(64, 64))
                self.cover.configure(image=self.cover_img)
            except Exception:  # noqa: BLE001
                pass
        folder = self.target_folder()
        fmt = self.fmt.get()
        for i, t in enumerate(col.tracks):
            name = ctk.CTkLabel(self.list, text=f"{i + 1:>3}.  {t.display}", anchor="w")
            name.grid(row=i, column=0, sticky="ew", padx=(6, 6), pady=1)
            have = output_path(folder, t, fmt).exists()
            st = "Already downloaded" if have else "Waiting"
            status = ctk.CTkLabel(self.list, text=st, width=150, anchor="e",
                                  text_color=STATUS_COLORS.get(st, "#cfcfcf"))
            status.grid(row=i, column=1, sticky="e", padx=6)
            self.rows.append((name, status))
        self.dl_btn.configure(state="normal" if col.tracks else "disabled")
        self.status.configure(text="Ready")
        self.progress.set(0)
        if len(col.tracks) == 100 and col.kind == "playlist":
            self.status.configure(text="Note: Spotify only shares the first 100 songs of a playlist this way.")

    def _remember(self):
        self.settings.update({
            "folder": self.folder.get().strip(), "format": self.fmt.get(),
            "bitrate": self.bitrate.get(), "threads": self.threads.get(),
            "subfolder": bool(self.subfolder.get()),
        })
        save_settings(self.settings)

    def start(self):
        if not self.collection or self.busy:
            return
        self._remember()
        self.busy = True
        self.cancel.clear()
        self.dl_btn.configure(state="disabled")
        self.load_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        col = self.collection
        folder = self.target_folder()
        fmt, bitrate = self.fmt.get(), self.bitrate.get()
        workers = int(self.threads.get())

        def one(i):
            t = col.tracks[i]
            if self.cancel.is_set():
                self.events.put(("row", i, "Cancelled"))
                return i, None
            try:
                p = download_track(t, folder, fmt, bitrate,
                                   on_status=lambda s: self.events.put(("row", i, s)),
                                   cancelled=self.cancel.is_set)
                return i, p
            except Exception as e:  # noqa: BLE001
                msg = "Cancelled" if self.cancel.is_set() else "Failed"
                self.events.put(("row", i, msg, str(e)))
                return i, None

        def run():
            files: dict[int, Path] = {}
            done = 0
            with ThreadPoolExecutor(max_workers=workers) as ex:
                for i, p in ex.map(one, range(len(col.tracks))):
                    done += 1
                    if p:
                        files[i] = p
                    self.events.put(("progress", done, len(col.tracks), len(files)))
            if files and col.kind != "track":
                write_m3u(folder, col.name, [files[k] for k in sorted(files)])
            self.events.put(("finished", len(files), len(col.tracks)))

        threading.Thread(target=run, daemon=True).start()

    def stop(self):
        self.cancel.set()
        self.stop_btn.configure(state="disabled")
        self.status.configure(text="Stopping after current songs…")

    # ---------- event loop ----------
    def _poll(self):
        try:
            while True:
                ev = self.events.get_nowait()
                kind = ev[0]
                if kind == "loaded":
                    self.load_btn.configure(state="normal", text="Load")
                    self._show_collection(ev[1], ev[2])
                elif kind == "load_error":
                    self.load_btn.configure(state="normal", text="Load")
                    self.status.configure(text=ev[1])
                    messagebox.showerror(APP_NAME, ev[1])
                elif kind == "row":
                    i, text = ev[1], ev[2]
                    if i < len(self.rows):
                        color = STATUS_COLORS.get(text, "#cfcfcf")
                        self.rows[i][1].configure(text=text, text_color=color)
                        if len(ev) > 3:
                            self.rows[i][0].configure(text=self.rows[i][0].cget("text").split("   ⚠")[0]
                                                      + f"   ⚠ {ev[3][:60]}")
                elif kind == "progress":
                    done, total, ok = ev[1], ev[2], ev[3]
                    self.progress.set(done / total if total else 0)
                    self.status.configure(text=f"{done} of {total} processed · {ok} saved")
                elif kind == "finished":
                    ok, total = ev[1], ev[2]
                    self.busy = False
                    self.dl_btn.configure(state="normal")
                    self.load_btn.configure(state="normal")
                    self.stop_btn.configure(state="disabled")
                    failed = total - ok
                    msg = f"Finished: {ok} of {total} songs saved"
                    if failed:
                        msg += f" ({failed} failed or skipped — press Download all to retry)"
                    self.status.configure(text=msg)
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _on_close(self):
        self._remember()
        self.cancel.set()
        self.destroy()


def main():
    App().mainloop()
