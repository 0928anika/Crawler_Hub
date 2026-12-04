"""색상 매핑 화면에서 품번별 사진 직접 추가(URL·파일)."""
import base64
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
sys.path.insert(0, str(ROOT / 'tests'))
import test_hybrid_mapping as helper  # noqa: E402
import color_mapping as m  # noqa: E402
import crawler_rules  # noqa: E402

OK = dict(status='accessible', width=1000, height=1000, reasons=[])


def jpeg(size=(800, 800), color='red'):
    out = io.BytesIO()
    Image.new('RGB', size, color).save(out, 'JPEG')
    return out.getvalue()


class AddedPhotoTests(unittest.TestCase):
    def job(self, folder):
        urls = ['https://img/a.jpg', 'https://img/b.jpg']
        job = helper.HybridMappingTests().job(folder, [helper.item(n, 'STYLE', '60', url, True) for n, url in enumerate(urls)])
        job.brand['hybrid_mapping'] = False
        return job

    def add(self, job, view, **body):
        return m.edit_images(job, dict(group_id=view['groups'][0]['id'], action='add', expected_revision=view['revision'], **body))

    def test_url_photo_added_kept_saved_selection_and_exported(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as folder:
            job = self.job(folder)
            v = m.snapshot(job)
            g = v['groups'][0]
            red, gray = [c['id'] for c in g['colors']]
            v = m.save_color(job, dict(group_id=g['id'], color_id=gray, image_ids=[g['images'][1]['id']], expected_revision=v['revision']))
            with patch.object(crawler_rules, 'check_public_image', return_value=OK) as check:
                v = self.add(job, v, url='https://cdn.test/new.jpg')
            check.assert_called_once()
            g = v['groups'][0]
            self.assertEqual([i['url'] for i in g['images']][-1], 'https://cdn.test/new.jpg')
            self.assertTrue(g['images'][-1]['added'])
            self.assertEqual(g['confirmed'], [gray])                           # 기존 저장 선택 유지
            new = v['added_image']
            v = m.save_color(job, dict(group_id=g['id'], color_id=red, image_ids=[new, g['images'][0]['id']], expected_revision=v['revision']))
            v = m.finalize(job, dict(expected_revision=v['revision']))
            rows = {r['raw']['색상코드']: r['raw'] for r in m.final_items(job, v)}
            self.assertEqual(rows['60']['대표이미지'], 'https://cdn.test/new.jpg')
            self.assertEqual(rows['60']['추가이미지'].split(',')[0], 'https://img/a.jpg')
            self.assertEqual(rows['AC']['대표이미지'], 'https://img/b.jpg')

    def test_duplicate_bad_url_and_file_on_url_brand_are_rejected(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as folder:
            job = self.job(folder)
            v = m.snapshot(job)
            with patch.object(crawler_rules, 'check_public_image', return_value=OK):
                with self.assertRaisesRegex(ValueError, '이미 이 품번에 있는 사진'):
                    self.add(job, v, url='https://img/a.jpg')
            with patch.object(crawler_rules, 'check_public_image', return_value=dict(status='inaccessible', reasons=['공개 GET 거부: HTTP 404'])):
                with self.assertRaisesRegex(ValueError, 'HTTP 404'):
                    self.add(job, v, url='https://cdn.test/missing.jpg')
            with self.assertRaisesRegex(ValueError, '파일은 추가할 수 없습니다'):
                self.add(job, v, file=dict(name='a.jpg', data=base64.b64encode(jpeg()).decode()))
            with self.assertRaisesRegex(ValueError, 'http'):
                self.add(job, v, url='ftp://x/a.jpg')

    def test_delete_only_added_photo_and_clear_its_selection(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as folder:
            job = self.job(folder)
            v = m.snapshot(job)
            with patch.object(crawler_rules, 'check_public_image', return_value=OK):
                v = self.add(job, v, url='https://cdn.test/new.jpg')
            g = v['groups'][0]
            red = g['colors'][0]['id']
            v = m.save_color(job, dict(group_id=g['id'], color_id=red, image_ids=[v['added_image']], expected_revision=v['revision']))
            with self.assertRaisesRegex(ValueError, '직접 추가한 사진만'):
                m.edit_images(job, dict(group_id=g['id'], action='delete', image_id=g['images'][0]['id'], expected_revision=v['revision']))
            v = m.edit_images(job, dict(group_id=g['id'], action='delete', image_id=g['images'][-1]['id'], expected_revision=v['revision']))
            g = v['groups'][0]
            self.assertEqual(len(g['images']), 2)
            self.assertNotIn(red, g['confirmed'])                              # 그 사진뿐이던 색상은 다시 미저장

    def test_local_brand_file_and_url_become_saved_jpeg_candidates(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as folder:
            job = self.job(folder)
            job.brand['image_mode'] = 'local'
            job.id = 'job1'
            v = m.snapshot(job)
            v = self.add(job, v, file=dict(name='a.png', data=base64.b64encode(jpeg()).decode()))
            image = v['groups'][0]['images'][-1]
            self.assertTrue(image['asset_path'].startswith('images/manual/'))
            self.assertTrue((Path(folder) / image['asset_path']).is_file())
            self.assertIn('/api/jobs/job1/image?path=', image['url'])
            with patch.object(m, 'fetch_image', return_value=jpeg(color='blue')):
                v = self.add(job, v, url='https://cdn.test/b.jpg')
            self.assertEqual(len([i for i in v['groups'][0]['images'] if i.get('added')]), 2)
            with self.assertRaisesRegex(ValueError, '500px'):
                self.add(job, v, file=dict(name='s.jpg', data=base64.b64encode(jpeg((200, 200))).decode()))
            with self.assertRaisesRegex(ValueError, '이미지 파일이 아니거나'):
                self.add(job, v, file=dict(name='x.txt', data=base64.b64encode(b'hello').decode()))


if __name__ == '__main__':
    unittest.main()
