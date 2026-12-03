"""에스콰이아(esquire.co.kr) 크롭 — 2026-12-03 실사이트 구조(1532 YXBS602CA 등)를 흉내 낸 fixture + 합성 상세 이미지로 검사."""
import hashlib
import importlib.util
import io
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'tests')]
from PIL import Image, ImageDraw  # noqa: E402

import cafe24_page as fx  # noqa: E402

ESM = 'https://ai.esmplus.com/(esquire)/ESQ'
IMG = 'https://ecimg.cafe24img.com/pg2565b84445070019/esquire01/web/product'


def boot(number, code, name, color_name=None, sizes=('225', '230', '235', '240', '245', '250')):
    """실제 1532 마크업: 사이즈 옵션만, 상품코드 행, 대표 1장, 상세 = 상품코드_1 + 공용 여백 M1~M3 + _2 + _3 (+시즌 배너)."""
    detail = ('<center><img ec-data-src="%s/26W/EQ_26WF.jpg"><br><img ec-data-src="%s/26W/%s_1.jpg"><br>' % (ESM, ESM, code) +
              ''.join('<img ec-data-src="%s/25SS/M%d.jpg"><br>' % (ESM, i) for i in (1, 2, 3)) +
              '<img ec-data-src="%s/26W/%s_2.jpg"><br><img ec-data-src="%s/26W/%s_3.jpg"><br>'
              '<center><button>상세정보 펼쳐보기 </button></center></center>' % (ESM, code, ESM, code))
    options = [('색상', [color_name])] if color_name else []
    options.append(('사이즈', list(sizes)))
    names = (['색상', '사이즈'] if color_name else ['사이즈'])
    stock = [(names, ([color_name, s] if color_name else [s]), 49000, 'T', 'T') for s in sizes]
    return fx.page(number=number, name=name, code_label='상품코드', code=code, price=49000, custom=150000, brand='SIMPLET by ESQUIRE',
                   options=options, stock=stock, og=IMG + '/big/20261127/%s.jpg' % code.lower(),
                   gallery=['//ecimg.cafe24img.com/pg2565b84445070019/esquire01/web/product/small/20261127/%s.jpg' % code.lower()], detail=detail)


PAGES = {'1532': lambda: boot(1532, 'YXBS602CA', '에스콰이아 심플릿 여성 모아 스티치 퍼 부츠 카멜'),
         '1531': lambda: boot(1531, 'YXBS601GY', '에스콰이아 심플릿 여성 모아 스티치 퍼 부츠 그레이'),
         '1510': lambda: boot(1510, 'EQFWBS884BK', '에스콰이아 여성 양가죽 큐빅 스트랩 앵클 부츠'),
         '1511': lambda: boot(1511, 'EQFWBS884BR', '에스콰이아 여성 양가죽 큐빅 스트랩 앵클 부츠 브라운'),
         '1450': lambda: boot(1450, 'EIHB751GR', '에스콰이아 by 여성 조이 미니 토트백 그린', color_name='그린', sizes=('FREE',))}
SEARCH = {'YXBS602': ['1532', '1531'], 'EQFWBS884': ['1510', '1511', '1532'], 'EIHB751': ['1450']}


def jpeg(image):
    buf = io.BytesIO()
    image.save(buf, 'JPEG', quality=85)
    return buf.getvalue()


def text_band(draw, y, x0=380, x1=620, h=24):
    for x in range(x0, x1, 18):
        draw.rectangle((x, y, x + 10, y + h), fill=(30, 30, 30))


