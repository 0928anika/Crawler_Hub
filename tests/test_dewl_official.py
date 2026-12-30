"""듀엘(대현인사이드) — 2026-12-30 실사이트에서 확인한 페이지 구조를 축약해 재현.

실제 HTML 원본 fixture는 없음: 조사 중 사이트가 과다 접속으로 IP를 차단해 추가 저장을 중단했다.
"""
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from openpyxl import load_workbook
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
import dewl_official as c
from crawler_sdk import CrawlContext

META = json.loads((ROOT / 'brands/dewl_official.json').read_text('utf-8'))
CDN = 'https://daehyuninside.wisacdn.com/_data/attach/202611/09/'
FIELDS = ['main_image', 'additional_images', 'size', 'price', 'regular_price', 'category', 'detail_page']


def pno(n):
    return ('%032X' % n)


def product(code, short, options, chips, photos, name='모헤어 블렌드 하이넥 체크 코트', brand='DEWL', price='719,200원', consumer='899,000원', outlet=''):
    chip = ''.join('<li><a href="/shop/detail.php?pno=%s"><span>%s</span></a></li>' % (p, t) for p, t in chips)
    return ('<div class="info_title"><p class="detail_brand">%s</p>%s<p class="name">%s_%s</p><p class="prc">%s_%s</p><ul class="ref_color">%s</ul></div>'
            '<div class="info_price"><div class="prc consumer">%s</div><div class="prc_basic"><span class="dis_price">%s</span></div></div>'
            '<form name="prdFrm"><input name="category1" value="%s"><input name="category2" value="의류"><input name="category3" value="아우터"><input name="category4" value="코트">'
            '<select name="option1"><option value="">::컬러::</option>%s</select></form>'
            '<a class="optChipSet2">55</a><a class="optChipSet2">66 (품절)</a>'
            '<div id="product_add_image2_list">%s</div>'
            '<div class="toggle_detail"><div class="section"><p class="title">상품 상세 설명</p><div class="cnt">설명</div></div>'
            '<div class="section"><p class="title">실측사이즈</p><div class="size_img"><img src="https://daehyuninside.wisacdn.com/_data/product/sizeimg/coat.png"></div>'
            '<table class="tbl_col"><thead><th>사이즈</th><th>총장</th></thead><tbody><tr><td>55</td><td>98</td></tr></tbody></table><p class="size_info">단위 : cm</p></div>'
            '<div class="section"><p class="title">상품정보고시</p><div class="prd_info"><h3>소재</h3><p>모 80%%</p><h3>제조국</h3><p>대한민국</p></div></div>'
            '<div class="section"><p class="title">배송 및 반품</p></div></div>') % (
                brand, '<p class="outlet_brand">%s</p>' % outlet if outlet else '', name, code, code, short, chip, consumer, price, brand,
                ''.join('<option value="x">%s</option>' % o for o in options),
                ''.join('<img src="%s%s.jpg#addimg">' % (CDN, x) for x in photos))


GREEN, BLACK, OTHER = pno(1), pno(2), pno(3)
CHIPS = [(GREEN, 'Green'), (BLACK, '')]
SEARCH = ''.join('<div class="prdimg"><a href="/shop/detail.php?pno=%s&rURL=x&ctype=1">p</a></div><p class="name"><a href="/shop/detail.php?pno=%s">n</a></p>' % (p, p) for p in (GREEN, BLACK))
PAGES = {GREEN: product('D264MSG038', 'GN', ['Green(GN1)'], CHIPS, ['g1', 'g2', 'g3']),
         BLACK: product('D264MSG038', 'BK', ['Black(BK1)'], [(BLACK, 'Black'), (GREEN, '')], ['b1', 'b2'])}


class Site:
    def __init__(self, pages=PAGES, search=SEARCH, deny_after=None):
        self.pages, self.search, self.deny_after, self.calls, self.images = pages, search, deny_after, [], []

    def fetch(self, ctx, url, limit=0):
        parts = urlsplit(url)
        if parts.hostname == 'daehyuninside.wisacdn.com':
            self.images.append(url)
            out = io.BytesIO()
            Image.new('RGB', (900, 1200), tuple(hashlib.md5(url.encode()).digest()[:3])).save(out, 'JPEG')
            return out.getvalue(), url, 'image/jpeg'
        self.calls.append(url)
        if self.deny_after is not None and len(self.calls) > self.deny_after:
            return '정상적인 페이지 접근이 아닙니다.'.encode(), 'https://deny.wisa.co.kr/', 'text/html'
        if parts.path.endswith('search_result.php'):
            return (self.search if '/dewl/' in parts.path else '').encode(), url, 'text/html'
        key = parse_qs(parts.query)['pno'][0]
        return self.pages[key].encode(), c.SITE + '/dewl/shop/detail.php?pno=' + key, 'text/html'


def run(code, site=None, fields=FIELDS):
    site, logs = site or Site(), []
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'r.xlsx'
        ctx = CrawlContext(path, path, 0, fields, META['output_headers'], lambda: None,
                           lambda kind, **d: logs.append(str(d.get('message') or d.get('text') or '')), {'품번': code})
        error = None
        with patch.object(c, 'fetch', site.fetch), patch.object(c.time, 'sleep'):
            try:
                c.crawl(ctx)
                ctx.finish()
            except Exception as exc:
                error = exc
        rows = []
        if path.exists():
            book = load_workbook(path, read_only=True)
            values = list(book['결과'].values)
            book.close()
            rows = [dict(zip(values[0], v)) for v in values[1:]]
    return rows, error, site, logs, ctx


