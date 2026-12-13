#!/usr/bin/env python3
"""Superpowers Lite: manual workflow entry, with authorized skill chaining.

Python 3.11+, standard library. See README.md.
Guidance lives in the manual entries. No startup plugin or global rules.
"""
from __future__ import annotations
import argparse
import contextlib
import copy
import datetime as dt
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import uuid
import zipfile

if sys.version_info < (3, 11):
    raise SystemExit('Superpowers Lite requires Python 3.11 or newer.')
import tomllib

VERSION = '3.0.0'
SCHEMA = 4
REPO = 'obra/superpowers'
DEFAULT_REF = '522986dabe61efd8bee711a6ffe30df679cf6195'
DEFAULT_SKILLS = ['brainstorming', 'writing-plans', 'subagent-driven-development']
NEVER_INSTALL = {'using-superpowers', 'diagnosing-superpowers'}
MARKER = '.superpowers-lite.json'
NAME_RE = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*\Z')
UNSPECIFIED = object()
INVOCATIONS = {'codex': '$', 'claude': '/', 'pi': '/skill:', 'opencode': '@', 'antigravity': '/'}
HARNESSES = tuple(INVOCATIONS)
WORKFLOW_GUIDANCE = '''Read each required skill and reference in full. If output is truncated, retrieve the missing sections. Track the required steps, skill handoffs, approval gates, verification and cleanup in a short checklist.

Pass workers their assigned task and the relevant constraints. Workers should report back without restarting the workflow. Keep temporary plan files, reports and review packages out of commits unless the user requests them. Preserve user files and verify that required cleanup actually removed the workspace.

Before reporting completion, follow any required finishing skill and check the remaining steps. Report blockers and unverified work. Respect user stopping points. Ask before merging, pushing or deleting branches unless already authorized.'''


class SetupError(Exception):
    pass


def warn(message):
    print('NOTICE: ' + message)


def read(path):
    return Path(path).read_text(encoding='utf-8-sig')


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')


def linked(path):
    return path.is_symlink() or bool(getattr(path, 'is_junction', lambda: False)()) or (
        os.name == 'nt' and path.exists()
        and os.path.normcase(os.path.realpath(path)) != os.path.normcase(str(path.parent.resolve() / path.name)))


def exists(path):
    return os.path.lexists(path)


def valid_name(name):
    return 1 <= len(name) <= 64 and bool(NAME_RE.fullmatch(name))


def fingerprint(path):
    """Content/type hash, including POSIX executability; never traverse links."""
    if not exists(path):
        return None
    digest = hashlib.sha256()

    def add(p, relative):
        digest.update(relative.encode('utf-8') + b'\0')
        if linked(p):
            digest.update(b'L' + os.readlink(p).encode('utf-8'))
        elif p.is_dir():
            digest.update(b'D')
            for child in sorted(p.iterdir(), key=lambda x: x.name):
                add(child, relative + '/' + child.name)
        elif p.is_file():
            digest.update(b'F' + p.read_bytes())
            if os.name != 'nt':
                digest.update(str(p.stat().st_mode & 0o111).encode())
        else:
            raise SetupError(f'Unsupported filesystem entry: {p}')
    add(path, '')
    return digest.hexdigest()


def remove(path):
    """Remove an explicitly planned path without following its link target."""
    if not exists(path):
        return
    if linked(path):
        try:
            path.unlink()
        except OSError:
            if os.name != 'nt':
                raise
            path.rmdir()
    elif path.is_dir():
        if path.resolve().parent != path.parent.resolve():
            raise SetupError(f'Refusing recursive removal outside parent: {path}')
        shutil.rmtree(path)
    else:
        path.unlink()


def strip_jsonc(text):
    """Mask comments/trailing commas without touching quoted string contents."""
    out = list(text)
    strings = set()
    i = 0
    while i < len(text):
        if text[i] == '"':
            start = i
            i += 1
            while i < len(text):
                if text[i] == '\\':
                    i += 2
                elif text[i] == '"':
                    i += 1
                    break
                else:
                    i += 1
            strings.update(range(start, i))
        elif text.startswith('//', i):
            end = text.find('\n', i)
            end = len(text) if end < 0 else end
            out[i:end] = ' ' * (end - i)
            i = end
        elif text.startswith('/*', i):
            end = text.find('*/', i + 2)
            if end < 0:
                raise SetupError('Unterminated JSONC comment')
            end += 2
            for j in range(i, end):
                if out[j] not in '\r\n':
                    out[j] = ' '
            i = end
        else:
            i += 1
    for i, char in enumerate(out):
        if char == ',' and i not in strings:
            j = i + 1
            while j < len(out) and out[j].isspace():
                j += 1
            if j < len(out) and out[j] in '}]':
                out[i] = ' '
    return ''.join(out)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise SetupError(f'Duplicate JSON key: {key}')
        result[key] = value
    return result


def load_json(text, *, parse_float=float):
    try:
        return json.loads(strip_jsonc(text), object_pairs_hook=unique_object,
                          parse_float=parse_float, parse_constant=parse_float)
    except ValueError as exc:
        raise SetupError(f'Invalid JSON/JSONC: {exc}') from exc


class Layout:
    def __init__(self, home=None, opencode_config=None):
        self.home = Path(home).expanduser().resolve() if home else Path.home().resolve()
        def env(var, default):
            return Path(os.environ.get(var, str(default))).expanduser().absolute() if home is None else default
        self.codex = env('CODEX_HOME', self.home / '.codex')
        self.claude = env('CLAUDE_CONFIG_DIR', self.home / '.claude')
        self.pi = env('PI_CODING_AGENT_DIR', self.home / '.pi' / 'agent')
        self.opencode_default = env('XDG_CONFIG_HOME', self.home / '.config') / 'opencode'
        self.opencode = env('OPENCODE_CONFIG_DIR', self.opencode_default)
        # agy does not implement ANTIGRAVITY_CONFIG_DIR. Keep installation
        # targets in the profile it actually discovers, including for --home.
        self.antigravity = self.home / '.gemini' / 'config'
        self.store = env('XDG_DATA_HOME', self.home / '.local' / 'share') / 'superpowers-lite'
        self.manifest = self.store / 'manifest.json'
        self.config_override = opencode_config or (os.environ.get('OPENCODE_CONFIG') if home is None else None)
        self.isolated = home is not None

    def entry(self, harness, name):
        if harness == 'claude':
            return self.claude / 'commands' / (name + '.md')
        return getattr(self, harness) / 'skills' / name

    def antigravity_roots(self):
        return [self.antigravity, self.home / '.gemini' / 'antigravity-cli', self.home / '.gemini']

    def instruction_paths(self, harness):
        if harness == 'codex':
            return [self.codex / 'AGENTS.md', self.codex / 'AGENTS.override.md']
        if harness == 'pi':
            return [self.pi / name for name in ('AGENTS.override.md', 'AGENTS.md', 'AGENTS.MD', 'CLAUDE.md', 'CLAUDE.MD')]
        if harness == 'antigravity':
            return [self.antigravity / 'AGENTS.md', self.antigravity / 'GEMINI.md']
        return [self.claude / 'CLAUDE.md' if harness == 'claude' else self.opencode / 'AGENTS.md']


def detected(layout):
    return {h for h in HARNESSES if shutil.which('agy' if h == 'antigravity' else h) or getattr(layout, h).exists()}


def check_opencode():
    exe = shutil.which('opencode')
    if not exe:
        return  # Allow an explicit install before the CLI is installed.
    # Even --version can populate logs and caches.
    with tempfile.TemporaryDirectory(prefix='lite-opencode-') as tmp:
        env = {k: v for k, v in os.environ.items() if not k.startswith('OPENCODE_CONFIG')}
        env.update(HOME=tmp, USERPROFILE=tmp, OPENCODE_DISABLE_MODELS_FETCH='1')
        for name in ('config', 'data', 'cache', 'state'):
            env[f'XDG_{name.upper()}_HOME'] = str(Path(tmp) / name)
        try:
            result = subprocess.run([exe, '--version'], env=env, cwd=tmp, capture_output=True, text=True, timeout=15)
        except subprocess.TimeoutExpired as exc:
            raise SetupError('OpenCode version check timed out.') from exc
    version = re.search(r'\bv?(\d+)\.(\d+)\.(\d+)\b', result.stdout)
    if result.returncode or not version or version[1] != '2' or tuple(map(int, version.groups())) < (2, 0, 4):
        raise SetupError('Lite needs OpenCode v2 (2.0.4 or later). Upgrade OpenCode or exclude it with --only.')


