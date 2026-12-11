from pathlib import Path
import sys
import unittest
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]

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
