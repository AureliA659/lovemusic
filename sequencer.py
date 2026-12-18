import numpy as np

from built_in_sounds import SAMPLE_RATE


STEPS_PER_BAR = 16
MIN_BPM = 40
MAX_BPM = 240
MAX_BARS = 32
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
