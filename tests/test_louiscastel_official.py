"""루이까스텔(vlco.co.kr) — 2026-12-03 실사이트 구조(4436·4535·4691)를 흉내 낸 fixture로 오프라인 검사."""
import importlib.util
import io
import sys
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'tests')]
from PIL import Image  # noqa: E402

import cafe24_page as fx  # noqa: E402

CDN = 'https://louiscastel.speedgabia.com'
SITE = 'https://vlco.co.kr'
COLORS = [('그린', 'A'), ('블랙', 'B'), ('레드', 'R'), ('바이올렛', 'V'), ('화이트', 'W'), ('터키블루', 'X')]
SIZE = 'KS 패션의류/잡화 사이즈'.split(' ', 1)[1]


def turtleneck():
    """4436 7LETS001: 6색 슬라이드(FRONT thumb1 절대주소 / BACK thumb3 상대주소) + 색상별 상세 통이미지. 네이비는 진열 안 함."""
    stock = []
    for name in [c for c, _ in COLORS] + ['네이비']:
        for size in ('090', '095', '100', '105', '110'):
            display = 'F' if name == '네이비' or (name == '블랙' and size in ('090', '105')) else 'T'
            stock.append((['색상', SIZE], [name, size], 39000, display, display))
    slides = ''.join('<div class="slide" data-name="%s"><div class="swiper-wrapper">'
                     '<div class="swiper-slide"><span>FRONT</span><img src="%s/2025_FW/thumb1/7LETS001%s_thumb1.jpg"></div>'
                     '<div class="swiper-slide"><span>BACK</span><img src="/2025FW/thumb3/7LETS001%s_thumb3.jpg"></div></div></div>'
                     % (name, CDN, code, code) for name, code in COLORS)
    buttons = ''.join('<button data-name="%s"></button>' % name for name, _ in COLORS)
    detail = ('<p><img alt="" src="%s/lc_logo_none.png"></p><div class="slide-colors"><div class="sc-title-wrap"><div class="sc-title">6 COLORS</div>'
              '<div class="color-list">%s</div></div><div class="swiper-wrap">%s</div></div>' % (CDN, buttons, slides) +
              ''.join('<img alt="" src="%s/2025_FW/detail/7LETS001%s.jpg"><p></p>' % (CDN, code) for _, code in COLORS))
    return fx.page(number=4436, name='[리오더] 여성 베이직 기모 컬러 터틀넥 티셔츠', code_label='자체상품코드', code='7LETS001',
                   price=39000, custom=79000, options=[('색상', [c for c, _ in COLORS])], stock=stock,
                   og=SITE + '/web/product/big/shop1_1372d766ec88e83d8765a1005242c8ba.jpg',
                   gallery=['//vlco.co.kr/web/product/small/shop1_d44cd0a966e251bb3375843242ff542b.jpg',
                            '//vlco.co.kr/web/product/extra/small/202607/d62507fba0c888d5f07b03be0168c612.jpg'],
                   detail=detail, category=['WOMEN', '상의', '터틀넥'])


def sweater():
    """4535 CLFSW942: 슬라이드 없는 3색 구상품, 상세 통이미지 1장."""
    stock = [(['색상', SIZE], [c, s], 49000, 'T', 'T') for c in ('블랙', '네이비', '옐로우') for s in ('090', '095')]
    return fx.page(number=4535, name='여성 시그니처 닥스훈트 스웨터', code_label='자체상품코드', code='CLFSW942', price=49000, custom=199000,
                   options=[('색상', ['블랙', '네이비', '옐로우'])], stock=stock,
                   og=SITE + '/web/product/big/202609/2ceedcf6fb8d73dfdfc3709dfc1cd00e.png',
                   gallery=['//vlco.co.kr/web/product/small/202609/9423fac627656e827a8b62a6504cef71.png',
                            '//vlco.co.kr/web/product/extra/small/202609/aaaa.jpg'],
                   detail='<p><img alt="" src="%s/lc_logo_none.png"><img src="%s/2019_FW/CLFSW942.jpg"></p>' % (CDN, CDN))


