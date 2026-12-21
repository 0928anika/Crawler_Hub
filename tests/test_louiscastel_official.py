"""Offline fixtures for the two official Louis Castel detail layouts."""
import json
import sys
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

from bs4 import BeautifulSoup
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
import louiscastel_official as lc


LINK = lc.SITE + '/product/detail.html?product_no=4535'
SLIDES = '''
<div class="slide" data-name="네이비">
  <img src="/thumb1/CLFSW942N_thumb1.jpg"><img src="/thumb3/CLFSW942N_thumb3.jpg">
</div>
<div class="slide" data-name="블랙"><img src="/thumb1/CLFSW942B_thumb1.jpg"></div>
'''


def ctx_for(query, *fields):
    ctx = Mock(product_code=query, metadata_only=not {'main_image', 'additional_images'}.intersection(fields))
    ctx.enabled.side_effect = fields.__contains__
    return ctx


def product(slides='', hidden=False):
    stock = {
        str(i): dict(option_name_original=['색상', '패션의류/잡화 사이즈'],
                     option_value_orginal=[name, size], is_display='F' if hidden else display)
        for i, (name, size, display) in enumerate([
            ('블랙', '090', 'T'), ('블랙', '095', 'F'), ('네이비', '090', 'T'), ('네이비', '095', 'T')])
    }
    encoded = json.dumps(json.dumps(stock))[1:-1]
    return BeautifulSoup(f'''
        <meta property="product:productId" content="4535">
        <meta property="og:image" content="/main.jpg">
        <meta property="product:sale_price:amount" content="49000">
        <div class="infoArea"><div class="code">CLFSW942</div>
          <table><tr rel="상품명"><td>여성 시그니처 닥스훈트 스웨터</td></tr></table>
          <span id="span_product_price_custom">199,000원</span>
        </div>
        <script>var option_stock_data = '{encoded}';</script>
        <div id="prdDetail"><img src="/lc_logo_none.png">{slides}
          <img src="/CLFSW942.jpg"><img src="/delivery.jpg"></div>
        <img src="/related.jpg">''', 'html.parser')


def image(data):
    return dict(status='accessible', data=data, width=840, height=840, format='JPEG')


class LouisCastelTests(unittest.TestCase):
    def test_exact_search_metadata_and_visible_sizes(self):
        search = BeautifulSoup('''<div class="xans-search-result">
          <div id="anchorBoxId_123"><li rel="자체상품코드"><span class="m_item">CLFSW942X</span></li></div>
          <div id="anchorBoxId_4535"><li rel="자체상품코드"><span class="m_item">CLFSW942</span></li></div>
          </div>''', 'html.parser')
        ctx = ctx_for('clfsw942', 'price', 'regular_price', 'size')
        with patch.object(lc, 'page', side_effect=[search, product()]) as page, \
                patch.object(lc, 'check_public_image') as check:
            lc.crawl(ctx)
        check.assert_not_called()
        self.assertEqual(page.call_args.args[1], LINK)
        record, colors = ctx.emit_metadata.call_args.args
        self.assertEqual((record['price'], record['regular_price']), (49000, 199000))
        self.assertEqual([c['size'] for c in colors], ['090', '090,095'])
        self.assertNotIn('detail_page', record)

    def test_link_and_named_slides(self):
        ctx = ctx_for(LINK + '&cate_no=1&display_group=2', 'main_image', 'additional_images', 'detail_page')
        with patch.object(lc, 'page', return_value=product(SLIDES)) as page, \
                patch.object(lc, 'check_public_image', side_effect=lambda url, **kw: image(url.encode())):
            lc.crawl(ctx)
        page.assert_called_once_with(ctx, LINK)
        ctx.emit_unmapped.assert_not_called()
        black, navy = [c.args[0] for c in ctx.emit_result.call_args_list]
        self.assertEqual(black['color_code'], 'B')
        self.assertTrue(black['main_image'].endswith('B_thumb1.jpg'))
        self.assertEqual(navy['color_code'], 'N')
        self.assertTrue(navy['main_image'].endswith('N_thumb1.jpg'))
        self.assertEqual(navy['additional_images'].split(','), [lc.SITE + '/thumb3/CLFSW942N_thumb3.jpg'] * 5)
        self.assertIn('/CLFSW942.jpg', black['detail_page'])
        self.assertNotRegex(black['detail_page'], 'delivery|related|lc_logo')

    def test_old_sheet_crops_and_manual_palette(self):
        sheet = Image.new('RGB', (1000, 5000), 'white')
        draw = ImageDraw.Draw(sheet)
        for left in [200, 550]:
            draw.ellipse((left, 300, left + 250, 680), fill='navy')
        draw.rectangle((150, 920, 850, 1170), fill='gray')
        buf = BytesIO()
        sheet.save(buf, format='PNG')
        data = buf.getvalue()
        self.assertEqual(len(lc.garment_boxes(data)), 2)
        ctx = ctx_for(LINK, 'main_image', 'detail_page', 'size')

        def fetch(url, **kw):
            return image(data if url.endswith('/CLFSW942.jpg') else url.encode())

        with patch.object(lc, 'page', return_value=product()), patch.object(lc, 'check_public_image', fetch):
            lc.crawl(ctx)
        calls = ctx.emit_unmapped.call_args_list
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0].args[2], lc.SITE + '/main.jpg')
        for call in calls[1:]:
            self.assertIsNone(call.kwargs['mapped_color'])
            self.assertIn('&precrop', call.args[2])
            self.assertLessEqual(len(call.args[2]), 200)
            self.assertIn('/CLFSW942.jpg', call.kwargs['shared_detail_html'])
            self.assertEqual(call.args[1][1]['size'], '090,095')

    def test_incomplete_slides_preserve_known_colors(self):
        ctx = ctx_for(LINK, 'main_image')
        with patch.object(lc, 'page', return_value=product(SLIDES.split('</div>')[0] + '</div>')), \
                patch.object(lc, 'check_public_image', side_effect=lambda url, **kw: image(url.encode())):
            lc.crawl(ctx)
        candidates = ctx.emit_unmapped.call_args_list
        self.assertEqual(candidates[0].kwargs['mapped_color']['color_name'], '네이비')
        self.assertIsNone(candidates[-1].kwargs['mapped_color'])
        ctx.emit_result.assert_not_called()

    def test_no_visible_options_use_named_slides_without_hidden_sizes(self):
        ctx = ctx_for(LINK, 'size', 'price')
        with patch.object(lc, 'page', return_value=product(SLIDES, hidden=True)):
            lc.crawl(ctx)
        colors = ctx.emit_metadata.call_args.args[1]
        self.assertEqual([(c['color_name'], c['size']) for c in colors], [('네이비', ''), ('블랙', '')])

    def test_foreign_url_and_mismatched_product_are_rejected(self):
        ctx = ctx_for('https://example.org/product/detail.html?product_no=4535', 'price')
        with patch.object(lc, 'page') as page:
            lc.crawl(ctx)
            page.assert_not_called()
        ctx.fail_item.assert_called_once()
        with patch.object(lc, 'page', return_value=product()):
            with self.assertRaises(lc.ProductError):
                lc.product(ctx, LINK.replace('4535', '12'))


if __name__ == '__main__':
    unittest.main()
