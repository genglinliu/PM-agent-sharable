"""Fetch and verify immutable upstream sources and public benchmark inputs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import tarfile
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
NAMES = ('gaia2', 'halo', 'proact', 'pibench', 'mempabench', 'dcbench', 'vitabench', 'jarvisbench')


def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()


def download(url):
    request = urllib.request.Request(url, headers={'User-Agent': 'prospective-control-evaluation'})
    with urllib.request.urlopen(request, timeout=180) as response:
        return response.read()


def prepare(name):
    manifest = json.loads((ROOT / 'environments/benchmarks' / (name + '_source.json')).read_text())
    destination = ROOT / manifest['source_directory']
    if not destination.exists():
        with tarfile.open(fileobj=io.BytesIO(download(manifest['archive_url'])), mode='r:gz') as archive:
            for member in archive.getmembers():
                parts = Path(member.name).parts[1:]
                if not parts: continue
                if member.issym() or member.islnk() or '..' in parts:
                    raise ValueError('Unsupported archive member: ' + member.name)
                target = destination.joinpath(*parts)
                if member.isdir(): target.mkdir(parents=True, exist_ok=True)
                elif member.isfile():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(archive.extractfile(member).read())
    for relative, expected in manifest['files_sha256'].items():
        target = destination / relative
        if not target.is_file() or digest(target) != expected:
            raise ValueError('Pinned upstream file mismatch: ' + str(target))
    data_manifest = ROOT / 'environments/benchmarks' / (name + '_data.json')
    rows = json.loads(data_manifest.read_text())['files'] if data_manifest.exists() else []
    if name == 'gaia2':
        rows += json.loads((ROOT / 'environments/benchmarks/gaia2_filesystem_data.json').read_text())['files']
    def get_file(row):
        target = ROOT / row['path']
        if not target.exists():
            body = download(row['url'])
            if hashlib.sha256(body).hexdigest() != row['sha256']:
                raise ValueError('Downloaded data hash mismatch: ' + row['path'])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
        if digest(target) != row['sha256']:
            raise ValueError('Data hash mismatch: ' + row['path'])
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(get_file, rows))
    print(json.dumps({'benchmark': name, 'commit': manifest['commit'],
                      'source_files_verified': len(manifest['files_sha256']),
                      'input_files_verified': len(rows)}), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('benchmarks', nargs='+', choices=NAMES)
    args = parser.parse_args()
    for name in args.benchmarks: prepare(name)