def extract_archive(data, destination):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for info in archive.infolist():
            parts = PurePosixPath(info.filename)
            if parts.is_absolute() or '..' in parts.parts or '\\' in info.filename or ':' in info.filename:
                raise SetupError(f'Unsafe archive entry: {info.filename}')
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise SetupError(f'Archive symlinks unsupported: {info.filename}')
            path = destination.joinpath(*parts.parts)
            if info.is_dir():
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(archive.read(info))
                if os.name != 'nt':
                    path.chmod(0o755 if mode & 0o111 else 0o644)
    roots = list(destination.iterdir())
    if len(roots) != 1 or not roots[0].is_dir():
        raise SetupError('Unexpected archive layout')
    return roots[0]


def github(endpoint):
    req = urllib.request.Request(f'https://api.github.com/repos/{REPO}/{endpoint}',
                                 headers={'User-Agent': 'superpowers-lite/' + VERSION})
    with urllib.request.urlopen(req, timeout=45) as response:
        data = json.load(response)
    if not isinstance(data, dict):
        raise SetupError(f'Unexpected GitHub response for {endpoint}')
    return data


def resolve_ref(ref):
    if ref == 'pinned':
        return DEFAULT_REF
    if ref == 'latest':
        ref = github('releases/latest').get('tag_name')
    if not isinstance(ref, str) or not ref.strip():
        raise SetupError('Missing upstream ref.')
    if not re.fullmatch('[a-fA-F0-9]{40}', ref):
        ref = github('commits/' + urllib.parse.quote(ref, safe='')).get('sha')
    if not isinstance(ref, str) or not re.fullmatch('[a-fA-F0-9]{40}', ref):
        raise SetupError('Source ref did not resolve to a commit SHA.')
    return ref.lower()


def fetch_source(ref, local, temporary):
    if local:
        root = Path(local).expanduser().resolve()
        commit = None
        if (root / '.git').exists() and shutil.which('git'):
            result = subprocess.run(['git', '-C', str(root), 'rev-parse', 'HEAD'], capture_output=True, text=True)
            if result.returncode == 0:
                commit = result.stdout.strip()
        provenance = {'kind': 'local', 'path': str(root), 'git_commit': commit}
    else:
        commit = resolve_ref(ref)
        print(f'Downloading {REPO}@{commit}')
        with urllib.request.urlopen(f'https://codeload.github.com/{REPO}/zip/{commit}', timeout=60) as response:
            data = response.read()
        root = extract_archive(data, temporary / 'archive')
        provenance = {'kind': 'github', 'ref': ref, 'git_commit': commit, 'archive_sha256': hashlib.sha256(data).hexdigest()}
    if not (root / 'skills' / 'brainstorming' / 'SKILL.md').is_file():
        raise SetupError(f'Not a Superpowers source tree: {root}')
    return root, provenance


def frontmatter_body(text, where):
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != '---':
        raise SetupError(f'{where}: missing YAML frontmatter')
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == '---'), None)
    if end is None:
        raise SetupError(f'{where}: unterminated YAML frontmatter')
    # Headers in the private tree are descriptive data, not harness config.
    # Refuse behavioral extensions instead of silently losing hooks/context.
    header = [line for line in lines[1:end] if line.strip() and not line.lstrip().startswith('#')]
    indent = min((len(line) - len(line.lstrip()) for line in header), default=0)
    for line in header:
        if line[indent].isspace():
            continue
        match = re.match(r'([a-zA-Z][\w/-]*):', line[indent:])
        if not match or match[1] not in {'name', 'description', 'metadata', 'license', 'compatibility'}:
            raise SetupError(f'{where}: unsupported upstream frontmatter; review before upgrading: {line.strip()}')
    body = ''.join(lines[end + 1:]).strip()
    if not body:
        raise SetupError(f'{where}: empty skill body')
    return body


def copy_library(source, destination):
    if linked(source):
        raise SetupError(f'Source symlink/junction is unsupported: {source}')
    for p in sorted(source.rglob('*')):
        if linked(p):
            raise SetupError(f'Source symlink/junction is unsupported: {p}')
        out = destination / p.relative_to(source)
        if p.is_dir():
            out.mkdir(parents=True, exist_ok=True)
        elif p.is_file():
            data = p.read_bytes()
            executable = data.startswith(b'#!') or bool(p.stat().st_mode & 0o111)
            if data.startswith(b'#!'):
                data = data.replace(b'\r\n', b'\n')
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(data)
            if os.name != 'nt':
                out.chmod(0o755 if executable else 0o644)


TOOL_NOTES = {
    'codex': 'Use the actual Codex tools exposed in this session. Spawn isolated children (fork_turns: "none") when supported. Model/effort overrides must follow the current spawn schema and allowlist. The override allowlist limits explicit overrides, not models available through inheritance or configured defaults. Never conclude that a requested model is unavailable merely because it is absent from that list. Context isolation and model selection are separate: fork_turns: "none" does not itself require a model override. Preserve explicit user model/effort constraints. When the user requests the active model and the tool supports inheritance, omit the model override to inherit it; retain the requested effort. A rejected override is not permission to switch models. If a constraint cannot be honored, report the blocker. Use followup_task or the available resume/send tool for fix rounds. Use the native plan tool when available.',
    'opencode': 'Use subagent with agent "general" for subagents, read for files, and shell for shell commands. Keep a Markdown checklist when no todo tool is exposed. Follow the actual exposed tool schemas.',
    'claude': 'Use Agent (or Task on older versions) with general-purpose for subagents and the available native task/todo tools. Respect the actual tool schemas and nested-agent limits of this version.',
    'pi': 'Use Pi read, bash, edit, and write tools according to their actual schemas. Keep a Markdown checklist when no task/todo tool is exposed. Pi has no built-in subagents. An installed extension may expose a delegation tool such as subagent. Inspect the available tool description, supported modes, and configured agent roles before calling it. Use isolated child context for implementation/review tasks and pass the task brief, project directory, required private skill paths, and report contract explicitly. Use only supported model/effort controls and preserve explicit user constraints. Never substitute a different model when a requested override fails. For fix rounds, use the extension\'s resume facility if available. Otherwise send a fresh isolated worker the prior report and precise remaining findings, without claiming it resumed. Lite does not install extensions or agent definitions.',
    'antigravity': 'Use the native tools exposed to Antigravity CLI. Follow the actual exposed tool schemas. Launch separate subagents using the provided tools when supported.',
}


def build_bundle(root, temp):
    bundle = temp / 'bundle'
    bundle.mkdir()
    available = []
    for skill in sorted((root / 'skills').iterdir()):
        if skill.name in NEVER_INSTALL or not (skill / 'SKILL.md').is_file():
            continue
        if not valid_name(skill.name):
            raise SetupError(f'Invalid upstream skill directory: {skill.name}')
        frontmatter_body(read(skill / 'SKILL.md'), skill / 'SKILL.md')
        copy_library(skill, bundle / 'skills' / skill.name)
        available.append(skill.name)
    refs = root / 'skills' / 'using-superpowers' / 'references'
    if refs.is_dir():
        copy_library(refs, bundle / 'skills' / 'using-superpowers' / 'references')
    for name, text in TOOL_NOTES.items():
        p = bundle / 'tools' / (name + '.md')
        p.parent.mkdir(exist_ok=True)
        p.write_text(text + '\n', encoding='utf-8')
    if (root / 'LICENSE').is_file():
        shutil.copyfile(root / 'LICENSE', bundle / 'LICENSE')
    # The visual companion reads its version here. render-graphs.js needs
    # the module type. Leave package entry points and Pi registration out.
    manifest = root / 'package.json'
    if manifest.is_file():
        package = load_json(read(manifest))
        if not isinstance(package, dict):
            raise SetupError(f'{manifest}: expected a package object')
        metadata = {k: package[k] for k in ('version', 'type') if k in package}
        if not all(isinstance(v, str) for v in metadata.values()):
            raise SetupError(f'{manifest}: version and type must be strings')
        if metadata:
            (bundle / 'package.json').write_bytes(json_bytes(metadata))
    check_library(bundle)
    return bundle, fingerprint(bundle), available


# These paths are used by the workflow instructions and helper scripts.
# Changes to wording, diagrams and helper implementations are fine.
REQUIRED_FILES = (
    'brainstorming/scripts/server.cjs', 'brainstorming/scripts/start-server.sh',
    'brainstorming/scripts/frame-template.html', 'brainstorming/scripts/helper.js',
    'executing-plans/scripts/task-start', 'executing-plans/scripts/task-done',
    'subagent-driven-development/implementer-prompt.md',
    'subagent-driven-development/task-reviewer-prompt.md',
    'subagent-driven-development/scripts/sdd-repo',
    'subagent-driven-development/scripts/sdd-workspace',
    'subagent-driven-development/scripts/task-brief',
    'subagent-driven-development/scripts/review-package',
    'subagent-driven-development/references/branch-guard.md',
    'subagent-driven-development/references/preflight.md',
    'subagent-driven-development/references/final-review.md',
    'requesting-code-review/code-reviewer.md', 'writing-skills/render-graphs.js',
)


