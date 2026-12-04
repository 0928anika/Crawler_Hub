"""로엠(roem.com) — 2026-12-04 실사이트 구조(RMJHG4VA11=6642, RMJHG4VR16=6568)와 크리마 핏 응답을 흉내 낸 fixture로 오프라인 검사."""
import importlib.util
import io
import json
import sys
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'tests')]
from PIL import Image  # noqa: E402

import cafe24_page as fx  # noqa: E402

SITE = 'https://roem.com'
HUB = 'https://item-imghub.eland.co.kr/'
# 실제 6642 상세 영역(#prdDetail .cont): 에디터 이미지 1 + item-imghub 4, 그 아래 1:1 문의 아이콘(notice.svg)
DETAIL = ['/web/upload/NNEditor/20261112/RMJHG4VA11_8002028229.jpg',
          HUB + 'brands/atq4q25afat1ri4gphpsy03t/jo8raarg9901v7yjvk4olqlj/RMJHG4VA11_800.jpg',
          HUB + 'brands/atq4q25afat1ri4gphpsy03t/aydzggburorvwl6n85xcu0e3/RMJHG4VA11_800.jpg',
          HUB + 'detail-pages/atq4q25afat1ri4gphpsy03t/wct3hewn46su4tthr3u9v926/uv9kzzy7tpf8fowlqfn61vdz.jpg',
          HUB + 'detail-pages/atq4q25afat1ri4gphpsy03t/wct3hewn46su4tthr3u9v926/vq7ho4e2tfllet7zi3s2y1a3-BASE-tsvprwq1xwxpuv962eim2amc.jpg']
SIZES = ['S(085)', 'M(088)', 'L(091)', 'XS(082)']


def detail_area(files):
    imgs = ''.join('<p style="text-align:center;"><img ec-data-src="%s" style="width: 800px;"></p>' % f for f in files)
    return ('<div class="xans-element- xans-product xans-product-additional"><div id="prdDetail" class="ec-base-tab gFlex">'
            '<div class="cont">%s</div><div class="qna_box"><div class="notice_icon"><img src="/morenvyimg/notice.svg"></div>'
            '<div class="notice_txt">쇼핑몰 관련 문의사항은 1:1 문의를 통해 답변해 드리겠습니다.</div></div></div>'
            '<div id="size" class="cboth"></div><div class="size_info"><div class="crema-fit-product-combined-detail" data-product-code="6642"></div></div></div>'
            % imgs)


def coat(number=6642, colors=('(31)Light Yellow', '(60)Charcoal', '(64)Cream', '(19)Back')):
    stock = [(['Color', 'Size'], [c, s], 159200, 'T', 'T') for c in colors for s in SIZES]
    html = fx.page(number=number, name='[올데이코트] 카라 미디코트 RMJHG4VA11', code_label=None, code='', price=159200, custom=199000,
                   options=[('Color', list(colors)), ('Size', SIZES)], stock=stock,
                   og=SITE + '/web/product/big/202611/46e448391fa7d9658c983c0a059b98d0.jpg',
                   gallery=['//roem.com/web/product/big/202611/46e448391fa7d9658c983c0a059b98d0.jpg'] +
                           ['//roem.com/web/product/extra/big/20261015/%s.jpg' % h for h in ('a4b8', '9328', '6a66')],
                   detail_area=detail_area(DETAIL), category=['BEST', '지금 많이 본 상품'])
    return html.replace('</head>', '<meta property="product:productId" content="%d"></head>' % number)


def ivory():
    stock = [(['Color', 'Size'], ['(39)Ivory', s], 99500, 'T', 'T') for s in SIZES[:3]]
    html = fx.page(number=6568, name='부클 하이넥 미디코트 RMJHG4VR16', code_label=None, code='', price=99500, custom=199000,
                   options=[('Color', ['(39)Ivory']), ('Size', SIZES[:3])], stock=stock,
                   og=SITE + '/web/product/big/202611/8e65bfa3ea2171202194777e67dbc35e.jpg',
                   gallery=['//roem.com/web/product/extra/big/20261123/%s.jpg' % h for h in ('3f65', '64bf')],
                   detail_area=detail_area([HUB + 'brands/atq4q25afat1ri4gphpsy03t/yq5n6phz57mhuts2a874uj7c/RMJHG4VR16_800.jpg']))
    return html.replace('</head>', '<meta property="product:productId" content="6568"></head>')


