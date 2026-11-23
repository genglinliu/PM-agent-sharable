"""Fetch and verify immutable tau2 source; keep downloads in the local cache."""
import hashlib
import io
import json
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main():
    config = json.loads((ROOT / 'environments/tau2_v020.json').read_text())
    destination = ROOT / config['source_directory']
    if not destination.exists():
        data = urllib.request.urlopen(config['source_archive_url'], timeout=120).read()
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as bundle:
            for member in bundle.getmembers():
                parts = Path(member.name).parts[1:]
                if not parts:
                    continue
                if '..' in parts:
                    raise ValueError('Unexpected archive member')
                if member.issym() or member.islnk():
                    # The pinned archive links web/leaderboard task data to data/tau2;
                    # links are never extracted, and pinned files are verified below.
                    print('Skipped archive link: ' + '/'.join(parts))
                    continue
                path = destination.joinpath(*parts)
                if member.isdir():
                    path.mkdir(parents=True, exist_ok=True)
                elif member.isfile():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(bundle.extractfile(member).read())
    for name, expected in config['files_sha256'].items():
        if hashlib.sha256((destination / name).read_bytes()).hexdigest() != expected:
            raise ValueError('Pinned tau2 source mismatch: ' + name)
    print('Verified tau2 commit ' + config['commit'])


if __name__ == '__main__':
    main()