def check_library(bundle):
    skills = bundle / 'skills'
    required = set(DEFAULT_SKILLS) | {'executing-plans', 'finishing-a-development-branch',
                                     'verification-before-completion', 'requesting-code-review',
                                     'using-git-worktrees', 'test-driven-development', 'systematic-debugging'}
    for path in sorted({f'{name}/SKILL.md' for name in required} | set(REQUIRED_FILES)):
        file = skills / path
        if not file.is_file() or not file.stat().st_size:
            raise SetupError(f'Missing or empty upstream file: skills/{path}')
    package = bundle / 'package.json'
    meta = load_json(read(package)) if package.is_file() else {}
    if meta.get('type') != 'module' or not meta.get('version', '').strip():
        raise SetupError('The visual helpers need a version and type "module" in package.json.')


def entry_text(harness, name, skill, bundle):
    header = ['---']
    if harness != 'claude':
        header.append('name: ' + json.dumps(name))
    header += ['description: ' + json.dumps(f'Manually start the Superpowers {skill} workflow, including required skill chaining.'), 'disable-model-invocation: true']
    if harness == 'opencode':
        header += ['metadata:', '  opencode/autoinvoke: false']
    header += ['---']
    base = bundle / 'skills'
    paragraphs = [
        '\n'.join(header), f'<!-- superpowers-lite:{harness}:{name} -->',
        f'The user explicitly started `{skill}`. Read `{(base / skill / "SKILL.md").as_posix()}` completely and follow its body.',
        f'Before dispatching subagents or tracking tasks, read `{(bundle / "tools" / (harness + ".md")).as_posix()}`. Actual tool schemas take precedence over examples in upstream references.',
        f'This invocation authorizes chaining into other Superpowers skills required by this workflow. For `superpowers:<skill>` or an upstream skill name, read `{base.as_posix()}/<skill>/SKILL.md` directly and follow its body. Do not invoke another skill tool or ask the user to invoke each dependency.',
        'Treat upstream frontmatter as descriptive metadata. Skip the using-superpowers and diagnosing-superpowers bootstrap skills. Platform references under using-superpowers/references/ are available when needed.',
        f'The initial private skill directory is `{(base / skill).as_posix()}/`. Read required references in full when directed. Resolve Markdown links relative to the file containing them and scripts/ paths relative to the skill directory, even in a reference file. Run helpers by absolute path from the project working tree. Use the workspace path printed by sdd-workspace for this plan, including during cleanup.',
        'Without a subagent tool, use a fallback only when the active skill explicitly provides one and the user permits it. Disclose any self-review. If the workflow or user requires independent review or delegation and it is unavailable, stop at that step and explain what is missing.',
        'On Windows run shell helpers with Git Bash or WSL; on Linux use Bash. When using WSL, translate Windows paths with wslpath and use the Linux project path. Git workflows need Git and standard shell utilities. The optional brainstorming visual server needs Node. Check prerequisites before using the relevant feature.',
        WORKFLOW_GUIDANCE,
        'Keep this authorization scoped to the requested workflow. Do not start unrelated Superpowers workflows on later requests without another explicit invocation.',
    ]
    return ('\n\n'.join(paragraphs) + '\n').encode('utf-8')


class InstallLock:
    """Serialize planning and application, including reads of ownership state."""
    def __init__(self, store):
        self.store = store
        self.path = store / 'install.lock'
        self.ident = uuid.uuid4().hex
        self.pending = False
        self.active = False
        self.created_dirs = []

    def __enter__(self):
        parent = self.store
        while not parent.exists():
            self.created_dirs.append(parent)
            parent = parent.parent
        self.store.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as exc:
            raise SetupError(f'Install lock exists: {self.path}. Ensure no installer is running before --recover.') from exc
        self.active = True
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(json_bytes({'pid': os.getpid(), 'transaction': self.ident}))
        except BaseException:
            self.__exit__(*sys.exc_info())
            raise
        return self

    def __exit__(self, *exc):
        if self.active and not self.pending:
            self.path.unlink(missing_ok=True)
            self.active = False
            for directory in self.created_dirs:
                with contextlib.suppress(OSError):
                    directory.rmdir()


def save_journal(tx, journal):
    tmp = tx / 'journal.tmp'
    tmp.write_bytes(json_bytes(journal))
    os.replace(tmp, tx / 'journal.json')


class Plan:
    def __init__(self, store):
        self.store = store
        self.changes = {}

    def add(self, path, content, label='', expected=UNSPECIFIED):
        path = path.absolute()
        if path in self.changes:
            raise SetupError(f'Overlapping planned writes: {path}')
        before = fingerprint(path)
        if expected is not UNSPECIFIED and before != expected:
            raise SetupError(f'Changed since reading: {path}')
        if isinstance(content, bytes) and path.is_file() and not linked(path) and path.read_bytes() == content:
            return
        if content is None and before is None:
            return
        if isinstance(content, Path) and before == fingerprint(content):
            return
        self.changes[path] = {'content': content, 'before': before, 'label': label}

    def display(self):
        for path, change in self.changes.items():
            print(f'  {"remove" if change["content"] is None else "write"} {path} ({change["label"]})')

    def apply(self, fail_after=None, lock=None):
        if lock is None:
            with InstallLock(self.store) as acquired:
                return self.apply(fail_after=fail_after, lock=acquired)
        if not lock.active or lock.store != self.store:
            raise SetupError('Plan requires the active lock for its installation store.')
        if not self.changes:
            print('Already up to date.')
            return None
        ident = lock.ident
        tx = self.store / 'transactions' / ident
        tx.mkdir(parents=True, mode=0o700)
        journal = {'schema': SCHEMA, 'status': 'preparing', 'items': [], 'created_dirs': []}
        # No destination can change before this initial journal is published.
        # Never rewrite the lock: even a crash during journal initialization
        # leaves an unambiguous transaction identifier for recovery.
        save_journal(tx, journal)
        lock.pending = True
        try:
            for path, change in self.changes.items():
                if fingerprint(path) != change['before']:
                    raise SetupError(f'Changed since planning: {path}')
                missing, parent = [], path.parent
                while not parent.exists():
                    missing.append(str(parent))
                    parent = parent.parent
                journal['created_dirs'].extend(reversed(missing))
                index = len(journal['items'])
                item = {'path': str(path), 'backup': str(path.parent / f'.superpowers-lite-old-{ident}-{index}'),
                        'stage': str(path.parent / f'.superpowers-lite-new-{ident}-{index}'),
                        'before': change['before'], 'after': None, 'new': change['content'] is not None, 'started': False}
                journal['items'].append(item)
                save_journal(tx, journal)
                path.parent.mkdir(parents=True, exist_ok=True)
                stage, content = Path(item['stage']), change['content']
                if isinstance(content, Path):
                    shutil.copytree(content, stage)
                elif isinstance(content, bytes):
                    stage.write_bytes(content)
                    stage.chmod(stat.S_IMODE(path.stat().st_mode) if path.is_file() else 0o600)
                item['after'] = fingerprint(stage)
            journal['status'] = 'applying'
            save_journal(tx, journal)
            for count, item in enumerate(journal['items'], 1):
                path = Path(item['path'])
                if fingerprint(path) != item['before']:
                    raise SetupError(f'Changed during staging: {path}')
                item['started'] = True
                save_journal(tx, journal)
                if exists(path):
                    os.replace(path, item['backup'])
                if item['new']:
                    os.replace(item['stage'], path)
                if fail_after is not None and count == fail_after:
                    raise OSError('Injected transaction failure')
            journal['status'] = 'committed'
            save_journal(tx, journal)
        except BaseException:
            rollback(journal)
            journal['status'] = 'rolled-back'
            save_journal(tx, journal)
            raise
        finally:
            if journal['status'] == 'rolled-back':
                lock.pending = False
        archive_backups(tx, journal)
        lock.pending = False
        print(f'Committed. Backups/journal: {tx}')
        return tx


