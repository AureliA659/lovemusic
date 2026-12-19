import json
from pathlib import Path
from typing import Callable

try:
    import mido
except ImportError:
    mido = None


MidiCallback = Callable[[str, float], None]


class MidiManager:
    def __init__(self, mapping_path, callback: MidiCallback):
        self.mapping_path = Path(mapping_path)
        self.callback = callback
        self.port = None
        self.mapping: dict[str, str] = {}
        self.learning_action: str | None = None
        self.load_mapping()

    @staticmethod
    def available() -> bool:
        return mido is not None

    @classmethod
    def input_names(cls) -> list[str]:
        return list(mido.get_input_names()) if mido is not None else []

    def load_mapping(self) -> None:
        if not self.mapping_path.exists():
            return
        try:
            saved = json.loads(self.mapping_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(saved, dict):
            self.mapping = {
                str(source): str(action)
                for source, action in saved.items()
                if source and action
            }

    def save_mapping(self) -> None:
        self.mapping_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.mapping_path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(self.mapping, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(self.mapping_path)

    def start(self, port_name: str | None = None) -> bool:
        if mido is None:
            raise RuntimeError(
                "Le support MIDI nécessite les paquets mido et python-rtmidi."
            )
        if self.port is not None:
            self.stop()
        names = self.input_names()
        if not names:
            raise RuntimeError("Aucun contrôleur MIDI d'entrée n'a été détecté.")
        selected = port_name if port_name in names else names[0]
        self.port = mido.open_input(selected, callback=self.handle_message)
        return True

    def stop(self) -> None:
        if self.port is not None:
            self.port.close()
            self.port = None

    def learn(self, action: str) -> None:
        if not str(action).strip():
            raise ValueError("L'action MIDI est obligatoire.")
        self.learning_action = action

    def cancel_learning(self) -> None:
        self.learning_action = None

    def clear_action(self, action: str) -> None:
        for source, mapped_action in list(self.mapping.items()):
            if mapped_action == action:
                del self.mapping[source]
        self.save_mapping()

    @staticmethod
    def message_id(message) -> str:
        if message.type == "control_change":
            return f"cc:{message.channel}:{message.control}"
        if message.type in ("note_on", "note_off"):
            return f"note:{message.channel}:{message.note}"
        return ""

    def handle_message(self, message) -> None:
        source = self.message_id(message)
        if not source:
            return
        if self.learning_action is not None and (
            message.type == "control_change"
            or (message.type == "note_on" and message.velocity > 0)
        ):
            self.mapping[source] = self.learning_action
            self.save_mapping()
            self.learning_action = None
            return

        action = self.mapping.get(source)
        if action is None:
            return
        if message.type == "control_change":
            value = message.value / 127.0
        elif message.type == "note_on" and message.velocity > 0:
            value = 1.0
        elif message.type == "note_off" or (
            message.type == "note_on" and message.velocity == 0
        ):
            value = 0.0
        else:
            return
        self.callback(action, value)
