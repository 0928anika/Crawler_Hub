"""No live calls: exercise whole-mall lookup, stock, local crops and export."""
import hashlib
import json
import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / f) for f in ('app', 'brands', 'tests')]
import abfz_official as ab
import color_mapping
import detail_information
import local_images
import photo_exclusion
import test_hybrid_mapping as helpers
from crawler_sdk import CrawlContext
from schema import preview

BRAND = json.loads((ROOT / 'brands/abfz_official.json').read_bytes())
CODE = 'AFA1HJ10A'
BODY = 'https://sgsegye.cafe24.com/abplus/product/AFA1/' + CODE + '.jpg'
LINK = ab.sg.SITE + '/product/abfz-example-afa1hj10a/4412/category/51/display/1/'
TITLE = '[ab.f.z/네이버] 글리터 트위드 블루종 자켓 (' + CODE + ')'


def soup(text):
    return BeautifulSoup(text, 'html.parser')


def cards(*codes):
    items = ''.join(f'<li id="anchorBoxId_{4412+i}"><div class="name">'
                    f'<a href="/product/other/{4412+i}/category/27/">상품 ({code})</a></div></li>'
                    for i, code in enumerate(codes))
    return soup(f'<div class="searchResult"></div><ul class="xans-search-result">{items}</ul>')


def product(title=TITLE):
    stock = {str(i): dict(option_name_original=['색상', '사이즈'], option_value_orginal=[label, size],
                          is_selling='F' if i == 0 else 'T')
             for i, (label, size) in enumerate([('BLACK(BK)', '055'), ('BLACK(BK)', '066'), ('IVORY(IV)', '066')])}
    literal = json.dumps(json.dumps(stock))[1:-1]
    return soup(f'''
        <meta property="product:productId" content="4412">
        <meta property="product:sale_price:amount" content="199000">
        <span id="span_product_price_custom">₩257,000</span>
        <div class="headingArea"><h1>{title}</h1></div>
        <div class="path"><a>홈</a><a>WOMENS</a><a>아우터</a></div>
        <select option_title="색상"><option value="*">선택</option>
            <option value="BLACK(BK)">BLACK(BK)</option><option value="IVORY(IV)">IVORY(IV)</option></select>
        <select disabled option_title="사이즈"><option value="055">055 [품절]</option>
            <option value="066">066</option></select>
        <script>var option_stock_data = '{literal}';</script>
        <div id="prdDetail"><img src="//www.sgsegye.com/jehu/abfz_top.jpg">
            <img src="{BODY.replace(CODE, CODE + 'B')}"><img ec-data-src="{BODY}">
            <img src="//www.sgsegye.com/jehu/W_baesong.jpg"></div>''')


def run(value, fields=(), pages=None):
    ctx = Mock(product_code=value, metadata_only=True)
    ctx.enabled.side_effect = fields.__contains__
    with patch.object(ab.sg, 'page', side_effect=pages or [cards(CODE), product()]) as page:
        ab.crawl(ctx)
    return ctx, page


def detail_picture():
    # Printed color order is the reverse of the actual option order.
    image = Image.new('RGB', (860, 8100), 'white')
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=30)
    for top, word, shade in [(400, 'IVORY', 194), (2320, 'BLACK', 30)]:
        draw.rectangle((300, top, 345, top+26), fill='black')
        draw.line((359, top+26, 367, top), fill='black', width=3)
        draw.text((380, top-3), word, font=font, fill='black')
        for offset in (120, 1040):
            draw.rectangle((140, top+offset, 720, top+offset+754), fill=(shade, shade, shade))
            shade += 15
    draw.rectangle((398, 4230, 486, 4253), fill='black')
    draw.rectangle((135, 4327, 748, 4940), fill='gray')
    draw.rectangle((338, 5107, 522, 5129), fill='black')
    draw.rectangle((80, 5280, 780, 8040), fill='green')
    out = BytesIO()
    image.save(out, 'JPEG', quality=95)
    return out.getvalue()


