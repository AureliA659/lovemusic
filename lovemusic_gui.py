import json
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from math import ceil
from pathlib import Path
from queue import Empty, Queue
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import librosa
import matplotlib
import numpy as np
import sounddevice as sd
import soundfile as sf
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from matplotlib.widgets import SpanSelector

from lovemusic_core import (
    AUDIO_FILE_TYPES,
    DOWNLOAD_DIR,
    EDITED_DIR,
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
from dj_ui import DJStudioPanel
from built_in_sounds import SAMPLE_RATE, ensure_base_sounds
from sequencer import (
    MAX_BARS,
    MAX_BPM,
    MAX_PATTERNS,
    MAX_SAMPLE_FRAMES,
    MAX_SAMPLE_SECONDS,
    MIN_BPM,
    SEQUENCER_SOUNDS,
    STEPS_PER_BAR,
    StepSequencer,
    TrackArrangement,
    detect_sequencer_keyboard_layout,
    sequencer_keys,
)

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
        self.sequencer_project = TrackArrangement()
        self.sequencer = self.sequencer_project.patterns[0]
        self.sequencer_pattern_index = 0
        self.sequencer_pad_gains = [1.0] * len(SEQUENCER_SOUNDS)
        self.sequencer_pad_pitch = [0.0] * len(SEQUENCER_SOUNDS)
        self.sequencer_pad_sample_names = [filename for _, _, filename in SEQUENCER_SOUNDS]
        self.sequencer_pad_sample_paths = {}
        self.sequencer_settings_warning = None
        self.sequencer_samples = self._load_sequencer_samples()
        self.sequencer_default_samples = dict(self.sequencer_samples)
        self.sequencer_default_sample_paths = dict(self.sequencer_pad_sample_paths)
        self._load_sequencer_settings()
        self.sequencer_bpm_var = tk.IntVar(value=120)
        self.sequencer_bar_var = tk.IntVar(value=1)
        self.sequencer_keyboard_layout = detect_sequencer_keyboard_layout()
        self.sequencer_pad_var = tk.StringVar(value=f"{SEQUENCER_SOUNDS[0][1]} [{SEQUENCER_SOUNDS[0][0]}]")
        self.sequencer_pad_gain_var = tk.DoubleVar(value=1.0)
        self.sequencer_pad_pitch_var = tk.DoubleVar(value=0.0)
        self.sequencer_step = 0
        self.sequencer_keys_held = set()
        self.sequencer_cell_buttons = []
        self.sequencer_step_headers = []
        self.sequencer_pattern_combo = None
        self.sequencer_arrangement_listbox = None
        self.sequencer_arrangement_info_var = tk.StringVar(value="")
        self.sequencer_bar_label = None
        self.sequencer_pad_sample_label = None
        self.sequencer_pad_gain_label = None
        self.sequencer_pad_pitch_label = None
        self.sequencer_pad_sample_info_var = tk.StringVar(value="")
        self.sequencer_pad_combo = None
        self.sequencer_pad_record_button = None
        self.sequencer_pad_stop_button = None
        self.sequencer_recording_pad_index = None
        self.sequencer_recording_after_id = None
        self.sequencer_keyboard_layout_after_id = None
        self.sequencer_status_var = tk.StringVar(value="Choisis les sons et place-les sur la grille.")
        self.base_sound_listbox = None

        self._configure_style()
        self._build_layout()
        self._create_waveform_canvas()
        self._sync_sequencer_keyboard_layout(force=True)
        self._monitor_sequencer_keyboard_layout()
        if self.sequencer_settings_warning:
            self.sequencer_status_var.set(self.sequencer_settings_warning)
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

    def _load_sequencer_samples(self):
        samples_by_file = {}
        sounds_by_name = {sound_path.name: sound_path for sound_path in self.base_sounds}
        for index, (_, _, filename) in enumerate(SEQUENCER_SOUNDS):
            sound_path = sounds_by_name.get(filename)
            if sound_path is None:
                raise FileNotFoundError(f"Son intégré introuvable : {filename}")
            samples, sample_rate = sf.read(sound_path, dtype="float32")
            if sample_rate != SAMPLE_RATE:
                raise ValueError(f"{filename} doit être échantillonné à {SAMPLE_RATE} Hz.")
            if samples.ndim == 2:
                samples = samples.mean(axis=1, dtype=np.float32)
            samples_by_file[filename] = np.asarray(samples, dtype=np.float32)
            self.sequencer_pad_sample_paths[index] = sound_path
        return samples_by_file

    def _load_sequencer_settings(self):
        settings_path = DOWNLOAD_DIR / "sequencer_settings.json"
        if not settings_path.exists():
            return
        try:
            with settings_path.open("r", encoding="utf-8") as settings_file:
                settings = json.load(settings_file)
        except (OSError, ValueError) as exc:
            self.sequencer_settings_warning = f"Réglages du séquenceur illisibles : {exc}"
            return

        if isinstance(settings, dict) and isinstance(settings.get("project"), dict):
            try:
                self.sequencer_project = TrackArrangement.from_dict(settings["project"])
                self.sequencer = self.sequencer_project.patterns[0]
            except (TypeError, ValueError) as exc:
                self.sequencer_settings_warning = f"Projet du séquenceur ignoré : {exc}"

        pads = settings.get("pads", {}) if isinstance(settings, dict) else {}
        if not isinstance(pads, dict):
            self.sequencer_settings_warning = "Réglages du séquenceur invalides; sons de base chargés."
            return

        for index, (_, _, filename) in enumerate(SEQUENCER_SOUNDS):
            pad_settings = pads.get(filename, {})
            if not isinstance(pad_settings, dict):
                continue
            sample_path_value = pad_settings.get("sample_path")
            if sample_path_value:
                sample_path = Path(sample_path_value)
                try:
                    samples, sample_rate = sf.read(
                        sample_path,
                        dtype="float32",
                        frames=MAX_SAMPLE_FRAMES,
                    )
                    if sample_rate != SAMPLE_RATE:
                        raise ValueError(f"{sample_path.name} doit être à {SAMPLE_RATE} Hz.")
                    if samples.ndim == 2:
                        samples = samples.mean(axis=1, dtype=np.float32)
                    if len(samples) == 0:
                        raise ValueError(f"{sample_path.name} est vide.")
                    self.sequencer_samples[filename] = np.asarray(samples, dtype=np.float32)
                    self.sequencer_pad_sample_names[index] = pad_settings.get(
                        "sample_name",
                        sample_path.name,
                    )
                    self.sequencer_pad_sample_paths[index] = sample_path
                except (OSError, RuntimeError, TypeError, ValueError) as exc:
                    self.sequencer_settings_warning = f"Échantillon personnalisé ignoré : {exc}"

            try:
                gain = float(pad_settings.get("gain", 1.0))
                pitch = float(pad_settings.get("pitch", 0.0))
                if np.isfinite(gain):
                    self.sequencer_pad_gains[index] = max(0.0, min(2.0, gain))
                if np.isfinite(pitch):
                    self.sequencer_pad_pitch[index] = max(-12.0, min(12.0, pitch))
            except (TypeError, ValueError):
                self.sequencer_settings_warning = "Réglages de piste invalides; valeurs par défaut utilisées."

    def _save_sequencer_settings(self):
        settings_path = DOWNLOAD_DIR / "sequencer_settings.json"
        temporary_path = settings_path.with_suffix(".tmp")
        pads = {}
        for index, (_, _, filename) in enumerate(SEQUENCER_SOUNDS):
            sample_path = self.sequencer_pad_sample_paths[index]
            pads[filename] = {
                "sample_path": (
                    None if sample_path.name == filename else str(sample_path.resolve())
                ),
                "sample_name": self.sequencer_pad_sample_names[index],
                "gain": self.sequencer_pad_gains[index],
                "pitch": self.sequencer_pad_pitch[index],
            }
        with temporary_path.open("w", encoding="utf-8") as settings_file:
            json.dump(
                {"pads": pads, "project": self.sequencer_project.to_dict()},
                settings_file,
                ensure_ascii=False,
                indent=2,
            )
        temporary_path.replace(settings_path)

    def _sequencer_custom_sample_path(self, pad_index):
        key, _, _ = SEQUENCER_SOUNDS[pad_index]
        return EDITED_DIR / "sequencer_samples" / f"{key.lower()}_sample.wav"

    def _reset_sequencer_pad(self):
        pad_index = self._selected_sequencer_pad_index()
        filename = SEQUENCER_SOUNDS[pad_index][2]
        self.sequencer_samples[filename] = self.sequencer_default_samples[filename]
        self.sequencer_pad_sample_paths[pad_index] = self.sequencer_default_sample_paths[pad_index]
        self.sequencer_pad_sample_names[pad_index] = filename
        self.sequencer_pad_gains[pad_index] = 1.0
        self.sequencer_pad_pitch[pad_index] = 0.0
        try:
            self._save_sequencer_settings()
        except OSError as exc:
            messagebox.showerror("Réglages du séquenceur", f"Impossible de sauvegarder les réglages :\n{exc}")
        self._refresh_sequencer_pad_editor()
        self.sequencer_status_var.set(f"{SEQUENCER_SOUNDS[pad_index][1]} restauré par défaut.")

    def _assign_sequencer_sample(self, pad_index, samples, sample_name, sample_path=None):
        samples = np.asarray(samples, dtype=np.float32)
        if samples.ndim != 1:
            raise ValueError("Le son doit être mono.")
        samples = samples[:MAX_SAMPLE_FRAMES]
        if len(samples) == 0:
            raise ValueError("Le fichier audio est vide.")
        if not np.all(np.isfinite(samples)):
            raise ValueError("Le son contient des valeurs audio invalides.")

        peak = float(np.max(np.abs(samples)))
        if peak > 0.95:
            samples = samples * (0.95 / peak)

        sample_path = (
            self._sequencer_custom_sample_path(pad_index)
            if sample_path is None
            else Path(sample_path)
        )
        sample_path.parent.mkdir(parents=True, exist_ok=True)
        sf.write(sample_path, samples, SAMPLE_RATE, subtype="PCM_16")

        filename = SEQUENCER_SOUNDS[pad_index][2]
        self.sequencer_samples[filename] = samples
        self.sequencer_pad_sample_names[pad_index] = Path(sample_name).name
        self.sequencer_pad_sample_paths[pad_index] = sample_path
        self._save_sequencer_settings()
        self._refresh_sequencer_pad_editor()
        self.sequencer_status_var.set(
            f"{SEQUENCER_SOUNDS[pad_index][1]} utilise maintenant « {Path(sample_name).name} »."
        )

    def _import_sequencer_sample(self):
        file_path = filedialog.askopenfilename(
            title="Importer un son pour la piste sélectionnée",
            initialdir=str(DOWNLOAD_DIR.resolve()),
            filetypes=AUDIO_FILE_TYPES,
        )
        if not file_path:
            return
        pad_index = self._selected_sequencer_pad_index()
        try:
            samples, _ = librosa.load(
                file_path,
                sr=SAMPLE_RATE,
                mono=True,
                duration=MAX_SAMPLE_SECONDS,
                dtype=np.float32,
            )
            self._assign_sequencer_sample(pad_index, samples, Path(file_path).name)
        except Exception as exc:
            messagebox.showerror("Importer un son", f"Impossible d'utiliser ce fichier :\n{exc}")
            self.sequencer_status_var.set(f"Erreur d'import : {exc}")

    def _selected_sequencer_pad_index(self):
        if self.sequencer_pad_combo is None:
            return 0
        index = self.sequencer_pad_combo.current()
        return max(0, index)

    def _on_sequencer_pad_change(self, _event=None):
        self._refresh_sequencer_pad_editor()

    def _refresh_sequencer_pad_editor(self):
        if self.sequencer_pad_combo is None:
            return
        pad_index = self._selected_sequencer_pad_index()
        self.sequencer_pad_gain_var.set(self.sequencer_pad_gains[pad_index])
        self.sequencer_pad_pitch_var.set(self.sequencer_pad_pitch[pad_index])
        self.sequencer_pad_gain_label.configure(
            text=f"{round(self.sequencer_pad_gains[pad_index] * 100)} %"
        )
        pitch = self.sequencer_pad_pitch[pad_index]
        self.sequencer_pad_pitch_label.configure(
            text=f"{pitch:+.1f} demi-ton" if pitch else "0 demi-ton"
        )
        self.sequencer_pad_sample_info_var.set(
            f"Source : {self.sequencer_pad_sample_names[pad_index]}"
        )

    def _set_sequencer_pad_gain(self, value):
        pad_index = self._selected_sequencer_pad_index()
        gain = max(0.0, min(2.0, float(value)))
        self.sequencer_pad_gains[pad_index] = gain
        self.sequencer_pad_gain_label.configure(text=f"{round(gain * 100)} %")

    def _set_sequencer_pad_pitch(self, value):
        pad_index = self._selected_sequencer_pad_index()
        pitch = max(-12.0, min(12.0, float(value)))
        self.sequencer_pad_pitch[pad_index] = pitch
        self.sequencer_pad_pitch_label.configure(
            text=f"{pitch:+.1f} demi-ton" if pitch else "0 demi-ton"
        )

    def _save_sequencer_settings_event(self, _event=None):
        try:
            self._save_sequencer_settings()
        except OSError as exc:
            messagebox.showerror("Réglages du séquenceur", f"Impossible de sauvegarder les réglages :\n{exc}")

    def _start_sequencer_recording(self):
        if self.recording:
            messagebox.showwarning("Enregistrement", "Un enregistrement est déjà en cours.")
            return
        pad_index = self._selected_sequencer_pad_index()
        try:
            started = self.recorder.start_recording(max_duration_seconds=MAX_SAMPLE_SECONDS)
            if not started:
                raise RuntimeError("Un enregistrement est déjà en cours.")
            self.recording = True
            self.sequencer_recording_pad_index = pad_index
            self.record_btn.configure(state="disabled")
            self.stop_record_btn.configure(state="normal")
            self.save_record_btn.configure(state="disabled")
            self.sequencer_pad_record_button.configure(state="disabled")
            self.sequencer_pad_stop_button.configure(state="normal")
            self.sequencer_status_var.set(
                f"Enregistrement pour {SEQUENCER_SOUNDS[pad_index][1]} — maximum {MAX_SAMPLE_SECONDS} s."
            )
            self.set_status("Enregistrement court du son en cours...")
            self.sequencer_recording_after_id = self.root.after(
                MAX_SAMPLE_SECONDS * 1000,
                self._finish_sequencer_recording,
            )
            self._update_recording_time()
        except Exception as exc:
            self.sequencer_recording_pad_index = None
            messagebox.showerror("Enregistrement", f"Impossible de démarrer :\n{exc}")

    def _finish_sequencer_recording(self):
        self.sequencer_recording_after_id = None
        self.stop_recording()

    def _build_studio(self, parent):
        self.studio_tabs = ttk.Notebook(parent, style="Studio.TNotebook")
        self.studio_tabs.pack(fill="both", expand=True)
        self.dj_tab = ttk.Frame(self.studio_tabs, style="Surface.TFrame", padding=10)
        self.deck_tab = ttk.Frame(self.studio_tabs, style="Surface.TFrame", padding=10)
        self.sequencer_tab = ttk.Frame(self.studio_tabs, style="Surface.TFrame", padding=10)
        self.studio_tabs.add(self.dj_tab, text="DJ")
        self.studio_tabs.add(self.deck_tab, text="Deck")
        self.studio_tabs.add(self.sequencer_tab, text="Séquenceur")
        self.dj_panel = DJStudioPanel(
            self.dj_tab,
            self.set_status,
            self.log_history,
        )
        self._build_deck(self.deck_tab)
        self._build_sequencer(self.sequencer_tab)
        self.root.bind_all("<KeyPress>", self._on_sequencer_key_press)
        self.root.bind_all("<KeyRelease>", self._on_sequencer_key_release)

    def _build_sequencer(self, parent):
        intro = ttk.Frame(parent, style="Card.TFrame", padding=12)
        intro.pack(fill="x", pady=(0, 10))
        ttk.Label(intro, text="STEP SEQUENCER", style="CardEyebrow.TLabel").pack(anchor="w")
        ttk.Label(
            intro,
            text="Crée plusieurs patterns, puis assemble-les dans la timeline pour construire un morceau complet.",
            style="Card.TLabel",
            wraplength=560,
        ).pack(anchor="w", pady=(5, 0))

        pattern_controls = ttk.LabelFrame(
            parent,
            text=f"Patterns ({MAX_PATTERNS} maximum)",
            style="Panel.TLabelframe",
            padding=8,
        )
        pattern_controls.pack(fill="x", pady=(0, 9))
        self.sequencer_pattern_combo = ttk.Combobox(
            pattern_controls,
            state="readonly",
            width=20,
        )
        self.sequencer_pattern_combo.pack(side="left", padx=(0, 5))
        self.sequencer_pattern_combo.bind(
            "<<ComboboxSelected>>",
            self._on_sequencer_pattern_change,
        )
        for label, command in (
            ("Nouveau", self._create_sequencer_pattern),
            ("Dupliquer", self._duplicate_sequencer_pattern),
            ("Renommer", self._rename_sequencer_pattern),
            ("Supprimer", self._delete_sequencer_pattern),
        ):
            ttk.Button(
                pattern_controls,
                text=label,
                style="Ghost.TButton",
                padding=(5, 4),
                command=command,
            ).pack(side="left", padx=2)
        self._refresh_sequencer_pattern_controls()

        controls = ttk.Frame(parent, style="Surface.TFrame")
        controls.pack(fill="x", pady=(0, 10))
        ttk.Label(controls, text="TEMPO", style="Eyebrow.TLabel").pack(side="left", padx=(2, 6))
        ttk.Spinbox(
            controls,
            from_=MIN_BPM,
            to=MAX_BPM,
            increment=1,
            width=5,
            textvariable=self.sequencer_bpm_var,
            command=self._refresh_sequencer_arrangement,
        ).pack(side="left")
        ttk.Label(controls, text="BPM", style="Card.TLabel").pack(side="left", padx=(5, 14))

        ttk.Label(controls, text="MESURES", style="Eyebrow.TLabel").pack(side="left", padx=(0, 6))
        ttk.Button(controls, text="−", width=2, style="Ghost.TButton", command=lambda: self._change_sequencer_bars(-1)).pack(side="left")
        self.sequencer_bar_count_label = ttk.Label(controls, text="4", style="Card.TLabel", width=3, anchor="center")
        self.sequencer_bar_count_label.pack(side="left")
        ttk.Button(controls, text="+", width=2, style="Ghost.TButton", command=lambda: self._change_sequencer_bars(1)).pack(side="left")
        ttk.Button(
            controls,
            text="Effacer",
            style="Ghost.TButton",
            command=self._clear_sequencer,
        ).pack(side="right", padx=(6, 0))
        ttk.Button(
            controls,
            text="Créer et écouter le WAV",
            style="Accent.TButton",
            command=self._create_sequencer_track,
        ).pack(side="right")

        measure_controls = ttk.Frame(parent, style="Surface.TFrame")
        measure_controls.pack(fill="x", pady=(0, 7))
        ttk.Button(
            measure_controls,
            text="←",
            width=3,
            style="Ghost.TButton",
            command=lambda: self._change_sequencer_measure(-1),
        ).pack(side="left")
        self.sequencer_bar_label = ttk.Label(measure_controls, text="Mesure 1 / 4", style="Eyebrow.TLabel")
        self.sequencer_bar_label.pack(side="left", padx=8)
        ttk.Button(
            measure_controls,
            text="→",
            width=3,
            style="Ghost.TButton",
            command=lambda: self._change_sequencer_measure(1),
        ).pack(side="left")
        self.sequencer_keyboard_help_label = ttk.Label(
            measure_controls,
            text="",
            style="Card.TLabel",
        )
        self.sequencer_keyboard_help_label.pack(side="right")

        pad_editor = ttk.LabelFrame(
            parent,
            text="Modifier le son de la piste",
            style="Panel.TLabelframe",
            padding=8,
        )
        pad_editor.pack(fill="x", pady=(0, 8))
        pad_source_row = ttk.Frame(pad_editor, style="Card.TFrame")
        pad_source_row.pack(fill="x")
        self.sequencer_pad_combo = ttk.Combobox(
            pad_source_row,
            textvariable=self.sequencer_pad_var,
            values=self._sequencer_pad_values(),
            state="readonly",
            width=14,
        )
        self.sequencer_pad_combo.current(0)
        self.sequencer_pad_combo.pack(side="left", padx=(0, 5))
        self.sequencer_pad_combo.bind("<<ComboboxSelected>>", self._on_sequencer_pad_change)
        ttk.Button(
            pad_source_row,
            text="Réinitialiser",
            style="Ghost.TButton",
            padding=(5, 4),
            command=self._reset_sequencer_pad,
        ).pack(side="left", padx=2)
        ttk.Button(
            pad_source_row,
            text="Importer audio",
            style="Ghost.TButton",
            padding=(5, 4),
            command=self._import_sequencer_sample,
        ).pack(side="left", padx=2)
        self.sequencer_pad_record_button = ttk.Button(
            pad_source_row,
            text=f"Enregistrer {MAX_SAMPLE_SECONDS} s",
            style="Ghost.TButton",
            padding=(5, 4),
            command=self._start_sequencer_recording,
        )
        self.sequencer_pad_record_button.pack(side="left", padx=2)
        self.sequencer_pad_stop_button = ttk.Button(
            pad_source_row,
            text="Stop / assigner",
            style="Ghost.TButton",
            padding=(5, 4),
            state="disabled",
            command=self.stop_recording,
        )
        self.sequencer_pad_stop_button.pack(side="left", padx=2)
        sample_info_row = ttk.Frame(pad_editor, style="Card.TFrame")
        sample_info_row.pack(fill="x", pady=(3, 0))
        self.sequencer_pad_sample_label = ttk.Label(
            sample_info_row,
            textvariable=self.sequencer_pad_sample_info_var,
            style="Card.TLabel",
        )
        self.sequencer_pad_sample_label.pack(anchor="w")

        pad_effects = ttk.Frame(pad_editor, style="Card.TFrame")
        pad_effects.pack(fill="x", pady=(7, 0))
        gain_frame = ttk.Frame(pad_effects, style="Card.TFrame")
        gain_frame.pack(side="left", fill="x", expand=True, padx=(0, 8))
        gain_heading = ttk.Frame(gain_frame, style="Card.TFrame")
        gain_heading.pack(fill="x")
        ttk.Label(gain_heading, text="Volume de la piste", style="Card.TLabel").pack(side="left")
        self.sequencer_pad_gain_label = ttk.Label(gain_heading, text="100 %", style="Card.TLabel")
        self.sequencer_pad_gain_label.pack(side="right")
        gain_scale = ttk.Scale(
            gain_frame,
            from_=0,
            to=2,
            variable=self.sequencer_pad_gain_var,
            command=self._set_sequencer_pad_gain,
        )
        gain_scale.pack(fill="x")
        gain_scale.bind("<ButtonRelease-1>", self._save_sequencer_settings_event)

        pitch_frame = ttk.Frame(pad_effects, style="Card.TFrame")
        pitch_frame.pack(side="left", fill="x", expand=True, padx=(8, 0))
        pitch_heading = ttk.Frame(pitch_frame, style="Card.TFrame")
        pitch_heading.pack(fill="x")
        ttk.Label(pitch_heading, text="Hauteur / vitesse", style="Card.TLabel").pack(side="left")
        self.sequencer_pad_pitch_label = ttk.Label(pitch_heading, text="0 demi-ton", style="Card.TLabel")
        self.sequencer_pad_pitch_label.pack(side="right")
        pitch_scale = ttk.Scale(
            pitch_frame,
            from_=-12,
            to=12,
            variable=self.sequencer_pad_pitch_var,
            command=self._set_sequencer_pad_pitch,
        )
        pitch_scale.pack(fill="x")
        pitch_scale.bind("<ButtonRelease-1>", self._save_sequencer_settings_event)
        ttk.Label(
            pad_editor,
            text=f"Import et enregistrement limités à {MAX_SAMPLE_SECONDS} s; réglages calculés au rendu, sans effet temps réel.",
            style="Card.TLabel",
        ).pack(anchor="w", pady=(5, 0))
        self._refresh_sequencer_pad_editor()

        grid_card = ttk.Frame(parent, style="Card.TFrame", padding=8)
        grid_card.pack(fill="x", pady=(0, 8))
        grid = tk.Frame(grid_card, bg="#151f2e")
        grid.pack(fill="x")
        tk.Label(
            grid,
            text="SON / TOUCHE",
            width=15,
            anchor="w",
            bg="#151f2e",
            fg="#8292a8",
            font=("Segoe UI Semibold", 8),
        ).grid(row=0, column=0, sticky="w", padx=(2, 4), pady=(0, 5))

        for step in range(STEPS_PER_BAR):
            header = tk.Button(
                grid,
                text=f"{step + 1:02d}",
                width=2,
                padx=0,
                pady=3,
                relief="flat",
                bd=0,
                bg="#202c3c",
                fg="#aab8ca",
                activebackground="#304258",
                activeforeground="#ffffff",
                font=("Segoe UI", 7),
                command=lambda selected_step=step: self._select_sequencer_step(selected_step),
            )
            header.grid(row=0, column=step + 1, sticky="ew", padx=1, pady=(0, 5))
            self.sequencer_step_headers.append(header)
            grid.columnconfigure(step + 1, weight=1, uniform="sequencer_steps")

        self.sequencer_sound_key_labels = []
        for row_index, (_, name, _) in enumerate(SEQUENCER_SOUNDS):
            key_label = tk.Label(
                grid,
                text=name,
                width=15,
                anchor="w",
                bg="#151f2e",
                fg="#d5deea",
                font=("Segoe UI", 8),
            )
            key_label.grid(row=row_index + 1, column=0, sticky="w", padx=(2, 4), pady=2)
            self.sequencer_sound_key_labels.append(key_label)
            row_buttons = []
            for step in range(STEPS_PER_BAR):
                button = tk.Button(
                    grid,
                    text="",
                    width=2,
                    height=1,
                    padx=0,
                    pady=3,
                    relief="flat",
                    bd=0,
                    bg="#202c3c",
                    activebackground="#83f0cc",
                    command=lambda sound_index=row_index, selected_step=step: self._toggle_sequencer_cell(
                        sound_index,
                        selected_step,
                    ),
                )
                button.grid(row=row_index + 1, column=step + 1, sticky="ew", padx=1, pady=2)
                row_buttons.append(button)
            self.sequencer_cell_buttons.append(row_buttons)

        ttk.Label(
            parent,
            textvariable=self.sequencer_status_var,
            style="Card.TLabel",
            wraplength=560,
        ).pack(anchor="w", pady=(3, 8))

        arrangement_card = ttk.LabelFrame(
            parent,
            text="Timeline du morceau",
            style="Panel.TLabelframe",
            padding=8,
        )
        arrangement_card.pack(fill="both", expand=True)
        timeline_row = ttk.Frame(arrangement_card, style="Card.TFrame")
        timeline_row.pack(fill="both", expand=True)
        self.sequencer_arrangement_listbox = tk.Listbox(
            timeline_row,
            height=4,
            bg="#0f172a",
            fg="#e5e7eb",
            selectbackground="#287d6a",
            highlightthickness=0,
            activestyle="none",
            relief="flat",
            borderwidth=0,
            font=("Segoe UI", 9),
        )
        self.sequencer_arrangement_listbox.pack(side="left", fill="both", expand=True)
        timeline_actions = ttk.Frame(timeline_row, style="Card.TFrame")
        timeline_actions.pack(side="right", fill="y", padx=(7, 0))
        for label, command in (
            ("Ajouter le pattern", self._add_sequencer_clip),
            ("Monter", lambda: self._move_sequencer_clip(-1)),
            ("Descendre", lambda: self._move_sequencer_clip(1)),
            ("Retirer", self._remove_sequencer_clip),
        ):
            ttk.Button(
                timeline_actions,
                text=label,
                style="Ghost.TButton",
                padding=(5, 4),
                command=command,
            ).pack(fill="x", pady=1)
        arrangement_footer = ttk.Frame(arrangement_card, style="Card.TFrame")
        arrangement_footer.pack(fill="x", pady=(7, 0))
        ttk.Label(
            arrangement_footer,
            textvariable=self.sequencer_arrangement_info_var,
            style="Card.TLabel",
        ).pack(side="left")
        ttk.Button(
            arrangement_footer,
            text="Créer le morceau complet",
            style="Accent.TButton",
            command=self._create_arrangement_track,
        ).pack(side="right")
        self._refresh_sequencer_arrangement()
        self._refresh_sequencer_grid()

    def _build_deck(self, parent):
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

    def _refresh_sequencer_pattern_controls(self):
        if self.sequencer_pattern_combo is None:
            return
        values = [
            f"{pattern.name} · {pattern.bars} mesure(s)"
            for pattern in self.sequencer_project.patterns
        ]
        self.sequencer_pattern_combo.configure(values=values)
        selected_index = self.sequencer_project.patterns.index(self.sequencer)
        self.sequencer_pattern_index = selected_index
        self.sequencer_pattern_combo.current(selected_index)

    def _select_sequencer_pattern(self, index):
        if not 0 <= index < len(self.sequencer_project.patterns):
            return
        self.sequencer = self.sequencer_project.patterns[index]
        self.sequencer_pattern_index = index
        self.sequencer_bar_var.set(min(self.sequencer_bar_var.get(), self.sequencer.bars))
        self._refresh_sequencer_pattern_controls()
        self._refresh_sequencer_grid()

    def _on_sequencer_pattern_change(self, _event=None):
        self._select_sequencer_pattern(self.sequencer_pattern_combo.current())

    def _create_sequencer_pattern(self):
        if len(self.sequencer_project.patterns) >= MAX_PATTERNS:
            messagebox.showwarning(
                "Patterns",
                f"Le projet contient déjà {MAX_PATTERNS} patterns.",
            )
            return
        name = simpledialog.askstring(
            "Nouveau pattern",
            "Nom du pattern :",
            parent=self.root,
        )
        if not name:
            return
        try:
            pattern = self.sequencer_project.create_pattern(name)
        except ValueError as exc:
            messagebox.showerror("Patterns", str(exc))
            return
        self.sequencer = pattern
        self.sequencer_bar_var.set(1)
        self._refresh_sequencer_pattern_controls()
        self._refresh_sequencer_grid()
        self._refresh_sequencer_arrangement()
        self._persist_sequencer_project()
        self.sequencer_status_var.set(f"Pattern « {pattern.name} » créé.")

    def _duplicate_sequencer_pattern(self):
        if len(self.sequencer_project.patterns) >= MAX_PATTERNS:
            messagebox.showwarning(
                "Patterns",
                f"Le projet contient déjà {MAX_PATTERNS} patterns.",
            )
            return
        name = simpledialog.askstring(
            "Dupliquer le pattern",
            "Nom de la copie :",
            initialvalue=f"{self.sequencer.name} (copie)",
            parent=self.root,
        )
        if not name:
            return
        pattern = self.sequencer_project.create_pattern(
            name,
            source=self.sequencer,
        )
        self.sequencer = pattern
        self._refresh_sequencer_pattern_controls()
        self._refresh_sequencer_grid()
        self._persist_sequencer_project()
        self.sequencer_status_var.set(f"Pattern « {pattern.name} » créé depuis une copie.")

    def _rename_sequencer_pattern(self):
        name = simpledialog.askstring(
            "Renommer le pattern",
            "Nouveau nom :",
            initialvalue=self.sequencer.name,
            parent=self.root,
        )
        if not name:
            return
        try:
            self.sequencer_project.rename_pattern(self.sequencer.pattern_id, name)
        except ValueError as exc:
            messagebox.showerror("Patterns", str(exc))
            return
        self._refresh_sequencer_pattern_controls()
        self._refresh_sequencer_arrangement()
        self._persist_sequencer_project()

    def _delete_sequencer_pattern(self):
        if len(self.sequencer_project.patterns) == 1:
            messagebox.showwarning("Patterns", "Le dernier pattern ne peut pas être supprimé.")
            return
        pattern_name = self.sequencer.name
        if not messagebox.askyesno(
            "Supprimer le pattern",
            f"Supprimer « {pattern_name} » et ses blocs de la timeline ?",
            parent=self.root,
        ):
            return
        self.sequencer_project.remove_pattern(self.sequencer.pattern_id)
        self.sequencer = self.sequencer_project.patterns[0]
        self.sequencer_bar_var.set(1)
        self._refresh_sequencer_pattern_controls()
        self._refresh_sequencer_grid()
        self._refresh_sequencer_arrangement()
        self._persist_sequencer_project()
        self.sequencer_status_var.set(f"Pattern « {pattern_name} » supprimé.")

    def _refresh_sequencer_arrangement(self):
        if self.sequencer_arrangement_listbox is None:
            return
        selection = self.sequencer_arrangement_listbox.curselection()
        selected_index = selection[0] if selection else None
        self.sequencer_arrangement_listbox.delete(0, tk.END)
        for index, pattern_id in enumerate(self.sequencer_project.clip_ids, start=1):
            pattern = self.sequencer_project.get_pattern(pattern_id)
            if pattern is not None:
                self.sequencer_arrangement_listbox.insert(
                    tk.END,
                    f"{index:02d}  {pattern.name}  ·  {pattern.bars} mesure(s)",
                )
        if selected_index is not None and self.sequencer_project.clip_ids:
            self.sequencer_arrangement_listbox.selection_set(
                min(selected_index, len(self.sequencer_project.clip_ids) - 1)
            )
        try:
            duration = self.sequencer_project.duration_seconds(
                int(self.sequencer_bpm_var.get())
            )
        except (TypeError, ValueError, tk.TclError):
            duration = 0.0
        self.sequencer_arrangement_info_var.set(
            f"{len(self.sequencer_project.clip_ids)} bloc(s) · environ {duration:.1f} s"
        )

    def _selected_sequencer_clip_index(self):
        selection = self.sequencer_arrangement_listbox.curselection()
        return selection[0] if selection else None

    def _add_sequencer_clip(self):
        self.sequencer_project.add_clip(self.sequencer.pattern_id)
        self._refresh_sequencer_arrangement()
        self._persist_sequencer_project()
        self.sequencer_status_var.set(
            f"« {self.sequencer.name} » ajouté à la fin de la timeline."
        )

    def _remove_sequencer_clip(self):
        index = self._selected_sequencer_clip_index()
        if index is None:
            messagebox.showinfo("Timeline", "Sélectionne un bloc à retirer.")
            return
        if len(self.sequencer_project.clip_ids) == 1:
            messagebox.showwarning(
                "Timeline",
                "Le morceau doit conserver au moins un bloc.",
            )
            return
        self.sequencer_project.remove_clip(index)
        self._refresh_sequencer_arrangement()
        self._persist_sequencer_project()

    def _move_sequencer_clip(self, direction):
        index = self._selected_sequencer_clip_index()
        if index is None:
            messagebox.showinfo("Timeline", "Sélectionne un bloc à déplacer.")
            return
        if self.sequencer_project.move_clip(index, direction):
            self._refresh_sequencer_arrangement()
            self.sequencer_arrangement_listbox.selection_set(index + direction)
            self._persist_sequencer_project()

    def _persist_sequencer_project(self):
        try:
            self._save_sequencer_settings()
        except OSError as exc:
            messagebox.showerror(
                "Projet du séquenceur",
                f"Impossible de sauvegarder le projet :\n{exc}",
            )

    def _refresh_sequencer_grid(self):
        if self.sequencer_bar_label is None:
            return
        current_bar = self.sequencer_bar_var.get()
        self.sequencer_bar_count_label.configure(text=str(self.sequencer.bars))
        self.sequencer_bar_label.configure(text=f"Mesure {current_bar} / {self.sequencer.bars}")
        for step, header in enumerate(self.sequencer_step_headers):
            is_selected = step == self.sequencer_step
            header.configure(
                bg="#287d6a" if is_selected else "#202c3c",
                fg="#ffffff" if is_selected else "#aab8ca",
            )
        for sound_index, row_buttons in enumerate(self.sequencer_cell_buttons):
            for step, button in enumerate(row_buttons):
                active = self.sequencer.is_active(current_bar - 1, sound_index, step)
                selected = step == self.sequencer_step
                button.configure(
                    bg="#62e6bd" if active else ("#344255" if selected else "#202c3c"),
                    fg="#071711" if active else "#202c3c",
                )

    def _select_sequencer_step(self, step):
        self.sequencer_step = step
        self._refresh_sequencer_grid()

    def _sequencer_pad_values(self):
        return [
            f"{name} [{key}]"
            for key, (_, name, _) in zip(
                sequencer_keys(self.sequencer_keyboard_layout),
                SEQUENCER_SOUNDS,
            )
        ]

    def _sync_sequencer_keyboard_layout(self, force=False):
        layout = detect_sequencer_keyboard_layout()
        if layout == self.sequencer_keyboard_layout and not force:
            return False
        self.sequencer_keyboard_layout = layout
        keys = sequencer_keys(layout)
        self.sequencer_keyboard_help_label.configure(
            text=f"Touches {' '.join(keys[:5])} / {' '.join(keys[5:])}"
        )
        for label, key, (_, name, _) in zip(
            self.sequencer_sound_key_labels,
            keys,
            SEQUENCER_SOUNDS,
        ):
            label.configure(text=f"{name}  [{key}]")
        selected_pad = self.sequencer_pad_combo.current()
        values = self._sequencer_pad_values()
        self.sequencer_pad_combo.configure(values=values)
        if selected_pad >= 0:
            self.sequencer_pad_combo.current(selected_pad)
        return True

    def _monitor_sequencer_keyboard_layout(self):
        if self._closing:
            return
        self._sync_sequencer_keyboard_layout()
        self.sequencer_keyboard_layout_after_id = self.root.after(
            750,
            self._monitor_sequencer_keyboard_layout,
        )

    def _toggle_sequencer_cell(self, sound_index, step):
        current_bar = self.sequencer_bar_var.get() - 1
        active = self.sequencer.toggle(current_bar, sound_index, step)
        self.sequencer_step = step
        sound_name = SEQUENCER_SOUNDS[sound_index][1]
        action = "ajouté" if active else "retiré"
        self.sequencer_status_var.set(
            f"{sound_name} {action} — mesure {current_bar + 1}, pas {step + 1}."
        )
        self._refresh_sequencer_grid()
        self._persist_sequencer_project()

    def _change_sequencer_measure(self, direction):
        current_bar = self.sequencer_bar_var.get()
        self.sequencer_bar_var.set((current_bar - 1 + direction) % self.sequencer.bars + 1)
        self._refresh_sequencer_grid()

    def _change_sequencer_bars(self, change):
        new_count = max(1, min(MAX_BARS, self.sequencer.bars + change))
        if new_count == self.sequencer.bars:
            return
        self.sequencer.set_bars(new_count)
        self.sequencer_bar_var.set(min(self.sequencer_bar_var.get(), new_count))
        self.sequencer_status_var.set(f"Séquence réglée sur {new_count} mesure(s).")
        self._refresh_sequencer_pattern_controls()
        self._refresh_sequencer_arrangement()
        self._refresh_sequencer_grid()
        self._persist_sequencer_project()

    def _clear_sequencer(self):
        self.sequencer.clear()
        self.sequencer_status_var.set("Grille effacée.")
        self._refresh_sequencer_grid()
        self._persist_sequencer_project()

    def _on_sequencer_key_press(self, event):
        if self.studio_tabs.select() != str(self.sequencer_tab):
            return
        focused = self.root.focus_get()
        if focused is not None and focused.winfo_class() in ("Entry", "TEntry", "TCombobox", "TSpinbox", "Text"):
            return
        self._sync_sequencer_keyboard_layout()
        if event.keysym == "Left":
            self._select_sequencer_step((self.sequencer_step - 1) % STEPS_PER_BAR)
            return "break"
        if event.keysym == "Right":
            self._select_sequencer_step((self.sequencer_step + 1) % STEPS_PER_BAR)
            return "break"

        key = event.char.lower()
        keys = sequencer_keys(self.sequencer_keyboard_layout)
        sound_index = next(
            (index for index, sound_key in enumerate(keys) if sound_key.lower() == key),
            None,
        )
        if sound_index is None:
            return
        key_token = event.keycode or key
        if key_token in self.sequencer_keys_held:
            return "break"
        self.sequencer_keys_held.add(key_token)
        self._toggle_sequencer_cell(sound_index, self.sequencer_step)
        self.sequencer_step += 1
        if self.sequencer_step == STEPS_PER_BAR:
            self.sequencer_step = 0
            self.sequencer_bar_var.set(self.sequencer_bar_var.get() % self.sequencer.bars + 1)
        self._refresh_sequencer_grid()
        return "break"

    def _on_sequencer_key_release(self, event):
        self.sequencer_keys_held.discard(event.keycode or event.char.lower())

    def _create_sequencer_track(self):
        if self.sequencer.is_empty():
            messagebox.showwarning("Séquenceur", "Ajoute au moins un son sur la grille avant de créer le morceau.")
            return
        try:
            bpm = int(self.sequencer_bpm_var.get())
            samples = self.sequencer.render(
                self.sequencer_samples,
                bpm,
                self.sequencer_pad_gains,
                self.sequencer_pad_pitch,
            )
            EDITED_DIR.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            output_path = EDITED_DIR / f"sequence_{timestamp}.wav"
            sf.write(output_path, samples, SAMPLE_RATE, subtype="PCM_16")
        except (TypeError, ValueError, OSError, RuntimeError, tk.TclError) as exc:
            messagebox.showerror("Séquenceur", f"Impossible de créer le morceau :\n{exc}")
            self.sequencer_status_var.set(f"Erreur de création : {exc}")
            return

        self.load_audio(output_path)
        if self.current_track is None or self.current_track.path.resolve() != output_path.resolve():
            return
        self.sequencer_status_var.set(f"Morceau créé : {output_path.name}")
        self.studio_tabs.select(self.deck_tab)
        self.play_selection()

    def _create_arrangement_track(self):
        if self.sequencer_project.is_empty():
            messagebox.showwarning(
                "Morceau complet",
                "La timeline ne contient aucun son. Ajoute des notes aux patterns utilisés.",
            )
            return
        try:
            bpm = int(self.sequencer_bpm_var.get())
            samples = self.sequencer_project.render(
                self.sequencer_samples,
                bpm,
                self.sequencer_pad_gains,
                self.sequencer_pad_pitch,
            )
            EDITED_DIR.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            output_path = EDITED_DIR / f"track_{bpm}bpm_{timestamp}.wav"
            sf.write(output_path, samples, SAMPLE_RATE, subtype="PCM_16")
        except (TypeError, ValueError, OSError, RuntimeError, tk.TclError) as exc:
            messagebox.showerror(
                "Morceau complet",
                f"Impossible de créer le morceau :\n{exc}",
            )
            self.sequencer_status_var.set(f"Erreur de création : {exc}")
            return

        self.load_audio(output_path)
        if self.current_track is None or self.current_track.path.resolve() != output_path.resolve():
            return
        self.sequencer_status_var.set(
            f"Morceau complet créé : {output_path.name}"
        )
        self.studio_tabs.select(self.deck_tab)
        self.play_selection()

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

        sample_pad_index = self.sequencer_recording_pad_index
        try:
            self.recorder.stop_recording()
            self.recording = False
            self.sequencer_recording_pad_index = None
            if self.sequencer_recording_after_id is not None:
                self.root.after_cancel(self.sequencer_recording_after_id)
                self.sequencer_recording_after_id = None
            self.record_btn.config(state="normal")
            self.stop_record_btn.config(state="disabled")
            self.sequencer_pad_record_button.config(state="normal")
            self.sequencer_pad_stop_button.config(state="disabled")

            duration = self.recorder.get_recording_duration()
            self.recording_var.set(f"Enregistrement: arrêté ({self._format_time(duration)})")
            if sample_pad_index is not None:
                self.save_record_btn.config(state="disabled")
                if self._closing:
                    self.recorder.clear_recording()
                    return
                output_path = self._sequencer_custom_sample_path(sample_pad_index)
                self.recorder.save_recording(output_path)
                samples, sample_rate = sf.read(
                    output_path,
                    dtype="float32",
                    frames=MAX_SAMPLE_FRAMES,
                )
                if sample_rate != SAMPLE_RATE:
                    raise ValueError(f"Le son enregistré doit être à {SAMPLE_RATE} Hz.")
                if samples.ndim == 2:
                    samples = samples.mean(axis=1, dtype=np.float32)
                self._assign_sequencer_sample(
                    sample_pad_index,
                    samples,
                    output_path.name,
                    output_path,
                )
                self.recorder.clear_recording()
                self.set_status(
                    f"Son enregistré pour {SEQUENCER_SOUNDS[sample_pad_index][1]} ({self._format_time(duration)})"
                )
                self.log_history(f"Échantillon enregistré : {output_path.name}")
            else:
                self.save_record_btn.config(state="normal")
                self.set_status("Enregistrement arrêté - Cliquez 'Save' pour exporter")
                self.log_history(f"⏹ Enregistrement arrêté ({self._format_time(duration)})")
        except Exception as exc:
            self.recording = False
            self.sequencer_recording_pad_index = None
            self.record_btn.config(state="normal")
            self.stop_record_btn.config(state="disabled")
            self.save_record_btn.config(state="disabled" if sample_pad_index is not None else "normal")
            self.sequencer_pad_record_button.config(state="normal")
            self.sequencer_pad_stop_button.config(state="disabled")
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
            if (
                self.sequencer_recording_pad_index is not None
                and self.recorder.max_duration_reached
            ):
                self.stop_recording()
                return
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
        if self.sequencer_keyboard_layout_after_id is not None:
            self.root.after_cancel(self.sequencer_keyboard_layout_after_id)
            self.sequencer_keyboard_layout_after_id = None

        # Arrête l'enregistrement s'il est en cours
        if self.recording:
            self.stop_recording()

        # Arrête la lecture
        self.stop_playback("Fermeture")

        if hasattr(self, "dj_panel"):
            self.dj_panel.close()

        # Ferme l'app
        self.root.destroy()
