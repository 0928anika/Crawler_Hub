"""르까프(lecafmall.com) — 2026-12-03 실사이트 구조(52 LCF-044 등)를 흉내 낸 fixture로 오프라인 검사."""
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

SITE = 'https://lecafmall.com'
ED = '/web/upload/NNEditor/'
# 실제 52번 상세 영역 파일명(UTF-8 16진): 중복할인불가_배너, 배너_1(자모 분리), 슈마레_써멀울워크_상세페이지_01·02, 써멀울워크_하단정보, 르까프_리뷰이벤트, 르까프_배송비안내
DETAIL_FILES = ['20261109/copy-1794187395-261109_ECA491EBB3B5ED95A0EC9DB8EBB688EAB080_EBB0B0EB8488.jpg',
                '20261109/copy-1794193153-E18487E185A2E18482E185A5_1.jpg',
                '20260902/copy-1788349673-260902_EC8A88EBA788EBA088_EC8DA8EBA980EC9AB8EC9B8CED81AC_EC8381EC84B8ED8E98EC9DB4ECA780_01.jpg',
                '20260902/copy-1788349686-260902_EC8A88EBA788EBA088_EC8DA8EBA980EC9AB8EC9B8CED81AC_EC8381EC84B8ED8E98EC9DB4ECA780_02.jpg',
                '20260911/260911_EC8DA8EBA980EC9AB8EC9B8CED81AC_ED9598EB8BA8ECA095EBB3B4.jpg',
                '20261109/copy-1794201109-261007_EBA5B4EAB98CED9484_EBA6ACEBB7B0EC9DB4EBB2A4ED8AB8.jpg',
                '20260515/copy-1778815722-260514_EBA5B4EAB98CED9484_EBB0B0EC86A1EBB984EC9588EB82B4.jpg']
KEEP = DETAIL_FILES[2:5]


def detail_area():
    """실제 구조: 바깥 .xans-product-additional(공통 이벤트 배너 #CommonEvent2) 안에 안쪽 .xans-product-additional(상품 상세)."""
    inner = ''.join('<img ec-data-src="%s%s">' % (ED, f) for f in DETAIL_FILES)
    return ('<div class="detailArea"><div class="xans-element- xans-product xans-product-additional">'
            '<div class="eventArea"><div id="CommonEvent2"><p><img src="%s20261120/EC8381EB8BA8EC9DB4EBAFB8ECA780.jpg"></p></div></div>' % ED +
            '<div class="xans-element- xans-product xans-product-additional"><div>%s</div></div>' % inner +
            '<div class="xans-element- xans-product xans-product-relation"><img src="/web/product/medium/x.jpg"></div></div>'
            '<div class="infoArea"><div class="xans-element- xans-product xans-product-additional infotab-area"><ul class="tab-list">'
            '<li class="tab-item"><a href="#" class="tab">Details and composition</a><div class="cont"> </div></li>'
            '<li class="tab-item"><a href="#" class="tab">Size guide</a><div class="cont"> </div></li></ul></div></div></div>')


def walk():
    colors = ['블랙(남)', '블랙(여)', '아이보리(여)']
    sizes = {'블랙(남)': ['250', '255', '260'], '블랙(여)': ['230', '235'], '아이보리(여)': ['230', '235', '240']}
    stock = [(['Color', 'Size'], [c, s], 34000, 'T', 'T') for c in colors for s in sizes[c]]
    return fx.page(number=52, name='LCF-044 르까프 써멀 울워크 [남여공용]', code_label=None, code='', price=34000, custom=129000,
                   options=[('Color', colors)], stock=stock, og=SITE + '/web/product/big/202611/1d1da505593f974eb5307c0187bc4019.jpg',
                   gallery=['//lecafmall.com/web/product/small/202611/19cf1e5fef0f809782d1c62781280bbd.jpg'] +
                           ['//lecafmall.com/web/product/extra/small/202603/%s.jpg' % h for h in ('a48d', '7730', '4369', '21ab', 'd33c')],
                   detail_area=detail_area(), category=['Best Sellers'])


def mild():
    stock = [(['Color', 'Size'], ['블랙', s], 39000, 'T', 'T') for s in ('230', '235')]
    return fx.page(number=17, name='마일드다이얼 [women]', code_label=None, code='', price=39000, options=[('Color', ['블랙'])], stock=stock,
                   og=SITE + '/web/product/big/202610/c45c.jpg', gallery=[], detail_area=detail_area())


