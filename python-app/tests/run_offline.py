"""Run a development check in a disposable source tree, without local run data.

This is a guard for our cooperative Python tests, not a sandbox for untrusted code.
The narrow build-only runners have stronger, separate process/IO restrictions.
"""
from __future__ import annotations

import argparse
import ipaddress
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile

APP = Path(__file__).resolve().parents[1]
WORKFLOW = Path('.github/workflows/ai-labs-windows-build.yml')
SOURCE_DIRS = {'core', 'tests', 'tools', 'assets', 'skills', 'benchmarks'}
SKIP_DIRS = {'__pycache__', 'results', 'cache', 'storage', 'output', 'dist', 'build'}


def copy_sources(destination: Path) -> Path:
    """Include local source edits, but never search private/ignored trees for fixtures."""
    files = subprocess.check_output([
        'git', '-C', str(APP.parent), 'ls-files', '-z', '--cached', '--others',
        '--exclude-standard', '--', 'python-app', WORKFLOW.as_posix(),
    ]).decode('utf-8')
    for name in filter(None, files.split('\0')):
        path = Path(name)
        if path != WORKFLOW:
            rel = path.relative_to('python-app')
            if len(rel.parts) > 1 and rel.parts[0] not in SOURCE_DIRS:
                continue
            if SKIP_DIRS.intersection(rel.parts) or any(p.startswith('.env') for p in rel.parts):
                continue
        source = APP.parent / path
        if source.resolve() != source or '..' in path.parts:
            raise ValueError(f'Unexpected linked test input: {path}')
        if source.is_file():  # A tracked path may have been removed in this working tree.
            target = destination / path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    return destination / 'python-app'


def restrict_network(event, args):
    # Deadline tests use a real loopback-only HTTP server with a random port.
    if event in {'socket.connect', 'socket.sendto', 'socket.sendmsg'}:
        address = args[-1]
        host = address[0] if isinstance(address, tuple) else None
    elif event in {'socket.getaddrinfo', 'socket.gethostbyname', 'socket.gethostbyaddr'}:
        host = args[0]
    else:
        return
    try:
        if ipaddress.ip_address(host).is_loopback:
            return
    except ValueError:
        pass
    raise PermissionError('Only loopback connections are allowed in offline checks')


def run(mode: str, *targets: str) -> int:
    sys.addaudithook(restrict_network)
    sys.path.insert(0, str(APP))
    from core import credentials

    def deny_native_store():
        raise AssertionError('Use a fake credential backend in offline tests')

    credentials.system_store = deny_native_store
    if mode == 'measure-runs':
        from measure_saved_runs import measure
        measure()
        return 0
    if mode.startswith('validate-'):
        script = APP / 'benchmarks' / mode.removeprefix('validate-') / 'benchmark.py'
        sys.argv = [str(script), 'validate']
        runpy.run_path(str(script), run_name='__main__')
        return 0
    import pytest
    args = [*(targets or ('tests',)), '-q', '--tb=short', '-rsf', '-p', 'no:cacheprovider']
    if mode == 'collect':
        args.append('--collect-only')
    return pytest.main(args)


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mode', choices=('collect', 'test', 'validate-labs', 'validate-research', 'measure-runs'))
    cli.add_argument('targets', nargs='*', help='Optional tests/test_name.py[::Class::method] selectors')
    args = cli.parse_args()
    if args.targets and args.mode not in ('test', 'collect'):
        cli.error('Test selectors are only valid for test and collect')
    for target in args.targets:
        if not re.fullmatch(r'tests/test_\w+\.py(?:::\w+)*', target):
            cli.error(f'Expected a test file or node inside tests/: {target}')
    with tempfile.TemporaryDirectory(prefix='rl-') as tmp:
        base = Path(tmp)
        source = copy_sources(base / 'src')
        profile = base / 'profile'
        profile.mkdir()
        env = {key: os.environ[key] for key in (
            'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT', 'PATH', 'PROCESSOR_ARCHITECTURE',
            'NUMBER_OF_PROCESSORS', 'LANG', 'LC_ALL', 'SystemDrive',
        ) if key in os.environ}
        env.update({name: str(profile) for name in (
            'APPDATA', 'LOCALAPPDATA', 'USERPROFILE', 'HOME', 'TEMP', 'TMP', 'TMPDIR',
        )})
        env.update(QT_QPA_PLATFORM='offscreen', NEWSREPORTS_NO_AUTO_MODEL_REFRESH='1',
                   PYTEST_DISABLE_PLUGIN_AUTOLOAD='1', PYTHONUTF8='1', NO_PROXY='*')
        child = 'import sys; sys.path.insert(0, "tests"); import run_offline; sys.exit(run_offline.run(*sys.argv[1:]))'
        return subprocess.call([sys.executable, '-I', '-B', '-X', 'utf8', '-c', child, args.mode, *args.targets],
                               cwd=source, env=env)


if __name__ == '__main__':
    raise SystemExit(main())