def crema(number):
    """실제 combined_fit_product 응답 형태(Rails JS: var args = {url, updates:{선택자: HTML}, …})와 클래스명."""
    p = 'fit_product_combined_fit_product'
    head = '<tr><th class="%s_basic_vertical__size_table_head_col"> Size </th>%s</tr>' % (p, ''.join(
        '<td><div class="%s_basic_vertical__size_option notranslate"><span>%s</span></div></td>' % (p, s) for s in ['XS(082)', 'S(085)', 'M(088)', 'L(091)']))
    rows = ''.join('<tr class="js-global-size-table-content-row"><th> %s </th>%s</tr>' % (k, ''.join('<td><span>%s</span></td>' % v for v in vals))
                   for k, vals in [('소매길이', ['79', '80', '81.5', '82.7']), ('총장', ['77', '78', '80', '81'])])
    info = ''.join('<div class="%s__info_item"><span class="%s__info_key">%s</span> : <span class="%s__info_value">%s</span></div>' % (p, p, k, p, v)
                   for k, v in [('색상', '(31)Light Yellow, (60)Charcoal, (64)Cream'), ('소재', '겉감 모 : 66%, 폴리에스터 : 30%<br>안감 폴리에스터 : 100%'),
                                ('제조국', '중국'), ('제조사 또는 수입자', '㈜이랜드월드'), ('제조일자', '2026년 04월')])
    prop = ('<div class="%s__property"><table class="%s__property_table"><tbody><tr class="%s__property_table_content_row">'
            '<td class="%s__property_key_container"><div class="%s__property_key"> 두께감 </div></td>'
            '<td class="%s__property_table_content_col"><div> 두꺼움 </div></td>'
            '<td class="%s__property_table_content_col %s__property_table_content_col--selected"><div> 보통 </div></td></tr></tbody></table></div>') % ((p,) * 8)
    markup = ('<div class="%s"><div class="%s_basic_vertical__size_table_container"><table class="%s_basic_vertical__size_table js-global-size-table">'
              '%s%s</table></div><div class="%s__size_bottom_info"> 단위: cm 사이즈 비교 바로가기 </div>'
              '<div class="%s__size_description">- 사이즈는 재는 사람, 측정 위치에 따라 1~3cm 오차가 생길 수 있습니다.<br>- 모니터에 따라 색상 차이가 있을 수 있습니다.</div>'
              '<div class="%s__info"><div class="%s__info_title"> 상품 고시정보 </div><div class="%s__info_content">%s</div></div>%s</div>'
              ) % (p, p, p, head, rows, p, p, p, p, p, info, prop)
    return ('\nvar args = {\n  url: "/roem.com/fit/products/%s/combined_fit_product",\n  updates: %s,\n  controller: "fit_products",\n'
            '  action: "combined_fit_product",\n  no_history: true\n};\nlib.history.push(args);\n') % (number, json.dumps({'.fit_product_combined_detail__fit_product_section': markup}))


PAGES = {'6642': coat, '6605': lambda: coat(6605, ('(60)Charcoal', '(64)Cream')), '6568': ivory,
         '7000': lambda: coat(7000).replace('RMJHG4VA11', 'RMJHG4VA110')}
SEARCH = {'RMJHG4VA11': ['6642', '6605', '7000'], 'RMJHG4VR16': ['6568']}


