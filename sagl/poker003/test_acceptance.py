import unittest

from poker003.acceptance import run


class AcceptanceTests(unittest.TestCase):
    def test_five_hand_cli_rehearsal(self):
        result = run()
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["committed_operations"], {"response": 64, "settle": 5,
                                                          "start": 5, "timeout": 1})
        self.assertEqual(result["start_end_chips"], [800, 800])
        self.assertEqual(result["evidence_rows"]["feedback_ack"], 20)
        self.assertEqual(result["checks"]["process_interruptions"], 2)
