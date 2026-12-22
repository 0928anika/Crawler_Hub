"""SG Mall lookup, photo boundaries and reversible registration output."""
import hashlib
import json
import sys
import tempfile
import unittest
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in ('app', 'brands', 'tests')]
import automatic_photo_review as review
import bassohomme_official as sg
import color_mapping
import photo_exclusion
import test_hybrid_mapping as helpers

CODE = 'WSB1MP96A'
COVER = 'https://ecimg.cafe24img.com/pg/test/web/product/big/cover.jpg'
BODY = f'https://sgsegye.cafe24.com/basso/page/WS/{CODE}.jpg'
BRAND = json.loads((ROOT / 'brands' / 'bassohomme_official.json').read_text('utf-8'))


def soup(html):
    return BeautifulSoup(html, 'html.parser')


def results(*pairs):
    cards = ''.join(f'<li id="anchorBoxId_{n}"><strong class="name"><a href="/product/{n}">'
                    f'슬랙스({sku})</a></strong></li>' for n, sku in pairs)
    return soup(f'<ul class="xans-search-result">{cards}</ul>')


def product(title=f'[BASSO homme] 컴포트 슬랙스 블랙 {CODE}', other=''):
    return soup(f'''
        <meta property="product:productId" content="4097">
        <meta property="product:price:amount" content="98000">
        <meta property="product:sale_price:amount" content="65800">
        <span id="span_product_price_custom">120,000원</span>
        <div class="headingArea"><h1>{title}</h1></div>
        <select option_title="컬러"><option value="*">선택</option>
            <option value="BK">BK</option>{other}</select>
        <select option_title="사이즈" disabled><option value="**">---</option>
            <option value="78">78</option><option value="82">82 [품절]</option></select>
        <img class="BigImage" src="{COVER}">
        <div id="prdDetail">
            <img src="https://sgsegye.cafe24.com/basso/page/WS/intro.jpg">
            <img src="{BODY.replace(CODE, 'WSB1MP97A')}">
            <img src="placeholder.gif" ec-data-src="{BODY}">
        </div>''')


def run_crawler(code, *fields):
    ctx = Mock(product_code=code)
    ctx.enabled.side_effect = fields.__contains__
    with patch.object(sg, 'page', side_effect=[results(('4097', CODE)), product()]) as page:
        sg.crawl(ctx)
    return ctx, page


def encode(image):
    buf = BytesIO()
    image.save(buf, 'PNG')
    return buf.getvalue()


def framed_page():
    image = Image.new('L', (860, 6900), 255)
    for n, box in enumerate([(60, 80, 800, 820), (60, 1500, 800, 1870),
                             (0, 2034, 860, 2624), (69, 2830, 809, 3570),
                             (69, 3590, 809, 4330)]):
        image.paste(40 + n * 30, box)
    return image


def read_fixture(ctx, url, *args, **kwargs):
    if url == COVER:
        return encode(Image.new('L', (540, 540), 120))
    if url == BODY:
        return encode(framed_page())
    query = parse_qs(urlsplit(url).query)
    assert query['url'] == [BODY]
    x, y, w, h = [int(query[key][0]) for key in ('cx', 'cy', 'cw', 'ch')]
    return encode(framed_page().crop((x, y, x + w, y + h)))


