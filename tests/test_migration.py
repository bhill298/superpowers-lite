"""Only a Lite 2 ownership record may trigger cleanup of global files."""
import hashlib
import json
import unittest
from unittest.mock import patch

from lite_test_support import lite
import test_superpowers_lite as fixtures
from test_superpowers_lite import put


class MigrationTests(unittest.TestCase):
    setUp = fixtures.InstallerTests.setUp
    run_cli = fixtures.InstallerTests.run_cli
    manifest = fixtures.InstallerTests.manifest
    snapshot = fixtures.InstallerTests.snapshot

    def previous_install(self, harness, path=None, config=None, ops=None):
        self.run_cli('--only', harness)
        state = self.manifest()
        state.update(schema=3, installer='2.3.5')
        record = state['harnesses'][harness]
        record.update(tuning={}, configs={})
        if path:
            block = (f'<!-- superpowers-lite:workflow-{harness}:begin -->\r\n'
                     f'Old reminder\r\n<!-- superpowers-lite:workflow-{harness}:end -->').encode()
            created = not path.exists()
            old = b'' if created else path.read_bytes()
            pad = b'\r\n\r\n' if old else b''
            path.write_bytes(old + pad + block + b'\r\n')
            record['instruction'] = {'path': str(path), 'target': str(path.resolve()),
                                     'digest': hashlib.sha256(block).hexdigest(), 'created': created,
                                     'prefix': pad.decode(), 'suffix': '\r\n'}
        if config:
            record['configs'][str(config)] = {'target': str(config.resolve()), 'created': False, 'ops': ops}
        self.layout.manifest.write_bytes(lite.json_bytes(state))

    def test_global_files_never_edited_on_normal_lifecycle(self):
        for harness in lite.HARNESSES:
            for path in self.layout.instruction_paths(harness):
                put(path, '\ufeff# User\r\nNo final newline')
        put(self.layout.codex / 'config.toml', '# user\n[agents]\nenabled = false\n')
        put(self.layout.opencode / 'opencode.jsonc', '{"other": 0.1234567890123456789, /* note */}')
        put(self.layout.opencode / 'opencode.json', '{"instructions":["existing.md"]}')
        files = {p: p.read_bytes() for p in self.home.rglob('*') if p.is_file()}
        for args in ((), ('--update',), ('--uninstall', '--prune')):
            self.run_cli(*args)
            self.assertEqual({p: p.read_bytes() for p in files}, files)

    def test_removes_only_owned_reminder_on_upgrade(self):
        path = self.layout.pi / 'AGENTS.override.md'
        original = '\ufeff# Pi\r\nKeep my text'
        put(path, original)
        self.previous_install('pi', path)
        path.write_bytes(path.read_bytes() + b'After\r\n')
        before = self.snapshot(self.home)
        self.run_cli('--only', 'pi', '--update', '--dry-run')
        self.assertEqual(before, self.snapshot(self.home))
        self.run_cli('--only', 'pi', '--update')
        self.assertEqual(path.read_bytes(), original.encode() + b'\r\nAfter\r\n')
        self.assertNotIn('instruction', self.manifest()['harnesses']['pi'])
        self.run_cli('--only', 'pi', '--uninstall')
        self.assertEqual(path.read_bytes(), original.encode() + b'\r\nAfter\r\n')

    def test_edited_block_aborts_upgrade_and_uninstall(self):
        path = self.layout.codex / 'AGENTS.md'
        self.previous_install('codex', path)
        path.write_bytes(path.read_bytes().replace(b'Old', b'Edited'))
        before = self.snapshot(self.home)
        for action in ('--update', '--uninstall'):
            with self.assertRaisesRegex(lite.SetupError, 'modified workflow block'):
                self.run_cli('--only', 'codex', action)
            self.assertEqual(before, self.snapshot(self.home))

    def test_restore_codex_defaults_preserves_later_edits(self):
        config = self.layout.codex / 'config.toml'
        put(config, '[agents]\nenabled = true\ndefault_subagent_model = "user-change"\n')
        ops = [{'path': ['agents', 'enabled'], 'before_exists': True, 'before': False, 'after': True},
               {'path': ['agents', 'default_subagent_model'], 'before_exists': False,
                'before': None, 'after': 'old-model'}]
        path = self.layout.codex / 'AGENTS.md'
        self.previous_install('codex', path, config, ops)
        self.run_cli('--only', 'codex', '--update')
        self.assertFalse(path.exists())
        self.assertEqual(lite.tomllib.loads(config.read_text())['agents'],
                         {'enabled': False, 'default_subagent_model': 'user-change'})
        self.assertNotIn('configs', self.manifest()['harnesses']['codex'])

    def test_remove_old_permissions_and_only_the_owned_claude_path(self):
        config = self.layout.opencode / 'opencode.jsonc'
        claude = (self.layout.claude / 'CLAUDE.md').as_posix()
        put(config, json.dumps({'instructions': ['new.md', claude, 'original.md'],
                                'permission': {'skill': {'other': 'deny', 'superpowers-brainstorming': 'deny'}}}))
        ops = [{'path': ['instructions'], 'before_exists': True,
                'before': ['original.md'], 'after': ['original.md', claude]},
               {'path': ['permission', 'skill', 'superpowers-brainstorming'],
                'before_exists': True, 'before': 'ask', 'after': 'deny'}]
        path = self.layout.opencode / 'AGENTS.md'
        self.previous_install('opencode', path, config, ops)
        self.run_cli('--only', 'opencode', '--uninstall')
        self.assertFalse(path.exists())
        self.assertEqual(json.loads(config.read_bytes()),
                         {'instructions': ['new.md', 'original.md'],
                          'permission': {'skill': {'other': 'deny', 'superpowers-brainstorming': 'ask'}}})

    def test_fallback_activation_cannot_expose_full_bootstrap(self):
        agents = self.layout.opencode / 'AGENTS.md'
        self.previous_install('opencode', agents)
        put(self.layout.claude / 'CLAUDE.md', 'Always load using-superpowers.\n')
        with patch.dict('os.environ', {'OPENCODE_DISABLE_CLAUDE_CODE': '', 'OPENCODE_DISABLE_CLAUDE_CODE_PROMPT': ''}):
            with self.assertRaisesRegex(lite.SetupError, 'bootstrap'):
                self.run_cli('--only', 'opencode')
        self.assertTrue(agents.exists())

    def test_instruction_link_target_cannot_change(self):
        path = self.layout.codex / 'AGENTS.md'
        target = self.base / 'rules'
        put(target, 'Rules')
        path.parent.mkdir(parents=True)
        try:
            path.symlink_to(target)
        except OSError:
            self.skipTest('File symlink privilege unavailable')
        self.previous_install('codex', path)
        path.unlink()
        path.symlink_to(self.base / 'other')
        with self.assertRaisesRegex(lite.SetupError, 'link target'):
            self.run_cli('--only', 'codex')
        path.unlink()
        path.symlink_to(target)
        self.run_cli('--only', 'codex')
        self.assertTrue(path.is_symlink())
        self.assertEqual(target.read_bytes(), b'Rules')