def pants():
    """4691 7LOPT008: 단색(블랙), 상세 이미지 상대주소."""
    stock = [(['색상', SIZE], ['블랙', s], 129000, 'T' if s < '076' else 'F', 'T') for s in ('064', '067', '070', '073', '076')]
    return fx.page(number=4691, name='여성 히트업 패딩 부츠컷 팬츠', code_label='자체상품코드', code='7LOPT008', price=129000, custom=256000,
                   options=[('색상', ['블랙'])], stock=stock, og=SITE + '/web/product/big/202608/27b720bdfae3d5384b41d8d82e764b00.jpg',
                   gallery=['//vlco.co.kr/web/product/extra/small/202608/1eafee793a650490c91bde109209d265.jpg'],
                   detail='<p><img alt="" src="%s/lc_logo_none.png"><img alt="" src="/2026FW/detail/7LOPT008B.jpg"></p>' % CDN)


PAGES = {'4436': turtleneck, '4535': sweater, '4691': pants}
SEARCH = {'7LETS001': ['4436'], 'CLFSW942': ['4535'], '7LOPT008': ['4691', '4436']}


def image_bytes(url):
    size = (840, 840) if 'thumb1' in url else (1500, 1500) if 'thumb3' in url else (1000, 8360) if '/detail/' in url or '2019_FW' in url \
        else (120, 40) if 'logo' in url else (800, 1000)
    tint = zlib.crc32(url.encode()) & 0xFFFFFF
    buf = io.BytesIO()
    Image.new('RGB', size, ((tint >> 16) & 255, (tint >> 8) & 255, tint & 255)).save(buf, 'JPEG', quality=60)
    return buf.getvalue(), size


def fake_check(url, **kw):
    data, (w, h) = image_bytes(url)
    return dict(status='accessible', url=url, final_url=url, data=data, reasons=[], warnings=[], width=w, height=h, format='JPEG')


class Ctx:
    def __init__(self, code, selected=('size', 'price', 'regular_price', 'category', 'main_image', 'additional_images', 'detail_page')):
        self.product_code, self.selected = code, set(selected)
        self.rows, self.unmapped, self.failures, self.logs = [], [], [], []

    def enabled(self, key): return key in self.selected
    def checkpoint(self): pass
    def stage(self, *_): pass
    def log(self, message, level='INFO'): self.logs.append((level, message))
    def fail_item(self, message): self.failures.append(message)
    def emit_result(self, record): self.rows.append(dict(record))

    def emit_unmapped(self, record, colors, url, shared_detail_html=''):
        self.unmapped.append(dict(record=record, colors=colors, url=url, detail=shared_detail_html))


