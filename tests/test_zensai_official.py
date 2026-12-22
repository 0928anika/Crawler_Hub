import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
import zensai_official as z


BASE = 'https://cdn.imweb.me/upload/shop/'
FRONT = BASE + 'front.gif'
BACK = BASE + 'back.gif'


def photo(fmt, name='front', size=(900, 1098), animated=False):
    buffer = io.BytesIO()
    image = Image.new('RGB', size, 'red' if name == 'front' else 'blue')
    params = dict(save_all=True, append_images=[Image.new('RGB', size, 'green')]) if animated else {}
    image.save(buffer, fmt, **params)
    return dict(status='accessible', data=buffer.getvalue(), width=size[0], height=size[1], format=fmt)


class ZensaiGalleryTests(unittest.TestCase):
    def setUp(self):
        self.ctx = Mock(product_code='ZAD1CT101')
        self.ctx.enabled.side_effect = lambda field: field in ('main_image', 'additional_images')

    def test_static_gifs_share_one_original_per_shot_and_keep_gallery_order(self):
        ld = {'@type': 'Product', 'sku': 'ZAD1CT101BE', 'name': '젠사이 포켓 맥코트 베이지 (ZAD1CT101BE)'}
        page = f"""
        <script type="application/ld+json">{json.dumps(ld)}</script>
        <div id="prod_image_list">
          <img xoriginal="//cdn-optimized.imweb.me/upload/shop/front.gif?f=gif&amp;w=1920">
          <img src="//cdn-optimized.imweb.me/upload/shop/front.gif?f=gif&amp;w=750">
          <img src="//cdn-optimized.imweb.me/upload/shop/back.gif?f=gif&amp;w=750">
        </div>
        <template id="prodDetailPC"><img src="{BASE}detail.jpg"></template>"""
        def public_image(url, **kw):
            if url in (FRONT, BACK):
                return photo('GIF', 'front' if url == FRONT else 'back')
            params = parse_qs(urlsplit(url).query)
            self.assertEqual(params['output'], ['jpg'])
            self.assertIn(params['url'][0], (FRONT, BACK))
            return photo('JPEG', 'front' if params['url'][0] == FRONT else 'back')
        link = z.SITE + '/out_za/?idx=426'
        with patch.object(z, 'search', return_value=[(link, '426')]), \
             patch.object(z, 'get_html', return_value=(page, link)), \
             patch.object(z, 'check_public_image', side_effect=public_image) as check:
            z.crawl(self.ctx)
        self.assertEqual(check.call_count, 4)
        row = self.ctx.emit_result.call_args.args[0]
        self.assertEqual(row['color_code'], 'BE')
        links = [row['main_image']] + row['additional_images'].split(',')
        self.assertEqual([parse_qs(urlsplit(url).query)['url'][0] for url in links], [FRONT] + [BACK] * 5)
        self.assertTrue(all(len(url) <= 200 for url in links))

    def test_invalid_sources_never_use_conversion(self):
        sources = [photo('GIF', animated=True), photo('GIF', size=(200, 244)),
                   photo('GIF', size=(600, 3000)), photo('GIF'), photo('GIF')]
        urls = [FRONT, BACK, BASE + 'tall.gif', BASE + 'banner.gif', 'https://other.example/upload/a.gif']
        with patch.object(z, 'check_public_image', side_effect=sources), patch.object(z, 'crop_url') as convert:
            self.assertEqual(z.screen_shots(self.ctx, urls, {}), [])
            convert.assert_not_called()

    def test_converted_response_must_be_a_real_full_size_jpeg(self):
        with patch.object(z, 'check_public_image', side_effect=[
                photo('GIF'), photo('JPEG', size=(700, 850)), photo('GIF')]):
            self.assertEqual(z.screen_shots(self.ctx, [FRONT], {}), [])

    def test_conversion_failure_can_use_verified_imweb_jpeg(self):
        with patch.object(z, 'check_public_image', side_effect=[
                photo('GIF'), dict(status='inaccessible', reasons=['404']), photo('JPEG')]):
            accepted = z.screen_shots(self.ctx, [FRONT], {})
        self.assertEqual(accepted, ['https://cdn-optimized.imweb.me/upload/shop/front.gif?w=1920&f=jpg'])

    def test_original_jpeg_is_not_converted(self):
        url = BASE + 'normal.jpg'
        with patch.object(z, 'check_public_image', return_value=photo('JPEG')), patch.object(z, 'crop_url') as convert:
            self.assertEqual(z.screen_shots(self.ctx, [url], {}), [url])
            convert.assert_not_called()

    def test_title_fallback_requires_exact_detail_sku_and_requested_color(self):
        def fetch(ctx, url, hosts):
            if '/search?' in url:
                return ('<a href="/out_za/?idx=436">맥코트 (ZAD1CT10BK)</a>'
                        if url.endswith('=ZAD1CT10') else ''), url
            ld = {'@type': 'Product', 'name': '맥코트 (ZAD1CT10BK)', 'sku': 'ZAD1CT102BK'}
            return f'<script type="application/ld+json">{json.dumps(ld)}</script>', url
        self.ctx.enabled.return_value = False
        self.ctx.enabled.side_effect = None
        with patch.object(z, 'get_html', side_effect=fetch):
            self.ctx.product_code = 'ZAD1CT102BK'
            z.crawl(self.ctx)
            self.assertEqual(self.ctx.emit_result.call_args.args[0]['color_code'], 'BK')
            for code in ['ZAD1CT102BE', 'ZAD1CT109']:
                self.ctx.product_code = code
                with self.assertRaisesRegex(z.CrawlError, '정확히 일치'):
                    z.crawl(self.ctx)
            self.ctx.emit_result.assert_called_once()


if __name__ == '__main__':
    unittest.main()
