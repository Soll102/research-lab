"""Explicit package preparation, NOT an experiment launcher or approval helper."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import re
import urllib.parse
import urllib.request

HERE = Path(__file__).resolve().parent
MAX_DOWNLOAD = 100 * 1024 * 1024


def validate_manifest(manifest):
    if manifest.get('schema') != 1 or manifest.get('platform') != 'linux/amd64' or manifest.get('python_abi') != 'cp312':
        raise ValueError('Wrong profile/platform/ABI')
    if not re.fullmatch(r'python@sha256:[a-f0-9]{64}', manifest.get('base_image', '')):
        raise ValueError('Base must be an immutable official Python reference')
    records = manifest.get('wheels', [])
    names = set(); total = 0
    for item in records:
        name = item['filename']
        if Path(name).name != name or not re.fullmatch(r'[A-Za-z0-9_.-]+\.whl', name):
            raise ValueError('Invalid wheel filename')
        if name in names or not re.fullmatch(r'[a-f0-9]{64}', item['sha256']):
            raise ValueError('Duplicate wheel/invalid digest')
        uri = urllib.parse.urlparse(item['url'])
        if uri.scheme != 'https' or uri.netloc != 'files.pythonhosted.org' or uri.query or uri.fragment or not uri.path.endswith('/'+name):
            raise ValueError('Only exact official PyPI wheel URLs are allowed')
        if type(item['bytes']) is not int or not 0 < item['bytes'] <= MAX_DOWNLOAD:
            raise ValueError('Invalid wheel size')
        names.add(name); total += item['bytes']
    if not records or total != manifest.get('total_bytes') or total > MAX_DOWNLOAD:
        raise ValueError('Total download budget mismatch')
    return records


def verified(path, record):
    if path.is_symlink() or not path.is_file() or path.stat().st_size != record['bytes']:
        return False
    digest = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024*1024), b''): digest.update(chunk)
    return digest.hexdigest() == record['sha256']


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Unexpected download redirect; inspect manually')


def prepare(output, download=False):
    manifest = json.loads((HERE/'wheel-manifest.json').read_text())
    records = validate_manifest(manifest)
    output = Path(output).absolute()
    if output.is_symlink(): raise ValueError('Output must not be a link')
    output.mkdir(parents=True, exist_ok=True)
    context_names = {'wheelhouse', 'Dockerfile', 'requirements.lock', 'runner.py', '.dockerignore'}
    if any(p.name not in context_names or p.is_symlink() for p in output.iterdir()):
        raise ValueError('Unexpected build-context file; use a fresh output directory')
    wheelhouse = output/'wheelhouse'
    if wheelhouse.is_symlink(): raise ValueError('Wheelhouse must not be a link')
    wheelhouse.mkdir(exist_ok=True)
    allowed = {r['filename'] for r in records}
    if any(p.name not in allowed for p in wheelhouse.iterdir()):
        raise ValueError('Unexpected wheelhouse files; use a fresh output directory')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    for record in records:
        path = wheelhouse/record['filename']
        if path.exists():
            if not verified(path, record): raise ValueError('Existing wheel identity mismatch: '+path.name)
        else:
            if not download: raise FileNotFoundError('Missing verified wheel: '+path.name)
            digest = hashlib.sha256(); total = 0
            # Exclusive write; partial files are intentionally preserved for review.
            with opener.open(record['url'], timeout=60) as response, path.open('xb') as f:
                if response.geturl() != record['url']: raise ValueError('Unexpected final URL')
                while True:
                    data = response.read(1024*1024)
                    if not data: break
                    total += len(data)
                    if total > record['bytes']: raise ValueError('Wheel exceeds declared size')
                    digest.update(data); f.write(data)
            if total != record['bytes'] or digest.hexdigest() != record['sha256']:
                raise ValueError('Wheel failed exact SHA256/size verification: '+path.name)
        print('VERIFIED '+path.name, flush=True)
    # Only trusted build files and vetted wheels enter the Docker context.
    for source in (HERE/'Dockerfile', HERE/'requirements.lock', HERE/'.dockerignore', HERE.parent/'runner.py'):
        target = output/source.name
        if target.exists() and target.read_bytes() != source.read_bytes():
            raise ValueError('Existing context file differs; use a fresh output directory')
        if not target.exists():
            with target.open('xb') as f: f.write(source.read_bytes())
    print(json.dumps({'status':'prepared','context':str(output),'wheel_bytes':manifest['total_bytes'],'wheels':len(records)}))
    return manifest


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description='Prepare hash-locked CPU wheels; does not build/run/approve jobs')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--download',action='store_true',help='Explicitly allow bounded official PyPI downloads')
    args=parser.parse_args()
    prepare(args.output,args.download)
