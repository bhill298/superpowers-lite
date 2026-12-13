#!/usr/bin/env python3
"""Superpowers Lite: manual workflow entry, with authorized skill chaining.

Python 3.11+, standard library. See README.md.
Scoped global workflow reminders; no bootstrap plugin or discovery toggle.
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
    raise SystemExit('Python 3.11 or newer is required for validated TOML configuration.')
import tomllib

VERSION = '2.3.5'
SCHEMA = 3
REPO = 'obra/superpowers'
DEFAULT_REF = '522986dabe61efd8bee711a6ffe30df679cf6195'
DEFAULT_SKILLS = ['brainstorming', 'writing-plans', 'subagent-driven-development']
NEVER_INSTALL = {'using-superpowers', 'diagnosing-superpowers'}
MARKER = '.superpowers-lite.json'
ENV_VAR = 'OPENCODE_DISABLE_CLAUDE_CODE_SKILLS'
HARNESSES = ('codex', 'opencode', 'claude', 'pi', 'antigravity')
NAME_RE = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*\Z')
OLD_BLOCK_RE = re.compile(
    r'^<!-- superpowers-lite:(codex|opencode|claude):begin -->\r?\n(?:(?!<!-- superpowers-lite:).)*'
    r'^<!-- superpowers-lite:\1:end -->(?:\r?\n|\Z)', re.M | re.S)
UNSPECIFIED = object()
WORKFLOW_GUIDANCE = '''## Superpowers Lite: explicitly started workflows

Apply this section only after the user explicitly starts a Superpowers Lite workflow, and only within that task. Otherwise do not load or start Superpowers skills. A matching task alone is not authorization.

Read the active entry's full private skill and platform notes. Read required skill files separately, including any linked instructions the skill tells you to follow. Check for truncated output and read any missing sections in smaller chunks. Keep a short checklist of the workflow's required stages, skill handoffs, verification, cleanup, and user decision gates.

When the workflow requires another Superpowers skill, read its full SKILL.md using the active entry's private-library mapping and follow it before proceeding. Do not substitute memory, a summary, or an improvised equivalent. A required finishing skill is part of the workflow, even after implementation and reviews pass.

Do not commit files in a temporary plan workspace, including ledgers, briefs, reports, or review packages, unless the user explicitly asks. Pass this constraint to workers. When cleanup requires removing that workspace, verify it is absent; a clean Git status is insufficient. Preserve pre-existing or user-owned files and report cleanup blockers.

Before reporting completion, check that every required handoff and cleanup step is actually done. Continue outstanding authorized steps; if blocked, identify the missing step and reason rather than claiming completion. Respect explicit user stopping points and required approval gates; do not merge, push, delete branches, or start unrelated work without authorization. Subagents perform their assigned task only and report outstanding obligations to the parent; they do not restart the whole workflow.
'''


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

    def config(self, harness):
        if harness == 'codex':
            return self.codex / 'config.toml'
        if self.config_override:
            return Path(self.config_override).expanduser().absolute()
        paths = [self.opencode / n for n in ('opencode.json', 'opencode.jsonc') if (self.opencode / n).exists()]
        if len(paths) > 1:
            raise SetupError('Both OpenCode config files exist; select the effective file with --opencode-config.')
        return paths[0] if paths else self.opencode / 'opencode.json'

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


def opencode_version(override):
    if override in ('1', '2'):
        return (int(override),)
    if override is not None:
        if not re.fullmatch(r'[12]\.\d+\.\d+', override):
            raise SetupError('Use --opencode-version 1, 2, or a full version such as 2.3.1.')
        return checked_opencode_version(override)
    exe = shutil.which('opencode')
    if exe:
        try:
            # Even --version creates logs and cache directories. Keep those
            # out of both the caller's profile and the installation target.
            with tempfile.TemporaryDirectory(prefix='lite-opencode-') as home:
                env = os.environ.copy()
                for key in ('OPENCODE_CONFIG', 'OPENCODE_CONFIG_DIR', 'OPENCODE_CONFIG_CONTENT'):
                    env.pop(key, None)
                env.update(HOME=home, USERPROFILE=home, OPENCODE_DISABLE_MODELS_FETCH='1')
                for name in ('config', 'data', 'cache', 'state'):
                    env[f'XDG_{name.upper()}_HOME'] = str(Path(home) / name)
                result = subprocess.run([exe, '--version'], env=env, capture_output=True, text=True, timeout=15)
            match = re.search(r'\bv?([12]\.\d+\.\d+)\b', result.stdout)
            if match and result.returncode == 0:
                return checked_opencode_version(match[1])
        except (OSError, subprocess.TimeoutExpired):
            pass
    raise SetupError('Cannot detect OpenCode version. Specify --opencode-version 1 or 2.')


def checked_opencode_version(text):
    version = tuple(map(int, text.split('.')))
    if version < ((1, 18, 30) if version[0] == 1 else (2, 0, 4)):
        raise SetupError('OpenCode needs >=1.18.30 or >=2.0.4 for the tested manual-entry contract.')
    return version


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
        commit = ref
        if not re.fullmatch(r'[0-9a-fA-F]{40}', commit):
            url = f'https://api.github.com/repos/{REPO}/commits/{urllib.parse.quote(ref, safe="")}'
            request = urllib.request.Request(url, headers={'User-Agent': 'superpowers-lite/' + VERSION})
            with urllib.request.urlopen(request, timeout=45) as response:
                commit = json.load(response)['sha']
        if not re.fullmatch(r'[0-9a-fA-F]{40}', commit):
            raise SetupError('Source ref did not resolve to a commit SHA')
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
    'opencode1': 'Use task with subagent_type "general" for subagents; todowrite for todos; read for files; bash for shell commands. Follow the actual exposed tool schemas.',
    'opencode2': 'Use subagent with agent "general" for subagents, read for files, and shell for shell commands. Keep a Markdown checklist when no todo tool is exposed. Follow the actual exposed tool schemas.',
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
    return bundle, fingerprint(bundle), available


def entry_text(harness, name, skill, bundle, major):
    header = ['---']
    if harness != 'claude':
        header.append('name: ' + json.dumps(name))
    header += ['description: ' + json.dumps(f'Manually start the Superpowers {skill} workflow, including required skill chaining.'), 'disable-model-invocation: true']
    if harness == 'opencode':
        header += ['metadata:', '  opencode/autoinvoke: ' + ('"false"' if major == 1 else 'false')]
    header += ['---']
    tool = 'opencode' + str(major) if harness == 'opencode' else harness
    base = bundle / 'skills'
    paragraphs = [
        '\n'.join(header), f'<!-- superpowers-lite:{VERSION}:{harness}:{name} -->',
        f'The user explicitly started `{skill}`. Read `{(base / skill / "SKILL.md").as_posix()}` completely and follow its body.',
        f'Before dispatching subagents or tracking tasks, read `{(bundle / "tools" / (tool + ".md")).as_posix()}`. Actual tool schemas take precedence over examples in upstream references.',
        f'This invocation authorizes chaining into other Superpowers skills required by this workflow. For `superpowers:<skill>` or an upstream skill name, read `{base.as_posix()}/<skill>/SKILL.md` directly and follow its body. Do not invoke another skill tool or ask the user to invoke each dependency.',
        'Treat upstream frontmatter as descriptive metadata. Skip the using-superpowers and diagnosing-superpowers bootstrap skills. Platform references under using-superpowers/references/ are available when needed.',
        f'The initial private skill directory is `{(base / skill).as_posix()}/`. Read required references in full when directed. Resolve Markdown links relative to the file containing them and scripts/ paths relative to the skill directory, even in a reference file. Run helpers by absolute path from the project working tree. Use the workspace path printed by sdd-workspace for this plan, including during cleanup.',
        'Without a subagent tool, use a fallback only when the active skill explicitly provides one and the user permits it. Disclose any self-review. If the workflow or user requires independent review or delegation and it is unavailable, stop at that step and explain what is missing.',
        'On Windows run shell helpers with Git Bash or WSL; on Linux use Bash. When using WSL, translate Windows paths with wslpath and use the Linux project path. Git workflows need Git and standard shell utilities. The optional brainstorming visual server needs Node. Check prerequisites before using the relevant feature.',
        'Keep this authorization scoped to the requested workflow. Do not start unrelated Superpowers workflows on later requests without another explicit invocation.',
    ]
    return ('\n\n'.join(paragraphs) + '\n').encode('utf-8')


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


def lists_claude_instructions(paths, fallback):
    # Match the harness home even when --home differs from Path.home().
    return isinstance(paths, list) and any(
        isinstance(p, str) and Path(p) in (fallback, Path('~/.claude/CLAUDE.md')) for p in paths)


class ConfigEdit:
    def __init__(self, path):
        self.format = 'toml' if path.suffix == '.toml' else 'json'
        self.path = path.resolve() if linked(path) else path.absolute()
        self.before = fingerprint(self.path)
        self.original = self.path.read_bytes() if self.path.exists() else None
        if fingerprint(self.path) != self.before:
            raise SetupError(f'Configuration changed while reading: {self.path}')
        self.created = self.original is None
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
        self.ops = []
        self.conflicts = set()
        self.instruction_index = None

    def put(self, path, value):
        present, old = get_at(self.data, path)
        if present and type(old) is type(value) and old == value:
            return
        if tuple(path) in self.conflicts:
            raise SetupError(f'User-modified owned setting: {self.path}: {".".join(path)}. Reconcile it before updating; uninstall preserves the user value.')
        self.ops.append({'path': path, 'before_exists': present, 'before': copy.deepcopy(old), 'after': copy.deepcopy(value)})
        set_at(self.data, path, True, value)

    def table(self, path, shorthand=False):
        present, value = get_at(self.data, path)
        if not present:
            self.put(path, {})
        elif isinstance(value, str) and shorthand and value in ('allow', 'ask', 'deny'):
            self.put(path, {'*': value})
        elif not isinstance(value, dict):
            raise SetupError(f'{self.path}: {".".join(path)} must be a table/object or permission shorthand')

    def order_last(self, path, names):
        present, table = get_at(self.data, path)
        if not present or not isinstance(table, dict):
            raise SetupError(f'Cannot order non-table setting: {path}')
        before = list(table)
        after = [key for key in before if key not in names] + [key for key in names if key in table]
        if before == after:
            return
        if tuple(path) in self.conflicts:
            raise SetupError(f'User-modified owned setting order: {self.path}: {".".join(path)}')
        self.ops.append({'kind': 'order', 'path': path, 'before': before, 'after': after})
        set_at(self.data, path, True, {key: table[key] for key in after})

    def add_claude_instruction(self, fallback):
        present, value = get_at(self.data, ['instructions'])
        if present and (not isinstance(value, list) or not all(isinstance(p, str) for p in value)):
            raise SetupError(f'{self.path}: instructions must be a list of paths')
        paths = list(value) if present else []
        if not lists_claude_instructions(paths, fallback):
            paths.insert(len(paths) if self.instruction_index is None else self.instruction_index, fallback.as_posix())
            self.put(['instructions'], paths)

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
        self.instruction_index = current.index(added[0])
        current.pop(self.instruction_index)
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
                    self.conflicts.add(tuple(op['path']))
                continue
            if op['path'] == ['instructions'] and self.release_instruction(op, current):
                continue
            if present and type(current) is type(op['after']) and current == op['after']:
                set_at(self.data, op['path'], op['before_exists'], op['before'])
            else:
                warn(f'Preserving user-modified setting {self.path}: {".".join(op["path"])}')
                self.conflicts.add(tuple(op['path']))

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


class InstructionEdit:
    """Own one marked block per harness, never the surrounding user text."""
    def __init__(self, path):
        self.path = path.resolve()
        if exists(self.path) and not self.path.is_file():
            raise SetupError(f'Instruction path is not a file: {path}')
        self.before = fingerprint(self.path)
        self.original = self.path.read_bytes() if self.path.exists() else None
        if fingerprint(self.path) != self.before:
            raise SetupError(f'Instructions changed while reading: {path}')
        self.data = self.original or b''
        self.data.decode('utf-8-sig')  # Refuse non-UTF-8 files without rewriting them.
        self.created = self.original is None

    def update(self, harness, logical_path, record, enabled):
        begin = f'<!-- superpowers-lite:workflow-{harness}:begin -->'.encode()
        end = f'<!-- superpowers-lite:workflow-{harness}:end -->'.encode()
        start, stop = self.data.find(begin), self.data.find(end)
        present = start >= 0 or stop >= 0
        if present:
            if (self.data.count(begin) != 1 or self.data.count(end) != 1 or stop < start
                    or (start and self.data[start-1:start] != b'\n' and self.data[:start] != b'\xef\xbb\xbf')
                    or self.data[stop+len(end):stop+len(end)+1] not in (b'', b'\r', b'\n')):
                raise SetupError(f'Malformed/duplicate workflow markers: {logical_path}')
            stop += len(end)
            if not record:
                raise SetupError(f'Unowned workflow block: {logical_path}; reconcile it before installing.')
            if hashlib.sha256(self.data[start:stop]).hexdigest() != record['digest']:
                raise SetupError(f'User-modified workflow block: {logical_path}; preserve edits before updating/uninstalling.')
        elif record and (enabled or self.original is not None):
            raise SetupError(f'Missing owned workflow block: {logical_path}; reconcile it before updating/uninstalling.')
        if record:
            self.created = self.created or record['created']
        if not enabled:
            if present:
                prefix, suffix = record['prefix'].encode(), record['suffix'].encode()
                # Restore owned padding, retaining a line break only when
                # needed to separate user text added on both sides.
                if prefix and self.data[max(0, start-len(prefix)):start] == prefix:
                    start -= len(prefix)
                if self.data[stop:stop+len(suffix)] == suffix:
                    stop += len(suffix)
                before, after = self.data[:start], self.data[stop:]
                separator = suffix if before and after and not before.endswith(b'\n') else b''
                self.data = before + separator + after
            return None
        newline = b'\r\n' if b'\r\n' in self.data else b'\n'
        body = WORKFLOW_GUIDANCE.strip().encode().replace(b'\n', newline)
        block = begin + newline + body + newline + end
        if present:
            prefix, suffix = record['prefix'].encode(), record['suffix'].encode()
            self.data = self.data[:start] + block + self.data[stop:]
        else:
            prefix = (newline if self.data.endswith(b'\n') else newline * 2) if self.data else b''
            suffix = newline
            self.data += prefix + block + suffix
        return {'path': str(logical_path.absolute()), 'target': str(self.path),
                'digest': hashlib.sha256(block).hexdigest(), 'created': self.created,
                'prefix': prefix.decode(), 'suffix': suffix.decode()}

    def result(self):
        return None if self.created and not self.data else self.data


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
    if journal.get('schema') not in (2, SCHEMA):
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
    if not isinstance(state, dict) or state.get('schema') not in (2, SCHEMA) or state.get('source') != REPO or not isinstance(state.get('harnesses'), dict):
        raise SetupError('Unrecognized ownership manifest; refusing automatic replacement.')
    for harness, record in state['harnesses'].items():
        if (harness not in HARNESSES or not isinstance(record, dict) or not isinstance(record.get('entries'), dict)
                or not isinstance(record.get('bundle'), str) or not re.fullmatch('[a-f0-9]{64}', record['bundle'])
                or not isinstance(record.get('configs'), dict) or not isinstance(record.get('tuning'), dict)):
            raise SetupError('Invalid harness ownership record')
        for name, entry in record['entries'].items():
            if (not isinstance(entry, dict) or not isinstance(entry.get('path'), str)
                    or not isinstance(entry.get('digest'), str) or not re.fullmatch('[a-f0-9]{64}', entry['digest'])):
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
        for path, config in record['configs'].items():
            if not Path(path).is_absolute() or not isinstance(config, dict) or not isinstance(config.get('ops'), list):
                raise SetupError('Invalid configuration ownership record')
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


def owned_marker(path):
    if not (path / MARKER).is_file():
        return False
    try:
        data = load_json(read(path / MARKER))
    except (SetupError, UnicodeError):
        return False
    return (isinstance(data, dict) and data.get('source') == REPO and 'installed' in data
            and ('upstream_name' not in data or valid_name(data['upstream_name'])))


def legacy_entries(layout):
    result = []
    root = layout.home / '.agents' / 'skills'
    if root.is_dir():
        result += [p for p in root.iterdir() if not linked(p) and owned_marker(p)]
    claude = layout.claude / 'skills'
    if claude.is_dir():
        for p in claude.iterdir():
            if linked(p) and any(p.resolve() == target.resolve() for target in result):
                result.append(p)
            elif not linked(p) and owned_marker(p):
                result.append(p)
    tools = layout.home / '.agents' / 'superpowers-tools'
    if owned_marker(tools):
        result.append(tools)
    return result


def opencode_fallback_enabled(version):
    # An audit without a version override checks current OpenCode behavior.
    supported = version is None or version[0] == 1 or version == (2,) or version >= (2, 3, 1)
    return supported and not any(os.environ.get(k, '').lower() in ('1', 'true') for k in
                                 ('OPENCODE_DISABLE_CLAUDE_CODE', 'OPENCODE_DISABLE_CLAUDE_CODE_PROMPT'))


def has_bootstrap(text):
    return re.search(r'using-superpowers|superpowers-codex\s+bootstrap|<superpowers', OLD_BLOCK_RE.sub('', text), re.I)


def opencode_sources(layout, version):
    projects = [] if layout.isolated else [Path.cwd(), *Path.cwd().parents]
    dirs = [layout.opencode, layout.opencode_default] + [p / '.opencode' for p in projects]
    configs = [d / n for d in dirs + projects for n in ('opencode.json', 'opencode.jsonc')]
    if version is None or version[0] == 1:
        configs.append(layout.opencode_default / 'config.json')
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


def check_opencode_v1_commands(layout, names):
    # V1 registers custom commands first and silently skips skills whose
    # slash command is taken. V2 mentions have a separate namespace.
    def check(name, path):
        if name in names:
            raise SetupError(f'OpenCode v1 command /{name} in {path} would hide the Lite skill. '
                             'Rename the command or choose a different --name-prefix.')

    dirs, configs = opencode_sources(layout, (1,))
    for path in configs:
        if path.is_file():
            commands = read_config_object(path).get('command')
            if isinstance(commands, dict):
                for name in commands:
                    check(name, path)
    for directory in dirs:
        for sub in ('command', 'commands'):
            root = directory / sub
            for path in root.rglob('*.md'):
                if path.is_file():
                    check(declared_name(path) or path.relative_to(root).with_suffix('').as_posix(), path)


def plugin_conflicts(layout, harnesses, version=None, discovered=None):
    issues = []
    projects = [] if layout.isolated else [Path.cwd(), *Path.cwd().parents]
    configs = []
    fallback = layout.home / '.claude/CLAUDE.md'
    explicit_fallback = False
    if 'opencode' in harnesses:
        dirs, configs = opencode_sources(layout, version)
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
        discovered = discover_skills(layout, harnesses, version)
    roots = {p for harness in harnesses for p in skill_roots(layout, harness)}
    for name in ('superpowers', 'using-superpowers'):
        candidates = {root / name for root in roots}
        for skills in discovered.values():
            candidates.update(p.parent if p.name == 'SKILL.md' else p for p in skills.get(name, []))
        for path in candidates:
            if exists(path) and not owned_marker(path):
                issues.append(f'{path}: full bootstrap remains discoverable')
    instructions = []
    if 'codex' in harnesses:
        instructions += [layout.codex / n for n in ('AGENTS.md', 'AGENTS.override.md')]
    if 'claude' in harnesses:
        instructions += [layout.claude / 'CLAUDE.md']
    if 'opencode' in harnesses:
        instructions += [layout.opencode / 'AGENTS.md']
        implicit_fallback = opencode_fallback_enabled(version) and not (layout.opencode / 'AGENTS.md').is_file()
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


def cleanup_old_instructions(layout, harnesses, plan, instruction_edit, migrate_legacy):
    paths = []
    if 'codex' in harnesses:
        paths += [layout.codex / 'AGENTS.md', layout.codex / 'AGENTS.override.md']
    if 'opencode' in harnesses:
        paths += [layout.opencode / 'AGENTS.md']
    if 'claude' in harnesses:
        paths += [layout.claude / 'CLAUDE.md']
    if 'pi' in harnesses:
        paths += layout.instruction_paths('pi')
    if 'antigravity' in harnesses:
        paths += layout.instruction_paths('antigravity')
    for path in paths:
        if path.is_file():
            edit = instruction_edit(path)
            body = edit.data.removeprefix(b'\xef\xbb\xbf')
            edit.data = edit.data[:len(edit.data) - len(body)] + OLD_BLOCK_RE.sub('', body.decode()).encode()
    if migrate_legacy and 'opencode' in harnesses:
        pattern = re.compile(rb'^# superpowers-lite:env:begin\r?\nexport ' + ENV_VAR.encode() +
                             rb'=1\r?\n# superpowers-lite:env:end(?:\r?\n|\Z)', re.M)
        for name in ('.profile', '.bashrc', '.zshenv', '.zshrc'):
            path = layout.home / name
            if path.is_file():
                before = fingerprint(path.resolve())
                old = path.read_bytes()
                body = old.removeprefix(b'\xef\xbb\xbf')
                cleaned = pattern.sub(b'', body)
                if re.search(rb'^# superpowers-lite:env:(?:begin|end)\b', cleaned, re.M):
                    raise SetupError(f'Edited or incomplete environment block in {path}. Review it before migrating.')
                new = old[:len(old) - len(body)] + cleaned
                if new != old:
                    plan.add(path.resolve(), new, 'remove owned environment block', expected=before)
        fish = layout.home / '.config' / 'fish' / 'conf.d' / 'superpowers-lite.fish'
        if fish.is_file() and not linked(fish):
            before = fingerprint(fish)
            if read(fish).strip() == f'set -gx {ENV_VAR} 1':
                plan.add(fish, None, 'remove owned environment file', expected=before)
    if 'opencode' in harnesses and os.environ.get(ENV_VAR):
        warn(f'{ENV_VAR} is set in this process. This installer no longer sets it. Restart after removing unmarked launcher settings; old Windows setx values have no ownership record and are not silently erased.')


def skill_files(root, harness, version=None, seen=None):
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
    # V1 globs for every SKILL.md. V2 stops at the first skill in a
    # directory tree. An unversioned audit must cover both loaders.
    nested = harness == 'codex' or (harness == 'opencode' and (version is None or version[0] == 1))
    if not nested and skill.is_file():
        yield skill
        return
    for path in sorted(root.iterdir()):
        if path.name.startswith('.') or path.name == 'node_modules':
            continue
        if path.is_dir():
            yield from skill_files(path, harness, version, seen)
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


def discover_skills(layout, harnesses, version=None):
    """Index nested skills once for the bootstrap audit and all public names."""
    discovered = {}
    for harness in set(harnesses) - {'claude'}:
        skills = discovered[harness] = {}
        for root in skill_roots(layout, harness):
            for path in skill_files(root, harness, version):
                # Only OpenCode v2 ignores the declared name. Check both
                # forms when auditing without an OpenCode version.
                names = {path.parent.name if path.name == 'SKILL.md' else path.stem}
                if harness != 'opencode' or version is None or version[0] == 1:
                    declared = declared_name(path)
                    if declared:
                        names.add(declared)
                for name in names:
                    skills.setdefault(name, []).append(path)
    return discovered


def check_collision(layout, harness, name, target, removed, discovered=None, version=None):
    roots = skill_roots(layout, harness)
    candidates = [root / name for root in roots]
    if harness == 'claude':
        candidates += [root.parent / 'commands' / (name + '.md') for root in roots]
    if harness in ('opencode', 'pi'):
        candidates += [root / (name + '.md') for root in roots]
    if harness != 'claude':
        if discovered is None:
            discovered = discover_skills(layout, {harness}, version)
        candidates += [p for p in discovered[harness].get(name, [])
                       if p.parent != target and p.parent not in removed]
    if harness == 'pi' or (harness == 'opencode' and version and version[0] == 2):
        root_skill = target.parent / 'SKILL.md'
        if root_skill.is_file():
            raise SetupError(f'The skill at {root_skill} prevents discovery of nested Lite entries. Move it to its own skill directory.')
    for path in dict.fromkeys(candidates):
        if path.absolute() == target.absolute() or path in removed:
            continue
        if exists(path):
            raise SetupError(f'Conflicting discoverable skill: {path}. Remove/migrate it; no global discovery-disable workaround is used.')


def prepare(args, layout, temp):
    manifest_before = fingerprint(layout.manifest)
    old = load_manifest(layout)
    state = copy.deepcopy(old)
    selected = set(args.only.split(',')) if args.only else (set(old['harnesses']) if args.uninstall else detected(layout))
    if not selected <= set(HARNESSES) or (not selected and not args.uninstall):
        raise SetupError('Select installed harnesses or explicitly pass --only ' + ','.join(HARNESSES) + '.')
    if 'antigravity' in selected and not layout.isolated and os.environ.get('ANTIGRAVITY_CONFIG_DIR'):
        warn('Ignoring ANTIGRAVITY_CONFIG_DIR: agy does not support it. Antigravity targets use ' + str(layout.antigravity) + '.')
    if args.uninstall:
        selected &= set(old['harnesses'])
        # The last uninstall may have retained bundles for running sessions.
        if not selected and not (args.prune and not args.only and manifest_before is not None):
            raise SetupError('No selected harness has an owned installation.')
    if not args.uninstall:
        version = opencode_version(args.opencode_version) if 'opencode' in selected else None
        discovered = discover_skills(layout, selected, version)
        conflicts = plugin_conflicts(layout, selected, version, discovered)
        if conflicts:
            raise SetupError('Existing full bootstrap/plugin detected. Disable it in its harness first:\n  ' + '\n  '.join(conflicts))
    plan = Plan(layout.store)
    legacy = [] if args.uninstall else legacy_entries(layout)
    if legacy:
        if not args.migrate_legacy:
            raise SetupError('Legacy shared install found. Use --migrate-legacy with every affected harness.')
        affected = set(HARNESSES) if layout.isolated else detected(layout) | ({'claude'} if any(p.parent == layout.claude / 'skills' for p in legacy) else set())
        if not affected <= selected:
            raise SetupError('Legacy migration must include: ' + ','.join(sorted(affected)))
        for path in legacy:
            plan.add(path, None, 'migrate verified legacy entry')
    if not args.uninstall:
        wanted = [s.strip() for s in args.skills.split(',') if s.strip()]
        if not wanted:
            raise SetupError('--skills cannot be empty; use --uninstall explicitly.')
        if version and version[0] == 1:
            check_opencode_v1_commands(layout, {args.name_prefix + s for s in wanted})
        root, provenance = fetch_source(args.ref, args.source, temp)
        bundle, digest, available = build_bundle(root, temp)
        if any(s not in available or not valid_name(args.name_prefix + s) for s in wanted):
            raise SetupError('Unknown skill or invalid final name (1–64 lowercase kebab-case characters). Available: ' + ', '.join(available))
        wanted = list(dict.fromkeys(wanted))
        destination = layout.store / 'bundles' / digest
        previous = {record['bundle'] for h, record in old['harnesses'].items() if h in selected}
        for prior_digest in previous - {digest}:
            prior_path = layout.store / 'bundles' / prior_digest
            if fingerprint(prior_path) not in (None, prior_digest):
                raise SetupError(f'Private library was modified: {prior_path}')
        library_before = fingerprint(destination)
        if library_before not in (None, digest):
            raise SetupError(f'Private library was modified: {destination}')
        plan.add(destination, bundle, 'private upstream library, original paths preserved', expected=library_before)
        major = version[0] if version else None
    edits = {}
    def config(path):
        key = str(path.absolute())
        if key not in edits:
            edits[key] = ConfigEdit(path)
        return edits[key]
    instructions = {}
    def instruction_edit(path):
        key = str(path.resolve())
        if key not in instructions:
            instructions[key] = InstructionEdit(path)
        return instructions[key]
    if not args.uninstall:
        cleanup_old_instructions(layout, selected, plan, instruction_edit, args.migrate_legacy)
    for harness in sorted(selected):
        prior = old['harnesses'].get(harness, {})
        tuning = copy.deepcopy(prior.get('tuning', {}))
        if args.workflow_guidance is not None:
            tuning['workflow_guidance'] = args.workflow_guidance
        guidance = not args.uninstall and tuning.get('workflow_guidance', True)
        target = layout.instruction_paths(harness)[0] if guidance else None
        if guidance and harness == 'codex':
            override = layout.instruction_paths(harness)[1]
            if instruction_edit(override).data.decode('utf-8-sig').strip():
                target = override
        if guidance and harness == 'pi':
            # Pi loads the first existing file, including an empty file. Append
            # there so creating AGENTS.md does not hide an existing CLAUDE.md.
            target = next((p for p in layout.instruction_paths('pi')
                           if instruction_edit(p).original is not None), layout.pi / 'AGENTS.md')
        owned_instruction = prior.get('instruction')
        if owned_instruction:
            original_path = Path(owned_instruction['path'])
            if original_path.resolve() != Path(owned_instruction['target']):
                raise SetupError(f'Instruction link target changed: {original_path}; restore the original target before updating/uninstalling.')
            if original_path != target:
                instruction_edit(original_path).update(harness, original_path, owned_instruction, False)
                owned_instruction = None
        instruction_record = (instruction_edit(target).update(harness, target, owned_instruction, True)
                              if target is not None else None)
        for path, record in prior.get('configs', {}).items():
            if 'target' in record and Path(path).resolve() != Path(record['target']):
                raise SetupError(f'Configuration link target changed: {path}. Restore the original target first.')
            config(Path(path)).release(record)
        next_names = [] if args.uninstall else [args.name_prefix + s for s in wanted]
        entry_before = {}
        for name, record in prior.get('entries', {}).items():
            path = Path(record['path'])
            entry_before[name] = fingerprint(path)
            if entry_before[name] not in (None, record['digest']):
                raise SetupError(f'User-modified owned entry: {path}; preserve edits before replacement/uninstall.')
            if name not in next_names:
                plan.add(path, None, f'remove obsolete {harness} entry', expected=entry_before[name])
        if args.uninstall:
            state['harnesses'].pop(harness, None)
            continue
        entries = {}
        for skill, name in zip(wanted, next_names):
            path = layout.entry(harness, name)
            if exists(path) and name not in prior.get('entries', {}):
                raise SetupError(f'Refusing to overwrite unowned entry: {path}')
            check_collision(layout, harness, name, path, legacy, discovered, version)
            content = entry_text(harness, name, skill, destination, major)
            if harness == 'claude':
                stage = temp / ('claude-' + name + '.md')
                stage.write_bytes(content)
                stage.chmod(0o600)
                plan.add(path, content, 'manual command-format skill, no duplicate discovery root', expected=entry_before.get(name))
            else:
                stage = temp / harness / name
                stage.mkdir(parents=True)
                (stage / 'SKILL.md').write_bytes(content)
                (stage / MARKER).write_bytes(json_bytes({'source': REPO, 'schema': SCHEMA, 'installer': VERSION, 'harness': harness, 'name': name}))
                if harness == 'codex':
                    (stage / 'agents').mkdir()
                    (stage / 'agents' / 'openai.yaml').write_text('policy:\n  allow_implicit_invocation: false\n', encoding='utf-8')
                plan.add(path, stage, 'manual skill entry', expected=entry_before.get(name))
            entries[name] = {'path': str(path.absolute()), 'digest': fingerprint(stage), 'upstream_name': skill}
        if harness == 'opencode':
            edit = config(layout.config(harness))
            fallback = layout.home / '.claude' / 'CLAUDE.md'
            agents = instruction_edit(layout.opencode / 'AGENTS.md')
            still_owned_file = (prior.get('instruction') or {}).get('created', False)
            # Include upgrades from Lite versions that didn't know about
            # the V2 fallback. Don't import a Lite-only Claude reminder.
            tuning.pop('claude_instruction_fallback', None)
            preserve_fallback = guidance and (agents.original is None or still_owned_file)
            # Removing the reminder can also remove AGENTS.md, activating
            # a fallback that was hidden during the initial bootstrap audit.
            if ((preserve_fallback or agents.result() is None)
                    and opencode_fallback_enabled(version) and fallback.is_file()):
                contents = fallback.read_bytes().removeprefix(b'\xef\xbb\xbf').strip()
                claude_record = old['harnesses'].get('claude', {}).get('instruction')
                lite_only = (claude_record and Path(claude_record['path']) == fallback
                             and hashlib.sha256(contents).hexdigest() == claude_record['digest'])
                if has_bootstrap(contents.decode('utf-8')):
                    raise SetupError(f'Existing full bootstrap in OpenCode instruction fallback: {fallback}')
                if preserve_fallback and contents and not lite_only:
                    edit.add_claude_instruction(fallback)
                    tuning['claude_instruction_fallback'] = True
            if args.migrate_legacy:
                names = {p.name for p in legacy if (p / 'SKILL.md').is_file()}
                present, rules = get_at(edit.data, ['permission', 'skill'])
                if present and isinstance(rules, dict):
                    for name in names:
                        if rules.get(name) == 'ask':
                            rules.pop(name)
            if major == 1:
                edit.table(['permission'], shorthand=True)
                edit.table(['permission', 'skill'], shorthand=True)
                for name in next_names:
                    edit.put(['permission', 'skill', name], 'deny')
                edit.order_last(['permission', 'skill'], next_names)
                edit.order_last(['permission'], ['skill'])
            elif 'permission' in edit.data:
                warn(f'{edit.path} still contains unrelated V1 permission settings; V2 uses permissions.')
        if harness == 'codex':
            edit = config(layout.config(harness))
            if args.enable_codex_multi_agent:
                tuning['enable_multi_agent'] = True
            if args.codex_subagent_model:
                tuning['model'] = args.codex_subagent_model
            if args.codex_subagent_effort:
                tuning['effort'] = args.codex_subagent_effort
            if tuning.get('enable_multi_agent'):
                # Recent Codex versions warn on this legacy V1 switch. Only
                # override it when the user actually has it configured.
                if get_at(edit.data, ['features', 'multi_agent'])[0]:
                    edit.put(['features', 'multi_agent'], True)
                edit.table(['agents'])
                edit.put(['agents', 'enabled'], True)
            for flag, key in [('model', 'default_subagent_model'), ('effort', 'default_subagent_reasoning_effort')]:
                if flag in tuning:
                    edit.table(['agents'])
                    edit.put(['agents', key], tuning[flag])
            if get_at(edit.data, ['agents', 'enabled']) == (True, False):
                warn('Codex agents.enabled is false. Use --enable-codex-multi-agent to change that preference.')
            elif get_at(edit.data, ['features', 'multi_agent']) == (True, False):
                warn('The legacy Codex multi-agent fallback is disabled in features.multi_agent.')
        state['harnesses'][harness] = {'entries': entries, 'bundle': digest, 'provenance': provenance, 'tuning': tuning,
                                      'opencode_major': major if harness == 'opencode' else None, 'configs': {},
                                      'instruction': instruction_record}
        for key, edit in edits.items():
            if edit.ops:
                state['harnesses'][harness]['configs'][key] = {
                    'ops': copy.deepcopy(edit.ops), 'created': edit.created, 'target': str(edit.path.resolve())}
                edit.ops.clear()
    for edit in instructions.values():
        result = edit.result()
        if result != edit.original:
            plan.add(edit.path, result, 'scoped workflow guidance; preserve surrounding instructions', expected=edit.before)
    for edit in edits.values():
        result = edit.result()
        if result != edit.original:
            warn(f'Reformatting {edit.path}; original comments remain in the transaction backup. Values are parsed and validated.')
            plan.add(edit.path, result, 'validated config and reversible owned settings', expected=edit.before)
    state['installer'] = VERSION
    state['schema'] = SCHEMA
    plan.add(layout.manifest, json_bytes(state), 'per-harness ownership and exact source provenance', expected=manifest_before)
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


def markdown_contract(text):
    """Extract executable examples and template substitutions, not prose."""
    blocks, current, fence, language = [], [], None, ''
    for line in text.splitlines():
        match = re.match(r'^([ \t]*)(`{3,}|~{3,})(.*)$', line)
        if fence is None and match:
            fence, language = match[2], match[3].strip().lower()
            # The reviewer prompt contains a Bash fence indented four
            # spaces. Its closing line is part of the surrounding prompt.
            max_indent = max(3, len(match[1].expandtabs(4)))
            current = []
        elif (fence is not None and match and len(match[1].expandtabs(4)) <= max_indent
              and match[2].startswith(fence) and not match[3].strip()):
            if language not in ('mermaid', 'dot', 'text', 'plaintext'):
                blocks.append((language, '\n'.join(current)))
            fence = None
        elif fence is not None:
            current.append(line)
    if fence is not None:
        raise SetupError('Unclosed Markdown code fence')
    # Keep repeated fields. Ignore Markdown link labels and [X] checkboxes.
    substitutions = sorted(re.findall(
        r'\$\{[^}\n]+\}|\{\{[^}\n]+\}\}|\{[A-Z][A-Z0-9_]*\}|\[[A-Z][A-Z0-9_]+\](?![\[(])', text))
    return blocks, substitutions


def unresolved_references(bundle):
    missing = set()
    root = bundle.resolve()
    for path in bundle.rglob('*.md'):
        text = read(path)
        references = [(path.parent, t) for t in re.findall(r'\]\(([^\s)]+)', text)]
        parts = path.relative_to(bundle).parts
        skill = bundle.joinpath(*parts[:2]) if len(parts) > 2 and parts[0] == 'skills' else path.parent
        for target in re.findall(r'`(?:(?:bash|sh|node|python3?)\s+)?((?:\.{1,2}/|scripts/|references/|templates/)[^`\s]+)', text):
            # Inline helper paths follow the entry's skill-relative mapping.
            # Markdown links stay relative to the document containing them.
            base = skill if target.startswith(('scripts/', './scripts/')) else path.parent
            references.append((base, target))
        for base, target in references:
            target = target.strip('<>')
            if target.startswith(('#', '/', '~')) or re.match(r'[a-zA-Z][\w+.-]*:', target):
                continue
            if any(char in target for char in ('{', '}', '*', '<', '>')):
                continue
            relative = urllib.parse.unquote(target.split('#')[0].split('?')[0])
            resolved = (base / relative).resolve()
            if relative and (not resolved.is_relative_to(root) or not resolved.exists()):
                missing.add((path.relative_to(bundle).as_posix(), target))
        for name in re.findall(r'\bsuperpowers:([a-z0-9]+(?:-[a-z0-9]+)*)', text):
            if not (bundle / 'skills' / name / 'SKILL.md').is_file():
                missing.add((path.relative_to(bundle).as_posix(), 'superpowers:' + name))
    return missing


def compatibility_issues(previous, candidate):
    """Conservative installer contract; workflow prose is intentionally allowed."""
    def files(root):
        return {p.relative_to(root).as_posix(): p for p in root.rglob('*') if p.is_file()}
    old, new = files(previous), files(candidate)
    issues = [f'Removed bundled file: {name}' for name in sorted(old.keys() - new.keys())]
    for name, path in sorted(new.items()):
        earlier = old.get(name)
        if earlier and fingerprint(earlier) == fingerprint(path):
            continue
        if name == 'package.json' and earlier:
            # Only a version bump in the generated Node metadata is benign.
            before, after = load_json(read(earlier)), load_json(read(path))
            old_version = before.pop('version', '')
            new_version = after.pop('version', '')
            if old_version and not new_version.strip():
                issues.append('Missing visual companion version in package.json')
            if before == after:
                continue
        if path.suffix != '.md':
            if name != 'LICENSE':
                issues.append(f'{"Changed" if earlier else "Added"} helper or non-prose asset requires review: {name}')
            continue
        try:
            after_blocks, after_substitutions = markdown_contract(read(path))
            if earlier:
                before_blocks, before_substitutions = markdown_contract(read(earlier))
                if before_blocks != after_blocks:
                    issues.append(f'Executable/example code blocks changed: {name}')
                if before_substitutions != after_substitutions:
                    issues.append(f'Template/runtime substitutions changed: {name}')
            elif after_blocks or after_substitutions:
                issues.append(f'New executable examples or substitutions require review: {name}')
        except SetupError as exc:
            issues.append(f'{name}: {exc}')
    for name, target in sorted(unresolved_references(candidate) - unresolved_references(previous)):
        issues.append(f'New unresolved reference in {name}: {target}')
    return issues


def validate_ref_installations(previous, candidate, temporary, skills):
    """Exercise both adapters with temporary homes, without running upstream code."""
    for major in ('1', '2'):
        home = temporary / ('validation-home-' + major)
        common = ['--home', str(home), '--only', ','.join(HARNESSES), '--opencode-version', major]
        layout = Layout(str(home))
        with contextlib.redirect_stdout(io.StringIO()):
            main(common + ['--source', str(previous)])
            update = common + ['--source', str(candidate), '--skills', ','.join(skills)]
            main(update)
            installed = fingerprint(home)
            main(update)
            if fingerprint(home) != installed:
                raise SetupError(f'OpenCode v{major} validation: repeated update is not idempotent')
            state = load_manifest(layout)
            expected = {'superpowers-' + s for s in skills}
            if set(state['harnesses']) != set(HARNESSES) or any(
                    set(record['entries']) != expected for record in state['harnesses'].values()):
                raise SetupError('Candidate installation did not create every public entry')
            for record in state['harnesses'].values():
                if fingerprint(layout.store / 'bundles' / record['bundle']) != record['bundle']:
                    raise SetupError('Candidate library failed content verification')
                for entry in record['entries'].values():
                    if fingerprint(Path(entry['path'])) != entry['digest']:
                        raise SetupError('Candidate entry failed ownership verification')
            main(common + ['--uninstall', '--prune'])
            if load_manifest(layout)['harnesses'] or any(layout.entry(h, name).exists() for h in HARNESSES for name in expected):
                raise SetupError('Candidate uninstall validation failed')
            if any((layout.store / 'bundles').iterdir()):
                raise SetupError('Candidate uninstall left unused private libraries')
            if any(layout.config(h).exists() for h in ('codex', 'opencode')):
                raise SetupError('Candidate uninstall left owned configuration')
            if any(path.exists() for h in HARNESSES for path in layout.instruction_paths(h)):
                raise SetupError('Candidate uninstall left owned workflow instructions')
            main(common + ['--source', str(candidate)])
            main(common + ['--uninstall', '--prune'])


def update_default_ref(dry_run=False):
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
        with tempfile.TemporaryDirectory(prefix='superpowers-ref-check-') as temp:
            temporary = Path(temp)
            candidate, provenance = fetch_source('HEAD', None, temporary / 'candidate')
            latest = provenance['git_commit']
            if latest == DEFAULT_REF:
                print(f'DEFAULT_REF is already current: {latest}')
                return
            previous, _ = fetch_source(DEFAULT_REF, None, temporary / 'previous')
            print(f'Checking installer compatibility: {DEFAULT_REF} -> {latest}')
            try:
                old_bundle, _, _ = build_bundle(previous, temporary / 'previous')
                new_bundle, _, skills = build_bundle(candidate, temporary / 'candidate')
                issues = compatibility_issues(old_bundle, new_bundle)
                if issues:
                    raise SetupError('\n  ' + '\n  '.join(issues))
                validate_ref_installations(previous, candidate, temporary, skills)
            except (SetupError, OSError, ValueError) as exc:
                raise SetupError(f'Compatibility check rejected {DEFAULT_REF} -> {latest}; DEFAULT_REF unchanged.\n{exc}') from exc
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


def parser():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--source', help='local upstream checkout; exact content fingerprint recorded')
    ap.add_argument('--ref', default=DEFAULT_REF, help=f'commit/tag/branch; pinned default: {DEFAULT_REF}')
    ap.add_argument('--skills', default=','.join(DEFAULT_SKILLS), help='public entry skills; dependency library remains private')
    ap.add_argument('--name-prefix', default='superpowers-')
    ap.add_argument('--only', help=','.join(HARNESSES) + '; explicit selection also works before a CLI exists')
    ap.add_argument('--home', help='isolated install home; ignores harness path environment overrides')
    ap.add_argument('--opencode-config', help='explicit effective OpenCode config file')
    ap.add_argument('--opencode-version', help='override detection with 1, 2 (current), or a full version (v1>=1.18.30 or v2>=2.0.4)')
    ap.add_argument('--no-opencode-v1', dest='opencode_version', action='store_const', const='2', help='legacy alias for --opencode-version 2')
    ap.add_argument('--enable-codex-multi-agent', action='store_true', help='explicitly enable global Codex multi-agent settings')
    ap.add_argument('--codex-subagent-model', help='explicit global model default, restored on uninstall')
    ap.add_argument('--codex-subagent-effort', choices=['minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra'], help='explicit global effort, works without model option')
    ap.add_argument('--workflow-guidance', action=argparse.BooleanOptionalAction, default=None,
                    help='managed global reminders for explicitly started workflows (default: enabled; preference retained)')
    ap.add_argument('--migrate-legacy', action='store_true', help='migrate verified old shared layout for all affected harnesses')
    ap.add_argument('--uninstall', action='store_true', help='remove selected owned entries and restore owned settings')
    ap.add_argument('--prune', action='store_true', help='also remove unused private libraries; close old sessions first')
    ap.add_argument('--recover', action='store_true', help='recover interrupted transaction; ensure no installer is running')
    ap.add_argument('--audit', action='store_true', help='report known full-bootstrap conflicts without installing')
    ap.add_argument('--dry-run', action='store_true', help='build and validate the entire plan without target writes')
    ap.add_argument('--update-default-ref', action='store_true', help='validate latest upstream compatibility, then update this script in place; optionally --dry-run')
    return ap


def main(argv=None):
    args = parser().parse_args(argv)
    if args.update_default_ref:
        supplied = sys.argv[1:] if argv is None else argv
        if any(value not in ('--update-default-ref', '--dry-run') for value in supplied):
            raise SetupError('--update-default-ref accepts only --dry-run; it does not modify installations.')
        update_default_ref(args.dry_run)
        return 0
    for option in ('home', 'only', 'source', 'ref', 'opencode_config'):
        value = getattr(args, option)
        if value is not None and not value.strip():
            raise SetupError(f'--{option.replace("_", "-")} cannot be empty.')
    if args.only:
        names = [x.strip() for x in args.only.split(',')]
        if not names or any(x not in HARNESSES for x in names):
            raise SetupError('--only accepts ' + ','.join(HARNESSES) + '; empty/unknown entries are errors.')
        args.only = ','.join(dict.fromkeys(names))
    layout = Layout(args.home, args.opencode_config)
    if args.recover:
        if args.dry_run:
            raise SetupError('--recover cannot be combined with --dry-run')
        recover(layout.store)
        return 0
    if args.audit:
        version = opencode_version(args.opencode_version) if args.opencode_version is not None else None
        conflicts = plugin_conflicts(layout, set(args.only.split(',')) if args.only else set(HARNESSES), version)
        for item in conflicts:
            print('CONFLICT: ' + item)
        print('No known bootstrap entry points found.' if not conflicts else 'Disable full installs before installing Lite.')
        return int(bool(conflicts))
    with InstallLock(layout.store) as lock, tempfile.TemporaryDirectory(prefix='superpowers-lite-') as temporary:
        plan, state, selected = prepare(args, layout, Path(temporary))
        print('Validated plan:')
        plan.display()
        if args.dry_run:
            print('Dry run: no installation targets changed.')
        else:
            plan.apply(lock=lock)
        if not args.uninstall:
            for harness in sorted(selected):
                record = state['harnesses'][harness]
                prefix = {'codex': '$', 'pi': '/skill:'}.get(harness, '/')
                if harness == 'opencode' and record['opencode_major'] == 2:
                    prefix = '@'
                print(harness + ': ' + '  '.join(prefix + n for n in record['entries']))
                if prefix == '@':
                    print('In OpenCode v2, select the skill from the @ suggestions or the /skills menu.')
        print('Restart affected harness sessions. Managed workflow reminders apply only after explicit invocation; no bootstrap hooks are installed.')
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (SetupError, OSError, ValueError, zipfile.BadZipFile) as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        raise SystemExit(1)