class DewlTests(unittest.TestCase):
    def test_base_code_collects_every_colour_with_its_own_photos(self):
        rows, error, site, _, _ = run('D264MSG038')
        self.assertIsNone(error)
        by = {r['색상코드']: r for r in rows}
        self.assertEqual(set(by), {'GN1', 'BK1'})
        g = by['GN1']
        self.assertEqual((g['품번'], g['상품명'], g['색상명'], g['사이즈'], g['판매가'], g['정상가'], g['카테고리']),
                         ('D264MSG038', '모헤어 블렌드 하이넥 체크 코트', 'Green', '55,66', 719200, 899000, '의류 > 아우터 > 코트'))
        self.assertEqual(g['대표이미지'], CDN + 'g1.jpg')
        self.assertEqual(g['추가이미지'].split(','), [CDN + x + '.jpg' for x in ('g2', 'g3', 'g2', 'g3', 'g2')])
        self.assertNotIn('/b', by['GN1']['추가이미지'].replace(CDN, '/'))
        self.assertNotIn('#addimg', g['상세페이지 HTML'])
        self.assertIn('g1.jpg', g['상세페이지 HTML'])
        self.assertIn('sizeimg/coat.png', g['상세페이지 HTML'])
        plain = c.BeautifulSoup(g['상세페이지 HTML'], 'html.parser').get_text('|', strip=True)
        self.assertIn('실측사이즈|사이즈|총장|55|98|단위 : cm|상품정보고시|소재|모 80%|제조국|대한민국', plain)
        self.assertNotIn('배송', g['상세페이지 HTML'])
        self.assertEqual(len(site.calls), 3)  # 검색 1 + 색상 2, 같은 상품 재요청 없음

    def test_colour_input_full_and_short_code(self):
        for code in ('D264MSG038_GN1', 'd264msg038-gn'):
            rows, error, _, _, _ = run(code, fields=['price'])
            self.assertIsNone(error)
            self.assertEqual([r['색상코드'] for r in rows], ['GN1'])

    def test_sold_out_label_and_two_codes_of_the_same_colour(self):
        pages = {GREEN: product('D264MSG038', 'BR', ['Brown(BR1) (품절)', 'Brown(BR5)'], [(GREEN, 'Brown')], ['g1'])}
        site = Site(pages, SEARCH.split('</p>')[0])
        rows, error, _, _, _ = run('D264MSG038', site, ['size'])
        self.assertIsNone(error)
        self.assertEqual([(r['색상명'], r['색상코드']) for r in rows], [('Brown', 'BR5')])

    def test_two_colours_on_the_page_use_the_displayed_one_and_report_the_missing_one(self):
        pages = {GREEN: product('D264MSG038', 'BK', ['Black(BK1)', 'Navy(NV1)'], [(GREEN, 'Black')], ['g1'])}
        rows, error, _, logs, _ = run('D264MSG038', Site(pages, SEARCH.split('</p>')[0]), ['size'])
        self.assertIsNone(error)
        self.assertEqual([r['색상코드'] for r in rows], ['BK1'])
        self.assertTrue(any('Navy(NV1)' in m for m in logs), logs)

    def test_block_page_stops_at_once_with_a_clear_reason(self):
        rows, error, site, _, _ = run('D264MSG038', Site(deny_after=1))
        self.assertIsInstance(error, c.Blocked)
        self.assertIn('차단', str(error))
        self.assertEqual((rows, len(site.calls)), ([], 2))  # 다음 색상·재시도 요청 없음

    def test_every_page_request_waits_first(self):
        waits = []
        with patch.object(c, 'fetch', Site().fetch), patch.object(c.time, 'sleep', waits.append):
            c.page(type('X', (), {'checkpoint': lambda self: None})(), c.SITE + '/shop/detail.php?pno=' + GREEN)
        self.assertAlmostEqual(sum(waits), c.PAGE_GAP)

    def test_brand_and_outlet_and_line_name(self):
        for args, ok in ((dict(), True), (dict(brand='ZOOC'), False), (dict(brand='OUTLET', outlet='DEWL'), True), (dict(brand='OUTLET', outlet='ZOOC'), False)):
            doc = c.BeautifulSoup(product('D264MSG038', 'GN', ['Green(GN1)'], CHIPS, [], **args), 'html.parser')
            if ok:
                self.assertEqual(c.identity(doc)[:2], ('D264MSG038', 'GN'))
            else:
                self.assertRaises(c.CrawlError, c.identity, doc)
        self.assertEqual(c.clean_name('[DEWL.DOT] 울 블렌드 베이직 싱글 셋업 자켓_D271MSF301', ['D271MSF301', 'D271MSF301_BE']), '울 블렌드 베이직 싱글 셋업 자켓')

    def test_not_found_and_too_short_code(self):
        for code in ('D264MSG999', 'D26'):
            rows, error, _, _, ctx = run(code, Site(search=''))
            self.assertIsInstance(error, c.CrawlError)
            self.assertFalse(rows)


if __name__ == '__main__':
    unittest.main()
