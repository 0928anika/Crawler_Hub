"""허브 화면 [업데이트]·[재시작] 버튼(2026-12-17) 오프라인 검사."""
import http.client
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
sys.path.insert(0, str(ROOT / 'tools'))
import self_update  # noqa: E402
import server  # noqa: E402
import update_from_github as updater  # noqa: E402


class Summary(unittest.TestCase):
    def test_brands_apply_now_core_needs_restart(self):
        r = self_update.summarize(['brands/smarket_official.py', 'brands/smarket_official.json', 'tests/test_x.py'], 'Oberon')
        self.assertEqual((r['brands'], r['core_changed'], r['up_to_date']), (['smarket_official'], False, False))
        r = self_update.summarize(['app/server.py', 'brands/a.py'], 'Oberon')
        self.assertTrue(r['core_changed'])
        self.assertEqual(r['core_files'], ['app/server.py'])
        self.assertTrue(self_update.summarize([], 'Oberon')['up_to_date'])

    def test_default_branch(self):
        with patch.dict(os.environ, {'CRAWLER_HUB_UPDATE_BRANCH': ''}):
            self.assertEqual(self_update.default_branch(Path('C:/x/CrawlerHub')), 'Oberon')
            self.assertEqual(self_update.default_branch(Path('C:/x/CrawlerHub-develop')), 'develop')


class ZipUpdate(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / 'app').mkdir(); (self.root / 'tools').mkdir(); (self.root / 'brands').mkdir()
        (self.root / 'app/bootstrap.py').write_text('old')
        self.env = patch.dict(os.environ, {'CRAWLER_HUB_SOURCE_ROOT': str(self.root / 'app'), 'CRAWLER_HUB_UPDATE_BRANCH': 'Oberon'})
        self.env.start()
        self_update._STATE['restart_pending'] = False

    def tearDown(self):
        self.env.stop(); self.temp.cleanup()

    def test_current_updater_reports_changed_files(self):
        (self.root / 'tools/update_from_github.py').write_text(textwrap.dedent('''
            def update(target, branch, repo=None, fetch=None, changed_paths=None):
                assert branch == 'Oberon'
                changed_paths.extend(['brands/smarket_official.py', 'app/server.py'])
                return 2, 0
        '''))
        with patch.object(self_update, 'find_git', return_value=None):
            r = self_update.update(self.root)
        self.assertEqual((r['changed'], r['brands'], r['core_changed'], r['restart_pending']), (2, ['smarket_official'], True, True))
        # 다음에 눌렀을 때 바뀐 게 없어도 재시작은 계속 권함
        (self.root / 'tools/update_from_github.py').write_text('def update(target, branch, repo=None, fetch=None, changed_paths=None):\n    return 0, 0\n')
        r = self_update.update(self.root)
        self.assertTrue(r['up_to_date']); self.assertTrue(r['restart_pending'])

    def test_old_updater_without_file_list_assumes_restart(self):
        (self.root / 'tools/update_from_github.py').write_text('def update(target, branch, repo=None, fetch=None):\n    return 3, 0\n')
        r = self_update.update(self.root)
        self.assertTrue(r['core_changed'])

    def test_not_a_hub_folder(self):
        (self.root / 'app/bootstrap.py').unlink()
        with self.assertRaisesRegex(ValueError, '원본 폴더'):
            self_update.update(self.root)


class UpdaterFileList(unittest.TestCase):
    def test_changed_paths_filled(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); (root / 'app').mkdir(); (root / 'app/bootstrap.py').write_text('same')
            (root / 'brands').mkdir(); (root / 'brands/gone.py').write_text('x')
            def fetch(url, dest):
                with zipfile.ZipFile(dest, 'w') as z:
                    for name, data in {'app/bootstrap.py': 'same', 'brands/a.py': 'a', 'tools/removed_files.txt': 'brands/gone.py\n'}.items():
                        z.writestr('Hub-Oberon/' + name, data)
            files = []
            changed, moved = updater.update(root, 'Oberon', fetch=fetch, changed_paths=files)
            self.assertEqual((changed, moved), (2, 1))
            self.assertEqual(files, ['brands/a.py', 'tools/removed_files.txt', 'brands/gone.py'])


