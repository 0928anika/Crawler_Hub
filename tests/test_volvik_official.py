import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from bs4 import BeautifulSoup
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
import volvik_official as volvik


CODE = 'VLAPQA03_IV'
CDN = 'https://image.wivismall.com/speedy_image-wivismall/goods/S004/26FW/VLAPQA03/'
COVER = volvik.SITE + '/web/product/big/202612/cover.jpg'


def product(gallery='', body=''):
    return BeautifulSoup(f"""
        <span id="detail_ma_product_code">{CODE}</span>
        <div class="xans-product-image imgArea">
          <div class="xans-product-addimage prdImg">
            <img data-replace="/web/product/small/202612/thumb.jpg">
            {gallery}
          </div>
          <div class="bigImage" data-src="{COVER}"></div>
        </div>
        <div id="wivis_detail">{body}</div>
    """, 'html.parser')


def cut(n, code=CODE):
    return f'{CDN}{code}_{n:02}.jpg'


def valid(ctx, url, cache, gallery):
    return ('JPEG', 1500, 1500, False, url, '')


class VolvikTests(unittest.TestCase):
    def test_hashed_thumbnails_use_only_same_color_shots_in_order(self):
        body = ''.join(f'<img ec-data-src="{cut(n)}">' for n in [2, 1, 4, 3, 5, 6, 2])
        body += f"""
            <img src="{cut(7, 'VLAPQA03_BK')}">
            <img src="{cut(8, 'XVLAPQA03_IV')}">
            <img src="{CDN}BRAND_S004.jpg">
            <div class="prodSize"><img src="{cut(9)}"></div>
            <div class="procEssInfo"><img src="{cut(10)}"></div>
        """
        def check(ctx, url, cache, gallery):
            return None if url == cut(6) else valid(ctx, url, cache, gallery)
        with patch.object(volvik, 'image_info', side_effect=check) as probe:
            main, extras = volvik.gallery(Mock(), product(body=body), volvik.SITE, CODE, {})
        self.assertEqual(main, cut(1))
        self.assertEqual(extras.split(','), [cut(n) for n in [2, 3, 4, 5, 2]])
        self.assertEqual([call.args[1] for call in probe.call_args_list], [cut(n) for n in range(1, 7)])

    def test_invalid_first_original_uses_official_cover_before_other_shots(self):
        doc = product(gallery=f'<img src="{cut(2)}">', body=f'<img src="{cut(1)}">')
        def check(ctx, url, cache, gallery):
            if url == cut(1):
                return ('JPEG', 360, 360, False, url, '')
            return valid(ctx, url, cache, gallery)
        with patch.object(volvik, 'image_info', side_effect=check):
            main, extras = volvik.gallery(Mock(), doc, volvik.SITE, CODE, {})
        self.assertEqual(main, COVER)
        self.assertEqual(extras.split(','), [cut(2)] * 5)

    def test_wrong_color_is_rejected_before_image_requests(self):
        with patch.object(volvik, 'image_info') as probe, self.assertRaises(volvik.CrawlError):
            volvik.gallery(Mock(), product(), volvik.SITE, 'VLAPQA03_BK', {})
        probe.assert_not_called()

    def test_tiny_dark_clusters_on_fur_are_distinct_from_a_white_label(self):
        def sample(background):
            image = Image.new('RGB', (480, 480), 'white')
            draw = ImageDraw.Draw(image)
            draw.rectangle((100, 100, 380, 380), fill=background)
            for x in range(110, 370, 8):
                for y in range(110, 370, 8):
                    draw.rectangle((x, y, x+1, y+1), fill=(130, 130, 130))
            return image
        self.assertEqual(volvik.content_signal(sample((211, 195, 171))), '')
        self.assertIn('라벨', volvik.content_signal(sample('white')))


if __name__ == '__main__':
    unittest.main()
