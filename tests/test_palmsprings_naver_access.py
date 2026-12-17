"""팜스프링스 네이버: [접속 확인 시간 초과] 대응(2026-12-17) — 상품 API 경로 변경, 감싸진 상품 상태, 스토어 ID 대소문자."""
import importlib.util
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
spec = importlib.util.spec_from_file_location('palmsprings_access_tests', ROOT / 'brands/palmsprings_naver_official.py')
c = importlib.util.module_from_spec(spec); spec.loader.exec_module(c)
NUMBER = '13881889941'


def page_html(state):
    return '<html><script>window.__PRELOADED_STATE__=' + json.dumps(state) + '</script></html>'


class AccessTests(unittest.TestCase):
    def test_wrapped_product_and_store_case(self):
        product = dict(id=NUMBER, name='팜스프링스 브라', channel=dict(channelUid=c.CHANNEL_UID))
        state = c.state_from(page_html(dict(channel=dict(brandUrl='PalmSprings_'), product={'A': product})))
        self.assertEqual(state['product']['id'], NUMBER)
        with self.assertRaises(ValueError):
            c.state_from(page_html(dict(channel=dict(brandUrl='other_store'), product=product)))

    def test_receive_filter_regex(self):
        import re
        source = (ROOT / 'brands/palmsprings_naver_official.py').read_text(encoding='utf-8')
        pattern = [p for p in re.findall(r"match=re\.fullmatch\(r'([^']+)',parsed\.path\)", source) if 'contents' in p][0]
        for path, ok in (('/n/v2/channels/X/products/1/contents/2', True), ('/i/v2/channels/X/products/1', True),
                         ('/n/v3/products/1', True), ('/palmsprings_/products/1', False)):
            self.assertEqual(bool(re.fullmatch(pattern, path)), ok, path)

    def test_timeout_message_reports_tab_and_response(self):
        page = Mock(); page.url = 'https://nid.naver.com/nidlogin.login'; page.is_closed.return_value = False
        ctx = Mock()
        with self.assertRaises(ValueError) as error:
            c.wait_access(ctx, page, NUMBER, 200, {}, timeout=0.01)
        self.assertIn('현재 탭: nid.naver.com/nidlogin.login', str(error.exception))
        self.assertIn('상품 응답 없음', str(error.exception))

    def test_captured_product_passes_access_check_even_if_url_differs(self):
        page = Mock(); page.url = 'https://brand.naver.com/palmsprings_/products/' + NUMBER + '?NaPm=x'; page.is_closed.return_value = False
        page.content.return_value = '<html></html>'
        captured = {'product': dict(id=NUMBER, name='팜스프링스 브라')}
        page.url = 'https://smartstore.naver.com/main/products/' + NUMBER
        self.assertEqual(c.wait_access(Mock(), page, NUMBER, 200, captured, timeout=1), {})


if __name__ == '__main__':
    unittest.main()


class TabTests(unittest.TestCase):
    def tab(self, url):
        page = Mock(); page.url = url; return page

    def browser(self, *urls, other=()):
        context = Mock(); context.pages = [self.tab(u) for u in urls]
        extra = Mock(); extra.pages = [self.tab(u) for u in other]
        context.browser.contexts = [context, extra]
        return context

    def test_store_tab_found_case_insensitive_mobile_and_other_context(self):
        for urls, other in ((['https://www.google.com/', 'https://brand.naver.com/PalmSprings_/products/1'], ()),
                            (['https://www.google.com/'], ['https://m.brand.naver.com/palmsprings_']),
                            (['https://brand.naver.com/palmsprings_?NaPm=ct'], ())):
            with self.subTest(urls=urls, other=other):
                browser = self.browser(*urls, other=other)
                page = c.existing_product_tab(browser, wait=0)
                self.assertTrue(c.is_store_tab(page.url))

    def test_missing_tab_lists_what_crawler_saw(self):
        browser = self.browser('https://www.palmsprings.co.kr/', 'https://smartstore.naver.com/other/products/1')
        with self.assertRaises(ValueError) as error:
            c.existing_product_tab(browser, wait=0, open_new=False)
        message = str(error.exception)
        self.assertIn('[상품 탭 필요]', message)
        self.assertIn('www.palmsprings.co.kr/', message)
        self.assertIn('smartstore.naver.com/other/products/1', message)

    def test_wrong_store_is_not_used(self):
        self.assertFalse(c.is_store_tab('https://brand.naver.com/palmsprings_other'))
        self.assertFalse(c.is_store_tab('https://brand.naver.com.evil.com/palmsprings_'))
        self.assertTrue(c.is_store_tab('https://brand.naver.com/palmsprings_'))
