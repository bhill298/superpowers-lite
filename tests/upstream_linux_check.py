"""Exercise the pinned helpers on Linux or with Git Bash on Windows."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lite_test_support import lite


def command(argv, cwd):
    result = subprocess.run(argv, cwd=cwd, capture_output=True, encoding='utf-8')
    if result.returncode:
        raise AssertionError(f'{argv}: {result.returncode}\n{result.stdout}\n{result.stderr}')
    return result.stdout


def check_visuals(bundle, base):
    # render-graphs writes into the input directory. Use a disposable copy
    # so the installed private library stays byte-for-byte intact.
    skills = bundle / 'skills'
    example = base / 'subagent-driven-development'
    example.mkdir()
    shutil.copyfile(skills / example.name / 'SKILL.md', example / 'SKILL.md')
    render = ['node', str(skills / 'writing-skills/render-graphs.js'), str(example)]
    command(render, base)
    command([*render, '--combine'], base)
    for name in ('when_to_use.svg', 'process.svg', 'subagent_driven_development_combined.svg'):
        assert b'<svg' in (example / 'diagrams' / name).read_bytes()

    session = base / 'visual session'
    env = {k: v for k, v in os.environ.items() if not k.startswith('BRAINSTORM_')}
    env.update({'BRAINSTORM_DIR': str(session), 'BRAINSTORM_HOST': '127.0.0.1',
                'BRAINSTORM_URL_HOST': '127.0.0.1', 'SUPERPOWERS_DISABLE_TELEMETRY': '1'})
    # The companion picks a random high port, which Windows can reserve.
    # Ask the OS for an available one. The companion prints 0 if given 0.
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        env['BRAINSTORM_PORT'] = str(sock.getsockname()[1])
    server = skills / 'brainstorming/scripts/server.cjs'
    with subprocess.Popen(['node', str(server)], cwd=base, env=env, stdout=subprocess.DEVNULL) as proc:
        try:
            deadline = time.monotonic() + 15
            while proc.poll() is None and time.monotonic() < deadline:
                try:
                    info = json.loads((session / 'state/server-info').read_bytes())
                    break
                except (FileNotFoundError, json.JSONDecodeError):
                    time.sleep(0.1)
            else:
                raise AssertionError('Visual companion did not start')
            url = f'http://127.0.0.1:{info["port"]}/'
            assert info['url'].startswith(url)
            client = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor())
            with client.open(info['url'], timeout=5) as response:
                assert response.status == 200
            (session / 'content/screen.html').write_text('<h1>Fixture screen</h1>', encoding='utf-8')
            with client.open(url, timeout=5) as response:
                page = response.read().decode('utf-8')
            version = json.loads((bundle / 'package.json').read_bytes())['version']
            assert 'Fixture screen' in page and f'Superpowers v{version}' in page
        finally:
            proc.terminate()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--git-bash', type=Path, help='path to Git for Windows bin/bash.exe')
    parser.add_argument('--visuals', action='store_true', help='also test the visual companion and graph renderer with Node and Graphviz')
    args = parser.parse_args()
    shell = []
    if os.name == 'nt':
        if not args.git_bash or not args.git_bash.is_file():
            parser.error('On Windows, specify --git-bash with the path to Git for Windows bin/bash.exe')
        shell = [str(args.git_bash.resolve())]
        utilities = args.git_bash.resolve().parents[1] / 'usr/bin'
        os.environ['PATH'] = str(utilities) + os.pathsep + os.environ['PATH']
    os.environ['GIT_CONFIG_GLOBAL'] = os.devnull
    with tempfile.TemporaryDirectory(prefix='lite-upstream-') as temp:
        base = Path(temp)
        home = base / 'home with spaces'
        with contextlib.redirect_stdout(io.StringIO()) as log:
            lite.main(['--home', str(home), '--only', ','.join(lite.HARNESSES), '--opencode-version', '1'])
        layout = lite.Layout(str(home))
        state = json.loads(layout.manifest.read_text())
        record = state['harnesses']['codex']
        assert record['provenance']['git_commit'] == lite.DEFAULT_REF
        bundle = layout.store / 'bundles' / record['bundle']
        assert lite.fingerprint(bundle) == record['bundle']
        # The updater usually parses only changed files. Check that it can
        # compare every template in this release on the next pin update.
        markdown = list(bundle.rglob('*.md'))
        for path in markdown:
            try:
                lite.markdown_contract(lite.read(path))
            except lite.SetupError as exc:
                raise AssertionError(f'{path.relative_to(bundle)}: {exc}') from exc
        for relative in ('brainstorming/builder-check-prompt.md',
                         'subagent-driven-development/references/branch-guard.md',
                         'subagent-driven-development/references/preflight.md',
                         'subagent-driven-development/references/final-review.md',
                         'writing-skills/references/discovery.md'):
            assert (bundle / 'skills' / relative).is_file(), relative
        repo = base / 'work project'
        repo.mkdir()
        command(['git', 'init', '-q', str(repo)], base)
        command(['git', 'config', 'user.name', 'Installer test'], repo)
        command(['git', 'config', 'user.email', 'installer-test@example.invalid'], repo)
        plan = repo / 'plan.md'
        plan.write_text('# Plan\n\n## Task 1: Verify installation\n\n- [ ] Run deterministic check.\n'
                        '\n## Task 2: Separate task\n\n- [ ] Another check.\n')
        command(['git', 'add', 'plan.md'], repo)
        command(['git', 'commit', '-q', '-m', 'fixture'], repo)
        scripts = bundle / 'skills' / 'executing-plans' / 'scripts'
        sdd = bundle / 'skills/subagent-driven-development/scripts'
        started = command([*shell, (scripts / 'task-start').as_posix(), plan.as_posix(), '1'], repo)
        base_commit = command(['git', 'rev-parse', 'HEAD'], repo).strip()
        assert f'base: {base_commit}' in started, started
        brief = Path(started.splitlines()[0].removeprefix('brief: '))
        workspace = brief.parent
        assert workspace == repo / '.superpowers/sdd/plan', started
        assert 'Run deterministic check.' in brief.read_text() and 'Separate task' not in brief.read_text()
        second = repo / 'other/plan.md'
        second.parent.mkdir()
        second.write_text('# Other plan\n')
        other = command([*shell, (sdd / 'sdd-workspace').as_posix(), '-C', repo.as_posix(), 'other/plan.md'], base)
        assert Path(other.strip()) != workspace and Path(other.strip()).is_dir()
        (repo / 'result.txt').write_text('implementation fixture\n')
        command(['git', 'add', 'result.txt'], repo)
        command(['git', 'commit', '-q', '-m', 'implementation'], repo)
        finish = [*shell, (scripts / 'task-done').as_posix(), plan.as_posix()]
        done = command([*finish, '1', base_commit, '--', 'printf', 'tests passed\\n'], repo)
        assert 'Task 1: complete' in done, done
        ledger = (workspace / 'progress.md').read_text(encoding='utf-8')
        assert 'Task 1: complete' in ledger and 'tests passed' in ledger
        helper = sdd / 'review-package'
        review = command([*shell, helper.as_posix(), plan.as_posix(), base_commit, 'HEAD'], repo)
        package, = workspace.glob('review-*.diff')
        assert '+implementation fixture' in package.read_text(encoding='utf-8')
        failed = subprocess.run([*finish, '2', base_commit, '--', 'bash', '-c', 'echo failed; exit 7'],
                                cwd=repo, encoding='utf-8', capture_output=True)
        assert failed.returncode == 7 and 'NOT recorded' in failed.stderr, failed
        assert (workspace / 'progress.md').read_text(encoding='utf-8') == ledger
        if args.visuals:
            check_visuals(bundle, base)
        assert lite.fingerprint(bundle) == record['bundle']
        print(json.dumps({'platform': sys.platform, 'python': sys.version.split()[0], 'commit': lite.DEFAULT_REF,
                          'download_install': 'passed', 'markdown_files_checked': len(markdown),
                          'task_start': started.strip(), 'task_done': done.strip(),
                          'review_package': review.strip(), 'failed_test_exit_preserved': failed.returncode,
                          'distinct_plan_workspaces': True, 'git_bash': bool(shell),
                          'visuals': 'passed' if args.visuals else 'skipped'}, indent=2))


if __name__ == '__main__':
    main()