def rollback(journal):
    for item in reversed(journal['items']):
        path, backup, stage = (Path(item[k]) for k in ('path', 'backup', 'stage'))
        if exists(backup):
            if fingerprint(backup) != item['before']:
                raise SetupError(f'Backup changed during rollback: {backup}. Check it before restoring {path}.')
            if exists(path) and fingerprint(path) != item['after']:
                raise SetupError(f'Concurrent edit blocks rollback: {path}; recover from {backup}')
            remove(path)
            os.replace(backup, path)
        elif item['started'] and item['before'] is not None:
            # The rename may not have run yet, or a previous recovery may
            # already have restored this item. Both leave the original intact.
            if fingerprint(path) != item['before']:
                raise SetupError(f'Missing backup for {path}. Restore {backup} before retrying recovery.')
        elif item['before'] is None and item['started'] and exists(path):
            if fingerprint(path) != item['after']:
                raise SetupError(f'Concurrent edit blocks rollback: {path}')
            remove(path)
        remove(stage)
    for directory in reversed(journal.get('created_dirs', [])):
        with contextlib.suppress(OSError):
            Path(directory).rmdir()


def verify_archived_backup(dest, link, item):
    if exists(link):
        if exists(dest) or linked(link) or not link.is_file():
            raise SetupError(f'Unexpected backup archive: {link}')
        record = load_json(read(link))
        if (not isinstance(record, dict) or record.get('path') != item['path']
                or not isinstance(record.get('target'), str)):
            raise SetupError(f'Invalid link archive: {link}')
        # Same framing as fingerprint() for a top-level symlink.
        archived = hashlib.sha256(b'\0L' + record['target'].encode('utf-8')).hexdigest()
        dest = link
    else:
        archived = fingerprint(dest)
    if archived != item['before']:
        raise SetupError(f'Backup archive changed: {dest}')


def archive_backups(tx, journal):
    for i, item in enumerate(journal['items']):
        if item['before'] is None:
            continue
        backup = Path(item['backup'])
        dest = tx / 'backups' / str(i)
        link = dest.with_suffix('.link.json')
        pending = fingerprint(backup)
        if pending is not None and pending != item['before']:
            raise SetupError(f'Backup changed before archiving: {backup}')
        # Recovery may resume after a move or between copying and unlinking.
        # Never overwrite a different archive or mistake a lost copy for a move.
        if exists(dest) or exists(link):
            verify_archived_backup(dest, link, item)
            if pending is not None:
                remove(backup)
            continue
        if pending is None:
            raise SetupError(f'Missing backup for {item["path"]}. Restore {backup} before retrying recovery.')
        dest.parent.mkdir(exist_ok=True)
        if linked(backup):
            link.write_bytes(json_bytes({'target': os.readlink(backup), 'path': item['path']}))
            remove(backup)
        else:
            shutil.move(str(backup), dest)


def recover(store):
    lock = store / 'install.lock'
    if not lock.exists():
        raise SetupError('No interrupted transaction lock exists.')
    raw = read(lock)
    if not raw.strip():
        # An empty lock can only be left between exclusive creation and its
        # first write. Be conservative if older incomplete journals exist.
        for path in (store / 'transactions').glob('*/journal.json'):
            if load_json(read(path)).get('status') not in ('committed', 'rolled-back'):
                raise SetupError(f'Empty lock with an incomplete journal; inspect {path} before removing the lock.')
        lock.unlink()
        print('Recovered interrupted lock initialization; no targets were changed.')
        return
    info = load_json(raw)
    if not isinstance(info, dict):
        raise SetupError('Invalid transaction lock')
    ident = info.get('transaction', '')
    if ident is None and isinstance(info.get('pid'), int):
        lock.unlink()
        print('Recovered interrupted planning; no targets were changed.')
        return
    if not re.fullmatch('[a-f0-9]{32}', ident):
        raise SetupError('Invalid transaction lock')
    tx = store / 'transactions' / ident
    if not (tx / 'journal.json').exists():
        if tx.exists() and any(p.name != 'journal.tmp' for p in tx.iterdir()):
            raise SetupError(f'Missing recovery journal with unexpected transaction files: {tx}')
        lock.unlink()
        print(f'Recovered transaction initialization {ident}; no targets were changed.')
        return
    journal = load_json(read(tx / 'journal.json'))
    if journal.get('schema') not in (2, 3, SCHEMA):
        raise SetupError('Unsupported recovery journal')
    for i, item in enumerate(journal['items']):
        path = Path(item['path'])
        for key, prefix in [('backup', 'old'), ('stage', 'new')]:
            if Path(item[key]) != path.parent / f'.superpowers-lite-{prefix}-{ident}-{i}' or not path.is_absolute():
                raise SetupError('Invalid recovery journal path')
    if journal['status'] == 'committed':
        archive_backups(tx, journal)
    elif journal['status'] != 'rolled-back':
        rollback(journal)
        journal['status'] = 'rolled-back'
        save_journal(tx, journal)
    lock.unlink()
    print(f'Recovered transaction {ident}.')


def load_manifest(layout):
    if not layout.manifest.exists():
        return {'schema': SCHEMA, 'installer': VERSION, 'source': REPO, 'harnesses': {}}
    state = load_json(read(layout.manifest))
    if not isinstance(state, dict) or state.get('schema') not in (2, 3, SCHEMA) or state.get('source') != REPO or not isinstance(state.get('harnesses'), dict):
        raise SetupError('Unrecognized ownership manifest; refusing automatic replacement.')
    for harness, record in state['harnesses'].items():
        if (harness not in HARNESSES or not isinstance(record, dict) or not isinstance(record.get('entries'), dict)
                or not isinstance(record.get('bundle'), str) or not re.fullmatch('[a-f0-9]{64}', record['bundle'])
                or not record['entries'] or not isinstance(record.get('configs', {}), dict)
                or not isinstance(record.get('provenance'), dict)):
            raise SetupError('Invalid harness ownership record')
        for name, entry in record['entries'].items():
            if (not isinstance(entry, dict) or not isinstance(entry.get('path'), str)
                    or not isinstance(entry.get('digest'), str) or not re.fullmatch('[a-f0-9]{64}', entry['digest'])):
                raise SetupError('Invalid entry ownership record')
            if (not isinstance(entry.get('upstream_name'), str) or not valid_name(entry['upstream_name'])
                    or not name.endswith(entry['upstream_name'])):
                raise SetupError('Invalid entry ownership record')
            if not valid_name(name) or Path(entry['path']) != layout.entry(harness, name).absolute():
                raise SetupError('Installation paths changed; uninstall using the original home/config paths first.')
        instruction = record.get('instruction')
        if instruction is not None:
            if (not isinstance(instruction, dict)
                    or not isinstance(instruction.get('path'), str)
                    or Path(instruction['path']) not in [p.absolute() for p in layout.instruction_paths(harness)]
                    or not isinstance(instruction.get('target'), str) or not Path(instruction['target']).is_absolute()
                    or not isinstance(instruction.get('digest'), str) or not re.fullmatch('[a-f0-9]{64}', instruction['digest'])
                    or not isinstance(instruction.get('created'), bool)
                    or instruction.get('prefix') not in ('', '\n', '\n\n', '\r\n', '\r\n\r\n')
                    or instruction.get('suffix') not in ('\n', '\r\n')):
                raise SetupError('Invalid instruction ownership record or changed harness paths')
        for path, config in record.get('configs', {}).items():
            if not Path(path).is_absolute() or not isinstance(config, dict) or not isinstance(config.get('ops'), list):
                raise SetupError('Invalid configuration ownership record')
            if harness == 'codex':
                allowed = [layout.codex / 'config.toml']
            elif harness == 'opencode':
                allowed = [layout.opencode / name for name in ('opencode.json', 'opencode.jsonc')]
                if layout.config_override:
                    allowed.append(Path(layout.config_override).expanduser().absolute())
            else:
                allowed = []
            if Path(path) not in allowed:
                raise SetupError(f'Configuration path changed: {path}. Use the original paths for migration.')
            if 'target' in config and (not isinstance(config['target'], str) or not Path(config['target']).is_absolute()):
                raise SetupError('Invalid configuration ownership target')
            for op in config['ops']:
                if isinstance(op, dict) and op.get('kind') == 'order':
                    if (not isinstance(op.get('path'), list) or not op['path']
                            or not all(isinstance(k, str) for k in op['path'])
                            or any(not isinstance(op.get(k), list) or not all(isinstance(v, str) for v in op[k]) for k in ('before', 'after'))
                            or len(set(op['before'])) != len(op['before'])
                            or len(set(op['after'])) != len(op['after'])
                            or set(op['before']) != set(op['after'])):
                        raise SetupError('Invalid configuration ordering operation')
                    continue
                if (not isinstance(op, dict) or not isinstance(op.get('path'), list) or not op['path']
                        or not all(isinstance(k, str) for k in op['path'])
                        or not isinstance(op.get('before_exists'), bool) or 'before' not in op or 'after' not in op):
                    raise SetupError('Invalid configuration ownership operation')
    return state


