"""베네통키즈(benettonmall.com 키즈관 O) — 2026-12-07 사용자 제공 실페이지 QAMT16661 NY(004002000000068033)."""
import io
import json
import sys
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
from PIL import Image  # noqa: E402
import benetton_kids_official as b  # noqa: E402

PAGE = (ROOT / 'tests/fixtures/benetton_kids/004002000000068033.html').read_bytes()
SEARCH = {'count': 3, 'result': [{'productcode': p, 'prodcode': 'QAMT16661', 'colorcode': c, 'shop_div_code': 'O'}
                                 for p, c in [('004002000000068033', 'NY'), ('004002000000068013', 'OT'), ('004002000000068004', 'GN')]]}


def image(url, **kw):
    out = io.BytesIO()
    Image.new('RGB', (1000, 1000), (zlib.crc32(url.encode()) & 255, 40, 40)).save(out, 'JPEG')
    return dict(status='accessible', data=out.getvalue(), width=1000, height=1000, format='JPEG', reasons=[], warnings=[], url=url, final_url=url)


# 2026-12-08 실조회 /layout/bootstrap 일부(004 = KIDS)
TREE = [('004000000000', 'KIDS'), ('004001000000', 'TOPS'), ('004001006000', '티셔츠 '), ('004005000000', 'KNIT'), ('004005001000', '풀오버')]


class Ctx:
    def __init__(self, code='QAMT16661'):
        self.product_code, self.rows, self.fails, self.logs = code, [], [], []

    def enabled(self, key): return True
    def checkpoint(self): pass
    def stage(self, *a): pass
    def log(self, m, level='INFO'): self.logs.append(m)
    def fail_item(self, m): self.fails.append(m)
    def emit_result(self, r): self.rows.append(r)


class BenettonKidsTests(unittest.TestCase):
    def run_crawl(self, search=SEARCH, code='QAMT16661'):
        b.CATEGORY_TREE = None
        calls = []

        def fetch(ctx, url, payload=None):
            calls.append((url, payload))
            if url.endswith('/layout/bootstrap'):
                return json.dumps({'category': {'result': [{'cate_code': c, 'code_name': n, 'shop_div_code': 'B'} for c, n in TREE]}}).encode()
            if url.endswith('/search/product'):
                return json.dumps(search).encode()
            if url.endswith('068033'):
                return PAGE
            # 다른 색상 링크(.colorlist-set)도 따라감 — 여기선 다른 품번 페이지로 응답해 건너뛰게 함
            return PAGE.replace(b'"prodcode":"QAMT16661"', b'"prodcode":"OTHER0000"')
        ctx = Ctx(code)
        with patch.object(b, 'fetch', side_effect=fetch), patch.object(b, 'check_public_image', side_effect=image):
            b.crawl(ctx)
        return ctx, calls

    def test_kids_search_uses_shop_o_and_single_colour_page(self):
        only_ny = dict(SEARCH, count=1, result=SEARCH['result'][:1])
        ctx, calls = self.run_crawl(only_ny)
        self.assertEqual({k: calls[0][1][k] for k in ('shopcode', 'brand', 'keywd')}, {'shopcode': 'O', 'brand': 'O', 'keywd': 'QAMT16661'})
        self.assertTrue(any(u.endswith('068013') for u, _ in calls) and any(u.endswith('068004') for u, _ in calls))
        row = ctx.rows[0]
        self.assertEqual((row['product_code'], row['product_name'], row['color'], row['color_code'], row['size'], row['price'], row['regular_price'], row['category']),
                         ('QAMT16661', '스트릿 플리스 후디', '네이비', 'NY', '110,120,130,140,150,160', 48300, 69000, 'KIDS > TOPS > 티셔츠'))  # 상품 c_category 기준(categoryName 변수 아님)
        self.assertTrue(row['main_image'].endswith('/PARTS/KO/26F/QAMT16661NY_PB_E0.jpg'))
        for text in ('상품정보 제공 고시', '더수인터내셔날', '실측사이즈', '가슴둘레', '112.4', 'QAMT16661NY_PM_D4.jpg'):
            self.assertIn(text, row['detail_page'])

    def test_adult_benetton_rows_are_ignored(self):
        adult = {'count': 1, 'result': [{'productcode': '004002000000068033', 'prodcode': 'QAMT16661', 'colorcode': 'NY', 'shop_div_code': 'B'}]}
        with self.assertRaisesRegex(ValueError, '검색 결과 없음'):
            self.run_crawl(adult)

    def test_page_from_another_shop_is_rejected(self):
        page = PAGE.replace(b'"shop_div_code":"O"', b'"shop_div_code":"B"')
        with patch.object(b, 'fetch', return_value=page):
            with self.assertRaisesRegex(ValueError, '베네통키즈 상품이 아닙니다'):
                b.product(Ctx(), '004002000000068033', 'QAMT16661')


if __name__ == '__main__':
    unittest.main()
