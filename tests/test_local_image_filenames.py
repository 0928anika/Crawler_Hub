"""이미지 저장형: 대표이미지와 추가이미지 파일명이 겹치지 않게(쿠팡 이미지 등록 시 같은 파일명 = 중복 오류)."""
import hashlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
import local_images  # noqa: E402
from PIL import Image  # noqa: E402

BOTH = ['main_image', 'additional_images']


def view(*colors, paths=None):
    paths = paths or {}
    images = [dict(id=f'{c}{n}', assigned_colors=[c], asset_path=paths.get(f'{c}{n}', f'images/original/{c}{n}.jpg'))
              for c, count in colors for n in range(count)]
    return dict(groups=[dict(id='g', code='STYLE', orders={},
                             colors=[dict(id=c, color_code=c.upper(), color_name='') for c, _ in colors], images=images)])


class LocalImageFilenames(unittest.TestCase):
    def names(self, count, selected=BOTH):
        entries = local_images.plan(view(('a', count)), selected, 9)[('g', 'a')]
        return entries, [e['filename'] for e in local_images.additional_entries(entries, selected, 9)]

    def test_single_photo_main_and_additional_differ(self):
        entries, extras = self.names(1)
        self.assertEqual(entries[0]['filename'], 'STYLE_A.jpg')
        self.assertEqual(extras[0], 'STYLE_A_01.jpg')
        self.assertEqual(len(extras), 5)
        self.assertNotIn('STYLE_A.jpg', extras)
        self.assertEqual(len(set(extras)), 5)  # 5칸 모두 다른 파일명

    def test_two_photos_padding_gets_new_names(self):
        entries, extras = self.names(2)
        self.assertEqual(extras[0], 'STYLE_A_02.jpg')  # 원래 두 번째 사진 이름 그대로
        self.assertEqual(len(extras), 5)
        self.assertEqual(len(set(extras + [entries[0]['filename']])), 6)

    def test_many_photos_keep_original_names(self):
        entries, extras = self.names(7)
        self.assertEqual(extras, [e['filename'] for e in entries[1:]])

    def test_additional_only_selection(self):
        entries, extras = self.names(1, ['additional_images'])
        self.assertEqual(extras[0], 'STYLE_A.jpg')
        self.assertEqual(len(set(extras)), 5)

    def test_export_writes_distinct_files(self):
        with tempfile.TemporaryDirectory() as folder:
            job = SimpleNamespace(dir=Path(folder), selected=BOTH, brand={'image_mode': 'local'})
            (job.dir / 'images' / 'original').mkdir(parents=True)
            paths = {}
            for n, name in enumerate(('a0', 'b0', 'b1')):
                buf = io.BytesIO()
                Image.new('RGB', (800, 800), (n * 60, 100, 200)).save(buf, 'JPEG')
                digest = hashlib.sha256(buf.getvalue()).hexdigest()  # 저장 원본은 내용 해시 파일명
                (job.dir / 'images' / 'original' / (digest + '.jpg')).write_bytes(buf.getvalue())
                paths[name] = 'images/original/' + digest + '.jpg'
            result = local_images.prepare_export(job, view(('a', 1), ('b', 2), paths=paths), 1)
            out = job.dir / result['folder']
            main = sorted(p.name for p in (out / '대표이미지').iterdir())
            extra = sorted(p.name for p in (out / '추가이미지').iterdir())
            self.assertEqual(main, ['STYLE_A.jpg', 'STYLE_B.jpg'])
            self.assertFalse(set(main) & set(extra), extra)
            self.assertEqual(len(extra), 10)
            self.assertEqual((out / '추가이미지' / 'STYLE_A_01.jpg').read_bytes(), (out / '대표이미지' / 'STYLE_A.jpg').read_bytes())


if __name__ == '__main__':
    unittest.main()
