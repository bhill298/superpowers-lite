"""Regression/integration tests; every write is inside a fresh temporary home."""
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lite_test_support import lite


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8', newline='\n')


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='lite-tests-')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.home = self.base / 'home with spaces'
        self.source = self.base / 'upstream'
        self.layout = lite.Layout(str(self.home))
        for name in ['brainstorming', 'writing-plans', 'subagent-driven-development', 'executing-plans', 'writing-skills', 'verification-before-completion', 'using-superpowers', 'diagnosing-superpowers']:
            put(self.source / 'skills' / name / 'SKILL.md', f'---\nname: {name}\ndescription: Example\n---\n# {name}\nFollow this workflow.\n')
        put(self.source / 'skills' / 'using-superpowers' / 'references' / 'codex-tools.md', '# Tools\n')
        put(self.source / 'skills' / 'executing-plans' / 'scripts' / 'task-start', '#!/usr/bin/env bash\r\nset -eu\r\n"$(dirname "$0")/../../subagent-driven-development/scripts/task-brief"\r\n')
        put(self.source / 'skills' / 'subagent-driven-development' / 'scripts' / 'task-brief', '#!/usr/bin/env bash\r\necho helper-ok\r\n')
        self.args = ['--home', str(self.home), '--source', str(self.source), '--only', ','.join(lite.HARNESSES), '--opencode-version', '1']

    def run_cli(self, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            return lite.main(self.args + list(args))

    def manifest(self):
        return json.loads(self.layout.manifest.read_text())

    def prepare(self, *extra):
        args = lite.parser().parse_args(self.args + list(extra))
        staging = Path(tempfile.mkdtemp(dir=self.base))
        with contextlib.redirect_stdout(io.StringIO()):
            return lite.prepare(args, self.layout, staging)

    def snapshot(self, root):
        if not root.exists():
            return {}
        return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob('*') if p.is_file()}

    def test_install_separate_discovery_roots_and_three_entries(self):
        self.run_cli()
        state = self.manifest()
        self.assertEqual(set(state['harnesses']), set(lite.HARNESSES))
        self.assertFalse((self.home / '.agents' / 'skills').exists())
        self.assertFalse((self.layout.claude / 'skills').exists())
        for h, record in state['harnesses'].items():
            self.assertEqual(len(record['entries']), 3)
            for name, entry in record['entries'].items():
                self.assertEqual(lite.fingerprint(Path(entry['path'])), entry['digest'])
        cmd = self.layout.entry('claude', 'superpowers-brainstorming').read_text()
        self.assertIn('disable-model-invocation: true', cmd)
        self.assertIn('authorizes chaining', cmd)
        self.assertNotIn('\nname:', cmd)
        y = self.layout.entry('codex', 'superpowers-brainstorming') / 'agents' / 'openai.yaml'
        self.assertIn('allow_implicit_invocation: false', y.read_text())
        cfg = json.loads(self.layout.config('opencode').read_text())
        self.assertEqual(set(cfg['permission']['skill'].values()), {'deny'})
        self.assertFalse(self.layout.config('codex').exists())

    def test_repeat_is_noop_and_keeps_config_ownership(self):
        self.run_cli()
        before = self.snapshot(self.home)
        self.run_cli()
        self.assertEqual(before, self.snapshot(self.home))
        self.run_cli('--uninstall', '--only', 'opencode')
        self.assertFalse(self.layout.config('opencode').exists())

    def test_dry_run_no_home_writes(self):
        self.run_cli('--dry-run')
        self.assertFalse(self.home.exists())

    def test_lock_covers_manifest_read_and_source_download(self):
        original = lite.fetch_source
        def competing_install(*args):
            with self.assertRaisesRegex(lite.SetupError, 'Install lock exists'):
                self.run_cli('--only', 'claude')
            return original(*args)
        original_load = lite.load_manifest
        def read_locked(layout):
            self.assertTrue((layout.store / 'install.lock').exists())
            return original_load(layout)
        with patch.object(lite, 'fetch_source', side_effect=competing_install), patch.object(lite, 'load_manifest', side_effect=read_locked):
            self.run_cli('--only', 'codex')
        self.run_cli('--only', 'claude')
        self.assertEqual(set(self.manifest()['harnesses']), {'codex', 'claude'})

    def test_failed_planning_releases_lock_and_empty_directories(self):
        with self.assertRaises(lite.SetupError):
            self.run_cli('--skills', 'nonexistent')
        self.assertFalse(self.home.exists())
        self.run_cli()

    def test_private_paths_and_bootstrap_omission(self):
        put(self.source / 'package.json', json.dumps({
            'version': '7.1.0', 'type': 'module', 'main': 'bootstrap.js',
            'pi': {'extensions': ['./bootstrap.ts'], 'skills': ['./skills']},
        }))
        self.run_cli('--skills', 'brainstorming')
        state = self.manifest()
        record = state['harnesses']['codex']
        self.assertEqual(len(record['entries']), 1)
        bundle = self.layout.store / 'bundles' / record['bundle']
        self.assertEqual(json.loads((bundle / 'package.json').read_text()),
                         {'version': '7.1.0', 'type': 'module'})
        self.assertTrue((bundle / 'skills' / 'writing-skills' / 'SKILL.md').exists())
        self.assertFalse((bundle / 'skills' / 'using-superpowers' / 'SKILL.md').exists())
        self.assertFalse((bundle / 'skills' / 'diagnosing-superpowers').exists())
        self.assertTrue((bundle / 'skills' / 'using-superpowers' / 'references' / 'codex-tools.md').exists())
        script = bundle / 'skills' / 'executing-plans' / 'scripts' / 'task-start'
        self.assertNotIn(b'\r', script.read_bytes())
        self.assertIn('../../subagent-driven-development/scripts', script.read_text())
        if os.name != 'nt':
            self.assertTrue(script.stat().st_mode & stat.S_IXUSR)
            result = subprocess.run([str(script)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), 'helper-ok')

    def test_only_codex_preserves_other_harnesses(self):
        self.run_cli()
        before = self.manifest()
        claude = self.snapshot(self.layout.claude)
        opencode = self.snapshot(self.layout.opencode)
        put(self.layout.claude / 'CLAUDE.md', 'unchanged\n<!-- superpowers-lite:old:begin -->\nlegacy\n<!-- superpowers-lite:old:end -->\n')
        note = (self.layout.claude / 'CLAUDE.md').read_bytes()
        self.run_cli('--only', 'codex', '--skills', 'verification-before-completion')
        after = self.manifest()
        for h in ['claude', 'opencode']:
            self.assertEqual(before['harnesses'][h], after['harnesses'][h])
        self.assertEqual(opencode, self.snapshot(self.layout.opencode))
        self.assertEqual(note, (self.layout.claude / 'CLAUDE.md').read_bytes())
        for name, data in claude.items():
            if name != 'CLAUDE.md':  # The deliberately edited file was checked above.
                self.assertEqual(data, (self.layout.claude / name).read_bytes())

    def test_empty_selection_rejected_without_changes(self):
        self.run_cli()
        before = self.snapshot(self.home)
        with self.assertRaisesRegex(lite.SetupError, 'cannot be empty'):
            self.run_cli('--skills', '')
        self.assertEqual(before, self.snapshot(self.home))

    def test_blank_cli_arguments_do_not_fall_back_to_defaults(self):
        for option in ('--home', '--only', '--source', '--opencode-config'):
            with self.subTest(option=option), patch.object(lite, 'Layout', side_effect=AssertionError) as layout:
                with self.assertRaisesRegex(lite.SetupError, option):
                    self.run_cli(option, '', '--uninstall')
                layout.assert_not_called()

    def test_local_checkout_without_git_still_records_content(self):
        (self.source / '.git').mkdir()
        with patch.dict(os.environ, {'PATH': ''}):
            self.run_cli('--only', 'codex')
        record = self.manifest()['harnesses']['codex']
        self.assertIsNone(record['provenance']['git_commit'])
        self.assertEqual(lite.fingerprint(self.layout.store / 'bundles' / record['bundle']), record['bundle'])

    def test_bad_later_skill_rejected_before_any_write(self):
        self.run_cli()
        before = self.snapshot(self.home)
        put(self.source / 'skills' / 'writing-skills' / 'SKILL.md', 'missing header\n')
        with self.assertRaisesRegex(lite.SetupError, 'frontmatter'):
            self.run_cli()
        self.assertEqual(before, self.snapshot(self.home))

    def test_behavioral_upstream_metadata_requires_review(self):
        put(self.source / 'skills' / 'brainstorming' / 'SKILL.md', '---\nname: brainstorming\ncontext: fork\n---\nDo work\n')
        with self.assertRaisesRegex(lite.SetupError, 'unsupported upstream'):
            self.run_cli()
        self.assertFalse(self.home.exists())

    def test_inline_metadata_cannot_override_generated_policy(self):
        put(self.source / 'skills' / 'brainstorming' / 'SKILL.md', '---\nname: brainstorming\nmetadata: {opencode/autoinvoke: true}\n---\nDo work\n')
        put(self.source / 'skills' / 'brainstorming' / 'agents' / 'openai.yaml', 'policy: {allow_implicit_invocation: true}\n')
        self.run_cli('--opencode-version', '2')
        text = (self.layout.entry('opencode', 'superpowers-brainstorming') / 'SKILL.md').read_text()
        self.assertIn('opencode/autoinvoke: false', text)
        self.assertNotIn('opencode/autoinvoke: true', text)
        y = self.layout.entry('codex', 'superpowers-brainstorming') / 'agents' / 'openai.yaml'
        self.assertEqual(y.read_text().count('policy:'), 1)
        self.assertIn('allow_implicit_invocation: false', y.read_text())

    def test_jsonc_strings_preserved(self):
        cfg = self.layout.opencode / 'opencode.jsonc'
        put(cfg, '{ // comment\n "instructions":["literal,}", "literal,]", "//not-comment", "/*inside*/"],\n "permission": "ask",\n}')
        self.run_cli()
        parsed = json.loads(cfg.read_text())
        self.assertEqual(parsed['instructions'], ['literal,}', 'literal,]', '//not-comment', '/*inside*/'])
        self.assertEqual(parsed['permission']['*'], 'ask')
        self.run_cli('--uninstall', '--only', 'opencode')
        self.assertEqual(json.loads(cfg.read_text())['permission'], 'ask')

    def test_jsonc_rewrite_cannot_change_numbers_or_write_infinity(self):
        cfg = self.layout.opencode / 'opencode.jsonc'
        for number in ('1e999', '-1e-999', '0.1234567890123456789', 'NaN', 'Infinity'):
            with self.subTest(number=number):
                put(cfg, '{"options": {"value": ' + number + '}, // keep\n}')
                before = self.snapshot(self.home)
                # V2 needs no config rewrite for this installation.
                self.run_cli('--only', 'opencode', '--opencode-version', '2', '--dry-run')
                with self.assertRaisesRegex(lite.SetupError, 'JSON number'):
                    self.run_cli('--only', 'opencode')
                self.assertEqual(self.snapshot(self.home), before)
        put(cfg, '{"options": {"value": 1.250e-1}}')
        self.run_cli('--only', 'opencode')
        self.assertEqual(json.loads(cfg.read_text())['options'], {'value': 0.125})

    def test_nested_skill_permission_shorthand_preserved(self):
        cfg = self.layout.config('opencode')
        put(cfg, '{"permission":{"skill":"ask","bash":"deny"}}')
        self.run_cli()
        self.assertEqual(json.loads(cfg.read_text())['permission']['skill']['*'], 'ask')
        self.run_cli('--uninstall', '--only', 'opencode')
        self.assertEqual(json.loads(cfg.read_text()), {'permission': {'skill': 'ask', 'bash': 'deny'}})

    def test_permission_order_effective_and_restored(self):
        cfg = self.layout.config('opencode')
        original = {'permission': {'skill': {'superpowers-brainstorming': 'ask', '*': 'allow'}, '*': 'allow'}}
        put(cfg, json.dumps(original))
        self.run_cli('--only', 'opencode')
        data = json.loads(cfg.read_text())
        self.assertEqual(list(data['permission'])[-1], 'skill')
        self.assertEqual(list(data['permission']['skill'])[0], '*')
        self.run_cli('--only', 'opencode')
        self.assertEqual(json.loads(cfg.read_text()), data)
        self.run_cli('--uninstall', '--only', 'opencode')
        self.assertEqual(json.dumps(json.loads(cfg.read_text())), json.dumps(original))

    def test_permission_order_only_change_and_user_addition(self):
        cfg = self.layout.config('opencode')
        put(cfg, '{"permission":{"skill":{"superpowers-brainstorming":"deny","*":"allow"}}}')
        self.run_cli('--only', 'opencode', '--skills', 'brainstorming')
        data = json.loads(cfg.read_text())
        self.assertEqual(list(data['permission']['skill']), ['*', 'superpowers-brainstorming'])
        data['permission']['skill']['other'] = 'ask'
        put(cfg, json.dumps(data))
        self.run_cli('--uninstall', '--only', 'opencode')
        self.assertEqual(list(json.loads(cfg.read_text())['permission']['skill']), ['superpowers-brainstorming', '*', 'other'])

    def test_uninstall_preserves_new_user_config_fields(self):
        self.run_cli()
        cfg = self.layout.config('opencode')
        data = json.loads(cfg.read_text())
        data['permission']['read'] = 'ask'
        data['permission']['skill']['other-skill'] = 'deny'
        put(cfg, json.dumps(data))
        self.run_cli('--uninstall', '--only', 'opencode')
        after = json.loads(cfg.read_text())
        self.assertEqual(after['permission']['skill'], {'other-skill': 'deny'})
        self.assertEqual(after['permission']['read'], 'ask')

    def test_update_removes_stale_permissions(self):
        self.run_cli()
        self.run_cli('--only', 'opencode', '--skills', 'verification-before-completion')
        cfg = json.loads(self.layout.config('opencode').read_text())
        self.assertEqual(cfg['permission']['skill'], {'superpowers-verification-before-completion': 'deny'})

    def test_v1_to_v2_releases_owned_permissions(self):
        self.run_cli()
        self.run_cli('--only', 'opencode', '--opencode-version', '2')
        self.assertFalse(self.layout.config('opencode').exists())
        self.assertIn('opencode/autoinvoke: false', (self.layout.entry('opencode', 'superpowers-brainstorming') / 'SKILL.md').read_text())

    def test_opencode_prints_the_invocation_for_each_version(self):
        for version, prefix in [('1', '/'), ('2.0.4', '@'), ('2', '@')]:
            with self.subTest(version=version), contextlib.redirect_stdout(io.StringIO()) as output:
                lite.main(self.args + ['--only', 'opencode', '--opencode-version', version,
                                       '--skills', 'brainstorming', '--name-prefix', 'my-', '--dry-run'])
                self.assertIn(f'opencode: {prefix}my-brainstorming', output.getvalue().splitlines())

    def test_opencode_version_output_with_and_without_prefix(self):
        with patch.object(lite.shutil, 'which', return_value='opencode'), patch.object(lite.subprocess, 'run') as run:
            run.return_value.returncode = 0
            for output, version in [('1.18.30', (1, 18, 30)), ('opencode v2.5.1\n', (2, 5, 1)), ('2.0.4', (2, 0, 4))]:
                run.return_value.stdout = output
                self.assertEqual(lite.opencode_version(None), version)
            for output in ('opencode v2.0.3', '1.18.29', 'opencode v3.0.0'):
                run.return_value.stdout = output
                with self.assertRaises(lite.SetupError):
                    lite.opencode_version(None)
        for override in ('2.0.3', '1.18.29', '3', '2.3', ''):
            with self.assertRaises(lite.SetupError):
                lite.opencode_version(override)

    def test_opencode_detection_does_not_write_to_either_profile(self):
        outside = self.base / 'outside'
        inherited = {key: str(outside) for key in (
            'HOME', 'USERPROFILE', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME',
            'XDG_STATE_HOME', 'OPENCODE_CONFIG_DIR', 'OPENCODE_CONFIG', 'OPENCODE_CONFIG_CONTENT')}

        def version(argv, **kwargs):
            env = kwargs.get('env', os.environ)
            # Even --version initializes the CLI's log and cache directories.
            for key in inherited:
                if key.startswith('OPENCODE_'):
                    self.assertFalse(key in env, key)
                else:
                    put(Path(env[key]) / 'opencode' / 'log', 'probe')
            return subprocess.CompletedProcess(argv, 0, 'opencode v2.5.1')

        with patch.dict(os.environ, inherited), patch.object(lite.shutil, 'which', return_value='opencode'), \
                patch.object(lite.subprocess, 'run', side_effect=version):
            with contextlib.redirect_stdout(io.StringIO()):
                lite.main(['--home', str(self.home), '--source', str(self.source), '--only', 'opencode', '--dry-run'])
        self.assertFalse(outside.exists())
        self.assertFalse(self.home.exists())

    def test_toml_layouts_and_effort_only(self):
        cfg = self.layout.config('codex')
        put(cfg, 'features.other = true\nmodel_instructions = """\n[features]\nmulti_agent = false\n"""\n[agents]\nenabled = false\n')
        original = lite.tomllib.loads(cfg.read_text())
        self.run_cli('--enable-codex-multi-agent', '--codex-subagent-effort', 'high')
        parsed = lite.tomllib.loads(cfg.read_text())
        self.assertEqual(parsed['model_instructions'], original['model_instructions'])
        self.assertTrue(parsed['features']['other'])
        self.assertNotIn('multi_agent', parsed['features'])
        self.assertTrue(parsed['agents']['enabled'])
        self.assertEqual(parsed['agents']['default_subagent_reasoning_effort'], 'high')
        self.run_cli()
        self.assertEqual(parsed, lite.tomllib.loads(cfg.read_text()))
        self.run_cli('--uninstall', '--only', 'codex')
        self.assertEqual(lite.tomllib.loads(cfg.read_text()), original)

    def test_explicit_legacy_multi_agent_setting_is_restored(self):
        cfg = self.layout.config('codex')
        put(cfg, 'features.multi_agent = false\n')
        self.run_cli('--only', 'codex', '--enable-codex-multi-agent')
        self.run_cli('--only', 'codex')
        self.assertTrue(lite.tomllib.loads(cfg.read_text())['features']['multi_agent'])
        self.run_cli('--only', 'codex', '--uninstall')
        self.assertEqual(lite.tomllib.loads(cfg.read_text()), {'features': {'multi_agent': False}})

    def test_uninstall_preserves_a_config_the_user_cleared(self):
        self.run_cli('--only', 'codex,opencode', '--enable-codex-multi-agent')
        files = {self.layout.config('codex'): '# I removed these settings.\n',
                 self.layout.config('opencode'): '{ /* No global permissions */ }\n'}
        for path, content in files.items():
            put(path, content)
        self.run_cli('--only', 'codex,opencode', '--uninstall')
        for path, content in files.items():
            self.assertEqual(path.read_bytes(), content.encode())

    def test_codex_setting_ownership_distinguishes_integers_from_booleans(self):
        cfg = self.layout.config('codex')
        self.run_cli('--only', 'codex', '--enable-codex-multi-agent')
        put(cfg, 'agents.enabled = 1\n')
        with self.assertRaisesRegex(lite.SetupError, 'User-modified owned setting'):
            self.run_cli('--only', 'codex')
        self.run_cli('--only', 'codex', '--uninstall')
        self.assertEqual(cfg.read_text(), 'agents.enabled = 1\n')
        self.run_cli('--only', 'codex', '--enable-codex-multi-agent')
        self.assertIs(lite.tomllib.loads(cfg.read_text())['agents']['enabled'], True)
        self.run_cli('--only', 'codex', '--uninstall')
        self.assertIs(type(lite.tomllib.loads(cfg.read_text())['agents']['enabled']), int)

    def test_inline_toml_preserves_original_values(self):
        cfg = self.layout.config('codex')
        put(cfg, 'features = { other = true }\nagents = { default_subagent_model = "old" }\n')
        self.run_cli('--enable-codex-multi-agent', '--codex-subagent-model', 'new')
        parsed = lite.tomllib.loads(cfg.read_text())
        self.assertEqual(parsed['agents']['default_subagent_model'], 'new')
        self.assertTrue(parsed['features']['other'])
        self.run_cli('--uninstall', '--only', 'codex')
        self.assertEqual(lite.tomllib.loads(cfg.read_text()), {'features': {'other': True}, 'agents': {'default_subagent_model': 'old'}})

    def test_codex_tuning_preserves_unicode_project_paths_and_escaped_del(self):
        cfg = self.layout.config('codex')
        put(cfg, '["\U0001f4be"]\nnote = "escaped\\u007f"\n[projects."C:/work/\U0001f4be"]\ntrust_level = "trusted"\n')
        original = lite.tomllib.loads(lite.read(cfg))
        self.run_cli('--only', 'codex', '--codex-subagent-effort', 'high')
        self.assertEqual(lite.tomllib.loads(lite.read(cfg))['projects'], original['projects'])
        self.run_cli('--only', 'codex', '--uninstall')
        self.assertEqual(lite.tomllib.loads(lite.read(cfg)), original)

    def test_symlink_config_format_survives_install_update_uninstall(self):
        cfg = self.layout.config('codex')
        target = self.base / 'dotfiles' / 'codex-config'
        put(target, 'model = "original"\n')
        cfg.parent.mkdir(parents=True)
        try:
            cfg.symlink_to(target)
        except OSError:
            self.skipTest('File symlinks require privileges on this platform')
        self.run_cli('--only', 'codex', '--enable-codex-multi-agent')
        self.assertTrue(lite.tomllib.loads(target.read_text())['agents']['enabled'])
        replacement = self.base / 'other-settings'
        replacement.write_bytes(target.read_bytes())
        cfg.unlink()
        cfg.symlink_to(replacement)
        with self.assertRaisesRegex(lite.SetupError, 'link target changed'):
            self.run_cli('--only', 'codex', '--uninstall')
        self.assertEqual(replacement.read_bytes(), target.read_bytes())
        cfg.unlink()
        cfg.symlink_to(target)
        self.run_cli('--only', 'codex')
        self.run_cli('--only', 'codex', '--uninstall')
        self.assertTrue(cfg.is_symlink())
        self.assertEqual(lite.tomllib.loads(target.read_text()), {'model': 'original'})

    def test_invalid_config_fails_before_writes(self):
        put(self.layout.config('opencode'), '{"permission": ["bad"]}')
        before = self.snapshot(self.home)
        with self.assertRaises(lite.SetupError):
            self.run_cli()
        self.assertEqual(before, self.snapshot(self.home))

    def test_duplicate_config_requires_explicit_selection(self):
        put(self.layout.opencode / 'opencode.json', '{}')
        put(self.layout.opencode / 'opencode.jsonc', '{}')
        with self.assertRaisesRegex(lite.SetupError, 'Both OpenCode'):
            self.run_cli()
        self.run_cli('--opencode-config', str(self.layout.opencode / 'opencode.jsonc'))
        self.assertEqual((self.layout.opencode / 'opencode.json').read_text(), '{}')

    def test_unowned_entry_is_not_overwritten(self):
        p = self.layout.entry('claude', 'superpowers-brainstorming')
        put(p, 'user command')
        with self.assertRaisesRegex(lite.SetupError, 'unowned'):
            self.run_cli()
        self.assertEqual(p.read_text(), 'user command')

    def test_modified_owned_entry_is_not_deleted(self):
        self.run_cli()
        p = self.layout.entry('claude', 'superpowers-brainstorming')
        p.write_text(p.read_text() + '\nuser edit')
        with self.assertRaisesRegex(lite.SetupError, 'User-modified'):
            self.run_cli('--uninstall')
        self.assertTrue(p.read_text().endswith('user edit'))

    def test_entry_created_or_edited_after_ownership_check_is_preserved(self):
        for harness in ('claude', 'codex'):
            path = self.layout.entry(harness, 'superpowers-brainstorming')
            if harness != 'claude':
                path = path / 'SKILL.md'
            for installed in (False, True):
                if installed:
                    self.run_cli('--only', harness)
                with self.subTest(harness=harness, installed=installed):
                    with patch.object(lite, 'check_collision', side_effect=lambda *_: put(path, 'concurrent edit')):
                        with self.assertRaisesRegex(lite.SetupError, 'Changed since'):
                            self.prepare('--only', harness)
                    self.assertEqual(path.read_text(), 'concurrent edit')
                if not installed:
                    path.unlink()
                    if harness != 'claude':
                        path.parent.rmdir()

    def test_manifest_change_while_loading_source_aborts_update(self):
        self.run_cli('--only', 'codex')
        fetch = lite.fetch_source
        def changed(*args):
            self.layout.manifest.write_text('concurrent edit')
            return fetch(*args)
        with patch.object(lite, 'fetch_source', side_effect=changed):
            with self.assertRaisesRegex(lite.SetupError, 'Changed since'):
                self.run_cli('--only', 'codex')
        self.assertEqual(self.layout.manifest.read_text(), 'concurrent edit')

    def test_duplicate_discovery_root_rejected(self):
        p = self.home / '.agents' / 'skills' / 'superpowers-brainstorming' / 'SKILL.md'
        put(p, 'user skill')
        with self.assertRaisesRegex(lite.SetupError, 'Conflicting discoverable'):
            self.run_cli('--only', 'opencode')

    def test_codex_finds_aliases_even_below_another_skill(self):
        root = self.layout.codex / 'skills/team'
        put(root / 'SKILL.md', '---\nname: team\ndescription: Parent\n---\nBody\n')
        nested = root / 'other/SKILL.md'
        put(nested, '---\nname: "superpowers-writing-plans"\ndescription: User skill\n---\nBody\n')
        before = self.snapshot(self.home)
        with self.assertRaisesRegex(lite.SetupError, 'Conflicting discoverable skill'):
            self.run_cli('--only', 'codex')
        self.assertEqual(self.snapshot(self.home), before)
        nested.unlink()
        put(root / 'notes.md', '---\nname: using-superpowers\n---\nExample\n')
        self.assertEqual(self.run_cli('--only', 'codex', '--audit'), 0)

    def test_codex_and_antigravity_check_declared_skill_names(self):
        for harness in ('codex', 'antigravity'):
            with self.subTest(harness=harness):
                path = self.home / '.agents/skills/alias/SKILL.md'
                put(path, "---\nname: 'using-superpowers'\ndescription: Bootstrap\n---\nBody\n")
                self.assertEqual(self.run_cli('--only', harness, '--audit'), 1)
                put(path, '---\nname: superpowers-brainstorming\ndescription: Duplicate\n---\nBody\n')
                with self.assertRaisesRegex(lite.SetupError, 'Conflicting discoverable skill'):
                    self.run_cli('--only', harness)
                self.assertFalse(self.layout.manifest.exists())

    def test_custom_opencode_directory_still_checks_xdg_skills(self):
        config = self.home / 'xdg'
        custom = self.home / 'extra'
        path = config / 'opencode/skills/team/using-superpowers/SKILL.md'
        put(path, '---\nname: using-superpowers\n---\nBootstrap\n')
        with patch.dict(os.environ, {'XDG_CONFIG_HOME': str(config), 'OPENCODE_CONFIG_DIR': str(custom)}), \
                patch.object(Path, 'home', return_value=self.home), patch.object(Path, 'cwd', return_value=self.home):
            layout = lite.Layout()
            self.assertEqual(layout.opencode, custom)
            self.assertTrue(lite.plugin_conflicts(layout, {'opencode'}))
            self.assertEqual(lite.plugin_conflicts(lite.Layout(self.home), {'opencode'}), [])

    def test_opencode_nested_skills_cannot_shadow_manual_entries(self):
        name = 'superpowers-brainstorming'
        for major, directory, declared in [('1', 'other', name), ('2', name, 'Other')]:
            path = self.layout.opencode / 'skills/team' / directory / 'SKILL.md'
            put(path, f'---\nname: {declared}\ndescription: User skill\n---\nBody\n')
            before = self.snapshot(self.home)
            with self.subTest(major=major), self.assertRaisesRegex(lite.SetupError, 'Conflicting discoverable'):
                self.run_cli('--only', 'opencode', '--opencode-version', major)
            self.assertEqual(self.snapshot(self.home), before)
            path.unlink()

    def test_opencode_v1_commands_take_precedence_over_skills(self):
        name = 'superpowers-brainstorming'
        config = json.dumps({'command': {name: {'template': 'User command'}}})
        for relative, content in [('commands/' + name + '.md', 'User command'),
                                  ('command/' + name + '.md', 'User command'),
                                  ('commands/other.md', f'---\nname: {name}\n---\nUser command'),
                                  ('opencode.jsonc', '// User config\n' + config),
                                  ('config.json', config)]:
            with self.subTest(relative=relative):
                path = self.layout.opencode / relative
                put(path, content)
                before = self.snapshot(self.home)
                with self.assertRaisesRegex(lite.SetupError, 'OpenCode v1 command'):
                    self.run_cli('--only', 'opencode', '--dry-run')
                self.run_cli('--only', 'opencode', '--name-prefix', 'lite-', '--dry-run')
                self.run_cli('--only', 'opencode', '--opencode-version', '2', '--dry-run')
                self.assertEqual(before, self.snapshot(self.home))
                path.unlink()

    def test_opencode_v1_finds_skills_inside_other_skills(self):
        parent = self.layout.opencode / 'skills/parent'
        put(parent / 'SKILL.md', '---\nname: parent\ndescription: Parent\n---\nBody\n')
        nested = parent / 'superpowers-brainstorming/SKILL.md'
        put(nested, '---\nname: superpowers-brainstorming\ndescription: Child\n---\nBody\n')
        with self.assertRaisesRegex(lite.SetupError, 'Conflicting discoverable'):
            self.run_cli('--only', 'opencode', '--dry-run')
        self.run_cli('--only', 'opencode', '--opencode-version', '2', '--dry-run')
        put(nested, '---\nname: using-superpowers\ndescription: Bootstrap\n---\nBody\n')
        self.assertEqual(self.run_cli('--only', 'opencode', '--audit'), 1)
        self.assertTrue(lite.plugin_conflicts(self.layout, {'opencode'}))
        self.assertEqual(self.run_cli('--only', 'opencode', '--opencode-version', '2', '--audit'), 0)

    def test_opencode_v2_root_skill_would_hide_all_entries(self):
        root = self.layout.opencode / 'skills/SKILL.md'
        put(root, '---\nname: root\ndescription: Root\n---\nBody\n')
        with self.assertRaisesRegex(lite.SetupError, 'prevents discovery'):
            self.run_cli('--only', 'opencode', '--opencode-version', '2')
        self.assertFalse(self.layout.manifest.exists())
        self.run_cli('--only', 'opencode', '--dry-run')

    def test_opencode_v1_checks_explicit_and_project_commands(self):
        config = self.base / 'custom.json'
        put(config, '{"command":{"superpowers-writing-plans":{"template":"Custom"}}}')
        with self.assertRaisesRegex(lite.SetupError, 'OpenCode v1 command'):
            self.run_cli('--only', 'opencode', '--opencode-config', str(config))
        project = self.base / 'project'
        put(project / '.opencode/commands/superpowers-writing-plans.md', 'Project')
        with patch.object(Path, 'cwd', return_value=project / 'nested'):
            self.run_cli('--only', 'opencode', '--dry-run')
            self.layout.isolated = False
            with self.assertRaisesRegex(lite.SetupError, 'OpenCode v1 command'):
                self.prepare('--only', 'opencode')
        self.assertFalse(self.layout.manifest.exists())

    def test_codex_audits_standalone_project_hooks(self):
        project = self.base / 'project'
        path = project / '.codex/hooks.json'
        put(path, '{"hooks":{"SessionStart":[{"hooks":[{"type":"command","command":"superpowers"}]}]}}')
        with patch.object(Path, 'cwd', return_value=project / 'nested'):
            self.assertFalse(lite.plugin_conflicts(self.layout, {'codex'}))
            self.layout.isolated = False
            self.assertIn(str(path), lite.plugin_conflicts(self.layout, {'codex'}))
            with self.assertRaisesRegex(lite.SetupError, 'bootstrap/plugin'):
                self.prepare('--only', 'codex')
            put(path, '{"hooks":{}}')
            self.assertFalse(lite.plugin_conflicts(self.layout, {'codex'}))

    def test_opencode_audits_standalone_and_nested_bootstraps(self):
        for relative in ('using-superpowers.md', 'team/using-superpowers/SKILL.md'):
            path = self.layout.opencode / 'skills' / relative
            put(path, '# Bootstrap\n')
            self.assertEqual(self.run_cli('--only', 'opencode', '--audit'), 1)
            path.unlink()

    def test_opencode_checks_default_claude_root_with_custom_claude_dir(self):
        self.layout.claude = self.base / 'custom-claude'
        path = self.home / '.claude/skills/using-superpowers/SKILL.md'
        put(path, '# Bootstrap\n')
        self.assertTrue(lite.plugin_conflicts(self.layout, {'opencode'}))

    def test_project_and_ancestor_collisions(self):
        project = self.base / 'project'
        child = project / 'nested'
        child.mkdir(parents=True)
        name = 'superpowers-brainstorming'
        cases = [('codex', '.agents/skills/' + name + '/SKILL.md'),
                 ('codex', '.codex/skills/' + name + '/SKILL.md'),
                 ('claude', '.claude/skills/' + name + '/SKILL.md'),
                 ('claude', '.claude/commands/' + name + '.md'),
                 ('opencode', '.opencode/skills/' + name + '.md')]
        self.layout.isolated = False
        for harness, relative in cases:
            with self.subTest(harness=harness, relative=relative):
                path = project / relative
                put(path, 'unrelated user skill')
                with patch.object(Path, 'cwd', return_value=child), self.assertRaisesRegex(lite.SetupError, 'Conflicting discoverable'):
                    lite.check_collision(self.layout, harness, name, self.layout.entry(harness, name), [])
                path.unlink()
                # Remove this fixture's empty skill directory before the next case.
                if path.name == 'SKILL.md':
                    path.parent.rmdir()

    def test_isolated_home_ignores_project_collisions(self):
        project = self.base / 'project'
        name = 'superpowers-brainstorming'
        put(project / '.agents' / 'skills' / name / 'SKILL.md', 'user skill')
        with patch.object(Path, 'cwd', return_value=project):
            lite.check_collision(self.layout, 'codex', name, self.layout.entry('codex', name), [])

    def test_bootstrap_config_and_discovered_plugin_detection(self):
        for mode in ['v1', 'v2', 'file']:
            with self.subTest(mode=mode):
                if mode == 'file':
                    p = self.layout.opencode / 'plugins' / 'superpowers.js'
                    put(p, 'export default {}')
                else:
                    p = self.layout.config('opencode')
                    put(p, json.dumps({'plugin' if mode == 'v1' else 'plugins': ['superpowers@git+https://github.com/obra/superpowers.git']}))
                with self.assertRaisesRegex(lite.SetupError, 'bootstrap/plugin'):
                    self.run_cli()
                p.unlink()

    def test_audit_finds_bootstrap_in_standard_discovery_roots(self):
        for harness, root in [('codex', self.layout.codex / 'skills'),
                              ('opencode', self.layout.claude / 'skills'),
                              ('claude', self.layout.claude / 'skills'),
                              ('pi', self.home / '.agents/skills'),
                              ('antigravity', self.home / '.agents/skills')]:
            with self.subTest(harness=harness):
                entry = root / 'using-superpowers/SKILL.md'
                put(entry, 'Upstream bootstrap')
                self.assertEqual(self.run_cli('--only', harness, '--audit'), 1)
                with self.assertRaisesRegex(lite.SetupError, 'full bootstrap'):
                    self.run_cli('--only', harness)
                entry.unlink()
                entry.parent.rmdir()
        self.assertFalse(self.layout.manifest.exists())

    def test_legacy_migration_cleans_only_owned_paths(self):
        shared = self.home / '.agents' / 'skills' / 'superpowers-brainstorming'
        put(shared / 'SKILL.md', 'old skill')
        put(shared / lite.MARKER, json.dumps({'source': lite.REPO, 'upstream_name': 'brainstorming', 'installed': 'old'}))
        link = self.layout.claude / 'skills' / shared.name
        link.parent.mkdir(parents=True)
        try:
            link.symlink_to(shared, target_is_directory=True)
        except OSError:
            shutil.copytree(shared, link)
        unrelated = self.home / '.agents' / 'skills' / 'unrelated' / 'SKILL.md'
        put(unrelated, 'untouched')
        put(self.layout.config('opencode'), '{"permission":{"skill":{"superpowers-brainstorming":"ask","unrelated":"allow"}}}')
        put(self.home / '.profile', 'user config\n# superpowers-lite:env:begin\nexport OPENCODE_DISABLE_CLAUDE_CODE_SKILLS=1\n# superpowers-lite:env:end\n')
        shell = self.home / '.bashrc'
        shell.write_bytes(b'\xef\xbb\xbf# User\r\n# superpowers-lite:env:begin\r\n'
                          b'export OPENCODE_DISABLE_CLAUDE_CODE_SKILLS=1\r\n# superpowers-lite:env:end\r\n# Keep')
        with self.assertRaisesRegex(lite.SetupError, 'Legacy shared'):
            self.run_cli()
        with self.assertRaisesRegex(lite.SetupError, 'must include'):
            self.run_cli('--migrate-legacy', '--only', 'codex')
        self.run_cli('--migrate-legacy')
        self.assertFalse(lite.exists(shared))
        self.assertFalse(lite.exists(link))
        self.assertEqual(unrelated.read_text(), 'untouched')
        self.assertEqual((self.home / '.profile').read_text(), 'user config\n')
        self.assertEqual(shell.read_bytes(), b'\xef\xbb\xbf# User\r\n# Keep')
        cfg = json.loads(self.layout.config('opencode').read_text())
        self.assertEqual(cfg['permission']['skill']['unrelated'], 'allow')
        self.assertEqual(cfg['permission']['skill']['superpowers-brainstorming'], 'deny')

    def test_wrong_source_marker_is_not_owned(self):
        p = self.home / '.agents' / 'skills' / 'superpowers-brainstorming'
        put(p / 'SKILL.md', 'untouched')
        put(p / lite.MARKER, '{}')
        with self.assertRaisesRegex(lite.SetupError, 'Conflicting discoverable'):
            self.run_cli('--migrate-legacy')
        self.assertTrue(p.exists())

    def test_shell_cleanup_requires_migration(self):
        shell = self.home / '.bashrc'
        block = ('# superpowers-lite:env:begin\nexport OPENCODE_DISABLE_CLAUDE_CODE_SKILLS=1\n'
                 '# superpowers-lite:env:end\n')
        put(shell, block)
        self.run_cli('--only', 'opencode')
        self.assertEqual(shell.read_text(), block)
        self.run_cli('--only', 'opencode', '--migrate-legacy')
        self.assertEqual(shell.read_text(), '')

    def test_migration_refuses_to_remove_edited_shell_blocks(self):
        shell = self.home / '.profile'
        put(shell, '# superpowers-lite:env:begin\nexport KEEP_THIS=yes\n'
                   '# superpowers-lite:env:begin\nexport OPENCODE_DISABLE_CLAUDE_CODE_SKILLS=1\n'
                   '# superpowers-lite:env:end\n')
        before = self.snapshot(self.home)
        with self.assertRaisesRegex(lite.SetupError, 'environment block'):
            self.run_cli('--only', 'opencode', '--migrate-legacy')
        self.assertEqual(self.snapshot(self.home), before)

    def test_uninstall_does_not_migrate_or_rewrite_unowned_files(self):
        self.run_cli('--only', 'opencode')
        legacy = self.home / '.agents/skills/old-skill' / lite.MARKER
        put(legacy, json.dumps({'source': lite.REPO, 'installed': 'old'}))
        fish = self.home / '.config/fish/conf.d/superpowers-lite.fish'
        put(fish, f'set -gx {lite.ENV_VAR} 1\n')
        path = self.layout.opencode / 'AGENTS.md'
        note = b'<!-- superpowers-lite:old:begin -->\nKeep this.\n<!-- superpowers-lite:old:end -->\n'
        path.write_bytes(path.read_bytes() + note)
        self.run_cli('--only', 'opencode', '--uninstall')
        self.assertTrue(legacy.exists())
        self.assertEqual(fish.read_text(), f'set -gx {lite.ENV_VAR} 1\n')
        self.assertEqual(path.read_bytes(), note)

    def test_name_length_and_harness_typo(self):
        with self.assertRaisesRegex(lite.SetupError, 'invalid final name'):
            self.run_cli('--name-prefix', 'x' * 64 + '-')
        with self.assertRaisesRegex(lite.SetupError, '--only accepts'):
            self.run_cli('--only', 'codex,typo')
        self.assertFalse(self.home.exists())

    def test_transaction_rolls_back_every_target(self):
        self.run_cli()
        before = {h: self.snapshot(getattr(self.layout, h)) for h in lite.HARNESSES}
        manifest = self.layout.manifest.read_bytes()
        plan, _, _ = self.prepare('--skills', 'verification-before-completion')
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(OSError, 'Injected'):
            plan.apply(fail_after=4)
        for h in lite.HARNESSES:
            self.assertEqual(before[h], self.snapshot(getattr(self.layout, h)))
        self.assertEqual(manifest, self.layout.manifest.read_bytes())
        self.assertFalse((self.layout.store / 'install.lock').exists())
        self.assertFalse(list(self.home.rglob('.superpowers-lite-new-*')))
        self.assertFalse(list(self.home.rglob('.superpowers-lite-old-*')))

    def test_update_refuses_user_changed_owned_permission(self):
        self.run_cli()
        path = self.layout.config('opencode')
        config = json.loads(path.read_text())
        config['permission']['skill']['superpowers-brainstorming'] = 'allow'
        path.write_text(json.dumps(config))
        before = self.snapshot(self.home)
        with self.assertRaisesRegex(lite.SetupError, 'User-modified owned setting'):
            self.run_cli()
        self.assertEqual(before, self.snapshot(self.home))
        self.run_cli('--uninstall', '--only', 'opencode')
        self.assertEqual(json.loads(path.read_text())['permission']['skill']['superpowers-brainstorming'], 'allow')

    def test_update_refuses_user_deleted_owned_permission(self):
        self.run_cli()
        path = self.layout.config('opencode')
        config = json.loads(path.read_text())
        del config['permission']['skill']['superpowers-brainstorming']
        path.write_text(json.dumps(config))
        before = self.snapshot(self.home)
        with self.assertRaisesRegex(lite.SetupError, 'User-modified owned setting'):
            self.run_cli()
        self.assertEqual(before, self.snapshot(self.home))

    def test_old_unmarked_bootstrap_instructions_block_install(self):
        put(self.layout.codex / 'AGENTS.md', 'Run ~/.codex/superpowers/superpowers-codex bootstrap before work.\n')
        before = self.snapshot(self.home)
        with self.assertRaisesRegex(lite.SetupError, 'unmarked Superpowers bootstrap'):
            self.run_cli()
        self.assertEqual(before, self.snapshot(self.home))

    def test_malformed_manifest_fails_without_writes(self):
        self.run_cli()
        state = self.manifest()
        state['harnesses']['codex']['entries']['superpowers-brainstorming'] = {}
        self.layout.manifest.write_text(json.dumps(state))
        before = self.snapshot(self.home)
        with self.assertRaisesRegex(lite.SetupError, 'Invalid entry ownership record'):
            self.run_cli()
        self.assertEqual(before, self.snapshot(self.home))

    def test_recover_interrupted_apply_and_repeat_recovery(self):
        self.run_cli()
        before = {h: self.snapshot(getattr(self.layout, h)) for h in lite.HARNESSES}
        manifest = self.layout.manifest.read_bytes()
        plan, _, _ = self.prepare('--skills', 'verification-before-completion')
        # Simulate a process killed during apply: rollback cannot run in that process.
        with patch.object(lite, 'rollback', side_effect=OSError('process gone')):
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(OSError, 'process gone'):
                plan.apply(fail_after=4)
        self.assertTrue((self.layout.store / 'install.lock').exists())
        self.run_cli('--recover')
        for h in lite.HARNESSES:
            self.assertEqual(before[h], self.snapshot(getattr(self.layout, h)))
        self.assertEqual(manifest, self.layout.manifest.read_bytes())
        self.assertFalse((self.layout.store / 'install.lock').exists())
        with self.assertRaisesRegex(lite.SetupError, 'No interrupted'):
            self.run_cli('--recover')

    def test_recover_early_initialization_windows(self):
        lock = self.layout.store / 'install.lock'
        for phase in ('empty', 'planning', 'directory', 'temporary-journal'):
            with self.subTest(phase=phase):
                ident = ('%032x' % len(phase))
                tx = self.layout.store / 'transactions' / ident
                put(lock, '' if phase == 'empty' else json.dumps({'pid': 12345, 'transaction': ident}))
                if phase in ('directory', 'temporary-journal'):
                    tx.mkdir(parents=True, exist_ok=True)
                if phase == 'temporary-journal':
                    put(tx / 'journal.tmp', '{"schema": 2, "status": "preparing", "items": []}')
                self.run_cli('--recover')
                self.assertFalse(lock.exists())
        self.run_cli()

    def test_initial_journal_failure_releases_lock(self):
        plan, _, _ = self.prepare()
        with patch.object(lite.os, 'replace', side_effect=OSError('journal failure')):
            with self.assertRaisesRegex(OSError, 'journal failure'):
                plan.apply()
        self.assertFalse((self.layout.store / 'install.lock').exists())
        self.assertFalse(self.layout.manifest.exists())
        self.run_cli()

    def test_missing_journal_with_backup_is_not_cleared(self):
        ident = 'a' * 32
        lock = self.layout.store / 'install.lock'
        put(lock, json.dumps({'pid': 12345, 'transaction': ident}))
        put(self.layout.store / 'transactions' / ident / 'backups' / '0', 'original')
        with self.assertRaisesRegex(lite.SetupError, 'unexpected transaction files'):
            self.run_cli('--recover')
        self.assertTrue(lock.exists())

    def test_recover_committed_backup_cleanup(self):
        self.run_cli()
        plan, _, _ = self.prepare('--skills', 'verification-before-completion')
        with patch.object(lite, 'archive_backups', side_effect=OSError('process gone')):
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(OSError, 'process gone'):
                plan.apply()
        committed = self.layout.manifest.read_bytes()
        lock = self.layout.store / 'install.lock'
        tx = self.layout.store / 'transactions' / json.loads(lock.read_text())['transaction']
        # A cross-volume archive can leave a complete copy on both sides.
        journal = json.loads((tx / 'journal.json').read_text())
        i, backup = next((i, Path(item['backup'])) for i, item in enumerate(journal['items'])
                         if item['path'] == str(self.layout.manifest))
        archived = tx / 'backups' / str(i)
        archived.parent.mkdir()
        shutil.copy2(backup, archived)
        self.run_cli('--recover')
        self.assertEqual(lite.fingerprint(archived), journal['items'][i]['before'])
        self.assertEqual(committed, self.layout.manifest.read_bytes())
        self.assertFalse((self.layout.store / 'install.lock').exists())
        self.assertFalse(list(self.home.rglob('.superpowers-lite-old-*')))

    def test_committed_recovery_checks_pending_and_archived_backups(self):
        path = self.layout.codex / 'AGENTS.md'
        put(path, 'original')
        plan = lite.Plan(self.layout.store)
        plan.add(path, b'replacement')
        with patch.object(lite, 'archive_backups', side_effect=OSError('process gone')):
            with self.assertRaisesRegex(OSError, 'process gone'):
                plan.apply()
        lock = self.layout.store / 'install.lock'
        tx = self.layout.store / 'transactions' / json.loads(lock.read_text())['transaction']
        backup, = path.parent.glob('.superpowers-lite-old-*')
        archived = tx / 'backups' / '0'
        backup.unlink()
        with self.assertRaisesRegex(lite.SetupError, 'Missing backup'):
            self.run_cli('--recover')
        put(backup, 'edited')
        with self.assertRaisesRegex(lite.SetupError, 'Backup changed'):
            self.run_cli('--recover')
        put(backup, 'original')
        put(archived, 'unrelated')
        with self.assertRaisesRegex(lite.SetupError, 'archive'):
            self.run_cli('--recover')
        self.assertEqual(archived.read_bytes(), b'unrelated')
        self.assertEqual(backup.read_bytes(), b'original')
        backup.unlink()
        with self.assertRaisesRegex(lite.SetupError, 'archive'):
            self.run_cli('--recover')
        self.assertTrue(lock.exists())
        put(archived, 'original')
        self.run_cli('--recover')
        self.assertFalse(lock.exists())
        self.assertEqual(path.read_bytes(), b'replacement')

    def test_committed_recovery_verifies_archived_link_target(self):
        link = self.home / 'old-link'
        self.home.mkdir()
        try:
            link.symlink_to('relative-target')
        except OSError:
            self.skipTest('File symlink privilege unavailable')
        plan = lite.Plan(self.layout.store)
        plan.add(link, None)
        archive = lite.archive_backups

        def interrupted(tx, journal):
            archive(tx, journal)
            raise OSError('process gone')

        with patch.object(lite, 'archive_backups', side_effect=interrupted):
            with self.assertRaisesRegex(OSError, 'process gone'):
                plan.apply()
        record, = self.layout.store.rglob('0.link.json')
        original = record.read_bytes()
        record.write_bytes(original.replace(b'relative-target', b'other-target'))
        with self.assertRaisesRegex(lite.SetupError, 'archive'):
            self.run_cli('--recover')
        record.write_bytes(original)
        self.run_cli('--recover')
        self.assertFalse(lite.exists(link))
        self.assertFalse((self.layout.store / 'install.lock').exists())

    def test_recovery_cannot_report_success_with_a_missing_original(self):
        path = self.layout.codex / 'AGENTS.md'
        put(path, 'Original\n')
        plan = lite.Plan(self.layout.store)
        plan.add(path, b'Replacement\n')
        with patch.object(lite, 'rollback', side_effect=OSError('process gone')):
            with self.assertRaisesRegex(OSError, 'process gone'):
                plan.apply(fail_after=1)
        backup, = path.parent.glob('.superpowers-lite-old-*')
        saved = backup.read_bytes()
        backup.unlink()
        with self.assertRaisesRegex(lite.SetupError, 'Missing backup'):
            self.run_cli('--recover')
        self.assertTrue((self.layout.store / 'install.lock').exists())
        self.assertEqual(path.read_bytes(), b'Replacement\n')
        backup.write_bytes(b'Edited backup\n')
        with self.assertRaisesRegex(lite.SetupError, 'Backup changed'):
            self.run_cli('--recover')
        self.assertEqual(path.read_bytes(), b'Replacement\n')
        backup.write_bytes(saved)
        self.run_cli('--recover')
        self.assertEqual(path.read_bytes(), b'Original\n')

    def test_concurrent_edit_before_commit_preserved(self):
        self.run_cli()
        plan, _, _ = self.prepare('--skills', 'verification-before-completion')
        p = self.layout.entry('claude', 'superpowers-brainstorming')
        p.write_text('concurrent change')
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(lite.SetupError, 'Changed since'):
            plan.apply()
        self.assertEqual(p.read_text(), 'concurrent change')

    def test_config_edit_during_planning_is_preserved(self):
        cfg = self.layout.config('codex')
        put(cfg, 'model = "original"\n')
        original = lite.ConfigEdit.result
        def user_edit(edit):
            result = original(edit)
            if edit.path == cfg:
                put(cfg, 'model = "user-choice"\n')
            return result
        with patch.object(lite.ConfigEdit, 'result', user_edit):
            with self.assertRaisesRegex(lite.SetupError, 'Changed since reading'):
                self.run_cli('--only', 'codex', '--enable-codex-multi-agent')
        self.assertEqual(lite.tomllib.loads(cfg.read_text()), {'model': 'user-choice'})
        self.assertFalse(self.layout.manifest.exists())

    def test_config_created_during_planning_is_preserved(self):
        cfg = self.layout.config('opencode')
        original = lite.ConfigEdit.result
        def user_create(edit):
            result = original(edit)
            if edit.path == cfg:
                put(cfg, '{"model":"user-choice"}')
            return result
        with patch.object(lite.ConfigEdit, 'result', user_create):
            with self.assertRaisesRegex(lite.SetupError, 'Changed since reading'):
                self.run_cli('--only', 'opencode')
        self.assertEqual(json.loads(cfg.read_text()), {'model': 'user-choice'})

    def test_uninstall_one_harness_keeps_other_libraries(self):
        self.run_cli()
        before = self.manifest()
        self.run_cli('--uninstall', '--only', 'codex', '--prune')
        after = self.manifest()
        self.assertNotIn('codex', after['harnesses'])
        for h in ['claude', 'opencode']:
            self.assertEqual(before['harnesses'][h], after['harnesses'][h])
            self.assertTrue((self.layout.store / 'bundles' / after['harnesses'][h]['bundle']).exists())

    def test_full_uninstall_prunes_owned_libraries(self):
        self.run_cli()
        self.run_cli('--uninstall', '--prune')
        self.assertEqual(self.manifest()['harnesses'], {})
        self.assertEqual(list((self.layout.store / 'bundles').iterdir()), [])
        self.assertFalse(self.layout.config('opencode').exists())

    def test_deferred_prune_after_last_uninstall_verifies_unused_libraries(self):
        prune = ['--home', str(self.home), '--uninstall', '--prune']
        with self.assertRaisesRegex(lite.SetupError, 'No selected harness'):
            lite.main(prune)
        self.assertFalse(self.home.exists())
        self.run_cli('--only', 'codex')
        bundle = self.layout.store / 'bundles' / self.manifest()['harnesses']['codex']['bundle']
        self.run_cli('--only', 'codex', '--uninstall')
        self.assertTrue(bundle.is_dir())
        with contextlib.redirect_stdout(io.StringIO()):
            lite.main(prune + ['--dry-run'])
            self.assertTrue(bundle.is_dir())
            note = bundle / 'user-note.md'
            put(note, 'Keep this.\n')
            with self.assertRaisesRegex(lite.SetupError, 'Refusing to prune'):
                lite.main(prune)
            self.assertTrue(note.is_file())
            note.unlink()
            lite.main(prune)
        self.assertFalse(bundle.exists())
        self.assertEqual(self.manifest()['harnesses'], {})

    def test_upgrading_to_a_new_bundle_checks_the_previous_library(self):
        self.run_cli('--only', 'codex')
        bundle = self.layout.store / 'bundles' / self.manifest()['harnesses']['codex']['bundle']
        put(bundle / 'local.md', 'My edits\n')
        put(self.source / 'skills/brainstorming/new.md', 'Upstream addition\n')
        before = self.snapshot(self.home)
        with self.assertRaisesRegex(lite.SetupError, 'Private library was modified'):
            self.run_cli('--only', 'codex')
        self.assertEqual(self.snapshot(self.home), before)
        self.run_cli('--only', 'codex', '--uninstall')
        self.assertTrue((bundle / 'local.md').is_file())


