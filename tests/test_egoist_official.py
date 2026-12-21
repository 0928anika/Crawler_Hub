import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bs4 import BeautifulSoup
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]

import egoist_official as ego
from crawler_sdk import CrawlContext
from registry import get_brand


CODE = 'ES4TD007'
LINK = 'https://www.theamall.com/goods/detail?gno=271425&cate=139'
BODY = '/data/external/ego/s4/ES4TD007/detailer/model_wearing_01_part01.jpg'
EDITOR = '/data/editor/202611/abc.jpg'
SEARCH = """<script>let totalPage = '1';</script>
<li class="item"><a href="../goods/detail?gno=271425&cate=146" data-page-type="SEARCH"
 data-goods-no="271425"><span class="brand">EGOIST</span></a></li>"""
AREA = """<div class="js-detailer-size-area"><img src="/img/sizeChart/V8.jpg">
<p>실측사이즈는 측정 방법에 따라 오차가 발생될 수 있습니다.</p>
<img src="/img/wash/606.bmp"></div>"""


def model():
    content = ''.join(f'<img src="{url}">' for url in
                      [ego.CAMPAIGN, EDITOR + '\r\n', BODY, BODY, '/data/event/banner.jpg',
                       'https://wrong.invalid' + EDITOR, '/data/external/pla/s4/other.jpg'])
    return dict(
        var=dict(goodsNo=271425),
        contentsmap=dict(BRANDIDX=1, BRANDNAME='EGOIST', GOODSCODE=CODE, GOODSNAME='[재인착용][전략]사가폭스 페미닌 롱 구스점퍼 ' + CODE,
                         IMGB='cover.jpg', CONTENT=content, CONTENTDELIVERY='<img src="/data/editor/202610/abc2.jpg">'),
        goodsOptionList=[dict(optionname='색상', optionitems='BLACK,IVORY'), dict(optionname='사이즈', optionitems='55,66')],
        goodsPrice=dict(SALEPRICE=589000, RETAILPRICE=899000, FINALPRICE=490000),
        goodsSizeList=[dict(SIZETITLE='55', SIZETITLENAMELIST=['총장', '화장'], SIZE1='106.6', SIZE2='83.8')],
        goodsNotifyList=[dict(notifyname='제품소재', notifydata='솜털 80% & 깃털 20%')],
        goodsImageList=[dict(imgpath='/data/tgoods/271425/', imgfname=f'{n}.jpg', goodsno=271425) for n in range(2)])


def image(value):
    with io.BytesIO() as stream:
        Image.new('RGB', (800, 800), value).save(stream, format='JPEG')
        return dict(status='accessible', data=stream.getvalue(), width=800, height=800, format='JPEG')


class EgoistTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / 'result.xlsx'
        self.info = model()
        self.brand = get_brand('egoist_official')
        self.rows = []

    def emit(self, kind, **data):
        if kind == 'row' and not data['header']:
            self.rows.append(data)

    def fetch(self, ctx, path, form=None):
        if path == '/goods/search?cate=1&sword=ES4TD007':
            return SEARCH
        if path == '/goods/detail?gno=271425&cate=139':
            return '<script>var model = ' + json.dumps(self.info) + ';</script>' + AREA
        self.assertEqual(path, '/common/ajax/optionItem_ajax')
        if 'stockCode' not in form:
            return json.dumps(dict(list=[
                dict(value='1:101:색상:BLACK:0', stockCode='101', price=589000, quantity=1),
                dict(value='1:102:색상:IVORY:0', stockCode='102', price=589000, quantity=0)]))
        sizes = ['55', '66'] if form['stockCode'] == '101' else ['55']
        return json.dumps(dict(list=[dict(value=f'2:201:사이즈:{s}:0') for s in sizes]))

    def context(self, selected):
        ctx = CrawlContext('unused', self.file, 0, selected, self.brand['output_headers'], lambda: None,
                           self.emit, input_item={'품번': CODE.lower()}, mapping_mode=self.brand['mapping_mode'])
        ctx.configure_collection(ROOT / 'brands' / self.brand['script'])
        return ctx

    def test_registry_and_actual_sdk_contract(self):
        self.assertTrue(self.brand['available'])
        self.assertTrue(self.brand['photo_exclusion'])
        self.assertEqual(self.brand['display_name'], '에고이스트 (공식 홈페이지)')
        ctx = self.context(['main_image', 'additional_images', 'price', 'regular_price', 'size', 'detail_page'])
        def get_photo(url, **kwargs):
            return image('white' if url.endswith('/1.jpg') else 'black')
        with patch.object(ego, 'fetch', side_effect=self.fetch), patch.object(ego, 'check_public_image', side_effect=get_photo):
            ego.crawl(ctx)
            ctx.finish()
        self.assertEqual(len(self.rows), 2)
        self.assertTrue(self.file.is_file())
        first = self.rows[0]
        row = dict(zip(ctx.headers, first['row']))
        self.assertEqual(row['상품 링크'], LINK)
        self.assertEqual(row['상품명'], '사가폭스 페미닌 롱 구스점퍼')
        self.assertEqual((row['판매가'], row['정상가']), (589000, 899000))
        self.assertEqual(row['대표이미지'], ego.CDN + '/data/goods/cover.jpg')
        self.assertIsNone(row['사이즈'])
        colors = first['unmapped']['colors']
        self.assertEqual([(c['color_name'], c['color_code'], c['size']) for c in colors],
                         [('BLACK', '', '55,66'), ('IVORY', '', '55')])
        self.assertEqual(first['unmapped']['shared_detail_html'], row['상세페이지 HTML'])

    def test_body_order_size_and_notice_exclude_campaign_delivery_and_duplicates(self):
        html = ego.detail(self.info, AREA)
        doc = BeautifulSoup(html, 'html.parser')
        self.assertEqual([n['src'] for n in doc.select('img')], [ego.CDN + EDITOR, ego.CDN + BODY, ego.SITE + '/img/sizeChart/V8.jpg'])
        self.assertIn('106.6', doc.get_text())
        self.assertIn('솜털 80% & 깃털 20%', doc.get_text())
        self.assertEqual(len(doc.select('table')), 2)

    def test_existing_size_chart_is_not_duplicated(self):
        self.info['contentsmap']['CONTENT'] += '<img src="/data/external/ego/y6/EY6KG963/detailer/size_01.jpg" alt="size-chart">'
        html = ego.detail(self.info, AREA)
        self.assertIn('size_01.jpg', html)
        self.assertNotIn('실측사이즈', html)
        self.assertNotIn('V8.jpg', html)
        self.assertIn('상품정보고시', html)

    def test_detail_never_returns_only_tables(self):
        self.info['contentsmap']['CONTENT'] = '<img src="/data/external/ego/y6/other/size_01.jpg">'
        with self.assertRaisesRegex(ego.CrawlError, '본문 이미지'):
            ego.detail(self.info, AREA)

    def test_independent_prices_and_no_gallery_or_size_requests(self):
        for selected, prices in [(['price'], (589000, None)), (['regular_price'], (None, 899000)),
                                 (['price', 'regular_price'], (589000, 899000)), ([], (None, None))]:
            with self.subTest(selected=selected):
                self.rows.clear()
                ctx = self.context(selected)
                with patch.object(ego, 'fetch', side_effect=self.fetch) as fetch, patch.object(ego, 'gallery') as gallery:
                    ego.crawl(ctx)
                    ctx.finish()
                    self.assertEqual(fetch.call_count, 2)
                    gallery.assert_not_called()
                self.assertEqual(len(self.rows), 2)
                row = dict(zip(ctx.headers, self.rows[0]['row']))
                self.assertEqual((row['판매가'], row['정상가']), prices)
        self.info['goodsPrice']['RETAILPRICE'] = 0
        ctx = self.context(['regular_price'])
        with patch.object(ego, 'fetch', side_effect=self.fetch):
            ego.crawl(ctx)
            ctx.finish()
        self.assertIsNone(dict(zip(ctx.headers, self.rows[-1]['row']))['정상가'])

    def test_only_exact_brand_code_and_goods_number(self):
        for key, invalid in [('BRANDIDX', 3), ('BRANDNAME', 'PLASTIC ISLAND'), ('GOODSCODE', CODE + 'A')]:
            self.info = model()
            self.info['contentsmap'][key] = invalid
            with patch.object(ego, 'fetch', side_effect=self.fetch), self.assertRaisesRegex(ego.CrawlError, '정확히'):
                ego.crawl(self.context(['price']))
        self.info = model()
        self.info['var']['goodsNo'] = 123
        with patch.object(ego, 'fetch', side_effect=self.fetch), self.assertRaisesRegex(ego.CrawlError, '정확히'):
            ego.crawl(self.context(['price']))
        with patch.object(ego, 'fetch', return_value=SEARCH.replace("'1'", "'0'")) as fetch, self.assertRaisesRegex(ego.CrawlError, '검색 결과 없음'):
            ego.crawl(self.context(['price']))
        self.assertEqual(fetch.call_count, 1)

    def test_retry_reset_only_and_keep_verified_photos(self):
        ctx = self.context(['main_image'])
        url = ego.CDN + '/data/goods/cover.jpg'
        with patch.object(ego, 'check_public_image', side_effect=[
                dict(status='unknown', reasons=['WinError 10054']), image('black')]) as get:
            self.assertTrue(ego.check_photo(ctx, url)[0])
            self.assertEqual(get.call_count, 2)
        with patch.object(ego, 'check_public_image', return_value=dict(status='inaccessible', reasons=['HTTP 404'])) as get:
            self.assertIsNone(ego.check_photo(ctx, url)[0])
            self.assertEqual(get.call_count, 1)


if __name__ == '__main__':
    unittest.main()
