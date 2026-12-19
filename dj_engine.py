"""A small, real-time two-deck DJ audio engine.

The deck and mixer processing is independent from sounddevice so it can be
rendered and tested offline.  Audio is kept as interleaved stereo ``float32``.
"""

from __future__ import annotations

from dataclasses import dataclass
from collections import deque
import math
from pathlib import Path
import threading

import numpy as np
from scipy import signal
import soundfile as sf


@dataclass
class EchoSettings:
    enabled: bool = False
    delay_seconds: float = 0.25
    feedback: float = 0.3
    mix: float = 0.25


class Deck:
    """One independently controllable stereo deck."""

    cue_count = 4

    def __init__(self, sample_rate: int = 44100):
        if sample_rate <= 0:
            raise ValueError("sample_rate must be positive")
        self.sample_rate = int(sample_rate)
        self.samples = np.empty((0, 2), dtype=np.float32)
        self.position = 0.0
        self.pitch = 1.0
        self.playing = False
        self.bpm = 120.0
        self.gain = 1.0
        self.eq_db = np.zeros(3, dtype=np.float64)
        self.highpass_hz = 0.0
        self.lowpass_hz = 0.0
        self.echo = EchoSettings()
        self.flanger_enabled = False
        self.flanger_depth = 0.0
        self.reverb_enabled = False
        self.reverb_mix = 0.2
        self.output_peak = 0.0
        self.cues: list[float | None] = [None] * self.cue_count
        self._scheduled_cues: list[tuple[int, int]] = []
        self._lock = threading.RLock()
        self._filter_state = np.empty((0, 2), dtype=np.float64)
        self._eq_states = [
            np.empty((0, 2, 2), dtype=np.float64) for _ in range(3)
        ]
        self._echo_buffer = np.zeros((1, 2), dtype=np.float64)
        self._echo_index = 0
        self._echo_delay_frames = 1

    @property
    def position_seconds(self) -> float:
        with self._lock:
            return self.position / self.sample_rate

    @position_seconds.setter
    def position_seconds(self, value: float):
        self.set_position(float(value), in_seconds=True)

    @property
    def duration(self) -> float:
        return len(self.samples) / self.sample_rate

    def load(self, audio: np.ndarray, sample_rate: int) -> None:
        """Load and resample mono, stereo, or channels-first audio."""
        if sample_rate <= 0:
            raise ValueError("sample_rate must be positive")
        data = np.asarray(audio)
        if not np.issubdtype(data.dtype, np.number):
            raise TypeError("audio must contain numeric samples")
        if data.ndim == 1:
            stereo = np.column_stack((data, data))
        elif data.ndim == 2 and 1 in data.shape:
            if data.shape[0] == 1:
                mono = data[0]
            elif data.shape[1] == 1:
                mono = data[:, 0]
            else:
                raise ValueError("audio must have one or two channels")
            stereo = np.column_stack((mono, mono))
        elif data.ndim == 2 and data.shape[1] == 2:
            stereo = data
        elif data.ndim == 2 and data.shape[0] == 2:
            stereo = data.T
        else:
            raise ValueError("audio must be mono or stereo")

        stereo = np.nan_to_num(stereo, copy=True).astype(np.float64)
        if int(sample_rate) != self.sample_rate and len(stereo):
            factor = math.gcd(self.sample_rate, int(sample_rate))
            stereo = signal.resample_poly(
                stereo,
                self.sample_rate // factor,
                int(sample_rate) // factor,
                axis=0,
            )
        with self._lock:
            self.samples = np.asarray(stereo, dtype=np.float32)
            self.position = 0.0
            self.playing = False
            self._reset_effect_state()

    def load_file(self, path: str | Path) -> None:
        """Load a sound file using soundfile."""
        audio, sample_rate = sf.read(str(path), always_2d=False, dtype="float32")
        self.load(audio, sample_rate)

    def play(self) -> None:
        with self._lock:
            self.playing = bool(len(self.samples))

    def pause(self) -> None:
        with self._lock:
            self.playing = False

    def set_position(self, position: float, *, in_seconds: bool = False) -> None:
        raw = float(position)
        if not np.isfinite(raw):
            raise ValueError("position must be finite")
        value = raw * self.sample_rate if in_seconds else raw
        with self._lock:
            self.position = float(np.clip(value, 0.0, float(len(self.samples))))

    def set_pitch(self, pitch: float) -> None:
        value = float(pitch)
        if not np.isfinite(value) or value < 0.25 or value > 4.0:
            raise ValueError("pitch must be between 0.25 and 4.0")
        with self._lock:
            self.pitch = value

    def sync_to_bpm(self, target_bpm: float) -> float:
        if self.bpm <= 0 or not np.isfinite(target_bpm) or target_bpm <= 0:
            raise ValueError("BPM values must be positive")
        ratio = float(np.clip(float(target_bpm) / self.bpm, 0.25, 4.0))
        self.set_pitch(ratio)
        return ratio

    def set_bpm(self, bpm: float) -> None:
        value = float(bpm)
        if not np.isfinite(value) or value <= 0:
            raise ValueError("bpm must be positive")
        with self._lock:
            self.bpm = value

    def set_cue(self, index: int, position: float | None = None) -> None:
        self._validate_cue(index)
        if position is not None and not np.isfinite(float(position)):
            raise ValueError("cue position must be finite")
        with self._lock:
            self.cues[index] = self.position if position is None else float(position)

    def hot_cue(self, index: int, *, play: bool = True) -> None:
        self._validate_cue(index)
        with self._lock:
            cue = self.cues[index]
            if cue is None:
                raise ValueError(f"cue {index} is not set")
            self.position = float(np.clip(cue, 0.0, float(len(self.samples))))
            if play:
                self.playing = True

    def schedule_hot_cue(
        self, index: int, delay_frames: int = 0, *, play: bool = True
    ) -> None:
        """Schedule a cue jump relative to the next rendered block."""
        self._validate_cue(index)
        if delay_frames < 0:
            raise ValueError("delay_frames cannot be negative")
        with self._lock:
            if self.cues[index] is None:
                raise ValueError(f"cue {index} is not set")
            self._scheduled_cues.append((int(delay_frames), index if play else -index - 1))

    def set_gain(self, gain: float) -> None:
        if not np.isfinite(gain) or gain < 0:
            raise ValueError("gain must be non-negative")
        with self._lock:
            self.gain = float(gain)

    def set_eq(self, low: float = 0.0, mid: float = 0.0, high: float = 0.0) -> None:
        values = np.asarray((low, mid, high), dtype=np.float64)
        if not np.all(np.isfinite(values)) or np.any(np.abs(values) > 24.0):
            raise ValueError("EQ values must be between -24 and 24 dB")
        with self._lock:
            self.eq_db = values
            self._reset_filter_state()

    def set_filters(self, highpass_hz: float = 0.0, lowpass_hz: float = 0.0) -> None:
        highpass, lowpass = float(highpass_hz), float(lowpass_hz)
        if highpass < 0 or lowpass < 0 or lowpass >= self.sample_rate / 2:
            raise ValueError("filter frequencies are out of range")
        if highpass and highpass >= self.sample_rate / 2:
            raise ValueError("highpass frequency is above Nyquist")
        if highpass and lowpass and highpass >= lowpass:
            raise ValueError("highpass must be below lowpass")
        with self._lock:
            self.highpass_hz = highpass
            self.lowpass_hz = lowpass
            self._reset_filter_state()

    def set_echo(
        self,
        enabled: bool,
        delay_seconds: float = 0.25,
        feedback: float = 0.3,
        mix: float = 0.25,
    ) -> None:
        if delay_seconds <= 0 or not 0 <= feedback < 1 or not 0 <= mix <= 1:
            raise ValueError("invalid echo settings")
        with self._lock:
            self.echo = EchoSettings(bool(enabled), delay_seconds, feedback, mix)
            self._reset_echo_state()

    def set_flanger(self, enabled: bool, depth: float = 0.25) -> None:
        if not 0 <= depth <= 1:
            raise ValueError("flanger depth must be between 0 and 1")
        with self._lock:
            self.flanger_enabled = bool(enabled)
            self.flanger_depth = float(depth)

    def set_reverb(self, enabled: bool, mix: float = 0.2) -> None:
        if not 0 <= mix <= 1:
            raise ValueError("reverb mix must be between 0 and 1")
        with self._lock:
            self.reverb_enabled = bool(enabled)
            self.reverb_mix = float(mix)
            self._reset_echo_state()

    def nudge(self, seconds: float) -> None:
        value = float(seconds)
        if not np.isfinite(value):
            raise ValueError("nudge must be finite")
        with self._lock:
            self.position = float(
                np.clip(
                    self.position + value * self.sample_rate,
                    0.0,
                    float(len(self.samples)),
                )
            )

    def render_frames(self, frames: int) -> np.ndarray:
        """Render and process one block, advancing playback state."""
        if frames < 0:
            raise ValueError("frames cannot be negative")
        with self._lock:
            output = np.zeros((frames, 2), dtype=np.float64)
            if not frames or not len(self.samples):
                return output
            cursor = 0
            schedules = sorted(self._scheduled_cues)
            self._scheduled_cues.clear()
            for remaining, encoded_index in schedules:
                if remaining > frames:
                    self._scheduled_cues.append((remaining - frames, encoded_index))
                    continue
                if remaining > cursor:
                    output[cursor:remaining] = self._render_source(remaining - cursor)
                if remaining >= 0 and remaining <= frames:
                    if encoded_index >= 0:
                        cue = self.cues[encoded_index]
                        self.playing = True
                    else:
                        cue = self.cues[-encoded_index - 1]
                    if cue is not None:
                        self.position = float(np.clip(cue, 0.0, float(len(self.samples))))
                cursor = remaining
            if cursor < frames:
                output[cursor:] = self._render_source(frames - cursor)
            return self._process_effects(output)

    def _render_source(self, frames: int) -> np.ndarray:
        output = np.zeros((frames, 2), dtype=np.float64)
        if not self.playing:
            return output
        source = np.asarray(self.samples, dtype=np.float64)
        available = (len(source) - self.position) / self.pitch
        active = min(frames, max(0, int(math.ceil(available))))
        if active <= 0:
            self.playing = False
            return output
        positions = self.position + self.pitch * np.arange(active)
        valid = positions < len(source)
        if np.any(valid):
            valid_count = int(np.count_nonzero(valid))
            positions = positions[:valid_count]
            left = positions.astype(np.intp)
            right = np.minimum(left + 1, len(source) - 1)
            fraction = (positions - left)[:, None]
            output[:valid_count] = (
                source[left] + (source[right] - source[left]) * fraction
            )
            self.position += self.pitch * valid_count
        if self.position >= len(source):
            self.position = float(len(source))
            self.playing = False
        return output

    def _process_effects(self, audio: np.ndarray) -> np.ndarray:
        processed = audio
        sos = self._filter_sections()
        if len(sos):
            if (
                self._filter_state.size == 0
                or self._filter_state.shape != (len(sos), 2, 2)
            ):
                self._filter_state = np.zeros((len(sos), 2, 2), dtype=np.float64)
            processed, self._filter_state = signal.sosfilt(
                sos, processed, axis=0, zi=self._filter_state
            )
        if not np.allclose(self.eq_db, 0.0):
            gains = 10.0 ** (self.eq_db / 20.0)
            bands = self._eq_bands()
            split = []
            for index, band_sos in enumerate(bands):
                expected = (len(band_sos), 2, 2)
                if self._eq_states[index].shape != expected:
                    self._eq_states[index] = np.zeros(expected, dtype=np.float64)
                band, self._eq_states[index] = signal.sosfilt(
                    band_sos, processed, axis=0, zi=self._eq_states[index]
                )
                split.append(band * gains[index])
            processed = split[0] + split[1] + split[2]
        if self.echo.enabled and len(processed):
            output = np.empty_like(processed)
            for index, frame in enumerate(processed):
                delayed = self._echo_buffer[self._echo_index].copy()
                output[index] = frame * (1.0 - self.echo.mix) + delayed * self.echo.mix
                self._echo_buffer[self._echo_index] = frame + delayed * self.echo.feedback
                self._echo_index = (self._echo_index + 1) % self._echo_delay_frames
            processed = output
        if self.flanger_enabled and len(processed):
            max_delay = max(2, round(self.sample_rate * 0.008))
            buffer = np.zeros((len(processed) + max_delay, 2), dtype=np.float64)
            buffer[max_delay:] = processed
            phases = np.arange(len(processed)) / self.sample_rate
            offsets = (
                np.sin(2 * np.pi * 0.35 * phases) * max_delay
                * self.flanger_depth * 0.45
            )
            delayed_indices = np.floor(max_delay + offsets).astype(np.intp)
            delayed = buffer[np.arange(len(processed)) + max_delay - delayed_indices]
            processed = processed * (1 - self.flanger_depth * 0.35) + delayed * (
                self.flanger_depth * 0.35
            )
        if self.reverb_enabled and len(processed):
            comb_delay = max(1, round(self.sample_rate * 0.055))
            if len(self._echo_buffer) < comb_delay:
                self._reset_echo_state()
            wet = np.zeros_like(processed)
            for index, frame in enumerate(processed):
                delayed = self._echo_buffer[self._echo_index % len(self._echo_buffer)]
                wet[index] = delayed
                self._echo_buffer[self._echo_index % len(self._echo_buffer)] = (
                    frame + delayed * 0.5
                )
                self._echo_index += 1
            processed = (
                processed * (1 - self.reverb_mix) + wet * self.reverb_mix
            )
        self.output_peak = (
            float(np.max(np.abs(processed))) if len(processed) else 0.0
        ) if np.isfinite(processed).all() else 0.0
        return processed * self.gain

    def _eq_bands(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        nyquist = self.sample_rate / 2
        low_cut = min(250.0, nyquist * 0.25)
        high_cut = min(4000.0, nyquist * 0.75)
        return (
            signal.butter(
                2, low_cut, btype="lowpass", fs=self.sample_rate, output="sos"
            ),
            signal.butter(
                2, (low_cut, high_cut), btype="bandpass",
                fs=self.sample_rate, output="sos",
            ),
            signal.butter(
                2, high_cut, btype="highpass", fs=self.sample_rate, output="sos"
            ),
        )

    def _filter_sections(self) -> np.ndarray:
        sections = []
        if self.highpass_hz:
            sections.append(
                signal.butter(
                    2, self.highpass_hz, btype="highpass",
                    fs=self.sample_rate, output="sos",
                )
            )
        if self.lowpass_hz:
            sections.append(
                signal.butter(
                    2, self.lowpass_hz, btype="lowpass",
                    fs=self.sample_rate, output="sos",
                )
            )
        return np.vstack(sections) if sections else np.empty((0, 6))

    def _reset_filter_state(self) -> None:
        self._filter_state = np.empty((0, 2), dtype=np.float64)
        self._eq_states = [
            np.empty((0, 2, 2), dtype=np.float64) for _ in range(3)
        ]

    def _reset_echo_state(self) -> None:
        self._echo_delay_frames = max(1, round(self.echo.delay_seconds * self.sample_rate))
        self._echo_buffer = np.zeros((self._echo_delay_frames, 2), dtype=np.float64)
        self._echo_index = 0

    def _reset_effect_state(self) -> None:
        self._reset_filter_state()
        self._reset_echo_state()

    @staticmethod
    def _validate_cue(index: int) -> None:
        if not 0 <= index < Deck.cue_count:
            raise ValueError("cue index must be between 0 and 3")


def equal_power_gains(crossfader: float) -> tuple[float, float]:
    """Return deck A/B gains for a -1..1 equal-power crossfader."""
    value = float(np.clip(crossfader, -1.0, 1.0))
    angle = (value + 1.0) * math.pi / 4.0
    return math.cos(angle), math.sin(angle)


def mix_stereo(
    deck_a: np.ndarray, deck_b: np.ndarray, crossfader: float = 0.0
) -> np.ndarray:
    """Pure equal-power mixer for two stereo blocks."""
    a = np.asarray(deck_a, dtype=np.float64)
    b = np.asarray(deck_b, dtype=np.float64)
    if a.ndim != 2 or a.shape[1] != 2 or b.ndim != 2 or b.shape[1] != 2:
        raise ValueError("deck audio must have shape (frames, 2)")
    frames = max(len(a), len(b))
    output = np.zeros((frames, 2), dtype=np.float64)
    a_gain, b_gain = equal_power_gains(crossfader)
    output[: len(a)] += a * a_gain
    output[: len(b)] += b * b_gain
    return output


def limit_master(audio: np.ndarray, ceiling: float = 0.98) -> np.ndarray:
    """Pure soft-knee peak limiter, transparent below eighty percent of ceiling."""
    if not 0 < ceiling <= 1:
        raise ValueError("ceiling must be in (0, 1]")
    data = np.asarray(audio, dtype=np.float64)
    threshold = ceiling * 0.8
    magnitude = np.abs(data)
    limited = np.empty_like(data)
    below = magnitude <= threshold
    limited[below] = data[below]
    excess = (magnitude[~below] - threshold) / (ceiling - threshold)
    limited[~below] = np.sign(data[~below]) * (
        threshold + (ceiling - threshold) * np.tanh(excess)
    )
    return limited


class DJEngine:
    """Coordinates two decks, output streaming, and master recording."""

    def __init__(self, sample_rate: int = 44100, blocksize: int = 1024):
        if blocksize <= 0:
            raise ValueError("blocksize must be positive")
        self.sample_rate = int(sample_rate)
        self.blocksize = int(blocksize)
        self.deck_a = Deck(self.sample_rate)
        self.deck_b = Deck(self.sample_rate)
        self.crossfader = 0.0
        self.master_ceiling = 0.98
        self.stream = None
        self.monitor_stream = None
        self.monitor_device = None
        self.monitor_a = False
        self.monitor_b = False
        self._monitor_blocks: deque[np.ndarray] = deque(maxlen=16)
        self._closed = False
        self._lock = threading.RLock()
        self._recording: list[np.ndarray] = []
        self._recording_path: Path | None = None
        self.master_peak = 0.0
        self.last_render = np.empty((0, 2), dtype=np.float32)

    @property
    def decks(self) -> tuple[Deck, Deck]:
        return self.deck_a, self.deck_b

    def set_crossfader(self, value: float) -> None:
        if not np.isfinite(value) or not -1 <= value <= 1:
            raise ValueError("crossfader must be between -1 and 1")
        with self._lock:
            self.crossfader = float(value)

    def set_master_ceiling(self, ceiling: float) -> None:
        if not np.isfinite(ceiling) or not 0 < ceiling <= 1:
            raise ValueError("ceiling must be in (0, 1]")
        with self._lock:
            self.master_ceiling = float(ceiling)

    def sync_decks(self, target_bpm: float | None = None) -> tuple[float, float]:
        bpm = target_bpm
        if bpm is None:
            bpm = self.deck_a.bpm
        return self.deck_a.sync_to_bpm(bpm), self.deck_b.sync_to_bpm(bpm)

    def render_frames(self, frames: int) -> np.ndarray:
        """Render, mix, limit, and optionally record a block without hardware."""
        if frames < 0:
            raise ValueError("frames cannot be negative")
        with self._lock:
            a = self.deck_a.render_frames(frames)
            b = self.deck_b.render_frames(frames)
            master = limit_master(mix_stereo(a, b, self.crossfader), self.master_ceiling)
            if self.monitor_stream is not None:
                monitor = np.zeros_like(master)
                if self.monitor_a:
                    monitor += a
                if self.monitor_b:
                    monitor += b
                self._monitor_blocks.append(
                    limit_master(monitor, self.master_ceiling).astype(
                        np.float32, copy=True
                    )
                )
            self.master_peak = (
                float(np.max(np.abs(master))) if len(master) else 0.0
            )
            self.last_render = master.astype(np.float32, copy=False)
            if self._recording_path is not None:
                self._recording.append(master.astype(np.float32, copy=True))
            return master

    def start(self, output_device=None, monitor_device=None) -> None:
        """Open and start a sounddevice callback output stream."""
        with self._lock:
            if self._closed:
                raise RuntimeError("engine is closed")
            if self.stream is not None:
                return
            import sounddevice as sd

            self.stream = sd.OutputStream(
                samplerate=self.sample_rate,
                channels=2,
                dtype="float32",
                blocksize=self.blocksize,
                device=output_device,
                callback=self._callback,
            )
            try:
                self.stream.start()
                if monitor_device is not None:
                    self.monitor_device = monitor_device
                    self.monitor_stream = sd.OutputStream(
                        samplerate=self.sample_rate,
                        channels=2,
                        dtype="float32",
                        blocksize=self.blocksize,
                        device=monitor_device,
                        callback=self._monitor_callback,
                    )
                    self.monitor_stream.start()
            except Exception:
                if self.monitor_stream is not None:
                    self.monitor_stream.close()
                    self.monitor_stream = None
                self.stream.close()
                self.stream = None
                raise

    def _callback(self, outdata, frames, _time, status) -> None:
        del status
        try:
            outdata[:] = self.render_frames(frames).astype(np.float32, copy=False)
        except Exception:
            outdata.fill(0)

    def _monitor_callback(self, outdata, frames, _time, status) -> None:
        del status
        try:
            if self._monitor_blocks:
                block = self._monitor_blocks.popleft()
                if len(block) >= frames:
                    outdata[:] = block[:frames]
                else:
                    outdata.fill(0)
                    outdata[:len(block)] = block
            else:
                outdata.fill(0)
        except Exception:
            outdata.fill(0)

    def start_recording(self, path: str | Path) -> None:
        with self._lock:
            if self._recording_path is not None:
                raise RuntimeError("recording is already active")
            self._recording_path = Path(path)
            self._recording.clear()

    def stop_recording(self) -> Path:
        with self._lock:
            path = self._recording_path
            chunks = list(self._recording)
            self._recording_path = None
            self._recording.clear()
        if path is None:
            raise RuntimeError("recording is not active")
        frames = np.concatenate(chunks) if chunks else np.empty((0, 2), dtype=np.float32)
        path.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(path), frames, self.sample_rate, subtype="PCM_16")
        return path

    def stop(self) -> None:
        """Stop and detach the output stream, while keeping decks reusable."""
        with self._lock:
            stream, self.stream = self.stream, None
            monitor_stream, self.monitor_stream = self.monitor_stream, None
            self.deck_a.pause()
            self.deck_b.pause()
        if stream is not None:
            try:
                stream.stop()
            finally:
                stream.close()
        if monitor_stream is not None:
            try:
                monitor_stream.stop()
            finally:
                monitor_stream.close()
        self._monitor_blocks.clear()

    def close(self) -> None:
        """Stop streaming and finish any active master recording."""
        self.stop()
        if self._recording_path is not None:
            self.stop_recording()
        self._closed = True

