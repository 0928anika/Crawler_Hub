"""Offline coverage of the seller tiers and real Datum detail formats."""
import html
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from bs4 import BeautifulSoup
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
import datum_eland_studio as datum
from registry import get_brand
from storage import parse_input


CODE = 'DATJ25WE2'
STORE = 'LV20025261'
OTHER = 'LV20025346'


def link(number, vendor):
    return f'{datum.SITE}/i/item?itemNo={number}&lowerVendNo={vendor}'


def ctx(vendor=None, fields=('main_image', 'size', 'detail_page')):
    c = Mock(product_code=CODE, eland_vendor_no=vendor, metadata_only='main_image' not in fields)
    c.enabled.side_effect = fields.__contains__
    return c


def product(number='2502721554', vendor='CN003556', model=CODE, files=()):
    main = dict(itemNo=number, lowerVendNo=vendor, brandNo='1690000196', modelNo=model,
                itemName=f'데이텀 편애 슬림 부츠컷 데님 {model}_NC청주점',
                itemImage=[dict(imageDcode=kind, imagePath=f'{vendor}/{i}.jpg')
                           for i, kind in enumerate(('150', '170'))])
    body = ''.join(f'<img src="{html.escape(url)}">' for url in files)
    return dict(itemMain=main, itemDesc={'itemDescdocumentCon': html.escape(body)}), link(number, vendor)


def mock_image(ctx, url, cache):
    return 'JPEG', 900, 900, False, url, '', OTHER in url and url.endswith('1.jpg')


