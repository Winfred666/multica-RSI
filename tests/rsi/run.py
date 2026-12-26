"""Run the RSI release checks on a disposable loopback stack."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
from contextlib import ExitStack
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SERVER = ROOT / 'server'
SKILL = 'multica-featssship-develop-review'


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def start(stack, name, args, cwd, env):
    log = stack.enter_context((Path(env['HOME']) / f'{name}.log').open('w'))
    proc = subprocess.Popen(args, cwd=cwd, env=env, stdout=log, stderr=log)

    def stop():
        proc.terminate()
        proc.wait(timeout=30)

    stack.callback(stop)
    return proc


def ports():
    with ExitStack() as stack:
        sockets = [stack.enter_context(socket.socket()) for _ in range(3)]
        for sock in sockets:
            sock.bind(('127.0.0.1', 0))
        return [str(sock.getsockname()[1]) for sock in sockets]


def check(tmp, stack):
    skill = Path(os.getenv('FEATSSSHIP_SKILL', ROOT / '.agents/skills' / SKILL)).resolve()
    if not (skill / 'controller.py').is_file():
        raise SystemExit(f'Set FEATSSSHIP_SKILL to the installed {SKILL} directory.')
    for tool in ('initdb', 'pg_ctl', 'dot', 'node', 'git', 'python3'):
        if not shutil.which(tool):
            raise SystemExit(f'Add {tool} to PATH before running the release checks.')
    run('go', 'test', './internal/daemon', '-run', '^TestCodexPluginInheritsRuntimeMcpWithoutAgentConfig$', '-count=1', cwd=SERVER)
    bin_dir = tmp / 'bin'
    bin_dir.mkdir()
    # Constrain this build to loopback without changing product defaults.
    main = SERVER / 'cmd/server/main.go'
    source = main.read_text().replace('newMainHTTPServer(":"+port', 'newMainHTTPServer("127.0.0.1:"+port')
    assert 'newMainHTTPServer("127.0.0.1:"+port' in source
    (tmp / 'main.go').write_text(source)
    (tmp / 'overlay.json').write_text(json.dumps({'Replace': {str(main): str(tmp / 'main.go')}}))
    run('go', 'build', '-overlay', tmp / 'overlay.json', '-o', bin_dir,
        './cmd/server', './cmd/migrate', './cmd/multica', cwd=SERVER)

    pg, api, web = ports()
    base = f'http://127.0.0.1:{api}'
    origin = f'http://127.0.0.1:{web}'
    run('initdb', '-D', tmp / 'pg', '-U', 'rsi', '-A', 'trust', '--no-sync', stdout=subprocess.DEVNULL)
    run('pg_ctl', '-D', tmp / 'pg', '-l', tmp / 'db.log', '-o', f'-h 127.0.0.1 -k {tmp} -p {pg}', 'start')
    stack.callback(run, 'pg_ctl', '-D', tmp / 'pg', '-m', 'fast', 'stop')
    # No caller token, managed provider or Git checkout enters the test profile.
    env = dict(HOME=str(tmp), TMPDIR=str(tmp), PATH=f'{bin_dir}:/usr/bin:/bin', LANG='C.UTF-8',
               DATABASE_URL=f'postgres://rsi@127.0.0.1:{pg}/postgres?sslmode=disable',
               APP_ENV='development', PORT=api, MULTICA_DEV_VERIFICATION_CODE='888888',
               FRONTEND_ORIGIN=origin, MULTICA_APP_URL=origin, LOCAL_UPLOAD_DIR=str(tmp / 'uploads'),
               LOCAL_UPLOAD_BASE_URL=base, DO_NOT_TRACK='1')
    for tool in ('dot', 'python3', 'git'):
        (bin_dir / tool).symlink_to(shutil.which(tool))
    shutil.copy(HERE / 'provider.py', bin_dir / 'claude')
    (bin_dir / 'claude').chmod(0o755)
    with (tmp / 'migrate.log').open('w') as log:
        run('migrate', 'up', cwd=SERVER, env=env, stdout=log, stderr=log)
    server = start(stack, 'server', ['server'], tmp, env)
    for _ in range(100):
        if server.poll() is not None:
            raise RuntimeError('server exited during startup')
        try:
            with urlopen(base + '/health', timeout=1):
                break
        except OSError:
            time.sleep(.2)
    else:
        raise RuntimeError('server did not become ready')

    node = shutil.which('node')
    client = Path(os.getenv('RSI_CLIENT_ROOT', ROOT))
    web_env = dict(HOME=str(tmp), TMPDIR=str(tmp), PATH=os.environ['PATH'], NEXT_PUBLIC_API_URL=base,
                   NEXT_TELEMETRY_DISABLED='1', NEXT_PUBLIC_WS_URL=f'ws://127.0.0.1:{api}/ws')
    start(stack, 'web', [node, client / 'node_modules/next/dist/bin/next', 'dev',
                         '--hostname', '127.0.0.1', '--port', web], client / 'apps/web', web_env)
    browser_env = dict(env, PLAYWRIGHT_BROWSERS_PATH=os.getenv('PLAYWRIGHT_BROWSERS_PATH', str(Path.home() / '.cache/ms-playwright')),
                       LD_LIBRARY_PATH=os.getenv('LD_LIBRARY_PATH', ''), CHROMIUM=os.getenv('CHROMIUM', ''))
    run(node, HERE / 'live.mjs', skill, cwd=tmp, env=browser_env)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='rsi-') as directory, ExitStack() as services:
        try:
            check(Path(directory), services)
        except Exception:
            for filename in Path(directory).glob('*.log'):
                print(filename.name, filename.read_text()[-1200:])
            raise
