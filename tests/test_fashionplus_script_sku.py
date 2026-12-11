import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bs4 import BeautifulSoup
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
import fashionplus_item as crawler
from crawler_sdk import CrawlContext

FIX = ROOT / 'tests/fixtures/fashionplus_item'
CASES = {'445254825': '772956_YAFWBS846_ELC', '433330281': '772956_YAFSHD404_ELC'}


def product(number):
    return BeautifulSoup((FIX / (number + '-soldout.html')).read_text('utf-8'), 'html.parser')


class FashionplusScriptSkuTests(unittest.TestCase):
    def test_real_soldout_parent_ids_use_their_id_bound_script_skus(self):
        for number, sku in CASES.items():
            with self.subTest(number=number):
                record = crawler.product_info(product(number), number)
                self.assertEqual(record['product_code'], sku)
                self.assertEqual(record['상위품목ID'], number)

    def test_script_sku_for_another_product_is_never_adopted(self):
        number = '445254825'
        source = str(product(number)).replace('goodsId: 445254825', 'goodsId: 999999999')
        with self.assertRaisesRegex(crawler.CollectionError, 'SKU'):
            crawler.product_info(BeautifulSoup(source, 'html.parser'), number)

    def test_conflicting_script_and_json_ld_skus_fail(self):
        number = '445254825'
        source = product(number)
        source.append(BeautifulSoup('<script type="application/ld+json">' + json.dumps({'@type': 'Product', 'sku': 'DIFFERENT_SKU', 'mpn': number}) + '</script>', 'html.parser'))
        with self.assertRaisesRegex(crawler.CollectionError, '불일치'):
            crawler.product_info(source, number)

    def test_conflicting_id_bound_script_skus_fail(self):
        number = '445254825'
        source = product(number)
        source.append(BeautifulSoup('<script>var other = {goodsNo: "DIFFERENT_SKU", goodsId: 445254825};</script>', 'html.parser'))
        with self.assertRaisesRegex(crawler.CollectionError, '불일치'):
            crawler.product_info(source, number)

    def test_child_reference_can_validate_the_declared_parent_id(self):
        source = product('445254825')
        source.select_one('meta[property="og:url"]')['content'] = crawler.BASE + '/goods/detail/445254826'
        record = crawler.product_info(source, '445254826', sku_reference='445254825')
        self.assertEqual(record['product_code'], CASES['445254825'])

    def test_title_and_gallery_filenames_are_not_sku_fallbacks(self):
        source = product('445254825')
        for node in source.select('script'):
            node.decompose()
        with self.assertRaisesRegex(crawler.CollectionError, 'SKU'):
            crawler.product_info(source, '445254825')

    def test_empty_soldout_options_keep_photo_candidates_and_detail_in_excel(self):
        meta = json.loads((ROOT / 'brands/fashionplus_item.json').read_text('utf-8'))
        for number, sku in CASES.items():
            with self.subTest(number=number), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / 'result.xlsx'
                events = []
                ctx = CrawlContext(path, path, 0, ['main_image', 'additional_images', 'detail_page', 'size', 'price', 'regular_price'],
                                   meta['output_headers'], lambda: None, lambda kind, **data: events.append(dict(kind=kind, **data)),
                                   {'품번': number}, mapping_mode='manual')
                body = BeautifulSoup('<div class="m_prodetail-desc"><div class="mm_pinchzoom-wrapper"><p>원래 상품 설명</p><img src="https://images.example/body.jpg"></div></div>', 'html.parser')
                with patch.object(crawler, 'soup_get', side_effect=[product(number), body]), \
                     patch.object(crawler, 'fetch', return_value=b'[{"_isBundle":false,"options":[]}]'), \
                     patch.object(crawler, 'gallery', return_value=['https://images.example/main.jpg']), \
                     patch.object(crawler, 'detail_candidates', return_value=[]), \
                     patch.object(crawler, 'image_info', return_value={'width': 1000, 'height': 1000}):
                    crawler.crawl(ctx)
                    ctx.finish()
                book = load_workbook(path, read_only=True, data_only=True)
                rows = list(book['결과'].values)
                book.close()
                self.assertEqual(len(rows), 2)
                result = dict(zip(rows[0], rows[1]))
                self.assertEqual(result['품번'], sku)
                self.assertEqual(result['상위품목ID'], number)
                self.assertEqual(result['색상'], '옵션 미표시')
                self.assertIsNone(result['사이즈'])
                self.assertIsNone(result['판매가'])
                candidate = next(e['unmapped'] for e in events if e['kind'] == 'row' and e.get('unmapped'))
                self.assertEqual(candidate['image_url'], result['대표이미지'])
                self.assertEqual(BeautifulSoup(candidate['shared_detail_html'], 'html.parser').get_text(), BeautifulSoup(result['상세페이지 HTML'], 'html.parser').get_text())
                self.assertEqual([i['src'] for i in BeautifulSoup(candidate['shared_detail_html'], 'html.parser').select('img')], [i['src'] for i in BeautifulSoup(result['상세페이지 HTML'], 'html.parser').select('img')])
                self.assertIn('원래 상품 설명', result['상세페이지 HTML'])
                self.assertTrue(any(e['kind'] == 'log' and e.get('level') == 'WARNING' and '옵션' in e.get('message', '') for e in events))


if __name__ == '__main__':
    unittest.main()
