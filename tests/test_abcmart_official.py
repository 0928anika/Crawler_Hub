"""ABC마트 — 2026-12-30 실사이트 JSON 응답 값(쓰는 항목만 추림)으로 확인."""
import hashlib
import html
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup
from openpyxl import load_workbook
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
import abcmart_official as a
from crawler_sdk import CrawlContext

META = json.loads((ROOT / 'brands/abcmart_official.json').read_text('utf-8'))
IMG = 'https://image.a-rt.com/art/product/'
FIELDS = ['main_image', 'additional_images', 'size', 'price', 'regular_price', 'category', 'detail_page']


def info(no, style, name, color, kind, category, price, normal, sell, brand, photos, opts):
    return dict(prdtNo=no, styleInfo=style, prdtName=name, prdtColorInfo=color, sellStatCode='10001', optnSetupTypeCode=kind,
                stdCtgrNameInline=category, displayProductPrice=price, productPrice=dict(normalAmt=normal, sellAmt=sell), brand=dict(brandName=brand),
                productImageExtra=[dict(fileType='I', imageUrl=IMG + p, prdtRltnFileSeq=i) for i, p in enumerate(photos)],
                productOption=[dict(optnName=n, addOptn2Text=s, sortSeq=i, useYn='Y', orderPsbltQty=0 if n == '270' else 9, optionPrice=dict(optnAddAmt=0))
                               for i, (n, s) in enumerate(opts)])


SHOES = '220 225 230 235 240 245 250 255 260 265 270 275 280 290 300'.split()
TEE = '의류 > 상의 > 반팔티셔츠'
BAG = ('DR6091', '나이키 브라질리아 JDI 미니 백팩')
INFO = {i['prdtNo']: i for i in (
    info('1010107968', 'A10349C', '척테일러 몰든 스트리트 화이트', 'WHITE/BLACK', '10000', '신발 > 스니커즈 > 캔버스/단화', 69000, 69000, 69000, '컨버스',
         ['2024/06/59595_1718851313078.jpg', '2024/06/51357_1718851313331.jpg', '2024/06/19872_1718851313502.jpg'], [(s, None) for s in SHOES]),
    info('1010120985', *BAG, '104', '10000', '잡화 > 가방 > 백팩', 25000, 39000, 27000, '나이키', ['2026/02/05773_1770370050162.jpg'], [('FREE', None)]),
    info('1010107449', *BAG, '019', '10000', '잡화 > 가방 > 백팩', 27000, 39000, 27000, '나이키', ['2024/07/20547_1720158223328.jpeg', '2024/07/62649_1720158223665.jpg'], [('FREE', None)]),
    info('7000043532', 'AST3676', '앨빈클로 SUBMERGE 반팔티 AST3676 (2COLOR)', 'MULTI', '10001', TEE, 27900, 47900, 27900, '앨빈클로',
         ['2026/06/05488_1781250053204.jpg', '2026/06/69735_1781250053347.jpg'], [(c, s) for c in ('화이트', '블랙') for s in ('M', 'L', 'XL')]),
    info('7000045041', 'BK4206W', '[우먼] 바켄 스트라이프 크롭 반팔티셔츠 BK4206 (3COLOR)', 'MULTI', '10000', TEE, 29900, 49900, 29900, '바켄',
         ['2026/09/07874_1789102876711.jpg'], [('그레이', 'W'), ('레드', 'W'), ('네이비', 'W')]),
    info('7000044607', 'RD26SSF3204', '체리 재즈 클럽 그래픽 반팔티 (네이비)', '멀티', '10000', TEE, 21600, 36000, 21600, '로아드로아',
         ['2026/08/84339_1787127069783.jpg'], [(s, '') for s in ('S', 'M', 'L', 'XL', '2XL')]))}
WORKS = 'https://worksby0.cafe24.com/ROIDESROIS/2023SS/DETAIL/'


def detail(markup, notice, guide=''):
    return dict(sizeChartDispYn='Y' if guide else 'N', detail=dict(prdtDtlInfo=markup), notice=[dict(infoNotcName=k, prdtAddInfo=v) for k, v in notice],
                **({'sizeGuide': dict(imageUrl=guide)} if guide else {}))


