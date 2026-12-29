"""Store exact source versions once, independently of session traces."""
import hashlib
import io
import os
import tarfile
import tempfile
from pathlib import Path

from prospective_control.personal_world.audit import digest, save_json
from prospective_control.artifacts import local_run


def archive_files(repo, files, category="code", storage_root=None):
    """Return a shared archive reference for a mapping of relative names to bytes."""
    repo = Path(repo)
    hashes = {name: hashlib.sha256(body).hexdigest() for name, body in sorted(files.items())}
    identity = digest(hashes)
    archive = (Path(storage_root) if storage_root is not None else repo / "archive" / category / "experiment_source_snapshots") / (identity + ".tar.gz")
    archive.parent.mkdir(parents=True, exist_ok=True)
    if not archive.exists():
        with tempfile.NamedTemporaryFile(dir=archive.parent, suffix=".tmp") as temporary:
            with tarfile.open(fileobj=temporary, mode="w:gz") as bundle:
                for name, body in sorted(files.items()):
                    entry = tarfile.TarInfo(name)
                    entry.size = len(body)
                    entry.mode = 0o644
                    bundle.addfile(entry, io.BytesIO(body))
            temporary.flush()
            # Publish complete archives atomically, including concurrent sessions.
            try:
                os.link(temporary.name, archive)
            except FileExistsError:
                pass
    with tarfile.open(archive, "r:gz") as bundle:
        actual = {member.name: hashlib.sha256(bundle.extractfile(member).read()).hexdigest()
                  for member in bundle.getmembers() if member.isfile()}
    if actual != hashes:
        raise ValueError(f"Source archive integrity mismatch: {archive}")
    return {"format": "tar.gz", "archive": str(archive.relative_to(repo)),
            "content_hash": identity, "files": hashes}


def freeze_sources(directory, repo, paths, storage_root=None):
    repo = Path(repo)
    if storage_root is None and local_run(repo, directory):
        storage_root = repo / '.cache' / 'source_snapshots'
    files = {str(Path(path).relative_to(repo)): Path(path).read_bytes() for path in paths}
    reference = archive_files(repo, files, storage_root=storage_root)
    save_json(Path(directory) / "source_versions.json", reference["files"])
    save_json(Path(directory) / "source_snapshot.json", reference)
    return reference
