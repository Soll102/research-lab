"""Exercise both the bundled resource checks and the regular Qt event loop."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile


def smoke(executable: Path, *args: str) -> None:
    for mode in ('--selftest', '--smoke-test'):
        with tempfile.TemporaryDirectory(prefix='rl-smoke-') as folder:
            env = {name: os.environ[name] for name in (
                'WINDIR', 'SYSTEMROOT', 'COMSPEC', 'PATHEXT', 'SystemDrive', 'PROCESSOR_ARCHITECTURE',
            ) if name in os.environ}
            env.update({name: folder for name in (
                'LOCALAPPDATA', 'APPDATA', 'HOME', 'USERPROFILE', 'TEMP', 'TMP', 'TMPDIR',
            )})
            env['PATH'] = str(Path(env.get('SYSTEMROOT', '/')) / 'System32') if os.name == 'nt' else os.defpath
            env.update(QT_QPA_PLATFORM='offscreen', NEWSREPORTS_NO_AUTO_MODEL_REFRESH='1')
            subprocess.run([str(executable), *args, mode], env=env, cwd=folder,
                           check=True, timeout=120)
            print(f'{executable.name} {mode}: passed', flush=True)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mode', choices=('onedir', 'onefile'))
    args = cli.parse_args()
    root = Path(__file__).resolve().parents[1] / 'dist' / 'reproducible'
    if args.mode == 'onedir':
        root /= 'Research Lab'
    smoke(root / 'Research Lab.exe')
