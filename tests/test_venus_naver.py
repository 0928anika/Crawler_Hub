"""비너스 네이버 브랜드스토어(venus_naver_official): 스마트스토어 통합 크롤러를 brand.naver.com/venus 전용으로 바꾼 버전."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
import venus_naver_official as v  # noqa: E402
import naver_smartstore_integrated as base  # noqa: E402


class VenusNaver(unittest.TestCase):
    def test_store_is_fixed_to_venus_brand_store(self):
        for value in ('', 'venus', 'https://brand.naver.com/venus', 'https://brand.naver.com/venus/products/12345678'):
            self.assertEqual(v.store_slug(value), 'venus')
        for value in ('palmsprings_', 'https://brand.naver.com/castelbajac', 'https://smartstore.naver.com/venus',
                      'https://brand.naver.com.evil.com/venus', 'https://user@brand.naver.com/venus'):
            with self.assertRaises(ValueError):
                v.store_slug(value)

    def test_brand_store_channel_url_or_brand_url(self):
        self.assertTrue(v.channel_matches({'url': 'venusofficial', 'brandUrl': 'venus'}))
        self.assertTrue(v.channel_matches({'url': 'venus'}))
        self.assertFalse(v.channel_matches({'url': 'other', 'brandUrl': 'other'}))

    def test_brand_host_everywhere(self):
        source = (ROOT / 'brands' / 'venus_naver_official.py').read_text(encoding='utf-8')
        self.assertNotIn("'smartstore.naver.com'", source)
        self.assertEqual((v.SITE, v.STORE), ('https://brand.naver.com', 'venus'))
        self.assertIn('venus_naver_official', str(v.broker_folder()))
        self.assertNotEqual(v.broker_version(), base.broker_version())  # 통합 크롤러 연결과 섞이지 않음

    def test_identifiers_and_model_match(self):
        self.assertEqual(v.input_identifier('VBR1823'), 'VBR1823')
        self.assertTrue(v.exact_model({'naverShoppingSearchInfo': {'modelName': 'VBR1823'}}, 'vbr1823'))
        self.assertTrue(v.exact_model({'name': '비너스 몰드브라 VBR1823 블랙'}, 'VBR1823'))
        self.assertFalse(v.exact_model({'name': '비너스 몰드브라 VBR18230'}, 'VBR1823'))

    def test_shared_helpers_behave_like_integrated(self):
        product = {'productInfoProvidedNoticeView': {'basic': {'제품소재': '나일론 80%', 'A/S 책임자와 전화번호': '080-000-0000', '색상': '블랙'}}}
        self.assertEqual(v.notice_table(Mock(), product), base.notice_table(Mock(), product))
        self.assertEqual(v.selected_price(Mock(), {'salePrice': 59000, 'benefitsView': {'discountedSalePrice': 35400}}, []), 35400)

    def test_crawl_accepts_brand_store_response_and_uses_model(self):
        ctx = Mock(product_code='VBR1823', item={})
        ctx.enabled.side_effect = lambda k: False
        product = {'id': '12345678901', 'name': '비너스 몰드브라 VBR1823', 'channel': {'url': 'venusshop', 'brandUrl': 'venus'},
                   'naverShoppingSearchInfo': {'modelName': 'VBR1823'}, 'productInfoProvidedNoticeView': {'basic': {'색상': '블랙'}}}
        with patch.object(v, 'broker_collect', return_value=[{'product': product, 'source': ''}]):
            v.crawl(ctx)
        row = ctx.emit_result.call_args.args[0]
        self.assertEqual((row['product_code'], row['상품번호'], row['스토어 주소']), ('VBR1823', '12345678901', 'https://brand.naver.com/venus'))
        self.assertEqual(row['product_url'], 'https://brand.naver.com/venus/products/12345678901')

    def test_other_store_response_is_rejected(self):
        ctx = Mock(product_code='12345678901', item={})
        with patch.object(v, 'broker_collect', return_value=[{'product': {'id': '12345678901', 'channel': {'url': 'other', 'brandUrl': 'other'}}}]):
            with self.assertRaisesRegex(ValueError, '스토어'):
                v.crawl(ctx)

    def test_detail_images_on_brand_server_and_proxy_are_kept(self):
        import base64
        original = 'https://www.venus-eshop.co.kr/detail/VBR1823_01.jpg'
        proxy = 'https://proxy-smartstore.naver.net/img/' + base64.urlsafe_b64encode(original.encode()).decode().rstrip('=') + '?token=abc'
        source = ('<div class="se-main-container"><img src="' + proxy + '"><img src="https://shop-phinf.pstatic.net/a.jpg">'
                  '<img src="data:image/png;base64,AAA"><img src="http://insecure.example.com/x.jpg"></div>')
        self.assertEqual(v.body_image_urls(source), [original, 'https://shop-phinf.pstatic.net/a.jpg'])
        with self.assertRaises(ValueError):  # 썸네일(갤러리)은 네이버 이미지 서버만
            v.public_image(Mock(), original, {}, False)

    def test_set_shot_on_white_is_not_collage(self):
        from PIL import Image, ImageDraw
        img = Image.new('RGB', (1000, 1000), 'white')
        d = ImageDraw.Draw(img)
        d.rectangle((250, 120, 750, 430), fill=(30, 30, 30))   # 브라
        d.rectangle((300, 560, 700, 880), fill=(30, 30, 30))   # 팬티 — 사이에 가로 흰 틈
        self.assertFalse(v.internal_gutter(img))
        panels = Image.new('RGB', (1000, 1000), (120, 110, 100))
        ImageDraw.Draw(panels).rectangle((0, 480, 999, 520), fill='white')  # 배경 있는 사진 두 장 사이 흰 띠
        self.assertTrue(v.internal_gutter(panels))

    def _browser(self, url=None):
        browser = Mock(); page = Mock(); page.url = url or 'https://brand.naver.com/venus'; browser.pages = [page]
        return browser, page

    def test_background_collection_pins_one_tab_for_search_and_all_products(self):
        browser, page = self._browser(); active = []
        session = browser.new_cdp_session.return_value
        session.send.side_effect = lambda method, params: active.append((method, params))
        product = {'id': '1', 'name': 'VBR1823', 'privateData': 'x'}
        def resolve(*args, **kwargs):
            self.assertIs(kwargs['page'], page)
            self.assertIn(('Emulation.setFocusEmulationEnabled', {'enabled': True}), active)
            return ['1', '2']
        def read(ctx, b, number, **kwargs):
            self.assertIs(kwargs['page'], page)
            self.assertNotIn(('Emulation.setFocusEmulationEnabled', {'enabled': False}), active)
            return dict(product, id=number), '<div>본문</div>', ''
        with patch.object(v, 'resolve_numbers', side_effect=resolve), patch.object(v, 'read_product_page', side_effect=read):
            items = v.collect_browser_items(Mock(), browser, '1')
        self.assertEqual([i['product']['id'] for i in items], ['1', '2'])
        self.assertTrue(all('privateData' not in i['product'] for i in items))
        self.assertIn(('Page.setWebLifecycleState', {'state': 'active'}), active)
        self.assertEqual(active[-1], ('Emulation.setFocusEmulationEnabled', {'enabled': False}))
        session.detach.assert_called_once(); page.bring_to_front.assert_not_called(); browser.new_page.assert_not_called()

    def test_errors_keep_reason_and_release_emulation(self):
        for method, message in [('resolve_numbers', '[검색 결과 0건] VBR1823'), ('read_product_page', '[상세 본문 미로딩]')]:
            browser, page = self._browser()
            with patch.object(v, 'resolve_numbers', return_value=['1']), patch.object(v, method, side_effect=ValueError(message)):
                with self.assertRaises(ValueError) as error: v.collect_browser_items(Mock(), browser, 'VBR1823')
            self.assertEqual(str(error.exception), message)
            session = browser.new_cdp_session.return_value
            self.assertEqual(session.send.call_args.args, ('Emulation.setFocusEmulationEnabled', {'enabled': False}))
            session.detach.assert_called_once()

    def test_setup_failure_is_reported_not_treated_as_no_product(self):
        browser, page = self._browser(); session = browser.new_cdp_session.return_value
        session.send.side_effect = [{}, RuntimeError('target unavailable'), RuntimeError('target closed')]
        session.detach.side_effect = RuntimeError('target closed')
        with patch.object(v, 'resolve_numbers') as resolve:
            with self.assertRaisesRegex(ValueError, '백그라운드 수집 설정 실패.*target unavailable'):
                v.collect_browser_items(Mock(), browser, 'VBR1823')
        resolve.assert_not_called(); session.detach.assert_called_once()

    def test_unrelated_tab_is_never_used(self):
        browser, page = self._browser('https://example.com/work')
        with self.assertRaisesRegex(ValueError, '상품 탭 필요'): v.collect_browser_items(Mock(), browser, '1')
        browser.new_cdp_session.assert_not_called(); page.goto.assert_not_called()

    def test_contents_html_under_unknown_key(self):
        self.assertIn('<img', v.content_html({'id': 1, 'data': {'html': '<div><img src="https://a/b.jpg"></div>'}}))
        self.assertEqual(v.content_html({'id': 1, 'title': 'x'}), '')

    def test_long_detail_image_with_shipping_footer_is_kept(self):
        from PIL import Image
        long_img = Image.new('RGB', (860, 4000), 'white'); short = Image.new('RGB', (860, 600), 'white')
        src = ('<div class="se-main-container"><img src="https://shop-phinf.pstatic.net/long.jpg">'
               '<img src="https://shop-phinf.pstatic.net/info.jpg"></div>')
        def fake(ctx, url, cache, detail=False):
            im = long_img if 'long' in url else short
            buf = __import__('io').BytesIO(); im.save(buf, 'JPEG'); cache[(url, True)] = {'status': 'accessible', 'data': buf.getvalue()}
            return cache[(url, True)]
        with patch.object(v, 'public_image', side_effect=fake), patch.object(v, 'ocr_many', side_effect=lambda ctx, ims: ['상품설명 배송안내' for _ in ims]), \
             patch.object(v, 'notice_table', return_value='<table></table>'):
            html_out = v.detail_markup(Mock(), src, {}, {})
        self.assertIn('long.jpg', html_out); self.assertNotIn('info.jpg', html_out)
        with patch.object(v, 'public_image', side_effect=fake), patch.object(v, 'ocr_many', side_effect=lambda ctx, ims: ['배송안내' for _ in ims]), \
             patch.object(v, 'notice_table', return_value=''):
            only = v.detail_markup(Mock(), '<div><img src="https://shop-phinf.pstatic.net/info.jpg"></div>', {}, {})
        self.assertIn('info.jpg', only)  # 전부 안내로 판정되면 원본 유지

    def test_detail_reads_on_request_finished(self):
        import inspect
        src = inspect.getsource(v.read_product_page)
        self.assertIn("page.on('requestfinished',receive)", src); self.assertIn('page.reload(', src)

    def test_metadata(self):
        meta = json.loads((ROOT / 'brands' / 'venus_naver_official.json').read_text(encoding='utf-8'))
        self.assertEqual((meta['id'], meta['script'], meta['store_input'], meta['mapping_mode']),
                         ('venus_naver_official', 'venus_naver_official.py', False, 'manual'))


if __name__ == '__main__':
    unittest.main()