class FormatTests(unittest.TestCase):
    def test_jsonc_escaped_strings_and_comments(self):
        data = {'a': 'quote " literal,] // /*', 'b': '\\path,}', 'c': ['x', 'y']}
        raw = '// header\n' + json.dumps(data)[:-1] + ', /*end*/}'
        self.assertEqual(lite.load_json(raw), data)

    def test_json_duplicate_keys_rejected(self):
        with self.assertRaises(lite.SetupError):
            lite.load_json('{"x":1,"x":2}')

    def test_unterminated_comment_rejected(self):
        with self.assertRaises(lite.SetupError):
            lite.load_json('{"x":1 /* no end')

    def test_toml_roundtrip_all_value_types(self):
        text = '''title = "value\\ntext"
date = 2026-09-24
time = 12:00:00
timestamp = 2026-09-24T12:00:00Z
float = 1.25
inf = inf
nan = nan
"odd key" = true
[[tools]]
name = "one"
[[tools]]
name = "two"
[nested."a.b"]
array = [1, 2, 3]
'''
        result = lite.dump_toml(lite.tomllib.loads(text))
        self.assertEqual(lite.dump_toml(lite.tomllib.loads(result.decode())), result)

    def test_zip_extract_modes_and_path_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = io.BytesIO()
            with zipfile.ZipFile(data, 'w') as z:
                info = zipfile.ZipInfo('repo/script')
                info.external_attr = (stat.S_IFREG | 0o755) << 16
                z.writestr(info, '#!/bin/sh\necho ok\n')
            root = lite.extract_archive(data.getvalue(), Path(tmp) / 'good')
            if os.name != 'nt':
                self.assertTrue((root / 'script').stat().st_mode & stat.S_IXUSR)
            data = io.BytesIO()
            with zipfile.ZipFile(data, 'w') as z:
                z.writestr('../escape', 'bad')
            with self.assertRaises(lite.SetupError):
                lite.extract_archive(data.getvalue(), Path(tmp) / 'bad')
            self.assertFalse((Path(tmp) / 'escape').exists())


class RefUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='lite-ref-tests-')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.previous = self.base / 'previous-source'
        self.candidate = self.base / 'candidate-source'
        for name in lite.DEFAULT_SKILLS:
            put(self.previous / 'skills' / name / 'SKILL.md', f'---\nname: {name}\ndescription: Example\n---\nFollow the workflow.\n')
        put(self.previous / 'skills/brainstorming/scripts/helper', '#!/bin/sh\necho original\n')
        put(self.previous / 'skills/brainstorming/reviewer.md', 'Review {{TASK}} carefully.\n')
        shutil.copytree(self.previous, self.candidate)
        self.script = self.base / 'superpowers-lite.py'
        self.original = (f"# preserve this file\r\nDEFAULT_REF = '{lite.DEFAULT_REF}'\r\n# trailing comment\r\n").encode()
        self.script.write_bytes(self.original)
        self.latest = 'a' * 40
        self.actual_fetch = lite.fetch_source

    def fetch(self, ref, local, temporary):
        if local:
            return self.actual_fetch(ref, local, temporary)
        temporary.mkdir(parents=True)
        return (self.candidate if ref == 'HEAD' else self.previous), {'git_commit': self.latest if ref == 'HEAD' else lite.DEFAULT_REF}

    def update(self, dry_run=False):
        with patch.object(lite, '__file__', str(self.script)), patch.object(lite, 'fetch_source', side_effect=self.fetch), contextlib.redirect_stdout(io.StringIO()):
            lite.update_default_ref(dry_run)

    def assert_rejected(self, message):
        with self.assertRaisesRegex(lite.SetupError, message):
            self.update()
        self.assertEqual(self.script.read_bytes(), self.original)
        self.assertFalse((self.base / '.superpowers-lite-ref.lock').exists())

    def test_prose_update_runs_installation_checks_and_only_changes_pin(self):
        put(self.previous / 'package.json', '{"version":"7.0.0","type":"module"}')
        put(self.candidate / 'package.json', '{"version":"7.1.0","type":"module"}')
        path = self.candidate / 'skills/brainstorming/SKILL.md'
        put(path, path.read_text() + '\nClarify the desired outcome with the user.\n')
        self.update()
        self.assertEqual(self.script.read_bytes(), self.original.replace(lite.DEFAULT_REF.encode(), self.latest.encode()))

    @unittest.skipIf(os.name == 'nt', 'POSIX executable permission check')
    def test_update_preserves_script_permissions(self):
        self.script.chmod(0o750)
        self.update()
        self.assertEqual(stat.S_IMODE(self.script.stat().st_mode), 0o750)

    def test_dry_run_preserves_script(self):
        self.update(dry_run=True)
        self.assertEqual(self.script.read_bytes(), self.original)

    def test_current_pin_does_not_rewrite_script(self):
        self.latest = lite.DEFAULT_REF
        self.update()
        self.assertEqual(self.script.read_bytes(), self.original)

    def test_removed_template_is_reported(self):
        (self.candidate / 'skills/brainstorming/reviewer.md').unlink()
        self.assert_rejected('Removed bundled file: skills/brainstorming/reviewer.md')

    def test_changed_helper_is_reported(self):
        put(self.candidate / 'skills/brainstorming/scripts/helper', '#!/bin/sh\necho changed\n')
        self.assert_rejected('Changed helper')

    def test_node_module_type_change_requires_review(self):
        put(self.previous / 'package.json', '{"type":"module"}')
        put(self.candidate / 'package.json', '{"type":"commonjs"}')
        self.assert_rejected('Changed helper or non-prose asset requires review: package.json')

    def test_visual_companion_cannot_lose_its_version_on_update(self):
        put(self.previous / 'package.json', '{"type":"module","version":"7.1.0"}')
        for package in ({'type': 'module'}, {'type': 'module', 'version': ''}):
            with self.subTest(package=package):
                put(self.candidate / 'package.json', json.dumps(package))
                self.assert_rejected('package.json')

    def test_new_helper_requires_review(self):
        put(self.candidate / 'skills/brainstorming/scripts/new-helper', '#!/bin/sh\necho new\n')
        self.assert_rejected('Added helper')

    def test_behavioral_metadata_is_reported(self):
        put(self.candidate / 'skills/brainstorming/SKILL.md', '---\nname: brainstorming\nhooks: {}\n---\nDo work.\n')
        self.assert_rejected('unsupported upstream frontmatter')

    def test_indented_behavioral_metadata_is_reported(self):
        put(self.candidate / 'skills/brainstorming/SKILL.md',
            '---\n# Upstream header\n  name: brainstorming\n  hooks: {}\n---\nDo work.\n')
        self.assert_rejected('unsupported upstream frontmatter')

    def test_changed_executable_example_is_reported(self):
        path = self.candidate / 'skills/brainstorming/SKILL.md'
        put(path, path.read_text() + '\n```sh\nnew-helper --changed-interface\n```\n')
        self.assert_rejected('Executable/example code blocks changed')

    def test_new_broken_reference_is_reported(self):
        path = self.candidate / 'skills/brainstorming/SKILL.md'
        put(path, path.read_text() + '\nRead [instructions](missing.md).\n')
        self.assert_rejected('New unresolved reference.*missing.md')

    def test_new_missing_skill_reference_is_reported(self):
        path = self.candidate / 'skills/brainstorming/SKILL.md'
        put(path, path.read_text() + '\nUse superpowers:missing-skill.\n')
        self.assert_rejected('New unresolved reference.*superpowers:missing-skill')

    def test_helper_commands_in_references_use_the_skill_directory(self):
        reference = self.candidate / 'skills/brainstorming/references/review.md'
        put(reference, 'Run `bash scripts/helper ARG` and `scripts/helper`. Read [notes](notes.md).\n')
        put(reference.with_name('notes.md'), 'Extra instructions.\n')
        self.assertEqual(lite.unresolved_references(self.candidate), set())
        put(reference, 'Run `bash scripts/missing ARG`.\n')
        self.assert_rejected('New unresolved reference.*scripts/missing')

    def test_updater_exercises_nondefault_entries(self):
        # A new upstream skill must work with Lite's default prefix as well.
        name = 'a' * 60
        put(self.candidate / 'skills' / name / 'SKILL.md', f'---\nname: {name}\n---\nUse this skill.\n')
        self.assert_rejected('invalid final name')

    def test_existing_unresolved_reference_does_not_block_prose(self):
        for root in (self.previous, self.candidate):
            path = root / 'skills/brainstorming/SKILL.md'
            put(path, path.read_text() + '\n[repository docs](../../docs/guide.md)\n')
        self.update()

    def test_template_substitution_changes_are_reported(self):
        put(self.candidate / 'skills/brainstorming/reviewer.md', 'Review {{DIFFERENT_TASK}} carefully.\n')
        self.assert_rejected('Template/runtime substitutions changed')

    def test_bracketed_prompt_fields_are_checked_outside_code_blocks(self):
        path = 'skills/brainstorming/reviewer.md'
        put(self.previous / path, 'Read [BRIEF_FILE]. Write [REPORT_FILE].\n')
        put(self.candidate / path, 'Read [TASK_FILE]. Write [REPORT_FILE].\n')
        self.assert_rejected('Template/runtime substitutions changed')

    def test_repeated_prompt_field_cannot_disappear(self):
        path = 'skills/brainstorming/reviewer.md'
        put(self.previous / path, 'Read [BRIEF_FILE]. Cite [BRIEF_FILE].\n')
        put(self.candidate / path, 'Read [BRIEF_FILE].\n')
        self.assert_rejected('Template/runtime substitutions changed')

    def test_indented_bash_fence_inside_reviewer_prompt(self):
        # Superpowers 7.1 embeds an indented Bash example in a fenced prompt.
        path = 'skills/brainstorming/reviewer.md'
        prompt = '```\nReviewer:\n    ```bash\n    git diff [BASE_SHA]..[HEAD_SHA]\n    ```\n    Check the plan.\n```\n'
        put(self.previous / path, prompt)
        put(self.candidate / path, 'Read the [FAQ](#faq).\n' + prompt)
        with patch.object(lite, 'validate_ref_installations'):
            self.update(dry_run=True)
        put(self.candidate / path, prompt.replace('git diff', 'git log'))
        self.assert_rejected('Executable/example code blocks changed')
        put(self.candidate / path, prompt.removesuffix('```\n'))
        self.assert_rejected('Unclosed Markdown code fence')

    def test_failed_installation_validation_preserves_pin(self):
        with patch.object(lite, 'validate_ref_installations', side_effect=lite.SetupError('fixture incompatibility')):
            self.assert_rejected('fixture incompatibility')

    def test_concurrent_script_edit_is_preserved(self):
        def edit(*args):
            self.script.write_bytes(self.original + b'# user edit\n')
        with patch.object(lite, 'validate_ref_installations', side_effect=edit):
            with self.assertRaisesRegex(lite.SetupError, 'changed during validation'):
                self.update()
        self.assertTrue(self.script.read_bytes().endswith(b'# user edit\n'))

    def test_network_failure_cleans_up_lock(self):
        with patch.object(lite, '__file__', str(self.script)), patch.object(lite, 'fetch_source', side_effect=OSError('network unavailable')):
            with self.assertRaisesRegex(OSError, 'network unavailable'):
                lite.update_default_ref()
        self.assertEqual(self.script.read_bytes(), self.original)
        self.assertFalse((self.base / '.superpowers-lite-ref.lock').exists())

    def test_replacement_failure_preserves_script_and_cleans_stage(self):
        with patch.object(lite, 'validate_ref_installations'), patch.object(lite.os, 'replace', side_effect=OSError('replacement failure')):
            with self.assertRaisesRegex(OSError, 'replacement failure'):
                self.update()
        self.assertEqual(self.script.read_bytes(), self.original)
        self.assertFalse(list(self.base.glob('.superpowers-ref-*')))
        self.assertFalse((self.base / '.superpowers-lite-ref.lock').exists())

    def test_concurrent_updater_cannot_remove_existing_lock(self):
        lock = self.base / '.superpowers-lite-ref.lock'
        put(lock, '')
        with self.assertRaisesRegex(lite.SetupError, 'updater lock exists'):
            self.update()
        self.assertTrue(lock.exists())
        self.assertEqual(self.script.read_bytes(), self.original)

    def test_updater_rejects_install_flags(self):
        with self.assertRaisesRegex(lite.SetupError, 'accepts only --dry-run'):
            lite.main(['--update-default-ref', '--only', 'codex'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
