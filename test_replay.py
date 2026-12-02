from copy import deepcopy
import json
from pathlib import Path
import random
import subprocess
import sys
import unittest

from replay import MAX_BYTES, replay

HERE = Path(__file__).resolve().parent
EXAMPLE = json.loads((HERE / "example.json").read_text())


def check(*events):
    return replay({"events": [dict(event, turn=i) for i, event in enumerate(events, 1)]})


SET = {"kind": "customer", "set": {"width": "wide"}}
REC = {"kind": "recommend", "id": "r1", "sku": "S17-W", "depends_on": ["width"]}


class ReplayTest(unittest.TestCase):
    def test_literal_baseline_misses_mid_conversation_change(self):
        result = replay(EXAMPLE)
        literal_last_sku = [e["sku"] for e in EXAMPLE["events"][:4] if "sku" in e][-1]
        self.assertEqual(literal_last_sku, "S17-W")
        self.assertEqual([row["active_recommendation_id"] for row in result["timeline"]], [None, "r1", "r1", None, None])
        self.assertEqual(result["recommendations"][0]["stale_at_turn"], 4)
        self.assertEqual(result["recommendations"][0]["changed_fields"], ["budget", "use"])
        self.assertEqual(result["requirements"]["width"], {"value": "wide", "source_turn": 1, "status": "known"})
        self.assertEqual(result["abstentions"], [{"reason": "no-supported-match", "turn": 5}])

    def test_same_value_refreshes_source_not_recommendation_snapshot(self):
        r = check(SET, REC, SET)
        self.assertEqual(r["active_recommendation_id"], "r1")
        self.assertEqual(r["requirements"]["width"]["source_turn"], 3)
        self.assertEqual(r["recommendations"][0]["depends_on"]["width"]["source_turn"], 1)

    def test_clearing_previously_known_differs_from_never_set(self):
        r = check(REC, SET, dict(REC, id="r2"), {"kind": "customer", "clear": ["width"]}, dict(REC, id="r3"))
        self.assertEqual([p["status"] for p in r["recommendations"]], ["missing-requirement","stale","missing-requirement"])
        self.assertEqual([p["depends_on"]["width"]["status"] for p in r["recommendations"]], ["unset","known","cleared"])

    def test_reversion_does_not_resurrect(self):
        r = check(SET, REC, {"kind": "customer", "set": {"width": "narrow"}}, SET, dict(REC, id="r2"))
        self.assertIsNone(r["timeline"][3]["active_recommendation_id"])
        self.assertEqual(r["active_recommendation_id"], "r2")

    def test_abstention_can_withdraw_then_new_recommendation(self):
        r = check(SET, REC, {"kind": "abstain", "reason": "needs-clarification"}, dict(REC, id="r2"))
        self.assertEqual(r["recommendations"][0]["status"], "withdrawn")
        self.assertEqual(r["recommendations"][0]["withdrawn_at_turn"], 3)
        self.assertEqual(r["active_recommendation_id"], "r2")

    def test_missing_new_suggestion_displaces_old(self):
        r = check(SET, REC, dict(REC, id="r2", depends_on=["channel"]))
        self.assertEqual(r["recommendations"][0]["superseded_at_turn"], 3)
        self.assertEqual(r["recommendations"][1]["missing_fields"], ["channel"])
        self.assertIsNone(r["active_recommendation_id"])

    def test_reject_malformed(self):
        for event in [dict(SET, set={"budget": {"currency": "CNY", "minor": True}}),
                      dict(SET, set={"budget": {"currency": "CNY", "minor": 1.0}}),
                      dict(SET, set={"budget": {"currency": "CNY", "minor": 10**12+1}}),
                      dict(SET, set={"sealed": 0}), dict(SET, clear=["width"]),
                      dict(SET, clear=["use", "use"]), dict(SET, set={"unlisted": "value"}),
                      dict(REC, depends_on=[]), dict(REC, depends_on=[[]]), dict(REC, id="a/b")]:
            with self.subTest(event=event), self.assertRaises(ValueError):
                check(event)

    def test_turns_and_id_uniqueness(self):
        for payload in [{"events":[]}, {"events":[dict(SET, turn=True)]},
                        {"events":[dict(SET, turn=2)]}, {"events":[dict(REC, turn=1), dict(REC, turn=2)]}]:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                replay(payload)

    def test_fixed_seed_unrelated_fields_cannot_invalidate_width(self):
        rng = random.Random(2477)
        for _ in range(100):
            events = [SET, REC]
            for __ in range(12):
                events.append({"kind": "customer", "set": {"use": rng.choice(["dry","wet"]), "sealed": bool(rng.randrange(2))}})
            self.assertEqual(check(*events)["active_recommendation_id"], "r1")

    def test_replay_does_not_change_input(self):
        sample = deepcopy(EXAMPLE)
        self.assertEqual(replay(sample), replay(sample))
        self.assertEqual(sample, EXAMPLE)

    def test_cli_file_and_stdin_are_identical(self):
        args = [sys.executable, str(HERE / "replay.py")]
        a = subprocess.run(args + [str(HERE / "example.json")], capture_output=True, check=True)
        b = subprocess.run(args + ["-"], input=(HERE / "example.json").read_bytes(), capture_output=True, check=True)
        self.assertEqual(a.stdout, b.stdout)
        self.assertEqual(json.loads(a.stdout), replay(EXAMPLE))

    def test_cli_no_partial_output_from_invalid_input(self):
        for payload in [b'{"events":[],"events":[]}', b'{"events":NaN}', b'\xff', b"["*20000, b" "* (MAX_BYTES+1)]:
            with self.subTest(size=len(payload)):
                result = subprocess.run([sys.executable, str(HERE / "replay.py"), "-"], input=payload, capture_output=True)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, b"")
                self.assertIn(b"retail-turn-replay:", result.stderr)


if __name__ == "__main__":
    unittest.main()
