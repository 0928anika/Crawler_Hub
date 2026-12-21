"""K2 케이빌리지(k-village.co.kr) — 아이더와 같은 방식(상품컷 DG/DF만, DM 모델·홍보 제외) 오프라인 검사.

픽스처: 2026-12-21 실사이트 상품 HTML(필요 영역만)·사이즈/고시/검색 API 응답.
"""
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
from crawler_sdk import CrawlContext  # noqa: E402
import k2_kvillage as m  # noqa: E402

FIX = ROOT / 'tests' / 'fixtures' / 'k2_kvillage'
META = json.loads((ROOT / 'brands' / 'k2_kvillage.json').read_text(encoding='utf-8'))


def jpg(seed):
    im = Image.new('RGB', (1500, 2000), (seed % 251, (seed // 251) % 251, (seed // 63001) % 251))
    b = io.BytesIO(); im.save(b, 'JPEG'); return b.getvalue()


class K2Village(unittest.TestCase):
    def run_crawl(self, code, selected=None):
        calls = []

        def fetch(ctx, url, data=None):
            calls.append((url, data))
            parts = urlsplit(url)
            if parts.path == '/search':
                return '<html><head><meta name="_csrf" content="tok-1"></head></html>'
            if parts.path == '/search/result':
                f = FIX / ('search_' + data['searchTerm'] + '.json')
                return f.read_text(encoding='utf-8') if f.exists() else '{"code":"000","response":{"searchResult":[],"totalSize":0}}'
            name = parts.path.rsplit('/', 1)[-1]
            if '/goods/api/gvnt/' in parts.path:
                return (FIX / (name + '.gvnt.json')).read_text(encoding='utf-8')
            if '/goods/api/order/size/' in parts.path:
                return (FIX / (name + '.size.json')).read_text(encoding='utf-8')
            f = FIX / (name + '.html')
            if not f.exists():
                raise m.CrawlError('공식 요청 HTTP 404: ' + url)
            return f.read_text(encoding='utf-8')

        def check(url, **kw):
            data = jpg(int(hashlib.md5(urlsplit(url).path.encode()).hexdigest()[:8], 16))
            return dict(status='accessible', data=data, reasons=[], format='JPEG', width=1500, height=2000, animated=False)
        saved = (m.fetch, m.check_public_image, m.header_probe)
        self.addCleanup(lambda: setattr(m, 'fetch', saved[0]) or setattr(m, 'check_public_image', saved[1]) or setattr(m, 'header_probe', saved[2]))
        m.fetch, m.check_public_image = fetch, check
        m.header_probe = lambda ctx, url: None  # 아래 HeaderProbe 테스트에서 따로 검사
        events, error = [], None
        sel = selected or ['size', 'price', 'regular_price', 'category', 'main_image', 'additional_images', 'detail_page']
        with tempfile.TemporaryDirectory() as folder:
            ctx = CrawlContext('u', Path(folder) / 'r.xlsx', 0, sel, META['output_headers'], lambda: None,
                               lambda kind, **data: events.append((kind, data)), input_item={'품번': code},
                               mapping_mode=META['mapping_mode'], image_mode=META['image_mode'])
            try:
                m.crawl(ctx); ctx.finish()
            except Exception as exc:  # noqa: BLE001
                error = exc
        heads = [d['row'] for k, d in events if k == 'row' and d.get('header')]
        rows = [dict(zip(heads[-1], d['row'])) for k, d in events if k == 'row' and not d.get('header')]
        return rows, error, calls

    def test_same_method_as_eider(self):
        self.assertEqual(META['mapping_mode'], 'automatic')
        self.assertEqual(META['image_mode'], 'url')
        self.assertEqual(META['output_headers'][-2:], ['원본 상품명', '공식 전체 품번'])

    def test_style_collects_every_color_without_model_cuts(self):
        rows, error, calls = self.run_crawl('KWW26576')
        self.assertIsNone(error)
        self.assertEqual(sorted((r['품번'], r['색상명'], r['색상코드'], r['공식 전체 품번']) for r in rows),
                         [('KWW26576', 'Ash', 'Z5', 'KWW26576Z5'), ('KWW26576', 'Black', 'Z1', 'KWW26576Z1')])
        r = next(r for r in rows if r['색상코드'] == 'Z5')
        self.assertEqual((r['상품명'], r['원본 상품명']), ('시그니처 스노우퀸 아멜리아 W', '시그니처 스노우퀸 아멜리아 W (Ash)'))
        self.assertEqual((r['판매가'], r['정상가']), (469000, 469000))
        self.assertEqual(r['사이즈'], '85,90,95,100,105')
        self.assertEqual(r['카테고리'], 'OUTDOOR > 아우터 > 미들/헤비다운')
        # DM_01(모델·홍보)이 갤러리 첫 장이어도 대표는 DG_01 상품컷
        self.assertIn('KWW26576Z5_DG_01.', r['대표이미지'])
        extras = r['추가이미지'].split(',')
        self.assertEqual(len(extras), 5)
        html = r['상세페이지 HTML']
        self.assertNotIn('_DM_', r['대표이미지'] + r['추가이미지'] + html)
        for keep in ('KWW26576Z5_DF_10', '제품 설명', '트렌치 코트 스타일', '실측 사이즈', '가슴둘레', '상품정보제공고시', '케이투코리아', '인도네시아'):
            self.assertIn(keep, html)
        search = [c for c in calls if c[0].endswith('/search/result')]
        self.assertEqual(len(search), 1)

    def test_goods_code_collects_only_that_color(self):
        rows, error, calls = self.run_crawl('KMW25527GE')
        self.assertIsNone(error)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r['품번'], r['색상명'], r['색상코드'], r['상품명']), ('KMW25527', 'Grayish BEIGE', 'GE', '씬에어 아난타(THINAIR ANANTA) 다운 파카'))
        self.assertEqual((r['판매가'], r['정상가']), (329000, 549000))
        self.assertFalse(any('/search' in c[0] for c in calls))
        html = r['상세페이지 HTML']
        self.assertIn('소매부리', html)
        # 사이트 HTML의 goodsSpeci가 'ANANTA' 따옴표에서 잘려도 화면 MD COMMENT 원문으로 보존
        self.assertIn('역대 씬에어 시리즈중 가장 헤비한 다운', html)

    def test_shoe_and_bag(self):
        rows, error, _ = self.run_crawl('https://www.k-village.co.kr/goods/FUF23G23W6')
        self.assertIsNone(error)
        r = rows[0]
        self.assertEqual((r['품번'], r['색상명'], r['색상코드'], r['판매가'], r['정상가']), ('FUF23G23', 'Cream', 'W6', 68000, 269000))
        self.assertEqual(r['사이즈'].split(',')[0], '230')
        self.assertIn('FUF23G23W6_DF_01.', r['대표이미지'])
        rows, error, _ = self.run_crawl('KWS27B62Z1')
        self.assertIsNone(error)
        r = rows[0]
        self.assertEqual((r['색상명'], r['사이즈'], r['판매가'], r['카테고리']), ('Black', 'FREE', 109000, 'OUTDOOR > 가방 > 백팩'))
        self.assertIn('KWS27B62Z1_DG_01.', r['대표이미지'])
        self.assertNotIn('_DM_', r['상세페이지 HTML'])  # DM_20(홍보) 상세 이미지 제외

    def test_missing_and_bad_input(self):
        rows, error, _ = self.run_crawl('ZZZ99999')
        self.assertEqual(rows, [])
        self.assertIn('검색에 해당 품번 없음', str(error))
        rows, error, _ = self.run_crawl('K2')
        self.assertIn('기본 품번 8자리', str(error))
        with self.assertRaises(m.CrawlError):
            m.input_code('https://evil.example/goods/KWW26576Z5')

    def test_only_selected_requests(self):
        rows, error, calls = self.run_crawl('KWW26576Z5', selected=['price'])
        self.assertIsNone(error)
        self.assertEqual(rows[0]['판매가'], 469000)
        self.assertFalse(any('/api/' in c[0] for c in calls))



class HeaderProbe(unittest.TestCase):
    """2026-12-22: 상품컷 크기 검사는 앞부분 64KB(Range)로. 실제 HTTP 서버로 확인."""
    def serve(self, body, ranged=True):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        sent = []

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                rng = self.headers.get('Range')
                if ranged and rng:
                    end = int(rng.split('-')[1]); part = body[:end + 1]
                    self.send_response(206); self.send_header('Content-Range', 'bytes 0-%d/%d' % (len(part) - 1, len(body)))
                else:
                    part = body; self.send_response(200)
                self.send_header('Content-Length', str(len(part))); self.end_headers(); self.wfile.write(part); sent.append(len(part))

            def log_message(self, *a):
                pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), H)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        old = m.IMAGE_HOSTS; m.IMAGE_HOSTS = old + ('127.0.0.1',); self.addCleanup(setattr, m, 'IMAGE_HOSTS', old)
        return 'http://127.0.0.1:%d/Prod/X_DF_01.JPG' % server.server_port, sent

    class Ctx:
        def checkpoint(self):
            pass

    def big_jpeg(self):
        import random
        rnd = random.Random(1); im = Image.new('RGB', (1500, 2000))
        im.putdata([(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(1500 * 2000)])
        b = io.BytesIO(); im.save(b, 'JPEG', quality=95); return b.getvalue()

    def test_reads_size_from_first_64kb_only(self):
        body = self.big_jpeg(); self.assertGreater(len(body), 1000000)
        url, sent = self.serve(body)
        info = m.header_probe(self.Ctx(), url)
        self.assertEqual((info['width'], info['height'], info['bytes']), (1500, 2000, len(body)))
        self.assertEqual(sent, [m.HEADER_BYTES])
        cache = {}
        saved = m.check_public_image; self.addCleanup(setattr, m, 'check_public_image', saved)
        m.check_public_image = lambda *a, **k: self.fail('원본 전체를 받으면 안 됨')
        self.assertEqual(m.image_info(self.Ctx(), url, cache, gallery=True)['bytes'], len(body))

    def test_falls_back_when_range_is_ignored_or_not_jpeg(self):
        url, sent = self.serve(jpg(7), ranged=False)
        self.assertIsNone(m.header_probe(self.Ctx(), url))
        b = io.BytesIO(); Image.new('RGB', (900, 900)).save(b, 'PNG')
        url, _ = self.serve(b.getvalue())
        self.assertIsNone(m.header_probe(self.Ctx(), url))
        self.assertIsNone(m.header_probe(self.Ctx(), 'http://127.0.0.1:9/nothing.JPG'))


if __name__ == '__main__':
    unittest.main()
