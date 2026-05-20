import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import librosa
import matplotlib
import numpy as np
import sounddevice as sd
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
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


class PlaybackEngine:
    def __init__(self):
        self.stream = None
        self.lock = threading.Lock()
        self.track = None
        self.start_position = 0
        self.position = 0
        self.end_position = 0
        self.loop_enabled = False
        self.finished_callback = None

    def stop(self):
        with self.lock:
            if self.stream is not None:
                self.stream.stop()
                self.stream.close()
                self.stream = None
            self.track = None
            self.start_position = 0
            self.position = 0
            self.end_position = 0
            self.finished_callback = None

    def play(self, track: AudioTrack, start_sample: int, end_sample: int, loop_enabled: bool, finished_callback=None):
        self.stop()
        with self.lock:
            self.track = track
            self.start_position = max(0, min(int(start_sample), len(track.samples)))
            self.position = max(0, min(int(start_sample), len(track.samples)))
            self.end_position = max(self.position, min(int(end_sample), len(track.samples)))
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
        if status:
            pass

        with self.lock:
            if self.track is None:
                outdata.fill(0)
                raise sd.CallbackStop()

            remaining = frames
            cursor = 0
            samples = self.track.samples

            while remaining > 0:
                if self.position >= self.end_position:
                    if self.loop_enabled and self.end_position > 0:
                        self.position = self.start_position
                    else:
                        outdata[cursor:] = 0
                        self.track = None
                        callback = self.finished_callback
                        self.finished_callback = None
                        if callback is not None:
                            callback()
                        raise sd.CallbackStop()

                available = min(remaining, self.end_position - self.position)
                chunk = samples[self.position:self.position + available]
                outdata[cursor:cursor + available, 0] = chunk.astype("float32", copy=False)
                self.position += available
                cursor += available
                remaining -= available

                if available == 0:
                    break

            if remaining > 0:
                outdata[cursor:] = 0



