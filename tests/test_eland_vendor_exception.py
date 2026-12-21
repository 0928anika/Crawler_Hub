"""Optional seller exceptions must stay local to one E-Land product and job."""
import base64
import importlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from openpyxl import Workbook
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
from crawler_sdk import CrawlContext
from registry import get_brand
from storage import parse_input
import anybody_eland_official as anybody
import leviskids_eland_studio as levis

SELLER = 'LV22035605'
STUDIO = ('agabang', 'cheek', 'cindykids', 'clovis', 'happyland', 'izmelbon',
          'littlebren', 'pat', 'roem', 'roemgirls', 'trendcollection', 'usall')


def context(vendor=None):
    return Mock(eland_vendor_no=vendor)


def listing(vendor=SELLER, label=''):
    return dict(lowerVendNo=vendor, itemImage=[
        dict(imageDcode='010', imagePath='/r/image/item/front.jpg', imageName=label),
        dict(imageDcode='030', imagePath='/r/image/item/back.jpg', imageName=label),
        dict(imageDcode='030', imagePath='/r/image/item/banner.jpg', imageName='배송 배너'),
    ])


class ElandVendorTests(unittest.TestCase):
    def test_optional_input_is_per_job_and_not_a_required_excel_field(self):
        brand = get_brand('clovis_eland_studio')
        self.assertTrue(brand['eland_vendor_input'])
        data = dict(codes='TEST1\nTEST2')
        self.assertEqual(parse_input(data, brand), (['품번'], [['TEST1'], ['TEST2']]))
        data['eland_vendor_no'] = ' lowerVendNo=lv22035605 '
        headers, rows = parse_input(data, brand)
        self.assertEqual(rows, [['TEST1', SELLER], ['TEST2', SELLER]])
        with tempfile.TemporaryDirectory() as folder:
            ctx = CrawlContext('input.xlsx', Path(folder) / 'output.xlsx', 0, [], ['품번'],
                               Mock(), Mock(), input_item=dict(zip(headers, rows[0])))
            self.assertEqual(ctx.eland_vendor_no, SELLER)
            self.assertEqual(ctx.product_code, 'TEST1')
        self.assertEqual(parse_input(data, get_brand('tdg_eland_official'))[0], ['품번'])
        with self.assertRaisesRegex(ValueError, '판매자번호'):
            parse_input(dict(data, eland_vendor_no='CN003564,LV22035605'), brand)

    def test_a_spreadsheet_cannot_grant_a_silent_exception(self):
        book = Workbook()
        book.active.append(['이랜드몰 예외 판매자번호', '품번'])
        book.active.append([SELLER, 'TEST'])
        buffer = io.BytesIO()
        book.save(buffer)
        data = dict(file=base64.b64encode(buffer.getvalue()).decode())
        brand = get_brand('leviskids_eland_studio')
        self.assertEqual(parse_input(data, brand)[1], [['TEST', '']])
        data['eland_vendor_no'] = 'CN003564'
        self.assertEqual(parse_input(data, brand)[1], [['TEST', 'CN003564']])

    def test_official_priority_and_fallback_candidates_stay_intact(self):
        ctx = context(SELLER)
        official = anybody.SITE + '/i/item?itemNo=1&lowerVendNo=' + anybody.VENDOR_NO
        vendor = anybody.SITE + '/i/item?itemNo=2&lowerVendNo=' + SELLER
        other = anybody.SITE + '/i/item?itemNo=3&lowerVendNo=LV99999999'
        with patch.object(anybody, 'search_site', return_value=anybody.SearchResults(
                [vendor, official, other], 3, [SELLER, anybody.VENDOR_NO, 'LV99999999'])):
            self.assertEqual(anybody.search(ctx, 'CODE'), [official])
        with patch.object(anybody, 'search_site', return_value=anybody.SearchResults(
                [other, vendor], 2, ['LV99999999', SELLER])):
            self.assertEqual(anybody.search(ctx, 'CODE'), [other, vendor])

    def test_only_matching_seller_can_use_busy_backgrounds_in_gallery(self):
        for brand in STUDIO:
            module = importlib.import_module(brand + '_eland_studio')
            info = ('JPEG', 800, 900, False, 'digest', '', False)
            with self.subTest(brand=brand), patch.object(module, 'image_info', return_value=info):
                self.assertFalse(module.gallery(context(), listing(), {}))
                self.assertFalse(module.gallery(context(SELLER), listing(SELLER + '1'), {}))
                self.assertEqual(len(module.gallery(context(SELLER), listing(), {})), 2)
                with patch.object(module, 'image_info', return_value=('JPEG', 100, 100, False, 'x', '', False)):
                    self.assertFalse(module.gallery(context(SELLER), listing(), {}))

    def test_explicit_seller_photos_still_exclude_banners(self):
        for name in ('tdg_eland_studio', 'ilodilo_eland', 'perimitz_eland',
                     'ncbasic_eland_studio', 'entetee_eland'):
            module = importlib.import_module(name)
            with self.subTest(brand=name), patch.object(module, 'image_info',
                                                        return_value=('JPEG', 800, 900, 'x', False)):
                main = listing(label='매장촬영')
                self.assertFalse(module.gallery(context('LV22035606'), main, {}))
                gallery = module.gallery(context(SELLER), main, {})
                self.assertEqual(len(gallery), 2)
                self.assertTrue(getattr(gallery, 'detail_safe', True))

    def test_levis_seller_host_is_scoped_and_text_panels_are_excluded(self):
        url = 'https://shop-phinf.pstatic.net/example.jpg'
        data = dict(itemMain=listing(), itemDesc=dict(itemDescdocumentCon=f'<img src="{url}">'))
        buffer = io.BytesIO()
        Image.new('RGB', (600, 640)).save(buffer, format='JPEG')
        with patch.object(levis, 'fetch', return_value=buffer.getvalue()) as fetch, \
                patch.object(levis, 'image_words', return_value=''):
            with self.assertRaises(levis.CollectionError):
                levis.body_photos(context('LV22035606'), data, {})
            fetch.assert_not_called()
            self.assertEqual(levis.body_photos(context(SELLER), data, {})[0][0], url)
            with patch.object(levis, 'text_panel', return_value=True):
                self.assertFalse(levis.body_photos(context(SELLER), data, {}))


if __name__ == '__main__':
    unittest.main()
