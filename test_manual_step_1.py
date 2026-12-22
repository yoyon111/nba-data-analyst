import unittest
from unittest.mock import Mock, patch

from nba_chat_app_clean import AnalysisRequest, ResumableAnalysisError, _build_step_1_prompt, _strip_step_1_source_links, run_three_step_analysis


class ManualStepOneTests(unittest.TestCase):
    def test_prompt_uses_descriptive_instruction_and_conditional_note_wording(self):
        request = AnalysisRequest(
            offensive_players=["Franz Wagner", "Desmond Bane"],
            offensive_team="Orlando Magic",
            defensive_team="Boston Celtics",
        )
        prompt = _build_step_1_prompt(
            request, "PLAYER: Franz Wagner\nPLAYER: Desmond Bane",
            current_season="2026-27", current_team="Orlando Magic",
        )
        self.assertNotIn("Account for the stated lineup and role changes.", prompt)
        self.assertIn("stick to descriptive and scout-like information if possible.", prompt)

        request.offensive_players = ["Franz Wagner (starting for Banchero)", "Desmond Bane"]
        prompt = _build_step_1_prompt(
            request, "PLAYER: Franz Wagner | CONTEXT: starting for Banchero\nPLAYER: Desmond Bane",
            current_season="2026-27", current_team="Orlando Magic",
        )
        self.assertIn("Account for the stated lineup and role changes.", prompt)
        self.assertNotIn("Treat parenthetical player notes as context", prompt)

    def test_pasted_answer_becomes_saved_step_one_without_model_call(self):
        request = AnalysisRequest(
            offensive_players=["Franz Wagner"],
            offensive_team="Orlando Magic",
            defensive_team="Boston Celtics",
            step_1_manual_answer="  ChatGPT scoring profile. [NBA.com](https://www.nba.com/example?utm_source=chatgpt.com)  ",
            reuse_saved_offense_profiles=True,
        )
        model = Mock()
        events = []
        cancel_checks = iter([False, True])
        with patch("nba_chat_app_clean.build_chat_client", return_value=model), \
             patch("nba_chat_app_clean._find_saved_lane_entry", return_value=None), \
             patch("nba_chat_app_clean._find_saved_offense_profiles") as saved_profiles, \
             patch("nba_chat_app_clean.save_lane_checkpoint") as save_checkpoint:
            with self.assertRaises(ResumableAnalysisError):
                run_three_step_analysis(
                    request,
                    emit=lambda kind, payload: events.append((kind, payload)),
                    cancel_check=lambda: next(cancel_checks),
                )
        model.complete.assert_not_called()
        saved_profiles.assert_not_called()
        self.assertEqual(
            next(payload["answer"] for kind, payload in events if kind == "step_result" and payload["step"] == 1),
            "ChatGPT scoring profile.",
        )
        self.assertEqual(save_checkpoint.call_args_list[0].kwargs["checkpoint"]["steps"]["1"]["answer"], "ChatGPT scoring profile.")

    def test_removes_only_trailing_source_links(self):
        answer = "A scorer attacks space. [NBA.com](https://nba.com/a) [Yahoo Sports](https://sports.yahoo.com/b)\n\n[Play diagram](https://example.com/diagram) shows the action."
        cleaned = _strip_step_1_source_links(answer)
        self.assertEqual(cleaned, "A scorer attacks space.\n\n[Play diagram](https://example.com/diagram) shows the action.")


if __name__ == "__main__":
    unittest.main()
