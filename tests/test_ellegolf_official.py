"""엘르골프(DLM1947) — 2026-12-03 실제 상세 마크업(6M45231)을 추린 fixture로 오프라인 검사."""
import importlib.util
import io
import json
import sys
import unittest
from pathlib import Path
from urllib.parse import parse_qs

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app')]
from PIL import Image  # noqa: E402

PAGE = (ROOT / 'tests/fixtures/ellegolf/6M45231.html').read_text('utf-8')
SEARCH = ('<div class="goods_list_cont"><div class="item_cont"><a href="../goods/goods_view.php?goodsNo=1000023212">x</a></div>'
          '<div class="item_cont"><a href="../goods/goods_view.php?goodsNo=1000099999">x</a></div></div>')
PAT_PAGE = PAGE.replace(' ELLE GOLF </a>', ' PAT </a>')
SIZES = {'블랙(199)': dict(nextOption=['095', '100', '105'], optionViewFl=['y', 'y', 'y']),
         '다크베이지(202)': dict(nextOption=['095', '100', '105'], optionViewFl=['y', 'y', 'n'])}


def jpeg(size):
    buf = io.BytesIO()
    Image.new('RGB', size, (120, 90, 60)).save(buf, 'JPEG')
    return buf.getvalue()


def load():
    spec = importlib.util.spec_from_file_location('ellegolf_test', ROOT / 'brands/ellegolf_official.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Ctx:
    def __init__(self, code, selected=('size', 'price', 'regular_price', 'category', 'main_image', 'additional_images', 'detail_page')):
        self.product_code, self.selected, self.rows, self.failures, self.logs = code, set(selected), [], [], []
    def enabled(self, key): return key in self.selected
    def checkpoint(self): pass
    def stage(self, *_): pass
    def log(self, message, level='INFO'): self.logs.append((level, message))
    def fail_item(self, message): self.failures.append(message)
    def emit_result(self, record): self.rows.append(dict(record))


class ElleGolfTest(unittest.TestCase):
    def setUp(self):
        self.m = load()
        self.posts = []

        def fetch(ctx, url, data=None):
            if data is not None:
                form = parse_qs(data.decode())
                self.posts.append(form['optionVal[]'][0])
                return json.dumps(dict(nextKey='1', **SIZES[form['optionVal[]'][0]])), url
            if 'goods_search.php' in url:
                return SEARCH, url
            return (PAT_PAGE if '1000099999' in url else PAGE), url
        self.m.fetch = fetch
        self.m.check_public_image = lambda url, **kw: dict(status='accessible', data=jpeg((2000, 3000)), reasons=[], url=url)

    def run_crawl(self, code='6M45231', **kw):
        ctx = Ctx(code, **kw)
        self.m.crawl(ctx)
        return ctx

    def test_colours_codes_sizes_images_and_other_brand_skipped(self):
        ctx = self.run_crawl()
        self.assertEqual([(r['color_name'], r['color_code']) for r in ctx.rows], [('블랙', '199'), ('다크베이지', '202')])
        black, beige = ctx.rows
        self.assertEqual((black['size'], beige['size']), ('095,100,105', '095,100'))
        self.assertTrue(black['main_image'].endswith('/img_l/6M45231_199_01.jpg'))
        self.assertTrue(beige['main_image'].endswith('/img_l/6M45231_202_01.jpg'))
        self.assertEqual(len(black['additional_images'].split(',')), 5)
        self.assertEqual((black['price'], black['regular_price'], black['category']), (53400, 178000, '여성'))
        self.assertEqual(black['product_name'], '하운드투스 체크 배색 폴로 티셔츠')
        self.assertTrue(any('ELLE GOLF가 아닌' in m for _, m in ctx.logs))

    def test_detail_has_images_notice_table_and_size_figure_then_table(self):
        detail = self.run_crawl().rows[0]['detail_page']
        self.assertIn('/product/6M45231.jpg', detail)
        self.assertNotIn('K-brand_detail_940', detail)  # 공통 브랜드 띠 제외
        self.assertIn('<h3>상품정보고시</h3>', detail)
        for key, value in (('제조국', '베트남'), ('제조사', '(주)독립문'), ('A/S 책임자', '(주)독립문 080-815-2580'),
                           ('원단정보', 'COLOR : 199, 202 겉감 : 레이온48% + 폴리에스터47% + 폴리우레탄5% 배색 : 폴리에스터97% + 폴리우레탄3%')):
            self.assertIn('>' + key + '</th><td style="border:1px solid #ddd;padding:6px">' + value.replace('&', '&amp;') + '</td>', detail)
        self.assertEqual(detail.count('<h3>상품정보고시</h3>'), 1)
        self.assertLess(detail.index('top_1-3.jpg'), detail.index('<th style="border:1px solid #ddd;padding:4px">사이즈 (인치)</th>'))  # 그림 → 표
        self.assertIn('<td style="border:1px solid #ddd;padding:4px">38.5</td>', detail)
        self.assertIn('(단위 : cm)', detail)
        self.assertNotIn('두께감', detail)  # 원단 특성표 제외

    def test_optional_fields_off(self):
        ctx = self.run_crawl(selected=())
        self.assertEqual(len(ctx.rows), 2)
        self.assertFalse(self.posts)
        self.assertNotIn('detail_page', ctx.rows[0])


if __name__ == '__main__':
    unittest.main()
