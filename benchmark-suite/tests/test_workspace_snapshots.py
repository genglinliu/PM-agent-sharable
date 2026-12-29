"""Shared source evidence remains exact across repeated and changed sessions."""
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from prospective_control.human_workspace.snapshots import freeze_sources


class WorkspaceSnapshotTests(unittest.TestCase):
    def test_sessions_share_immutable_source_and_changes_create_a_new_version(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            source = repo / "src/example.py"
            source.parent.mkdir()
            source.write_bytes(b"print('first')\n")
            references = []
            for name in ("first", "same", "changed"):
                directory = repo / name
                directory.mkdir()
                if name == "changed":
                    source.write_bytes(b"print('changed')\n")
                references.append(freeze_sources(directory, repo, [source]))
                self.assertFalse((directory / "source").exists())
                self.assertEqual(json.loads((directory / "source_versions.json").read_text()),
                                 references[-1]["files"])
            self.assertEqual(references[0], references[1])
            self.assertNotEqual(references[0]["archive"], references[2]["archive"])
            self.assertEqual(len(list((repo / "archive/code/experiment_source_snapshots").glob("*.tar.gz"))), 2)
            with tarfile.open(repo / references[0]["archive"]) as archive:
                self.assertEqual(archive.extractfile("src/example.py").read(), b"print('first')\n")
            (repo / references[0]["archive"]).write_bytes(b"corrupted")
            source.write_bytes(b"print('first')\n")
            with self.assertRaises(tarfile.ReadError):
                freeze_sources(repo / "first", repo, [source])

    def test_local_checks_share_cache_but_real_runs_keep_source_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            source = repo / 'example.py'; source.write_text('public source')
            local_paths = ['outputs/RQ2/memory_acceptance/offline_2026_11_05_00_00_00',
                           'outputs/RQ2/memory_acceptance/prepare_2026_11_05_00_00_00/C01/sessions/run',
                           'outputs/RQ2/memory_acceptance/failures/test_failed',
                           'outputs/RQ2/human_workspace/' + 'a'*32 + '_' + 'b'*8 + '_2026_11_05_00_00_00']
            refs = []
            for name in local_paths:
                directory = repo / name; directory.mkdir(parents=True)
                refs.append(freeze_sources(directory, repo, [source]))
            self.assertTrue(all(r['archive'].startswith('.cache/source_snapshots/') for r in refs))
            directory = repo / 'outputs/RQ2/memory_acceptance/behavior_2026_11_05_00_00_00'
            directory.mkdir(parents=True)
            real = freeze_sources(directory, repo, [source])
            self.assertTrue(real['archive'].startswith('archive/code/experiment_source_snapshots/'))
            self.assertNotEqual(real['archive'], refs[0]['archive'])
            self.assertEqual(real['files'], refs[0]['files'])
            self.assertTrue((repo / real['archive']).is_file())
