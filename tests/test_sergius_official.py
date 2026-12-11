"""세르지오(sergius.kr, Cafe24) 오프라인 검사 — 2026-12-10 실사이트 구조(브라우저 확인)를 본뜬 fixture."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_cafe24_kids_brands import CDN, Cafe24KidsBrands, page, search_page, shot  # noqa: E402
from test_oberon_brands import ROOT  # noqa: E402

SITE = 'https://sergius.kr'


def product(no, name, color, seed, routes, images):
    big, small = CDN + 'product/big/20261003/m' + no + '.jpg', CDN + 'product/small/20261003/a' + no + '.jpg'
    detail = [SITE + '/SkinImg/img/ico_close.png', CDN + 'upload/NNEditor/20261003/d' + no + '.jpg', CDN + 'upload/NNEditor/20261003/s' + no + '.jpg']
    html = page(name, [(color, s) for s in ('95', '100', '105')], [big, small], detail,
                og=SITE + '/images/og-image.jpg', price='39,200원', custom='98,000원')
    spec = ('<section class="csd-section"><div class="csd-s-heading-2">SPECIFICATION</div><div class="csd-spec-table">'
            + ''.join('<div class="csd-spec-item"><span class="csd-spec-label">' + k + '</span> <span class="csd-spec-value">' + v + '</span></div>'
                      for k, v in (('모델명', name.split()[-1]), ('색상', color), ('소재', '겉감 - 폴리 100%'), ('원산지', '서울특별시 구로구'))) + '</div></section>')
    routes[SITE + '/product/detail.html?product_no=' + no] = html.replace('</div></div></body>', spec + '</div></div></body>')
    images.update({big: shot(seed, (576, 1024)), small: shot(seed + 1, (576, 1024)),           # small만 있음(big 없음)
                   detail[1]: shot(seed + 2, (1080, 1920)), detail[2]: shot(seed + 3, (1080, 4000))})  # 통이미지는 사진 탈락


class Sergius(Cafe24KidsBrands):
    def test_same_code_colour_products_are_automatic(self):
        routes, images = {SITE + '/product/search.html?keyword=SJKURM1D7305': search_page(
            '/product/세르지오-기모셔츠-sjkurm1d7305/124/category/60/display/1/', '/product/세르지오-기모셔츠-sjkurm1d7305/125/category/60/display/1/')}, {}
        product('124', '세르지오 기모셔츠 SJKURM1D7305', 'GREY', 40, routes, images)
        product('125', '세르지오 기모셔츠 SJKURM1D7305', 'NAVY', 50, routes, images)
        rows, failures, error, _ = self.run_crawl('sergius_official', 'SJKURM1D7305', routes, images)
        self.assertIsNone(error, failures)
        self.assertEqual([(r['품번'], r['색상명'], r['색상코드'], r['상품명']) for r in rows],
                         [('SJKURM1D7305', 'GREY', '', '기모셔츠'), ('SJKURM1D7305', 'NAVY', '', '기모셔츠')])
        self.assertTrue(all(r['_unmapped'] is None for r in rows))
        row = rows[0]
        self.assertEqual(row['대표이미지'], CDN + 'product/big/20261003/m124.jpg')
        self.assertEqual(row['추가이미지'].split(','), [CDN + 'product/small/20261003/a124.jpg'] + [CDN + 'upload/NNEditor/20261003/d124.jpg'] * 4)
        self.assertIn('s124.jpg', row['상세페이지 HTML'])
        self.assertNotIn('ico_close', row['상세페이지 HTML'])
        self.assertIn('겉감 - 폴리 100%', row['상세페이지 HTML'])  # SPECIFICATION 표
        self.assertIn('서울특별시 구로구', row['상세페이지 HTML'])
        self.assertEqual((row['판매가'], row['정상가']), (39200, 98000))

    def suffix_routes(self):
        routes, images = {SITE + '/product/search.html?keyword=SJPURM1D8506': search_page(
            '/product/세르지오-스웨이드-무스탕-sjpurm1d8506dbr/154/category/1/display/1/', '/product/세르지오-스웨이드-무스탕-sjpurm1d8506bl/149/category/1/display/1/')}, {}
        product('154', '세르지오 스웨이드 무스탕 SJPURM1D8506DBR', 'DARK BROWN', 60, routes, images)
        product('149', '세르지오 스웨이드 무스탕 SJPURM1D8506BL', 'BLACK', 70, routes, images)
        return routes, images

    def test_base_code_collects_suffix_colours(self):
        routes, images = self.suffix_routes()
        rows, failures, error, _ = self.run_crawl('sergius_official', 'SJPURM1D8506', routes, images)
        self.assertIsNone(error, failures)
        self.assertEqual([(r['품번'], r['색상명'], r['색상코드'], r['공식 상품코드']) for r in rows],
                         [('SJPURM1D8506', 'DARK BROWN', 'DBR', 'SJPURM1D8506DBR'), ('SJPURM1D8506', 'BLACK', 'BL', 'SJPURM1D8506BL')])

    def test_suffix_code_searches_base_and_keeps_one_colour(self):
        routes, images = self.suffix_routes()
        rows, failures, error, fetched = self.run_crawl('sergius_official', 'SJPURM1D8506BL', routes, images)
        self.assertIsNone(error, failures)
        self.assertEqual([r['색상명'] for r in rows], ['BLACK'])
        self.assertIn(SITE + '/product/search.html?keyword=SJPURM1D8506', fetched)

    def test_registered_as_hybrid(self):
        meta = json.loads((ROOT / 'brands' / 'sergius_official.json').read_text(encoding='utf-8'))
        self.assertEqual((meta['id'], meta['mapping_mode'], meta['hybrid_mapping']), ('sergius_official', 'manual', True))


# 부모 클래스의 다른 브랜드 테스트는 여기서 다시 돌리지 않음
for name in [n for n in vars(Cafe24KidsBrands) if n.startswith('test_')]:
    if name not in vars(Sergius):
        setattr(Sergius, name, None)
del Cafe24KidsBrands

if __name__ == '__main__':
    unittest.main()
