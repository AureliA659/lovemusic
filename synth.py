"""
Module de synthèse audio pour création de sons techno
"""
import numpy as np
from enum import Enum


class OscillatorType(Enum):
    SINE = "sine"
    SQUARE = "square"
    SAWTOOTH = "sawtooth"
    TRIANGLE = "triangle"


class ADSR:
    """Envelope ADSR (Attack, Decay, Sustain, Release)"""
    def __init__(self, attack=0.01, decay=0.1, sustain=0.7, release=0.2, sample_rate=44100):
        self.attack = attack
        self.decay = decay
        self.sustain = sustain
        self.release_duration = release
        self.sample_rate = sample_rate
        self.is_pressed = False
        self.time_since_press = 0
        self.time_since_release = 0
    
    def press(self):
        self.is_pressed = True
        self.time_since_press = 0
        self.time_since_release = 0
    
    def release(self):
        self.is_pressed = False
        self.time_since_release = 0
    
    def get_value(self, sample_index):
        """Retourne la valeur ADSR pour un sample donné"""
        if self.is_pressed:
            time = sample_index / self.sample_rate
            
            if time < self.attack:
                # Attack phase
                return time / self.attack
            elif time < self.attack + self.decay:
                # Decay phase
                decay_time = time - self.attack
                return 1 - (1 - self.sustain) * (decay_time / self.decay)
            else:
                # Sustain phase
                return self.sustain
        else:
            time = self.time_since_release / self.sample_rate
            if time < self.release_duration:
                value = self.sustain * (1 - time / self.release_duration)
                self.time_since_release += 1
                return value
            else:
                return 0
        
        return 0


class Oscillator:
    """Oscillateur pour générer des ondes"""
    def __init__(self, sample_rate=44100, osc_type=OscillatorType.SINE):
        self.sample_rate = sample_rate
        self.osc_type = osc_type
        self.frequency = 440
        self.phase = 0
        self.amplitude = 1.0
    
    def set_frequency(self, frequency):
        self.frequency = max(20, min(20000, frequency))
    
    def set_amplitude(self, amplitude):
        self.amplitude = max(0, min(1, amplitude))
    
    def set_type(self, osc_type):
        self.osc_type = osc_type
    
    def generate(self, num_samples):
        """Génère des samples audio"""
        t = np.arange(num_samples) / self.sample_rate
        phase_increment = 2 * np.pi * self.frequency / self.sample_rate
        phases = (self.phase + np.cumsum(np.full(num_samples, phase_increment))) % (2 * np.pi)
        
        if self.osc_type == OscillatorType.SINE:
            signal = np.sin(phases)
        elif self.osc_type == OscillatorType.SQUARE:
            signal = np.where(np.sin(phases) > 0, 1, -1)
        elif self.osc_type == OscillatorType.SAWTOOTH:
            signal = 2 * (phases / (2 * np.pi) - np.floor(phases / (2 * np.pi) + 0.5))
        elif self.osc_type == OscillatorType.TRIANGLE:
            normalized = phases / (2 * np.pi)
            signal = np.where(normalized < 0.5, 4 * normalized - 1, 3 - 4 * normalized)
        
        self.phase = phases[-1] if len(phases) > 0 else self.phase
        return signal * self.amplitude


class Filter:
    """Filtre simple (Low-Pass, High-Pass, Band-Pass)"""
    def __init__(self, sample_rate=44100):
        self.sample_rate = sample_rate
        self.cutoff = 5000
        self.resonance = 1.0
        self.filter_type = "lowpass"
        self.buffer = np.zeros(3)
    
    def set_cutoff(self, cutoff):
        self.cutoff = max(20, min(20000, cutoff))
    
    def set_resonance(self, resonance):
        self.resonance = max(0.1, min(10, resonance))
    
    def apply(self, signal):
        """Applique un filtre simple à passe-bas"""
        # Simple one-pole low-pass filter
        alpha = 2 * np.pi * self.cutoff / self.sample_rate
        filtered = np.zeros_like(signal)
        y = self.buffer[0]
        
        for i, x in enumerate(signal):
            y = alpha * x + (1 - alpha) * y
            filtered[i] = y
        
        self.buffer[0] = y
        return filtered


class SynthVoice:
    """Voix de synthétiseur (oscillateur + envelope + filtre)"""
    def __init__(self, sample_rate=44100):
        self.sample_rate = sample_rate
        self.oscillator = Oscillator(sample_rate)
        self.adsr = ADSR(sample_rate=sample_rate)
        self.filter = Filter(sample_rate)
        self.active = False
    
    def note_on(self, frequency, velocity=1.0):
        self.oscillator.set_frequency(frequency)
        self.oscillator.set_amplitude(velocity)
        self.adsr.press()
        self.active = True
    
    def note_off(self):
        self.adsr.release()
    
    def generate(self, num_samples):
        """Génère les samples pour cette voix"""
        if not self.active:
            return np.zeros(num_samples)
        
        # Génère l'oscillateur
        signal = self.oscillator.generate(num_samples)
        
        # Applique l'envelope ADSR
        envelope = np.array([self.adsr.get_value(i) for i in range(num_samples)])
        signal = signal * envelope
        
        # Applique le filtre
        signal = self.filter.apply(signal)
        
        # Marquer comme inactif si l'envelope est à 0
        if np.max(np.abs(envelope)) < 0.001:
            self.active = False
        
        return signal


class Synth:
    """Synthétiseur polyphonique"""
    def __init__(self, num_voices=4, sample_rate=44100):
        self.sample_rate = sample_rate
        self.voices = [SynthVoice(sample_rate) for _ in range(num_voices)]
        self.voice_index = 0
    
    def note_on(self, frequency, velocity=1.0):
        """Déclenche une note"""
        # Trouve une voix inactive ou prend la suivante
        for voice in self.voices:
            if not voice.active:
                voice.note_on(frequency, velocity)
                return
        
        # Si toutes les voix sont actives, prend la prochaine en rotation
        self.voice_index = (self.voice_index + 1) % len(self.voices)
        self.voices[self.voice_index].note_on(frequency, velocity)
    
    def note_off(self, frequency=None):
        """Arrête une note"""
        for voice in self.voices:
            voice.note_off()
    
    def set_filter_cutoff(self, cutoff):
        for voice in self.voices:
            voice.filter.set_cutoff(cutoff)
    
    def generate(self, num_samples):
        """Génère les samples en mixant toutes les voix"""
        mixed = np.zeros(num_samples)
        for voice in self.voices:
            mixed += voice.generate(num_samples)
        
        # Normalise pour éviter les clipping
        max_val = np.max(np.abs(mixed))
        if max_val > 1.0:
            mixed = mixed / max_val * 0.95
        
        return mixed