class AbfzTests(unittest.TestCase):
    def test_global_search_stock_and_conditional_fields(self):
        self.assertEqual(BRAND['code_hash'], hashlib.sha256(Path(ab.__file__).read_bytes()).hexdigest())
        for fields in ([], ['price'], ['regular_price'], ['price', 'regular_price']):
            with self.subTest(fields=fields), patch.object(ab.sg, 'read_image') as image:
                ctx, page = run(' afa1hj10a ', fields + ['size', 'category'])
                image.assert_not_called()
                ctx.fail_item.assert_not_called()
                self.assertEqual(page.call_args_list[0].args[1], ab.sg.SITE+'/product/search.html?keyword='+CODE)
                rows = [call.args[0] for call in ctx.emit_result.call_args_list]
                self.assertEqual([(r['color_name'], r['color_code'], r['size']) for r in rows],
                                 [('BLACK', 'BK', '055,066'), ('IVORY', 'IV', '066')])
                for row in rows:
                    self.assertEqual(row['product_name'], '글리터 트위드 블루종 자켓')
                    self.assertEqual(row['category'], '아우터')
                    self.assertEqual(row.get('price'), 199000 if 'price' in fields else None)
                    self.assertEqual(row.get('regular_price'), 257000 if 'regular_price' in fields else None)

    def test_other_brand_and_pasted_detail_link(self):
        for value in (LINK, LINK.upper(), ab.sg.SITE+'/product/detail.html?product_no=4412'):
            ctx, page = run(value, pages=[product('다른 브랜드 팬츠 (LSA2MO47A)')])
            self.assertEqual(page.call_count, 1)
            self.assertEqual(ctx.emit_result.call_args.args[0]['product_code'], 'LSA2MO47A')
        ctx, _ = run('lsa2mo47a_iv', pages=[cards('LSA2MO47A'), product('팬츠 (LSA2MO47A)')])
        ctx.emit_result.assert_called_once()
        self.assertEqual(ctx.emit_result.call_args.args[0]['color_code'], 'IV')

    def test_no_guess_on_partial_ambiguous_or_wrong_product(self):
        wrong_id = product()
        wrong_id.find('meta')['content'] = '4413'
        for pages in ([cards()], [cards(CODE+'B')], [cards(CODE, CODE)],
                      [cards(CODE), wrong_id], [cards(CODE), product('다른 상품 (AFA1HJ11A)')]):
            ctx, _ = run(CODE, pages=pages)
            ctx.fail_item.assert_called_once()
            ctx.emit_result.assert_not_called()
        ctx, _ = run(CODE+'_ZZ')
        ctx.fail_item.assert_called_once()
        self.assertFalse(ctx.emit_result.called)
        for value in ('https://example.org/product/detail.html?product_no=4412', '??', 'AFA1HJ10A_'):
            ctx, page = run(value)
            page.assert_not_called()
            ctx.fail_item.assert_called_once()

    def test_only_official_body_and_only_requested_fields(self):
        self.assertEqual(ab.body_url(product(), CODE), BODY)
        with patch.object(ab.sg, 'read_image', return_value=detail_picture()) as image, patch.object(ab, 'layout') as layout:
            ctx, _ = run(CODE+'_BK', ['detail_page'])
            image.assert_called_once_with(ctx, BODY, 32_000_000)
            layout.assert_not_called()
            row = ctx.emit_result.call_args.args[0]
            self.assertNotIn('size', row)
            self.assertEqual([i['src'] for i in soup(row['detail_page']).select('img')], [BODY])

    def test_ambiguous_or_unknown_captions_never_use_option_order(self):
        with Image.open(BytesIO(detail_picture())) as picture:
            options = [dict(color_name='BLACK'), dict(color_name='BLACK'), dict(color_name='BLUE')]
            pairs, _ = ab.layout(picture, options, ab.blocks(picture))
            self.assertEqual([index for index, _ in pairs], [None, None])
        with Image.new('RGB', (860, 5200), 'white') as blank:
            self.assertEqual(ab.layout(blank, options, ab.blocks(blank)), ([], None))

    def test_missing_price_and_unsupported_size_combinations(self):
        doc = product()
        doc.select_one('#span_product_price_custom').string = '0'
        ctx, _ = run(CODE, ['regular_price'], [cards(CODE), doc])
        self.assertIsNone(ctx.emit_result.call_args.args[0]['regular_price'])
        doc.script.decompose()
        ctx, _ = run(CODE, ['size'], [cards(CODE), doc])
        ctx.fail_item.assert_not_called()
        self.assertEqual([c.args[0]['size'] for c in ctx.emit_result.call_args_list], ['', ''])
        self.assertTrue(ctx.log.called)
        ctx, _ = run(CODE, ['price'], [cards(CODE), doc])
        self.assertEqual(ctx.emit_result.call_count, 2)

    def test_incomplete_jpeg_is_retried_before_cropping(self):
        source = detail_picture()
        with patch.object(ab.sg, 'read_image', side_effect=[source[:-8000], source]) as get:
            with ab.read_image(Mock(), BODY) as picture:
                self.assertEqual(picture.size, (860, 8100))
            self.assertEqual(get.call_count, 2)
        with patch.object(ab.sg, 'read_image', return_value=source[:-8000]) as get:
            with self.assertRaises(ab.sg.ProductError):
                ab.read_image(Mock(), BODY)
            self.assertEqual(get.call_count, 3)

    def test_cropped_options_local_review_and_restore(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            selected = ['main_image', 'additional_images', 'detail_page', 'size']
            events = []
            def emit(kind, **data):
                if kind == 'row' and not data['header']:
                    events.append(data)
            headers = BRAND['output_headers']
            ctx = CrawlContext('', path/'raw.xlsx', 0, selected, headers, lambda: None, emit,
                               {'품번': CODE}, 'manual', 'local', path/'images/original')
            with patch.object(ab.sg, 'page', side_effect=[cards(CODE), product()]), \
                    patch.object(ab.sg, 'read_image', return_value=detail_picture()) as get:
                ab.crawl(ctx)
                ctx.finish()
                self.assertEqual(get.call_count, 1)
            items = []
            for i, data in enumerate(events):
                row = preview(headers, data['row'], selected)
                row.update(id=str(i), task_id='0', raw=dict(zip(headers, data['row'])), unmapped=data['unmapped'])
                items.append(row)
            job = helpers.HybridMappingTests().job(folder, items)
            job.id = 'a'*32
            job.selected = selected
            job.brand = BRAND
            view = color_mapping.snapshot(job)
            group = view['groups'][0]
            self.assertTrue(group['complete'])
            self.assertEqual(len(group['colors']), 2)
            black = group['colors'][0]
            self.assertEqual(black['color_code'], 'BK')
            shots = local_images.ordered_images(group, black['id'])
            self.assertEqual(len(shots), 2)
            with Image.open(path/shots[0]['asset_path']) as front:
                self.assertLess(front.getpixel((430,430))[0], 50)
            reject = photo_exclusion.photo_key(group, shots[0])
            with patch.object(detail_information, 'ocr_lines', side_effect=AssertionError('known chart')), \
                    patch.object(detail_information, 'source_text_sections', return_value={'size': [], 'notice': []}):
                photo_exclusion.save(job, dict(expected_revision=0, excluded_ids=[reject]))
                saved = color_mapping.read_state(job)
                export = path/saved['file_export']['folder']
                self.assertEqual((export/'대표이미지'/f'{CODE}_BK.jpg').read_bytes(),
                                 (path/shots[1]['asset_path']).read_bytes())
                with Image.open(export/'상세이미지'/f'{CODE}_detail.jpg') as detail:
                    r, g, b = detail.getpixel((430, detail.height-150))
                    self.assertGreater(g, r+b)
                photo_exclusion.save(job, dict(expected_revision=saved['revision'], excluded_ids=[]))
                restored = path/color_mapping.read_state(job)['file_export']['folder']
                self.assertEqual((restored/'대표이미지'/f'{CODE}_BK.jpg').read_bytes(),
                                 (path/shots[0]['asset_path']).read_bytes())
