"""Offline checks of the ZISHEN site layout, SKU routing and optional fields."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
import zishen_official as z


def soup(markup):
    return BeautifulSoup(markup, 'html.parser')


def product(code='MG', color='멜란지 그레이'):
    sku = 'LOKTQA01_' + code
    stock = {size: dict(option_name_original=['Color', 'Size'],
                        option_value_orginal=[code + '/' + color, size],
                        is_display='F' if size == 'HIDDEN' else 'T')
             for size in ('00S', '00M', 'HIDDEN')}
    data = json.dumps(json.dumps(stock))[1:-1]
    return soup(f'''
        <p id="detail_ma_product_code">{sku}</p>
        <div class="infoArea"><table><tr class="product_name_css">
        <td>[장희령 PICK] 데일리 울 라운드넥 풀오버 니트</td></tr></table></div>
        <script>var option_stock_data = '{data}';</script>
        <span id="span_product_price_text">49,000원</span>
        <span id="span_product_price_sale">39,000원</span>
        <span id="span_product_price_custom">79,000원</span>
        <meta property="og:image" content="//zishen.com/web/product/big/{sku}.jpg">
        <div class="imgArea"><img class="ThumbImage" src="/web/product/small/copy.jpg">
        <img class="ThumbImage" src="//image.wivismall.com/{sku}_M2.jpg">
        <img class="ThumbImage" src="//image.wivismall.com/OTHER123_BL_M2.jpg"></div>''')


def context(code, *fields):
    ctx = Mock(product_code=code)
    ctx.enabled.side_effect = fields.__contains__
    return ctx


RESULTS = '''
    <p class="noData displaynone">검색결과가 없습니다.</p>
    <div id="search-result-product">
      <li id="anchorBoxId_5342"><img alt="니트 LOKTQA01_MG"></li>
      <li id="anchorBoxId_5343"><img alt="니트 LOKTQA01_RE"></li>
      <li id="anchorBoxId_0001"><img alt="니트 LOKTQA011_IV"></li>
    </div>
    <li id="anchorBoxId_0002"><img alt="기타"></li>'''


class ZishenTests(unittest.TestCase):
    def test_exact_style_collects_all_colors_and_no_image_requests_for_prices(self):
        ctx = context('loktqa01', 'price', 'regular_price', 'size')
        with patch.object(z, 'page', side_effect=[soup(RESULTS), product(), product('RE', '레드')]), \
             patch.object(z, 'check_public_image') as check:
            z.crawl(ctx)
        check.assert_not_called()
        ctx.fail_item.assert_not_called()
        records = [c.args[0] for c in ctx.emit_result.call_args_list]
        self.assertEqual([(r['color_code'], r['color_name']) for r in records],
                         [('MG', '멜란지 그레이'), ('RE', '레드')])
        self.assertEqual(records[0]['product_name'], '데일리 울 라운드넥 풀오버 니트')
        for row in records:
            self.assertEqual((row['price'], row['regular_price'], row['size']), (39000, 79000, '00S,00M'))
            self.assertFalse({'main_image', 'additional_images', 'detail_page'} & row.keys())

    def test_extra_length_option_is_reported(self):
        # 2026-12-30 LOPTQA12_DG(5307): Color × Size × 디자인
        doc = product()
        doc.select_one('.infoArea').append(soup('<ul option_title="디자인"><li option_value="기본">기본</li><li option_value="롱 (+4cm)">롱 (+4cm)</li></ul>'))
        ctx = context('LOKTQA01_MG', 'size')
        with patch.object(z, 'page', side_effect=[soup(RESULTS), doc]):
            z.crawl(ctx)
        self.assertEqual(ctx.emit_result.call_args.args[0]['size'], '00S,00M')
        self.assertTrue(any('디자인' in c.args[0] and '롱 (+4cm)' in c.args[0] for c in ctx.log.call_args_list))

    def test_color_and_direct_link_preserve_only_the_matching_gallery(self):
        link = z.product_url('5342') + '&cate_no=748&display_group=1'
        for code, pages in [('LOKTQA01_mg', [soup(RESULTS), product()]), (link, [product()])]:
            ctx = context(code, 'main_image', 'additional_images')
            with patch.object(z, 'page', side_effect=pages) as get, \
                 patch.object(z, 'verify', side_effect=lambda ctx, url, sku: (url, '')):
                z.crawl(ctx)
            self.assertEqual(get.call_count, len(pages))
            ctx.emit_result.assert_called_once()
            row = ctx.emit_result.call_args.args[0]
            self.assertEqual(row['product_url'], z.product_url('5342'))
            self.assertTrue(row['main_image'].endswith('/big/LOKTQA01_MG.jpg'))
            self.assertEqual(row['additional_images'].split(','),
                             ['https://image.wivismall.com/LOKTQA01_MG_M2.jpg'] * 5)
            self.assertNotIn('price', row)
            self.assertNotIn('regular_price', row)

    def test_body_preserves_size_and_disclosure_without_common_banners_or_duplicate_table(self):
        doc = soup('''<div id="prdDetail"><div id="wivis_detail">
          <img src="/FITSHEN_NOTICE.jpg"><img src="/BRAND_S001.JPG">
          <img src="/washimages/wash.jpg">
          <img data-original="/LOKTQA01_MG_01.jpg"><img src="/LOKTQA01_MG_01.jpg">
          <img src="/LOKTQA01_SIZE_01.jpg"><img src="/LOKTQA01_SIZE_02.jpg">
          <img src="/NEWSIZE/knit.jpg">
          <table><tr><th>사이즈</th><th>총기장</th></tr><tr><td>S</td><td>61</td></tr></table>
          <table><tr><th>제품소재</th><td>울 100%</td></tr><tr><th>제조국</th><td>한국</td></tr></table>
          </div><img src="/unrelated.jpg"></div>''')
        body = soup(z.detail_html(doc))
        self.assertEqual([node['src'].split('/')[-1] for node in body.select('img')],
                         ['LOKTQA01_MG_01.jpg', 'LOKTQA01_SIZE_01.jpg', 'LOKTQA01_SIZE_02.jpg'])
        self.assertIn('울 100%', body.get_text())
        self.assertNotIn('총기장', body.get_text())
        for image in doc.select('img[src*="_SIZE_"]'):
            image.decompose()
        fallback = z.detail_html(doc)
        self.assertLess(fallback.index('/NEWSIZE/knit.jpg'), fallback.index('총기장'))
        self.assertIn('울 100%', fallback)

    def test_distinct_error_reasons_and_foreign_url_rejected(self):
        for code, response, reason in [
            ('STYLE', '<script>alert("검색결과가 없습니다.");</script>', '일치 상품 미조회'),
            ('STYLE', '<html></html>', '검색 응답'),
            ('https://example.org/product/detail.html?product_no=5342', '', '공식 상품 링크')
        ]:
            ctx = context(code, 'price')
            with patch.object(z, 'page', return_value=soup(response)) as request:
                z.crawl(ctx)
            if not response:
                request.assert_not_called()
            ctx.emit_result.assert_not_called()
            ctx.fail_item.assert_called_once()
            self.assertIn(reason, ctx.fail_item.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
