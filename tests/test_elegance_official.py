"""엘레강스 파리 공식몰의 색상별 상품, 가격, 이미지 수집 회귀 검사."""
import hashlib
import json
import re
import sys
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

from bs4 import BeautifulSoup
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
import elegance_official as ep


def soup(source):
    return BeautifulSoup(source, 'html.parser')


def context(code, *keys):
    ctx = Mock(product_code=code)
    ctx.enabled.side_effect = keys.__contains__
    return ctx


def results(*pairs):
    cards = ''.join(f'<li id="anchorBoxId_{n}"><strong class="name">'
                    f'<a href="/product/detail.html?product_no={n}&cate_no=1062">상품명 : 크로스백 {sku}</a>'
                    '</strong></li>' for n, sku in pairs)
    return soup(f'<ul class="xans-search-result">{cards}</ul>')


def product(number='6444', sku='JTFH020J', color='모카무스'):
    return soup(f'''
        <meta property="product:productId" content="{number}">
        <meta property="product:price:amount" content="98000">
        <meta property="product:sale_price:amount" content="49000">
        <div class="xans-product-detail">
          <div class="headingArea"><h1>[차지혜PICK] 크로스백 {sku}</h1></div>
          <select option_title="모델명"><option value="*">옵션 선택</option>
            <option value="P0000EYP000D">{sku}_{color} [품절]</option>
          </select>
          <div class="xans-product-addimage">
            <img src="/main.jpg"><img src="/main.jpg"><img src="/copy.jpg">
            <img src="/extra.jpg"><img src="/small.jpg"><img src="/size_chart.jpg">
            <img src="/JTFH020A_800_DPO.jpg">
          </div>
          <div class="xans-product-additional cont">
            <img src="//daum34.speedgabia.com/etc/intro.jpg">
            <img src="/etc/new_pack.jpg"><img src="/PPL.jpg"><img src="/{sku}_TOP.jpg">
            <img src="/{sku}_800_SS1.jpg" onerror="bad()"><img src="/info.jpg">
            <img src="/etc/delivery.jpg"><img src="https://outside.example/a.jpg">
          </div>
          <aside><img src="/recommend.jpg"></aside>
        </div>''')


def photo(url, **kwargs):
    name = url.split('/')[-1]
    size = {'small.jpg': (320, 480), 'JTFH020J_TOP.jpg': (960, 1),
            'JTFH020J_800_SS1.jpg': (640, 6000)}.get(name, (600, 800))
    data = BytesIO()
    Image.new('RGB', size, 'blue' if name == 'extra.jpg' else 'white').save(data, 'JPEG')
    return dict(status='accessible', width=size[0], height=size[1], data=data.getvalue())


