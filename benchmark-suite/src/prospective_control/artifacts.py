"""Verified, reversible packing of immutable research evidence."""
import gzip
import hashlib
import io
import json
import os
import re
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from zoneinfo import ZoneInfo

from prospective_control.personal_world.audit import save_json


def local_run(repo, directory):
    """Classify disposable checks/dry runs and personal browser runtime paths."""
    try:
        parts = Path(directory).resolve().relative_to(Path(repo).resolve()).parts
    except ValueError:
        return False
    if parts and parts[0] == '.cache':
        return True
    if len(parts) < 4 or parts[0] != 'outputs':
        return False
    name = parts[3]
    return (name.startswith(('offline_', 'prepare_', 'prepared_')) or
            parts[2:4] == ('memory_acceptance', 'failures') or
            parts[2] == 'human_workspace' and bool(re.fullmatch(
                r'[0-9a-f]{32}_[0-9a-f]{8}_\d{4}(?:_\d{2}){5}', name)))


def digest_file(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):result.update(block)
    return result.hexdigest()


def safe_path(root, name):
    relative = PurePosixPath(name)
    if relative.is_absolute() or '..' in relative.parts or not relative.parts:
        raise ValueError('Unsafe artifact path: ' + name)
    target = root.joinpath(*relative.parts)
    for component in [target, *target.parents]:
        if component == root.parent:break
        if component.is_symlink():raise ValueError('Artifact paths cannot contain symbolic links')
    return target


def verify(repo, manifest_path):
    repo = Path(repo).resolve()
    manifest = json.loads(Path(manifest_path).read_text())
    archive = safe_path(repo, manifest['archive'])
    if digest_file(archive) != manifest['archive_sha256']:raise ValueError('Archive hash mismatch')
    with tarfile.open(archive, 'r:gz') as bundle:
        seen = set()
        for member in bundle:
            safe_path(repo, member.name)
            if member.name in seen or member.name not in manifest['files']:
                raise ValueError('Duplicate or undeclared archive member')
            if not member.isfile() and not (member.islnk() and member.linkname in seen):
                raise ValueError('Archive must contain regular files or earlier internal hard links')
            content = bundle.extractfile(member).read()
            row = manifest['files'][member.name]
            if len(content) != row['bytes'] or hashlib.sha256(content).hexdigest() != row['sha256']:
                raise ValueError('Artifact hash mismatch: ' + member.name)
            seen.add(member.name)
        if seen != set(manifest['files']):raise ValueError('Archive has missing files')
    return manifest


def pack(repo, paths, archive, *, keep=(), reason='Compact preserved evidence'):
    """Preserve all bytes, verify, then relocate loose files into an archive."""
    supplied_repo = Path(repo).absolute()
    repo = supplied_repo.resolve();archive = Path(archive)
    if not archive.is_absolute():archive = repo / archive
    archive = archive.resolve()
    manifest_path = archive.with_name(archive.name.removesuffix('.tar.gz') + '.manifest.json')
    if archive.exists() or manifest_path.exists():raise FileExistsError('Never overwrite an evidence archive')
    archive.relative_to(repo)
    files = {}
    directories = set()
    for original in paths:
        original = Path(original)
        if not original.is_absolute():original = repo / original
        else:
            try:name = original.relative_to(repo)
            except ValueError:name = original.relative_to(supplied_repo)
            original = repo / name
        safe_path(repo, original.relative_to(repo).as_posix())
        if original.is_dir():
            directories.add(original)
            candidates = original.rglob('*')
        else:candidates = [original]
        for path in candidates:
            name = path.relative_to(repo).as_posix();safe_path(repo, name)
            if path.is_dir():directories.add(path);continue
            if not path.is_file():raise ValueError('Artifact must be a regular file: ' + name)
            files[name] = {'sha256':digest_file(path),'bytes':path.stat().st_size,
                           'mode':path.stat().st_mode & 0o777,'relocated':name not in set(keep)}
    if not files:raise ValueError('No files selected for packing')
    archive.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=archive.parent, suffix='.pending') as temporary:
        with gzip.GzipFile(fileobj=temporary,mode='wb',mtime=0) as compressed:
            with tarfile.open(fileobj=compressed,mode='w|') as bundle:
                contents = {}
                for name,row in sorted(files.items()):
                    item=tarfile.TarInfo(name);item.mode=row['mode'];item.mtime=0
                    if row['sha256'] in contents:
                        item.type=tarfile.LNKTYPE;item.linkname=contents[row['sha256']];bundle.addfile(item)
                    else:
                        body=(repo/name).read_bytes()
                        if hashlib.sha256(body).hexdigest()!=row['sha256']:raise ValueError('Source changed during packing: '+name)
                        item.size=len(body);bundle.addfile(item,io.BytesIO(body));contents[row['sha256']]=name
        temporary.flush();os.fsync(temporary.fileno());os.link(temporary.name,archive)
    manifest={'format':'evidence_tar_v1','created_at':datetime.now(ZoneInfo('America/Los_Angeles')).isoformat(),
              'reason':reason,'archive':archive.relative_to(repo).as_posix(),'archive_sha256':digest_file(archive),'files':files}
    save_json(manifest_path,manifest)
    verify(repo,manifest_path)
    # Check every source before any relocation; edited files are never discarded.
    for name,row in files.items():
        if digest_file(repo/name)!=row['sha256']:raise ValueError('Source changed before relocation: '+name)
    for name,row in files.items():
        if row['relocated']:
            if digest_file(repo/name)!=row['sha256']:raise ValueError('Source changed during relocation: '+name)
            (repo/name).unlink()
    for path in sorted(directories,key=lambda p:len(p.parts),reverse=True):
        if path.exists() and not any(path.iterdir()):path.rmdir()
    return manifest_path


