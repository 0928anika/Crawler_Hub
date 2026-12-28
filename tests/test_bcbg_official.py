"""Official BCBG search, single-color Cafe24 listings and export contract."""
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from bs4 import BeautifulSoup
from openpyxl import load_workbook
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
import bcbg_official as b
from crawler_sdk import CrawlContext
from registry import get_brand
from schema import output_headers
from storage import validate_input


BASE = 'B6D9Y920'
COVER = b.SITE + '/web/product/big/202612/front.jpg'
EXTRA = b.SITE + '/web/product/extra/small/20261224/'
BODY = 'https://bcbg2019.openhost.cafe24.com/detail/상세6/'
URL = b.SITE + '/product/26wt-와이드-밴딩-데님-light-blue-b6d9y92051/22348/category/109/display/1/'


def ctx(code=BASE, fields=()):
    return Mock(product_code=code, enabled=lambda field: field in fields)


def doc(source):
    return BeautifulSoup(source, 'html.parser')


def search_page(entries, more=''):
    items = ''.join(f'<li id="anchorBoxId_{number}"><div class="name">'
                    f'<a href="/product/blue/{number}/">데님 - BLUE {code}</a></div></li>'
                    for number, code in entries)
    return doc(f'<div class="xans-search-result"><ul class="prdList">{items}</ul></div>{more}')


def product(number='22348', code='51', color='LIGHT BLUE', brand='BCBG', custom=None, base=BASE):
    model = base + code
    rows = {'상품명': f'[26WT] 와이드 밴딩 데님 - {color} {model}', '브랜드': brand,
            '제조사': 'COLOR', '모델번호': model, '자체상품코드': custom or model}
    fields = ''.join(f'<li rel="{key}"><span class="title">{key}</span><span>{value}</span></li>'
                     for key, value in rows.items())
    matrix = {'variant': {'option_name': '사이즈', 'option_value': '77', 'option_price': 79000}}
    stock = json.dumps(json.dumps(matrix))[1:-1]
    return doc(f"""
        <meta property="product:productId" content="{number}">
        <meta property="og:image" content="https://bcbg2019.cafe24.com/web/upload/share.jpg">
        <meta property="og:image" content="{COVER}">
        <ul class="xans-product-detaildesign">{fields}</ul>
        <div class="xans-product-headcategory"><ol>
        <li><a>홈</a></li><li><a>BCBG</a></li><li><a>팬츠</a></li><li><a>팬츠</a></li>
        <li><a>COUPON 10%</a></li></ol></div>
        <div id="span_product_price_text">79,000</div>
        <div id="span_product_price_custom">158,000</div><div>쿠폰적용가 68,000</div>
        <div class="xans-product-option">
        <select option_title="사이즈" option_product_no="{number}"><option value="*">선택</option>
        <option value="55">55</option><option disabled value="66">66 [품절]</option></select>
        <select option_title="사이즈" option_product_no="123"><option value="22">22</option></select></div>
        <script>var option_stock_data = '{stock}';</script>
        <div class="xans-product-addimage">
        <img src="/web/product/small/swatch.jpg"><img src="{EXTRA}copy.jpg">
        <img src="{EXTRA}back.jpg"><img src="{EXTRA}sizechart.jpg">
        <img src="{EXTRA}bad.jpg"></div>
        <div id="detail2804jds"><img src="{BODY}shipping.jpg"><img data-src="{BODY}{model}.jpg">
        <img src="{BODY}B6D9Y92099.jpg"><img src="https://example.org/{model}.jpg"></div>
        <img src="{EXTRA}unrelated.jpg">""")


def photo(url, **kwargs):
    if url.endswith('bad.jpg'):
        return dict(status='inaccessible', reasons=['HTTP 404'])
    data = io.BytesIO()
    Image.new('RGB', (700, 950), 'blue' if url.endswith('back.jpg') else 'red').save(data, format='JPEG')
    return dict(status='accessible', data=data.getvalue(), final_url=url, format='JPEG')


