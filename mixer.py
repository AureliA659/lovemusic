"""
Module mixer pour gérer plusieurs channels et leur mixage
"""
import numpy as np
from dataclasses import dataclass
from typing import Optional, Callable


@dataclass
class ChannelConfig:
    """Configuration d'un channel"""
    name: str
    volume: float = 0.8  # 0-1
    pan: float = 0.5     # 0-1 (0=left, 1=right)
    muted: bool = False
    solo: bool = False
    bass: float = 0.0    # -12 to +12 dB
    mid: float = 0.0     # -12 to +12 dB
    treble: float = 0.0  # -12 to +12 dB


class Channel:
    """Un channel de mixer"""
    def __init__(self, name: str, sample_rate: int = 44100):
        self.name = name
        self.sample_rate = sample_rate
        self.config = ChannelConfig(name)
        self.samples = np.zeros(1024)  # Buffer par défaut
        self.peak_level = 0.0
        self.rms_level = 0.0
    
    def set_volume(self, volume: float):
        """Set volume (0-1)"""
        self.config.volume = max(0, min(1, volume))
    
    def set_pan(self, pan: float):
        """Set pan (0=left, 1=right)"""
        self.config.pan = max(0, min(1, pan))
    
    def set_muted(self, muted: bool):
        self.config.muted = muted
    
    def set_solo(self, solo: bool):
        self.config.solo = solo
    
    def set_eq(self, bass: float, mid: float, treble: float):
        """Set EQ (-12 to +12 dB)"""
        self.config.bass = max(-12, min(12, bass))
        self.config.mid = max(-12, min(12, mid))
        self.config.treble = max(-12, min(12, treble))
    
    def update_input(self, samples: np.ndarray):
        """Met à jour les samples d'entrée"""
        self.samples = samples.copy() if isinstance(samples, np.ndarray) else np.zeros(len(samples))
        
        # Calcule les niveaux
        if len(self.samples) > 0:
            self.peak_level = np.max(np.abs(self.samples))
            self.rms_level = np.sqrt(np.mean(self.samples ** 2))
    
    def process(self) -> np.ndarray:
        """Traite les samples avec volume, pan, et mute"""
        if self.config.muted:
            return np.zeros_like(self.samples)
        
        processed = self.samples.copy()
        
        # Applique le volume
        processed = processed * self.config.volume
        
        # Applique le pan (simple stereo panning)
        # Note: Pour l'instant c'est mono, on prépare juste la logique
        
        return processed


class Mixer:
    """Mixer audio multi-channel"""
    def __init__(self, sample_rate: int = 44100, num_channels: int = 8):
        self.sample_rate = sample_rate
        self.channels = [
            Channel(f"Channel {i+1}", sample_rate) 
            for i in range(num_channels)
        ]
        self.master_volume = 0.8
        self.master_peak = 0.0
        self.master_rms = 0.0
    
    def get_channel(self, index: int) -> Optional[Channel]:
        """Récupère un channel"""
        if 0 <= index < len(self.channels):
            return self.channels[index]
        return None
    
    def get_channels(self):
        """Récupère tous les channels"""
        return self.channels
    
    def set_channel_input(self, index: int, samples: np.ndarray):
        """Met à jour l'entrée d'un channel"""
        if channel := self.get_channel(index):
            channel.update_input(samples)
    
    def set_master_volume(self, volume: float):
        """Set master volume (0-1)"""
        self.master_volume = max(0, min(1, volume))
    
    def mix(self) -> np.ndarray:
        """Mixe tous les channels"""
        # Détermine si un channel est en solo
        solo_channels = [ch for ch in self.channels if ch.config.solo]
        
        mixed = np.zeros_like(self.channels[0].samples) if self.channels else np.zeros(1024)
        
        for channel in self.channels:
            processed = channel.process()
            
            # Si y'a un solo, play que les channels en solo
            if solo_channels:
                if channel in solo_channels:
                    mixed += processed
            else:
                mixed += processed
        
        # Applique le master volume
        mixed = mixed * self.master_volume
        
        # Calcule les niveaux du master
        if len(mixed) > 0:
            self.master_peak = np.max(np.abs(mixed))
            self.master_rms = np.sqrt(np.mean(mixed ** 2))
        
        # Soft clipping pour éviter la distortion
        if self.master_peak > 1.0:
            mixed = np.tanh(mixed * 1.5) / 1.5
        
        return mixed
    
    def reset(self):
        """Reset tous les channels"""
        for channel in self.channels:
            channel.set_volume(0.8)
            channel.set_pan(0.5)
            channel.set_muted(False)
            channel.set_solo(False)
            channel.set_eq(0, 0, 0)
