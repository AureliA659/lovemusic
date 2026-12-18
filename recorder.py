"""
Module d'enregistrement audio en temps réel
"""
import numpy as np
import sounddevice as sd
import soundfile as sf
import threading
from pathlib import Path
from datetime import datetime


class AudioRecorder:
    """Enregistre l'audio en temps réel"""
    def __init__(self, sample_rate=44100, channels=1):
        self.sample_rate = sample_rate
        self.channels = channels
        self.recording = False
        self.stream = None
        self.frames = []
        self.lock = threading.Lock()
        self.max_recording_frames = None
        self.recorded_frames = 0
        self.max_duration_reached = False
    
    def start_recording(self, max_duration_seconds=None):
        """Démarre l'enregistrement"""
        if self.recording:
            return False
        
        self.recording = True
        self.frames = []
        self.recorded_frames = 0
        self.max_duration_reached = False
        self.max_recording_frames = (
            int(self.sample_rate * max_duration_seconds)
            if max_duration_seconds is not None
            else None
        )
        if self.max_recording_frames is not None and self.max_recording_frames <= 0:
            self.recording = False
            raise ValueError("La durée maximale d'enregistrement doit être positive.")
        
        def audio_callback(indata, frames, time_info, status):
            if status:
                pass  # Ignorer les erreurs de stream
            
            with self.lock:
                if self.max_recording_frames is None:
                    captured = indata
                else:
                    remaining = self.max_recording_frames - self.recorded_frames
                    if remaining <= 0:
                        self.max_duration_reached = True
                        return
                    captured = indata[:remaining]
                self.frames.append(captured.copy())
                self.recorded_frames += len(captured)
                if (
                    self.max_recording_frames is not None
                    and self.recorded_frames >= self.max_recording_frames
                ):
                    self.max_duration_reached = True
        
        try:
            self.stream = sd.InputStream(
                samplerate=self.sample_rate,
                channels=self.channels,
                dtype="float32",
                blocksize=1024,
                callback=audio_callback
            )
            self.stream.start()
            return True
        except Exception as e:
            self.recording = False
            raise RuntimeError(f"Erreur démarrage enregistrement: {e}")
    
    def stop_recording(self):
        """Arrête l'enregistrement"""
        if not self.recording:
            return False
        
        self.recording = False
        
        if self.stream is not None:
            self.stream.stop()
            self.stream.close()
            self.stream = None
        
        return True
    
    def save_recording(self, output_path=None):
        """Sauvegarde l'enregistrement dans un fichier"""
        if not self.frames:
            raise RuntimeError("Aucune donnée enregistrée")
        
        if output_path is None:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            output_path = Path("downloads/edited") / f"recording_{timestamp}.wav"
        else:
            output_path = Path(output_path)
        
        output_path.parent.mkdir(parents=True, exist_ok=True)
        
        # Combine all frames
        with self.lock:
            audio_data = np.concatenate(self.frames, axis=0)
        
        # Normalize audio
        max_val = np.max(np.abs(audio_data))
        if max_val > 1.0:
            audio_data = audio_data / max_val * 0.95
        
        # Save to file
        sf.write(str(output_path), audio_data, self.sample_rate)
        return output_path
    
    def get_recording_duration(self):
        """Retourne la durée de l'enregistrement en secondes"""
        with self.lock:
            total_frames = sum(len(frame) for frame in self.frames)
        return total_frames / self.sample_rate
    
    def clear_recording(self):
        """Efface les données enregistrées"""
        with self.lock:
            self.frames = []
            self.recorded_frames = 0
            self.max_duration_reached = False