def detail_image(url, seed):
    if url.endswith('_1.jpg'):  # 소개 글 + COLOR 견본 3개(색상명 글자)
        image = Image.new('RGB', (1000, 1483), (255, 255, 255))
        draw = ImageDraw.Draw(image)
        for y in (90, 160, 260, 300, 340):
            text_band(draw, y)
        for i, x in enumerate((40, 370, 700)):
            draw.rectangle((x, 900, x + 260, 1080), fill=(120 + 30 * i, 80, 40))
            text_band(draw, 1120, x + 40, x + 220)
        return jpeg(image)
    if url.endswith('_2.jpg'):  # 상품 컷 그리드(글자 없음)
        image = Image.new('RGB', (1000, 2476), (255, 255, 255))
        draw = ImageDraw.Draw(image)
        draw.rectangle((50, 30, 950, 930), fill=(140, 90, 50))
        for row in range(3):
            for col in range(2):
                x, y = 30 + col * 490, 980 + row * 495
                draw.rectangle((x, y, x + 450, y + 470), fill=(100 + 20 * row, 70 + 30 * col, 40))
        return jpeg(image)
    if url.endswith('_3.jpg'):  # 위쪽 상품 사진 + PRODUCT INFORMATION 글자 + 측정 그림
        image = Image.new('RGB', (1000, 2669), (255, 255, 255))
        draw = ImageDraw.Draw(image)
        draw.rectangle((150, 30, 850, 700), fill=(140, 90, 50))
        for y in range(900, 1300, 60):
            text_band(draw, y, 60, 400)
            text_band(draw, y, 560, 900)
        draw.rectangle((200, 1500, 800, 2200), fill=(150, 100, 60))
        text_band(draw, 2260, 300, 700)
        return jpeg(image)
    return jpeg(Image.new('RGB', (700, 5), (255, 255, 255)))  # M1~M3 여백, 배너


def fake_check(url, **kw):
    if '/web/product/' in url:
        tint = zlib.crc32(url.encode()) & 0xFFFFFF
        data = jpeg(Image.new('RGB', (600, 750), ((tint >> 16) & 255, 90, tint & 255)))
    else:
        data = detail_image(url, url)
    with Image.open(io.BytesIO(data)) as im:
        w, h = im.size
    return dict(status='accessible', url=url, final_url=url, data=data, reasons=[], warnings=[], width=w, height=h, format='JPEG')


class Ctx:
    def __init__(self, code, folder, selected=('size', 'price', 'regular_price', 'category', 'main_image', 'additional_images', 'detail_page')):
        self.product_code, self.selected = code, set(selected)
        self.output_dir, self.task_id = folder, 't1'
        self.rows, self.failures, self.logs = [], [], []
        self.folder = Path(folder) / 'img'
        self.folder.mkdir(parents=True, exist_ok=True)

    def enabled(self, key): return key in self.selected
    def checkpoint(self): pass
    def stage(self, *_): pass
    def log(self, message, *_): self.logs.append(message)
    def fail_item(self, message): self.failures.append(message)

    def save_image(self, source, crop=None):
        image = source.crop(tuple(crop)) if crop else source
        w, h = image.size
        if min(w, h) < 500 or max(w, h) / min(w, h) > 1.8:
            raise ValueError('규격 미달 %dx%d' % (w, h))
        data = jpeg(image.convert('RGB'))
        path = self.folder / (hashlib.sha256(data).hexdigest()[:16] + '.jpg')
        path.write_bytes(data)
        return path

    def emit_local_image(self, record, colors, image_path, mapped_color=None, mapping_evidence='', shared_detail_html=''):
        if mapped_color is not None:
            assert mapped_color in colors and mapping_evidence
        self.rows.append(dict(record=record, colors=colors, mapped=mapped_color, source=record['크롭 원본 이미지'], detail=shared_detail_html))


