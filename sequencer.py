import ctypes
import os

import numpy as np

from built_in_sounds import SAMPLE_RATE


STEPS_PER_BAR = 16
MIN_BPM = 40
MAX_BPM = 240
MAX_BARS = 32
MAX_PATTERNS = 8
MAX_SAMPLE_SECONDS = 5
MAX_SAMPLE_FRAMES = SAMPLE_RATE * MAX_SAMPLE_SECONDS

SEQUENCER_SOUNDS = (
    ("A", "Kick", "01_Kick.wav"),
    ("Z", "Snare", "02_Snare.wav"),
    ("E", "Hat fermé", "03_Hat_Ferme.wav"),
    ("R", "Hat ouvert", "04_Hat_Ouvert.wav"),
    ("T", "Clap", "05_Clap.wav"),
    ("Q", "Basse C1", "06_Bass_C1.wav"),
    ("S", "Basse C2", "07_Bass_C2.wav"),
    ("D", "Lead C4", "08_Lead_C4.wav"),
    ("F", "Riser", "09_Riser.wav"),
)
SEQUENCER_KEYS_BY_LAYOUT = {
    "azerty": ("A", "Z", "E", "R", "T", "Q", "S", "D", "F"),
    "qwerty": ("Q", "W", "E", "R", "T", "A", "S", "D", "F"),
}


def detect_sequencer_keyboard_layout():
    if os.name != "nt":
        return "azerty"

    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        keyboard_layout = user32.GetKeyboardLayout(0)
        virtual_key_q = ord("Q")
        character = user32.MapVirtualKeyExW(virtual_key_q, 2, keyboard_layout)
        mapped_character = chr(character & 0xFFFF).lower()
        if mapped_character == "a":
            return "azerty"
        if mapped_character == "q":
            return "qwerty"
        return "azerty"
    except (AttributeError, OSError, TypeError, ValueError):
        return "azerty"


def sequencer_keys(layout):
    return SEQUENCER_KEYS_BY_LAYOUT.get(layout, SEQUENCER_KEYS_BY_LAYOUT["azerty"])


class StepSequencer:
    def __init__(self, bars=4):
        self.bars = 0
        self._steps = []
        self.set_bars(bars)

    def set_bars(self, bars):
        bars = int(bars)
        if not 1 <= bars <= MAX_BARS:
            raise ValueError(f"Le nombre de mesures doit être compris entre 1 et {MAX_BARS}.")
        if bars > self.bars:
            self._steps.extend(
                [
                    [[False] * STEPS_PER_BAR for _ in SEQUENCER_SOUNDS]
                    for _ in range(bars - self.bars)
                ]
            )
        elif bars < self.bars:
            del self._steps[bars:]
        self.bars = bars

    def is_active(self, bar, sound_index, step):
        return self._steps[bar][sound_index][step]

    def toggle(self, bar, sound_index, step):
        self._steps[bar][sound_index][step] = not self._steps[bar][sound_index][step]
        return self._steps[bar][sound_index][step]

    def clear(self):
        for bar in self._steps:
            for sound in bar:
                sound[:] = [False] * STEPS_PER_BAR

    def is_empty(self):
        return not any(
            active
            for bar in self._steps
            for sound in bar
            for active in sound
        )

    def to_dict(self):
        return {
            "bars": self.bars,
            "steps": [
                [[bool(active) for active in sound] for sound in bar]
                for bar in self._steps
            ],
        }

    @classmethod
    def from_dict(cls, data, default_bars=4):
        if not isinstance(data, dict):
            return cls(bars=default_bars)
        try:
            sequencer = cls(bars=int(data.get("bars", default_bars)))
        except (TypeError, ValueError):
            sequencer = cls(bars=default_bars)

        saved_steps = data.get("steps", [])
        if not isinstance(saved_steps, list):
            return sequencer
        for bar_index in range(min(sequencer.bars, len(saved_steps))):
            bar = saved_steps[bar_index]
            if not isinstance(bar, list):
                continue
            for sound_index in range(min(len(SEQUENCER_SOUNDS), len(bar))):
                row = bar[sound_index]
                if not isinstance(row, list):
                    continue
                for step in range(min(STEPS_PER_BAR, len(row))):
                    sequencer._steps[bar_index][sound_index][step] = bool(row[step])
        return sequencer

    def render(self, samples_by_file, bpm, pad_gains=None, pad_pitch_semitones=None):
        bpm = float(bpm)
        if not MIN_BPM <= bpm <= MAX_BPM:
            raise ValueError(f"Le tempo doit être compris entre {MIN_BPM} et {MAX_BPM} BPM.")

        for _, _, filename in SEQUENCER_SOUNDS:
            if filename not in samples_by_file:
                raise ValueError(f"Échantillon manquant : {filename}")

        pad_gains = pad_gains if pad_gains is not None else [1.0] * len(SEQUENCER_SOUNDS)
        pad_pitch_semitones = (
            pad_pitch_semitones
            if pad_pitch_semitones is not None
            else [0.0] * len(SEQUENCER_SOUNDS)
        )
        if len(pad_gains) != len(SEQUENCER_SOUNDS) or len(pad_pitch_semitones) != len(SEQUENCER_SOUNDS):
            raise ValueError("Chaque piste doit avoir un réglage de volume et de hauteur.")

        processed_samples = []
        for sound_index, (_, _, filename) in enumerate(SEQUENCER_SOUNDS):
            sample = np.asarray(samples_by_file[filename], dtype=np.float32)
            if sample.ndim != 1:
                raise ValueError(f"L'échantillon {filename} doit être mono.")
            if len(sample) > MAX_SAMPLE_FRAMES:
                sample = sample[:MAX_SAMPLE_FRAMES]

            semitones = float(pad_pitch_semitones[sound_index])
            if not -12 <= semitones <= 12:
                raise ValueError("La hauteur doit être comprise entre -12 et +12 demi-tons.")
            if semitones and len(sample):
                rate = 2 ** (semitones / 12)
                output_frames = min(MAX_SAMPLE_FRAMES, max(1, round(len(sample) / rate)))
                positions = np.arange(output_frames, dtype=np.float32) * rate
                sample = np.interp(
                    positions,
                    np.arange(len(sample), dtype=np.float32),
                    sample,
                ).astype(np.float32)

            gain = float(pad_gains[sound_index])
            if not 0 <= gain <= 2:
                raise ValueError("Le volume de chaque piste doit être compris entre 0 et 200 %.")
            if gain != 1:
                sample = sample * gain
            processed_samples.append(sample)

        step_duration = SAMPLE_RATE * 60 / (bpm * 4)
        total_steps = self.bars * STEPS_PER_BAR
        events = []
        output_length = round(total_steps * step_duration)

        for bar_index, bar in enumerate(self._steps):
            for sound_index, sample in enumerate(processed_samples):
                for step_index, active in enumerate(bar[sound_index]):
                    if not active:
                        continue
                    timeline_step = bar_index * STEPS_PER_BAR + step_index
                    start = round(timeline_step * step_duration)
                    events.append((start, sample))
                    output_length = max(output_length, start + len(sample))

        output = np.zeros(output_length, dtype=np.float32)
        for start, sample in events:
            output[start:start + len(sample)] += sample

        peak = float(np.max(np.abs(output))) if len(output) else 0.0
        if peak > 0.95:
            output *= 0.95 / peak
        return output