class EleganceTests(unittest.TestCase):
    def test_definition_and_examples(self):
        meta = json.loads((ROOT / 'brands/elegance_official.json').read_bytes())
        self.assertEqual(meta['code_hash'], hashlib.sha256(Path(ep.__file__).read_bytes()).hexdigest())
        self.assertEqual(meta['mapping_mode'], 'automatic')
        self.assertEqual(meta['additional_image_count'], 5)
        for code in meta['guide']['examples']:
            self.assertRegex(code, meta['guide']['pattern'])
        for code in meta['guide']['invalid_examples']:
            self.assertIsNone(re.fullmatch(meta['guide']['pattern'], code))

    def test_exact_base_all_colors_and_sold_out_no_image_requests(self):
        ctx = context('jtfh020', 'price', 'regular_price', 'category')
        listing = results((6444, 'JTFH020J'), (6442, 'JTFH020A'), (32, 'JTFH020AJ'), (99, 'BTFH020J'))
        with patch.object(ep, 'page', side_effect=[listing, product(), product('6442', 'JTFH020A', '블랙')]), \
             patch.object(ep, 'check_public_image') as image:
            ep.crawl(ctx)
        ctx.fail_item.assert_not_called()
        image.assert_not_called()
        rows = [c.args[0] for c in ctx.emit_result.call_args_list]
        self.assertEqual([(r['product_code'], r['color_name'], r['color_code']) for r in rows],
                         [('JTFH020', '모카무스', 'J'), ('JTFH020', '블랙', 'A')])
        self.assertEqual(rows[0]['product_name'], '크로스백')
        self.assertEqual((rows[0]['price'], rows[0]['regular_price']), (49000, 98000))
        self.assertNotEqual(rows[0]['product_url'], rows[1]['product_url'])

    def test_wallet_color_only_and_pagination(self):
        for code in ['BTSW01NY', 'btsw01n_y', 'BTSW01N-Y']:
            first = results((6355, 'BTSW01NW'))
            first.append(soup('<div class="xans-search-paging"><a href="?page=2">2</a></div>'))
            with patch.object(ep, 'page', side_effect=[first, results((6356, 'BTSW01NY'))]):
                self.assertEqual(ep.targets(context(code)), {'6356': 'BTSW01NY'})

    def test_missing_results_wrong_color_and_broken_page_are_distinct(self):
        empty = soup('<div class="searchResult"><p class="record"><strong>0</strong></p></div>')
        for doc, error in [(empty, '검색 결과 없음'), (results((6444, 'JTFH020J')), '색상코드 없음'),
                           (soup('<title>오류</title>'), '영역 확인 실패')]:
            ctx = context('JTFH020_A')
            with patch.object(ep, 'page', return_value=doc) as fetch:
                ep.crawl(ctx)
            self.assertIn(error, ctx.fail_item.call_args.args[0])
            ctx.emit_result.assert_not_called()
            self.assertEqual(fetch.call_count, 1)

    def test_direct_product_and_mismatches(self):
        ctx = context('https://elegance-paris.co.kr/product/크로스백-jtfh020j/6444/category/1062/display/1/')
        with patch.object(ep, 'page', return_value=product()) as fetch:
            ep.crawl(ctx)
        fetch.assert_called_once_with(ctx, ep.SITE + '/product/detail.html?product_no=6444')
        self.assertEqual(ctx.emit_result.call_args.args[0]['color'], '모카무스')
        self.assertEqual(ep.product_number('https://fake.example/product/detail.html?product_no=6444'), '')
        for number, code in [('6444', 'JTFH020A'), ('1111', 'JTFH020J')]:
            with self.assertRaises(ep.ProductError):
                ep.identity(product(), number, code)
        doc = product()
        doc.select_one('select').append(soup('<option>JTFH020A_블랙</option>'))
        with self.assertRaises(ep.ProductError):
            ep.identity(doc, '6444', 'JTFH020J')

    def test_prices_are_optional_and_independent(self):
        for selected, expected in [((), {}), (('price',), {'price': 49000}),
                                   (('regular_price',), {'regular_price': 98000})]:
            row = {}
            ep.prices(context('JTFH020', *selected), product(), row)
            self.assertEqual(row, expected)
        doc = soup('<span id="span_product_price_text">98,000</span>')
        row = {}
        ep.prices(context('JTFH020', 'price', 'regular_price'), doc, row)
        self.assertEqual(row, dict(price=98000, regular_price=None))

    def test_gallery_and_detail_are_separate(self):
        ctx = context('JTFH020_J', 'main_image', 'additional_images', 'detail_page')
        with patch.object(ep, 'page', side_effect=[results((6444, 'JTFH020J')), product()]), \
             patch.object(ep, 'check_public_image', side_effect=photo) as check:
            ep.crawl(ctx)
        ctx.fail_item.assert_not_called()
        row = ctx.emit_result.call_args.args[0]
        self.assertEqual(row['main_image'], ep.SITE + '/main.jpg')
        self.assertEqual(row['additional_images'].split(','), [ep.SITE + '/extra.jpg'] * 5)
        self.assertEqual([n['src'] for n in soup(row['detail_page']).select('img')],
                         [ep.SITE + '/JTFH020J_800_SS1.jpg', ep.SITE + '/info.jpg'])
        self.assertNotIn('onerror', row['detail_page'])
        self.assertEqual(check.call_count, 7)

    def test_gif_urls_skipped_before_download_and_static_body_order_preserved(self):
        doc = product()
        doc.select_one('.xans-product-addimage').insert(0, soup('<img src="/cover.GIF?v=3">'))
        doc.select_one('[src="/info.jpg"]').insert_before(soup('''
            <img data-src="/motion.gIf?ver=1#preview" src="/lazy.jpg">
            <img ec-data-src="/motion%2EGIF" src="/lazy2.jpg">
            <img src="/flat.jpg?label=gift">
        '''))
        ctx = context('JTFH020_J', 'main_image', 'additional_images', 'detail_page')
        row = {}
        with patch.object(ep, 'check_public_image', side_effect=photo) as check:
            ep.pictures(ctx, doc, 'JTFH020J', row)
        ctx.fail_item.assert_not_called()
        self.assertFalse(any(re.search(r'cover|motion|lazy', call.args[0]) for call in check.call_args_list))
        self.assertEqual(row['main_image'], ep.SITE + '/main.jpg')
        self.assertEqual([img['src'] for img in soup(row['detail_page']).select('img')],
                         [ep.SITE + path for path in ('/JTFH020J_800_SS1.jpg', '/flat.jpg?label=gift', '/info.jpg')])

    def test_detail_rejects_gif_bytes_and_redirects_even_without_gif_extension(self):
        doc = product()
        doc.select_one('[src="/info.jpg"]').insert_before(soup(
            '<img src="/image"><img src="/disguised.jpg"><img src="/redirect">'))

        gif = BytesIO()
        Image.new('P', (20, 20)).save(gif, 'GIF')

        def fetch(request, **kwargs):
            url = request.full_url
            data = gif.getvalue() if url.endswith(('/image', '/disguised.jpg')) else photo(url)['data']
            response = BytesIO(data)
            response.headers = {'Content-Type': 'image/jpeg'}
            response.geturl = lambda: ep.SITE + '/animation.GIF?v=1' if url.endswith('/redirect') else url
            return response

        ctx = context('JTFH020_J', 'detail_page')
        row = {}
        with patch('crawler_rules.public_opener') as opener:
            opener.return_value.open.side_effect = fetch
            ep.pictures(ctx, doc, 'JTFH020J', row)
        ctx.fail_item.assert_not_called()
        self.assertEqual([img['src'] for img in soup(row['detail_page']).select('img')],
                         [ep.SITE + '/JTFH020J_800_SS1.jpg', ep.SITE + '/info.jpg'])

    def test_single_image_reuse_without_detail_requests(self):
        doc = product()
        doc.select_one('.xans-product-addimage').clear()
        doc.append(soup('<meta property="og:image" content="/main.jpg">'))
        row = {}
        ctx = context('JTFH020', 'additional_images')
        with patch.object(ep, 'check_public_image', side_effect=photo) as check:
            ep.pictures(ctx, doc, 'JTFH020J', row)
        self.assertEqual(check.call_count, 1)
        self.assertEqual(row, {'additional_images': ','.join([ep.SITE + '/main.jpg'] * 5)})
        self.assertEqual(ctx.log.call_args.args[1], 'WARNING')

    def test_rejected_gallery_does_not_reenter_as_social_thumbnail(self):
        doc = product()
        doc.select_one('.xans-product-addimage').clear()
        doc.append(soup('<meta property="og:image" content="/JTFH020A_800_DPO.jpg">'))
        ctx = context('JTFH020_J', 'main_image')
        row = {}
        with patch.object(ep, 'check_public_image') as check:
            ep.pictures(ctx, doc, 'JTFH020J', row)
        check.assert_not_called()
        self.assertEqual(row['main_image'], '')
        ctx.fail_item.assert_called_once()

    def test_plain_color_and_official_model_must_agree_with_title(self):
        doc = product()
        doc.select_one('select')['option_title'] = '색상'
        option = doc.select_one('option:last-child')
        option.string = '모카무스'
        self.assertEqual(ep.identity(doc, '6444', 'JTFH020J'), ('JTFH020J', '크로스백', '모카무스'))
        option.string = 'JTFH020A_블랙'
        with self.assertRaises(ep.ProductError):
            ep.identity(doc, '6444', 'JTFH020J')

    def test_missing_body_does_not_look_like_a_complete_detail(self):
        ctx = context('JTFH020', 'detail_page')
        doc = product()
        doc.select_one('[src$="_SS1.jpg"]').decompose()
        with patch.object(ep, 'check_public_image', side_effect=photo) as check:
            ep.pictures(ctx, doc, 'JTFH020J', {})
        self.assertEqual(check.call_count, 2)
        self.assertIn('본문 이미지', ctx.fail_item.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
