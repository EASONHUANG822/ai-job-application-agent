"""Regression tests for the offline example, including its limits."""
import json
import unittest

import review as demo


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.p = demo.profile()

    def test_description_overrides_generic_title(self):
        self.assertEqual(len(self.p["resumes"]), 5)
        self.assertEqual(demo.resume_match.by_title(demo.JOB["title"], self.p), "BA")
        key, why = demo.tag.from_web(demo.JOB, self.p, demo.FixtureModel())
        self.assertEqual(key, "DE")
        self.assertIn("scheduled loads", why)

    def test_invalid_recommendation_falls_back_to_title(self):
        key, _ = demo.tag.from_web(demo.JOB, self.p, demo.FixtureModel("unknown"))
        self.assertEqual(key, "BA")

    def test_owner_choice_beats_the_model(self):
        row = {**demo.JOB, "screen_json": json.dumps({"resume_pick": {"key": "DE"}})}
        self.assertEqual(demo.resume_match.choose(row, self.p, {row["id"]: "DS"}), "DS")

    def test_missing_or_wrong_upload_blocks(self):
        for name in ("", "DS.pdf"):
            with self.subTest(name=name):
                self.assertTrue(demo.file_issues("DE.pdf", name))

    def test_same_stem_is_enough_for_this_one_check(self):
        for name in ("DE.pdf", "DE.docx"):
            with self.subTest(name=name):
                self.assertFalse(demo.file_issues("DE.pdf", name))

    def test_unreviewed_profile_is_held(self):
        self.p["resumes"]["DE"]["reviewed"] = False
        self.assertTrue(demo.runner.unreviewed_resume(self.p, {"resume": "DE"}))

    def test_ambiguous_requirement_needs_a_decision(self):
        result = demo.ambiguous_requirement()
        self.assertEqual(result["verdict"], demo.gate.ASK)
        row = {**demo.JOB, "hard": json.dumps(result), "advice": demo.tag.CHECK}
        self.assertFalse(demo.manager.worth(row, {}))
        self.assertTrue(demo.manager.worth(row, {"拿不准也投的岗位": [row["id"]]}))
