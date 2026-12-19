import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from midi_manager import MidiManager


class MidiManagerTests(unittest.TestCase):
    def test_learning_and_dispatch_are_persisted(self):
        with tempfile.TemporaryDirectory() as directory:
            received = []
            manager = MidiManager(
                Path(directory) / "midi.json",
                lambda action, value: received.append((action, value)),
            )
            manager.learn("deck_a.play")
            manager.handle_message(SimpleNamespace(
                type="control_change",
                channel=0,
                control=7,
                value=127,
            ))

            restored = MidiManager(
                manager.mapping_path,
                lambda action, value: received.append((action, value)),
            )
            restored.handle_message(SimpleNamespace(
                type="control_change",
                channel=0,
                control=7,
                value=64,
            ))

            self.assertEqual(received, [("deck_a.play", 64 / 127.0)])
            self.assertEqual(restored.mapping["cc:0:7"], "deck_a.play")


if __name__ == "__main__":
    unittest.main()
