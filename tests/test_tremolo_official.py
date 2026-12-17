"""트레몰로(tremoloofficial.com, 세정 Cafe24) 오프라인 검사 — 2026-12-17 실사이트 검색·상품 HTML(#contents + 옵션 재고 스크립트)."""
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
from crawler_sdk import CrawlContext  # noqa: E402
import tremolo_official as m  # noqa: E402

FIX = ROOT / 'tests' / 'fixtures' / 'tremolo'


def jpg(size, seed):
    im = Image.new('RGB', size, ((seed * 37) % 255, (seed * 91) % 255, 120))
    b = io.BytesIO(); im.save(b, 'JPEG'); return b.getvalue()


class Tremolo(unittest.TestCase):
    def run_crawl(self, code):
        fetched = []

        def fetch(ctx, url):
            fetched.append(url)
            q = parse_qs(urlsplit(url).query)
            if 'search.html' in url:
                path = FIX / ('search_' + q['keyword'][0] + '.html')
                return (path.read_text(encoding='utf-8') if path.exists() else '<html><body>검색 결과가 없습니다</body></html>'), url
            path = FIX / ('p' + q['product_no'][0] + '.html')
            if not path.exists():
                raise m.CrawlError('상품 페이지 없음(HTTP 404): ' + url)
            return path.read_text(encoding='utf-8'), url

        def check(url, **kw):
            path = unquote(urlsplit(url).path)
            size = (1000, 1400) if 'sejung' in url else (1200, 1600) if '/extra/' not in path or path.endswith('a.jpg') else (1200, 1200)
            data = jpg(size, sum(map(ord, url)))
            return dict(status='accessible', data=data, reasons=[], url=url, final_url=url, warnings=[], width=size[0], height=size[1], format='JPEG')
        m.fetch, m.check_public_image = fetch, check
        meta = json.loads((ROOT / 'brands' / 'tremolo_official.json').read_text(encoding='utf-8'))
        events, error = [], None
        sel = ['size', 'price', 'regular_price', 'category', 'main_image', 'additional_images', 'detail_page']
        with tempfile.TemporaryDirectory() as folder:
            ctx = CrawlContext('u', Path(folder) / 'r.xlsx', 0, sel, meta['output_headers'], lambda: None,
                               lambda kind, **data: events.append((kind, data)), input_item={'품번': code},
                               mapping_mode=meta['mapping_mode'], image_mode=meta['image_mode'])
            try:
                m.crawl(ctx); ctx.finish()
            except Exception as exc:  # noqa: BLE001
                error = exc
        heads = [d['row'] for k, d in events if k == 'row' and d.get('header')]
        rows = [dict(zip(heads[-1], d['row'])) for k, d in events if k == 'row' and not d.get('header')]
        return rows, error, fetched

    def test_style_code(self):
        rows, error, fetched = self.run_crawl('TRNFU3Z9411')
        self.assertIsNone(error)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r['품번'], r['상품명'], r['색상명'], r['색상코드'], r['사이즈']), ('TRNFU3Z9411', 'TR저지 자켓', 'NAVY', '56', '095,100,105,110'))
        self.assertEqual((r['판매가'], r['정상가']), (53910, 360000))
        self.assertNotIn('홈', r['카테고리'])
        self.assertIn('/web/product/big/20260825/f66dfcb429bf47e0c785c26ec863ae7e.jpg', r['대표이미지'])
        extras = r['추가이미지'].split(',')
        self.assertEqual(len(extras), 5)
        self.assertTrue(all('/extra/big/' in u for u in extras))
        self.assertFalse(any('/product/small/' in u for u in [r['대표이미지']] + extras))
        html = r['상세페이지 HTML']
        for keep in ('TRNFU3Z9411_50.jpg', 'TRNFU3Z9411_66.jpg', 'TRNFU3Z9411_71.jpg', 'info/TRNFU3Z9411_INFO.jpg', 'size/TRNFU3Z9411_S.jpg'):
            self.assertIn(keep, html)
        for gone in ('banner/header', 'banner/notice', 'DELIVERY_SEOCHANG'):
            self.assertNotIn(gone, html)

    def test_notice_table_keeps_only_real_values_and_d_only_detail(self):
        rows, error, _ = self.run_crawl('3728')
        self.assertIsNone(error)
        r = rows[0]
        self.assertEqual((r['품번'], r['색상명'], r['색상코드']), ('TGBFF4F9131', 'BROWN', '25'))
        self.assertNotIn('상세참조', r['상세페이지 HTML'])  # 고시가 전부 '상세참조'면 표를 넣지 않음
        rows, error, _ = self.run_crawl('2531')
        self.assertIsNone(error)
        self.assertIn('TRNELYWA311_D.jpg', rows[0]['상세페이지 HTML'])

    def test_set_suit_by_set_code_number_and_url(self):
        rows, error, fetched = self.run_crawl('TGBGA3W9511_SET')
        self.assertIsNone(error)
        self.assertTrue(any('keyword=TGBGA3W9511' in u and '_SET' not in u for u in fetched))
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r['품번'], r['색상명']), ('TGBGA3W9511_SET', '네이비'))
        self.assertTrue(r['사이즈'].startswith('상의 ') and ' / 하의 ' in r['사이즈'])
        self.assertIn('TGBGA3W9511_SET_51.jpg', r['상세페이지 HTML'])
        for code in ('2761', 'https://tremoloofficial.com/product/%EC%BA%90%EC%8B%9C%ED%98%BC%EB%B0%A9-%EB%84%A4%EC%9D%B4%EB%B9%84-%EC%A0%95%EC%9E%A5-set/2761/'):
            rows2, error2, _ = self.run_crawl(code)
            self.assertIsNone(error2)
            self.assertEqual(rows2[0]['품번'], 'TGBGA3W9511_SET')

    def test_2026_products_with_colour_in_name(self):
        # 상품명 '…_TCHAL26F8421(블루)', 페이지마다 옵션엔 두 색상, 상세 폴더 = 품번+색상코드
        rows, error, _ = self.run_crawl('TCHAL26F8421')
        self.assertIsNone(error)
        got = sorted((r['품번'], r['상품명'], r['색상명'], r['색상코드'], r['사이즈']) for r in rows)
        self.assertEqual(got, [('TCHAL26F8421', 'Y에리 솔리드 티셔츠', '브라운', '25', '095,100,105,110'),
                               ('TCHAL26F8421', 'Y에리 솔리드 티셔츠', '블루', '53', '095,100,105,110')])
        blue = next(r for r in rows if r['색상명'] == '블루')
        self.assertIn('TCHAL26F842153/TCHAL26F842153_51.jpg', blue['상세페이지 HTML'])
        self.assertIn('info/TCHAL26F842153_INFO.jpg', blue['상세페이지 HTML'])
        self.assertNotIn('TCHAL26F842125', blue['상세페이지 HTML'])
        self.assertNotIn('banner/', blue['상세페이지 HTML'])
        self.assertEqual((blue['판매가'], blue['정상가']), (49000, 149000))

    def test_no_result_message(self):
        rows, error, _ = self.run_crawl('NOPE12345')
        self.assertIn('상품번호나 상품 URL', str(error))


if __name__ == '__main__':
    unittest.main()
