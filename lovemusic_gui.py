import threading
import time
from collections import deque
from dataclasses import dataclass
from math import ceil
from pathlib import Path
from queue import Empty, Queue
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import librosa
import matplotlib
import numpy as np
import sounddevice as sd
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from matplotlib.widgets import SpanSelector

from lovemusic_core import (
    AUDIO_FILE_TYPES,
    DOWNLOAD_DIR,
    FORMATS,
    apply_audio_speed,
    apply_audio_volume,
    convert_audio_file_to_mp3,
    download_media,
    ensure_ffmpeg_available,
    get_media_info,
    merge_audio_paths,
    normalize_audio_file,
    trim_audio_segment,
)
from mixer import Mixer
from synth import Synth
from recorder import AudioRecorder
from built_in_sounds import ensure_base_sounds

matplotlib.use("TkAgg")

DESKTOP_READY = True
DESKTOP_ERROR = ""


@dataclass
class AudioTrack:
    path: Path
    samples: np.ndarray
    sample_rate: int
    duration: float
    waveform_times: np.ndarray
    waveform_values: np.ndarray
    amplitude_min: float
    amplitude_max: float
    tempo: float
    beat_times: np.ndarray


def _build_waveform_envelope(samples: np.ndarray, sample_rate: int, max_points: int = 12000):
    if len(samples) <= max_points:
        indices = np.arange(len(samples))
        return indices / sample_rate, samples

    chunk_size = ceil(len(samples) / max_points)
    full_count = len(samples) // chunk_size
    full_sample_count = full_count * chunk_size
    windows = samples[:full_sample_count].reshape(full_count, chunk_size)
    minimum_indices = windows.argmin(axis=1)
    maximum_indices = windows.argmax(axis=1)
    base_indices = np.arange(full_count) * chunk_size
    indices = np.column_stack((base_indices + minimum_indices, base_indices + maximum_indices))
    values = np.column_stack((windows.min(axis=1), windows.max(axis=1)))
    order = np.argsort(indices, axis=1)
    indices = np.take_along_axis(indices, order, axis=1).reshape(-1)
    values = np.take_along_axis(values, order, axis=1).reshape(-1)

    if full_sample_count < len(samples):
        tail = samples[full_sample_count:]
        tail_indices = np.array([tail.argmin(), tail.argmax()])
        tail_values = np.array([tail.min(), tail.max()])
        tail_order = np.argsort(tail_indices)
        indices = np.concatenate((indices, full_sample_count + tail_indices[tail_order]))
        values = np.concatenate((values, tail_values[tail_order]))

    return indices / sample_rate, values


class PlaybackEngine:
    def __init__(self):
        self.stream = None
        self.lock = threading.Lock()
        self.track = None
        self.start_position = 0.0
        self.position = 0.0
        self.end_position = 0.0
        self.speed = 1.0
        self.loop_enabled = False
        self.finished_callback = None

    def stop(self):
        with self.lock:
            stream = self.stream
            self.stream = None
            self.track = None
            self.start_position = 0.0
            self.position = 0.0
            self.end_position = 0.0
            self.speed = 1.0
            self.finished_callback = None
        if stream is not None:
            stream.stop()
            stream.close()

    def set_speed(self, speed: float):
        with self.lock:
            self.speed = max(0.25, min(4.0, float(speed)))

    def play(self, track: AudioTrack, start_sample: int, end_sample: int, loop_enabled: bool, finished_callback=None, speed: float = 1.0):
        self.stop()
        with self.lock:
            self.track = track
            self.start_position = float(max(0, min(int(start_sample), len(track.samples))))
            self.position = float(max(0, min(int(start_sample), len(track.samples))))
            self.end_position = max(self.position, min(int(end_sample), len(track.samples)))
            self.speed = max(0.25, min(4.0, float(speed)))
            self.loop_enabled = bool(loop_enabled)
            self.finished_callback = finished_callback
            self.stream = sd.OutputStream(
                samplerate=track.sample_rate,
                channels=1,
                dtype="float32",
                blocksize=1024,
                callback=self._callback,
                latency="low",
            )
            self.stream.start()

    def _callback(self, outdata, frames, _time, status):
        finished_callback = None
        stop_stream = False
        with self.lock:
            if self.track is None:
                outdata.fill(0)
                raise sd.CallbackStop()

            samples = self.track.samples
            start = self.start_position
            end = self.end_position
            speed = self.speed
            length = end - start
            outdata.fill(0)

            if self.loop_enabled and length > 0:
                offsets = self.position - start + speed * np.arange(frames, dtype=np.float64)
                positions = start + np.remainder(offsets, length)
                self.position = start + np.remainder(self.position - start + speed * frames, length)
                active_frames = frames
            elif self.position < end:
                active_frames = min(frames, ceil((end - self.position) / speed))
                positions = self.position + speed * np.arange(active_frames, dtype=np.float64)
                self.position = min(end, self.position + speed * active_frames)
                if self.position >= end:
                    self.track = None
                    finished_callback = self.finished_callback
                    self.finished_callback = None
                    stop_stream = True
            else:
                active_frames = 0
                positions = np.empty(0, dtype=np.float64)
                self.track = None
                finished_callback = self.finished_callback
                self.finished_callback = None
                stop_stream = True

            if active_frames:
                left_indices = np.floor(positions).astype(np.intp)
                fractions = positions - left_indices
                right_indices = left_indices + 1
                if self.loop_enabled and length > 0:
                    right_indices = np.where(right_indices >= end, int(start), right_indices)
                else:
                    last_index = min(len(samples) - 1, max(int(start), ceil(end) - 1))
                    right_indices = np.minimum(right_indices, last_index)
                left_values = samples[left_indices]
                right_values = samples[right_indices]
                outdata[:active_frames, 0] = (
                    left_values + (right_values - left_values) * fractions
                ).astype(np.float32, copy=False)

        if finished_callback is not None:
            finished_callback()
        if stop_stream:
            raise sd.CallbackStop()