def fake_check(url, **kw):
    tint = zlib.crc32(url.encode()) & 0xFFFFFF
    size = (800, 4000) if ('NNEditor' in url or 'imghub' in url) else (1000, 1000)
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
    spec = importlib.util.spec_from_file_location('roem_test', ROOT / 'brands/roem_official.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RoemTest(unittest.TestCase):
    def setUp(self):
        self.m = load()
        self.searches, self.checked, self.crema_calls = [], [], []

        def get_html(ctx, url, hosts, **kw):
            if 'cre.ma' in url:
                self.assertEqual(hosts, ('fit3.cre.ma',))
                self.assertEqual(kw['headers']['X-Requested-With'], 'XMLHttpRequest')
                number = url.split('/products/')[1].split('/')[0]
                self.crema_calls.append(number)
                if number == '6568':
                    raise self.m.CrawlError('HTTP 404: ' + url)
                return crema(number), url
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

    def test_multicolour_goes_to_manual_with_crema_notice_and_size_table(self):
        ctx = self.run_crawl('RMJHG4VA11')
        self.assertEqual(self.searches, ['RMJHG4VA11'])
        self.assertFalse(ctx.rows)
        self.assertTrue(ctx.unmapped)
        colors = ctx.unmapped[0]['colors']
        self.assertEqual([(c['color_name'], c['color_code']) for c in colors],
                         [('Light Yellow', '31'), ('Charcoal', '60'), ('Cream', '64'), ('Back', '19')])
        record = ctx.unmapped[0]['record']
        self.assertEqual((record['product_code'], record['product_name'], record['price'], record['regular_price'], record['size']),
                         ('RMJHG4VA11', '카라 미디코트', 159200, 199000, 'S(085),M(088),L(091),XS(082)'))
        self.assertEqual(record['원본 상품명'], '[올데이코트] 카라 미디코트 RMJHG4VA11')
        self.assertFalse([u for u in ctx.unmapped if 'RMJHG4VA110' in u['record']['원본 상품명']])  # 다른 품번 제외
        detail = ctx.unmapped[0]['detail']
        for url in DETAIL[1:]:
            self.assertIn(url, detail)
        self.assertIn(SITE + DETAIL[0], detail)
        self.assertNotIn('notice.svg', detail)
        for text in ('상품정보고시', '제조사 또는 수입자', '㈜이랜드월드', '겉감 모 : 66%, 폴리에스터 : 30% / 안감 폴리에스터 : 100%',
                     '사이즈 정보', '소매길이', '82.7', '단위: cm', '1~3cm 오차', '두께감', '보통'):
            self.assertIn(text, detail)
        self.assertNotIn('두꺼움', detail)  # 선택되지 않은 특성값 제외
        self.assertEqual(self.crema_calls[:2], ['6642', '6605'])
        self.assertFalse(ctx.failures)

    def test_single_colour_auto_and_missing_crema_is_warning_only(self):
        ctx = self.run_crawl('RMJHG4VR16')
        self.assertEqual(len(ctx.rows), 1)
        row = ctx.rows[0]
        self.assertEqual((row['color'], row['color_name'], row['color_code'], row['size'], row['price']),
                         ('Ivory (39)', 'Ivory', '39', 'S(085),M(088),L(091)', 99500))
        self.assertTrue(row['main_image'].endswith('8e65bfa3ea2171202194777e67dbc35e.jpg'))
        self.assertIn('RMJHG4VR16_800.jpg', row['detail_page'])
        self.assertNotIn('상품정보고시', row['detail_page'])
        self.assertTrue(any('크리마 핏' in m and '실패' in m for m in ctx.logs))

    def test_product_link_input(self):
        ctx = self.run_crawl('https://roem.com/product/부클-하이넥-미디코트-rmjhg4vr16/6568/category/1/display/11/')
        self.assertFalse(self.searches)
        self.assertEqual(ctx.rows[0]['product_code'], 'RMJHG4VR16')

    def test_crema_parser_on_real_shape(self):
        html = self.m.crema_updates(crema('6642'))
        self.assertIn('상품 고시정보', html)
        with self.assertRaises(self.m.CrawlError):
            self.m.crema_updates('<html>error</html>')


if __name__ == '__main__':
    unittest.main()