BAG_DETAIL = detail(html.escape('<div style="text-align:center;"><img alt="" src="https://image.a-rt.com/art/editor/202602/1770370047524.jpg" /></div>\r\n'), [('소재', '폴리에스터'), ('색상', '104')])
DETAIL = {
    '1010107968': detail(html.escape('<div style="text-align:center;"><img alt="" src="https://image.a-rt.com/art/editor/202406/1718851291478.jpg" style="width: 900px; height: 8260px;" /></div>\r\n'),
                         [('소재', '면'), ('색상', 'WHITE/BLACK'), ('굽높이', '뒷굽:2.3cm'), ('제조국', '베트남')],
                         'https://image.a-rt.com//art/product/sizechart/202605/1778203199247.png'),
    '1010120985': BAG_DETAIL, '1010107449': BAG_DETAIL,
    '7000043532': detail(html.escape('<div><img src="https://alvinclo.speedgabia.com/ex/brand_s2.jpg" /><br />\r\n<img src="https://bakken.speedgabia.com/alvin/ast3676_1.jpg" /><br />'
                                     '<img src="https://alvinclo.speedgabia.com/ex/customercenter.jpg" /></div>'), [('소재', '면 100%'), ('제조년월', '내용없음')]),
    '7000045041': detail('<center>    <img src="https://bakken.speedgabia.com/page/bk4206w_1.jpg">    <br>    <img src="https://bakken.speedgabia.com/page/bakken_brand_banner.jpg">'
                         '    <br>    <img src="https://bakken.speedgabia.com/page/bakken_info.jpg"></center>', [('소재', '면 100%')]),
    '7000044607': detail(f'<center><img src="{WORKS}TOP/RD26SSF3204.jpg"></center><center><img src="{WORKS}INFO/RD26SSF3204.jpg"></center>'
                         f'<center><img src="{WORKS}roidesrois_INFO(NEW).jpg"></center>', [('소재', '면 35%  폴리에스터 65%'), ('색상', '네이비')])}
ROWS = {'A10349C': [('1010107968', 'A10349C', 'WHITE')], '1010107968': [('1010107968', 'A10349C', 'WHITE')],
        'DR6091': [('1010120985', 'DR6091', 'BEIGE'), ('1010107449', 'DR6091', 'PURPLE')],
        'AST3676': [('7000043532', 'AST3676', 'MULTI')], 'BK4206W': [('7000045041', 'BK4206W', 'MULTI')],
        'RD26SSF3204': [('7000044607', 'RD26SSF3204', 'MULTI')], 'A1034': [('1010107968', 'A10349C', 'WHITE')]}


class Response(io.BytesIO):
    def __init__(self, url, data):
        super().__init__(json.dumps(data).encode())
        self.url = url

    def geturl(self):
        return self.url


