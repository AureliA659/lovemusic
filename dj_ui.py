import queue
import threading
from datetime import datetime
import json
import math
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
import tkinter as tk

import sounddevice as sd

from dj_engine import DJEngine, Deck
from dj_library import DJLibrary, LibraryTrack
from lovemusic_core import DOWNLOAD_DIR, EDITED_DIR
from midi_manager import MidiManager


MIDI_ACTIONS = (
    "deck_a.play",
    "deck_b.play",
    "crossfader",
    "deck_a.volume",
    "deck_b.volume",
    "deck_a.low",
    "deck_a.mid",
    "deck_a.high",
    "deck_b.low",
    "deck_b.mid",
    "deck_b.high",
    "deck_a.cue.0",
    "deck_a.cue.1",
    "deck_b.cue.0",
    "deck_b.cue.1",
)


class DJStudioPanel:
    def __init__(self, parent, status_callback, history_callback, close_callback=None):
        self.parent = parent
        self.set_status = status_callback
        self.log_history = history_callback
        self.close_callback = close_callback
        self.engine = DJEngine()
        self.library = DJLibrary(DOWNLOAD_DIR / "dj_library.sqlite")
        self.midi = MidiManager(DOWNLOAD_DIR / "midi_mapping.json", self._midi_action)
        self.tracks: dict[str, LibraryTrack] = {}
        self.deck_tracks: dict[str, LibraryTrack] = {}
        self.library_items: list[LibraryTrack] = []
        self.analysis_queue = queue.Queue()
        self.recording = False
        self.recording_started = None
        self.updating_time = False
        self.widgets: dict[str, tk.Misc] = {}
        self.variables: dict[str, tk.Variable] = {}
        self._closed = False
        self._build()
        self._restore_session()
        self._refresh_library()
        self.parent.after(200, self._refresh_runtime)
        self.parent.after(100, self._poll_analysis)

    def _build(self):
        container = ttk.Frame(self.parent, style="Surface.TFrame")
        container.pack(fill="both", expand=True)
        toolbar = ttk.Frame(container, style="Card.TFrame", padding=(10, 8))
        toolbar.pack(fill="x", pady=(0, 8))
        ttk.Label(toolbar, text="DJ MODE", style="CardEyebrow.TLabel").pack(side="left")
        ttk.Button(
            toolbar,
            text="Plein écran",
            style="Ghost.TButton",
            command=self._toggle_fullscreen,
        ).pack(side="left", padx=(12, 4))
        self._build_audio_selector(toolbar)
        self._build_midi_controls(toolbar)

        content = ttk.Panedwindow(container, orient="horizontal")
        content.pack(fill="both", expand=True)
        library_panel = ttk.Frame(content, style="Card.TFrame", padding=9)
        decks_panel = ttk.Frame(content, style="Surface.TFrame")
        content.add(library_panel, weight=2)
        content.add(decks_panel, weight=5)
        self._build_library(library_panel)
        self._build_decks(decks_panel)
        self.parent.bind_all("<KeyPress>", self._key_press)

    def _build_audio_selector(self, parent):
        ttk.Label(parent, text="SORTIE", style="CardEyebrow.TLabel").pack(
            side="left", padx=(12, 5)
        )
        self.variables["output"] = tk.StringVar(value="Sortie système")
        devices = ["Sortie système"] + [
            f"{index} - {device['name']}"
            for index, device in enumerate(sd.query_devices())
            if device["max_output_channels"] >= 2
        ]
        self.widgets["output"] = ttk.Combobox(
            parent,
            values=devices,
            textvariable=self.variables["output"],
            state="readonly",
            width=26,
        )
        self.widgets["output"].pack(side="left")
        self.variables["monitor"] = tk.StringVar(value="Aucune pré-écoute")
        self.widgets["monitor"] = ttk.Combobox(
            parent,
            values=["Aucune pré-écoute"] + devices[1:],
            textvariable=self.variables["monitor"],
            state="readonly",
            width=26,
        )
        ttk.Label(parent, text="CASQUE", style="CardEyebrow.TLabel").pack(
            side="left", padx=(9, 5)
        )
        self.widgets["monitor"].pack(side="left")

    def _build_midi_controls(self, parent):
        self.variables["midi_port"] = tk.StringVar()
        self.widgets["midi_port"] = ttk.Combobox(
            parent,
            values=MidiManager.input_names(),
            textvariable=self.variables["midi_port"],
            state="readonly",
            width=24,
        )
        ports = MidiManager.input_names()
        if ports:
            self.variables["midi_port"].set(ports[0])
        ttk.Label(parent, text="MIDI", style="CardEyebrow.TLabel").pack(
            side="left", padx=(12, 5)
        )
        self.widgets["midi_port"].pack(side="left")
        ttk.Button(
            parent,
            text="Connecter",
            style="Ghost.TButton",
            command=self._connect_midi,
        ).pack(side="left", padx=3)
        self.variables["midi_action"] = tk.StringVar(value=MIDI_ACTIONS[0])
        ttk.Combobox(
            parent,
            values=MIDI_ACTIONS,
            textvariable=self.variables["midi_action"],
            state="readonly",
            width=17,
        ).pack(side="left")
        ttk.Button(
            parent,
            text="Apprendre",
            style="Ghost.TButton",
            command=self._learn_midi,
        ).pack(side="left", padx=3)

    def _build_library(self, parent):
        ttk.Label(parent, text="BIBLIOTHÈQUE DJ", style="Eyebrow.TLabel").pack(anchor="w")
        search_row = ttk.Frame(parent, style="Card.TFrame")
        search_row.pack(fill="x", pady=(7, 6))
        self.variables["library_search"] = tk.StringVar()
        self.variables["library_search"].trace_add("write", self._refresh_library_event)
        ttk.Entry(
            search_row,
            textvariable=self.variables["library_search"],
        ).pack(side="left", fill="x", expand=True)
        self.variables["favorites"] = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            search_row,
            text="Favoris",
            variable=self.variables["favorites"],
            command=self._refresh_library,
        ).pack(side="right", padx=(6, 0))

        action_row = ttk.Frame(parent, style="Card.TFrame")
        action_row.pack(fill="x", pady=(0, 6))
        for label, command in (
            ("Importer dossier", self._import_folder),
            ("Importer fichier", self._import_file),
            ("Playlist", self._create_playlist),
        ):
            ttk.Button(
                action_row,
                text=label,
                style="Ghost.TButton",
                command=command,
            ).pack(side="left", padx=1)

        self.widgets["library"] = tk.Listbox(
            parent,
            bg="#0f172a",
            fg="#e5e7eb",
            selectbackground="#287d6a",
            highlightthickness=0,
            activestyle="none",
            relief="flat",
            borderwidth=0,
            font=("Segoe UI", 8),
        )
        self.widgets["library"].pack(fill="both", expand=True, pady=(0, 7))
        self.widgets["library"].bind(
            "<Double-Button-1>",
            lambda _event: self._load_selected("a"),
        )
        playlist_row = ttk.Frame(parent, style="Card.TFrame")
        playlist_row.pack(fill="x", pady=(0, 5))
        self.variables["playlist"] = tk.StringVar()
        self.widgets["playlist"] = ttk.Combobox(
            playlist_row,
            textvariable=self.variables["playlist"],
            state="readonly",
            width=18,
        )
        self.widgets["playlist"].pack(side="left", fill="x", expand=True)
        self.widgets["playlist"].bind(
            "<<ComboboxSelected>>",
            lambda _event: self._show_playlist(),
        )
        ttk.Button(
            playlist_row,
            text="Tous",
            style="Ghost.TButton",
            command=self._show_all_tracks,
        ).pack(side="right", padx=(5, 0))
        deck_buttons = ttk.Frame(parent, style="Card.TFrame")
        deck_buttons.pack(fill="x")
        ttk.Button(
            deck_buttons,
            text="Charger A",
            style="Accent.TButton",
            command=lambda: self._load_selected("a"),
        ).pack(side="left", fill="x", expand=True, padx=(0, 3))
        ttk.Button(
            deck_buttons,
            text="Charger B",
            style="Accent.TButton",
            command=lambda: self._load_selected("b"),
        ).pack(side="left", fill="x", expand=True, padx=(3, 3))
        ttk.Button(
            deck_buttons,
            text="★",
            style="Ghost.TButton",
            command=self._toggle_favorite,
        ).pack(side="left")

    def _build_decks(self, parent):
        decks = ttk.Frame(parent, style="Surface.TFrame")
        decks.pack(fill="both", expand=True)
        self._build_deck(decks, "a", "DECK A")
        self._build_deck(decks, "b", "DECK B")
        master = ttk.LabelFrame(
            parent,
            text="Master",
            style="Panel.TLabelframe",
            padding=9,
        )
        master.pack(fill="x", pady=(8, 0))
        self.variables["crossfader"] = tk.DoubleVar(value=0.0)
        ttk.Label(master, text="A", style="Card.TLabel").pack(side="left")
        ttk.Scale(
            master,
            from_=-1,
            to=1,
            variable=self.variables["crossfader"],
            command=self._set_crossfader,
        ).pack(side="left", fill="x", expand=True, padx=5)
        ttk.Label(master, text="B", style="Card.TLabel").pack(side="left")
        ttk.Button(
            master,
            text="SYNC B → A",
            style="Ghost.TButton",
            command=self._sync_b,
        ).pack(side="left", padx=8)
        self.widgets["record"] = ttk.Button(
            master,
            text="● Enregistrer le set",
            style="Record.TButton",
            command=self._toggle_recording,
        )
        self.widgets["record"].pack(side="left", padx=3)
        self.variables["master_info"] = tk.StringVar(value="Mix prêt · 0 dBFS")
        ttk.Label(
            master,
            textvariable=self.variables["master_info"],
            style="Card.TLabel",
        ).pack(side="right")

        for column in range(2):
            decks.columnconfigure(column, weight=1)

    def _build_deck(self, parent, deck_id, title):
        column = ttk.LabelFrame(
            parent,
            text=title,
            style="Panel.TLabelframe",
            padding=9,
        )
        column.pack(side="left", fill="both", expand=True, padx=(0 if deck_id == "a" else 4, 4))

        self.variables[f"{deck_id}_title"] = tk.StringVar(value="Aucun morceau")
        ttk.Label(
            column,
            textvariable=self.variables[f"{deck_id}_title"],
            style="Card.TLabel",
            font=("Segoe UI Semibold", 10),
        ).pack(anchor="w")
        self.variables[f"{deck_id}_meta"] = tk.StringVar(value="BPM — · Tonalité —")
        ttk.Label(
            column,
            textvariable=self.variables[f"{deck_id}_meta"],
            style="Card.TLabel",
        ).pack(anchor="w", pady=(2, 5))

        transport = ttk.Frame(column, style="Card.TFrame")
        transport.pack(fill="x")
        for label, command in (
            ("▶", lambda: self._play(deck_id)),
            ("❚❚", lambda: self._pause(deck_id)),
            ("■", lambda: self._stop(deck_id)),
            ("− Jog", lambda: self._nudge(deck_id, -0.12)),
            ("Jog +", lambda: self._nudge(deck_id, 0.12)),
            ("Cue", lambda: self._cue(deck_id)),
            ("Quantize", lambda: self._quantize(deck_id)),
        ):
            ttk.Button(
                transport,
                text=label,
                style="Accent.TButton" if label == "▶" else "Ghost.TButton",
                command=command,
                width=5 if label in ("▶", "❚❚", "■") else 8,
            ).pack(side="left", padx=1)

        timeline = ttk.Frame(column, style="Card.TFrame")
        timeline.pack(fill="x", pady=(6, 7))
        self.variables[f"{deck_id}_position"] = tk.DoubleVar(value=0.0)
        ttk.Scale(
            timeline,
            from_=0,
            to=1,
            variable=self.variables[f"{deck_id}_position"],
            command=lambda _value, item=deck_id: self._seek(item),
        ).pack(fill="x")
        self.variables[f"{deck_id}_time"] = tk.StringVar(value="00:00.000 / 00:00.000")
        ttk.Label(
            timeline,
            textvariable=self.variables[f"{deck_id}_time"],
            style="Card.TLabel",
        ).pack(anchor="w")

        hot_cues = ttk.Frame(column, style="Card.TFrame")
        hot_cues.pack(fill="x", pady=(0, 8))
        ttk.Label(hot_cues, text="HOT CUES", style="CardEyebrow.TLabel").pack(side="left")
        for cue in range(4):
            button = ttk.Button(
                hot_cues,
                text=str(cue + 1),
                width=3,
                style="Ghost.TButton",
                command=lambda item=deck_id, index=cue: self._hot_cue(item, index),
            )
            button.pack(side="left", padx=2)
            button.bind(
                "<Button-3>",
                lambda _event, item=deck_id, index=cue: self._clear_cue(item, index),
            )
        self.variables[f"{deck_id}_monitor"] = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            hot_cues,
            text="Casque",
            variable=self.variables[f"{deck_id}_monitor"],
            command=lambda item=deck_id: self._set_monitor_deck(item),
        ).pack(side="left", padx=(6, 0))

        controls = ttk.Frame(column, style="Card.TFrame")
        controls.pack(fill="both", expand=True)
        self._build_scale(controls, deck_id, "pitch", "PITCH", 0.84, 1.16, 1.0)
        self._build_scale(controls, deck_id, "volume", "VOLUME", 0.0, 2.0, 1.0)
        ttk.Separator(controls, orient="horizontal").pack(fill="x", pady=6)
        self._build_eq(controls, deck_id)
        ttk.Separator(controls, orient="horizontal").pack(fill="x", pady=6)
        self._build_scale(controls, deck_id, "highpass", "HP", 0.0, 4000.0, 0.0)
        self._build_scale(controls, deck_id, "lowpass", "LP", 500.0, 20000.0, 20000.0)
        echo = ttk.Frame(controls, style="Card.TFrame")
        echo.pack(fill="x", pady=(5, 0))
        self.variables[f"{deck_id}_echo"] = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            echo,
            text="Écho 1/4",
            variable=self.variables[f"{deck_id}_echo"],
            command=lambda item=deck_id: self._set_echo(item),
        ).pack(side="left")
        self.variables[f"{deck_id}_flanger"] = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            echo,
            text="Flanger",
            variable=self.variables[f"{deck_id}_flanger"],
            command=lambda item=deck_id: self._set_flanger(item),
        ).pack(side="left")
        self.variables[f"{deck_id}_reverb"] = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            echo,
            text="Reverb",
            variable=self.variables[f"{deck_id}_reverb"],
            command=lambda item=deck_id: self._set_reverb(item),
        ).pack(side="left")

    def _build_scale(self, parent, deck_id, control, label, low, high, default):
        frame = ttk.Frame(parent, style="Card.TFrame")
        frame.pack(fill="x", pady=2)
        ttk.Label(frame, text=label, style="Card.TLabel", width=7).pack(side="left")
        variable = tk.DoubleVar(value=default)
        self.variables[f"{deck_id}_{control}"] = variable
        ttk.Scale(
            frame,
            from_=low,
            to=high,
            variable=variable,
            command=lambda _value, item=deck_id, name=control: self._set_deck_control(item, name),
        ).pack(side="left", fill="x", expand=True)

    def _build_eq(self, parent, deck_id):
        for control, label in (("low", "BASSES"), ("mid", "MEDIUM"), ("high", "AIGUS")):
            self._build_scale(parent, deck_id, control, label, -24, 24, 0.0)

    def _toggle_fullscreen(self):
        root = self.parent.winfo_toplevel()
        fullscreen = bool(root.attributes("-fullscreen"))
        root.attributes("-fullscreen", not fullscreen)

    def _key_press(self, event):
        notebook = self.parent.master
        if (
            hasattr(notebook, "select")
            and notebook.select() != str(self.parent)
        ):
            return
        focused = self.parent.focus_get()
        if focused is not None and focused.winfo_class() in (
            "Entry",
            "TEntry",
            "TCombobox",
            "Text",
        ):
            return
        key = event.keysym.lower()
        cue_map = {
            "q": ("a", 0),
            "w": ("a", 1),
            "e": ("a", 2),
            "r": ("a", 3),
            "a": ("b", 0),
            "s": ("b", 1),
            "d": ("b", 2),
            "f": ("b", 3),
        }
        if key == "space":
            deck = self.engine.deck_a
            self._pause("a") if deck.playing else self._play("a")
            return "break"
        if key == "return":
            deck = self.engine.deck_b
            self._pause("b") if deck.playing else self._play("b")
            return "break"
        if key in cue_map:
            self._hot_cue(*cue_map[key])
            return "break"
        if key in ("left", "right"):
            current = self.variables["crossfader"].get()
            value = max(-1.0, min(1.0, current + (-0.05 if key == "left" else 0.05)))
            self.variables["crossfader"].set(value)
            self.engine.set_crossfader(value)
            return "break"

    def _refresh_library_event(self, *_args):
        self._refresh_library()

    def _refresh_library(self):
        query = self.variables["library_search"].get()
        tracks = self.library.search(
            query,
            favorites_only=self.variables["favorites"].get(),
        )
        self.library_items = tracks
        listbox = self.widgets["library"]
        listbox.delete(0, tk.END)
        for track in tracks:
            star = "★ " if track.favorite else ""
            key = track.key or "?"
            bpm = f"{track.bpm:.1f}" if track.bpm else "?"
            listbox.insert(tk.END, f"{star}{track.title}  ·  {bpm} BPM  ·  {key}")
        self._refresh_playlists()

    def _refresh_playlists(self):
        self.widgets["playlist"].configure(
            values=[name for _playlist_id, name in self.library.playlists()]
        )

    def _show_playlist(self):
        name = self.variables["playlist"].get()
        playlist = next(
            (
                (playlist_id, playlist_name)
                for playlist_id, playlist_name in self.library.playlists()
                if playlist_name == name
            ),
            None,
        )
        if playlist is None:
            return
        self.library_items = self.library.playlist_tracks(playlist[0])
        listbox = self.widgets["library"]
        listbox.delete(0, tk.END)
        for track in self.library_items:
            listbox.insert(
                tk.END,
                f"{track.title}  ·  {track.bpm:.1f} BPM  ·  {track.key or '?'}",
            )

    def _show_all_tracks(self):
        self.variables["playlist"].set("")
        self._refresh_library()

    def _selected_track(self):
        selection = self.widgets["library"].curselection()
        if not selection:
            return None
        return self.library_items[selection[0]]

    def _import_file(self):
        path = filedialog.askopenfilename(
            title="Importer dans la bibliothèque DJ",
            initialdir=str(DOWNLOAD_DIR.resolve()),
        )
        if path:
            self._enqueue_analysis([Path(path)])

    def _import_folder(self):
        folder = filedialog.askdirectory(
            title="Importer un dossier dans la bibliothèque DJ",
            initialdir=str(DOWNLOAD_DIR.resolve()),
        )
        if folder:
            self._enqueue_analysis(list(Path(folder).rglob("*")))

    def _enqueue_analysis(self, paths):
        files = [path for path in paths if path.is_file()]
        self.set_status(f"Analyse DJ de {len(files)} fichier(s) en cours...")

        def worker():
            results = []
            errors = []
            with DJLibrary(DOWNLOAD_DIR / "dj_library.sqlite") as worker_library:
                for path in files:
                    try:
                        results.append(worker_library.analyze(path))
                    except Exception as exc:
                        errors.append(f"{path.name}: {exc}")
            self.analysis_queue.put((results, errors))

        threading.Thread(target=worker, daemon=True, name="LoveMusic DJ analysis").start()

    def _poll_analysis(self):
        if self._closed:
            return
        try:
            results, errors = self.analysis_queue.get_nowait()
        except queue.Empty:
            pass
        else:
            self._refresh_library()
            if errors:
                self.set_status(f"{len(results)} fichier(s) importé(s), {len(errors)} erreur(s)")
                self.log_history(errors[0])
            else:
                self.set_status(f"{len(results)} fichier(s) importé(s) dans la bibliothèque DJ")
                self.log_history(f"Bibliothèque DJ: {len(results)} fichier(s)")
        self.parent.after(100, self._poll_analysis)

    def _load_selected(self, deck_id):
        track = self._selected_track()
        if track is None:
            messagebox.showinfo("Bibliothèque DJ", "Sélectionne un morceau.")
            return
        try:
            deck = self._deck(deck_id)
            deck.load_file(track.path)
            deck.set_bpm(track.bpm if track.bpm > 0 else 120.0)
            self.deck_tracks[deck_id] = track
            self.variables[f"{deck_id}_title"].set(track.title)
            self.variables[f"{deck_id}_meta"].set(
                f"{track.bpm:.1f} BPM · Tonalité {track.key or '—'}"
            )
            self.set_status(f"{track.title} chargé sur le deck {deck_id.upper()}")
        except Exception as exc:
            messagebox.showerror("Deck DJ", f"Chargement impossible :\n{exc}")

    def _deck(self, deck_id) -> Deck:
        return self.engine.deck_a if deck_id == "a" else self.engine.deck_b

    def _ensure_audio(self):
        try:
            if self.engine.stream is None:
                selected = self.variables["output"].get()
                device = None
                if selected != "Sortie système":
                    device = int(selected.split(" - ", 1)[0])
                selected_monitor = self.variables["monitor"].get()
                monitor_device = (
                    None
                    if selected_monitor == "Aucune pré-écoute"
                    else int(selected_monitor.split(" - ", 1)[0])
                )
                self.engine.start(
                    output_device=device,
                    monitor_device=monitor_device,
                )
        except Exception as exc:
            messagebox.showerror("Sortie audio", f"Impossible de démarrer le moteur DJ :\n{exc}")
            return False
        return True

    def _play(self, deck_id):
        if not self._ensure_audio():
            return
        deck = self._deck(deck_id)
        if not len(deck.samples):
            messagebox.showinfo("Deck DJ", f"Charge un morceau sur le deck {deck_id.upper()}.")
            return
        deck.play()
        if deck_id in self.deck_tracks:
            self.library.record_play(Path(self.deck_tracks[deck_id].path))
        self.set_status(f"Deck {deck_id.upper()} en lecture")

    def _pause(self, deck_id):
        self._deck(deck_id).pause()
        self.set_status(f"Deck {deck_id.upper()} en pause")

    def _stop(self, deck_id):
        deck = self._deck(deck_id)
        deck.pause()
        deck.set_position(0)
        self.set_status(f"Deck {deck_id.upper()} arrêté")

    def _cue(self, deck_id):
        deck = self._deck(deck_id)
        deck.pause()
        if deck.cues[0] is not None:
            deck.hot_cue(0, play=False)
        else:
            deck.set_cue(0)
            deck.pause()
        self.set_status(f"Cue principal du deck {deck_id.upper()}")

    def _hot_cue(self, deck_id, cue_index):
        deck = self._deck(deck_id)
        if deck.cues[cue_index] is None:
            deck.set_cue(cue_index)
            self.set_status(f"Hot cue {cue_index + 1} enregistré sur le deck {deck_id.upper()}")
            return
        if not self._ensure_audio():
            return
        deck.hot_cue(cue_index)
        self.set_status(f"Hot cue {cue_index + 1} du deck {deck_id.upper()}")

    def _clear_cue(self, deck_id, cue_index):
        self._deck(deck_id).cues[cue_index] = None
        self.set_status(f"Hot cue {cue_index + 1} effacé")

    def _quantize(self, deck_id):
        deck = self._deck(deck_id)
        if deck.bpm <= 0:
            return
        beat_frames = deck.sample_rate * 60 / deck.bpm
        beat = round(deck.position / beat_frames)
        deck.set_position(beat * beat_frames)
        self.set_status(f"Deck {deck_id.upper()} aligné sur le beat")

    def _nudge(self, deck_id, seconds):
        self._deck(deck_id).nudge(seconds)
        self.set_status(
            f"Jog deck {deck_id.upper()} {seconds:+.2f} s"
        )

    def _seek(self, deck_id):
        if self.updating_time:
            return
        deck = self._deck(deck_id)
        if len(deck.samples):
            deck.set_position(
                self.variables[f"{deck_id}_position"].get() * len(deck.samples)
            )

    def _sync_b(self):
        try:
            self.engine.sync_decks(self.engine.deck_a.bpm)
            self.variables["b_pitch"].set(self.engine.deck_b.pitch)
            self.set_status(
                f"Decks synchronisés à {self.engine.deck_a.bpm:.1f} BPM"
            )
        except ValueError as exc:
            messagebox.showerror("Sync", str(exc))

    def _set_crossfader(self, _value):
        self.engine.set_crossfader(self.variables["crossfader"].get())

    def _set_deck_control(self, deck_id, control):
        deck = self._deck(deck_id)
        value = self.variables[f"{deck_id}_{control}"].get()
        if control == "pitch":
            deck.set_pitch(value)
        elif control == "volume":
            deck.set_gain(value)
        elif control in ("low", "mid", "high"):
            deck.set_eq(
                self.variables[f"{deck_id}_low"].get(),
                self.variables[f"{deck_id}_mid"].get(),
                self.variables[f"{deck_id}_high"].get(),
            )
        elif control == "highpass":
            deck.set_filters(
                value,
                self.variables[f"{deck_id}_lowpass"].get(),
            )
        elif control == "lowpass":
            deck.set_filters(
                self.variables[f"{deck_id}_highpass"].get(),
                value,
            )

    def _set_echo(self, deck_id):
        bpm = max(1.0, self._deck(deck_id).bpm)
        self._deck(deck_id).set_echo(
            self.variables[f"{deck_id}_echo"].get(),
            delay_seconds=60 / bpm,
            feedback=0.32,
            mix=0.28,
        )

    def _set_monitor_deck(self, deck_id):
        enabled = self.variables[f"{deck_id}_monitor"].get()
        if deck_id == "a":
            self.engine.monitor_a = enabled
        else:
            self.engine.monitor_b = enabled
        if enabled and self.engine.stream is None:
            self._ensure_audio()

    def _set_flanger(self, deck_id):
        self._deck(deck_id).set_flanger(
            self.variables[f"{deck_id}_flanger"].get(),
            depth=0.65,
        )

    def _set_reverb(self, deck_id):
        self._deck(deck_id).set_reverb(
            self.variables[f"{deck_id}_reverb"].get(),
            mix=0.22,
        )

    def _toggle_recording(self):
        if self.recording:
            try:
                path = self.engine.stop_recording()
            except RuntimeError as exc:
                messagebox.showerror("Enregistrement DJ", str(exc))
                return
            self.recording = False
            self.widgets["record"].configure(text="● Enregistrer le set")
            self.set_status(f"Set enregistré : {path.name}")
            self.log_history(f"Set DJ enregistré : {path.name}")
            return
        output = EDITED_DIR / f"dj_set_{datetime.now():%Y%m%d_%H%M%S}.wav"
        self.engine.start_recording(output)
        self.recording = True
        self.recording_started = datetime.now()
        self.widgets["record"].configure(text="■ Arrêter le recording")
        self.set_status("Enregistrement master du set en cours")

    def _toggle_favorite(self):
        track = self._selected_track()
        if track is None:
            return
        self.library.set_favorite(Path(track.path), not track.favorite)
        self._refresh_library()

    def _create_playlist(self):
        track = self._selected_track()
        if track is None:
            messagebox.showinfo("Playlist", "Sélectionne un morceau à ajouter.")
            return
        name = simpledialog.askstring(
            "Nouvelle playlist",
            "Nom de la playlist :",
            initialvalue="Set DJ",
            parent=self.parent.winfo_toplevel(),
        )
        if not name:
            return
        try:
            playlist_id = self.library.create_playlist(name)
            self.library.add_to_playlist(playlist_id, Path(track.path))
        except Exception as exc:
            messagebox.showerror("Playlist", str(exc))
            return
        self.set_status(f"Playlist « {name} » créée avec {track.title}")
        self._refresh_playlists()
        self.variables["playlist"].set(name)
        self._show_playlist()

    def _connect_midi(self):
        if not MidiManager.available():
            messagebox.showwarning(
                "MIDI",
                "Installe mido et python-rtmidi pour activer les contrôleurs.",
            )
            return
        try:
            self.midi.start(self.variables["midi_port"].get() or None)
        except RuntimeError as exc:
            messagebox.showerror("MIDI", str(exc))
            return
        self.set_status("Contrôleur MIDI connecté")

    def _learn_midi(self):
        self.midi.learn(self.variables["midi_action"].get())
        self.set_status(
            f"Bouge un contrôle MIDI pour mapper {self.variables['midi_action'].get()}"
        )

    def _midi_action(self, action, value):
        def apply():
            parts = action.split(".")
            if action == "crossfader":
                mapped = value * 2 - 1
                self.variables["crossfader"].set(mapped)
                self.engine.set_crossfader(mapped)
            elif len(parts) >= 2:
                deck_id = "a" if parts[0] == "deck_a" else "b"
                control = parts[1]
                if control == "play" and value > 0.5:
                    self._play(deck_id)
                elif control == "volume":
                    self.variables[f"{deck_id}_volume"].set(value * 2)
                    self._set_deck_control(deck_id, "volume")
                elif control in ("low", "mid", "high"):
                    mapped = value * 48 - 24
                    self.variables[f"{deck_id}_{control}"].set(mapped)
                    self._set_deck_control(deck_id, control)
                elif control == "cue" and len(parts) == 3 and value > 0.5:
                    self._hot_cue(deck_id, int(parts[2]))

        self.parent.after(0, apply)

    def _refresh_runtime(self):
        if self._closed:
            return
        for deck_id in ("a", "b"):
            deck = self._deck(deck_id)
            if len(deck.samples):
                fraction = deck.position / len(deck.samples)
                self.updating_time = True
                self.variables[f"{deck_id}_position"].set(fraction)
                self.updating_time = False
                current = self._format_time(deck.position_seconds)
                self.variables[f"{deck_id}_time"].set(
                    f"{current} / {self._format_time(deck.duration)}"
                )
        db_value = 20 * math.log10(max(self.engine.master_peak, 1e-6))
        self.variables["master_info"].set(f"MASTER {db_value:.1f} dBFS")
        if self.recording and self.recording_started is not None:
            elapsed = datetime.now() - self.recording_started
            self.variables["master_info"].set(
                f"REC {self._format_time(elapsed.total_seconds())}"
            )
        self.parent.after(100, self._refresh_runtime)

    @staticmethod
    def _format_time(seconds):
        minutes, remainder = divmod(max(0.0, float(seconds)), 60)
        return f"{int(minutes):02d}:{remainder:06.3f}"

    def close(self):
        if self._closed:
            return
        self._closed = True
        self.midi.stop()
        self.engine.close()
        self._save_session()
        self.library.close()

    def _save_session(self):
        session = {
            "crossfader": self.engine.crossfader,
            "decks": {},
        }
        for deck_id, deck in (("a", self.engine.deck_a), ("b", self.engine.deck_b)):
            track = self.deck_tracks.get(deck_id)
            session["decks"][deck_id] = {
                "path": track.path if track else None,
                "position": deck.position,
                "pitch": deck.pitch,
                "cues": deck.cues,
            }
        path = DOWNLOAD_DIR / "dj_session.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(session, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(path)

    def _restore_session(self):
        path = DOWNLOAD_DIR / "dj_session.json"
        if not path.exists():
            return
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.engine.set_crossfader(float(saved.get("crossfader", 0.0)))
        self.variables["crossfader"].set(self.engine.crossfader)
        for deck_id, data in saved.get("decks", {}).items():
            if deck_id not in ("a", "b") or not isinstance(data, dict):
                continue
            track_path = data.get("path")
            if track_path and Path(track_path).exists():
                track = self.library.get(Path(track_path))
                if track is None:
                    try:
                        track = self.library.analyze(Path(track_path))
                    except (OSError, RuntimeError, ValueError):
                        continue
                deck = self._deck(deck_id)
                deck.load_file(track_path)
                deck.set_bpm(track.bpm if track.bpm > 0 else 120.0)
                deck.set_pitch(float(data.get("pitch", 1.0)))
                deck.set_position(float(data.get("position", 0.0)))
                cues = data.get("cues", [])
                deck.cues = [
                    float(value) if isinstance(value, (int, float)) else None
                    for value in cues[:4]
                ] + [None] * max(0, 4 - len(cues))
                self.deck_tracks[deck_id] = track
                self.variables[f"{deck_id}_title"].set(track.title)
                self.variables[f"{deck_id}_meta"].set(
                    f"{track.bpm:.1f} BPM · Tonalité {track.key or '—'}"
                )
