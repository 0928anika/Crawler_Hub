"""레노마수영복(renomaswim.net, Cafe24) — 2026-12-22 실사이트 상품 페이지·검색 결과 fixture.

RN-LS2H581: 색상마다 별도 상품(15321 BK / 15322 DG / 15323 DN), 상품마다 색상 옵션 1개 → 자동 완료.
"""
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_cafe24_kids_brands import Cafe24KidsBrands, shot  # noqa: E402
from test_oberon_brands import ROOT  # noqa: E402

SITE = 'https://renomaswim.net'
FIX = ROOT / 'tests' / 'fixtures' / 'renomaswim_official'
DETAIL = 'https://www.renomaswim.co.kr/shop_image/renomaswim/'


def routes_and_images():
    routes = {SITE + '/product/search.html?keyword=RN-LS2H581': (FIX / 'search_RN-LS2H581.html').read_text(encoding='utf-8'),
              SITE + '/product/search.html?keyword=RO-RE2C001': (FIX / 'search_RO-RE2C001.html').read_text(encoding='utf-8')}
    images, seed = {}, 10
    for no in ('15321', '15322', '15323'):
        text = (FIX / (no + '.html')).read_text(encoding='utf-8')
        routes[SITE + '/product/detail.html?product_no=' + no] = text
        for url in sorted(set(re.findall(r'(?:https?:)?//renomaswim\.net/web/product/(?:extra/)?big/[^"\'\s]+\.jpg|/web/product/(?:extra/)?big/[^"\'\s]+\.jpg', text))):
            full = url if url.startswith('http') else ('https:' + url if url.startswith('//') else SITE + url)
            images[full] = shot(seed); seed += 1
        for url in sorted(set(re.findall(r'https?://www\.renomaswim\.co\.kr/shop_image/renomaswim/[^"\'\s]+\.jpg', text))):
            url = url.replace('http://', 'https://')
            stem = url.rsplit('/', 1)[-1][:-4]
            images[url] = shot(seed, (850, 10) if '_' not in stem else (850, 2400)); seed += 1  # RN-…-BK.jpg = 850x10 여백
    return routes, images


class Renomaswim(Cafe24KidsBrands):
    def test_base_code_collects_three_colour_products(self):
        routes, images = routes_and_images()
        rows, failures, error, fetched = self.run_crawl('renomaswim_official', 'RN-LS2H581', routes, images)
        self.assertIsNone(error, failures)
        self.assertEqual(sorted((r['품번'], r['색상명'], r['색상코드'], r['공식 상품코드']) for r in rows),
                         sorted([('RN-LS2H581', '블랙', 'BK', 'RN-LS2H581-BK'), ('RN-LS2H581', '다크그레이', 'DG', 'RN-LS2H581-DG'),
                                 ('RN-LS2H581', '다크그린', 'DN', 'RN-LS2H581-DN')]))
        self.assertTrue(all(r['_unmapped'] is None for r in rows))  # 한 상품 한 색상 → 자동 완료
        bk = next(r for r in rows if r['색상코드'] == 'BK')
        self.assertEqual(bk['상품명'], '여성 홀로그램 U백 반신수영복')
        self.assertEqual(bk['사이즈'], '85,90,95,100,105')
        self.assertIn('100:0', bk['색상별 사이즈 재고'])
        self.assertTrue(bk['대표이미지'].startswith(SITE + '/web/product/big/'))
        self.assertEqual(len(bk['추가이미지'].split(',')), 5)
        self.assertTrue(all('/web/product/extra/big/' in u for u in bk['추가이미지'].split(',')))
        detail = bk['상세페이지 HTML']
        self.assertIn(DETAIL + 'RN-LS2H581-BK_1.jpg', detail)
        self.assertNotIn(DETAIL + 'RN-LS2H581-BK.jpg"', detail)  # 850x10 여백
        self.assertNotIn('/common/', detail)
        self.assertNotIn('RN-LS2H581-DG', detail)
        self.assertIsInstance(bk['판매가'], int)

    def test_colour_code_and_no_hyphen_input(self):
        routes, images = routes_and_images()
        rows, failures, error, fetched = self.run_crawl('renomaswim_official', 'rnls2h581 dn', routes, images)
        self.assertIsNone(error, failures)
        self.assertEqual([r['색상코드'] for r in rows], ['DN'])
        self.assertIn(SITE + '/product/search.html?keyword=RN-LS2H581', fetched)

    def test_registered(self):
        meta = json.loads((ROOT / 'brands' / 'renomaswim_official.json').read_text(encoding='utf-8'))
        self.assertEqual((meta['id'], meta['mapping_mode']), ('renomaswim_official', 'manual'))


for name in [n for n in vars(Cafe24KidsBrands) if n.startswith('test_')]:
    if name not in vars(Renomaswim):
        setattr(Renomaswim, name, None)
del Cafe24KidsBrands

if __name__ == '__main__':
    unittest.main()