def load():
    spec = importlib.util.spec_from_file_location('esquire_test', ROOT / 'brands/esquire_official_crop.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class EsquireCropTest(unittest.TestCase):
    def setUp(self):
        self.m = load()
        self.tmp = tempfile.TemporaryDirectory()
        self.requested = []

        def get_html(ctx, url, hosts, **kw):
            if '/product/search.html' in url:
                return fx.search_page(SEARCH.get(url.split('keyword=')[1], [])), url
            return PAGES[url.split('product_no=')[1]](), url
        self.m.get_html = get_html
        self.m.check_public_image = lambda url, **kw: (self.requested.append(url), fake_check(url))[1]
        self.m.ocr_tiles = lambda ctx, tiles, work: {}

    def tearDown(self):
        self.tmp.cleanup()

    def run_crawl(self, code, **kw):
        ctx = Ctx(code, self.tmp.name, **kw)
        self.m.crawl(ctx)
        return ctx

    def test_single_colour_page_premaps_gallery_and_text_free_detail_only(self):
        ctx = self.run_crawl('YXBS602')  # 기본 품번(색상 앞)이 기본 입력
        camel = {'color_name': '카멜', 'color_code': 'CA'}
        self.assertEqual(ctx.rows[0]['colors'], [camel])
        by = lambda suffix: [r for r in ctx.rows if r['source'].endswith(suffix)]
        self.assertEqual([r['mapped'] for r in by('ya.jpg') + by('ca.jpg')], [camel])  # 갤러리 대표 1장
        self.assertGreaterEqual(len(by('_2.jpg')), 5)
        self.assertTrue(all(r['mapped'] == camel for r in by('_2.jpg')))
        self.assertTrue(by('_1.jpg') or by('_3.jpg'))
        self.assertTrue(all(r['mapped'] is None for r in by('_1.jpg') + by('_3.jpg')))  # 글자 섞인 이미지 → 미선택
        record = ctx.rows[0]['record']
        self.assertEqual((record['product_code'], record['size'], record['price'], record['regular_price']),
                         ('YXBS602', '225,230,235,240,245,250', 49000, 150000))
        self.assertEqual(record['product_name'], '심플릿 여성 모아 스티치 퍼 부츠 카멜')
        detail = ctx.rows[0]['detail']
        for part in ('YXBS602CA_1.jpg', 'YXBS602CA_2.jpg', 'YXBS602CA_3.jpg'):  # _3 = 상품정보·사이즈 가이드
            self.assertIn(part, detail)
        self.assertNotIn('M1.jpg', detail)
        self.assertNotIn('EQ_26WF', detail)
        self.assertFalse([u for u in self.requested if '/M1.jpg' in u or 'EQ_26WF' in u])
        self.assertFalse(ctx.failures)

    def test_base_code_collects_each_colour_page_and_skips_other_styles(self):
        ctx = self.run_crawl('EQFWBS884')
        palette = ctx.rows[0]['colors']
        self.assertEqual(palette, [{'color_name': '', 'color_code': 'BK'}, {'color_name': '브라운', 'color_code': 'BR'}])
        mapped = {r['mapped']['color_code'] for r in ctx.rows if r['mapped']}
        self.assertEqual(mapped, {'BK', 'BR'})
        self.assertFalse([r for r in ctx.rows if 'YXBS602CA' in r['source']])

    def test_colour_option_used_when_present(self):
        ctx = self.run_crawl('EIHB751GR')
        self.assertEqual(ctx.rows[0]['colors'], [{'color_name': '그린', 'color_code': 'GR'}])

    def test_detail_cuts_kept_when_detail_page_not_selected(self):
        ctx = self.run_crawl('YXBS602', selected=('main_image', 'additional_images'))
        self.assertTrue([r for r in ctx.rows if r['source'].endswith('_2.jpg')])
        self.assertEqual(ctx.rows[0]['detail'], '')
        self.assertNotIn('detail_page', ctx.rows[0]['record'])

    def test_full_code_input_limits_to_that_colour_and_keeps_base_code(self):
        for code in ('YXBS602CA', 'YXBS602_CA'):
            ctx = self.run_crawl(code)
            self.assertEqual(ctx.rows[0]['colors'], [{'color_name': '카멜', 'color_code': 'CA'}])
            self.assertEqual(ctx.rows[0]['record']['product_code'], 'YXBS602')

    def test_title_colour_only_for_colour_words(self):
        self.assertEqual(self.m.title_color('에스콰이아 여성 양가죽 큐빅 스트랩 앵클 부츠'), '')
        self.assertEqual(self.m.title_color('… 미들부츠 다크브라운'), '다크브라운')


if __name__ == '__main__':
    unittest.main()