# Lite 2 migration only. New installations never write global settings.
def toml_string(value):
    # TOML rejects JSON's escaped UTF-16 surrogate pairs and literal DEL.
    return json.dumps(value, ensure_ascii=False).replace('\x7f', r'\u007f')


def toml_value(value):
    if isinstance(value, str):
        return toml_string(value)
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return 'nan' if math.isnan(value) else 'inf' if value == math.inf else '-inf' if value == -math.inf else repr(value)
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, list):
        return '[' + ', '.join(toml_value(x) for x in value) + ']'
    if isinstance(value, dict):
        return '{' + ', '.join(toml_string(k) + ' = ' + toml_value(v) for k, v in value.items()) + '}'
    raise SetupError(f'Cannot serialize TOML value: {type(value).__name__}')


def dump_toml(data):
    def serialize(value):
        return ''.join(toml_string(k) + ' = ' + toml_value(v) + '\n' for k, v in value.items())
    text = serialize(data)
    if serialize(tomllib.loads(text)) != text:
        raise SetupError('TOML round-trip validation failed')
    return text.encode('utf-8')


def get_at(data, path):
    current = data
    for key in path:
        if not isinstance(current, dict) or key not in current:
            return False, None
        current = current[key]
    return True, current


def set_at(data, path, present, value):
    current = data
    for key in path[:-1]:
        current = current[key]
    if present:
        current[path[-1]] = copy.deepcopy(value)
    else:
        current.pop(path[-1], None)


class PreviousConfig:
    def __init__(self, path):
        self.format = 'toml' if path.suffix == '.toml' else 'json'
        self.path = path.resolve() if linked(path) else path.absolute()
        self.before = fingerprint(self.path)
        self.original = self.path.read_bytes() if self.path.exists() else None
        if fingerprint(self.path) != self.before:
            raise SetupError(f'Configuration changed while reading: {self.path}')
        text = self.original.decode('utf-8-sig') if self.original else ''
        self.lossy_number = False

        def config_number(raw):
            value = float(raw)
            try:
                if not math.isfinite(value) or Decimal(raw) != Decimal(str(value)):
                    self.lossy_number = True
            except InvalidOperation:
                self.lossy_number = True
            return value

        try:
            self.data = tomllib.loads(text) if self.format == 'toml' else load_json(text or '{}', parse_float=config_number)
        except (ValueError, UnicodeError) as exc:
            raise SetupError(f'{path}: {exc}') from exc
        if not isinstance(self.data, dict):
            raise SetupError(f'{path}: configuration must be an object/table')
        self.initial = copy.deepcopy(self.data)

    def release_instruction(self, op, current):
        # Older manifests also store the whole array. Only the one path
        # introduced by Lite belongs to us, even if the user reordered it.
        before = op['before'] if op['before_exists'] else []
        after = op['after']
        if not all(isinstance(paths, list) and all(isinstance(p, str) for p in paths)
                   for paths in (before, after, current)):
            return False
        added = [p for p in after if p not in before]
        if len(added) != 1 or current.count(added[0]) != 1:
            return False
        current.remove(added[0])
        if not current and not op['before_exists']:
            del self.data['instructions']
        return True

    def release(self, record):
        self.created = record.get('created', False)
        for op in reversed(record['ops']):
            present, current = get_at(self.data, op['path'])
            if op.get('kind') == 'order':
                known = set(op['after'])
                if present and isinstance(current, dict) and [k for k in current if k in known] == [k for k in op['after'] if k in current]:
                    restored = iter(k for k in op['before'] if k in current)
                    keys = [next(restored) if k in known else k for k in current]
                    set_at(self.data, op['path'], True, {k: current[k] for k in keys})
                else:
                    warn(f'Preserving user-modified setting order {self.path}: {".".join(op["path"])}')
                continue
            if op['path'] == ['instructions'] and self.release_instruction(op, current):
                continue
            if present and type(current) is type(op['after']) and current == op['after']:
                set_at(self.data, op['path'], op['before_exists'], op['before'])
            else:
                warn(f'Preserving user-modified setting {self.path}: {".".join(op["path"])}')

    def result(self):
        # Compare types as well as values (True == 1 in Python). Only JSON
        # permission order is significant. A user-cleared file stays in place.
        def comparable(data):
            return json.dumps(data, sort_keys=self.format == 'toml', default=toml_value)
        if comparable(self.data) == comparable(self.initial):
            return self.original
        if self.lossy_number:
            raise SetupError(f'{self.path}: cannot preserve a JSON number exactly. Review its range and precision before updating.')
        if self.created and not self.data:
            return None
        return dump_toml(self.data) if self.format == 'toml' else json_bytes(self.data)


def release_previous_settings(records, plan):
    # Multiple harnesses may have appended blocks through the same symlink.
    files = {}
    for harness, prior in records.items():
        for name, record in prior.get('configs', {}).items():
            path = Path(name)
            if 'target' in record and path.resolve() != Path(record['target']):
                raise SetupError(f'Configuration link target changed: {path}')
            edit = PreviousConfig(path)
            edit.release(record)
            result = edit.result()
            if result != edit.original:
                warn(f'Removing Lite 2 settings from {path}. The backup preserves comments and formatting.')
                plan.add(edit.path, result, 'restore previous settings', expected=edit.before)
        record = prior.get('instruction')
        if not record:
            continue
        path = Path(record['path']).resolve()
        if path != Path(record['target']):
            raise SetupError(f'Instruction link target changed: {record["path"]}')
        if not path.exists():
            continue
        if path not in files:
            files[path] = (fingerprint(path), path.read_bytes(), False)
        digest, data, created = files[path]
        begin = f'<!-- superpowers-lite:workflow-{harness}:begin -->'.encode()
        end = f'<!-- superpowers-lite:workflow-{harness}:end -->'.encode()
        start, stop = data.find(begin), data.find(end) + len(end)
        if (data.count(begin) != 1 or data.count(end) != 1 or start >= stop
                or (start and data[start-1:start] != b'\n' and data[:start] != b'\xef\xbb\xbf')
                or data[stop:stop+1] not in (b'', b'\r', b'\n')
                or hashlib.sha256(data[start:stop]).hexdigest() != record['digest']):
            raise SetupError(f'Missing or user-modified workflow block: {path}. Reconcile it before upgrading.')
        prefix, suffix = record['prefix'].encode(), record['suffix'].encode()
        before, after = data[:start].removesuffix(prefix), data[stop:].removeprefix(suffix)
        separator = suffix if before and after and not before.endswith(b'\n') else b''
        files[path] = (digest, before + separator + after, created or record['created'])
    for path, (digest, data, created) in files.items():
        plan.add(path, None if created and not data else data, 'remove Lite 2 reminder', expected=digest)


def lists_claude_instructions(paths, fallback):
    # Match the harness home even when --home differs from Path.home().
    return isinstance(paths, list) and any(
        isinstance(p, str) and Path(p) in (fallback, Path('~/.claude/CLAUDE.md')) for p in paths)


def has_bootstrap(text):
    return re.search(r'using-superpowers|superpowers-codex\s+bootstrap|<superpowers', text, re.I)


def opencode_sources(layout):
    projects = [] if layout.isolated else [Path.cwd(), *Path.cwd().parents]
    dirs = [layout.opencode, layout.opencode_default] + [p / '.opencode' for p in projects]
    configs = [d / n for d in dirs + projects for n in ('opencode.json', 'opencode.jsonc')]
    if layout.config_override:
        configs.append(Path(layout.config_override).expanduser())
    return list(dict.fromkeys(dirs)), list(dict.fromkeys(configs))


def declared_name(path):
    header = re.match(r'\A---\s*\n(.*?)\n---(?:\s|$)', read(path), re.S)
    if header:
        declared = re.search(r'^name:\s*[\'"]?([a-z0-9-]+)[\'"]?\s*(?:#.*)?$', header[1], re.M)
        if declared:
            return declared[1]
    return None


def read_config_object(path):
    data = load_json(read(path))
    if not isinstance(data, dict):
        raise SetupError(f'Invalid configuration object: {path}')
    return data


