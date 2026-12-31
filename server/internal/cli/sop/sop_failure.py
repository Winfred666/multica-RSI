"""Only the engine can identify a failed action and distinguish it from its arguments."""

import errno
import json
import os
from pathlib import Path
import re
import subprocess
import traceback
from urllib.parse import quote

from sop_protocol import SOPError, redact


def git(directory, *args):
    return subprocess.check_output(['git', '-C', directory, *args], stderr=subprocess.DEVNULL, timeout=3)


def sources(script):
    root = Path(git(script.parent, 'rev-parse', '--show-toplevel').decode().strip())
    yield root, [script.relative_to(root).as_posix()]
    for record in (root / '.multica/featssship').glob('*.json'):
        source = json.loads(record.read_text()).get('source')
        if isinstance(source, str) and source:
            paths = git(source, 'ls-tree', '-r', '--name-only', 'HEAD').decode().splitlines()
            yield source, [path for path in paths if Path(path).name == script.name]


def source_uri(error, directory):
    frames = [(Path(frame.f_code.co_filename), line) for frame, line in traceback.walk_tb(error.__traceback__)]
    if isinstance(error, SyntaxError) and error.filename and error.lineno:
        frames.append((Path(error.filename), error.lineno))
    for path, line in reversed(frames):
        if not path.is_relative_to(directory):
            continue
        script = path.resolve()
        content = script.read_bytes()
        for repo, paths in sources(script):
            revision = git(repo, 'rev-parse', 'HEAD').decode().strip()
            for candidate in paths:
                try:
                    if git(repo, 'show', revision + ':' + candidate) != content:
                        continue
                except subprocess.CalledProcessError:
                    continue
                remote = git(repo, 'remote', 'get-url', 'origin').decode().strip().removesuffix('.git')
                remote = remote.replace('git@github.com:', 'https://github.com/')
                if re.fullmatch(r'https://github\.com/[\w.-]+/[\w.-]+', remote):
                    return f'{remote}/blob/{revision}/{quote(candidate)}#L{line}'
        break


def redact_inputs(message, context):
    values = {word.partition('=')[2] if word.startswith('--') else word for word in context['argv']}
    args = context.get('args')
    if args:
        for key, value in vars(args).items():
            if key not in {'event', 'extra', 'help'} and value is not None:
                values.update(map(str, value if isinstance(value, list) else [value]))
    for value in sorted(values - {''}, key=len, reverse=True):
        message = message.replace(value, '[REDACTED]')
    return message


def failure_message(error, context):
    if isinstance(error, SOPError) and isinstance(error.public_message, str):
        return redact_inputs(error.public_message, context).partition('\n')[0].strip()
    if isinstance(error, OSError) and error.errno in errno.errorcode:
        name = redact_inputs(error.filename, context) if isinstance(error.filename, str) else None
        return str(OSError(error.errno, os.strerror(error.errno), name))


def write_failure(destination, context):
    error = context.get('failure')
    detail = {'state': context.get('phase') or context.get('prior_status'), 'action': context.get('action')}
    if error is not None:
        if message := failure_message(error, context):
            detail['public_message'] = message
        try:
            detail['source'] = source_uri(error, context['sop_dir'])
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    try:
        Path(destination).write_text(json.dumps(redact(detail)), encoding='utf-8')
    except OSError:
        pass