class Site:
    def __init__(self, status=0):
        self.calls, self.status = [], status

    def open(self, request, timeout=0):
        url = request.full_url
        parts = urlsplit(url)
        q = {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.calls.append(parts.path)
        assert request.get_header('X-requested-with') == 'XMLHttpRequest'  # 없으면 사이트가 HTML을 돌려줌
        if self.status:
            raise a.HTTPError(url, self.status, 'blocked', {}, None)
        if parts.path.endswith('/list'):
            rows = ROWS.get(q['searchWord'], [])
            grand = {'10002': 2} if q['searchWord'].startswith('CW2288') else {}
            return Response(url, dict(SEARCH_COUNT=len(rows), GROUP_COUNT_CHNNL_NO=grand, SEARCH=[dict(PRDT_NO=n, STYLE_INFO=s, COLOR_ID=k) for n, s, k in rows]))
        return Response(url, (DETAIL if parts.path.endswith('/detail') else INFO).get(q['prdtNo']))


def photo(url, **_):
    out = io.BytesIO()
    Image.new('RGB', (1200, 1200), tuple(hashlib.md5(url.encode()).digest()[:3])).save(out, 'JPEG')
    return dict(status='accessible', data=out.getvalue(), reasons=[])


def run(code, fields=FIELDS, site=None):
    site, events = site or Site(), []
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'r.xlsx'
        ctx = CrawlContext(path, path, 0, fields, META['output_headers'], lambda: None, lambda kind, **d: events.append((kind, d)),
                           {'품번': code}, mapping_mode=META['mapping_mode'])
        error = None
        with patch.object(a, 'urlopen', site.open), patch.object(a, 'check_public_image', photo), patch.object(a, 'PAGE_GAP', 0), patch.object(a.time, 'sleep'):
            try:
                a.crawl(ctx)
                ctx.finish()
            except RuntimeError as exc:
                error = str(exc)
        rows = []
        if path.exists():
            book = load_workbook(path, read_only=True)
            values = list(book['결과'].values)
            book.close()
            rows = [dict(zip(values[0], v)) for v in values[1:]]
    return rows, error, site, events


class AbcMartTests(unittest.TestCase):
    def test_shoes_one_style_one_colour(self):
        rows, error, site, _ = run('a10349c')
        self.assertIsNone(error)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r['품번'], r['상품명'], r['색상'], r['사이즈'], r['판매가'], r['정상가'], r['카테고리'], r['브랜드'], r['상품코드']),
                         ('A10349C', '척테일러 몰든 스트리트 화이트', 'WHITE/BLACK', ','.join(SHOES), 69000, 69000, '신발 > 스니커즈 > 캔버스/단화', '컨버스', '1010107968'))
        self.assertEqual(r['대표이미지'], IMG + '2024/06/59595_1718851313078.jpg')
        self.assertEqual(len(r['추가이미지'].split(',')), 5)
        self.assertNotIn(r['대표이미지'], r['추가이미지'])
        body = BeautifulSoup(r['상세페이지 HTML'], 'html.parser')
        self.assertEqual([i['src'] for i in body.select('img')], ['https://image.a-rt.com/art/editor/202406/1718851291478.jpg',
                                                                 'https://image.a-rt.com/art/product/sizechart/202605/1778203199247.png'])
        self.assertIn('굽높이|뒷굽:2.3cm|제조국|베트남', body.get_text('|', strip=True))
        self.assertEqual(site.calls, ['/display/search-word/result-total/list', '/product/info', '/product/info/detail'])

    def test_same_style_code_gives_every_colour_with_displayed_price(self):
        rows, error, _, _ = run('DR6091')
        self.assertIsNone(error)
        self.assertEqual([(r['색상'], r['색상명'], r['색상코드'], r['사이즈'], r['판매가'], r['정상가']) for r in rows],
                         [('BEIGE (104)', 'BEIGE', '104', 'FREE', 25000, 39000), ('PURPLE (019)', 'PURPLE', '019', 'FREE', 27000, 39000)])

    def test_colour_suffix_product_number_and_link(self):
        rows, error, _, _ = run('DR6091-019', ['price'])
        self.assertEqual(([r['색상코드'] for r in rows], error), (['019'], None))
        for code in ('1010107968', 'https://abcmart.a-rt.com/product?prdtNo=1010107968&rcmdProdYn=N'):
            rows, error, _, _ = run(code, ['price'])
            self.assertEqual(([r['상품코드'] for r in rows], error), (['1010107968'], None))
        rows, error, _, _ = run('DR6091-777', ['price'])
        self.assertFalse(rows)
        self.assertIn('104, 019', error)

    def test_multi_colour_page_goes_to_mapping_with_sizes_per_colour(self):
        rows, error, _, events = run('AST3676')
        self.assertIsNone(error)
        mapped = [d['unmapped'] for k, d in events if k == 'row' and 'unmapped' in d]
        self.assertEqual(len(mapped), 2)
        self.assertEqual([(c['color_name'], c['size']) for c in mapped[0]['colors']], [('화이트', 'M,L,XL'), ('블랙', 'M,L,XL')])
        self.assertEqual(rows[0]['상품명'], 'SUBMERGE 반팔티 (2COLOR)')
        shared = mapped[0]['shared_detail_html']
        self.assertIn('ast3676_1.jpg', shared)
        for junk in ('brand_s2', 'customercenter', '내용없음'):
            self.assertNotIn(junk, shared)
        rows, error, _, _ = run('AST3676', ['size', 'price'])  # 이미지를 안 고르면 색상별 행으로 바로 완료
        self.assertEqual(([(r['색상'], r['사이즈']) for r in rows], error), ([('화이트', 'M,L,XL'), ('블랙', 'M,L,XL')], None))

    def test_colour_only_option_never_becomes_a_size(self):
        rows, error, _, events = run('BK4206W')
        self.assertIsNone(error)
        mapped = next(d['unmapped'] for k, d in events if k == 'row' and 'unmapped' in d)
        self.assertEqual([(c['color_name'], c['size']) for c in mapped['colors']], [('그레이', ''), ('레드', ''), ('네이비', '')])
        self.assertFalse(rows[0]['사이즈'])
        self.assertTrue(any('사이즈는 사이트에 표시되지 않습니다' in d.get('message', '') for _, d in events))
        self.assertNotIn('bakken_', mapped['shared_detail_html'])

    def test_vendor_single_colour_uses_the_disclosed_colour(self):
        rows, error, _, _ = run('RD26SSF3204')
        self.assertIsNone(error)
        self.assertEqual([(r['색상'], r['사이즈']) for r in rows], [('네이비', 'S,M,L,XL,2XL')])
        self.assertIn('INFO/RD26SSF3204.jpg', rows[0]['상세페이지 HTML'])
        self.assertNotIn('roidesrois_INFO', rows[0]['상세페이지 HTML'])

    def test_failures_say_why(self):
        rows, error, _, _ = run('CW2288-111')
        self.assertFalse(rows)
        self.assertIn('그랜드스테이지에는 2건', error)
        self.assertIn('찾지 못했습니다', run('A1034')[1])           # 비슷한 코드(A10349C)를 대신 넣지 않음
        self.assertIn('판매가 종료', run('1010999999')[1])
        self.assertIn('입력하세요', run('https://example.com/?prdtNo=1010107968')[1])
        rows, error, site, _ = run('DR6091', site=Site(403))
        self.assertIn('접속을 막았습니다', error)
        self.assertEqual(len(site.calls), 1)                          # 차단되면 재시도하지 않음

    def test_numbers_only_need_no_photo_or_detail_requests(self):
        _, error, site, _ = run('DR6091', ['price'])
        self.assertIsNone(error)
        self.assertNotIn('/product/info/detail', site.calls)

    def test_vendor_option_and_colour_variants_seen_live(self):
        class Ctx:
            notes = []

            def log(self, message, level='INFO'):
                self.notes.append(message)

        def read(kind, pairs):
            return a.options(Ctx(), dict(optnSetupTypeCode=kind, productOption=[dict(optnName=n, addOptn2Text=s, sortSeq=i) for i, (n, s) in enumerate(pairs)]))

        self.assertEqual(read('10001', [('FREE', '')]), (['FREE'], {}))
        self.assertEqual(read('10001', [('단품', None)]), (['단품'], {}))
        self.assertEqual(read('10001', [('XS', None), ('S', None)]), (['XS', 'S'], {}))
        self.assertEqual(read('10001', [('화이트', None), ('블랙', None)]), ([], {'화이트': [], '블랙': []}))
        self.assertEqual(read('10001', [('퓨어밀크', 'S'), ('퓨어밀크', 'M'), ('슈가밀크', 'S')]), ([], {'퓨어밀크': ['S', 'M'], '슈가밀크': ['S']}))
        self.assertEqual(read('10001', [('블랙S', ''), ('블랙M', ''), ('베이지S', '')]), ([], {'블랙': ['S', 'M'], '베이지': ['S']}))
        self.assertEqual(read('10001', [('S', '블랙'), ('M', '블랙'), ('S', '화이트')]), ([], {'블랙': ['S', 'M'], '화이트': ['S']}))
        for name, color, expected in (('세미 베이직 비니 (네이비)', '멀티', '네이비'), ('G LOGO GRAPHIC BALL CAP-BLACK', '전체 색상', 'BLACK'),
                                      ('Chubasco logo cap CBC16007 Beige', '멀티', 'Beige'), ('공용 자카드 비니 C76CU2279010', '멀티', '멀티'),
                                      ('스트라이프 반팔 (2COLOR)', 'MULTI', 'MULTI')):
            self.assertEqual(a.product_color(Ctx(), dict(prdtName=name, prdtColorInfo=color), dict(COLOR_ID='MULTI'), {}), (expected, ''))

    def test_only_shared_vendor_images_are_dropped(self):
        for name in ('TOP.jpg', 'BOTTOM.jpg', 'AC_top.jpg', 'detail_blank.jpg', '2022_0415_delivery_notice.jpg', '4D5120G-UB1_pdp_event_Basic.jpg',
                     '4D5120G-UB1_pdp_brand_introduction_Basic.jpg', 'bakken_info.jpg'):
            self.assertTrue(a.COMMON_IMAGE.search(name), name)
        for name in ('CBC16007-info.jpg', '4D5120G-UB1_pdp_info.jpg', '4D5120G-UB1_pdp_size.jpg', 'AM238506_sizeinfo.jpg', 'BD2SCPU001_intro_01.jpg',
                     'RD26SSF3204.jpg', '양말_상세페이지_정보고시_클로버_포장-06.jpg', '1782096734828.jpg'):
            self.assertFalse(a.COMMON_IMAGE.search(name), name)

    def test_products_with_a_word_or_repeated_style_code_are_kept_apart(self):
        twin = dict(INFO['7000043532'], prdtNo='7000043599')
        with patch.dict(INFO, {'7000043599': twin, '7000031973': dict(INFO['7000044607'], prdtNo='7000031973', styleInfo='모자')}), \
             patch.dict(DETAIL, {'7000043599': DETAIL['7000043532'], '7000031973': DETAIL['7000044607']}), \
             patch.dict(ROWS, {'AST3676': ROWS['AST3676'] + [('7000043599', 'AST3676', 'MULTI')]}):
            rows, error, _, _ = run('AST3676')
            self.assertIsNone(error)
            self.assertEqual({r['품번'] for r in rows}, {'7000043532', '7000043599'})
            self.assertEqual([r['품번'] for r in run('7000031973', ['price'])[0]], ['7000031973'])

    def test_size_words(self):
        for good in ('220', '90', 'XL', '2XL', 'FREE', 'S/M', '100(L)', 'M(95)', '3-4', '22.5cm', 'XXL', 'S(24)', 'J(18)', '3호', '024', 'OS'):
            self.assertTrue(a.SIZE_WORD.match(good), good)
        for bad in ('그레이', '01 화이트3P', 'BLACK', 'MINT', '블랙'):
            self.assertFalse(a.SIZE_WORD.match(bad), bad)


if __name__ == '__main__':
    unittest.main()
