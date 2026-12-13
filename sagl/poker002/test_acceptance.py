import unittest

from poker002.acceptance import manual_demo, run


class AcceptanceTests(unittest.TestCase):
    def test_small_paired_integration(self):
        result = run(5)
        self.assertEqual(result["sessions_per_mode"], 10)
        self.assertEqual(result["counts_per_mode"]["completed_hands"], 50)
        self.assertEqual(result["mismatches"], 0)
        self.assertGreater(result["restore_checks"]["duplicate_moves_checked"], 0)
        self.assertGreater(result["restore_checks"]["duplicate_settlements_checked"], 0)
        self.assertGreater(result["restore_checks"]["midhand_after_rollback"], 0)

    def test_literal_manual_gateway(self):
        demo = manual_demo()
        self.assertEqual(demo["manual_response"]["move"], "fold")
        self.assertTrue(demo["receipt"]["complete"])
        self.assertEqual(demo["balances"], [19, 21])
