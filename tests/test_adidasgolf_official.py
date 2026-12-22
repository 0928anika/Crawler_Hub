"""아디다스골프 공식 상품 API, 기존 Chrome, 화면 수집의 오프라인 회귀 검사."""
import json
import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

from openpyxl import load_workbook
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
import adidasgolf_official as golf
from crawler_sdk import CrawlContext
from execution_limits import resource_profile

store = golf.store
LINK = golf.SITE + '/코드케이오스-27-보아-스파이크리스-골프화/KI1387.html'
ASSET = 'https://assets.adidas.com/images/w_500,f_auto,q_auto/example/White_KI1387_01_standard.jpg'
DISPLAY = f'''
<div data-auto-id="pdp">
 <ol data-auto-id="breadcrumbs-desktop"><li><a>Home</a></li><li><a>Men</a></li><li><a>Shoes</a></li></ol>
 <section data-auto-id="image-grid">
   <img src="{ASSET}"><img src="data:image/gif;base64,A"><img src="{ASSET.replace('KI1387','KI1388')}">
 </section>
 <div data-auto-id="product-category">남성 • Golf</div>
 <h1 data-auto-id="product-title">코드케이오스 27 보아 스파이크리스 골프화</h1>
 <div class="product-description_product-price__ZlQUS">가격 240,000 원</div>
 <div data-auto-id="color-label">Cloud White / Silver Metallic / Halo Silver</div>
 <div data-auto-id="size-selector">
  <button role="radio"><span>245</span></button>
  <button role="radio" disabled><span>250</span></button>
  <button><span>AAA</span></button>
 </div>
</div><div><img src="https://outside.example/other.jpg">추천 상품 1,000 원</div>'''
FIELDS = ['size', 'category', 'price', 'regular_price', 'photos']


def product():
    return dict(id='KI1387', name='코드케이오스 27 보아 스파이크리스 골프화',
                meta_data={'canonical': LINK},
                attribute_list={'color': 'Cloud White / Silver Metallic / Halo Silver',
                                'sport_ids': ['Golf'], 'size_chart_id': 'test-chart'},
                pricing_information={'currentPrice': 240000, 'standard_price': 240000},
                product_certificates={'legalCountryofOrigin': '베트남'},
                view_list=[{'image_url': ASSET}, {'image_url': ASSET, 'type': 'videoasset'}],
                variation_list=[{'size': '245', 'gtin': '0123456789012'}, {'size': '250'}])


def context():
    ctx = Mock(product_code='KI1387')
    ctx.enabled.side_effect = FIELDS.__contains__
    return ctx


