import io
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
from PIL import Image, ImageDraw  # noqa: E402
import naver_smartstore_integrated as base  # noqa: E402
import naver_smartstore_integrated_all as v  # noqa: E402


def jpeg(w, h, gutter=False):
    im = Image.new('RGB', (w, h), (120, 110, 100))
    if gutter:
        ImageDraw.Draw(im).rectangle((0, h // 2 - 20, w - 1, h // 2 + 20), fill='white')
    buf = io.BytesIO(); im.save(buf, 'JPEG'); return buf.getvalue()


class AllDetailPhotos(unittest.TestCase):
    def ctx(self):
        c = Mock(); c.enabled.return_value = True; return c

    def test_detail_images_kept_without_ocr_or_collage_filters(self):
        files = {'https://shop-phinf.pstatic.net/size_chart.jpg': jpeg(860, 860),
                 'https://shop-phinf.pstatic.net/two_cuts.jpg': jpeg(860, 1200, gutter=True),
                 'https://shop-phinf.pstatic.net/long.jpg': jpeg(860, 4000),
                 'https://shop-phinf.pstatic.net/small.jpg': jpeg(300, 300),
                 'https://shop-phinf.pstatic.net/dup.jpg': jpeg(860, 860)}
        source = '<div class="se-main-container">' + ''.join('<img src="%s">' % u for u in files) + '</div>'
        cache = {(u, True): {'status': 'accessible', 'data': d, 'reasons': []} for u, d in files.items()}
        with patch.object(v, 'ocr_many', side_effect=AssertionError('OCR must not run')):
            kept = [u for u, _ in v.body_gallery(self.ctx(), source, cache)]
        self.assertEqual(kept, ['https://shop-phinf.pstatic.net/size_chart.jpg', 'https://shop-phinf.pstatic.net/two_cuts.jpg'])
        self.assertTrue(v.internal_gutter(Image.open(io.BytesIO(files['https://shop-phinf.pstatic.net/two_cuts.jpg']))))

    def test_thumbnail_keyword_and_collage_filters_off(self):
        url = 'https://shop-phinf.pstatic.net/20261215/size_guide.jpg'
        cache = {(url, False): {'status': 'accessible', 'data': jpeg(1000, 1000, gutter=True), 'reasons': []}}
        product = {'productImages': [{'url': url, 'imageType': 'REPRESENTATIVE'}]}
        self.assertEqual(v.gallery(self.ctx(), product, cache), [url])
        self.assertEqual(base.gallery(self.ctx(), product, cache, require=False), [])

    def test_separate_broker_and_registration(self):
        self.assertIn('naver_smartstore_integrated_all', str(v.broker_folder()))
        self.assertNotEqual(v.broker_version(), base.broker_version())
        import json
        meta = json.loads((ROOT / 'brands/naver_smartstore_integrated_all.json').read_text('utf-8'))
        self.assertEqual((meta['id'], meta['script'], meta['mapping_mode']), ('naver_smartstore_integrated_all', 'naver_smartstore_integrated_all.py', 'manual'))


if __name__ == '__main__':
    unittest.main()
