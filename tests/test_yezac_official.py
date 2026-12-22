"""예작 공식몰의 신상품과 이월 셔츠 구조를 축약한 오프라인 검사."""
import gzip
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
import automatic_photo_review as review
import detail_information
import yezac_official as y


def context(query, *keys):
    ctx = Mock(product_code=query)
    ctx.enabled.side_effect = keys.__contains__
    return ctx


def soup(source):
    return BeautifulSoup(source, 'html.parser')


def listing(*numbers):
    cards = ''.join(f'<div class="item_cont"><span class="item_brand">YEZAC</span>'
                    f'<a href="../goods/goods_view.php?goodsNo={n}">셔츠</a></div>' for n in numbers)
    return soup('<div class="goods_list_cont">' + cards + '</div>')


def product(number='1000013715', style='YJFWUA755', code='NY', name='네이비'):
    other = '1000013738' if number == '1000013715' else '1000013715'
    src = f'https://hyungji1.hgodo.com/YEZAC/2026/{style}_{code}/{style}{code}'
    return soup(f'''
        <meta property="og:url" content="{y.SITE}/goods/goods_view.php?goodsNo={number}">
        <div class="location_wrap">
          <span class="location_tit">긴팔셔츠</span><span class="location_tit">드레스셔츠</span>
        </div>
        <form id="frmView">
          <input name="brandCd" value="002"><input name="set_goods_price" value="244300">
          <input name="set_goods_fixedPrice" value="349000.00"><input name="set_coupon_dc_price" value="99999">
          <div class="item_detail_tit">
            <div class="prd_brand"><a>YEZAC</a></div>
            <div class="prd_name"><h3>[예작][이지케어] 코듀로이 슬림핏 셔츠 {name}</h3></div>
            <div class="prd_id">{style}{code}</div>
          </div>
          <dd class="color_select_wrap">
            <input name="color" id="c{other}" value="다른 색상">
            <input checked name="color" id="c{number}" value="{name}">
          </dd>
          <select name="optionSnoInput">
            <option value="">사이즈 선택</option><option alt="{name}:095" value="12">095</option>
            <option value="13" disabled>100 [품절]</option>
          </select>
        </form>
        <div class="item_photo_info_sec">
          <span class="img_photo_big"><img src="{src}_B.jpg"></span>
          <span class="img_photo_big"><img data-lazy="{src}_C.jpg"></span>
          <span class="img_photo_big"><img src="{src}_D.jpg"></span>
          <span class="img_photo_big"><img src="https://hyungji1.hgodo.com/YJFWUA755GR_B.jpg"></span>
        </div>
        <div id="detail">
          <div class="image-manual"><img src="{src}_B.jpg"><img src="{src}_C.jpg"><img src="{src}_D.jpg">
          <img src="/banner/event.jpg"></div>
          <div class="goods_size"><img src="{src}_1.jpg"></div>
          <div class="goods_info"><div class="accordion_cont"><ul>
            <li><span class="infotit">제품 소재</span><em>면 100%</em></li>
            <li><span class="infotit">색상</span><em>{name}</em></li>
            <li><span class="infotit">제조사</span><em>형지I&amp;C</em></li>
          </ul></div></div>
          <div class="delivery">배송안내<img src="/shipping.jpg"></div>
        </div><div class="recommend"><img src="/other.jpg"></div>''')


def image(url, **kwargs):
    size = (800, 400) if url.endswith('_1.jpg') else (1000, 1500)
    buf = BytesIO()
    Image.new('RGB', size, 'white' if url.endswith('_B.jpg') else 'grey').save(buf, 'JPEG')
    return dict(status='accessible', data=buf.getvalue(), width=size[0], height=size[1])