def restore(repo, manifest_path, destination, selected=None):
    """Restore regular files safely; never overwrite different existing content."""
    repo=Path(repo).resolve();manifest=verify(repo,manifest_path)
    destination=Path(destination).resolve();destination.mkdir(parents=True,exist_ok=True)
    selected=set(selected) if selected else set(manifest['files'])
    if not selected <= set(manifest['files']):raise ValueError('Requested file is absent from the archive')
    with tarfile.open(repo/manifest['archive'],'r:gz') as bundle:
        # Validate conflicts before writing anything.
        for name in sorted(selected):
            target=safe_path(destination,name)
            if target.exists() and (not target.is_file() or digest_file(target)!=manifest['files'][name]['sha256']):
                raise FileExistsError('Refusing to overwrite edited file: '+str(target))
        for name in sorted(selected):
            target=safe_path(destination,name)
            if target.exists():continue
            target.parent.mkdir(parents=True,exist_ok=True)
            body=bundle.extractfile(name).read()
            with target.open('xb') as stream:stream.write(body)
            target.chmod(manifest['files'][name]['mode'])
    return len(selected)


RUN_SUMMARIES={'config.json','status.json','report.md','checks.json','test_results.json','usage.json',
               'actual_usage.json','source_snapshot.json','observations.json','validation.json','artifacts.json',
               'progress.json','steps.json','steps.md'}


def seal_run(repo, directory, extra_keep=()):
    """Keep results/configuration visible; pack trajectories and repeated metadata."""
    repo=Path(repo).resolve();directory=Path(directory).resolve()
    existing=directory/'artifacts.json'
    if existing.exists():return json.loads(existing.read_text())
    relative=directory.relative_to(repo)
    if not relative.parts or relative.parts[0] != 'outputs':
        raise ValueError('Only output runs can be sealed automatically')
    keep={str(p.relative_to(repo)) for p in directory.iterdir() if p.is_file() and p.name in RUN_SUMMARIES}
    keep.update(extra_keep)
    paths=[p for p in directory.iterdir() if p.name!='artifacts.json']
    if not paths:return None
    target=repo/'archive'/relative.parent/(directory.name+'.tar.gz')
    manifest_path=pack(repo,paths,target,keep=keep,reason='Keep results/configuration visible; preserve full trajectories and provenance in one verified bundle')
    data={'manifest':str(manifest_path.relative_to(repo)),'archive':str(target.relative_to(repo)),
          'restore':'python experiments/RQ2/manage_artifacts.py restore --manifest '+str(manifest_path.relative_to(repo))+' --destination /tmp/agent-evidence'}
    directory.mkdir(parents=True,exist_ok=True);save_json(existing,data)
    return data
