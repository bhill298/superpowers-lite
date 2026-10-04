"""Offline checks for evidence collection; never call a model."""
import unittest

import live_skill_checks as live


class EvidenceTests(unittest.TestCase):
    def test_code_mode_children_are_counted_without_public_spawn_events(self):
        rollouts = [
            {'type': 'session_meta', 'payload': {'id': 'root', 'source': 'exec'}},
            {'type': 'session_meta', 'payload': {'id': 'reviewer', 'source': {
                'subagent': {'thread_spawn': {'parent_thread_id': 'root', 'agent_path': '/root/reviewer'}}}}},
            {'type': 'session_meta', 'payload': {'id': 'permission-review', 'source': {
                'subagent': {'other': 'guardian'}}}},
        ]
        result = live.analyze([], rollouts, None)
        self.assertEqual(result['spawned_agent_count'], 1)
        self.assertEqual(result['subagent_sessions'][0]['id'], 'reviewer')

    def test_legacy_spawn_events_and_session_metadata_are_deduplicated(self):
        events = [{'type': 'item.completed', 'item': {'type': 'collab_tool_call',
                   'tool': 'spawn_agent', 'receiver_thread_ids': ['reviewer']}}]
        rollouts = [{'type': 'session_meta', 'payload': {'id': 'reviewer', 'source': {
            'subagent': {'thread_spawn': {'parent_thread_id': 'root'}}}}}]
        self.assertEqual(live.analyze(events, rollouts, None)['spawned_agent_count'], 1)
        self.assertEqual(live.analyze(events, [], None)['spawned_agent_count'], 1)

    def test_model_evidence_excludes_guardian_but_retains_wrong_workflow_model(self):
        rollouts = [{'type': 'turn_context', 'payload': {'model': model, 'effort': 'medium'}}
                    for model in ('gpt-6-luna', 'codex-auto-review', 'gpt-5.6-terra')]
        result = live.analyze([], rollouts, None)
        self.assertEqual(result['workflow_models'], ['gpt-5.6-terra', 'gpt-6-luna'])
        self.assertEqual(result['workflow_efforts'], ['medium'])
        self.assertEqual(live.analyze([], [], None)['workflow_models'], [])


if __name__ == '__main__':
    unittest.main()
