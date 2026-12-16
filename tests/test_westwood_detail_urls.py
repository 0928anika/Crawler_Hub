from pathlib import Path
import sys
import unittest
import io
import json
import tempfile
from contextlib import ExitStack
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]

import westwood_official_nomodel as westwood
from crawler_sdk import CrawlContext
from local_images import crop_url
from detail_store import excel_detail
from westwood_official_nomodel import detail_html


class WestwoodDetailTests(unittest.TestCase):
    def test_excel_keeps_the_original_regions_and_spacing(self):
        source = 'https://example.com/original.jpg?v=2&style=ABC'
        regions = dict(color_gallery=[0, 120, 780, 4420], product_details=[0, 5500, 780, 6400],
                       product_info_size=[0, 7000, 780, 7500])
        exported, overflow = excel_detail(detail_html(source, regions))
        self.assertFalse(overflow)
        soup = BeautifulSoup(exported, 'html.parser')
        bounds = []
        for image in soup.find_all('img'):
            query = parse_qs(urlsplit(image['src']).query)
            self.assertEqual(query['url'], [source])
            bounds.append(tuple(int(query[k][0]) for k in ('cx', 'cy', 'cw', 'ch')))
        self.assertEqual(bounds, [(0, 120, 780, 3000), (0, 3120, 780, 1300),
                                  (0, 5500, 780, 900), (0, 7000, 780, 500)])
        self.assertEqual(len(soup.select('div[style="height:24px"]')), 2)

    def test_short_params_preserve_signed_source_and_jpeg_output_options(self):
        source = 'https://origin.example/a%20b.jpg?key=a+b%2F,c&style=09'
        box = (145, 286, 636, 1023)
        for fmt in ('JPEG', 'PNG', 'WEBP', None):
            with self.subTest(fmt=fmt):
                url = crop_url(source, box, square=796, source_format=fmt)
                query = parse_qs(urlsplit(url).query, keep_blank_values=True)
                self.assertEqual(query['url'], [source])
                self.assertNotIn(',', url)
                self.assertEqual([query[k][0] for k in ('cx','cy','cw','ch')], ['145','286','491','737'])
                self.assertEqual([query[k][0] for k in ('q','w','h','cbg')], ['95','796','796','fff'])
                self.assertIn('precrop', query)
                self.assertNotIn('we', query)
                if fmt == 'JPEG':
                    self.assertNotIn('output', query)
                    self.assertNotIn('bg', query)
                else:
                    self.assertEqual((query['output'], query['bg']), (['jpg'], ['fff']))

    def test_detail_omits_only_individual_images_over_200(self):
        prefix = 'https://example.com/'
        first_box = (0, 100, 780, 1100)
        source = prefix + 'a' * (200 - len(crop_url(prefix, first_box, source_format='JPEG')))
        regions = dict(first=first_box, second=(0, 1000, 780, 2000))
        markup = detail_html(source, regions, source_format='JPEG')
        urls = [img['src'] for img in BeautifulSoup(markup, 'html.parser').select('img')]
        self.assertEqual(urls, [crop_url(source, first_box, source_format='JPEG')])
        self.assertEqual(len(urls[0]), 200)
        self.assertNotIn('height:24px', markup)

    def test_shorter_mirror_survives_before_review_and_mapping(self):
        code = 'WO3MTJW211'
        product = 'https://westwoodmall.co.kr/product/' + code
        prefix = 'https://cdn.example.com/'
        long_url = prefix + 'x' * 190 + '/' + code + '.jpg'
        short_url = prefix + code + '.jpg'
        source = io.BytesIO()
        Image.new('RGB', (800, 1000), 'white').save(source, 'JPEG')
        meta = json.loads((ROOT/'brands/westwood_official_nomodel.json').read_text(encoding='utf8'))
        data = dict(product_name='재킷', original_name='재킷', product_url=product,
                    colors=[dict(color_name='BLACK', color_code='09')], sources=[long_url, short_url])
        groups = [dict(header_box=[0,0,800,20], header_text='BLACK', photos=[(100,100,700,850)])]
        with tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
            for name, value in [('find_products', [product]), ('request', source.getvalue()), ('parse_product', data),
                                ('collect_optional', {}), ('segment_strip', (groups, 850)), ('recognize_headers', []),
                                ('detail_regions_for', {'gallery':(0,0,800,850)})]:
                stack.enter_context(patch.object(westwood, name, return_value=value))
            events = []
            ctx = CrawlContext('unused', Path(folder)/'results.xlsx', 0, ['main_image','detail_page'],
                               meta['output_headers'], lambda: None, lambda kind, **data: events.append((kind,data)),
                               input_item={'품번':code}, mapping_mode='manual', image_mode='url')
            westwood.crawl(ctx)
            ctx.finish()
        rows = [event for kind,event in events if kind == 'row' and not event['header']]
        self.assertEqual(len(rows), 1)
        self.assertEqual(parse_qs(urlsplit(rows[0]['unmapped']['image_url']).query)['url'], [short_url])
        self.assertLessEqual(len(rows[0]['unmapped']['image_url']), 200)
        query=parse_qs(urlsplit(rows[0]['unmapped']['image_url']).query)
        self.assertEqual((query['w'],query['h'],query['fit'],query['cbg']),(['1000'],['1000'],['contain'],['fff']))
        self.assertNotIn(long_url, str(rows))
        self.assertIn(short_url, rows[0]['unmapped']['shared_detail_html'])
