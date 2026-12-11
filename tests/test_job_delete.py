"""작업 이력 삭제: 작업 폴더를 jobs-trash로 옮기고(복구 가능) 30일 지난 휴지통은 정리."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
import tasks  # noqa: E402


class JobDeleteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.patch = patch.object(tasks, 'HOME', self.home)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def job(self, jid='a' * 32):
        folder = self.home / 'jobs' / jid
        folder.mkdir(parents=True)
        (folder / 'progress.json').write_text(json.dumps(dict(id=jid, name='테스트', brand='브랜드', state='completed')), encoding='utf-8')
        (folder / 'result.xlsx').write_bytes(b'x')
        return folder

    def test_moves_job_to_trash_and_hides_from_history(self):
        folder = self.job()
        self.assertEqual([r['id'] for r in tasks.history()], ['a' * 32])
        target = tasks.trash_job(folder)
        self.assertFalse(folder.exists())
        self.assertTrue((target / 'result.xlsx').is_file())
        self.assertEqual(target.parent, self.home / 'jobs-trash')
        self.assertEqual(tasks.history(), [])

    def test_old_trash_is_pruned(self):
        old = self.home / 'jobs-trash' / ('b' * 32 + '-20200101000000')
        old.mkdir(parents=True)
        (old / 'progress.json').write_text('{}', encoding='utf-8')
        tasks.trash_job(self.job())
        self.assertFalse(old.exists())
        self.assertEqual(len(list((self.home / 'jobs-trash').iterdir())), 1)

    def test_refuses_folders_outside_jobs(self):
        other = self.home / 'elsewhere' / ('c' * 32)
        other.mkdir(parents=True)
        (other / 'progress.json').write_text('{}', encoding='utf-8')
        with self.assertRaises(ValueError):
            tasks.trash_job(other)
        self.assertTrue(other.exists())


if __name__ == '__main__':
    unittest.main()
