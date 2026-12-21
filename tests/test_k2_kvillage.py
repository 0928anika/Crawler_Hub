"""K2 케이빌리지(k-village.co.kr) 오프라인 검사 — 2026-12-21 실사이트 상품 HTML(필요 영역만)·사이즈/고시/검색 API 응답."""
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import unquote, urlsplit

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
from crawler_sdk import CrawlContext  # noqa: E402
import k2_kvillage as m  # noqa: E402

FIX = ROOT / 'tests' / 'fixtures' / 'k2_kvillage'


def jpg(size, seed):
    im = Image.new('RGB', size, (seed % 251, (seed // 251) % 251, (seed // 63001) % 251))
    b = io.BytesIO(); im.save(b, 'JPEG'); return b.getvalue()


class K2Village(unittest.TestCase):
    def run_crawl(self, code, selected=None, missing=()):
        calls = []
        m._CSRF = ''

        def fetch(ctx, url, data=None, headers=None, limit=0):
            calls.append((url, data, dict(headers or {})))
            path = urlsplit(url).path
            if path == '/':
                return '<html><head><meta name="_csrf" content="tok-1"></head></html>', url
            if path == '/search/result':
                term = unquote(json.loads(data)['searchTerm'])
                f = FIX / ('search_' + term + '.json')
                return (f.read_text(encoding='utf-8') if f.exists() else '{"code":"000","response":{"searchResult":[],"totalSize":0}}'), url
            name = path.rsplit('/', 1)[-1]
            if name in missing:
                return '<html><head></head><body>상품이 없습니다</body></html>', url
            if '/goods/api/gvnt/' in path:
                return (FIX / (name + '.gvnt.json')).read_text(encoding='utf-8'), url
            if '/goods/api/order/size/' in path:
                return (FIX / (name + '.size.json')).read_text(encoding='utf-8'), url
            f = FIX / (name + '.html')
            if not f.exists():
                raise m.CrawlError('HTTP 404: ' + url)
            return f.read_text(encoding='utf-8'), url

        def check(url, **kw):
            data = jpg((1500, 2000), int(hashlib.md5(url.encode()).hexdigest()[:8], 16))
            return dict(status='accessible', data=data, reasons=[], url=url, final_url=url, warnings=[], width=1500, height=2000, format='JPEG')
        m.fetch, m.check_public_image, m.pause = fetch, check, lambda ctx, s: None
        meta = json.loads((ROOT / 'brands' / 'k2_kvillage.json').read_text(encoding='utf-8'))
        events, error = [], None
        sel = selected or ['size', 'price', 'regular_price', 'category', 'main_image', 'additional_images', 'detail_page']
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
        return rows, error, calls

    def test_style_collects_every_color(self):
        rows, error, calls = self.run_crawl('KWW26576')
        self.assertIsNone(error)
        self.assertEqual([(r['품번'], r['색상명'], r['색상코드'], r['공식 상품코드']) for r in rows],
                         [('KWW26576', 'Black', 'Z1', 'KWW26576Z1'), ('KWW26576', 'Ash', 'Z5', 'KWW26576Z5')])
        r = rows[1]
        self.assertEqual(r['상품명'], '시그니처 스노우퀸 아멜리아 W')
        self.assertEqual(r['원본 상품명'], '시그니처 스노우퀸 아멜리아 W (Ash)')
        self.assertEqual((r['판매가'], r['정상가'], r['쿠폰 적용가']), (469000, 469000, 409000))
        self.assertEqual(r['사이즈'], '85,90,95,100,105')
        self.assertTrue(r['색상별 사이즈 재고'].startswith('Ash: 85:'))
        self.assertEqual(r['카테고리'], 'OUTDOOR > 아우터 > 미들/헤비다운')
        self.assertEqual(r['사이트 브랜드'], 'K2')
        self.assertEqual(r['대표이미지'], 'https://contents.k-village.co.kr/Prod/2026/K/KWW26576Z5/KWW26576Z5_DM_01.jpg')
        extras = r['추가이미지'].split(',')
        self.assertEqual(len(extras), 10)
        self.assertTrue(all('/KWW26576Z5/' in u and 'k2dims' not in u for u in extras))
        html = r['상세페이지 HTML']
        for keep in ('KWW26576Z5_DM_02.jpg"', 'KWW26576Z5_DF_10.JPG"', '실측 사이즈', '가슴둘레',
                     '상품정보제공고시', '케이투코리아', '인도네시아', '단시간(10분미만)'):
            self.assertIn(keep, html)
        for gone in ('k2dims', 'youtube', 'benefit', '리뷰', 'MD COMMENT', '트렌치 코트 스타일'):
            self.assertNotIn(gone, html)
        search = [c for c in calls if c[0].endswith('/search/result')]
        self.assertEqual(len(search), 1)
        self.assertEqual(search[0][2].get('X-CSRF-TOKEN'), 'tok-1')

    def test_goods_code_collects_only_that_color(self):
        rows, error, calls = self.run_crawl('KMW25527GE')
        self.assertIsNone(error)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r['품번'], r['색상명'], r['색상코드'], r['상품명']), ('KMW25527', 'Grayish BEIGE', 'GE', '씬에어 아난타(THINAIR ANANTA) 다운 파카'))
        self.assertEqual((r['판매가'], r['정상가']), (329000, 549000))
        self.assertFalse(any('/search/' in c[0] for c in calls))
        html = r['상세페이지 HTML']
        self.assertIn('>소매부리</th>', html)
        self.assertIn('>95,100,105,110,115</td>', html)
        self.assertIn('>Grayish BEIGE</td>', html)

    def test_shoe_siblings_with_other_style_numbers(self):
        rows, error, _ = self.run_crawl('https://www.k-village.co.kr/goods/FUF23G23W6')
        self.assertIsNone(error)
        r = rows[0]
        self.assertEqual((r['품번'], r['상품명'], r['색상명'], r['색상코드']), ('FUF23G23', '플라이하이크 블라스트 2', 'Cream', 'W6'))
        self.assertEqual((r['판매가'], r['정상가']), (68000, 269000))
        self.assertEqual(r['사이즈'].split(',')[0], '230')
        self.assertEqual(r['카테고리'], None)
        # 스타일 검색이면 사이트가 묶은 다른 스타일 번호 색상까지(없는 페이지는 실패로 기록, 성공분 보존)
        rows, error, _ = self.run_crawl('FUF23G23')
        self.assertEqual([r['공식 상품코드'] for r in rows], ['FUF23G23W6'])
        self.assertIn('FUF23G22W3', str(error))

    def test_bag_free_size_and_coupon(self):
        rows, error, _ = self.run_crawl('KWS27B62Z1')
        self.assertIsNone(error)
        r = rows[0]
        self.assertEqual((r['상품명'], r['색상명'], r['사이즈'], r['판매가'], r['쿠폰 적용가']), ('라라(RARA) 미니 백팩', 'BLACK', 'FREE', 109000, 94000))
        self.assertEqual(r['카테고리'], 'OUTDOOR > 가방 > 백팩')

    def test_missing_and_bad_input(self):
        rows, error, _ = self.run_crawl('KWW26576Z9', missing=('KWW26576Z9',))
        self.assertEqual(rows, [])
        self.assertIn('상품이 없습니다', str(error))
        rows, error, _ = self.run_crawl('ZZZ99999')
        self.assertIn('검색 결과', str(error))
        rows, error, _ = self.run_crawl('K2')
        self.assertIn('형식 오류', str(error))

    def test_plan_and_helpers(self):
        self.assertEqual(m.plan('kww26576z5'), ('goods', 'KWW26576Z5'))
        self.assertEqual(m.plan(' KWW 26576 '), ('style', 'KWW26576'))
        self.assertEqual(m.plan('https://www.k-village.co.kr/goods/KWW26576Z5?AF_CD=005'), ('goods', 'KWW26576Z5'))
        self.assertIsNone(m.plan('https://example.com/goods/KWW26576Z5')[0])
        self.assertEqual(m.original('https://contents.k-village.co.kr/Prod/2026/K/A/A_DF_03.JPG/k2dims/resize/520/extent/520x694/optimize'),
                         'https://contents.k-village.co.kr/Prod/2026/K/A/A_DF_03.JPG')
        self.assertEqual(m.original('https://evil.example/x.jpg'), '')
        self.assertEqual(m.split_title('플라이하이크 블라스트(E2) (Beige)', 'FUF23G01E2'), ('플라이하이크 블라스트', 'Beige'))


if __name__ == '__main__':
    unittest.main()