def recovery():
    stock = [(['Color', 'Size'], ['블랙', s], 49000, 'T', 'T') for s in ('250', '255')]
    return fx.page(number=92, name='BJ-024 르까프 다이얼 리커버리 [남성]', code_label=None, code='', price=49000, options=[('Color', ['블랙'])],
                   stock=stock, og=SITE + '/web/product/big/202610/7df9.jpg', gallery=[], detail_area=detail_area())


def socks():
    """90 장목 양말 [여성]: 상품명에 품번 없음, 요약설명 '1C26AS554~6'(실사이트 2026-12-04)."""
    stock = [(['Color', 'Size'], [c, 'FREE'], 6000, 'T', 'T') for c in ('블랙', '그레이', '화이트')]
    return fx.page(number=90, name='장목 양말 [여성]', code_label=None, code='', price=6000, options=[('Color', ['블랙', '그레이', '화이트'])],
                   stock=stock, og=SITE + '/web/product/big/202605/socks.jpg', gallery=['//lecafmall.com/web/product/extra/small/202605/s1.jpg'],
                   detail_area=detail_area(), description='1C26AS554~6')


PAGES = {'90': socks, '52': walk, '17': mild, '92': recovery, '134': lambda: walk().replace('LCF-044', 'LCF-0440')}
SEARCH = {'LCF-044': ['52', '134'], 'BJ-024': ['92'], '1C26AS554': ['90'], '1C26AS556': ['90'], '1C26AS557': ['90']}


def fake_check(url, **kw):
    tint = zlib.crc32(url.encode()) & 0xFFFFFF
    size = (860, 2000) if 'NNEditor' in url else (1000, 1000)
    buf = io.BytesIO()
    Image.new('RGB', size, ((tint >> 16) & 255, (tint >> 8) & 255, tint & 255)).save(buf, 'JPEG', quality=60)
    return dict(status='accessible', url=url, final_url=url, data=buf.getvalue(), reasons=[], warnings=[], width=size[0], height=size[1], format='JPEG')


class Ctx:
    def __init__(self, code, selected=('size', 'price', 'regular_price', 'category', 'main_image', 'additional_images', 'detail_page')):
        self.product_code, self.selected = code, set(selected)
        self.rows, self.unmapped, self.failures, self.logs = [], [], [], []

    def enabled(self, key): return key in self.selected
    def checkpoint(self): pass
    def stage(self, *_): pass
    def log(self, message, level='INFO'): self.logs.append(message)
    def fail_item(self, message): self.failures.append(message)
    def emit_result(self, record): self.rows.append(dict(record))

    def emit_unmapped(self, record, colors, url, shared_detail_html=''):
        self.unmapped.append(dict(record=record, colors=colors, url=url, detail=shared_detail_html))


