import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
import naver_smartstore_integrated as v  # noqa: E402


class SmartstoreIntegratedRecheck(unittest.TestCase):
    def setUp(self):
        v.STORE = 'ncsongpa269'

    def _browser(self, url=None):
        browser = Mock(); page = Mock(); page.url = url or 'https://smartstore.naver.com/ncsongpa269'; browser.pages = [page]
        return browser, page

    def test_background_collection_pins_one_tab_for_search_and_all_products(self):
        browser, page = self._browser(); active = []
        session = browser.new_cdp_session.return_value
        session.send.side_effect = lambda method, params: active.append((method, params))
        product = {'id': '1', 'name': 'ABC123', 'privateData': 'x'}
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
        for method, message in [('resolve_numbers', '[검색 결과 0건] ABC123'), ('read_product_page', '[상세 본문 미로딩]')]:
            browser, page = self._browser()
            with patch.object(v, 'resolve_numbers', return_value=['1']), patch.object(v, method, side_effect=ValueError(message)):
                with self.assertRaises(ValueError) as error: v.collect_browser_items(Mock(), browser, 'ABC123')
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
                v.collect_browser_items(Mock(), browser, 'ABC123')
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

    def test_state_with_wrapped_product(self):
        import json as _j
        state = {'channel': {'url': 'ncsongpa269'}, 'simpleProductForDetailPage': {'A': {'id': 13930192509, 'name': 'x'}}}
        html = '<script>window.__PRELOADED_STATE__=' + _j.dumps(state) + '</script>'
        self.assertEqual(v.state_from(html)['simpleProductForDetailPage']['id'], 13930192509)

    def _receive(self, url, body):
        import json as _j
        captured = {}; page = Mock(); handlers = {}
        page.on.side_effect = lambda ev, fn: handlers.__setitem__(ev, fn)
        page.url = 'https://smartstore.naver.com/ncsongpa269/products/13930192509'
        page.content.return_value = ''
        ctx = Mock(); ctx.enabled.return_value = False
        resp = Mock(url=url, status=200); resp.body.return_value = _j.dumps(body).encode()
        req = Mock(); req.response.return_value = resp
        def stop(*a, **k):
            handlers['requestfinished'](req); raise RuntimeError('stop')
        with patch.object(v, 'wait_access', side_effect=lambda *a, **k: captured.update(page_captured=a[4]) or stop()):
            with self.assertRaises(RuntimeError): v.read_product_page(ctx, Mock(), '13930192509', page=page)
        return captured['page_captured']

    def test_product_api_path_change_is_still_captured(self):
        for url in ('https://smartstore.naver.com/i/v2/channels/UID/products/13930192509?withWindow=false',
                    'https://smartstore.naver.com/n/v2/channels/UID/products/13930192509',
                    'https://smartstore.naver.com/i/v1/products/13930192509'):
            got = self._receive(url, {'id': 13930192509, 'name': '상품', 'channel': {'channelUid': 'UID'}})
            self.assertEqual(got['product']['name'], '상품', url)
        self.assertNotIn('product', self._receive('https://smartstore.naver.com/i/v2/channels/UID/products/13930192509', {'id': 1, 'name': 'x', 'channel': {'channelUid': 'UID'}}))

    def test_wait_access_passes_on_brand_redirect_or_product_response(self):
        page = Mock(); page.is_closed.return_value = False
        page.url = 'https://brand.naver.com/somebrand/products/13930192509'
        page.content.return_value = '<script>window.__PRELOADED_STATE__={"product":{"A":{"id":13930192509,"name":"x"}}}</script>'
        self.assertEqual(v.wait_access(Mock(), page, '13930192509', 200, {})['product']['name'], 'x')
        page.url = 'https://smartstore.naver.com/'; page.content.return_value = ''
        self.assertEqual(v.wait_access(Mock(), page, '13930192509', 200, {'product': {'id': 13930192509, 'name': 'y'}}), {})

    def test_timeout_message_says_where_it_stopped(self):
        page = Mock(); page.is_closed.return_value = False; page.url = 'https://smartstore.naver.com/ncsongpa269/error'
        page.content.return_value = ''
        with self.assertRaisesRegex(ValueError, '현재 탭: smartstore.naver.com/ncsongpa269/error / 상품 응답 없음'):
            v.wait_access(Mock(), page, '13930192509', 200, {}, timeout=0.3)