def load():
    spec = importlib.util.spec_from_file_location('louiscastel_test', ROOT / 'brands/louiscastel_official.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LouisCastelTest(unittest.TestCase):
    def setUp(self):
        self.m = load()
        self.requests = []
        self.searches = []

        def get_html(ctx, url, hosts, **kw):
            self.requests.append(url)
            if '/product/search.html' in url:
                key = url.split('keyword=')[1].split('&')[0]
                self.searches.append(key)
                return fx.search_page(SEARCH.get(key, [])), url
            number = url.split('product_no=')[1]
            return PAGES[number](), url
        self.m.get_html = get_html
        self.m.check_public_image = fake_check
        self.m.time.sleep = lambda s: None

    def run_crawl(self, code, **kw):
        ctx = Ctx(code, **kw)
        self.m.crawl(ctx)
        return ctx

    def test_slide_colors_auto_with_codes_sizes_images_and_own_detail(self):
        ctx = self.run_crawl('7LETS001')
        self.assertEqual([(r['color_name'], r['color_code']) for r in ctx.rows], COLORS)  # 숨김 네이비 제외
        self.assertFalse(ctx.unmapped)  # 모든 색상 슬라이드 연결 → 공통 갤러리 수동 후보 없음
        green, black = ctx.rows[0], ctx.rows[1]
        self.assertEqual(green['main_image'], CDN + '/2025_FW/thumb1/7LETS001A_thumb1.jpg')
        extras = green['additional_images'].split(',')
        self.assertEqual(len(extras), 5)
        self.assertEqual(extras[0], SITE + '/2025FW/thumb3/7LETS001A_thumb3.jpg')
        self.assertEqual(green['size'], '090,095,100,105,110')
        self.assertEqual(black['size'], '095,100,110')  # 진열 안 한 사이즈 옵션 제외
        self.assertEqual((green['price'], green['regular_price']), (39000, 79000))
        self.assertEqual(green['product_name'], '여성 베이직 기모 컬러 터틀넥 티셔츠')
        self.assertEqual(green['원본 상품명'], '[리오더] 여성 베이직 기모 컬러 터틀넥 티셔츠')
        self.assertEqual(green['category'], 'WOMEN > 상의 > 터틀넥')
        # 상세: 그 색상의 통이미지(상품정보·사이즈표 포함)만, 다른 색상·로고 제외
        self.assertIn('7LETS001A.jpg', green['detail_page'])
        self.assertNotIn('7LETS001B.jpg', green['detail_page'])
        self.assertNotIn('logo', green['detail_page'])
        self.assertIn('7LETS001B.jpg', black['detail_page'])
        self.assertTrue(any('색상코드 확인: 그린 = A' in m for _, m in ctx.logs))
        self.assertFalse(ctx.failures)

    def test_requested_color_code(self):
        ctx = self.run_crawl('7LETS001_W')
        self.assertEqual([(r['color_name'], r['color_code']) for r in ctx.rows], [('화이트', 'W')])

    def test_multicolor_without_slides_goes_to_manual_with_shared_detail(self):
        ctx = self.run_crawl('CLFSW942')
        self.assertFalse(ctx.rows)
        self.assertEqual(len(ctx.unmapped), 2)  # og 원본 + extra (small 대표 썸네일 중복 제외)
        self.assertEqual([c['color_name'] for c in ctx.unmapped[0]['colors']], ['블랙', '네이비', '옐로우'])
        self.assertIn('2019_FW/CLFSW942.jpg', ctx.unmapped[0]['detail'])
        self.assertEqual(ctx.unmapped[0]['record']['size'], '090,095')

    def test_single_color_and_other_style_in_search_ignored(self):
        ctx = self.run_crawl('7LOPT008')
        self.assertEqual(len(ctx.rows), 1)
        row = ctx.rows[0]
        self.assertEqual((row['color_name'], row['size'], row['price'], row['regular_price']), ('블랙', '064,067,070,073', 129000, 256000))
        self.assertIn(SITE + '/2026FW/detail/7LOPT008B.jpg', row['detail_page'])
        self.assertTrue(row['main_image'].startswith(SITE + '/web/product/big/'))

    def test_empty_search_retried_once(self):
        calls = []
        original = fx.search_page

        def flaky(numbers):
            calls.append(1)
            return original([] if len(calls) == 1 else numbers)
        fx.search_page = flaky
        try:
            ctx = self.run_crawl('7LOPT008')
        finally:
            fx.search_page = original
        self.assertEqual(len(ctx.rows), 1)
        self.assertEqual(self.searches, ['7LOPT008', '7LOPT008'])

    def test_not_found_fails(self):
        with self.assertRaises(Exception):
            self.run_crawl('ZZZZ999')

    def test_optional_fields_off_no_image_or_detail_requests(self):
        fetched = []
        self.m.check_public_image = lambda url, **kw: (fetched.append(url), fake_check(url))[1]
        ctx = self.run_crawl('7LETS001', selected=())
        self.assertEqual(len(ctx.rows), 6)
        self.assertFalse(fetched)
        self.assertNotIn('detail_page', ctx.rows[0])


if __name__ == '__main__':
    unittest.main()