class GitUpdate(unittest.TestCase):
    def test_git_pull_lists_changed_files(self):
        git = self_update.find_git()
        if not git:
            self.skipTest('git 없음')
        with tempfile.TemporaryDirectory() as folder:
            origin, clone = Path(folder) / 'origin', Path(folder) / 'clone'
            run = lambda cwd, *a: subprocess.run([git, *a], cwd=cwd, check=True, capture_output=True)
            origin.mkdir(); run(origin, 'init', '-q', '-b', 'Oberon')
            run(origin, 'config', 'user.email', 't@t'); run(origin, 'config', 'user.name', 't')
            (origin / 'app').mkdir(); (origin / 'app/bootstrap.py').write_text('1'); (origin / 'brands').mkdir(); (origin / 'brands/a.py').write_text('1')
            run(origin, 'add', '.'); run(origin, 'commit', '-qm', 'one')
            run(folder, 'clone', '-q', str(origin), str(clone))
            (origin / 'brands/a.py').write_text('2'); run(origin, 'commit', '-qam', 'two')
            with patch.dict(os.environ, {'CRAWLER_HUB_SOURCE_ROOT': str(clone / 'app')}):
                r = self_update.update(Path(folder) / 'home')
            self.assertEqual((r['branch'], r['files'], r['core_changed']), ('Oberon', ['brands/a.py'], False))


class RestartEndpoint(unittest.TestCase):
    def setUp(self):
        self.http = server.ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True); self.thread.start()
        self.fake = Mock()
        self.patches = [patch.object(server, 'RESTART', {'requested': False, 'server': self.fake}), patch.object(server, 'JOBS', {})]
        for p in self.patches: p.start()

    def tearDown(self):
        for p in reversed(self.patches): p.stop()
        self.http.shutdown(); self.http.server_close(); self.thread.join(2)

    def call(self, path):
        c = http.client.HTTPConnection('127.0.0.1', self.http.server_port, timeout=5)
        try:
            c.request('POST', path, body=b'{}', headers={'Content-Type': 'application/json', 'X-Portal-Token': server.TOKEN})
            r = c.getresponse(); return r.status, json.loads(r.read())
        finally:
            c.close()

    def test_restart_needs_bootstrap_launcher(self):
        with patch.dict(os.environ, {'CRAWLER_HUB_BOOTSTRAP': ''}):
            status, body = self.call('/api/hub/restart')
        self.assertEqual(status, 400); self.assertIn('다시 실행', body['error'])
        self.assertFalse(server.RESTART['requested'])

    def test_restart_refused_while_job_runs(self):
        running = [dict(id='a' * 32, name='에스마켓 작업', brand_id='b', brand='B', state='running', resources={})]
        with patch.object(server, 'active_jobs', return_value=running), patch.dict(os.environ, {'CRAWLER_HUB_BOOTSTRAP': '1'}):
            status, body = self.call('/api/hub/restart')
        self.assertEqual(status, 400); self.assertIn('진행 중인 작업', body['error'])
        self.fake.shutdown.assert_not_called()

    def test_restart_shuts_server_down_with_flag(self):
        with patch.dict(os.environ, {'CRAWLER_HUB_BOOTSTRAP': '1'}):
            status, body = self.call('/api/hub/restart')
        self.assertEqual((status, body), (200, {'ok': True, 'restarting': True}))
        self.assertTrue(server.RESTART['requested'])
        for _ in range(30):
            if self.fake.shutdown.called: break
            threading.Event().wait(0.05)
        self.fake.shutdown.assert_called_once()

    def test_update_endpoint(self):
        with patch.object(self_update, 'update', return_value=dict(ok=True, up_to_date=True)) as up:
            status, body = self.call('/api/hub/update')
        self.assertEqual((status, body), (200, dict(ok=True, up_to_date=True)))
        up.assert_called_once()


class BootstrapLoop(unittest.TestCase):
    def test_bootstrap_relaunches_on_restart_code(self):
        source = (ROOT / 'app/bootstrap.py').read_text(encoding='utf-8')
        self.assertIn('RESTART_CODE = 75', source)
        self.assertEqual(server.self_update.RESTART_CODE, 75)
        self.assertIn("CRAWLER_HUB_BOOTSTRAP='1'", source)
        self.assertIn("'--no-browser'", source)


if __name__ == '__main__':
    unittest.main()
