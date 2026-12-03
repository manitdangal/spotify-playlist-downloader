"""Desktop window for the playlist downloader."""
from __future__ import annotations

import io
import json
import os
import queue
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from . import __version__, devices, updater
from .downloader import download_track, output_path, safe_name, write_m3u
from .spotify import UA, Collection, SpotifyError, fetch

APP_NAME = "Spotify Playlist Downloader"
CONFIG_DIR = Path(os.environ.get("APPDATA", Path.home())) / "SpotifyPlaylistDownloader"
CONFIG_FILE = CONFIG_DIR / "settings.json"
GREEN = "#1ED760"
GREEN_DARK = "#1AB34F"
BG = "#0A0A0C"
SIDE = "#111114"
CARD = "#17171B"
CARD_HI = "#1F1F25"
LINE = "#26262D"
TEXT = "#F5F5F7"
MUTED = "#8E8E99"
RED = "#FF5C5C"
BLUE = "#5B8CFF"
AUDIO_TYPES = {".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg", ".opus", ".aiff"}
IPHONE_TYPES = {".mp3", ".m4a"}

# status -> (text color, pill background)
PILLS = {
    "Done": (GREEN, "#11331F"), "Already downloaded": (GREEN, "#11331F"),
    "Failed": (RED, "#3A1717"), "Cancelled": (MUTED, "#1E1E24"), "Waiting": (MUTED, "#1E1E24"),
}
WORKING = (BLUE, "#16213D")


def pill_colors(text: str):
    return PILLS.get(text, WORKING)


def font(size=13, weight="normal"):
    return ctk.CTkFont(family="Segoe UI", size=size, weight=weight)