class SequencerPattern(StepSequencer):
    def __init__(self, name="Pattern 1", bars=4, pattern_id="pattern-1"):
        super().__init__(bars=bars)
        self.name = str(name).strip() or "Pattern sans nom"
        self.pattern_id = str(pattern_id)

    def duplicate(self, pattern_id, name):
        copy = SequencerPattern(name=name, bars=self.bars, pattern_id=pattern_id)
        copy._steps = [
            [list(sound) for sound in bar]
            for bar in self._steps
        ]
        return copy

    def to_dict(self):
        data = super().to_dict()
        data.update({"id": self.pattern_id, "name": self.name})
        return data

    @classmethod
    def from_dict(cls, data, default_id="pattern-1"):
        sequencer = StepSequencer.from_dict(data)
        pattern = cls(
            name=data.get("name", "Pattern 1") if isinstance(data, dict) else "Pattern 1",
            bars=sequencer.bars,
            pattern_id=data.get("id", default_id) if isinstance(data, dict) else default_id,
        )
        pattern._steps = sequencer._steps
        return pattern


class TrackArrangement:
    def __init__(self, default_bars=4, pattern=None):
        self.patterns = [
            pattern
            if isinstance(pattern, SequencerPattern)
            else SequencerPattern("Pattern 1", default_bars)
        ]
        self.clip_ids = [self.patterns[0].pattern_id]
        self._next_pattern_number = 2

    def _new_pattern_id(self):
        existing_ids = {pattern.pattern_id for pattern in self.patterns}
        while True:
            candidate = f"pattern-{self._next_pattern_number}"
            self._next_pattern_number += 1
            if candidate not in existing_ids:
                return candidate

    def get_pattern(self, pattern_id):
        return next(
            (pattern for pattern in self.patterns if pattern.pattern_id == pattern_id),
            None,
        )

    def create_pattern(self, name, bars=4, source=None):
        if len(self.patterns) >= MAX_PATTERNS:
            raise ValueError(f"Un projet peut contenir au maximum {MAX_PATTERNS} patterns.")
        pattern_id = self._new_pattern_id()
        if source is None:
            pattern = SequencerPattern(name, bars=bars, pattern_id=pattern_id)
        elif isinstance(source, SequencerPattern):
            pattern = source.duplicate(pattern_id, name)
        else:
            raise TypeError("Le pattern source est invalide.")
        self.patterns.append(pattern)
        return pattern

    def rename_pattern(self, pattern_id, name):
        pattern = self.get_pattern(pattern_id)
        if pattern is None:
            raise ValueError("Pattern introuvable.")
        name = str(name).strip()
        if not name:
            raise ValueError("Le nom du pattern ne peut pas être vide.")
        pattern.name = name
        return pattern

    def remove_pattern(self, pattern_id):
        if len(self.patterns) == 1:
            raise ValueError("Le projet doit conserver au moins un pattern.")
        pattern = self.get_pattern(pattern_id)
        if pattern is None:
            raise ValueError("Pattern introuvable.")
        self.patterns.remove(pattern)
        self.clip_ids[:] = [clip_id for clip_id in self.clip_ids if clip_id != pattern_id]
        if not self.clip_ids:
            self.clip_ids.append(self.patterns[0].pattern_id)
        return pattern

    def add_clip(self, pattern_id, index=None):
        if self.get_pattern(pattern_id) is None:
            raise ValueError("Pattern introuvable.")
        if index is None:
            self.clip_ids.append(pattern_id)
        else:
            self.clip_ids.insert(max(0, min(int(index), len(self.clip_ids))), pattern_id)

    def remove_clip(self, index):
        if not self.clip_ids:
            raise ValueError("La timeline est vide.")
        index = int(index)
        if not 0 <= index < len(self.clip_ids):
            raise IndexError("Bloc introuvable.")
        return self.clip_ids.pop(index)

    def move_clip(self, index, direction):
        index = int(index)
        destination = index + int(direction)
        if not 0 <= index < len(self.clip_ids) or not 0 <= destination < len(self.clip_ids):
            return False
        self.clip_ids[index], self.clip_ids[destination] = (
            self.clip_ids[destination],
            self.clip_ids[index],
        )
        return True

    def is_empty(self):
        return not self.clip_ids or all(
            self.get_pattern(pattern_id).is_empty()
            for pattern_id in self.clip_ids
            if self.get_pattern(pattern_id) is not None
        )

    def duration_seconds(self, bpm):
        bpm = float(bpm)
        if not MIN_BPM <= bpm <= MAX_BPM:
            raise ValueError(f"Le tempo doit être compris entre {MIN_BPM} et {MAX_BPM} BPM.")
        return sum(
            self.get_pattern(pattern_id).bars * 4 * 60 / bpm
            for pattern_id in self.clip_ids
            if self.get_pattern(pattern_id) is not None
        )

    def render(self, samples_by_file, bpm, pad_gains=None, pad_pitch_semitones=None):
        if not self.clip_ids:
            raise ValueError("Ajoute au moins un pattern à la timeline.")
        bpm = float(bpm)
        step_duration = 60 / bpm / 4
        events = []
        timeline_frames = 0
        output_length = 0

        for pattern_id in self.clip_ids:
            pattern = self.get_pattern(pattern_id)
            if pattern is None:
                raise ValueError(f"Pattern introuvable dans la timeline : {pattern_id}")
            clip = pattern.render(
                samples_by_file,
                bpm,
                pad_gains,
                pad_pitch_semitones,
            )
            events.append((timeline_frames, clip))
            timeline_frames += round(pattern.bars * STEPS_PER_BAR * step_duration * SAMPLE_RATE)
            output_length = max(
                output_length,
                timeline_frames,
                events[-1][0] + len(clip),
            )

        output = np.zeros(output_length, dtype=np.float32)
        for start, clip in events:
            output[start:start + len(clip)] += clip

        peak = float(np.max(np.abs(output))) if len(output) else 0.0
        if peak > 0.95:
            output *= 0.95 / peak
        return output

    def to_dict(self):
        return {
            "patterns": [pattern.to_dict() for pattern in self.patterns],
            "clips": list(self.clip_ids),
        }

    @classmethod
    def from_dict(cls, data, default_bars=4):
        if not isinstance(data, dict):
            return cls(default_bars=default_bars)

        saved_patterns = data.get("patterns", [])
        if not isinstance(saved_patterns, list) or not saved_patterns:
            return cls(default_bars=default_bars)

        patterns = []
        used_ids = set()
        for index, pattern_data in enumerate(saved_patterns[:MAX_PATTERNS]):
            pattern = SequencerPattern.from_dict(pattern_data, f"pattern-{index + 1}")
            if pattern.pattern_id in used_ids:
                pattern.pattern_id = f"pattern-{index + 1}"
            used_ids.add(pattern.pattern_id)
            patterns.append(pattern)

        project = cls(pattern=patterns[0])
        project.patterns = patterns
        saved_clips = data.get("clips", [])
        project.clip_ids = (
            [pattern_id for pattern_id in saved_clips if pattern_id in used_ids]
            if isinstance(saved_clips, list)
            else []
        )
        if not project.clip_ids:
            project.clip_ids = [patterns[0].pattern_id]
        project._next_pattern_number = len(patterns) + 1
        return project
