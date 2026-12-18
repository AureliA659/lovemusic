from pathlib import Path

import numpy as np
import soundfile as sf


SAMPLE_RATE = 44100
BUILT_IN_DIR = Path("downloads") / "base_sounds"


def _fade(values, attack=0.01, release=0.08):
    values = np.asarray(values, dtype=np.float32)
    attack_samples = min(len(values), int(SAMPLE_RATE * attack))
    release_samples = min(len(values), int(SAMPLE_RATE * release))

    if attack_samples:
        values[:attack_samples] *= np.linspace(0.0, 1.0, attack_samples, dtype=np.float32)
    if release_samples:
        values[-release_samples:] *= np.linspace(1.0, 0.0, release_samples, dtype=np.float32)
    return values


def _kick(duration=0.5):
    t = np.linspace(0, duration, int(SAMPLE_RATE * duration), endpoint=False)
    frequency = 150 * np.exp(-t * 14) + 45
    phase = 2 * np.pi * np.cumsum(frequency) / SAMPLE_RATE
    signal = np.sin(phase) * np.exp(-t * 10)
    signal += 0.18 * np.sin(2 * np.pi * 45 * t) * np.exp(-t * 16)
    return _fade(signal, 0.002, 0.12)


def _snare(duration=0.35):
    t = np.linspace(0, duration, int(SAMPLE_RATE * duration), endpoint=False)
    rng = np.random.default_rng(2205)
    noise = rng.normal(0, 1, len(t))
    tone = np.sin(2 * np.pi * 185 * t)
    signal = noise * np.exp(-t * 14) * 0.75 + tone * np.exp(-t * 18) * 0.35
    return _fade(signal, 0.002, 0.09)


def _hat(duration=0.18, open_hat=False):
    t = np.linspace(0, duration, int(SAMPLE_RATE * duration), endpoint=False)
    rng = np.random.default_rng(404 if open_hat else 808)
    noise = rng.normal(0, 1, len(t))
    decay = 7 if open_hat else 32
    signal = noise * np.exp(-t * decay)
    return _fade(signal, 0.001, 0.05 if open_hat else 0.015)


def _clap(duration=0.42):
    t = np.linspace(0, duration, int(SAMPLE_RATE * duration), endpoint=False)
    rng = np.random.default_rng(303)
    noise = rng.normal(0, 1, len(t))
    envelope = np.zeros_like(t)
    for start, width in ((0.00, 0.022), (0.035, 0.022), (0.070, 0.022)):
        envelope += np.exp(-np.maximum(t - start, 0) * (1 / width))
    signal = noise * envelope * np.exp(-t * 7)
    return _fade(signal, 0.001, 0.08)


def _tone(frequency, duration=1.0, kind="saw"):
    t = np.linspace(0, duration, int(SAMPLE_RATE * duration), endpoint=False)
    phase = 2 * np.pi * frequency * t
    if kind == "sine":
        signal = np.sin(phase)
    elif kind == "square":
        signal = np.sign(np.sin(phase))
    else:
        signal = 2 * ((phase / (2 * np.pi)) % 1) - 1

    envelope = np.minimum(t / 0.03, 1) * np.exp(-np.maximum(t - 0.08, 0) * 2.5)
    return _fade(signal * envelope, 0.002, 0.12)


def _riser(duration=2.0):
    t = np.linspace(0, duration, int(SAMPLE_RATE * duration), endpoint=False)
    frequency = 80 + 900 * (t / duration) ** 2
    phase = 2 * np.pi * np.cumsum(frequency) / SAMPLE_RATE
    rng = np.random.default_rng(909)
    noise = rng.normal(0, 1, len(t))
    signal = np.sin(phase) * 0.45 + noise * (t / duration) * 0.18
    return _fade(signal, 0.03, 0.08)


def ensure_base_sounds():
    BUILT_IN_DIR.mkdir(parents=True, exist_ok=True)
    sounds = {
        "01_Kick.wav": _kick(),
        "02_Snare.wav": _snare(),
        "03_Hat_Ferme.wav": _hat(),
        "04_Hat_Ouvert.wav": _hat(open_hat=True),
        "05_Clap.wav": _clap(),
        "06_Bass_C1.wav": _tone(32.70, 1.2, "square"),
        "07_Bass_C2.wav": _tone(65.41, 1.2, "saw"),
        "08_Lead_C4.wav": _tone(261.63, 1.0, "square"),
        "09_Riser.wav": _riser(),
    }

    for name, samples in sounds.items():
        path = BUILT_IN_DIR / name
        if not path.exists():
            peak = float(np.max(np.abs(samples))) if len(samples) else 1.0
            samples = samples / max(peak, 1.0)
            sf.write(path, samples, SAMPLE_RATE)

    return sorted(BUILT_IN_DIR.glob("*.wav"))