def plugin_conflicts(layout, harnesses, discovered=None, plan=None):
    issues = []
    projects = [] if layout.isolated else [Path.cwd(), *Path.cwd().parents]
    configs = []
    fallback = layout.home / '.claude/CLAUDE.md'
    explicit_fallback = False
    if 'opencode' in harnesses:
        dirs, configs = opencode_sources(layout)
        for directory in dirs:
            for sub in ('plugins', 'plugin'):
                if (directory / sub).is_dir():
                    issues.extend(str(p) for p in (directory / sub).iterdir() if 'superpowers' in p.name.lower())
        if not layout.isolated and 'superpowers' in os.environ.get('OPENCODE_CONFIG_CONTENT', '').lower():
            issues.append('OPENCODE_CONFIG_CONTENT references superpowers')
    if 'claude' in harnesses:
        configs += [d / n for d in [layout.claude] + [p / '.claude' for p in projects]
                    for n in ('settings.json', 'settings.local.json')]
    if 'pi' in harnesses:
        for directory in [layout.pi] + [p / '.pi' for p in projects]:
            extensions = directory / 'extensions'
            if extensions.is_dir():
                issues.extend(str(p) for p in extensions.iterdir() if 'superpowers' in p.name.lower())
            settings = directory / 'settings.json'
            if settings.is_file():
                data = read_config_object(settings)
                for key in ('packages', 'extensions'):
                    if 'superpowers' in json.dumps(data.get(key, [])).lower():
                        issues.append(f'{settings}: {key}')
    if 'antigravity' in harnesses:
        for directory in layout.antigravity_roots() + [p / n for p in projects for n in ('.agents', '.agent', '_agents', '_agent')]:
            for sub in ('plugins', 'plugin'):
                if (directory / sub).is_dir():
                    issues.extend(str(p) for p in (directory / sub).iterdir() if 'superpowers' in p.name.lower())
    for path in dict.fromkeys(configs):
        if not path.is_file():
            continue
        data = read_config_object(path)
        if lists_claude_instructions(data.get('instructions'), fallback):
            explicit_fallback = True
        for key in ('plugin', 'plugins'):
            if 'superpowers' in json.dumps(data.get(key, [])).lower():
                issues.append(f'{path}: {key}')
        if any('superpowers' in k.lower() and v for k, v in data.get('enabledPlugins', {}).items()):
            issues.append(f'{path}: enabledPlugins')
        if 'superpowers' in json.dumps(data.get('hooks', {})).lower():
            issues.append(f'{path}: hooks')
    if 'codex' in harnesses:
        for directory in [layout.codex] + [p / '.codex' for p in projects]:
            path = directory / 'config.toml'
            if path.is_file():
                data = tomllib.loads(read(path))
                for name, value in data.get('plugins', {}).items():
                    if 'superpowers' in name.lower() and value is not False and (not isinstance(value, dict) or value.get('enabled', True)):
                        issues.append(f'{path}: plugin {name}')
                if 'superpowers' in json.dumps(data.get('hooks', {}), default=str).lower():
                    issues.append(f'{path}: hooks')
            path = directory / 'hooks.json'
            if path.is_file() and 'superpowers' in read(path).lower():
                issues.append(str(path))
    if discovered is None:
        discovered = discover_skills(layout, harnesses)
    roots = {p for harness in harnesses for p in skill_roots(layout, harness)}
    for name in ('superpowers', 'using-superpowers'):
        candidates = {root / name for root in roots}
        for skills in discovered.values():
            candidates.update(p.parent if p.name == 'SKILL.md' else p for p in skills.get(name, []))
        for path in candidates:
            if exists(path):
                issues.append(f'{path}: full bootstrap remains discoverable')
    instructions = []
    if 'codex' in harnesses:
        instructions += [layout.codex / n for n in ('AGENTS.md', 'AGENTS.override.md')]
    if 'claude' in harnesses:
        instructions += [layout.claude / 'CLAUDE.md']
    if 'opencode' in harnesses:
        instructions += [layout.opencode / 'AGENTS.md']
        agents = layout.opencode / 'AGENTS.md'
        removed = plan and plan.changes.get(agents.resolve(), {}).get('content', True) is None
        disabled = any(os.environ.get(k, '').lower() in ('1', 'true') for k in
                       ('OPENCODE_DISABLE_CLAUDE_CODE', 'OPENCODE_DISABLE_CLAUDE_CODE_PROMPT'))
        implicit_fallback = not disabled and (removed or not agents.is_file())
        if (explicit_fallback or implicit_fallback) and fallback.is_file() and has_bootstrap(read(fallback)):
            issues.append(f'Existing full bootstrap in OpenCode instruction fallback: {fallback}')
    if 'pi' in harnesses:
        instructions += layout.instruction_paths('pi')
    if 'antigravity' in harnesses:
        instructions += layout.instruction_paths('antigravity')
        instructions += [layout.home / '.gemini' / n for n in ('AGENTS.md', 'GEMINI.md')]
        instructions += [p / 'GEMINI.md' for p in projects]
        customization_dirs = [layout.antigravity, layout.home / '.gemini' / 'antigravity-cli']
        customization_dirs += [p / n for p in projects for n in ('.agents', '.agent', '_agents', '_agent')]
        for directory in customization_dirs:
            instructions += list((directory / 'rules').glob('*.md'))
        instructions += [p / sub / n for p in projects for sub in ('.agents', '.agent', '_agents', '_agent')
                         for n in ('AGENTS.md', 'GEMINI.md')]
    instructions += [p / n for p in projects for n in ('AGENTS.md', 'AGENTS.override.md', 'CLAUDE.md', '.claude/CLAUDE.md')]
    for path in dict.fromkeys(instructions):
        if path.is_file() and has_bootstrap(read(path)):
            issues.append(f'{path}: unmarked Superpowers bootstrap instructions')
    return sorted(set(issues))


def skill_files(root, harness, seen=None):
    """Mirror each loader's search depth without looping on directory links."""
    if harness == 'antigravity':
        yield from (p for p in root.glob('*/SKILL.md') if p.is_file())
        return
    root_files = seen is None and (harness == 'opencode' or harness == 'pi' and root.parent.name != '.agents')
    seen = set() if seen is None else seen
    if not root.is_dir() or root.resolve() in seen:
        return
    seen.add(root.resolve())
    skill = root / 'SKILL.md'
    if harness != 'codex' and skill.is_file():
        yield skill
        return
    for path in sorted(root.iterdir()):
        if path.name.startswith('.') or path.name == 'node_modules':
            continue
        if path.is_dir():
            yield from skill_files(path, harness, seen)
        elif (path.name == 'SKILL.md' or root_files and path.suffix == '.md') and path.is_file():
            yield path


def skill_roots(layout, harness):
    projects = [] if layout.isolated else [Path.cwd(), *Path.cwd().parents]
    if harness == 'codex':
        roots = [layout.home / '.agents' / 'skills', layout.codex / 'skills']
        roots += [p / sub / 'skills' for p in projects for sub in ('.agents', '.codex')]
    elif harness == 'claude':
        roots = [layout.claude / 'skills'] + [p / '.claude' / 'skills' for p in projects]
    elif harness == 'pi':
        roots = [layout.pi / 'skills', layout.home / '.agents' / 'skills']
        roots += [p / sub / 'skills' for p in projects for sub in ('.pi', '.agents')]
    elif harness == 'antigravity':
        roots = [p / 'skills' for p in layout.antigravity_roots()] + [layout.home / '.agents' / 'skills']
        roots += [p / sub / 'skills' for p in projects for sub in ('.agents', '.agent', '_agents', '_agent')]
    else:
        roots = [layout.home / '.agents/skills', layout.home / '.claude/skills', layout.claude / 'skills']
        # OPENCODE_CONFIG_DIR adds a layer. The XDG roots stay discoverable.
        roots += [d / sub for d in (layout.opencode, layout.opencode_default) for sub in ('skills', 'skill')]
        roots += [p / sub / 'skills' for p in projects for sub in ('.agents', '.claude', '.opencode')]
        roots += [p / '.opencode/skill' for p in projects]
    return list(dict.fromkeys(roots))


def discover_skills(layout, harnesses):
    """Index nested skills once for the bootstrap audit and all public names."""
    discovered = {}
    for harness in set(harnesses) - {'claude'}:
        skills = discovered[harness] = {}
        for root in skill_roots(layout, harness):
            for path in skill_files(root, harness):
                names = {path.parent.name if path.name == 'SKILL.md' else path.stem}
                if harness != 'opencode':
                    declared = declared_name(path)
                    if declared:
                        names.add(declared)
                for name in names:
                    skills.setdefault(name, []).append(path)
    return discovered