class LoveMusicApp:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("LoveMusic DJ Studio - Mixer Techno")
        self.root.configure(bg="#0b1220")
        self._configure_window_size()

        self.ffmpeg_command = None
        self.current_track = None
        self._beat_analysis_results = Queue()
        self._beat_analysis_jobs = 0
        self._beat_analysis_after_id = None
        self._closing = False
        self.playback_engine = PlaybackEngine()
        self.selection_start = 0.0
        self.selection_end = 0.0
        self.view_center = 0.0
        self.dragging_marker = None
        self.playback_after_id = None
        self.playback_started_at = None
        self.playback_start = 0.0
        self.playback_end = 0.0
        self.playhead_line = None
        self.selection_patch = None
        self.line_start = None
        self.line_end = None

        # Mixer et Synth
        self.mixer = Mixer(sample_rate=44100, num_channels=8)
        self.synth = Synth(num_voices=4, sample_rate=44100)
        self.mixer_thread = None
        self.mixer_running = False

        # Recorder
        self.recorder = AudioRecorder(sample_rate=44100, channels=1)
        self.recording = False
        self.recording_start_time = None

        # Playback speed
        self.playback_speed = 1.0

        self.url_var = tk.StringVar()
        self.status_var = tk.StringVar(value="Studio prêt")
        self.file_var = tk.StringVar(value="Aucun fichier audio chargé")
        self.selection_var = tk.StringVar(value="Sélection: 00:00.000 -> 00:00.000")
        self.media_info_var = tk.StringVar(value="Analyse YouTube: aucune")
        self.zoom_var = tk.DoubleVar(value=1.0)
        self.playback_var = tk.StringVar(value="Curseur: 00:00.000")
        self.loop_var = tk.BooleanVar(value=False)
        self.recording_var = tk.StringVar(value="Enregistrement: arrêté")

        self.history_items = deque(maxlen=30)
        self.history_listbox = None

        self.format_options = [f"{key} - {value['name']}" for key, value in FORMATS.items()]
        self.selected_format_var = tk.StringVar(value=self.format_options[0])

        self.base_sounds = ensure_base_sounds()
        self.base_sound_listbox = None

        self._configure_style()
        self._build_layout()
        self._create_waveform_canvas()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _configure_style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("App.TFrame", background="#0b1220")
        style.configure("Surface.TFrame", background="#101827")
        style.configure("Card.TFrame", background="#151f2e")
        style.configure("Panel.TLabelframe", background="#151f2e", foreground="#f3f4f6", borderwidth=1, relief="solid")
        style.configure("Panel.TLabelframe.Label", background="#151f2e", foreground="#a7b5c8", font=("Segoe UI Semibold", 9))
        style.configure("App.TLabel", background="#0b1220", foreground="#e5e7eb")
        style.configure("Card.TLabel", background="#151f2e", foreground="#d5deea", font=("Segoe UI", 9))
        style.configure("Eyebrow.TLabel", background="#101827", foreground="#62e6bd", font=("Segoe UI Semibold", 9))
        style.configure("CardEyebrow.TLabel", background="#151f2e", foreground="#62e6bd", font=("Segoe UI Semibold", 9))
        style.configure("Accent.TButton", background="#62e6bd", foreground="#071711", padding=(12, 9), font=("Segoe UI Semibold", 9), borderwidth=0)
        style.configure("Ghost.TButton", background="#202c3c", foreground="#e5eaf1", padding=(10, 8), font=("Segoe UI", 9), borderwidth=0)
        style.configure("Record.TButton", background="#c45067", foreground="#fff8f8", padding=(12, 10), font=("Segoe UI Semibold", 9), borderwidth=0)
        style.map("Accent.TButton", background=[("active", "#83f0cc"), ("disabled", "#344255")], foreground=[("disabled", "#8190a3")])
        style.map("Ghost.TButton", background=[("active", "#304258")])
        style.map("Record.TButton", background=[("active", "#dd637b")])
        style.configure("Studio.TNotebook", background="#101827", borderwidth=0, tabmargins=(0, 0, 0, 8))
        style.configure("Studio.TNotebook.Tab", background="#172233", foreground="#aab8ca", padding=(12, 9), font=("Segoe UI Semibold", 9), borderwidth=0)
        style.map(
            "Studio.TNotebook.Tab",
            background=[("selected", "#26374b"), ("active", "#202e40")],
            foreground=[("selected", "#62e6bd"), ("active", "#e7edf5")],
        )

    def _configure_window_size(self):
        self.root.update_idletasks()
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()

        window_width = min(screen_width, max(780, min(1900, int(screen_width * 0.92))))
        window_height = min(screen_height, max(560, min(1000, int(screen_height * 0.88))))
        offset_x = max(0, (screen_width - window_width) // 2)
        offset_y = max(0, (screen_height - window_height) // 2)

        min_width = min(window_width, max(720, int(screen_width * 0.72)))
        min_height = min(window_height, max(520, int(screen_height * 0.72)))

        self.root.geometry(f"{window_width}x{window_height}+{offset_x}+{offset_y}")
        self.root.minsize(min_width, min_height)

    def _build_mixer_panel(self, parent):
        tabs = ttk.Notebook(parent, style="Studio.TNotebook")
        tabs.pack(fill="both", expand=True)

        mixer_tab = ttk.Frame(tabs, style="Surface.TFrame", padding=10)
        synth_tab = ttk.Frame(tabs, style="Surface.TFrame", padding=10)
        record_tab = ttk.Frame(tabs, style="Surface.TFrame", padding=10)
        tabs.add(mixer_tab, text="Mixage")
        tabs.add(synth_tab, text="Synthé")
        tabs.add(record_tab, text="Rec")

        ttk.Label(mixer_tab, text="MASTER", style="Eyebrow.TLabel").pack(anchor="w", pady=(0, 4))
        master_scale = tk.Scale(
            mixer_tab,
            from_=0,
            to=100,
            orient="horizontal",
            bg="#111827",
            fg="#e5e7eb",
            troughcolor="#263449",
            activebackground="#62e6bd",
            highlightthickness=0,
            bd=0,
            command=lambda value: self.mixer.set_master_volume(float(value) / 100),
        )
        master_scale.set(int(self.mixer.master_volume * 100))
        master_scale.pack(fill="x", pady=(0, 12))

        channels_frame = ttk.LabelFrame(mixer_tab, text="Voies", style="Panel.TLabelframe", padding=8)
        channels_frame.pack(fill="both", expand=True)
        canvas = tk.Canvas(channels_frame, bg="#111827", highlightthickness=0, bd=0)
        scrollbar = ttk.Scrollbar(channels_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas, style="Card.TFrame")
        window_id = canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        scrollable_frame.bind(
            "<Configure>",
            lambda _event: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(window_id, width=event.width),
        )
        canvas.configure(yscrollcommand=scrollbar.set)
        for index in range(4):
            self._create_channel_control(scrollable_frame, index)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        ttk.Label(synth_tab, text="PADS", style="Eyebrow.TLabel").pack(anchor="w", pady=(0, 8))
        self._create_synth_pads(synth_tab)
        ttk.Label(synth_tab, text="Filtre", style="Card.TLabel").pack(anchor="w", pady=(20, 4))
        filter_scale = tk.Scale(
            synth_tab,
            from_=50,
            to=20000,
            orient="horizontal",
            bg="#111827",
            fg="#e5e7eb",
            troughcolor="#263449",
            activebackground="#62e6bd",
            highlightthickness=0,
            bd=0,
            command=lambda value: self.synth.set_filter_cutoff(float(value)),
        )
        filter_scale.set(5000)
        filter_scale.pack(fill="x")

        ttk.Label(record_tab, text="ENREGISTREMENT AUDIO", style="Eyebrow.TLabel").pack(anchor="w", pady=(0, 8))
        ttk.Label(
            record_tab,
            text="Capture l'entrée microphone de ton ordinateur.",
            style="Card.TLabel",
            wraplength=220,
        ).pack(anchor="w", pady=(0, 12))
        ttk.Label(record_tab, textvariable=self.recording_var, style="Card.TLabel").pack(anchor="w", pady=(0, 10))
        self.record_btn = ttk.Button(
            record_tab,
            text="Démarrer l'enregistrement",
            style="Record.TButton",
            command=self.start_recording,
        )
        self.record_btn.pack(fill="x", pady=(0, 6))
        self.stop_record_btn = ttk.Button(
            record_tab,
            text="Arrêter",
            style="Ghost.TButton",
            state="disabled",
            command=self.stop_recording,
        )
        self.stop_record_btn.pack(fill="x", pady=(0, 6))
        self.save_record_btn = ttk.Button(
            record_tab,
            text="Enregistrer le fichier",
            style="Accent.TButton",
            state="disabled",
            command=self.save_recording,
        )
        self.save_record_btn.pack(fill="x")

    def _create_channel_control(self, parent, channel_index):
        """Crée les contrôles pour un channel"""
        ch_frame = ttk.Frame(parent, style="Card.TFrame")
        ch_frame.pack(fill="x", pady=(0, 8), padx=4)

        channel = self.mixer.get_channel(channel_index)
        if not channel:
            return

        # Channel name
        ttk.Label(ch_frame, text=channel.name, style="Card.TLabel", font=("Segoe UI Semibold", 9)).pack(anchor="w")

        # Volume fader
        ttk.Label(ch_frame, text="Volume", style="Card.TLabel", font=("Segoe UI", 8)).pack(anchor="w", pady=(4, 2))
        vol_scale = tk.Scale(
            ch_frame, from_=0, to=100, orient="horizontal",
            bg="#111827", fg="#e5e7eb", troughcolor="#263449",
            activebackground="#62e6bd", highlightthickness=0, bd=0,
            command=lambda v: channel.set_volume(float(v) / 100)
        )
        vol_scale.set(int(channel.config.volume * 100))
        vol_scale.pack(fill="x", padx=(0, 4))

        # Pan
        ttk.Label(ch_frame, text="Pan", style="Card.TLabel", font=("Segoe UI", 8)).pack(anchor="w", pady=(4, 2))
        pan_scale = tk.Scale(
            ch_frame, from_=0, to=100, orient="horizontal",
            bg="#111827", fg="#e5e7eb", troughcolor="#263449",
            activebackground="#62e6bd", highlightthickness=0, bd=0,
            command=lambda v: channel.set_pan(float(v) / 100)
        )
        pan_scale.set(50)
        pan_scale.pack(fill="x")

        # Mute button
        mute_var = tk.BooleanVar()
        ttk.Checkbutton(
            ch_frame, text="Mute",
            variable=mute_var,
            command=lambda: channel.set_muted(mute_var.get())
        ).pack(anchor="w", pady=(4, 0))

    def _create_synth_pads(self, parent):
        """Crée les pads du synthétiseur (notes)"""
        # Note frequencies for C4 scale
        notes = {
            "C": 261.63, "D": 293.66, "E": 329.63, "F": 349.23,
            "G": 391.99, "A": 440.00, "B": 493.88
        }

        pads_grid = ttk.Frame(parent, style="Card.TFrame")
        pads_grid.pack(fill="x")

        for i, (note, freq) in enumerate(notes.items()):
            btn = tk.Button(
                pads_grid, text=note, bg="#22c55e", fg="#04110a",
                font=("Arial", 12, "bold"), width=4, height=2,
                activebackground="#4ade80",
                command=lambda f=freq: self._trigger_synth_pad(f),
                padx=2, pady=2
            )
            btn.grid(row=0, column=i, padx=2, pady=2)

    def _trigger_synth_pad(self, frequency):
        """Déclenche une note du synthétiseur"""
        self.synth.note_on(frequency, velocity=0.8)
        # Auto-release après 200ms
        self.root.after(200, self.synth.note_off)

    def _build_layout(self):
        root_frame = ttk.Frame(self.root, style="App.TFrame", padding=12)
        root_frame.pack(fill="both", expand=True)

        header = ttk.Frame(root_frame, style="App.TFrame")
        header.pack(fill="x", pady=(2, 10))
        title_block = ttk.Frame(header, style="App.TFrame")
        title_block.pack(side="left", anchor="w")
        tk.Label(
            title_block,
            text="LOVEMUSIC",
            font=("Segoe UI Semibold", 19),
            bg="#0b1220",
            fg="#f4f7fb",
        ).pack(anchor="w")
        tk.Label(
            title_block,
            text="AUDIO WORKSPACE  /  DJ STUDIO",
            font=("Segoe UI", 8),
            bg="#0b1220",
            fg="#8292a8",
        ).pack(anchor="w", pady=(1, 0))
        self.header_status = tk.Label(
            header,
            text="●  STUDIO PRÊT",
            font=("Segoe UI Semibold", 8),
            bg="#0b1220",
            fg="#62e6bd",
        )
        self.header_status.pack(side="right", anchor="center", padx=8)

        body = ttk.Panedwindow(root_frame, orient="horizontal")
        body.pack(fill="both", expand=True)

        sidebar = ttk.Frame(body, style="Surface.TFrame", padding=10)
        studio = ttk.Frame(body, style="Surface.TFrame", padding=10)
        mixer_panel = ttk.Frame(body, style="Surface.TFrame", padding=10)
        body.add(sidebar, weight=2)
        body.add(studio, weight=7)
        body.add(mixer_panel, weight=3)

        self._build_sidebar(sidebar)
        self._build_studio(studio)
        self._build_mixer_panel(mixer_panel)

        status = tk.Label(
            self.root,
            textvariable=self.status_var,
            anchor="w",
            bg="#111a28",
            fg="#aab8ca",
            padx=14,
            pady=7,
            font=("Segoe UI", 8),
        )
        status.pack(fill="x")

    def _build_sidebar(self, parent):
        tabs = ttk.Notebook(parent, style="Studio.TNotebook")
        tabs.pack(fill="both", expand=True)
        source_tab = ttk.Frame(tabs, style="Surface.TFrame", padding=10)
        sounds_tab = ttk.Frame(tabs, style="Surface.TFrame", padding=10)
        project_tab = ttk.Frame(tabs, style="Surface.TFrame", padding=10)
        history_tab = ttk.Frame(tabs, style="Surface.TFrame", padding=10)
        tabs.add(source_tab, text="Source")
        tabs.add(sounds_tab, text="Sons")
        tabs.add(project_tab, text="Projet")
        tabs.add(history_tab, text="Historique")

        download_frame = ttk.LabelFrame(source_tab, text="Importer depuis YouTube", style="Panel.TLabelframe", padding=10)
        download_frame.pack(fill="x", anchor="n")
        ttk.Label(download_frame, text="URL", style="Card.TLabel").pack(anchor="w")
        ttk.Entry(download_frame, textvariable=self.url_var).pack(fill="x", pady=(5, 9))
        ttk.Button(download_frame, text="Analyser le lien", style="Ghost.TButton", command=self.analyze_url).pack(fill="x", pady=(0, 6))
        ttk.Combobox(
            download_frame,
            textvariable=self.selected_format_var,
            values=self.format_options,
            state="readonly",
        ).pack(fill="x", pady=(0, 7))
        ttk.Button(download_frame, text="Télécharger", style="Accent.TButton", command=self.download_from_url).pack(fill="x")
        ttk.Label(download_frame, textvariable=self.media_info_var, style="Card.TLabel", wraplength=240, justify="left").pack(anchor="w", pady=(10, 0))
        ttk.Label(
            source_tab,
            text="Les téléchargements apparaissent dans le dossier downloads.",
            style="Card.TLabel",
            wraplength=240,
        ).pack(anchor="w", pady=(12, 0))

        sounds_frame = ttk.LabelFrame(sounds_tab, text="Bibliothèque intégrée", style="Panel.TLabelframe", padding=10)
        sounds_frame.pack(fill="both", expand=True)
        self.base_sound_listbox = tk.Listbox(
            sounds_frame,
            height=12,
            bg="#0f172a",
            fg="#e5e7eb",
            selectbackground="#287d6a",
            highlightthickness=0,
            activestyle="none",
            relief="flat",
            borderwidth=0,
            font=("Segoe UI", 9),
        )
        for sound_path in self.base_sounds:
            self.base_sound_listbox.insert(tk.END, sound_path.stem.replace("_", " "))
        self.base_sound_listbox.pack(fill="both", expand=True)
        self.base_sound_listbox.bind("<Double-Button-1>", lambda _event: self.load_base_sound())
        ttk.Button(
            sounds_frame,
            text="Ouvrir dans le lecteur",
            style="Accent.TButton",
            command=self.load_base_sound,
        ).pack(fill="x", pady=(8, 0))

        project_frame = ttk.LabelFrame(project_tab, text="Actions du projet", style="Panel.TLabelframe", padding=10)
        project_frame.pack(fill="x", anchor="n")
        ttk.Button(project_frame, text="Ouvrir un fichier audio", style="Accent.TButton", command=self.open_audio_file).pack(fill="x", pady=(0, 6))
        ttk.Button(project_frame, text="Fusionner des fichiers", style="Ghost.TButton", command=self.merge_audio_files_gui).pack(fill="x", pady=(0, 6))
        ttk.Button(project_frame, text="Recharger le fichier", style="Ghost.TButton", command=self.reload_current_audio).pack(fill="x", pady=(0, 6))
        ttk.Button(project_frame, text="Réinitialiser la vue", style="Ghost.TButton", command=self.reset_zoom).pack(fill="x")
        ttk.Label(
            project_tab,
            text="Les outils de traitement sont regroupés sous la forme d'onde.",
            style="Card.TLabel",
            wraplength=240,
        ).pack(anchor="w", pady=(12, 0))

        history_frame = ttk.LabelFrame(history_tab, text="Actions récentes", style="Panel.TLabelframe", padding=10)
        history_frame.pack(fill="both", expand=True)
        self.history_listbox = tk.Listbox(
            history_frame,
            height=14,
            bg="#0f172a",
            fg="#e5e7eb",
            selectbackground="#287d6a",
            highlightthickness=0,
            activestyle="none",
            relief="flat",
            borderwidth=0,
            font=("Segoe UI", 8),
        )
        self.history_listbox.pack(fill="both", expand=True)
        ttk.Button(history_frame, text="Effacer l'historique", style="Ghost.TButton", command=self.clear_history).pack(fill="x", pady=(8, 0))

    def _build_studio(self, parent):
        top_info = ttk.Frame(parent, style="Card.TFrame", padding=12)
        top_info.pack(fill="x", pady=(0, 10))

        ttk.Label(top_info, text="PISTE ACTIVE", style="CardEyebrow.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(
            top_info,
            textvariable=self.file_var,
            style="Card.TLabel",
            font=("Segoe UI Semibold", 12),
        ).grid(row=1, column=0, sticky="w", pady=(3, 10))
        ttk.Label(top_info, textvariable=self.selection_var, style="Card.TLabel").grid(row=2, column=0, sticky="w")
        ttk.Label(top_info, textvariable=self.playback_var, style="Card.TLabel").grid(row=3, column=0, sticky="w", pady=(3, 0))

        transport = ttk.Frame(top_info, style="Card.TFrame")
        transport.grid(row=0, column=1, rowspan=4, sticky="e", padx=(12, 0))
        ttk.Button(transport, text="▶  Lire la sélection", style="Accent.TButton", command=self.play_selection).grid(row=0, column=0, padx=(0, 6), sticky="ew")
        ttk.Button(transport, text="■  Stop", style="Ghost.TButton", command=lambda: self.stop_playback("Lecture stoppée")).grid(row=0, column=1, sticky="ew")
        ttk.Checkbutton(transport, text="Boucle", variable=self.loop_var).grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.speed_button = ttk.Button(
            transport,
            text=f"Vitesse {self.playback_speed:.1f}×",
            style="Ghost.TButton",
            command=self.change_playback_speed_gui,
        )
        self.speed_button.grid(row=1, column=1, sticky="ew", pady=(6, 0))
        for index in range(2):
            transport.columnconfigure(index, weight=1)
        top_info.columnconfigure(0, weight=1)

        edit_bar = ttk.Frame(parent, style="Surface.TFrame")
        edit_bar.pack(fill="x", pady=(0, 8))
        ttk.Label(edit_bar, text="TRAITEMENT", style="Eyebrow.TLabel").pack(side="left", padx=(2, 8))
        for text, command in (
            ("Découper", self.trim_current_audio),
            ("Convertir MP3", self.convert_current_audio),
            ("Volume", self.change_volume_gui),
            ("Vitesse fichier", self.change_speed_gui),
            ("Normaliser", self.normalize_current_audio),
        ):
            ttk.Button(edit_bar, text=text, style="Ghost.TButton", command=command).pack(side="left", padx=3)

        waveform_card = ttk.Frame(parent, style="Card.TFrame", padding=10)
        waveform_card.pack(fill="both", expand=True)

        toolbar = ttk.Frame(waveform_card, style="Card.TFrame")
        toolbar.pack(fill="x", pady=(0, 6))
        ttk.Label(toolbar, text="VUE DE LA FORME D'ONDE", style="Eyebrow.TLabel").pack(side="left", padx=(2, 10))
        ttk.Button(toolbar, text="←", style="Ghost.TButton", command=lambda: self.pan_view(-1)).pack(side="right", padx=(4, 0))
        ttk.Button(toolbar, text="→", style="Ghost.TButton", command=lambda: self.pan_view(1)).pack(side="right")
        ttk.Scale(
            toolbar,
            from_=1,
            to=30,
            orient=tk.HORIZONTAL,
            variable=self.zoom_var,
            command=self.on_zoom_change,
        ).pack(side="right", fill="x", expand=True, padx=8)
        ttk.Label(toolbar, text="Zoom", style="Card.TLabel").pack(side="right")

        self.canvas_frame = ttk.Frame(waveform_card, style="Card.TFrame")
        self.canvas_frame.pack(fill="both", expand=True)

    def _create_waveform_canvas(self):
        self.figure = Figure(figsize=(8, 4.5), dpi=100, facecolor="#151f2e")
        self.ax = self.figure.add_subplot(111)
        self.canvas = FigureCanvasTkAgg(self.figure, master=self.canvas_frame)
        self.canvas_widget = self.canvas.get_tk_widget()
        self.canvas_widget.configure(background="#151f2e", highlightthickness=0)
        self.canvas_widget.pack(fill="both", expand=True)

        self.canvas.mpl_connect("button_press_event", self.on_plot_press)
        self.canvas.mpl_connect("button_release_event", self.on_plot_release)
        self.canvas.mpl_connect("motion_notify_event", self.on_plot_motion)
        self.canvas.mpl_connect("scroll_event", self.on_scroll_zoom)
        self.canvas.mpl_connect("draw_event", self._cache_waveform_background)

        self.span_selector = SpanSelector(
            self.ax,
            self.on_span_select,
            "horizontal",
            useblit=True,
            props={"alpha": 0.18, "facecolor": "#22c55e"},
            interactive=True,
            drag_from_anywhere=True,
            button=1,
        )
        self.redraw_waveform(empty=True)

    def _cache_waveform_background(self, event):
        if self.playhead_line is None:
            return
        self._playhead_background = event.canvas.copy_from_bbox(self.ax.bbox)
        self.ax.draw_artist(self.playhead_line)
        event.canvas.blit(self.ax.bbox)

    def _draw_playhead(self):
        if self.playhead_line is None:
            return
        if getattr(self, "_playhead_background", None) is None:
            self.canvas.draw_idle()
            return
        self.canvas.restore_region(self._playhead_background)
        self.ax.draw_artist(self.playhead_line)
        self.canvas.blit(self.ax.bbox)

    def run(self):
        self.root.mainloop()

    def _format_time(self, seconds):
        minutes, secs = divmod(max(0.0, float(seconds)), 60)
        return f"{int(minutes):02d}:{secs:06.3f}"

    def set_status(self, text):
        self.status_var.set(text)
        if hasattr(self, "header_status"):
            self.header_status.configure(text=f"●  {text.upper()[:22]}")
            lowered = text.lower()
            if "échec" in lowered or "erreur" in lowered:
                self.header_status.configure(fg="#ef7188")
            elif "en cours" in lowered or "lecture" in lowered:
                self.header_status.configure(fg="#f3bd72")
            else:
                self.header_status.configure(fg="#62e6bd")

    def log_history(self, message):
        timestamp = time.strftime("%H:%M:%S")
        entry = f"[{timestamp}] {message}"
        self.history_items.appendleft(entry)
        if self.history_listbox is not None:
            self.history_listbox.delete(0, tk.END)
            for item in self.history_items:
                self.history_listbox.insert(tk.END, item)

    def clear_history(self):
        self.history_items.clear()
        if self.history_listbox is not None:
            self.history_listbox.delete(0, tk.END)
        self.set_status("Historique vidé")

    def _selected_format_key(self):
        return self.selected_format_var.get().split(" - ", 1)[0]

    def _build_track(self, audio_path):
        samples, sample_rate = librosa.load(str(audio_path), sr=None, mono=True, dtype=np.float32)
        duration = librosa.get_duration(y=samples, sr=sample_rate)
        if len(samples) == 0:
            raise RuntimeError("Le fichier audio est vide.")

        waveform_times, waveform_values = _build_waveform_envelope(samples, sample_rate)

        return AudioTrack(
            path=Path(audio_path),
            samples=samples,
            sample_rate=sample_rate,
            duration=duration,
            waveform_times=waveform_times,
            waveform_values=waveform_values,
            amplitude_min=float(np.min(waveform_values)),
            amplitude_max=float(np.max(waveform_values)),
            tempo=0.0,
            beat_times=np.empty(0, dtype=np.float32),
        )

    def _start_beat_analysis(self, track):
        self._beat_analysis_jobs += 1
        threading.Thread(
            target=self._analyze_track_beats,
            args=(track,),
            name="LoveMusic BPM analysis",
            daemon=True,
        ).start()
        if self._beat_analysis_after_id is None:
            self._beat_analysis_after_id = self.root.after(100, self._poll_beat_analysis)

    def _analyze_track_beats(self, track):
        try:
            analysis_rate = min(track.sample_rate, 22050)
            sample_limit = min(len(track.samples), track.sample_rate * 60)
            samples = track.samples[:sample_limit]
            if analysis_rate != track.sample_rate:
                samples = librosa.resample(
                    samples,
                    orig_sr=track.sample_rate,
                    target_sr=analysis_rate,
                )
            tempo, beat_frames = librosa.beat.beat_track(y=samples, sr=analysis_rate)
            if isinstance(tempo, np.ndarray):
                tempo = float(tempo[0]) if tempo.size else 0.0
            else:
                tempo = float(tempo or 0.0)
            beat_times = librosa.frames_to_time(beat_frames, sr=analysis_rate)
            self._beat_analysis_results.put((track, tempo, beat_times, None))
        except Exception as exc:
            self._beat_analysis_results.put((track, None, None, str(exc)))

    def _poll_beat_analysis(self):
        self._beat_analysis_after_id = None
        while True:
            try:
                track, tempo, beat_times, error = self._beat_analysis_results.get_nowait()
            except Empty:
                break

            self._beat_analysis_jobs -= 1
            if self.current_track is not track:
                continue
            if error is not None:
                self.set_status("Analyse BPM impossible")
                self.log_history(f"Analyse BPM impossible: {error}")
                continue

            track.tempo = tempo
            track.beat_times = beat_times
            self.redraw_waveform()
            self.set_status(f"BPM détecté: {tempo:.1f}")

        if self._beat_analysis_jobs and not self._closing:
            self._beat_analysis_after_id = self.root.after(100, self._poll_beat_analysis)

    def open_audio_file(self):
        file_path = filedialog.askopenfilename(
            title="Choisis un fichier audio",
            initialdir=str(DOWNLOAD_DIR.resolve()),
            filetypes=AUDIO_FILE_TYPES,
        )
        if file_path:
            self.load_audio(Path(file_path))

    def load_base_sound(self):
        if self.base_sound_listbox is None:
            return

        selection = self.base_sound_listbox.curselection()
        if not selection:
            messagebox.showwarning("Son de base", "Sélectionne un son dans la liste.")
            return

        index = selection[0]
        if 0 <= index < len(self.base_sounds):
            self.load_audio(self.base_sounds[index])

    def load_audio(self, audio_path):
        try:
            self.stop_playback("Chargement d'un nouvel audio")
            self.set_status("Chargement audio en cours...")
            self.current_track = self._build_track(audio_path)
            self.selection_start = 0.0
            self.selection_end = self.current_track.duration
            self.view_center = self.current_track.duration / 2 if self.current_track.duration else 0.0
            self.file_var.set(f"Fichier: {self.current_track.path.name}")
            self.update_selection_label()
            self.redraw_waveform()
            self.set_status(f"Audio chargé: {self.current_track.path.name}")
            self.log_history(f"Audio chargé: {self.current_track.path.name}")
            self._start_beat_analysis(self.current_track)
        except Exception as exc:
            messagebox.showerror("Erreur audio", f"Impossible de charger le fichier:\n{exc}")
            self.set_status("Erreur de chargement audio")

    def redraw_waveform(self, empty=False):
        self._playhead_background = None
        self.ax.clear()
        self.figure.patch.set_facecolor("#151f2e")
        self.ax.set_facecolor("#111a28")
        self.ax.tick_params(colors="#8292a8", labelsize=8)
        self.ax.grid(True, color="#263449", alpha=0.6, linewidth=0.65)
        self.ax.set_axisbelow(True)
        for side in ("top", "right"):
            self.ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            self.ax.spines[side].set_color("#2b394c")

        if empty or self.current_track is None or self.current_track.duration <= 0:
            self.ax.text(
                0.5,
                0.5,
                "Ouvre un fichier audio pour commencer",
                transform=self.ax.transAxes,
                ha="center",
                va="center",
                color="#8292a8",
                fontsize=11,
            )
            self.ax.set_xticks([])
            self.ax.set_yticks([])
            self.ax.spines["left"].set_visible(False)
            self.ax.spines["bottom"].set_visible(False)
            self.canvas.draw_idle()
            return

        track = self.current_track
        self.ax.fill_between(
            track.waveform_times,
            track.waveform_values,
            0,
            color="#4fd8b4",
            alpha=0.38,
            linewidth=0,
        )
        self.ax.plot(track.waveform_times, track.waveform_values, color="#8cf0d2", linewidth=0.55, alpha=0.9)
        self.ax.axhline(0, color="#53657a", linewidth=0.6, alpha=0.65)
        if track.tempo > 0 and len(track.beat_times) > 0:
            for beat_time in track.beat_times[:: max(1, len(track.beat_times) // 120)]:
                self.ax.axvline(beat_time, color="#8b7bff", linewidth=0.6, alpha=0.15)
            self.ax.text(
                0.99,
                0.96,
                f"BPM estimé: {track.tempo:.1f}",
                transform=self.ax.transAxes,
                ha="right",
                va="top",
                color="#c7c0ff",
                fontsize=9,
                bbox={"facecolor": "#151f2e", "edgecolor": "#6256ba", "alpha": 0.8, "pad": 4},
            )
        self.selection_patch = self.ax.axvspan(self.selection_start, self.selection_end, color="#62e6bd", alpha=0.12)
        self.line_start = self.ax.axvline(self.selection_start, color="#ff738b", linewidth=1.4)
        self.line_end = self.ax.axvline(self.selection_end, color="#ffbf69", linewidth=1.4)
        self.playhead_line = self.ax.axvline(
            self.selection_start,
            color="#f6f7fb",
            linewidth=1.1,
            alpha=0.95,
            animated=True,
        )
        self.ax.set_xlabel("TEMPS  /  SECONDES", color="#8292a8", fontsize=8, labelpad=8)
        amplitude_range = track.amplitude_max - track.amplitude_min
        vertical_padding = max(0.05, amplitude_range * 0.12)
        self.ax.set_ylim(track.amplitude_min - vertical_padding, track.amplitude_max + vertical_padding)
        self.update_view(redraw=False)
        self.canvas.draw_idle()

    def _update_selection_artists(self):
        if self.selection_patch is not None:
            self.selection_patch.set_xy([
                [self.selection_start, 0],
                [self.selection_start, 1],
                [self.selection_end, 1],
                [self.selection_end, 0],
                [self.selection_start, 0],
            ])
        if self.line_start is not None:
            self.line_start.set_xdata([self.selection_start, self.selection_start])
        if self.line_end is not None:
            self.line_end.set_xdata([self.selection_end, self.selection_end])
        if self.playhead_line is not None and self.playback_started_at is None:
            self.playhead_line.set_xdata([self.selection_start, self.selection_start])
        self.canvas.draw_idle()

    def update_selection_label(self):
        self.selection_var.set(
            f"Sélection: {self._format_time(self.selection_start)} -> {self._format_time(self.selection_end)}"
        )

    def update_view(self, center=None, redraw=True):
        if self.current_track is None or self.current_track.duration <= 0:
            return

        zoom_factor = max(1.0, float(self.zoom_var.get()))
        window = max(0.25, self.current_track.duration / zoom_factor)

        if center is None:
            center = self.view_center or ((self.selection_start + self.selection_end) / 2)

        left = max(0.0, center - (window / 2))
        right = min(self.current_track.duration, left + window)
        left = max(0.0, right - window)
        self.view_center = (left + right) / 2
        self.ax.set_xlim(left, right)

        if redraw:
            self.canvas.draw_idle()

    def on_zoom_change(self, _value=None):
        self.update_view()

    def pan_view(self, direction):
        if self.current_track is None:
            return

        zoom_factor = max(1.0, float(self.zoom_var.get()))
        window = max(0.25, self.current_track.duration / zoom_factor)
        step = max(window * 0.25, 1.0)
        self.view_center = min(self.current_track.duration, max(0.0, self.view_center + (direction * step)))
        self.update_view(center=self.view_center)

    def on_scroll_zoom(self, event):
        if self.current_track is None:
            return

        if event.key == "shift":
            self.pan_view(-1 if event.button == "up" else 1)
            return

        current_zoom = float(self.zoom_var.get())
        next_zoom = current_zoom + 1 if event.button == "up" else current_zoom - 1
        next_zoom = min(30.0, max(1.0, next_zoom))
        self.zoom_var.set(next_zoom)
        focus_x = event.xdata if event.xdata is not None else self.view_center
        self.update_view(center=focus_x)

    def reset_zoom(self):
        self.zoom_var.set(1.0)
        if self.current_track is not None:
            self.view_center = (self.selection_start + self.selection_end) / 2
            self.update_view()

    def on_span_select(self, xmin, xmax):
        if self.current_track is None:
            return

        start = max(0.0, min(xmin, xmax))
        end = min(self.current_track.duration, max(xmin, xmax))
        if end - start < 0.05:
            return

        self.selection_start = start
        self.selection_end = end
        self.view_center = (start + end) / 2
        self.update_selection_label()
        self._update_selection_artists()
        self.playback_var.set(f"Curseur: {self._format_time(self.selection_start)}")
        self.log_history(f"Sélection ajustée: {self._format_time(start)} -> {self._format_time(end)}")

    def on_plot_press(self, event):
        if self.current_track is None or event.inaxes != self.ax or event.xdata is None:
            return

        if getattr(event, "dblclick", False) and event.button == 1:
            self.play_from_position(event.xdata)
            return

        threshold = max(0.03, (self.ax.get_xlim()[1] - self.ax.get_xlim()[0]) * 0.015)
        if abs(event.xdata - self.selection_start) <= threshold:
            self.dragging_marker = "start"
            self.span_selector.set_active(False)
        elif abs(event.xdata - self.selection_end) <= threshold:
            self.dragging_marker = "end"
            self.span_selector.set_active(False)
        elif event.button == 3:
            self.playback_var.set(f"Curseur: {self._format_time(event.xdata)}")
            if self.playhead_line is not None:
                self.playhead_line.set_xdata([event.xdata, event.xdata])
                self.canvas.draw_idle()

    def on_plot_motion(self, event):
        if self.current_track is None or self.dragging_marker is None or event.inaxes != self.ax or event.xdata is None:
            return

        if self.dragging_marker == "start":
            self.selection_start = max(0.0, min(event.xdata, self.selection_end - 0.05))
        else:
            self.selection_end = min(self.current_track.duration, max(event.xdata, self.selection_start + 0.05))

        self.view_center = (self.selection_start + self.selection_end) / 2
        self.update_selection_label()
        self._update_selection_artists()

    def on_plot_release(self, _event):
        self.dragging_marker = None
        self.span_selector.set_active(True)

    def analyze_url(self):
        url = self.url_var.get().strip()
        if not url:
            messagebox.showwarning("URL manquante", "Entre une URL YouTube avant d'analyser.")
            return

        try:
            self.set_status("Analyse YouTube...")
            info = get_media_info(url)
            title = info.get("title") or "Inconnu"
            uploader = info.get("uploader") or "Inconnu"
            duration = info.get("duration") or 0
            self.media_info_var.set(f"{title} | {uploader} | {duration} s")
            self.set_status("Analyse terminée")
        except Exception as exc:
            messagebox.showerror("Erreur d'analyse", str(exc))
            self.set_status("Echec de l'analyse")

    def download_from_url(self):
        url = self.url_var.get().strip()
        if not url:
            messagebox.showwarning("URL manquante", "Entre une URL YouTube avant de télécharger.")
            return

        try:
            self.set_status("Téléchargement en cours...")
            output_path = download_media(url, self._selected_format_key())
            self.set_status("Téléchargement terminé")
            if output_path is not None and output_path.suffix.lower() in {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma"}:
                self.load_audio(output_path)
            messagebox.showinfo("Téléchargement", f"Téléchargement terminé dans:\n{DOWNLOAD_DIR.resolve()}")
        except Exception as exc:
            messagebox.showerror("Téléchargement", str(exc))
            self.set_status("Echec du téléchargement")

    def _require_audio(self):
        if self.current_track is None:
            messagebox.showwarning("Audio requis", "Ouvre d'abord un fichier audio.")
            return False

        if self.ffmpeg_command is None:
            try:
                self.ffmpeg_command = ensure_ffmpeg_available()
            except Exception as exc:
                messagebox.showerror("FFmpeg", str(exc))
                return False

        return True

    def play_selection(self):
        if self.current_track is None:
            messagebox.showwarning("Audio requis", "Charge un fichier audio pour lancer la lecture.")
            return

        self.play_from_position(self.selection_start, self.selection_end)

    def play_from_position(self, start_position, end_position=None):
        if self.current_track is None:
            return

        self.stop_playback("Lecture repositionnée")
        end_position = end_position if end_position is not None else self.selection_end
        start_position = max(0.0, min(float(start_position), self.current_track.duration))
        end_position = min(self.current_track.duration, max(float(end_position), start_position + 0.05))

        try:
            self.playback_engine.play(
                self.current_track,
                int(start_position * self.current_track.sample_rate),
                int(end_position * self.current_track.sample_rate),
                self.loop_var.get(),
                finished_callback=None if self.loop_var.get() else lambda: self.root.after(0, lambda: self.stop_playback("Lecture terminée")),
                speed=self.playback_speed,
            )
        except Exception as exc:
            messagebox.showerror("Lecture", str(exc))
            return

        self.playback_started_at = time.time()
        self.playback_start = start_position
        self.playback_end = end_position
        self.playback_var.set(f"Curseur: {self._format_time(start_position)}")
        self.set_status("Lecture en cours...")
        self._update_playhead()

    def _update_playhead(self):
        if self.playback_started_at is None:
            return

        current_position = self.playback_engine.position / self.current_track.sample_rate if self.current_track is not None else self.playback_start
        if current_position <= 0:
            elapsed = time.time() - self.playback_started_at
            current_position = min(self.playback_start + elapsed, self.playback_end)

        current_position = min(current_position, self.playback_end)
        self.playback_var.set(f"Curseur: {self._format_time(current_position)}")

        if self.playhead_line is not None:
            self.playhead_line.set_xdata([current_position, current_position])
            self._draw_playhead()

        if not self.loop_var.get() and current_position >= self.playback_end:
            self.stop_playback("Lecture terminée")
            return

        self.playback_after_id = self.root.after(33, self._update_playhead)

    def stop_playback(self, final_status="Lecture stoppée"):
        self.playback_engine.stop()
        if self.playback_after_id is not None:
            self.root.after_cancel(self.playback_after_id)
            self.playback_after_id = None
        self.playback_started_at = None
        self.set_status(final_status)
        if self.playhead_line is not None:
            self.playhead_line.set_xdata([self.selection_start, self.selection_start])
            self._draw_playhead()
        self.playback_var.set(f"Curseur: {self._format_time(self.selection_start)}")

    def reload_current_audio(self):
        if self.current_track is None:
            messagebox.showwarning("Rechargement", "Aucun fichier en cours.")
            return
        self.load_audio(self.current_track.path)

    # --- ENREGISTREMENT ---
    def start_recording(self):
        """Démarre l'enregistrement du mixer"""
        if self.recording:
            messagebox.showwarning("Enregistrement", "Un enregistrement est déjà en cours.")
            return

        try:
            self.recorder.start_recording()
            self.recording = True
            self.record_btn.config(state="disabled")
            self.stop_record_btn.config(state="normal")
            self.save_record_btn.config(state="disabled")
            self.set_status("Enregistrement en cours...")
            self.log_history("🎤 Enregistrement démarré")
            self._update_recording_time()
        except Exception as exc:
            messagebox.showerror("Enregistrement", f"Erreur: {exc}")

    def stop_recording(self):
        """Arrête l'enregistrement"""
        if not self.recording:
            return

        try:
            self.recorder.stop_recording()
            self.recording = False
            self.record_btn.config(state="normal")
            self.stop_record_btn.config(state="disabled")
            self.save_record_btn.config(state="normal")

            duration = self.recorder.get_recording_duration()
            self.recording_var.set(f"Enregistrement: arrêté ({self._format_time(duration)})")
            self.set_status("Enregistrement arrêté - Cliquez 'Save' pour exporter")
            self.log_history(f"⏹ Enregistrement arrêté ({self._format_time(duration)})")
        except Exception as exc:
            messagebox.showerror("Enregistrement", f"Erreur: {exc}")

    def save_recording(self):
        """Sauvegarde l'enregistrement"""
        if self.recording:
            messagebox.showwarning("Enregistrement", "Arrêtez d'abord l'enregistrement.")
            return

        if not self.recorder.frames:
            messagebox.showwarning("Enregistrement", "Rien à enregistrer.")
            return

        try:
            output_path = self.recorder.save_recording()
            self.load_audio(output_path)
            self.recorder.clear_recording()
            self.record_btn.config(state="normal")
            self.save_record_btn.config(state="disabled")
            self.recording_var.set("Enregistrement: arrêté")
            self.set_status(f"Enregistrement sauvegardé: {output_path.name}")
            self.log_history(f"💾 Enregistrement sauvegardé: {output_path.name}")
            messagebox.showinfo("Enregistrement", f"Fichier créé:\n{output_path.resolve()}")
        except Exception as exc:
            messagebox.showerror("Enregistrement", f"Erreur de sauvegarde: {exc}")

    def _update_recording_time(self):
        """Met à jour le temps d'enregistrement affiché"""
        if self.recording:
            duration = self.recorder.get_recording_duration()
            self.recording_var.set(f"Enregistrement: en cours ({self._format_time(duration)})")
            self.root.after(100, self._update_recording_time)

    # --- ADAPTATEUR DE VITESSE DE LECTURE ---
    def change_playback_speed_gui(self):
        """Change la vitesse de lecture"""
        speed_value = simpledialog.askfloat(
            "Vitesse de lecture",
            "Facteur de vitesse (0.25 - 4.0):\n0.5 = moitié-vitesse\n1.0 = normal\n2.0 = double vitesse",
            initialvalue=self.playback_speed,
            minvalue=0.25,
            maxvalue=4.0,
            parent=self.root
        )

        if speed_value is None:
            return

        self.playback_speed = speed_value
        self.playback_engine.set_speed(speed_value)
        self.speed_button.configure(text=f"Vitesse {speed_value:.1f}×")
        self.set_status(f"Vitesse de lecture: {speed_value:.1f}x")
        self.log_history(f"Vitesse de lecture changée à {speed_value:.1f}x")

    # --- CONFIRMATIONS AVANT ACTIONS IMPORTANTES ---
    def _confirm_action(self, title, message):
        """Demande une confirmation avant une action"""
        return messagebox.askyesno(title, message)

    def trim_current_audio(self):
        if not self._require_audio():
            return

        if not self._confirm_action("Découpe", "Êtes-vous sûr de vouloir découper? (Créera un nouveau fichier)"):
            return

        try:
            output_path = trim_audio_segment(
                self.current_track.path,
                self.ffmpeg_command,
                self.selection_start,
                self.selection_end,
            )
            self.load_audio(output_path)
            self.set_status(f"Découpe créée: {output_path.name}")
            self.log_history(f"Découpe exportée: {output_path.name}")
            messagebox.showinfo("Découpe", f"Fichier créé:\n{output_path.resolve()}")
        except Exception as exc:
            messagebox.showerror("Découpe", str(exc))

    def convert_current_audio(self):
        if not self._require_audio():
            return

        if not self._confirm_action("Conversion MP3", "Convertir ce fichier en MP3?"):
            return

        bitrate = simpledialog.askstring("Conversion MP3", "Bitrate MP3", initialvalue="192k", parent=self.root)
        if not bitrate:
            return

        try:
            output_path = convert_audio_file_to_mp3(self.current_track.path, self.ffmpeg_command, bitrate)
            self.load_audio(output_path)
            self.set_status(f"Conversion MP3 terminée: {output_path.name}")
            self.log_history(f"Conversion MP3: {output_path.name}")
            messagebox.showinfo("Conversion", f"Fichier créé:\n{output_path.resolve()}")
        except Exception as exc:
            messagebox.showerror("Conversion", str(exc))

    def change_volume_gui(self):
        if not self._require_audio():
            return

        multiplier = simpledialog.askfloat("Volume", "Multiplicateur (1.0 = identique)", initialvalue=1.0, parent=self.root)
        if multiplier is None:
            return

        if not self._confirm_action("Modifier volume", f"Changer le volume par un facteur de {multiplier}?"):
            return

        try:
            output_path = apply_audio_volume(self.current_track.path, self.ffmpeg_command, multiplier)
            self.load_audio(output_path)
            self.set_status(f"Volume modifié: {output_path.name}")
            self.log_history(f"Volume modifié: {output_path.name}")
            messagebox.showinfo("Volume", f"Fichier créé:\n{output_path.resolve()}")
        except Exception as exc:
            messagebox.showerror("Volume", str(exc))

    def change_speed_gui(self):
        if not self._require_audio():
            return

        speed = simpledialog.askfloat("Vitesse du fichier", "Facteur de vitesse", initialvalue=1.0, parent=self.root)
        if speed is None:
            return
        if speed <= 0:
            messagebox.showwarning("Vitesse invalide", "La vitesse doit être strictement positive.")
            return

        if not self._confirm_action("Modifier vitesse", f"Changer la vitesse par un facteur de {speed}?"):
            return

        try:
            output_path = apply_audio_speed(self.current_track.path, self.ffmpeg_command, speed)
            self.load_audio(output_path)
            self.set_status(f"Vitesse modifiée: {output_path.name}")
            self.log_history(f"Vitesse modifiée: {output_path.name}")
            messagebox.showinfo("Vitesse", f"Fichier créé:\n{output_path.resolve()}")
        except Exception as exc:
            messagebox.showerror("Vitesse", str(exc))

    def normalize_current_audio(self):
        if not self._require_audio():
            return

        if not self._confirm_action("Normaliser", "Normaliser les niveaux audio?"):
            return

        try:
            output_path = normalize_audio_file(self.current_track.path, self.ffmpeg_command)
            self.load_audio(output_path)
            self.set_status(f"Normalisation terminée: {output_path.name}")
            self.log_history(f"Normalisation: {output_path.name}")
            messagebox.showinfo("Normalisation", f"Fichier créé:\n{output_path.resolve()}")
        except Exception as exc:
            messagebox.showerror("Normalisation", str(exc))

    def merge_audio_files_gui(self):
        if not self._confirm_action("Fusion", "Fusionner plusieurs fichiers audio?"):
            return

        try:
            self.ffmpeg_command = self.ffmpeg_command or ensure_ffmpeg_available()
        except Exception as exc:
            messagebox.showerror("FFmpeg", str(exc))
            return

        selected_paths = filedialog.askopenfilenames(
            title="Choisis plusieurs fichiers audio",
            initialdir=str(DOWNLOAD_DIR.resolve()),
            filetypes=AUDIO_FILE_TYPES,
        )
        if len(selected_paths) < 2:
            messagebox.showwarning("Fusion", "Sélectionne au moins deux fichiers audio.")
            return

        try:
            output_path = merge_audio_paths(selected_paths, self.ffmpeg_command)
            self.load_audio(output_path)
            self.set_status(f"Fusion terminée: {output_path.name}")
            self.log_history(f"Fusion audio: {output_path.name}")
            messagebox.showinfo("Fusion", f"Fichier créé:\n{output_path.resolve()}")
        except Exception as exc:
            messagebox.showerror("Fusion", str(exc))

    def _on_close(self):
        """Ferme l'application proprement"""
        self._closing = True
        if self._beat_analysis_after_id is not None:
            self.root.after_cancel(self._beat_analysis_after_id)
            self._beat_analysis_after_id = None

        # Arrête l'enregistrement s'il est en cours
        if self.recording:
            self.stop_recording()

        # Arrête la lecture
        self.stop_playback("Fermeture")

        # Ferme l'app
        self.root.destroy()