class BassoHommeTests(unittest.TestCase):
    def test_registered_and_metadata_only(self):
        self.assertEqual(BRAND['code_hash'], hashlib.sha256(Path(sg.__file__).read_bytes()).hexdigest())
        self.assertTrue(BRAND['photo_exclusion'])
        with patch.object(sg, 'read_image') as image:
            ctx, page = run_crawler('wsb1mp96a_bk', 'size', 'price', 'regular_price', 'category')
            image.assert_not_called()
        ctx.fail_item.assert_not_called()
        params = parse_qs(urlsplit(page.call_args_list[0].args[1]).query)
        self.assertEqual(params, {'category_no': ['50'], 'keyword': [CODE]})
        self.assertEqual(page.call_count, 2)  # No whole-mall request for a category hit.
        row = ctx.emit_result.call_args.args[0]
        self.assertEqual((row['product_code'], row['product_name'], row['category']),
                         (CODE, '컴포트 슬랙스', '슬랙스'))
        self.assertEqual((row['color_name'], row['color_code'], row['size']), ('블랙', 'BK', '78,82'))
        self.assertEqual((row['price'], row['regular_price']), (65800, 120000))
        self.assertNotIn('main_image', row)

    def test_whole_mall_search_after_empty_category_or_set_only_match(self):
        for first in (soup('<div class="searchResult">0</div>'), results(('2', CODE + 'WSB1JT96A'))):
            ctx = Mock(product_code=CODE + '_BK')
            ctx.enabled.return_value = False
            doc = product(f'[BASSO] 컴포트 슬랙스 블랙 {CODE}')
            with patch.object(sg, 'page', side_effect=[first, results(('4097', CODE)), doc]) as page:
                sg.crawl(ctx)
            ctx.fail_item.assert_not_called()
            self.assertEqual(parse_qs(urlsplit(page.call_args_list[1].args[1]).query), {'keyword': [CODE]})
            row = ctx.emit_result.call_args.args[0]
            self.assertEqual(row['product_name'], '컴포트 슬랙스')
            self.assertEqual(row['color_code'], 'BK')
            self.assertEqual(row['product_url'], sg.SITE + '/product/detail.html?product_no=4097')

    def test_whole_mall_is_still_exact_and_color_checked(self):
        empty = soup('<div class="searchResult">0</div>')
        for pages, reason in [
            ([empty, results(('1', CODE + 'WSB1JT96A'))], '전체 검색'),
            ([empty, results(('1', CODE), ('2', CODE))], '여러 개'),
            ([empty, results(('4097', CODE)), product()], '색상코드'),
            ([empty, results(('4097', CODE)), product('다른 품번')], '상세 품번 불일치'),
        ]:
            ctx = Mock(product_code=CODE + '_NY')
            with patch.object(sg, 'page', side_effect=pages):
                sg.crawl(ctx)
            ctx.emit_result.assert_not_called()
            self.assertIn(reason, ctx.fail_item.call_args.args[0])

    def test_suit_is_not_a_match_for_separates(self):
        suit = CODE + 'WSB1JT96A'
        with patch.object(sg, 'page', return_value=results(('1', suit), ('2', CODE))):
            self.assertEqual(sg.lookup(Mock(), CODE), '2')
            self.assertEqual(sg.lookup(Mock(), suit), '1')
        for cards in [results(('1', suit)), results(('1', CODE), ('2', CODE)), soup('<html></html>')]:
            with patch.object(sg, 'page', return_value=cards), self.assertRaises(sg.ProductError):
                sg.lookup(Mock(), CODE)

    def test_mismatches_do_not_emit(self):
        for code in (CODE + '_NY', CODE[:-1], '잘못된품번'):
            ctx, page = run_crawler(code, 'price')
            ctx.fail_item.assert_called_once()
            ctx.emit_result.assert_not_called()
            if code != CODE + '_NY':
                page.assert_not_called()
        for doc in [product(other='<option value="NY">NY</option>'), product('다른 품번')]:
            with self.assertRaises(sg.ProductError):
                sg.identity(doc, '4097', CODE, None)
        with self.assertRaises(sg.ProductError):
            sg.identity(product(), '1234', CODE, None)
        self.assertEqual(sg.identity(product(f'슬림핏 자켓({CODE})'), '4097', CODE, None),
                         ('슬림핏 자켓', '', 'BK'))

    def test_only_exact_body_and_aligned_shots(self):
        self.assertEqual(sg.source_images(product(), CODE), ([COVER], BODY))
        image = framed_page()
        self.assertEqual([role for role, _ in sg.photo_layout(encode(image))],
                         ['cover', 'description', 'fabric', 'shot', 'shot', 'info'])
        image.paste(30, (0, 2830, 69, 3570))
        self.assertEqual(sg.photo_layout(encode(image)), [])
        old = Image.new('L', (860, 12000), 255)
        old.paste(100, (0, 0, 860, 1350))
        old.paste(100, (65, 8500, 795, 9230))
        old.paste(100, (65, 9340, 795, 10070))
        self.assertEqual(sg.photo_layout(encode(old)), [('shot', (65, 8500, 795, 9230)),
                         ('shot', (65, 9340, 795, 10070)), ('info', (0, 10070, 860, 12000))])

    def test_unrecognized_detail_is_not_a_gallery_photo(self):
        with patch.object(sg, 'read_image', return_value=encode(Image.new('L', (860, 4500)))):
            ctx, _ = run_crawler(CODE, 'detail_page')
        markup = ctx.emit_result.call_args.args[0]['detail_page']
        self.assertEqual(soup(markup).img['src'], BODY)
        self.assertFalse(review.body_image_urls(markup, sg.SITE))

    def test_missing_size_crop_retains_original_without_false_removable_shots(self):
        def no_info(ctx, url, *args, **kwargs):
            if 'cy=4330&' in url:
                return None
            return read_fixture(ctx, url, *args, **kwargs)

        with patch.object(sg, 'read_image', side_effect=no_info):
            ctx, _ = run_crawler(CODE, 'main_image', 'additional_images', 'detail_page')
        row = ctx.emit_result.call_args.args[0]
        self.assertEqual(row['main_image'], COVER)
        self.assertEqual(set(row['additional_images'].split(',')), {COVER})
        self.assertEqual([img['src'] for img in soup(row['detail_page']).find_all('img')], [BODY])
        self.assertFalse(review.body_image_urls(row['detail_page'], sg.SITE))

    def test_gallery_removal_promotion_and_restore_keep_information(self):
        with patch.object(sg, 'read_image', side_effect=read_fixture):
            ctx, _ = run_crawler(CODE, 'main_image', 'additional_images', 'detail_page')
        ctx.fail_item.assert_not_called()
        row = ctx.emit_result.call_args.args[0]
        extra = row['additional_images'].split(',')
        self.assertEqual(len(extra), 5)
        self.assertEqual(len(set(extra)), 2)
        self.assertEqual(review.body_image_urls(row['detail_page'], sg.SITE), (COVER, *extra[:2]))
        source = helpers.item(0, CODE, 'BK', COVER)
        source['raw'].update({'색상명': '블랙', '색상': '블랙', '추가이미지': row['additional_images'],
                              '상세페이지 HTML': row['detail_page']})
        before = deepcopy(source)
        with tempfile.TemporaryDirectory() as folder, patch.object(review, 'checked_detail_photo') as fetch, \
                patch('detail_information.image_information',side_effect=lambda job,url,hint: [dict(kind='size',url=url)] if '사이즈표' in hint else []):
            job = helpers.HybridMappingTests().job(folder, [source])
            job.brand = deepcopy(BRAND)
            job.selected.append('detail_page')
            view = photo_exclusion.gallery(job)
            fetch.assert_not_called()
            self.assertEqual(len(view['photos']), 3)
            removed = {COVER, extra[1]}
            saved = photo_exclusion.save(job, dict(expected_revision=view['revision'],
                excluded_ids=[p['id'] for p in view['photos'] if p['url'] in removed]))
            edited = color_mapping.visible_items(job)[0]['raw']
            self.assertEqual(edited['대표이미지'], extra[0])
            self.assertFalse(set(edited['추가이미지'].split(',')) & removed)
            chart = soup(row['detail_page']).find('img', alt='사이즈표 및 상품정보고시')['src']
            expected = [extra[0],chart]
            self.assertEqual([i['src'] for i in soup(edited['상세페이지 HTML']).select('img')], expected)
            photo_exclusion.save(job, dict(expected_revision=saved['revision'], excluded_ids=[]))
            restored = color_mapping.visible_items(job)[0]['raw']
            self.assertEqual(restored['대표이미지'], COVER)
            self.assertEqual([i['src'] for i in soup(restored['상세페이지 HTML']).select('img')], [COVER,*extra[:2],chart])
            self.assertEqual(job.items, [before])