def resource(name: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "assets" / name


def load_settings() -> dict:
    default = {
        "folder": str(Path.home() / "Music" / "Spotify Downloads"),
        "format": "mp3", "bitrate": "320k", "threads": "3", "subfolder": True,
        "send_to_phone": False,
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
        self.geometry("1180x780")
        self.minsize(960, 600)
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
        self.phones: list[devices.Phone] = []
        self.phone_busy = False
        self.driver_prompted = False

        self._build()
        self.after(100, self._poll)
        threading.Thread(target=self._watch_phones, daemon=True).start()
        threading.Thread(target=lambda: self.events.put(("update", updater.check())), daemon=True).start()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------- layout ----------
    def _build(self):
        self.configure(fg_color=BG)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build_sidebar()

        main = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        main.grid(row=0, column=1, sticky="nsew")
        main.grid_columnconfigure(0, weight=1)
        main.grid_rowconfigure(3, weight=1)
        self.main = main

        # update banner (shown only when a newer release exists)
        self.update_bar = ctk.CTkFrame(main, fg_color="#10291A", corner_radius=14,
                                       border_width=1, border_color="#1F5133")
        self.update_bar.grid_columnconfigure(0, weight=1)
        self.update_lbl = ctk.CTkLabel(self.update_bar, text="", anchor="w", text_color=TEXT,
                                       font=font(13, "bold"))
        self.update_lbl.grid(row=0, column=0, sticky="w", padx=16, pady=10)
        self.update_notes_btn = ctk.CTkButton(self.update_bar, text="What's new", width=100, height=32,
                                              corner_radius=16, fg_color="transparent",
                                              hover_color="#173A25", text_color=GREEN, font=font(12),
                                              command=self._open_release)
        self.update_notes_btn.grid(row=0, column=1, padx=4)
        self.update_btn = ctk.CTkButton(self.update_bar, text="Update now", width=130, height=32,
                                        corner_radius=16, fg_color=GREEN, hover_color=GREEN_DARK,
                                        text_color="#000", font=font(12, "bold"),
                                        command=self.start_update)
        self.update_btn.grid(row=0, column=2, padx=4)
        ctk.CTkButton(self.update_bar, text="✕", width=32, height=32, corner_radius=16,
                      fg_color="transparent", hover_color="#173A25", text_color=MUTED,
                      command=lambda: self.update_bar.grid_remove()).grid(row=0, column=3, padx=(0, 10))
        self.pending_update = None

        # link bar
        bar = ctk.CTkFrame(main, fg_color=CARD, corner_radius=26, border_width=1, border_color=LINE)
        bar.grid(row=1, column=0, sticky="ew", padx=28, pady=(26, 18))
        bar.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(bar, text="\U0001F517", font=font(15), text_color=MUTED).grid(row=0, column=0, padx=(18, 4))
        self.url = ctk.CTkEntry(bar, height=44, border_width=0, fg_color=CARD, font=font(14),
                                text_color=TEXT, placeholder_text_color=MUTED,
                                placeholder_text="Paste a Spotify, YouTube or YouTube Music link (playlist, album or song)")
        self.url.grid(row=0, column=1, sticky="ew", pady=4)
        self.url.bind("<Return>", lambda e: self.load())
        self.load_btn = ctk.CTkButton(bar, text="Load", width=108, height=38, corner_radius=19,
                                      fg_color=GREEN, hover_color=GREEN_DARK, text_color="#000",
                                      font=font(14, "bold"), command=self.load)
        self.load_btn.grid(row=0, column=2, padx=6, pady=6)

        # hero
        hero = ctk.CTkFrame(main, fg_color=CARD, corner_radius=18)
        hero.grid(row=2, column=0, sticky="ew", padx=28)
        hero.grid_columnconfigure(1, weight=1)
        self.cover = ctk.CTkLabel(hero, text="♫", width=132, height=132, corner_radius=12,
                                  fg_color=CARD_HI, text_color="#3A3A44", font=font(54))
        self.cover.grid(row=0, column=0, rowspan=3, padx=20, pady=20)
        self.kind_lbl = ctk.CTkLabel(hero, text="READY WHEN YOU ARE", anchor="w",
                                     text_color=GREEN, font=font(11, "bold"))
        self.kind_lbl.grid(row=0, column=1, sticky="sw", pady=(30, 0))
        self.name_lbl = ctk.CTkLabel(hero, text="No playlist loaded", anchor="w", justify="left",
                                     text_color=TEXT, font=font(30, "bold"), wraplength=560)
        self.name_lbl.grid(row=1, column=1, sticky="w", padx=(0, 20))
        self.sub_lbl = ctk.CTkLabel(hero, text="Paste a link above and press Load.", anchor="w",
                                    text_color=MUTED, font=font(13))
        self.sub_lbl.grid(row=2, column=1, sticky="nw", pady=(0, 30))

        # track list
        self.list = ctk.CTkScrollableFrame(main, fg_color=BG, corner_radius=0,
                                           scrollbar_button_color=LINE,
                                           scrollbar_button_hover_color="#3A3A44")
        self.list.grid(row=3, column=0, sticky="nsew", padx=20, pady=(14, 0))
        self.list.grid_columnconfigure(0, weight=1)

        # footer
        foot = ctk.CTkFrame(main, fg_color=SIDE, corner_radius=0, height=86)
        foot.grid(row=4, column=0, sticky="ew")
        foot.grid_columnconfigure(0, weight=1)
        self.progress = ctk.CTkProgressBar(foot, height=4, corner_radius=2, progress_color=GREEN,
                                           fg_color=LINE)
        self.progress.set(0)
        self.progress.grid(row=0, column=0, columnspan=4, sticky="ew")
        self.status = ctk.CTkLabel(foot, text="Ready", anchor="w", text_color=MUTED, font=font(12))
        self.status.grid(row=1, column=0, sticky="w", padx=28, pady=18)
        ctk.CTkButton(foot, text="Open folder", width=116, height=40, corner_radius=20,
                      fg_color="transparent", border_width=1, border_color="#3A3A44",
                      hover_color=CARD_HI, text_color=TEXT, font=font(13),
                      command=self.open_folder).grid(row=1, column=1, padx=4)
        self.stop_btn = ctk.CTkButton(foot, text="Stop", width=84, height=40, corner_radius=20,
                                      fg_color=CARD_HI, hover_color="#2A2A32", text_color=TEXT,
                                      font=font(13), state="disabled", command=self.stop)
        self.stop_btn.grid(row=1, column=2, padx=4)
        self.dl_btn = ctk.CTkButton(foot, text="↓  Download all", width=170, height=44,
                                    corner_radius=22, fg_color=GREEN, hover_color=GREEN_DARK,
                                    text_color="#000", text_color_disabled="#2E5C3D",
                                    font=font(14, "bold"), state="disabled", command=self.start)
        self.dl_btn.grid(row=1, column=3, padx=(4, 28))

    def _section(self, parent, title):
        ctk.CTkLabel(parent, text=title, anchor="w", text_color=MUTED,
                     font=font(11, "bold")).pack(fill="x", padx=22, pady=(18, 6))

    def _build_sidebar(self):
        side = ctk.CTkFrame(self, fg_color=SIDE, corner_radius=0, width=290)
        side.grid(row=0, column=0, sticky="nsw")
        side.pack_propagate(False)

        brand = ctk.CTkFrame(side, fg_color="transparent")
        brand.pack(fill="x", padx=22, pady=(26, 8))
        try:
            from PIL import Image

            self.logo = ctk.CTkImage(Image.open(resource("icon.png")), size=(34, 34))
            ctk.CTkLabel(brand, image=self.logo, text="").pack(side="left")
        except Exception:  # noqa: BLE001
            pass
        names = ctk.CTkFrame(brand, fg_color="transparent")
        names.pack(side="left", padx=10)
        ctk.CTkLabel(names, text="Playlist Downloader", anchor="w", text_color=TEXT,
                     font=font(16, "bold")).pack(anchor="w")
        ctk.CTkLabel(names, text=f"Spotify · YouTube  ·  v{__version__}", anchor="w",
                     text_color=MUTED, font=font(11)).pack(anchor="w")

        # where & how
        self._section(side, "SAVE TO")
        row = ctk.CTkFrame(side, fg_color="transparent")
        row.pack(fill="x", padx=22)
        self.folder = ctk.CTkEntry(row, height=36, corner_radius=10, fg_color=CARD, border_color=LINE,
                                   text_color=TEXT, font=font(12))
        self.folder.insert(0, self.settings["folder"])
        self.folder.pack(side="left", fill="x", expand=True)
        ctk.CTkButton(row, text="…", width=36, height=36, corner_radius=10, fg_color=CARD_HI,
                      hover_color="#2A2A32", text_color=TEXT, command=self.browse).pack(side="left", padx=(6, 0))

        self._section(side, "FORMAT")
        self.fmt = ctk.CTkSegmentedButton(side, values=["mp3", "m4a"], height=34, corner_radius=10,
                                          fg_color=CARD, selected_color=GREEN,
                                          selected_hover_color=GREEN_DARK, unselected_color=CARD,
                                          unselected_hover_color=CARD_HI, text_color=TEXT,
                                          font=font(12, "bold"))
        self.fmt.set(self.settings["format"])
        self.fmt.pack(fill="x", padx=22)

        grid = ctk.CTkFrame(side, fg_color="transparent")
        grid.pack(fill="x", padx=22, pady=(14, 0))
        grid.grid_columnconfigure((0, 1), weight=1)
        menu = dict(height=34, corner_radius=10, fg_color=CARD, button_color=CARD_HI,
                    button_hover_color="#2A2A32", text_color=TEXT, font=font(12),
                    dropdown_fg_color=CARD, dropdown_hover_color=CARD_HI, dropdown_text_color=TEXT)
        ctk.CTkLabel(grid, text="QUALITY", text_color=MUTED, font=font(11, "bold")).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(grid, text="AT ONCE", text_color=MUTED, font=font(11, "bold")).grid(row=0, column=1, sticky="w", padx=(8, 0))
        self.bitrate = ctk.CTkOptionMenu(grid, values=["320k", "256k", "192k", "128k"], **menu)
        self.bitrate.set(self.settings["bitrate"])
        self.bitrate.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        self.threads = ctk.CTkOptionMenu(grid, values=[str(i) for i in range(1, 7)], **menu)
        self.threads.set(str(self.settings["threads"]))
        self.threads.grid(row=1, column=1, sticky="ew", padx=(8, 0), pady=(6, 0))

        sw = dict(progress_color=GREEN, button_color=TEXT, button_hover_color="#FFFFFF",
                  fg_color="#33333B", text_color=TEXT, font=font(12))
        self.subfolder = ctk.CTkSwitch(side, text="Own folder per playlist", **sw)
        if self.settings.get("subfolder", True):
            self.subfolder.select()
        self.subfolder.pack(anchor="w", padx=22, pady=(16, 0))

        # phone card
        self._section(side, "PHONE")
        card = ctk.CTkFrame(side, fg_color=CARD, corner_radius=14, border_width=1, border_color=LINE)
        card.pack(fill="x", padx=16)
        top = ctk.CTkFrame(card, fg_color="transparent")
        top.pack(fill="x", padx=14, pady=(14, 4))
        self.phone_dot = ctk.CTkLabel(top, text="●", text_color="#4A4A55", font=font(14))
        self.phone_dot.pack(side="left")
        self.phone_lbl = ctk.CTkLabel(top, text="Looking for a phone…", text_color=MUTED,
                                      font=font(13, "bold"), anchor="w")
        self.phone_lbl.pack(side="left", padx=(6, 0))
        self.phone_slot = ctk.CTkFrame(card, fg_color="transparent", height=1)
        self.phone_slot.pack(fill="x", padx=14)
        self.phone_pick = ctk.CTkOptionMenu(self.phone_slot, values=["-"], **menu)
        self.send_after = ctk.CTkSwitch(card, text="Send after download", **sw)
        if self.settings.get("send_to_phone"):
            self.send_after.select()
        self.send_after.pack(anchor="w", padx=14, pady=(8, 10))
        self.send_folder_btn = ctk.CTkButton(card, text="Send a folder to phone…", height=36,
                                             corner_radius=10, fg_color=CARD_HI, hover_color="#2A2A32",
                                             text_color=TEXT, font=font(12, "bold"),
                                             command=self.send_folder)
        self.send_folder_btn.pack(fill="x", padx=14, pady=(0, 14))
        self.driver_btn = ctk.CTkButton(card, text="Install Apple driver", height=36, corner_radius=10,
                                        fg_color=BLUE, hover_color="#4A78E6", text_color="#fff",
                                        font=font(12, "bold"), command=self.install_drivers)
        ctk.CTkLabel(side, text="iPhone: Music app, no iTunes needed\nAndroid: Music folder",
                     text_color="#5E5E68", font=font(11), justify="left").pack(side="bottom", anchor="w",
                                                                                padx=22, pady=20)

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
        self.status.configure(text="Reading the track list…")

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
        self.kind_lbl.configure(text=kind.upper())
        self.name_lbl.configure(text=col.name)
        extra = f"{col.owner}  \u00B7  " if col.owner and col.kind != "track" else ""
        total = sum(t.duration_ms for t in col.tracks) // 60000
        length = f"{total // 60} hr {total % 60} min" if total >= 60 else f"{total} min"
        self.sub_lbl.configure(text=f"{extra}{len(col.tracks)} songs  \u00B7  {length}")
        if cover:
            try:
                from PIL import Image

                if col.source == "youtube":
                    from .downloader import _square

                    cover = _square(cover)
                img = Image.open(io.BytesIO(cover))
                self.cover_img = ctk.CTkImage(img, size=(132, 132))
                self.cover.configure(image=self.cover_img, text="")
            except Exception:  # noqa: BLE001
                pass
        folder = self.target_folder()
        fmt = self.fmt.get()
        for i, t in enumerate(col.tracks):
            row = ctk.CTkFrame(self.list, fg_color="transparent", corner_radius=10, height=56)
            row.grid(row=i, column=0, sticky="ew", padx=4, pady=1)
            row.grid_columnconfigure(1, weight=1)
            ctk.CTkLabel(row, text=str(i + 1), width=34, anchor="e", text_color=MUTED,
                         font=font(13)).grid(row=0, column=0, rowspan=2, padx=(8, 14), pady=8)
            ctk.CTkLabel(row, text=t.title if len(t.title) <= 64 else t.title[:62] + "…", anchor="w", text_color=TEXT,
                         font=font(14, "bold")).grid(row=0, column=1, sticky="sw", pady=(8, 0))
            sub = ctk.CTkLabel(row, text=t.artist if len(t.artist) <= 90 else t.artist[:88] + "…", anchor="w", text_color=MUTED, font=font(12))
            sub.grid(row=1, column=1, sticky="nw", pady=(0, 8))
            mins, secs = divmod(t.duration_ms // 1000, 60)
            ctk.CTkLabel(row, text=f"{mins}:{secs:02d}", text_color=MUTED, font=font(12),
                         width=50).grid(row=0, column=2, rowspan=2, padx=8)
            have = output_path(folder, t, fmt).exists()
            st = "Already downloaded" if have else "Waiting"
            fg, bg = pill_colors(st)
            status = ctk.CTkLabel(row, text=st, width=150, height=26, corner_radius=13,
                                  fg_color=bg, text_color=fg, font=font(11, "bold"))
            status.grid(row=0, column=3, rowspan=2, padx=(4, 12))
            for w in [row, *row.winfo_children()]:
                w.bind("<Enter>", lambda e, r=row: r.configure(fg_color=CARD))
                w.bind("<Leave>", lambda e, r=row: r.configure(fg_color="transparent"))
            self.rows.append((sub, status))
        self.dl_btn.configure(state="normal" if col.tracks else "disabled")
        self.status.configure(text="Ready")
        self.progress.set(0)
        if len(col.tracks) == 100 and col.kind == "playlist" and col.source == "spotify":
            self.status.configure(text="Note: Spotify only shares the first 100 songs of a playlist this way.")

    def _remember(self):
        self.settings.update({
            "folder": self.folder.get().strip(), "format": self.fmt.get(),
            "bitrate": self.bitrate.get(), "threads": self.threads.get(),
            "subfolder": bool(self.subfolder.get()),
            "send_to_phone": bool(self.send_after.get()),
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
        send_after = bool(self.send_after.get())
        if send_after and not self.phones:
            messagebox.showinfo(APP_NAME, "No phone is connected. Songs will still download; "
                                "plug in a phone and use 'Send a folder to phone…' later.")
            send_after = False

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
            if files and send_after:
                name = col.name if col.kind != "track" else None
                self._send_now([files[k] for k in sorted(files)], name)

        threading.Thread(target=run, daemon=True).start()

    def stop(self):
        self.cancel.set()
        self.stop_btn.configure(state="disabled")
        self.status.configure(text="Stopping after current songs…")

    # ---------- phone ----------
    def _watch_phones(self):
        try:
            import pythoncom

            pythoncom.CoInitialize()
        except Exception:  # noqa: BLE001
            pass
        last = None
        while True:
            try:
                found = devices.detect()
                need_driver = any(p.kind == "iphone" for p in found) and not devices.apple_drivers_installed()
            except Exception:  # noqa: BLE001
                found, need_driver = [], False
            key = ([(p.kind, p.name, p.via) for p in found], need_driver)
            if key != last:
                last = key
                self.events.put(("phones", found, need_driver))
            time.sleep(3)

    def _show_phones(self, found, need_driver):
        self.phones = found
        if not found:
            self.phone_dot.configure(text_color="#4A4A55")
            self.phone_lbl.configure(text="No phone connected", text_color=MUTED)
            self.phone_pick.pack_forget()
        else:
            names = [self._phone_label(p) for p in found]
            self.phone_dot.configure(text_color=GREEN)
            self.phone_lbl.configure(text=f"{len(found)} phone connected" if len(found) == 1
                                     else f"{len(found)} phones connected", text_color=TEXT)
            self.phone_pick.configure(values=names)
            if self.phone_pick.get() not in names:
                self.phone_pick.set(names[0])
            self.phone_pick.pack(fill="x", pady=(4, 0))
        if need_driver:
            self.driver_btn.pack(fill="x", padx=14, pady=(0, 14))
            if not self.driver_prompted:
                self.driver_prompted = True
                if messagebox.askyesno(APP_NAME, "An iPhone is connected but Apple's USB driver "
                                       "isn't installed.\n\nDownload it from apple.com and "
                                       "install it now? (iTunes is not needed.)"):
                    self.install_drivers()
        else:
            self.driver_btn.pack_forget()

    @staticmethod
    def _phone_label(p):
        label = ("iPhone: " if p.kind == "iphone" else "Android: ") + p.name
        return label + (" (unlock, pick File transfer)" if p.via == "locked" else "")

    def _chosen_phone(self):
        if not self.phones:
            return None
        sel = self.phone_pick.get()
        return next((p for p in self.phones if self._phone_label(p) == sel), self.phones[0])

    def _send_now(self, files, playlist):
        phone = self._chosen_phone()
        if phone is None:
            self.events.put(("phone_done", "No phone connected."))
            return
        if phone.kind == "iphone":
            files = [f for f in files if f.suffix.lower() in IPHONE_TYPES]
        self.events.put(("phone_log", f"Sending {len(files)} songs to {phone.name}…"))
        try:
            msg = devices.send(phone, files, playlist,
                               log=lambda m: self.events.put(("phone_log", m)))
        except Exception as e:  # noqa: BLE001
            msg = f"Couldn't send to phone: {e}"
        self.events.put(("phone_done", msg))

    def send_folder(self):
        if self.phone_busy:
            return
        if not self.phones:
            messagebox.showinfo(APP_NAME, "Plug in an iPhone or Android phone first. "
                                "(Android: pick 'File transfer' on the phone. "
                                "iPhone: unlock it and tap Trust.)")
            return
        d = filedialog.askdirectory(title="Choose a music folder to send",
                                    initialdir=self.folder.get() or str(Path.home()))
        if not d:
            return
        files = sorted(p for p in Path(d).rglob("*") if p.suffix.lower() in AUDIO_TYPES)
        if not files:
            messagebox.showinfo(APP_NAME, "No music files in that folder.")
            return
        self.phone_busy = True
        self.send_folder_btn.configure(state="disabled")
        threading.Thread(target=self._send_now, args=(files, Path(d).name), daemon=True).start()

    def install_drivers(self):
        if self.phone_busy:
            return
        self.phone_busy = True
        self.driver_btn.configure(state="disabled")

        def work():
            try:
                msg = devices.install_apple_drivers(log=lambda m: self.events.put(("phone_log", m)))
            except Exception as e:  # noqa: BLE001
                msg = f"Driver install failed: {e}"
            self.events.put(("phone_done", msg))

        threading.Thread(target=work, daemon=True).start()

    # ---------- updates ----------
    def _show_update(self, up):
        if not up:
            return
        self.pending_update = up
        self.update_lbl.configure(text=f"✨  Version {up.version} is available  "
                                       f"(you have {__version__})")
        self.update_bar.grid(row=0, column=0, sticky="ew", padx=28, pady=(20, 0))

    def _open_release(self):
        import webbrowser

        if self.pending_update:
            webbrowser.open(self.pending_update.page)

    def start_update(self):
        up = self.pending_update
        if not up:
            return
        if (self.busy or self.phone_busy) and not messagebox.askyesno(
                APP_NAME, "A download or phone transfer is still running. Stop it and update now?"):
            return
        self.cancel.set()
        self.update_btn.configure(state="disabled", text="Downloading 0%")

        def work():
            try:
                path = updater.download(up, lambda f: self.events.put(("update_progress", f)))
                self.events.put(("update_ready", path))
            except Exception as e:  # noqa: BLE001
                self.events.put(("update_error", str(e)))

        threading.Thread(target=work, daemon=True).start()

    def _finish_update(self, path):
        self.update_btn.configure(text="Installing…")
        self._remember()
        try:
            updater.launch_installer(path)
        except Exception as e:  # noqa: BLE001
            self.events.put(("update_error", f"Couldn't start the installer: {e}"))
            return
        self.after(300, self.destroy)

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
                        fg, bg = pill_colors(text)
                        self.rows[i][1].configure(text=text, text_color=fg, fg_color=bg)
                        if len(ev) > 3:
                            self.rows[i][0].configure(text=f"\u26A0  {ev[3][:90]}", text_color=RED)
                elif kind == "progress":
                    done, total, ok = ev[1], ev[2], ev[3]
                    self.progress.set(done / total if total else 0)
                    self.status.configure(text=f"{done} of {total} processed · {ok} saved")
                elif kind == "update":
                    self._show_update(ev[1])
                elif kind == "update_progress":
                    self.update_btn.configure(text=f"Downloading {int(ev[1] * 100)}%")
                elif kind == "update_ready":
                    self._finish_update(ev[1])
                elif kind == "update_error":
                    self.update_btn.configure(state="normal", text="Update now")
                    messagebox.showerror(APP_NAME, f"Update failed: {ev[1]}")
                elif kind == "phones":
                    self._show_phones(ev[1], ev[2])
                elif kind == "phone_log":
                    self.phone_busy = True
                    self.status.configure(text=ev[1])
                elif kind == "phone_done":
                    self.phone_busy = False
                    self.send_folder_btn.configure(state="normal")
                    self.driver_btn.configure(state="normal")
                    self.status.configure(text=ev[1])
                    if ev[1].startswith(("Couldn't", "Driver install failed")):
                        messagebox.showerror(APP_NAME, ev[1])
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
