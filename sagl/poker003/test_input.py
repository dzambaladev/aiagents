from io import StringIO
import json
import unittest

from poker003.input import MAX_CHARS, MAX_LINES, current_reply, read_frame

REQUEST = {"version": 1, "session_id": "s", "hand_id": "s-1",
           "turn_id": "s-1:0", "request_id": "g-0-0"}
REPLY = json.dumps(REQUEST | {"move": "fold"})


class InputTests(unittest.TestCase):
    def test_fence_prose_and_trailing_lines_consumed(self):
        stream = StringIO(f"Hello\n```json\n{REPLY}\n```\nDone\n:end\nquit\n:end\n")
        frame = read_frame(stream)
        self.assertEqual(frame.kind, "paste")
        self.assertIn("\nDone\n", frame.raw)
        self.assertEqual(current_reply(frame.raw, REQUEST), REPLY)
        self.assertEqual(read_frame(stream).kind, "quit")

    def test_unfenced_prose_and_exact_current_ids(self):
        self.assertEqual(current_reply("Answer:\n" + REPLY + "\nDone", REQUEST), REPLY)
        with self.assertRaisesRegex(ValueError, "stale or duplicate"):
            current_reply(REPLY, REQUEST | {"request_id": "g-1-0"})

    def test_malformed_ambiguous_duplicate_fields_and_nonfinite(self):
        for value in (REPLY + "\n" + REPLY, REPLY + "\ntrue", "[" + REPLY + "]", REPLY[:-1],
                      "```json\n" + REPLY, "```python\n" + REPLY + "\n```",
                      "```json\n" + REPLY + "\nfalse\n```",
                      REPLY.replace('"move":', '"move":"check","move":'),
                      REPLY.replace('"fold"', 'NaN'), "timeout\nquit"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    current_reply(value, REQUEST)

    def test_character_and_line_limits_drain_one_frame(self):
        for large in ("x" * (MAX_CHARS * 2) + ":end\n", "\n" * (MAX_LINES + 1)):
            with self.subTest(length=len(large)):
                stream = StringIO(large + ":end\n" + REPLY + "\n:end\n")
                frame = read_frame(stream)
                self.assertEqual(frame.kind, "overflow")
                self.assertTrue(frame.truncated)
                self.assertLessEqual(len(frame.raw), MAX_CHARS)
                self.assertEqual(current_reply(read_frame(stream).raw, REQUEST), REPLY)

    def test_commands_require_complete_frames(self):
        for command in ("timeout", "quit"):
            self.assertEqual(read_frame(StringIO(command + "\n:end\n")).kind, command)
            self.assertEqual(read_frame(StringIO(command + "\n")).kind, "eof")
            self.assertEqual(read_frame(StringIO(command + "\nextra\n:end\n")).kind, "paste")
        self.assertEqual(read_frame(StringIO(REPLY + "\n:end")).kind, "eof")