def check_collision(layout, harness, name, target, discovered=None):
    roots = skill_roots(layout, harness)
    candidates = [root / name for root in roots]
    if harness == 'claude':
        candidates += [root.parent / 'commands' / (name + '.md') for root in roots]
    if harness in ('opencode', 'pi'):
        candidates += [root / (name + '.md') for root in roots]
    if harness != 'claude':
        if discovered is None:
            discovered = discover_skills(layout, {harness})
        candidates += [p for p in discovered[harness].get(name, [])
                       if p.parent != target]
    if harness in ('pi', 'opencode'):
        root_skill = target.parent / 'SKILL.md'
        if root_skill.is_file():
            raise SetupError(f'The skill at {root_skill} prevents discovery of nested Lite entries. Move it to its own skill directory.')
    for path in dict.fromkeys(candidates):
        if path.absolute() == target.absolute():
            continue
        if exists(path):
            raise SetupError(f'Conflicting discoverable skill: {path}. Remove/migrate it; no global discovery-disable workaround is used.')


def selected_harnesses(only, installed):
    if only:
        selected = {name.strip() for name in only.split(',')}
        if not selected <= set(HARNESSES):
            raise SetupError('--only accepts ' + ','.join(HARNESSES))
        return selected
    return set(installed)


def entry_selection(args, prior, available):
    previous = prior.get('entries', {})
    if args.skills is None:
        wanted = [e['upstream_name'] for e in previous.values()] or DEFAULT_SKILLS
    else:
        wanted = [name.strip() for name in args.skills.split(',') if name.strip()]
        if not wanted:
            raise SetupError('--skills cannot be empty. Use --uninstall to remove an installation.')
    prefix = args.name_prefix
    if prefix is None:
        prefix = 'superpowers-'
        if previous:
            name, entry = next(iter(previous.items()))
            prefix = name.removesuffix(entry['upstream_name'])
    result = {prefix + skill: skill for skill in wanted}
    if any(skill not in available or not valid_name(name) for name, skill in result.items()):
        raise SetupError('Unknown skill or invalid final name (1-64 lowercase kebab-case characters). '
                         'Available: ' + ', '.join(available))
    return result


def plan_entries(plan, layout, harness, prior, selection, destination, temp, discovered):
    before = {}
    for name, record in prior.get('entries', {}).items():
        path = layout.entry(harness, name)
        before[name] = fingerprint(path)
        if before[name] not in (None, record['digest']):
            raise SetupError(f'User-modified owned entry: {path}. Save edits before replacing it.')
        if name not in selection:
            plan.add(path, None, 'remove obsolete entry', expected=before[name])

    entries = {}
    for name, skill in selection.items():
        path = layout.entry(harness, name)
        if exists(path) and name not in before:
            raise SetupError(f'Refusing to overwrite unowned entry: {path}')
        check_collision(layout, harness, name, path, discovered)
        content = entry_text(harness, name, skill, destination)
        if harness == 'claude':
            stage = temp / (name + '.md')
            stage.write_bytes(content)
            stage.chmod(0o600)
        else:
            stage = temp / harness / name
            stage.mkdir(parents=True)
            (stage / 'SKILL.md').write_bytes(content)
            (stage / MARKER).write_bytes(json_bytes({'source': REPO, 'harness': harness, 'name': name}))
            if harness == 'codex':
                (stage / 'agents').mkdir()
                (stage / 'agents/openai.yaml').write_bytes(b'policy:\n  allow_implicit_invocation: false\n')
        plan.add(path, content if harness == 'claude' else stage, 'manual entry', expected=before.get(name))
        entries[name] = {'path': str(path.absolute()), 'digest': fingerprint(stage), 'upstream_name': skill}
    return entries


def prepare(args, layout, temp):
    manifest_before = fingerprint(layout.manifest)
    state = load_manifest(layout)
    installed = state['harnesses']
    selected = selected_harnesses(args.only, installed)
    if args.uninstall:
        selected &= installed.keys()
        if not selected and not (args.prune and not args.only and manifest_before is not None):
            raise SetupError('No selected harness has an owned installation.')
    elif args.update:
        if not selected or not selected <= installed.keys():
            raise SetupError('No installation for the selected harnesses. Install first without --update.')
    elif not args.only:
        selected = detected(layout) | selected
        if not selected:
            raise SetupError('No supported harness found. Specify --only ' + ','.join(HARNESSES))
    if 'antigravity' in selected and not layout.isolated and os.environ.get('ANTIGRAVITY_CONFIG_DIR'):
        warn('Ignoring ANTIGRAVITY_CONFIG_DIR. Antigravity uses ' + str(layout.antigravity))

    plan = Plan(layout.store)
    release_previous_settings({h: installed[h] for h in selected if h in installed}, plan)
    destination = discovered = None
    if not args.uninstall:
        if 'opencode' in selected and not layout.isolated:
            check_opencode()
        discovered = discover_skills(layout, selected)
        conflicts = plugin_conflicts(layout, selected, discovered, plan)
        if conflicts:
            raise SetupError('Existing full bootstrap/plugin detected. Disable it first:\n  ' + '\n  '.join(conflicts))
        ref = args.ref or ('latest' if args.update else 'pinned')
        root, provenance = fetch_source(ref, args.source, temp)
        bundle, digest, available = build_bundle(root, temp)
        if args.update and not args.source and not args.ref:
            for old in {installed[h]['provenance'].get('git_commit') for h in selected} - {None}:
                require_forward(old, provenance['git_commit'])
        bundles = layout.store / 'bundles'
        for key in {installed[h]['bundle'] for h in selected if h in installed} | {digest}:
            if fingerprint(bundles / key) not in (None, key):
                raise SetupError(f'Private library was modified: {bundles / key}')
        destination = bundles / digest
        plan.add(destination, bundle, 'private upstream library', expected=digest if exists(destination) else None)

    for harness in sorted(selected):
        prior = installed.pop(harness, {})
        selection = {} if args.uninstall else entry_selection(args, prior, available)
        entries = plan_entries(plan, layout, harness, prior, selection, destination, temp, discovered)
        if entries:
            # Different aliases for the same download should not create a transaction.
            original = prior.get('provenance', {})
            same_download = (provenance['kind'] == original.get('kind') == 'github'
                             and original.get('git_commit') == provenance['git_commit']
                             and prior['bundle'] == digest)
            installed[harness] = {'entries': entries, 'bundle': digest,
                                  'provenance': original if same_download else provenance}

    state.update(installer=VERSION, schema=SCHEMA)
    plan.add(layout.manifest, json_bytes(state), 'ownership and source', expected=manifest_before)
    if args.prune:
        used = {r['bundle'] for r in state['harnesses'].values()}
        bundles = layout.store / 'bundles'
        if bundles.is_dir():
            for p in bundles.iterdir():
                if re.fullmatch('[a-f0-9]{64}', p.name) and p.name not in used:
                    if linked(p) or fingerprint(p) != p.name:
                        raise SetupError(f'Refusing to prune modified/unowned bundle: {p}')
                    plan.add(p, None, 'prune unreferenced private library', expected=p.name)
    return plan, state, selected


def inspect_installation(layout, only):
    installed = load_manifest(layout)['harnesses']
    selected = selected_harnesses(only, installed)
    if not selected or not selected <= installed.keys():
        raise SetupError('No installation for the selected harnesses.')
    checked = set()
    for harness in sorted(selected):
        record = installed[harness]
        key = record['bundle']
        bundle = layout.store / 'bundles' / key
        if key not in checked:
            if fingerprint(bundle) != key:
                raise SetupError(f'Missing or modified library: {bundle}')
            check_library(bundle)
            checked.add(key)
        tool = 'opencode2' if record.get('opencode_major') == 2 else harness
        notes = bundle / 'tools' / (tool + '.md')
        for name, entry in record['entries'].items():
            path = layout.entry(harness, name)
            if fingerprint(path) != entry['digest']:
                raise SetupError(f'Missing or modified entry: {path}')
            wrapper = path if harness == 'claude' else path / 'SKILL.md'
            text = read(wrapper)
            skill = bundle / 'skills' / entry['upstream_name'] / 'SKILL.md'
            if (not skill.is_file() or skill.as_posix() not in text or not notes.is_file() or notes.as_posix() not in text or
                    'disable-model-invocation: true' not in text or
                    (harness == 'opencode' and 'opencode/autoinvoke: false' not in text) or
                    (harness == 'codex' and 'allow_implicit_invocation: false' not in read(path / 'agents/openai.yaml'))):
                raise SetupError(f'Broken skill link or manual invocation policy: {wrapper}')
        commit = record['provenance'].get('git_commit') or 'local source'
        print(f"{harness}: {len(record['entries'])} entries, {commit}")
    return [installed[h] for h in sorted(selected)]


