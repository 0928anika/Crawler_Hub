"""Offline Johanex search, option, and portal mapping tests."""
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
import color_mapping
import johanex_official as jo
from crawler_sdk import CrawlContext
from schema import preview

BRAND = json.loads((ROOT / 'brands/johanex_official.json').read_text('utf-8'))
HEADERS = BRAND['output_headers']
FIELDS = list(BRAND['capabilities'])


def soup(markup):
    return BeautifulSoup(markup, 'html.parser')


def results(*numbers):
    if not numbers:
        return soup('<div class="searchResult"><span class="record"><strong>0</strong></span></div>')
    cards = ''.join(f'<li id="anchorBoxId_{n}"></li>' for n in numbers)
    return soup(f'<ul class="xans-search-result">{cards}</ul>')


def product(model, pid=1062, options=(('블랙(BK)', '55'), ('브라운(BR)', '66'))):
    stock = {str(i): dict(option_name_original=['COLOR', 'SIZE'], option_value_orginal=[label, size],
                          is_display='T', is_selling='T' if i == 0 else 'F', option_id='000E')
             for i, (label, size) in enumerate(options)}
    stock['hidden'] = dict(option_name_original=['COLOR', 'SIZE'],
                           option_value_orginal=['숨김(000)', '99'], is_display='F')
    encoded = json.dumps(json.dumps(stock))[1:-1]
    folder = jo.compact(model)
    return soup(f'''
        <meta property="product:productId" content="{pid}">
        <meta property="og:image" content="//img.example/main.jpg">
        <div class="infoArea">
          <div class="product_name_css"><span class="dpi_content">[Online Exclusive]후드 패딩베스트</span></div>
          <span id="span_product_price_text">179,500원</span>
          <span id="span_product_price_custom">399,000원</span>
          <span>쿠폰 적용가 143,600원</span>
        </div>
        <script>var option_stock_data = '{encoded}';</script>
        <div class="imgArea"><img class="BigImage" src="//img.example/main.jpg">
          <img class="ThumbImage" src="//img.example/other.jpg"></div>
        <div id="prdDetail">
          <img src="/JOHANEX1/in.jpg">
          <img ec-data-src="/{folder}/{model}_02.jpg" src="/blank.gif">
          <img src="/{folder}/{model}_03.jpg">
          <img src="/JOHANEX1/out1.jpg">
        </div><img src="/related.jpg">''')


class JohanexTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.events = []

    def collect(self, query, fields, response):
        out = self.folder / 'records.xlsx'
        ctx = CrawlContext('unused', out, 0, fields, HEADERS, lambda: None,
                           lambda kind, **kw: self.events.append((kind, kw)),
                           input_item={'품번': query}, mapping_mode=BRAND['mapping_mode'])
        ctx.configure_collection(jo.__file__)
        with patch.object(jo, 'page', side_effect=response), patch.object(jo, 'check_public_image') as images:
            images.side_effect = lambda url, **kw: dict(status='accessible', width=1125, height=1500,
                                                        format='JPEG', data=url.encode())
            jo.crawl(ctx)
            ctx.finish()
            if ctx.metadata_only:
                images.assert_not_called()
        return [event for kind, event in self.events if kind == 'row' and not event['header']]

    def test_both_search_indexes_and_official_links(self):
        self.assertIn('J6D1R-22', jo.search_terms('j6d1r22'))
        self.assertIn('Z4C9S100', jo.search_terms('Z4C9S-100'))
        self.assertIn('I5D1J-100', jo.search_terms('i5d1 j_100'))
        self.assertIn('J6D1N-04', jo.search_terms('Ｊ６Ｄ１Ｎ０４'))
        self.assertEqual(jo.input_value(jo.SITE + '/product/search.html?keyword=J6D1V100&x=0'), ('J6D1V100', ''))
        self.assertEqual(jo.input_value(jo.SITE + '/product/test/1062/category/24/'), ('', '1062'))
        with self.assertRaises(jo.ProductError):
            jo.input_value('https://example.com/product/detail.html?product_no=1062')

    def test_never_substitute_prefix_suffix_or_dropped_zero(self):
        for query in ('J6D1V100', 'Z6D1V10', 'Z6D1V1000', '6D1V100'):
            with self.subTest(query=query):
                with patch.object(jo, 'page', side_effect=lambda ctx, url:
                                  product('Z6D1V-100') if 'product_no=' in url else results(1062)):
                    with self.assertRaisesRegex(jo.ProductError, '품번 전체'):
                        jo.find_product(Mock(), query, '')

    def test_full_variant_search_can_use_a_shared_body(self):
        doc = product('J4D1C-21', pid=446, options=[('네이비(049)', '94(55)')])

        def respond(ctx, url):
            query = parse_qs(urlsplit(url).query)
            if 'product_no' in query:
                self.assertEqual(query['product_no'], ['446'])
                return doc
            keyword = query['keyword'][0]
            self.assertEqual(jo.compact(keyword), 'J4D1C211')
            return results(446) if keyword == 'J4D1C-21-1' else results()

        for code in ('J4D1C-21-1', 'J4D1C211', 'J4D1C21-1', 'j4d1c 21_1'):
            with self.subTest(code=code):
                self.events.clear()
                rows = self.collect(code, FIELDS, respond)
                record = dict(zip(HEADERS, rows[0]['row']))
                self.assertEqual(record['품번'], code.upper())
                self.assertEqual(record['색상코드'], '049')
                self.assertIn('J4D1C-21_02.jpg', record['상세페이지 HTML'])

    def test_three_digit_shared_body_with_revision(self):
        doc = product('Z6D1U-303', pid=1038, options=[('블랙(BK)', '55'), ('아이보리(IV)', '66')])
        doc.select_one('#prdDetail').replace_with(soup(
            '<div id="prdDetail"><img ec-data-src="/2026-Z/Z6D1U-303/Z6D1U-303.jpg"></div>'))

        def respond(ctx, url):
            query = parse_qs(urlsplit(url).query)
            if 'product_no' in query:
                self.assertEqual(query['product_no'], ['1038'])
                return doc
            keyword = query['keyword'][0]
            self.assertEqual(jo.compact(keyword), 'Z6D1U3031')
            return results(1038) if keyword == 'Z6D1U303-1' else results()

        for code in ('Z6D1U303-1', 'Z6D1U-303-1', 'Z6D1U3031', 'z6d1u 303_1'):
            with self.subTest(code=code):
                self.events.clear()
                rows = self.collect(code, FIELDS, respond)
                self.assertEqual(len(rows), 2)
                self.assertEqual([c['color_code'] for c in rows[0]['unmapped']['colors']], ['BK', 'IV'])
                self.assertIn('Z6D1U-303.jpg', rows[0]['unmapped']['shared_detail_html'])

    def test_revision_is_never_dropped_or_assigned_to_another_style(self):
        def respond(ctx, url):
            query = parse_qs(urlsplit(url).query)
            if 'product_no' in query:
                return product('Z6D1U-304')
            keyword = query['keyword'][0]
            self.assertEqual(jo.compact(keyword), 'Z6D1U3032')
            return results(1062) if keyword == 'Z6D1U303-2' else results()

        with patch.object(jo, 'page', side_effect=respond):
            with self.assertRaisesRegex(jo.ProductError, '품번 전체 불일치.*Z6D1U303-2.*Z6D1U304'):
                jo.find_product(Mock(), 'Z6D1U303-2', '')

    def test_variant_match_requires_unique_result_and_no_explicit_conflict(self):
        for ambiguous in (True, False):
            def respond(ctx, url):
                query = parse_qs(urlsplit(url).query)
                if 'keyword' in query:
                    return results(446, 447) if ambiguous else results(446)
                doc = product('J4D1C-21', pid=query['product_no'][0])
                if not ambiguous:
                    doc.append(soup('<span id="detail_ma_product_code">J4D1C-21-2</span>'))
                return doc

            with self.subTest(ambiguous=ambiguous), patch.object(jo, 'page', side_effect=respond):
                with self.assertRaisesRegex(jo.ProductError, '품번 전체'):
                    jo.find_product(Mock(), 'J4D1C211', '')

    def test_empty_result_and_bad_response_are_distinct(self):
        calls = []

        def empty(ctx, url):
            calls.append(parse_qs(urlsplit(url).query)['keyword'][0])
            return results()

        with self.assertRaisesRegex(jo.ProductError, '0건'):
            self.collect('J6D1V100', FIELDS, empty)
        self.assertEqual(calls, ['J6D1V100', 'J6D1V-100', 'J6D1V-10-0', 'J6D1V10-0'])
        self.assertEqual(len([e for kind, e in self.events if kind == 'item_failure']), 1)
        with patch.object(jo, 'page', return_value=soup('<div>점검 중</div>')) as page:
            with self.assertRaisesRegex(jo.ProductError, '형식 확인 실패'):
                jo.find_product(Mock(), 'AB.CD-01-1X', '')
            page.assert_called_once()

    def test_price_and_size_only_preserve_numeric_codes_and_color_specific_sizes(self):
        doc = product('I5D1J-100', options=[('그레이(038)', '94(55)'), ('그레이(038)', '96(66)'),
                                           ('블랙(039)', '94(55)')])
        rows = self.collect('i5d1 j_100', ['price', 'regular_price', 'size'], [results(), results(1062), doc])
        records = [dict(zip(HEADERS, event['row'])) for event in rows]
        self.assertEqual([(r['색상명'], r['색상코드'], r['사이즈']) for r in records],
                         [('그레이', '038', '94(55),96(66)'), ('블랙', '039', '94(55)')])
        self.assertEqual((records[0]['판매가'], records[0]['정상가']), (179500, 399000))
        self.assertFalse(any(r['상세페이지 HTML'] or r['대표이미지'] for r in records))

    def test_single_color_and_split_body(self):
        doc = product('Z4C9V-100', options=[('블랙(039)', '94(55)')])
        rows = self.collect(jo.SITE + '/product/detail.html?product_no=1062', FIELDS, [doc])
        self.assertNotIn('unmapped', rows[0])
        book = load_workbook(self.folder / 'records.xlsx', read_only=True)
        try:
            record = dict(zip(HEADERS, list(book.active.values)[1]))
        finally:
            book.close()
        self.assertEqual(record['색상코드'], '039')
        self.assertEqual(record['상품명'], '후드 패딩베스트')
        self.assertEqual(record['대표이미지'], 'https://img.example/main.jpg')
        self.assertEqual(record['추가이미지'].split(','), ['https://img.example/other.jpg'] * 5)
        self.assertEqual([n['src'] for n in soup(record['상세페이지 HTML']).select('img')],
                         [jo.SITE + '/Z4C9V100/Z4C9V-100_02.jpg', jo.SITE + '/Z4C9V100/Z4C9V-100_03.jpg'])

    def test_dom_fallback_preserves_codes_without_inventing_missing_ones(self):
        doc = soup('''<div class="infoArea"><select option_title="색상">
          <option value="*">선택</option><option value="1">네이비(048)</option>
          <option value="2">네이비(NY)</option><option value="3">차콜</option></select>
          <ul option_title="사이즈"><li option_value="55"></li></ul></div>''')
        self.assertEqual([(c['color_name'], c['color_code'], c['size']) for c in jo.palette(doc, True)],
                         [('네이비', '048', '55'), ('네이비', 'NY', '55'), ('차콜', '', '55')])

    def test_manual_mapping_uses_original_codes_and_sizes(self):
        doc = product('J6D1R-22', options=[('블랙(BK)', '55'), ('브라운(077)', '66')])
        events = self.collect('j6d1r22', FIELDS, [results(), results(1062), doc])
        items = []
        for number, event in enumerate(events):
            item = preview(HEADERS, event['row'], FIELDS)
            item.update(id=str(number), task_id='0', raw=dict(zip(HEADERS, event['row'])),
                        unmapped=event['unmapped'])
            items.append(item)
        job = SimpleNamespace(brand=BRAND.copy(), items=items, selected=FIELDS, dir=self.folder,
                              queue=[dict(id='0', status='SUCCESS', code='j6d1r22')], state='completed',
                              data_lock=threading.RLock(), save_lock=threading.RLock(),
                              checkpoint=lambda: None, save=lambda: None)
        view = color_mapping.snapshot(job)
        group = view['groups'][0]
        self.assertEqual(len(group['images']), 2)
        for color, image in zip(group['colors'], group['images']):
            view = color_mapping.save_color(job, dict(expected_revision=view['revision'], group_id=group['id'],
                                                     color_id=color['id'], image_ids=[image['id']]))
        view = color_mapping.finalize(job, dict(expected_revision=view['revision']))
        rows = [row['raw'] for row in color_mapping.final_items(job, view)]
        self.assertEqual({(r['색상명'], r['색상코드'], r['사이즈']) for r in rows},
                         {('블랙', 'BK', '55'), ('브라운', '077', '66')})


if __name__ == '__main__':
    unittest.main()
