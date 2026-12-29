"""Lossless evidence packing, safe restoration, and compact run retention."""
import json
import tempfile
import unittest
from pathlib import Path

from prospective_control.artifacts import pack,verify,restore,seal_run,digest_file


class ArtifactTests(unittest.TestCase):
    def test_roundtrip_deduplicates_bytes_and_keeps_results_visible(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo=Path(tmp);run=repo/'outputs/RQ2/test/run';run.mkdir(parents=True)
            (run/'config.json').write_text('{"seed":0}')
            (run/'audit.jsonl').write_bytes(b'{"event":"retained"}\n'*100)
            (run/'copy.jsonl').write_bytes((run/'audit.jsonl').read_bytes())
            before={str(p.relative_to(repo)):digest_file(p) for p in run.iterdir()}
            reference=seal_run(repo,run)
            self.assertTrue((run/'config.json').is_file());self.assertFalse((run/'audit.jsonl').exists())
            self.assertTrue((run/'artifacts.json').is_file())
            manifest=verify(repo,repo/reference['manifest'])
            self.assertEqual(set(manifest['files']),set(before))
            dest=repo/'restored';restore(repo,repo/reference['manifest'],dest)
            for name,hash_ in before.items():self.assertEqual(digest_file(dest/name),hash_)
            self.assertEqual(seal_run(repo,run),reference)
            self.assertEqual(restore(repo,repo/reference['manifest'],dest),len(before))

    def test_tampering_or_conflicts_never_overwrite_user_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo=Path(tmp);source=repo/'outputs/item.txt';source.parent.mkdir();source.write_text('original')
            manifest=pack(repo,[source],repo/'archive/outputs/item.tar.gz')
            dest=repo/'dest';(dest/'outputs').mkdir(parents=True);(dest/'outputs/item.txt').write_text('user edit')
            with self.assertRaises(FileExistsError):restore(repo,manifest,dest)
            self.assertEqual((dest/'outputs/item.txt').read_text(),'user edit')
            data=json.loads(manifest.read_text());archive=repo/data['archive'];archive.write_bytes(b'corruption')
            with self.assertRaises(ValueError):restore(repo,manifest,dest)
            self.assertEqual((dest/'outputs/item.txt').read_text(),'user edit')

    def test_symlink_and_traversal_are_rejected_without_relocation(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo=Path(tmp);source=repo/'data.txt';source.write_text('retained')
            link=repo/'link.txt';link.symlink_to(source)
            with self.assertRaises(ValueError):pack(repo,[link],repo/'archive/outputs/item.tar.gz')
            self.assertTrue(source.is_file())
            from prospective_control.artifacts import safe_path
            for name in ['../outside','/absolute']:
                with self.assertRaises(ValueError):safe_path(repo,name)