class DatumTests(unittest.TestCase):
    def test_job_form_optional_exception(self):
        b = get_brand('datum_eland_studio')
        self.assertTrue(b['photo_exclusion'] and b['eland_vendor_input'])
        self.assertEqual(parse_input(dict(codes=CODE), b), (['품번'], [[CODE]]))
        headers, rows = parse_input(dict(codes=CODE, eland_vendor_no=' lowerVendNo=lv20025261 '), b)
        self.assertEqual(dict(zip(headers, rows[0]))['이랜드몰 예외 판매자번호'], STORE)

    def test_official_precedes_even_an_exempt_seller(self):
        c = ctx(STORE)
        official = product()
        with patch.object(datum, 'product', return_value=official) as fetch:
            self.assertEqual(datum.select_products(c, [link('2', STORE), official[1]], CODE), [official])
            fetch.assert_called_once_with(c, official[1], CODE)
        with patch.object(datum, 'product', side_effect=datum.CrawlError('timeout')):
            with self.assertRaisesRegex(datum.CrawlError, 'timeout'):
                datum.select_products(c, [link('2', STORE), official[1]], CODE)

    def test_fuzzy_official_does_not_block_exact_store_and_wrong_brand_is_rejected(self):
        c = ctx()
        data = {url: doc for doc, url in (product(model=CODE + '1'), product('2', STORE), product('3', OTHER))}
        data[link('3', OTHER)]['itemMain']['brandNo'] = '999'

        def page(_, url):
            script = 'const itemDetailJson = ' + json.dumps({'itemDetail': data[url]})
            return BeautifulSoup('<script>' + script + ';</script>', 'html.parser'), url

        with patch.object(datum, 'page', side_effect=page):
            result = datum.select_products(c, list(data), CODE)
        self.assertEqual([url for _, url in result], [link('2', STORE)])

    def test_exception_is_exact_and_keeps_banner_size_checks(self):
        main = product('2', STORE)[0]['itemMain']
        main['itemImage'].append(dict(imageDcode='030', imageName='배송 배너', imagePath='x.jpg'))
        with patch.object(datum, 'image_info', side_effect=mock_image):
            self.assertEqual(len(datum.gallery(ctx(STORE), main, {})), 2)
            self.assertFalse(datum.gallery(ctx(), main, {}))
            self.assertFalse(datum.gallery(ctx(STORE + '1'), main, {}))
            self.assertEqual(len(datum.gallery(ctx(STORE), product()[0]['itemMain'], {})), 2)
        with patch.object(datum, 'image_info', return_value=('JPEG', 100, 100, False, 'x', '', False)):
            self.assertFalse(datum.gallery(ctx(STORE), main, {}))

    def test_collects_exempt_and_normal_studio_with_a_single_detail(self):
        c = ctx(STORE)
        items = [product('1', STORE), product('2', OTHER)]
        options = [([dict(color_name='NAVY', color_code='78', size='26,28')], []),
                   ([dict(color_name='BLUE', color_code='60', size='28,30')], [])]
        with patch.object(datum, 'resolve', return_value=(CODE, items)), \
                patch.object(datum, 'image_info', side_effect=mock_image), \
                patch.object(datum, 'read_options', side_effect=options), \
                patch.object(datum, 'detail', return_value='body') as detail:
            datum.crawl(c)
        detail.assert_called_once()
        calls = c.emit_unmapped.call_args_list
        self.assertEqual(len(calls), 3)
        self.assertTrue(calls[-1].args[2].endswith(OTHER + '/1.jpg'))
        self.assertEqual([color['size'] for color in calls[0].args[1]], ['26,28', '28,30'])
        self.assertEqual(calls[0].args[0]['product_name'], '편애 슬림 부츠컷 데님')
        self.assertTrue(all(call.kwargs['shared_detail_html'] == 'body' for call in calls))

    def test_detail_preserves_real_asset_and_size_but_not_announcements(self):
        base = 'https://img-studio.elandmall.com/Winstudio/'
        photo = 'https://image.queenit.kr/resized/product/asset/v1/upload/product.jpg?type=big&res=2x'
        size = base + 'WO-SIZE.jpg'
        doc, _ = product(files=[base + 'DA-BANNER.jpg', photo, size, photo, 'https://item.elandrs.com/help.jpg'])
        doc['itemDesc']['itemAnnounceList'] = [dict(itemAnnounceCon='<img src="https://item.elandrs.com/help.jpg">')]
        with patch.object(datum, 'detail_image', return_value=Image.new('RGB', (800, 800))):
            body = datum.detail(ctx(), doc, CODE)
        self.assertEqual([img['src'] for img in BeautifulSoup(body, 'html.parser').select('img')], [photo, size])

    def test_only_complete_color_grid_and_accessible_crops(self):
        photo = 'https://image.queenit.kr/resized/product/asset/v1/upload/' + 'a' * 32 + '.jpg?type=big&res=2x'
        doc, _ = product(files=[photo])
        image = Image.new('RGB', (800, 2280), 'white')
        draw = ImageDraw.Draw(image)
        for y in (186, 807):
            for x in (147, 485):
                draw.ellipse((x, y, x + 166, y + 460), fill='navy')
        draw.rectangle((0, 1481, 799, 2279), fill='gray')
        self.assertFalse(datum.lineup_boxes(image, 3))
        checked = dict(status='accessible', format='JPEG', width=600, height=600, data=b'crop')
        with patch.object(datum, 'detail_image', return_value=image), \
                patch.object(datum, 'check_public_image', return_value=checked):
            urls = [url for url, _ in datum.lineup_photos(ctx(), doc, CODE, 4)]
        self.assertEqual(len(set(urls)), 4)
        self.assertTrue(all(len(url) <= 200 and url.endswith('&precrop') for url in urls))

    def test_metadata_only_no_photos_or_display_option(self):
        doc, url = product()
        c = ctx(fields=('price',))
        c.product_code = url + '&pageId=123'
        options = [dict(itemOptionName=label, sellPrice=31920, itemOptionTcode='10')
                   for label in ('62 LIGHT BLUE', 'AA 대표칼라')]
        with patch.object(datum, 'product', return_value=(doc, url)), \
                patch.object(datum, 'options', return_value=options), patch.object(datum, 'gallery') as gallery:
            datum.crawl(c)
        gallery.assert_not_called()
        record, colors = c.emit_metadata.call_args.args
        self.assertEqual((record['price'], record['product_code']), (31920, CODE))
        self.assertEqual(colors, [dict(color_code='62', color_name='LIGHT BLUE')])


if __name__ == '__main__':
    unittest.main()