class YezacTests(unittest.TestCase):
    def test_registered_and_examples(self):
        meta = json.loads(Path(y.__file__).with_suffix('.json').read_bytes())
        self.assertEqual(meta['code_hash'], hashlib.sha256(Path(y.__file__).read_bytes()).hexdigest())
        self.assertEqual(meta['name'], '예작')
        self.assertEqual(meta['additional_image_count'], 5)
        self.assertTrue(meta['official_color_codes'] and meta['photo_exclusion'])
        for example in meta['guide']['examples']:
            self.assertRegex(example, meta['guide']['pattern'])
        for bad in meta['guide']['invalid_examples']:
            self.assertIsNone(re.fullmatch(meta['guide']['pattern'], bad))

    def test_base_includes_checked_sibling_even_if_search_card_missing(self):
        ctx = context('yjfwua755', 'size', 'category', 'price', 'regular_price')
        with patch.object(y, 'page', side_effect=[listing('1000013715'), product(),
                          product('1000013738', code='GR', name='그린')]), \
             patch.object(y, 'check_public_image') as check:
            y.crawl(ctx)
        check.assert_not_called()
        ctx.fail_item.assert_not_called()
        rows = [c.args[0] for c in ctx.emit_result.call_args_list]
        self.assertEqual([(r['color_name'], r['color_code']) for r in rows], [('네이비', 'NY'), ('그린', 'GR')])
        self.assertNotEqual(rows[0]['product_url'], rows[1]['product_url'])
        self.assertEqual(rows[0]['product_name'], '[이지케어] 코듀로이 슬림핏 셔츠')
        self.assertEqual(rows[0]['size'], '095,100')
        self.assertEqual(rows[0]['category'], '긴팔셔츠 > 드레스셔츠')
        self.assertEqual((rows[0]['price'], rows[0]['regular_price']), (244300, 349000))

    def test_color_suffix_and_missing_color(self):
        for query in ['YJFWUA755_NY', 'YJFWUA755NY', 'yjfwua755-ny']:
            ctx = context(query)
            with patch.object(y, 'page', side_effect=[listing('1000013738', '1000013715'),
                              product('1000013738', code='GR', name='그린'), product()]):
                y.crawl(ctx)
            ctx.emit_result.assert_called_once()
            self.assertEqual(ctx.emit_result.call_args.args[0]['color_code'], 'NY')
        ctx = context('YJFWUA755WH')
        with patch.object(y, 'page', side_effect=[listing('1000013715'), product()]):
            y.crawl(ctx)
        ctx.emit_result.assert_not_called()
        self.assertIn('색상코드 없음', ctx.fail_item.call_args.args[0])

    def test_cross_brand_and_wrong_style_are_not_emitted(self):
        doc = product()
        doc.select_one('.prd_brand a').string = 'BON'
        ctx = context(y.SITE + '/goods/goods_view.php?goodsNo=1000013715')
        with patch.object(y, 'page', return_value=doc):
            y.crawl(ctx)
        ctx.emit_result.assert_not_called()
        self.assertIn('예작 공식 상품이 아닙니다', ctx.fail_item.call_args.args[0])
        ctx = context('YJESUS534')
        with patch.object(y, 'page', side_effect=[listing('1000013715'), product()]):
            y.crawl(ctx)
        ctx.emit_result.assert_not_called()
        self.assertIn('일치하는 예작 품번 없음', ctx.fail_item.call_args.args[0])

    def test_empty_response_and_zero_results_are_distinct(self):
        for source, error in [('<strong class="search_text_result">검색결과 0개</strong>', '검색 결과 없음'),
                              ('<html>ERROR</html>', '영역 확인 실패')]:
            ctx = context('YJFWUA755')
            with patch.object(y, 'page', return_value=soup(source)):
                y.crawl(ctx)
            self.assertIn(error, ctx.fail_item.call_args.args[0])

    def test_gallery_size_chart_notice_and_review(self):
        ctx = context('YJFWUA755NY', 'main_image', 'additional_images', 'detail_page')
        with patch.object(y, 'page', side_effect=[listing('1000013715'), product()]), \
             patch.object(y, 'check_public_image', side_effect=image) as check:
            y.crawl(ctx)
        ctx.fail_item.assert_not_called()
        row = ctx.emit_result.call_args.args[0]
        self.assertEqual(check.call_count, 4)
        self.assertTrue(row['main_image'].endswith('_B.jpg'))
        self.assertEqual(row['additional_images'].split(','), [row['main_image'].replace('_B.', '_C.')] * 5)
        markup = row['detail_page']
        self.assertIn('형지I&amp;C', markup)
        self.assertNotRegex(markup, '배송안내|other.jpg|YJFWUA755GR|event.jpg|shipping.jpg')
        self.assertEqual(len(soup(markup).select('img[alt="사이즈표"]')), 1)
        self.assertEqual(len(review.body_image_urls(markup, row['product_url'])), 3)
        self.assertTrue(detail_information.text_sections(markup)['notice'])

    def test_link_single_color_and_fallback_notice(self):
        ctx = context('https://hy-zin.com/goods/goods_view.php?goodsNo=1000013715&src=abc', 'size')
        doc = product()
        doc.select_one('input[checked]')['value'] = ''
        with patch.object(y, 'page', return_value=doc) as fetch:
            y.crawl(ctx)
        fetch.assert_called_once_with(ctx, y.SITE + '/goods/goods_view.php?goodsNo=1000013715')
        row = ctx.emit_result.call_args.args[0]
        self.assertEqual(row['color'], '네이비')
        self.assertNotIn('main_image', row)
        self.assertNotIn('price', row)
        self.assertNotIn('regular_price', row)

    def test_no_fake_color_or_price_or_empty_notice(self):
        doc = product()
        doc.select_one('input[checked]')['value'] = ''
        doc.select_one('[name=set_goods_fixedPrice]')['value'] = '0'
        for value in doc.select('.goods_info em'):
            value.string = '상세페이지 참조'
        ctx = context('YJFWUA755NY', 'regular_price', 'detail_page')
        with patch.object(y, 'page', side_effect=[listing('1000013715'), doc]), \
             patch.object(y, 'check_public_image', side_effect=image):
            y.crawl(ctx)
        row = ctx.emit_result.call_args.args[0]
        self.assertNotIn('price', row)
        self.assertIsNone(row['regular_price'])
        self.assertEqual((row['color'], row['color_name']), ('NY', ''))
        self.assertNotIn('table', row['detail_page'])
        self.assertIn('사이즈표', row['detail_page'])
        ctx.fail_item.assert_not_called()

    def test_missing_main_uses_valid_extra_and_skips_unrequested_chart(self):
        ctx = context('YJFWUA755NY', 'main_image', 'additional_images', 'price')
        def download(url, **kwargs):
            if url.endswith('_B.jpg'):
                return dict(status='inaccessible', reasons=['HTTP 404'])
            return image(url)
        with patch.object(y, 'page', side_effect=[listing('1000013715'), product()]), \
             patch.object(y, 'check_public_image', side_effect=download) as check:
            y.crawl(ctx)
        row = ctx.emit_result.call_args.args[0]
        self.assertEqual(row['price'], 244300)
        self.assertNotIn('regular_price', row)
        self.assertTrue(row['main_image'].endswith('_C.jpg'))
        self.assertEqual(row['additional_images'].split(','), [row['main_image']] * 5)
        self.assertEqual(check.call_count, 3)
        self.assertNotIn('detail_page', row)

    def test_legacy_file_names_and_missing_size_chart(self):
        doc = product()
        doc.select_one('.goods_size img')['src'] = ''
        doc.select_one('.image-manual img')['src'] = '//hyungji.hgodo.com/image/yezac/YJFWUA755_NY_B.jpg'
        ctx = context('YJFWUA755_NY', 'detail_page')
        with patch.object(y, 'page', side_effect=[listing('1000013715'), doc]), \
             patch.object(y, 'check_public_image', side_effect=image):
            y.crawl(ctx)
        ctx.fail_item.assert_not_called()
        row = ctx.emit_result.call_args.args[0]
        self.assertIn('https://hyungji.hgodo.com/image/yezac/YJFWUA755_NY_B.jpg', row['detail_page'])
        self.assertNotIn('사이즈표', row['detail_page'])
        self.assertNotIn('main_image', row)

    def test_gzip_without_content_encoding(self):
        url = y.SITE + '/goods/goods_view.php?goodsNo=1000013715'
        response = Mock()
        response.geturl.return_value = url
        response.read.return_value = gzip.compress(str(product()).encode())
        with patch.object(y, 'urlopen') as request:
            request.return_value.__enter__.return_value = response
            doc = y.page(context(url), url)
        self.assertEqual(y.identity(doc, '1000013715'), ('YJFWUA755', 'NY'))


if __name__ == '__main__':
    unittest.main()
