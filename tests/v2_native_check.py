"""Native OpenCode v2 API probes confined to a temporary home."""
import argparse
import base64
import contextlib
import http.server
import io
import json
import os
import re
from pathlib import Path
import subprocess
import socket
import sys
import tempfile
import threading
import time
import urllib.request
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from lite_test_support import lite


def main():
    fixture = BASE / '.superpowers-review' / 'opencode-v2-bin' / ('opencode.exe' if os.name == 'nt' else 'opencode')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary', type=Path, default=fixture, help='native OpenCode v2 executable, without a launcher')
    binary = parser.parse_args().binary.absolute()
    if not binary.is_file() or binary.name.lower() != fixture.name:
        parser.error(f'Place OpenCode v2 at {fixture} or pass --binary with the path to {fixture.name}.')
    platform = 'windows' if os.name == 'nt' else 'linux'
    with tempfile.TemporaryDirectory(prefix='lite-v2-') as tmp:
        root = Path(tmp)
        home = root / 'home'
        project = root / 'project'
        project.mkdir()
        subprocess.run(['git', 'init', '-q', str(project)], check=True)
        env = os.environ.copy()
        for key in ['OPENCODE_CONFIG', 'OPENCODE_CONFIG_CONTENT', 'OPENCODE_CONFIG_DIR', 'OPENCODE_PERMISSION',
                    'OPENCODE_DISABLE_CLAUDE_CODE', 'OPENCODE_DISABLE_CLAUDE_CODE_PROMPT', 'OPENCODE_DISABLE_CLAUDE_CODE_SKILLS']:
            env.pop(key, None)
        env.update({'HOME': str(home), 'USERPROFILE': str(home),
                    'XDG_CONFIG_HOME': str(home / '.config'), 'XDG_DATA_HOME': str(home / '.local/share'),
                    'XDG_STATE_HOME': str(home / '.local/state'), 'XDG_CACHE_HOME': str(home / '.cache'),
                    'OPENCODE_DISABLE_MODELS_FETCH': '1', 'OPENCODE_PASSWORD': 'local-test-only', 'OPENCODE_SERVER_PASSWORD': 'local-test-only'})
        env['PATH'] = str(binary.parent) + os.pathsep + env['PATH']
        layout = lite.Layout(home)
        layout.claude.mkdir(parents=True)
        (layout.claude / 'CLAUDE.md').write_text('FIXTURE_EXISTING_CLAUDE_RULE\n')
        with patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(io.StringIO()) as output:
            lite.check_opencode()
            lite.main(['--home', str(home), '--source', str(BASE / '.superpowers-review' / 'upstream'),
                       '--only', 'opencode'])
        assert not (layout.opencode / 'AGENTS.md').exists()
        invocations = next(line.split()[1:] for line in output.getvalue().splitlines() if line.startswith('opencode: '))
        version = subprocess.run([str(binary), '--version'], cwd=project, env=env,
                                 capture_output=True, text=True, check=True).stdout.strip()
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        server = subprocess.Popen([str(binary), '--log-level', 'debug', 'serve', '--hostname', '127.0.0.1', '--port', str(port)], cwd=project, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cleanup = contextlib.ExitStack()
        cleanup.callback(lambda: (server.terminate(), server.wait(timeout=10)))
        # Keep one server alive: its API can answer before asynchronous plugin activation finishes.
        def api(method, path, data=None):
            request = urllib.request.Request(f'http://127.0.0.1:{port}' + path,
                data=json.dumps(data).encode() if data is not None else None, method=method,
                headers={'Content-Type': 'application/json', 'x-opencode-directory': str(project),
                         'Authorization': 'Basic ' + base64.b64encode(b'opencode:local-test-only').decode()})
            with urllib.request.urlopen(request, timeout=30) as response:
                raw = response.read()
            return json.loads(raw) if raw else None

        try:
            deadline = time.monotonic() + 30
            while True:
                try:
                    first = api('GET', '/api/skill')['data']
                    if len([e for e in first if e['name'].startswith('superpowers-')]) == 3:
                        break
                except (OSError, ValueError):
                    pass
                if time.monotonic() > deadline:
                    raise AssertionError('V2 skills did not become available')
                time.sleep(0.2)
            result = check(api, home, version, invocations)
        finally:
            try:
                (BASE / '.superpowers-review' / f'v2-{platform}-native-files.log').write_text(
                    '\n'.join(p.read_text(encoding='utf-8', errors='replace') for p in home.rglob('*.log')), encoding='utf-8')
            finally:
                cleanup.close()
        version_tuple = tuple(map(int, re.search(r'(\d+)\.(\d+)\.(\d+)', version).groups()))
        if version_tuple >= (2, 3, 1):
            check_instructions(binary, env, project, layout)
            result['preserved_claude_fallback'] = 'localhost mock'
        (BASE / '.superpowers-review' / f'v2-{platform}-native-results.json').write_text(json.dumps(result, indent=2))
        print(json.dumps(result, indent=2))


def check_instructions(binary, env, project, layout):
    captured = []

    class Fixture(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            captured.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            chunks = [{'id': 'mock', 'object': 'chat.completion.chunk', 'created': 1, 'model': 'fixture',
                       'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}]}
                      for delta, finish in [({'role': 'assistant', 'content': 'OK'}, None), ({}, 'stop')]]
            data = (''.join('data: ' + json.dumps(chunk) + '\n\n' for chunk in chunks) + 'data: [DONE]\n\n').encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with http.server.ThreadingHTTPServer(('127.0.0.1', 0), Fixture) as mock:
        cfg = layout.opencode / 'opencode.json'
        assert not cfg.exists()
        data = {}
        data['providers'] = {'lite': {'name': 'Lite', 'env': ['LITE_MOCK'],
                                      'package': '@opencode/ai/providers/openai-compatible',
                                      'settings': {'baseURL': f'http://127.0.0.1:{mock.server_port}/v1'},
                                      'models': {'fixture': {'name': 'Fixture'}}}}
        cfg.write_text(json.dumps(data))
        threading.Thread(target=mock.serve_forever, daemon=True).start()
        try:
            subprocess.run([str(binary), 'run', '--model', 'lite/fixture', 'Explain a basic function.'],
                           cwd=project, env={**env, 'LITE_MOCK': 'local-fixture-only'},
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=45, check=True)
        finally:
            mock.shutdown()
    requests = [json.dumps(body) for body in captured]
    assert any('FIXTURE_EXISTING_CLAUDE_RULE' in raw for raw in requests), 'Missing Claude rules'
    assert all('Read each required skill and reference' not in raw for raw in requests)
    assert all('superpowers-brainstorming' not in raw for raw in requests), 'Manual skill advertised'


def check(api, home, version, invocations):
    project = home.parent / 'project'
    runs = [api('GET', '/api/skill')['data'] for _ in range(3)]
    entries = [e for e in runs[0] if e['name'].startswith('superpowers-')]
    assert len(entries) == 3, entries
    assert all(e.get('autoinvoke') is False for e in entries), entries
    canonical = sorted((e['id'], e['path']) for e in entries)
    assert sorted(invocations) == ['@' + ident for ident, _ in canonical], invocations
    assert all(sorted((e['id'], e['path']) for e in run if e['name'].startswith('superpowers-')) == canonical for run in runs)
    entry = next(e for e in entries if e['name'] == 'superpowers-brainstorming')
    session = api('POST', '/api/session', {'location': {'directory': str(project)}})['data']
    api('POST', f'/api/experimental/session/{session["id"]}/skill', {'id': entry['id'], 'resume': False})
    messages = api('GET', f'/api/session/{session["id"]}/message')
    assert 'The user explicitly started' in json.dumps(messages), messages
    assert 'Read each required skill and reference' in json.dumps(messages)
    # The terminal UI attaches a structured mention when the user selects
    # a skill from @ completion. Check it separately from direct activation.
    mention = '@' + entry['id']
    session = api('POST', '/api/session', {'location': {'directory': str(project)}})['data']
    queued = api('POST', f'/api/session/{session["id"]}/prompt', {
        'text': mention + ' design a widget', 'resume': False,
        'skills': [{'id': entry['id'], 'mention': {'start': 0, 'end': len(mention), 'text': mention}}],
    })
    assert 'The user explicitly started `brainstorming`' in json.dumps(queued), str(queued)[:500]
    return {'version': version, 'entries': canonical, 'autoinvoke_false': True,
            'stable_across_three_loads': True, 'explicit_activation_expands_entry': True,
            'skill_mention_expands_entry': True, 'model_inference': False}


if __name__ == '__main__':
    main()
