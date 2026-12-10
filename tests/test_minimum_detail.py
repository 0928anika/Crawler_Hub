"""미니멈 상세: MZ 라인 상세 본문(EZ_studio/품번.jpg)과 하단 Product Information(dd/dl) — 2026-12-10 실사이트 MZCAWJ8080 구조."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_oberon_brands import load  # noqa: E402
from bs4 import BeautifulSoup  # noqa: E402

PAGE = '''<div id="prdDetail"><div class="cont"><center><br><img style="margin-bottom: 50px;" ec-data-src="https://minimum.speedgabia.com/{img}" border="0"></center>
<img ec-data-src="https://minimum.speedgabia.com/M1D/intro_26DA_01.jpg"><img ec-data-src="https://minimum.speedgabia.com/EZ_studio/detail_notice.jpg">
<div class="product_info"><h3>Product Information</h3>
<li><div><dd>상품코드</dd><dl> MZCAWJ8080</dl></div><div><dd>색상</dd><dl>블랙</dl></div></li>
<li><div><dd>사이즈(CM)</dd><dl> (55사이즈) 어깨너비37.5 가슴너비45.4<br>(66사이즈) 어깨너비39 가슴너비48.4</dl></div></li>
<li><div><dd>소재(혼용률%표시)</dd><dl>겉감 : 폴리에스터100% 안감: 폴리에스터100% </dl></div><div><dd>제조국</dd><dl>대한민국</dl></div></li>
<li><div><dd>제조년월</dd><dl>2025.07 <dl></dl></dl></div></li></div></div></div>'''


class MinimumDetail(unittest.TestCase):
    def parts(self, img):
        module = load('minimum_official')
        doc = BeautifulSoup(PAGE.format(img=img), 'html.parser')
        return module.detail_parts(None, doc, 'https://minimummall.com/product/detail.html?product_no=13267', img.rsplit('/', 1)[-1].split('.')[0])

    def test_ez_studio_product_detail_is_kept(self):
        images, pairs, _ = self.parts('EZ_studio/MZCAWJ8080.jpg')
        self.assertEqual(images, ['https://minimum.speedgabia.com/EZ_studio/MZCAWJ8080.jpg'])  # intro·detail_notice 제외

    def test_regular_line_detail_still_kept(self):
        images, _, _ = self.parts('M1D/M1DAWJ0730.jpg')
        self.assertEqual(images, ['https://minimum.speedgabia.com/M1D/M1DAWJ0730.jpg'])

    def test_product_information_becomes_notice(self):
        _, pairs, _ = self.parts('EZ_studio/MZCAWJ8080.jpg')
        info = dict(pairs)
        self.assertEqual(info['색상'], '블랙')
        self.assertEqual(info['제조국'], '대한민국')
        self.assertIn('폴리에스터100%', info['소재(혼용률%표시)'])
        self.assertIn('(66사이즈)', info['사이즈(CM)'])
        self.assertEqual(info['제조년월'], '2025.07')


if __name__ == '__main__':
    unittest.main()