class LoveMusicApp:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("LoveMusic DJ Studio")
        self.root.geometry("1600x940")
        self.root.minsize(1280, 820)
        self.root.configure(bg="#0b1220")

        self.ffmpeg_command = None
        self.current_track = None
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

        self.url_var = tk.StringVar()
        self.status_var = tk.StringVar(value="Studio prêt")
        self.file_var = tk.StringVar(value="Aucun fichier audio chargé")
        self.selection_var = tk.StringVar(value="Sélection: 00:00.000 -> 00:00.000")
        self.media_info_var = tk.StringVar(value="Analyse YouTube: aucune")
        self.zoom_var = tk.DoubleVar(value=1.0)
        self.playback_var = tk.StringVar(value="Curseur: 00:00.000")
        self.loop_var = tk.BooleanVar(value=False)

        self.history_items = deque(maxlen=30)
        self.history_listbox = None

        self.format_options = [f"{key} - {value['name']}" for key, value in FORMATS.items()]
        self.selected_format_var = tk.StringVar(value=self.format_options[0])

        self._configure_style()
        self._build_layout()
        self._create_waveform_canvas()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _configure_style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("App.TFrame", background="#0b1220")
        style.configure("Surface.TFrame", background="#111827")
        style.configure("Card.TFrame", background="#111827")
        style.configure("Panel.TLabelframe", background="#111827", foreground="#f3f4f6", borderwidth=1)
        style.configure("Panel.TLabelframe.Label", background="#111827", foreground="#f3f4f6")
        style.configure("App.TLabel", background="#0b1220", foreground="#e5e7eb")
        style.configure("Card.TLabel", background="#111827", foreground="#d1d5db")
        style.configure("Accent.TButton", background="#22c55e", foreground="#04110a", padding=8)
        style.configure("Ghost.TButton", background="#1f2937", foreground="#e5e7eb", padding=8)
        style.map("Accent.TButton", background=[("active", "#4ade80")])
        style.map("Ghost.TButton", background=[("active", "#374151")])

    def _build_layout(self):
        root_frame = ttk.Frame(self.root, style="App.TFrame", padding=14)
        root_frame.pack(fill="both", expand=True)

        header = ttk.Frame(root_frame, style="App.TFrame")
        header.pack(fill="x", pady=(0, 12))

        tk.Label(
            header,
            text="LoveMusic DJ Studio",
            font=("Bahnschrift SemiBold", 26),
            bg="#0b1220",
            fg="#f9fafb",
        ).pack(anchor="w")
        tk.Label(
            header,
            text="Télécharge, découpe, préécoute et prépare tes pistes dans une vraie timeline desktop.",
            font=("Segoe UI", 10),
            bg="#0b1220",
            fg="#94a3b8",
        ).pack(anchor="w")

        body = ttk.Panedwindow(root_frame, orient="horizontal")
        body.pack(fill="both", expand=True)

        sidebar = ttk.Frame(body, style="Surface.TFrame", padding=12)
        studio = ttk.Frame(body, style="Surface.TFrame", padding=12)
        body.add(sidebar, weight=1)
        body.add(studio, weight=4)

        self._build_sidebar(sidebar)
        self._build_studio(studio)

        status = tk.Label(
            self.root,
            textvariable=self.status_var,
            anchor="w",
            bg="#020617",
            fg="#e2e8f0",
            padx=14,
            pady=8,
            font=("Segoe UI", 9),
        )
        status.pack(fill="x")

    def _build_sidebar(self, parent):
        download_frame = ttk.LabelFrame(parent, text="Téléchargement", style="Panel.TLabelframe", padding=12)
        download_frame.pack(fill="x", pady=(0, 12))

        ttk.Label(download_frame, text="URL YouTube", style="Card.TLabel").pack(anchor="w")
        ttk.Entry(download_frame, textvariable=self.url_var).pack(fill="x", pady=(6, 8))
        ttk.Button(download_frame, text="Analyser", style="Ghost.TButton", command=self.analyze_url).pack(fill="x", pady=(0, 6))
        ttk.Combobox(
            download_frame,
            textvariable=self.selected_format_var,
            values=self.format_options,
            state="readonly",
        ).pack(fill="x", pady=(0, 6))
        ttk.Button(download_frame, text="Télécharger", style="Accent.TButton", command=self.download_from_url).pack(fill="x")
        ttk.Label(download_frame, textvariable=self.media_info_var, style="Card.TLabel", wraplength=300, justify="left").pack(anchor="w", pady=(10, 0))

        project_frame = ttk.LabelFrame(parent, text="Projet", style="Panel.TLabelframe", padding=12)
        project_frame.pack(fill="x", pady=(0, 12))
        ttk.Button(project_frame, text="Ouvrir un audio", style="Accent.TButton", command=self.open_audio_file).pack(fill="x", pady=(0, 6))
        ttk.Button(project_frame, text="Fusionner plusieurs audios", style="Ghost.TButton", command=self.merge_audio_files_gui).pack(fill="x", pady=(0, 6))
        ttk.Button(project_frame, text="Recharger le fichier", style="Ghost.TButton", command=self.reload_current_audio).pack(fill="x", pady=(0, 6))
        ttk.Button(project_frame, text="Vue complète", style="Ghost.TButton", command=self.reset_zoom).pack(fill="x")

        history_frame = ttk.LabelFrame(parent, text="Historique projet", style="Panel.TLabelframe", padding=12)
        history_frame.pack(fill="both", expand=True)
        self.history_listbox = tk.Listbox(
            history_frame,
            height=10,
            bg="#0f172a",
            fg="#e5e7eb",
            selectbackground="#22c55e",
            highlightthickness=0,
            activestyle="none",
            relief="flat",
        )
        self.history_listbox.pack(fill="both", expand=True)
        ttk.Button(history_frame, text="Nettoyer l'historique", style="Ghost.TButton", command=self.clear_history).pack(fill="x", pady=(8, 0))

        tips_frame = ttk.LabelFrame(parent, text="Raccourcis", style="Panel.TLabelframe", padding=12)
        tips_frame.pack(fill="both", expand=True)
        tips = [
            "Molette : zoom autour du curseur",
            "Glisser : crée une sélection continue",
            "Double-clic : lecture depuis le point cliqué",
            "Déplace les marqueurs rouge/orange pour affiner",
        ]
        for tip in tips:
            ttk.Label(tips_frame, text=tip, style="Card.TLabel", wraplength=300, justify="left").pack(anchor="w", pady=2)

    def _build_studio(self, parent):
        top_info = ttk.Frame(parent, style="Surface.TFrame")
        top_info.pack(fill="x", pady=(0, 10))

        info_left = ttk.Frame(top_info, style="Card.TFrame", padding=10)
        info_left.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ttk.Label(info_left, textvariable=self.file_var, style="Card.TLabel").pack(anchor="w")
        ttk.Label(info_left, textvariable=self.selection_var, style="Card.TLabel").pack(anchor="w", pady=(4, 0))
        ttk.Label(info_left, textvariable=self.playback_var, style="Card.TLabel").pack(anchor="w", pady=(4, 0))

        transport = ttk.Frame(top_info, style="Card.TFrame", padding=10)
        transport.pack(side="left")
        ttk.Button(transport, text="Play sélection", style="Accent.TButton", command=self.play_selection).grid(row=0, column=0, padx=(0, 6), sticky="ew")
        ttk.Button(transport, text="Stop", style="Ghost.TButton", command=lambda: self.stop_playback("Lecture stoppée")).grid(row=0, column=1, padx=(0, 6), sticky="ew")
        ttk.Button(transport, text="Découper", style="Ghost.TButton", command=self.trim_current_audio).grid(row=0, column=2, padx=(0, 6), sticky="ew")
        ttk.Button(transport, text="Convertir MP3", style="Ghost.TButton", command=self.convert_current_audio).grid(row=0, column=3, sticky="ew")
        ttk.Button(transport, text="Volume", style="Ghost.TButton", command=self.change_volume_gui).grid(row=1, column=0, padx=(0, 6), pady=(6, 0), sticky="ew")
        ttk.Button(transport, text="Vitesse", style="Ghost.TButton", command=self.change_speed_gui).grid(row=1, column=1, padx=(0, 6), pady=(6, 0), sticky="ew")
        ttk.Button(transport, text="Normaliser", style="Ghost.TButton", command=self.normalize_current_audio).grid(row=1, column=2, padx=(0, 6), pady=(6, 0), sticky="ew")
        ttk.Checkbutton(transport, text="Loop sélection", variable=self.loop_var).grid(row=1, column=3, pady=(6, 0), sticky="ew")
        for index in range(4):
            transport.columnconfigure(index, weight=1)

        waveform_card = ttk.Frame(parent, style="Card.TFrame", padding=10)
        waveform_card.pack(fill="both", expand=True)

        toolbar = ttk.Frame(waveform_card, style="Card.TFrame")
        toolbar.pack(fill="x", pady=(0, 6))
        ttk.Label(toolbar, text="Zoom", style="Card.TLabel").pack(side="left")
        ttk.Button(toolbar, text="Pan ←", style="Ghost.TButton", command=lambda: self.pan_view(-1)).pack(side="left", padx=(8, 4))
        ttk.Button(toolbar, text="Pan →", style="Ghost.TButton", command=lambda: self.pan_view(1)).pack(side="left", padx=(0, 8))
        tk.Scale(
            toolbar,
            from_=1,
            to=30,
            orient="horizontal",
            resolution=1,
            variable=self.zoom_var,
            command=self.on_zoom_change,
            length=260,
            bg="#111827",
            fg="#e5e7eb",
            highlightthickness=0,
            troughcolor="#1e293b",
        ).pack(side="left", padx=(8, 8))

        self.canvas_frame = ttk.Frame(waveform_card, style="Card.TFrame")
        self.canvas_frame.pack(fill="both", expand=True)

    def _create_waveform_canvas(self):
        self.figure = Figure(figsize=(12, 6), dpi=100)
        self.ax = self.figure.add_subplot(111)
        self.canvas = FigureCanvasTkAgg(self.figure, master=self.canvas_frame)
        self.canvas_widget = self.canvas.get_tk_widget()
        self.canvas_widget.pack(fill="both", expand=True)

        toolbar = NavigationToolbar2Tk(self.canvas, self.canvas_frame, pack_toolbar=False)
        toolbar.update()
        toolbar.pack(fill="x")

        self.canvas.mpl_connect("button_press_event", self.on_plot_press)
        self.canvas.mpl_connect("button_release_event", self.on_plot_release)
        self.canvas.mpl_connect("motion_notify_event", self.on_plot_motion)
        self.canvas.mpl_connect("scroll_event", self.on_scroll_zoom)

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

    def run(self):
        self.root.mainloop()

    def _format_time(self, seconds):
        minutes, secs = divmod(max(0.0, float(seconds)), 60)
        return f"{int(minutes):02d}:{secs:06.3f}"

    def set_status(self, text):
        self.status_var.set(text)
        self.root.update_idletasks()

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
        samples, sample_rate = librosa.load(str(audio_path), sr=None, mono=True)
        duration = librosa.get_duration(y=samples, sr=sample_rate)
        tempo, beat_frames = librosa.beat.beat_track(y=samples, sr=sample_rate)
        beat_times = librosa.frames_to_time(beat_frames, sr=sample_rate)

        target_points = min(40000, len(samples))
        if target_points == 0:
            raise RuntimeError("Le fichier audio est vide.")

        indices = np.linspace(0, len(samples) - 1, target_points, dtype=int)
        waveform_values = samples[indices]
        waveform_times = indices / sample_rate

        return AudioTrack(
            path=Path(audio_path),
            samples=samples,
            sample_rate=sample_rate,
            duration=duration,
            waveform_times=waveform_times,
            waveform_values=waveform_values,
            amplitude_min=float(np.min(waveform_values)),
            amplitude_max=float(np.max(waveform_values)),
            tempo=float(tempo or 0.0),
            beat_times=beat_times,
        )

    def open_audio_file(self):
        file_path = filedialog.askopenfilename(
            title="Choisis un fichier audio",
            initialdir=str(DOWNLOAD_DIR.resolve()),
            filetypes=AUDIO_FILE_TYPES,
        )
        if file_path:
            self.load_audio(Path(file_path))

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
        except Exception as exc:
            messagebox.showerror("Erreur audio", f"Impossible de charger le fichier:\n{exc}")
            self.set_status("Erreur de chargement audio")

    def redraw_waveform(self, empty=False):
        self.ax.clear()
        self.figure.patch.set_facecolor("#111827")
        self.ax.set_facecolor("#0f172a")
        self.ax.tick_params(colors="#d1d5db")
        self.ax.grid(True, color="#334155", alpha=0.35)
        self.ax.minorticks_on()
        self.ax.grid(which="minor", color="#1e293b", alpha=0.15)

        if empty or self.current_track is None or self.current_track.duration <= 0:
            self.ax.set_title("Ouvre un fichier audio pour afficher la timeline", color="#e5e7eb")
            self.ax.set_xlabel("Temps (s)", color="#cbd5e1")
            self.ax.set_ylabel("Amplitude", color="#cbd5e1")
            self.canvas.draw_idle()
            return

        track = self.current_track
        self.ax.plot(track.waveform_times, track.waveform_values, color="#38bdf8", linewidth=0.8, alpha=0.85)
        if track.tempo > 0 and len(track.beat_times) > 0:
            for beat_time in track.beat_times[:: max(1, len(track.beat_times) // 120)]:
                self.ax.axvline(beat_time, color="#7c3aed", linewidth=0.6, alpha=0.12)
            self.ax.text(
                0.99,
                0.96,
                f"BPM estimé: {track.tempo:.1f}",
                transform=self.ax.transAxes,
                ha="right",
                va="top",
                color="#c4b5fd",
                fontsize=10,
                bbox={"facecolor": "#111827", "edgecolor": "#7c3aed", "alpha": 0.35, "pad": 4},
            )
        self.selection_patch = self.ax.axvspan(self.selection_start, self.selection_end, color="#22c55e", alpha=0.18)
        self.line_start = self.ax.axvline(self.selection_start, color="#ef4444", linewidth=2)
        self.line_end = self.ax.axvline(self.selection_end, color="#f59e0b", linewidth=2)
        self.playhead_line = self.ax.axvline(self.selection_start, color="#f8fafc", linewidth=1.5, linestyle="--", alpha=0.85)
        self.ax.set_title("Waveform DJ View", color="#f9fafb", fontsize=13)
        self.ax.set_xlabel("Temps (s)", color="#cbd5e1")
        self.ax.set_ylabel("Amplitude", color="#cbd5e1")
        self.ax.set_ylim(track.amplitude_min * 1.1, track.amplitude_max * 1.1)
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
            self.canvas.draw_idle()

        if not self.loop_var.get() and current_position >= self.playback_end:
            self.stop_playback("Lecture terminée")
            return

        self.playback_after_id = self.root.after(20, self._update_playhead)

    def stop_playback(self, final_status="Lecture stoppée"):
        self.playback_engine.stop()
        if self.playback_after_id is not None:
            self.root.after_cancel(self.playback_after_id)
            self.playback_after_id = None
        self.playback_started_at = None
        self.set_status(final_status)
        if self.playhead_line is not None:
            self.playhead_line.set_xdata([self.selection_start, self.selection_start])
            self.canvas.draw_idle()
        self.playback_var.set(f"Curseur: {self._format_time(self.selection_start)}")

    def trim_current_audio(self):
        if not self._require_audio():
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

        speed = simpledialog.askfloat("Vitesse", "Facteur de vitesse", initialvalue=1.0, parent=self.root)
        if speed is None:
            return
        if speed <= 0:
            messagebox.showwarning("Vitesse invalide", "La vitesse doit être strictement positive.")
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

        try:
            output_path = normalize_audio_file(self.current_track.path, self.ffmpeg_command)
            self.load_audio(output_path)
            self.set_status(f"Normalisation terminée: {output_path.name}")
            self.log_history(f"Normalisation: {output_path.name}")
            messagebox.showinfo("Normalisation", f"Fichier créé:\n{output_path.resolve()}")
        except Exception as exc:
            messagebox.showerror("Normalisation", str(exc))

    def merge_audio_files_gui(self):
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

    def reload_current_audio(self):
        if self.current_track is None:
            messagebox.showwarning("Rechargement", "Aucun fichier en cours.")
            return
        self.load_audio(self.current_track.path)

    def _on_close(self):
        self.stop_playback("Fermeture")
        self.root.destroy()