class BcbgTests(unittest.TestCase):
    def test_code_and_link_inputs(self):
        for raw in ('b6d9y92051', BASE+'_51', BASE+'-51'):
            with patch.object(b, 'search', return_value={'22348': BASE+'51'}) as lookup:
                context = ctx(raw)
                self.assertEqual(b.resolve(context), {'22348': BASE+'51'})
                lookup.assert_called_once_with(context, BASE+'51')
        for link in (URL, b.product_url('22348'), URL.replace('와이드', '%EC%99%80%EC%9D%B4%EB%93%9C')):
            self.assertEqual(b.resolve(ctx(link)), {'22348': None})
        for bad in ('', 'https://other.example/product/blue/22348/', b.SITE+'/product/detail.html?product_no=abc'):
            with self.assertRaises(b.ProductError):
                b.resolve(ctx(bad))

    def test_no_prefix_or_length_gate_before_store_search(self):
        brand = get_brand('bcbg_official')
        codes = ['A5M5K343', 'X7TT', 'B6D9Y92', 'Z-0123456789', 'C_5']
        report, _, _ = validate_input({'codes': '\n'.join(codes)}, brand)
        self.assertTrue(report['valid'])
        self.assertEqual(report['warnings'], [])
        for code in codes:
            with self.subTest(code=code), patch.object(b, 'page', return_value=doc('<div class="noData"></div>')) as fetch:
                with self.assertRaisesRegex(b.ProductError, '일치하는 품번'):
                    b.resolve(ctx(code))
                fetch.assert_called_once()
                self.assertIn('keyword='+code, fetch.call_args.args[1])

    def test_all_sundry_style_and_exact_color(self):
        cards = search_page([('17159', 'A5M5K34310'), ('17158', 'A5M5K34349'),
                             ('99', 'A5M5K343010'), ('100', 'B5M5K34310')])
        white = product('17159', '10', 'WHITE', 'ALL&SUNDRY', base='A5M5K343')
        turquoise = product('17158', '49', 'TURQUOISE', 'ALL&SUNDRY', base='A5M5K343')
        context = ctx('a5m5k343', ['detail_page'])
        with patch.object(b, 'page', side_effect=[cards, white, turquoise]) as fetch, \
                patch.object(b, 'check_public_image', side_effect=photo):
            b.crawl(context)
        context.fail_item.assert_not_called()
        self.assertEqual(fetch.call_count, 3)
        rows = [call.args[0] for call in context.emit_result.call_args_list]
        self.assertEqual([(r['product_code'], r['color_code'], r['color_name']) for r in rows],
                         [('A5M5K343','10','WHITE'), ('A5M5K343','49','TURQUOISE')])
        for row in rows:
            self.assertIn('A5M5K343'+row['color_code']+'.jpg', row['detail_page'])
        with patch.object(b, 'page', return_value=cards):
            for code in ('A5M5K34349', 'a5m5k343_49', 'A5M5K343-49'):
                self.assertEqual(b.resolve(ctx(code)), {'17158': 'A5M5K34349'})
        with patch.object(b, 'page', return_value=white):
            c = ctx(b.product_url('17159'))
            b.crawl(c)
            self.assertEqual(c.emit_result.call_args.args[0]['color_code'], '10')

    def test_different_length_model_is_collected_if_it_matches(self):
        with patch.object(b, 'page', side_effect=[search_page([('42','X7TT09')]),
                                                 product('42', '09', 'BLACK', 'OTHER', base='X7TT')]):
            context = ctx('X7TT')
            b.crawl(context)
            row = context.emit_result.call_args.args[0]
            self.assertEqual((row['product_code'], row['color_code']), ('X7TT','09'))

    def test_exact_base_only_pagination_and_deduplication(self):
        more = '<div class="xans-search-paging"><a href="?keyword=B6D9Y920&page=2">2</a></div>'
        first = search_page([('22348', BASE+'51'), ('1', 'B6D9Y92151'), ('2', 'X'+BASE+'54')], more)
        second = search_page([('22347', BASE+'54'), ('22348', BASE+'51')], more)
        with patch.object(b, 'page', side_effect=[first, second]) as fetch:
            self.assertEqual(b.resolve(ctx()), {'22348': BASE+'51', '22347': BASE+'54'})
            self.assertEqual(fetch.call_count, 2)
        with patch.object(b, 'page', return_value=second):
            self.assertEqual(b.resolve(ctx(BASE+'54')), {'22347': BASE+'54'})

    def test_no_match_and_missing_search_structure(self):
        for html, reason in [('<div class="noData"></div>', '일치하는 품번'), ('<html></html>', '검색 목록')]:
            with patch.object(b, 'page', return_value=doc(html)), self.assertRaisesRegex(b.ProductError, reason):
                c = ctx()
                b.crawl(c)
            c.fail_item.assert_called_once()
            c.emit_result.assert_not_called()

    def test_detail_identity_rejects_other_models_and_redirects(self):
        for result, number in [(product(base='A5M5K343', brand='ALL&SUNDRY'), '22348'), (product(), '22347'),
                               (product(custom=BASE+'54'), '22348'), (product(code='54'), '22348')]:
            with self.assertRaises(b.ProductError):
                b.identity(result, number, BASE+'51')
        row = b.identity(product(brand='BCBG OUTLET', custom=BASE+'51★'), '22348', BASE+'51')
        self.assertEqual((row['product_name'], row['color_name'], row['color_code']), ('와이드 밴딩 데님', 'LIGHT BLUE', '51'))

    def test_price_selection_size_and_category(self):
        for fields in ([], ['price'], ['regular_price'], ['price', 'regular_price']):
            row = {}
            b.optional_fields(ctx(fields=fields), product(), '22348', row)
            self.assertEqual(row, {k: (79000 if k == 'price' else 158000) for k in fields})
        item = product()
        item.select_one('#span_product_price_custom').decompose()
        row = {}
        b.optional_fields(ctx(fields=['size', 'category', 'regular_price']), item, '22348', row)
        self.assertEqual(row, dict(size='55,66,77', category='팬츠', regular_price=None))

    def test_image_scope_and_short_gallery(self):
        item = product()
        self.assertEqual(b.image_candidates(item, BASE+'51'), [COVER, EXTRA+'copy.jpg', EXTRA+'back.jpg', EXTRA+'bad.jpg'])
        self.assertEqual(b.image_candidates(item, BASE+'51', True), [b.public_url(BODY+BASE+'51.jpg')])
        row = b.identity(item, '22348', BASE+'51')
        with patch.object(b, 'check_public_image', side_effect=photo):
            b.photos(ctx(fields=['main_image', 'additional_images', 'detail_page']), item, row)
        self.assertEqual(row['main_image'], COVER)
        self.assertEqual(row['additional_images'].split(','), [EXTRA+'back.jpg']*5)
        self.assertEqual(row['detail_page'].count('<img'), 1)
        self.assertIn(BASE+'51.jpg', row['detail_page'])

    def test_unselected_images_do_not_trigger_requests(self):
        context = ctx(URL, ['price'])
        with patch.object(b, 'page', return_value=product()) as fetch, patch.object(b, 'check_public_image') as check:
            b.crawl(context)
        check.assert_not_called()
        fetch.assert_called_once_with(context, b.product_url('22348'))
        self.assertEqual(context.emit_result.call_args.args[0]['price'], 79000)

    def test_xlsx_two_colors_have_separate_details(self):
        brand = get_brand('bcbg_official')
        self.assertTrue(brand['available'])
        self.assertEqual(brand['mapping_mode'], 'automatic')
        selected = ['detail_page', 'size']
        hits = search_page([('22348', BASE+'51'), ('22347', BASE+'54')])
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)/'output.xlsx'
            context = CrawlContext('input.xlsx', out, 0, selected, output_headers(brand['output_headers'], selected),
                                   Mock(), Mock(), input_item={'품번': BASE})
            with patch.object(b, 'page', side_effect=[hits, product(), product('22347', '54', 'DARK BLUE')]), \
                    patch.object(b, 'check_public_image', side_effect=photo) as check:
                b.crawl(context)
                context.finish()
                self.assertEqual(check.call_count, 2)
            workbook = load_workbook(out, read_only=True)
            data = list(workbook.active.values)
            workbook.close()
        self.assertEqual(len(data), 3)
        for index, color in enumerate(['51', '54'], 1):
            row = dict(zip(data[0], data[index]))
            self.assertEqual(row['색상코드'], color)
            self.assertIn(BASE+color+'.jpg', row['상세페이지 HTML'])
            self.assertNotIn('대표이미지', row)


if __name__ == '__main__':
    unittest.main()
