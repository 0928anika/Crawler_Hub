"""푸마 공식몰(kr.puma.com) 오프라인 검사 — 2026-12-21 실사이트 Product-Variation JSON·상품 페이지 ld+json(필요 부분만)."""
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
from crawler_sdk import CrawlContext  # noqa: E402
import puma_official as m  # noqa: E402

FIX = ROOT / 'tests' / 'fixtures' / 'puma_official'


def jpg(seed):
    im = Image.new('RGB', (1500, 1500), (seed % 251, (seed // 251) % 251, (seed // 63001) % 251))
    b = io.BytesIO(); im.save(b, 'JPEG'); return b.getvalue()


class Puma(unittest.TestCase):
    def run_crawl(self, code, selected=None):
        calls = []

        def fetch(ctx, url, accept='', limit=0):
            calls.append(url)
            parts = urlsplit(url); q = parse_qs(parts.query)
            if parts.path.endswith('/Product-Variation'):
                style = q['pid'][0]; color = q.get('dwvar_%s_color' % style, [''])[0]
                f = FIX / ('%s_%s.variation.json' % (style, color))
                if not f.exists():
                    raise m.CrawlError('HTTP 500: ' + url)
                return f.read_text(encoding='utf-8'), url
            style = parts.path.rsplit('/', 1)[-1].split('.')[0]
            color = q.get('dwvar_%s_color' % style, [''])[0]
            f = FIX / (('%s_%s' % (style, color) if color else style) + '.html')
            if not f.exists():
                return '<html></html>', 'https://kr.puma.com/kr/ko/home'
            return f.read_text(encoding='utf-8'), 'https://kr.puma.com/kr/ko/pd/slug/%s.html' % style

        def check(url, **kw):
            return dict(status='accessible', data=jpg(int(hashlib.md5(url.encode()).hexdigest()[:8], 16)), reasons=[])
        m.fetch, m.check_public_image, m.pause = fetch, check, lambda ctx, s: None
        meta = json.loads((ROOT / 'brands' / 'puma_official.json').read_text(encoding='utf-8'))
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

    def test_style_collects_every_color_with_its_own_photos(self):
        rows, error, _ = self.run_crawl('408735')
        self.assertIsNone(error)
        self.assertEqual([(r['품번'], r['색상코드'], r['색상명'], r['공식 품번']) for r in rows],
                         [('408735', '01', 'PUMA Black-PUMA White', '408735-01'), ('408735', '04', 'New Navy-PUMA White', '408735-04')])
        r = rows[1]
        self.assertEqual(r['상품명'], '에이셉 라키 X 푸마 스웨이드 A$AP ROCKY X PUMA Suede')
        self.assertEqual((r['판매가'], r['정상가']), (189000, None))
        self.assertEqual(r['사이즈'], '260,265,270,275,280')
        self.assertEqual(r['사이즈 재고'], '260:있음,265:있음,270:재고없음,275:있음,280:재고없음')
        self.assertEqual(r['카테고리'], '라이프스타일 > 컬래버레이션 > A$AP ROCKY')
        self.assertEqual(r['대표이미지'], 'https://images.puma.com/image/upload/f_jpg/b_rgb:fafafa/w_1500/global/408735/04/sv01/fnd/KOR/fmt/png')
        extras = r['추가이미지'].split(',')
        self.assertEqual(len(extras), 8)
        self.assertTrue(all('/global/408735/04/' in u and ',' not in u for u in extras))
        self.assertTrue(any(u.endswith('/global/408735/04/fnd/KOR/fmt/png') for u in extras))  # 정면 컷(하위 폴더 없음)
        self.assertTrue(rows[0]['대표이미지'].endswith('/global/408735/01/sv01/fnd/KOR/fmt/png'))
        self.assertTrue(r['상품 링크'].endswith('/408735.html?dwvar_408735_color=04'))
        html = r['상세페이지 HTML']
        for keep in ('/global/408735/04/dt05/', '상품정보고시', '제품 소재', '어퍼: 99.15% 소가죽', '사이즈표(cm)', '힐 높이', '>27.5<'):
            self.assertIn(keep, html)
        self.assertNotIn('/global/408735/01/', html)
        for gone in ('특징 및 장점', '배송', '리뷰'):
            self.assertNotIn(gone, html)

    def test_color_code_inputs(self):
        for raw in ('408735-01', '408735_01', '40873501', 'https://kr.puma.com/kr/ko/pd/x/408735.html?dwvar_408735_color=01'):
            rows, error, calls = self.run_crawl(raw)
            self.assertIsNone(error, raw)
            self.assertEqual([r['공식 품번'] for r in rows], ['408735-01'], raw)
            self.assertFalse(any(c.endswith('/408735.html') for c in calls), raw)  # 색상 지정이면 기본 페이지 안 거침

    def test_discount_and_apparel(self):
        rows, error, _ = self.run_crawl('408463-09')
        self.assertIsNone(error)
        r = rows[0]
        self.assertEqual((r['상품명'], r['판매가'], r['정상가'], r['카테고리']), ('스피드캣 OG II Speedcat OG II', 107280, 149000, '라이프스타일 > 컬렉션 > 스피드캣'))
        self.assertEqual(len(r['추가이미지'].split(',')), 5)
        rows, error, _ = self.run_crawl('640607')
        self.assertIsNone(error)
        r = rows[0]
        self.assertEqual((r['색상명'], r['사이즈']), ('PUMA Black', 'M,L,XL,XXL'))
        self.assertEqual(len(r['추가이미지'].split(',')), 5)
        self.assertIn('>어깨너비<', r['상세페이지 HTML'])
        self.assertIn('쉘: 100% 면', r['상세페이지 HTML'])

    def test_missing_and_bad_input(self):
        rows, error, _ = self.run_crawl('408735-99')
        self.assertEqual(rows, [])
        self.assertIn('상품이 없습니다', str(error))
        rows, error, _ = self.run_crawl('999999')
        self.assertIn('상품이 없습니다', str(error))
        rows, error, _ = self.run_crawl('PUMA')
        self.assertIn('형식 오류', str(error))

    def test_helpers(self):
        self.assertEqual(m.plain_name('푸마 X 질샌더 스웨이드'), '푸마 X 질샌더 스웨이드')
        self.assertEqual(m.plain_name('PUMA 스웨이드 클래식'), '스웨이드 클래식')
        self.assertEqual(m.plain_name('스피드캣 발렛 노바 <br style="user-select: auto;">Speedcat Ballet Nova Wns'), '스피드캣 발렛 노바 Speedcat Ballet Nova Wns')
        self.assertEqual(m.image_url('https://images.puma.com/image/upload/f_auto,q_auto,b_rgb:fafafa,w_1000,h_1000/global/408735/01/sv01/fnd/KOR/fmt/png/x', '408735', '04'), '')
        self.assertEqual(m.image_url('https://evil.example/global/408735/04/sv01/fnd/KOR/fmt/png', '408735', '04'), '')
        self.assertEqual(m.plan('408735 04'), ('408735', '04'))


class ParallelImages(unittest.TestCase):
    def test_order_and_duplicates_kept_while_downloading_in_parallel(self):
        import importlib, threading
        from unittest.mock import patch
        mod = importlib.import_module('puma_official')
        lock, state = threading.Lock(), dict(now=0, peak=0, calls=[])
        delays = {'a': .2, 'b': .05, 'c': .1, 'd': .01, 'e': .01}

        def slow(ctx, url, cache):
            if url in cache:
                return cache[url]
            with lock:
                state['now'] += 1; state['peak'] = max(state['peak'], state['now']); state['calls'].append(url)
            threading.Event().wait(delays[url])
            with lock:
                state['now'] -= 1
            cache[url] = (url != 'c', 'same' if url in 'bd' else url)
            return cache[url]

        class Ctx:
            def checkpoint(self):
                pass
        with patch.object(mod, 'candidate', slow):
            self.assertEqual(mod.passing_photos(Ctx(), list('abcde'), {}), ['a', 'b', 'e'])  # c 탈락, d는 b와 같은 사진
        self.assertEqual(sorted(state['calls']), list('abcde'))
        self.assertTrue(1 < state['peak'] <= mod.IMAGE_WORKERS)


if __name__ == '__main__':
    unittest.main()
