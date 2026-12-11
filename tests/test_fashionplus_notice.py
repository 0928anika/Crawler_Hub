import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bs4 import BeautifulSoup
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands'), str(ROOT / 'tests')]
import fashionplus_item as crawler
import test_fashionplus_item as legacy
from crawler_sdk import CrawlContext

FIX = ROOT / 'tests/fixtures/fashionplus_item'
NOTICE = (FIX / '447082532-notice.html').read_text('utf-8')
BODY = '<div class="m_prodetail-desc"><div class="mm_pinchzoom-wrapper"><p>원래 상품 설명</p><img src="https://images.example/product.jpg"></div></div>'


def doc(text):
    return BeautifulSoup(text, 'html.parser')


class FashionplusNoticeTests(unittest.TestCase):
    def test_actual_public_notice_keeps_all_eleven_fields(self):
        rows = dict(crawler.notice_rows(doc(NOTICE)))
        self.assertEqual(len(rows), 11)
        self.assertEqual(rows['소재'], '아크릴40%,폴리에스터35%,레이온20%,폴리우레탄5%')
        self.assertEqual(rows['제조국'], '대한민국')
        self.assertEqual(rows['KC 인증 필 유무'], 'N')
        self.assertIn('070-7430-8503', rows['A/S책임자와 전화번호'])

    def test_only_disclosure_section_is_used(self):
        other = '<section><h5>판매자 정보</h5><table><tr><th>업체명</th><td>판매자</td></tr></table></section>'
        nested = '<section><h5>배송 안내</h5><table><tr><th>배송비</th><td>3000원</td></tr></table></section>'
        source = other + NOTICE.replace('</section>', nested + '</section>')
        rows = dict(crawler.notice_rows(doc(source)))
        self.assertEqual(len(rows), 11)
        self.assertNotIn('업체명', rows)
        self.assertNotIn('배송비', rows)

    def test_values_are_plain_escaped_text_with_line_breaks(self):
        source = '<section><h4>상품 정보 제공 고시</h4><table><tr><th>소재 &amp; 관리</th><td><b>면 100%</b><br>세탁 &lt;주의&gt; &amp; 관리<script>bad()</script><img src="x" onerror="bad()"></td></tr></table></section>'
        body = crawler.append_product_notice('<p>상품</p>', doc(source))
        self.assertIn('소재 &amp; 관리', body)
        self.assertIn('세탁 &lt;주의&gt; &amp; 관리', body)
        self.assertIn('<br>', body)
        self.assertNotIn('bad()', body)
        self.assertNotIn('<img', body)

    def test_body_is_preserved_and_identical_notice_is_not_repeated(self):
        original = '<p>원본 설명</p><img src="https://images.example/body.jpg">'
        added = crawler.append_product_notice(original, doc(NOTICE))
        self.assertTrue(added.startswith(original))
        self.assertEqual(added.count('<table'), 1)
        self.assertEqual(crawler.append_product_notice(added, doc(NOTICE)), added)
        existing = original + NOTICE
        self.assertEqual(crawler.append_product_notice(existing, doc(NOTICE)), existing)

    def test_absent_or_image_only_notice_does_not_create_empty_table(self):
        original = '<p>상품 설명만 있음</p>'
        for source in ('<p>고시 없음</p>', '<section><h5>상품정보제공고시</h5><table><tr><th>소재</th><td><img src="x"></td></tr></table></section>'):
            self.assertEqual(crawler.append_product_notice(original, doc(source)), original)

    def test_real_sdk_excel_contains_body_then_notice_for_all_colors(self):
        product = doc('<div class="m__product-info"><p class="text_product">테스트 상품</p></div><table><tr><th>상품번호</th><td>SELLER_MODEL</td></tr></table>' + NOTICE)
        meta = json.loads((ROOT / 'brands/fashionplus_item.json').read_text('utf-8'))
        colors = [dict(color_name='블랙', color_code=''), dict(color_name='베이지', color_code='')]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'result.xlsx'
            ctx = CrawlContext(path, path, 0, ['detail_page'], meta['output_headers'], lambda: None,
                               lambda *a, **k: None, {'품번': '447082532'}, mapping_mode='manual')
            with patch.object(crawler, 'soup_get', side_effect=[product, doc(BODY)]) as request, \
                 patch.object(crawler, 'read_options', return_value=(colors, [], [])), \
                 patch.object(crawler, 'image_info', return_value={'width': 900, 'height': 2000}):
                crawler.crawl(ctx)
                ctx.finish()
            self.assertEqual(request.call_count, 2)
            book = load_workbook(path, read_only=True, data_only=True)
            rows = list(book['결과'].values)
            book.close()
            self.assertEqual(len(rows), 3)
            for values in rows[1:]:
                record = dict(zip(rows[0], values))
                body = record['상세페이지 HTML']
                self.assertLess(body.index('product.jpg'), body.index('상품정보제공고시'))
                self.assertEqual(len(doc(body).select('table tr')), 11)
                self.assertIn('소재:', record['상품정보 원문'])

    def test_manual_photo_mapping_receives_the_same_notice_in_shared_detail(self):
        ctx = legacy.C(['main_image', 'detail_page'])
        record = dict(product_code='SELLER_MODEL', product_name='상품', product_url='https://www.fashionplus.co.kr/goods/detail/447082532', **{'브랜드': '브랜드'})
        colors = [dict(color_name='블랙', color_code=''), dict(color_name='화이트', color_code='')]
        with patch.object(crawler, 'resolve_product', return_value=(doc(NOTICE), record['product_url'], record, None)), \
             patch.object(crawler, 'read_options', return_value=(colors, [], [])), \
             patch.object(crawler, 'detail', return_value='<p>본문</p>'), \
             patch.object(crawler, 'gallery', return_value=['https://images.example/main.jpg']), \
             patch.object(crawler, 'detail_candidates', return_value=[]):
            crawler.crawl(ctx)
        self.assertEqual(len(ctx.unmapped), 1)
        self.assertEqual(len(doc(ctx.unmapped[0][1]['shared_detail_html']).select('table tr')), 11)

    def test_child_item_uses_the_resolved_parent_notice(self):
        ctx = legacy.C(['detail_page'])
        ctx.product_code = '446631639'
        child = doc((FIX / '446631639-child.html').read_text('utf-8'))
        parent = doc((FIX / '446631636-parent.html').read_text('utf-8') + NOTICE)
        with patch.object(crawler, 'soup_get', side_effect=[child, parent, doc(BODY)]), \
             patch.object(crawler, 'read_options', return_value=([dict(color_name='베이지', color_code='')], [], [])), \
             patch.object(crawler, 'image_info', return_value={'width': 900, 'height': 2000}):
            crawler.crawl(ctx)
        self.assertEqual(ctx.rows[0]['상위품목ID'], '446631636')
        self.assertEqual(len(doc(ctx.rows[0]['detail_page']).select('table tr')), 11)

    def test_unselected_detail_skips_notice_html_generation(self):
        ctx = legacy.C()
        record = dict(product_code='SELLER_MODEL', product_name='상품', product_url='https://www.fashionplus.co.kr/goods/detail/447082532', **{'브랜드': '브랜드'})
        with patch.object(crawler, 'resolve_product', return_value=(doc(NOTICE), record['product_url'], record, None)), \
             patch.object(crawler, 'read_options', return_value=([dict(color_name='블랙', color_code='')], [], [])), \
             patch.object(crawler, 'append_product_notice') as notice:
            crawler.crawl(ctx)
        notice.assert_not_called()


if __name__ == '__main__':
    unittest.main()
