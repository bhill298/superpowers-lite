"""Portable tests for both orders of smoke testing, installing and pinning."""
import contextlib
import io
import shutil
import stat
import unittest
from unittest.mock import patch

from lite_test_support import lite
import test_superpowers_lite as fixtures


class UpdateTests(unittest.TestCase):
    manifest = fixtures.InstallerTests.manifest
    snapshot = fixtures.InstallerTests.snapshot

    def setUp(self):
        fixtures.InstallerTests.setUp(self)
        self.args = ['--home', str(self.home)]
        self.candidate = self.base / 'new'
        shutil.copytree(self.source, self.candidate)
        fixtures.put(self.candidate / 'skills/brainstorming/notes.md', 'A new release.\n')
        self.latest = 'a' * 40
        self.script = self.base / 'superpowers-lite.py'
        self.original = f"# Preserve bytes\r\nDEFAULT_REF = '{lite.DEFAULT_REF}'\r\n".encode()
        self.script.write_bytes(self.original)
        self.script.chmod(0o750)
        self.status = 'ahead'
        self.fetch = lite.fetch_source
        self.enterContext(patch.object(lite, '__file__', str(self.script)))
        self.github = self.enterContext(patch.object(lite, 'github', side_effect=self.api))
        self.remote = self.enterContext(patch.object(lite, 'fetch_source', side_effect=self.download))

    def api(self, endpoint):
        if endpoint == 'releases/latest':
            return {'tag_name': 'vNext'}
        if endpoint == 'commits/vNext':
            return {'sha': self.latest}
        if endpoint.startswith('compare/'):
            return {'status': self.status}
        self.fail(endpoint)

    def download(self, ref, local, temporary):
        if local:
            return self.fetch(ref, local, temporary)
        commit = lite.resolve_ref(ref)
        root = self.candidate if commit == self.latest else self.source
        return root, {'kind': 'github', 'git_commit': commit, 'ref': ref}

    def cli(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as log:
            self.assertEqual(lite.main(self.args + list(args)), 0)
        return log.getvalue()

    def assert_pinned(self):
        self.assertEqual(self.script.read_bytes(), self.original.replace(lite.DEFAULT_REF.encode(), self.latest.encode()))
        self.assertFalse((self.base / '.superpowers-lite-ref.lock').exists())
        self.assertFalse(list(self.base.glob('.superpowers-ref-*')))

    def test_test_then_pin_then_update_exact_sha(self):
        self.cli('--only', 'codex')
        before = self.snapshot(self.home)
        self.assertIn(self.latest, self.cli('--smoke-test', 'latest'))
        self.github.reset_mock()
        self.cli('--update-pin', self.latest)
        self.assert_pinned()
        self.assertEqual(self.snapshot(self.home), before)
        self.assertFalse(any(call.args == ('releases/latest',) for call in self.github.call_args_list))
        with patch.object(lite, 'DEFAULT_REF', self.latest):
            self.cli('--update', '--ref', 'pinned')
        self.assertEqual(self.manifest()['harnesses']['codex']['provenance']['git_commit'], self.latest)

    def test_update_then_test_installed_then_pin(self):
        self.cli('--only', 'codex', '--skills', 'brainstorming,writing-plans', '--name-prefix', 'my-')
        self.cli('--only', 'pi', '--skills', 'executing-plans', '--name-prefix', '')
        self.cli('--update')
        records = self.manifest()['harnesses']
        self.assertEqual(set(records), {'codex', 'pi'})
        self.assertEqual(set(records['codex']['entries']), {'my-brainstorming', 'my-writing-plans'})
        self.assertEqual(set(records['pi']['entries']), {'executing-plans'})
        before = self.snapshot(self.home)
        self.remote.reset_mock()
        self.assertIn(self.latest, self.cli('--smoke-test'))
        self.remote.assert_not_called()
        self.cli('--update-pin', 'installed')
        self.assert_pinned()
        self.assertEqual(self.snapshot(self.home), before)

    def test_installed_smoke_rejects_modified_and_missing_files(self):
        self.cli('--only', 'codex')
        state = self.manifest()['harnesses']['codex']
        entry = self.layout.entry('codex', 'superpowers-brainstorming') / 'SKILL.md'
        body = entry.read_bytes()
        entry.write_bytes(b'Edited')
        with self.assertRaisesRegex(lite.SetupError, 'modified entry'):
            self.cli('--smoke-test', 'installed')
        entry.write_bytes(body)
        (self.layout.store / 'bundles' / state['bundle'] / 'tools/codex.md').unlink()
        with self.assertRaisesRegex(lite.SetupError, 'modified library'):
            self.cli('--update-pin', 'installed')
        self.assertEqual(self.original, self.script.read_bytes())

    def test_mixed_install_requires_a_selection_for_pin(self):
        self.cli('--only', 'codex,claude')
        self.cli('--update', '--only', 'claude')
        self.cli('--smoke-test', 'installed')
        with self.assertRaisesRegex(lite.SetupError, '--only'):
            self.cli('--update-pin', 'installed')
        self.cli('--update-pin', 'installed', '--only', 'claude')
        self.assert_pinned()

    def test_no_implicit_install_or_repin_without_a_manifest(self):
        for args in (('--update',), ('--smoke-test',), ('--update-pin', 'installed')):
            with self.assertRaisesRegex(lite.SetupError, 'No installation'):
                self.cli(*args)
        self.remote.assert_not_called()
        self.assertFalse(self.home.exists())

    def test_local_content_without_a_commit_cannot_be_pinned(self):
        self.cli('--only', 'pi', '--source', str(self.source))
        self.cli('--smoke-test', 'installed')
        with self.assertRaisesRegex(lite.SetupError, 'Git commit'):
            self.cli('--update-pin', 'installed')
        self.assertEqual(self.original, self.script.read_bytes())

    def test_mismatched_upstream_bytes_rejected(self):
        self.cli('--only', 'pi', '--ref', self.latest)
        fixtures.put(self.candidate / 'skills/brainstorming/notes.md', 'Changed content')
        with self.assertRaisesRegex(lite.SetupError, 'differs from'):
            self.cli('--update-pin', 'installed')
        self.assertEqual(self.original, self.script.read_bytes())

    def test_sanity_checks_guard_both_update_and_pin(self):
        self.cli('--only', 'claude')
        before = self.snapshot(self.home)
        for path in ('skills/executing-plans/scripts/task-start',
                     'skills/verification-before-completion/SKILL.md', 'package.json'):
            file = self.candidate / path
            original = file.read_bytes()
            file.unlink()
            for action in ('--update', '--update-pin'):
                with self.subTest(path=path, action=action), self.assertRaises(lite.SetupError):
                    self.cli(action)
                self.assertEqual(self.script.read_bytes(), self.original)
                self.assertEqual(self.snapshot(self.home), before)
            file.write_bytes(original)

    def test_rejects_older_and_divergent_pins_or_automatic_updates(self):
        self.cli('--only', 'pi')
        before = self.snapshot(self.home)
        for self.status in ('behind', 'diverged'):
            for action in ('--update', '--update-pin'):
                with self.assertRaisesRegex(lite.SetupError, 'not newer'):
                    self.cli(action)
        self.assertEqual(self.script.read_bytes(), self.original)
        self.assertEqual(self.snapshot(self.home), before)

    def test_pin_uses_smoke_test_and_atomic_replacement(self):
        with patch.object(lite, 'smoke_source', side_effect=lite.SetupError('failed smoke')):
            with self.assertRaisesRegex(lite.SetupError, 'failed smoke'):
                self.cli('--update-pin')
        with patch.object(lite, 'smoke_source'):
            self.cli('--update-default-ref', '--dry-run')
            with patch.object(lite.os, 'replace', side_effect=OSError('replacement failed')):
                with self.assertRaisesRegex(OSError, 'replacement failed'):
                    self.cli('--update-pin')
            self.assertEqual(self.original, self.script.read_bytes())
            self.assertFalse(list(self.base.glob('.superpowers-ref-*')))
            original_mode = stat.S_IMODE(self.script.stat().st_mode)
            self.cli('--update-pin')
            self.assert_pinned()
            self.assertEqual(original_mode, stat.S_IMODE(self.script.stat().st_mode))

    def test_pin_already_current_is_a_noop(self):
        self.cli('--only', 'pi')
        self.assertIn('already current', self.cli('--update-pin', 'installed'))
        self.assertEqual(self.original, self.script.read_bytes())

    def test_new_helper_content_is_allowed_and_never_executed(self):
        fixtures.put(self.candidate / 'skills/executing-plans/scripts/task-start', '#!/bin/sh\nexit 3\n')
        self.assertIn('Smoke test passed', self.cli('--smoke-test', 'latest'))
        self.assertFalse(self.home.exists())

    def test_installer_version_alone_does_not_rewrite_public_entries(self):
        self.cli('--only', 'opencode')
        with patch.object(lite, 'VERSION', '3.0.1'):
            log = self.cli('--only', 'opencode')
        self.assertNotIn('manual entry', log)
        self.assertIn('opencode: @superpowers-brainstorming', log)

    def test_update_of_same_commit_does_not_rewrite_manifest(self):
        self.cli('--only', 'codex', '--ref', self.latest)
        before = self.snapshot(self.home)
        self.assertIn('Already up to date.', self.cli('--update'))
        self.assertEqual(before, self.snapshot(self.home))

    def test_local_smoke_cannot_silently_replace_an_explicit_target(self):
        with self.assertRaisesRegex(lite.SetupError, 'without another target'):
            self.cli('--smoke-test', 'latest', '--source', str(self.source))
        self.assertIn('Smoke test passed', self.cli('--smoke-test', '--source', str(self.source)))
        self.github.assert_not_called()
        self.assertFalse(self.home.exists())