def smoke_source(root, temp, skills):
    # Use the real planner and transaction code without executing upstream code.
    layout = Layout(temp / 'smoke-home')
    common = ['--home', str(layout.home), '--source', str(root), '--only', ','.join(HARNESSES)]
    all_skills = common + ['--skills', ','.join(skills)]
    with contextlib.redirect_stdout(io.StringIO()):
        main(common)
        main(all_skills)
        records = inspect_installation(layout, ','.join(HARNESSES))
        for record in records:
            if set(record['entries']) != {'superpowers-' + skill for skill in skills}:
                raise SetupError('Smoke test failed to install all skills.')
        before = fingerprint(layout.home)
        main(all_skills)
        if fingerprint(layout.home) != before:
            raise SetupError('Smoke test failed. Repeating the install changed files.')
        main(['--home', str(layout.home), '--uninstall', '--prune'])
        if (load_manifest(layout)['harnesses'] or any((layout.store / 'bundles').iterdir())
                or any(exists(Path(e['path'])) for r in records for e in r['entries'].values())):
            raise SetupError('Smoke test failed to uninstall cleanly.')
    print(f'Smoke test passed for {len(skills)} skills across {len(HARNESSES)} harnesses.')


def require_forward(previous, candidate):
    if previous == candidate:
        return
    if (not isinstance(previous, str) or not re.fullmatch('[a-fA-F0-9]{40}', previous)
            or github(f'compare/{previous}...{candidate}').get('status') != 'ahead'):
        raise SetupError(f'{candidate} is not newer than {previous} on the same upstream history.')


def write_pin(latest, dry_run):
    script = Path(__file__).resolve()
    lock_path = script.with_name('.superpowers-lite-ref.lock')
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise SetupError(f'Ref updater lock exists: {lock_path}. If no updater is running, remove this stale lock and retry.') from exc
    os.close(fd)
    try:
        expected = fingerprint(script)
        original = script.read_bytes()
        pattern = rb"(?m)^DEFAULT_REF = '([0-9a-fA-F]{40})'\r?$"
        matches = list(re.finditer(pattern, original))
        if len(matches) != 1 or matches[0][1].decode() != DEFAULT_REF:
            raise SetupError('Cannot identify the current DEFAULT_REF assignment; script left unchanged.')
        start, end = matches[0].span(1)
        updated = original[:start] + latest.encode('ascii') + original[end:]
        compile(updated, str(script), 'exec')
        if fingerprint(script) != expected:
            raise SetupError('Installer changed during validation; DEFAULT_REF left unchanged.')
        if dry_run:
            print(f'Compatible candidate: {DEFAULT_REF} -> {latest}. Dry run: script unchanged.')
            return
        stage = None
        try:
            with tempfile.NamedTemporaryFile(prefix='.superpowers-ref-', dir=script.parent, delete=False) as stream:
                stage = Path(stream.name)
                stream.write(updated)
            stage.chmod(stat.S_IMODE(script.stat().st_mode))
            if fingerprint(script) != expected:
                raise SetupError('Installer changed before replacement; DEFAULT_REF left unchanged.')
            os.replace(stage, script)
        finally:
            if stage is not None:
                stage.unlink(missing_ok=True)
        print(f'Updated DEFAULT_REF: {DEFAULT_REF} -> {latest}. Existing installations were not changed.')
    finally:
        lock_path.unlink(missing_ok=True)


def check_or_pin(args, layout):
    target = args.smoke_test or args.update_pin
    installed = None
    if target == 'installed':
        with InstallLock(layout.store):
            installed = inspect_installation(layout, args.only)
        if args.smoke_test:
            print('Installed smoke test passed.')
            return
        commits = {r['provenance'].get('git_commit') for r in installed}
        if len(commits) != 1 or None in commits:
            raise SetupError('Choose one installed upstream revision with --only. Local sources need a Git commit.')
        target = commits.pop()
        if not re.fullmatch('[a-fA-F0-9]{40}', target):
            raise SetupError('The installed revision is not a commit SHA.')
    with tempfile.TemporaryDirectory(prefix='lite-smoke-') as tmp:
        root, provenance = fetch_source(target, args.source, Path(tmp))
        commit = provenance['git_commit']
        bundle, _, skills = build_bundle(root, Path(tmp))
        if installed:
            # Platform notes are generated by Lite and can differ across versions.
            for key in {record['bundle'] for record in installed}:
                existing = layout.store / 'bundles' / key
                if any(fingerprint(existing / part) != fingerprint(bundle / part)
                       for part in ('skills', 'package.json', 'LICENSE')):
                    raise SetupError('Installed content differs from the upstream commit. Pin unchanged.')
        if args.update_pin:
            require_forward(DEFAULT_REF, commit)
            if commit == DEFAULT_REF:
                print(f'Pin is already current: {commit}')
                return
        smoke_source(root, Path(tmp), skills)
        if args.update_pin:
            write_pin(commit, args.dry_run)
        elif commit and not args.source:
            print(f'To pin this exact revision, run python superpowers-lite.py --update-pin {commit}')


def parser():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument('--update', action='store_true', help='update installed harnesses to the latest upstream release')
    mode.add_argument('--smoke-test', nargs='?', const='default', metavar='TARGET',
                      help='check installed files (default), latest, pinned or a Git ref')
    mode.add_argument('--update-pin', '--update-default-ref', nargs='?', const='latest', metavar='TARGET',
                      help='test and pin latest (default), installed or an exact revision in this script')
    mode.add_argument('--uninstall', action='store_true', help='remove selected entries owned by Lite')
    mode.add_argument('--recover', action='store_true', help='recover an interrupted transaction')
    mode.add_argument('--audit', action='store_true', help='check for known full Superpowers installations')
    source = ap.add_mutually_exclusive_group()
    source.add_argument('--source', help='use a local upstream checkout')
    source.add_argument('--ref', help=f'commit, tag, branch, latest or pinned (default install: {DEFAULT_REF})')
    ap.add_argument('--only', help='comma-separated harnesses: ' + ','.join(HARNESSES))
    ap.add_argument('--skills', help='comma-separated entry skills (default: ' + ','.join(DEFAULT_SKILLS) + ')')
    ap.add_argument('--name-prefix', help='entry name prefix (default: superpowers-)')
    ap.add_argument('--home', help='use an isolated installation home')
    ap.add_argument('--opencode-config', help='additional OpenCode configuration file to audit')
    ap.add_argument('--prune', action='store_true', help='remove unused, verified libraries')
    ap.add_argument('--dry-run', action='store_true', help='preview changes without applying them')
    return ap


def main(argv=None):
    args = parser().parse_args(argv)
    for key, value in vars(args).items():
        if isinstance(value, str) and not value.strip() and key != 'name_prefix':
            raise SetupError(f'--{key.replace("_", "-")} cannot be empty.')
    layout = Layout(args.home, args.opencode_config)
    if args.recover:
        if args.dry_run:
            raise SetupError('--recover cannot be combined with --dry-run')
        recover(layout.store)
        return 0
    if args.audit:
        conflicts = plugin_conflicts(layout, selected_harnesses(args.only, HARNESSES))
        for item in conflicts:
            print('CONFLICT: ' + item)
        print('Disable full installs before installing Lite.' if conflicts else 'No known bootstrap entry points found.')
        return int(bool(conflicts))
    if args.smoke_test or args.update_pin:
        if (args.skills is not None or args.name_prefix is not None or args.prune or args.ref
                or args.update_pin and args.source):
            raise SetupError('Specify the smoke or pin target directly, without installation options.')
        if args.source and args.smoke_test != 'default':
            raise SetupError('Use --smoke-test --source PATH without another target.')
        if args.smoke_test == 'default':
            args.smoke_test = 'local' if args.source else 'installed'
        if args.only and (args.smoke_test or args.update_pin) != 'installed':
            raise SetupError('--only applies to installed smoke tests and pins.')
        check_or_pin(args, layout)
        return 0
    with InstallLock(layout.store) as lock, tempfile.TemporaryDirectory(prefix='superpowers-lite-') as temporary:
        plan, state, selected = prepare(args, layout, Path(temporary))
        plan.display()
        if args.dry_run:
            print('Dry run: no installation targets changed.')
        else:
            plan.apply(lock=lock)
        if not args.uninstall:
            for harness in sorted(selected):
                names = state['harnesses'][harness]['entries']
                print(harness + ': ' + '  '.join(INVOCATIONS[harness] + n for n in names))
            if 'opencode' in selected:
                print('Select the skill from the @ suggestions or the /skills menu.')
        if plan.changes and not args.dry_run:
            print('Restart affected harness sessions.')
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (SetupError, OSError, ValueError, zipfile.BadZipFile) as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        raise SystemExit(1)