class Tests(unittest.TestCase):
    def test_definition_and_site(self):
        meta = json.loads(Path(golf.__file__).with_suffix('.json').read_bytes())
        for example in meta['guide']['examples']:
            self.assertRegex(example, meta['guide']['pattern'])
            golf.parse_input(example)
        self.assertEqual(golf.parse_input(' ki1387 '), ('KI1387', ''))
        self.assertEqual(golf.parse_input(LINK + '?src=mail')[0], 'KI1387')
        self.assertNotIn('?', golf.parse_input(LINK + '?src=mail')[1])
        for bad in ['KI1387X', 'https://adidas.co.kr.fake.com/p/KI1387.html', golf.SITE + '/golf']:
            with self.assertRaises(golf.CrawlError):
                golf.parse_input(bad)
        self.assertEqual(resource_profile(Path(golf.__file__)), resource_profile(Path(store.__file__)))
        self.assertFalse(meta['official_color_codes'])
        self.assertTrue(meta['photo_exclusion'])

    def test_display_only_rejects_recommendations_and_different_color(self):
        result = golf.from_display(DISPLAY, LINK, 'KI1387', FIELDS)
        self.assertEqual(result['pricing_information'], {'currentPrice': 240000})
        self.assertEqual(result['variation_list'], [{'size': '245'}, {'size': '250'}])
        self.assertEqual(store.gallery(result), [store.resized(ASSET)])
        self.assertEqual(result['attribute_list']['sport'], ['Golf'])
        self.assertIsNone(golf.from_display(DISPLAY, LINK, 'KI1388', FIELDS))
        other = '<link rel="canonical" href="/test/KI1388.html">' + DISPLAY
        self.assertIsNone(golf.from_display(other, LINK, 'KI1387', FIELDS))

    def test_discount_and_missing_size_do_not_invent_data(self):
        sale = DISPLAY.replace('가격 240,000 원', '세일 가격 126,400 원 158,000 원 정상가 -20% 할인')
        sale = sale.replace('size-selector', 'sold-out-sign-in-button')
        result = golf.from_display(sale, LINK, 'KI1387', ['regular_price'])
        self.assertEqual(result['pricing_information'], {'standard_price': 158000})
        self.assertEqual(result['view_list'], [])
        result = golf.from_display(sale, LINK, 'KI1387', ['price', 'size'])
        self.assertEqual(result['pricing_information'], {'currentPrice': 126400})
        self.assertEqual(result['variation_list'], [])

    def test_api_exact_match_and_golf_category(self):
        data = product()
        self.assertFalse(golf.usable(data, 'KI1388', True))
        data['attribute_list']['sport_ids'] = ['Football']
        with patch.object(store, 'get_json', return_value=data), patch.object(store, 'browser_request') as browser:
            with self.assertRaisesRegex(golf.CrawlError, '골프와 다릅니다'):
                golf.fetch_article(context(), 'KI1387', '')
            browser.assert_not_called()
        data['meta_data']['canonical'] = '/other/AB1234.html'
        self.assertFalse(golf.usable(data, 'KI1387', True))

    def test_403_or_404_or_empty_api_uses_chrome_and_preserves_input_link(self):
        for error in [store.CrawlError('HTTP 403'), store.CrawlError('HTTP 404'), None]:
            with patch.object(store, 'get_json', side_effect=error, return_value={}), \
                 patch.object(store, 'browser_request', return_value=product()) as browser:
                self.assertEqual(golf.fetch_article(context(), 'KI1387', LINK)['id'], 'KI1387')
                self.assertEqual(browser.call_args.args[1], '/golf')
                self.assertEqual(browser.call_args.args[2]['link'], LINK)

    def test_limit_is_not_a_missing_product(self):
        with patch.object(store, 'get_json', side_effect=store.CrawlError('HTTP 429')), \
             patch.object(store, 'browser_request') as browser:
            with self.assertRaisesRegex(golf.CrawlError, '요청 제한'):
                golf.fetch_article(context(), 'KI1387', LINK)
            browser.assert_not_called()

    def test_matching_tab_uses_rendered_page_when_api_rejected(self):
        page = Mock(url=LINK)
        page.content.return_value = DISPLAY
        session = Mock(pages=[page], _golf_page=None)
        with patch.object(store, 'browser_json', side_effect=store.CrawlError('HTTP 403')):
            result = golf.browser_golf(session, dict(article='KI1387', fields=FIELDS))
        self.assertTrue(result['_display_only'])
        page.goto.assert_not_called()
        session.new_page.assert_not_called()

    def test_search_never_opens_a_different_product_or_moves_user_tab(self):
        user = Mock(url=golf.SITE + '/golf')
        page = Mock()
        session = Mock(pages=[user], _golf_page=None)
        session.new_page.return_value = page
        page.locator.return_value.locator.return_value.all.return_value = []
        page.content.return_value = DISPLAY
        page.locator.return_value.evaluate_all.return_value = [
            'https://example.com/golf/KI1387.html', golf.SITE + '/golf/KI1388.html', LINK]
        def visit(url, **kwargs):
            page.url = url
            return Mock(status=200)
        page.goto.side_effect = visit
        with patch.object(store, 'browser_json', return_value={'id': 'OTHER'}):
            result = golf.browser_golf(session, dict(article='KI1387', fields=FIELDS))
        self.assertEqual(result['id'], 'KI1387')
        user.goto.assert_not_called()
        self.assertEqual([c.args[0] for c in page.goto.call_args_list],
                         [golf.SITE + '/search?q=KI1387', golf.official_link(LINK)])

    def test_sdk_barcode_xlsx_and_shared_photo_check(self):
        meta = json.loads(Path(golf.__file__).with_suffix('.json').read_bytes())
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'output.xlsx'
            ctx = CrawlContext('unused', output, 0, ['main_image', 'additional_images', 'barcode',
                               'price', 'regular_price', 'detail_page'], meta['output_headers'],
                               lambda: None, lambda *a, **k: None, input_item={'품번': 'KI1387'})
            image = BytesIO()
            Image.new('RGB', (1000, 1000), 'green').save(image, 'JPEG')
            result = dict(status='accessible', width=1000, height=1000, format='JPEG', data=image.getvalue())
            with patch.object(store, 'get_json', return_value=product()), \
                 patch.object(store, 'check_public_image', return_value=result) as check, \
                 patch.object(store, 'size_chart', side_effect=store.CrawlError('HTTP 403')):
                golf.crawl(ctx)
                ctx.finish()
            self.assertEqual(check.call_count, 1)
            book = load_workbook(output, read_only=True)
            header, first, second = list(book.active.values)
            book.close()
        row = dict(zip(header, first))
        self.assertEqual((row['사이즈'], row['바코드']), ('245', '0123456789012'))
        self.assertEqual(dict(zip(header, second))['사이즈'], '250')
        self.assertIsNone(dict(zip(header, second))['바코드'])
        self.assertIn('/w_1000/', row['대표이미지'])
        self.assertEqual(row['추가이미지'].split(','), [row['대표이미지']] * 5)
        self.assertIn('베트남', row['상세페이지 HTML'])
        self.assertEqual(row['상세페이지 HTML'].count('<img'), 1)

    def test_metadata_only_skips_images_and_chart(self):
        ctx = context()
        with patch.object(store, 'get_json', return_value=product()), \
             patch.object(store, 'check_public_image') as image, patch.object(store, 'size_chart') as chart:
            golf.crawl(ctx)
        image.assert_not_called()
        chart.assert_not_called()
        row = ctx.emit_result.call_args.args[0]
        self.assertEqual(row['size'], '245,250')
        self.assertNotIn('detail_page', row)


if __name__ == '__main__':
    unittest.main()