def load():
    spec = importlib.util.spec_from_file_location('lecaf_test', ROOT / 'brands/lecaf_official.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LecafTest(unittest.TestCase):
    def setUp(self):
        self.m = load()
        self.searches, self.checked = [], []

        def get_html(ctx, url, hosts, **kw):
            if '/product/search.html' in url:
                key = url.split('keyword=')[1].split('&')[0]
                self.searches.append(key)
                return fx.search_page(SEARCH.get(key, [])), url
            return PAGES[url.split('product_no=')[1]](), url
        self.m.get_html = get_html
        self.m.check_public_image = lambda url, **kw: (self.checked.append(url), fake_check(url))[1]

    def run_crawl(self, code, **kw):
        ctx = Ctx(code, **kw)
        self.m.crawl(ctx)
        return ctx

    def test_multicolour_gallery_goes_to_manual_with_product_detail_only(self):
        ctx = self.run_crawl('LCF044')  # 하이픈 없이 입력해도 공식 검색어는 LCF-044
        self.assertEqual(self.searches, ['LCF-044'])
        self.assertFalse(ctx.rows)
        self.assertEqual(len(ctx.unmapped), 6)  # 대표 원본 + 추가 5 (LCF-0440 상품 제외)
        self.assertEqual([c['color_name'] for c in ctx.unmapped[0]['colors']], ['블랙(남)', '블랙(여)', '아이보리(여)'])
        record = ctx.unmapped[0]['record']
        self.assertEqual((record['product_code'], record['product_name'], record['price'], record['regular_price']),
                         ('LCF-044', '써멀 울워크 [남여공용]', 34000, 129000))  # 성별 표기는 유지
        self.assertEqual(record['원본 상품명'], 'LCF-044 르까프 써멀 울워크 [남여공용]')
        detail = ctx.unmapped[0]['detail']
        for name in KEEP:  # 상세페이지_01·02 + 하단정보(제품정보·소재·발볼 사이즈)
            self.assertIn(name, detail)
        for name in DETAIL_FILES[:2] + DETAIL_FILES[5:]:  # 배너·리뷰이벤트·배송비안내
            self.assertNotIn(name, detail)
        self.assertNotIn('EC8381EB8BA8EC9DB4EBAFB8ECA780', detail)  # 공통 이벤트 영역 상단이미지
        self.assertFalse([u for u in self.checked if 'EBB0B0EC86A1' in u])  # 제외 이미지는 요청도 안 함
        self.assertFalse(ctx.failures)

    def test_single_colour_auto(self):
        ctx = self.run_crawl('BJ-024')
        self.assertEqual(len(ctx.rows), 1)
        self.assertEqual((ctx.rows[0]['color'], ctx.rows[0]['size']), ('블랙', '250,255'))
        self.assertTrue(ctx.rows[0]['main_image'].endswith('7df9.jpg'))

    def test_product_link_input_for_name_without_code(self):
        ctx = self.run_crawl('https://lecafmall.com/product/detail.html?product_no=17')
        self.assertFalse(self.searches)
        self.assertEqual(ctx.rows[0]['product_code'], 'P17')
        self.assertEqual(ctx.rows[0]['product_name'], '마일드다이얼 [women]')

    def test_code_only_in_summary_with_range(self):
        for code in ('1C26AS554', '1C26AS556'):
            ctx = self.run_crawl(code)
            self.assertEqual(len(ctx.unmapped), 2)
            record = ctx.unmapped[0]['record']
            self.assertEqual((record['product_code'], record['product_name'], record['size']), (code, '장목 양말 [여성]', 'FREE'))
            self.assertEqual([c['color_name'] for c in ctx.unmapped[0]['colors']], ['블랙', '그레이', '화이트'])
        with self.assertRaises(Exception):
            self.run_crawl('1C26AS557')  # 범위 밖

    def test_summary_codes(self):
        doc = self.m.soup('<meta name="description" content="1B26TZ310~1"><meta property="og:description" content="THERMAL WOOL WALK">')
        self.assertEqual(self.m.summary_codes(doc), ['1B26TZ310', '1B26TZ311'])

    def test_detail_area_nested_inside_image_area_is_kept(self):
        # 실제 르까프 스킨(2026-12-04 LCF-033 product_no=212): 상세 영역이 .xans-product-image.imgArea 안에 중첩
        page = ('<div class="xans-element- xans-product xans-product-detail"><div class="detailArea">'
                '<div class="xans-element- xans-product xans-product-image imgArea"><div class="keyImg"><img src="/web/product/big/a.jpg"></div>'
                '<div class="xans-element- xans-product xans-product-additional product_additional_pc">'
                '<div class="xans-element- xans-product xans-product-additional cont">'
                '<img ec-data-src="/web/upload/NNEditor/20261124/261118_LCF033_01.jpg">'
                '<div class="slide-box"><img src="/web/upload/NNEditor/x/slide.jpg"></div>'
                '<img ec-data-src="/web/upload/NNEditor/20260520/copy-1-EBB0B0EC86A1EBB984EC9588EB82B4.jpg"></div></div></div></div></div>')
        images, _, _ = self.m.detail_parts(Ctx('LCF-033'), self.m.soup(page), 'https://lecafmall.com/product/detail.html?product_no=212', 'LCF-033')
        self.assertEqual(images, ['https://lecafmall.com/web/upload/NNEditor/20261124/261118_LCF033_01.jpg'])

    def test_hex_names(self):
        self.assertEqual(self.m.hex_name(ED + DETAIL_FILES[1]), 'copy-1794193153-배너_1.jpg')
        self.assertTrue(self.m.hex_name(ED + DETAIL_FILES[4]).endswith('써멀울워크_하단정보.jpg'))


if __name__ == '__main__':
    unittest.main()
