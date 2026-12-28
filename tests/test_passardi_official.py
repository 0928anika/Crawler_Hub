"""파사디(psdg-passardi.com, 고도몰) 오프라인 검사 — 2026-12-17 검색·상세 HTML 중 수집에 쓰는 부분만 발췌."""
import io
import json
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
from crawler_sdk import CrawlContext  # noqa: E402
import passardi_official as m  # noqa: E402

FIX = ROOT / 'tests' / 'fixtures' / 'passardi'
SITE = 'https://www.psdg-passardi.com'
GODO = 'https://godomall-storage.cdn-nhncommerce.com/b56ef62b5fcee1ff643f57447fe839dc/goods/'
EDITOR = 'https://cdn-saas-web-219-28.cdn-nhncommerce.com/passardi94_godomall_com/data/editor/goods/261123/'


def png(seed, size):
    im = Image.new('RGB', size, 'white')
    ImageDraw.Draw(im).rectangle((size[0] // 5, size[1] // 6, size[0] * 4 // 5, size[1] * 5 // 6), fill=((seed * 53) % 255, (seed * 97) % 255, 40))
    buf = io.BytesIO(); im.save(buf, 'PNG'); return buf.getvalue()


IMAGES = {
    GODO + '1000002040/image/magnify/1000002040_magnify_058.png': png(1, (600, 600)),
    GODO + '1000002041/image/magnify/1000002041_magnify_047.png': png(2, (600, 600)),
    EDITOR + '82a8f786d7d71cd4e39eb0eb650865bf_175725.png': png(3, (860, 860)),
    EDITOR + '42f5d04bfeb6e824f3335902481749c0_175725.png': png(4, (860, 860)),
    EDITOR + '1335d518093bff3533fd2556f3639447_175726.png': png(5, (860, 860)),
    EDITOR + '5ddf1d2d14d12aba9f02d54029640dfd_175922.png': png(6, (860, 860)),
    EDITOR + '27f9acca96fd15f71ccfebc0e8c03fb7_175922.png': png(7, (860, 860)),
    EDITOR + 'f7a8ae9a05f693ead1d63ba38eacbf48_175922.png': png(8, (860, 860)),
}


class Passardi(unittest.TestCase):
    def run_crawl(self, code, pages=None, transform=None):
        pages = pages or {'1000002040': 'p40', '1000002041': 'p41'}
        fetched = []

        def fetch(ctx, url, hosts, **kw):
            fetched.append(url)
            if '/goods/goods_search.php' in url:
                body = (FIX / 'search.html').read_bytes()
            else:
                no = url.split('goodsNo=')[-1]
                if no not in pages:
                    raise m.CrawlError('HTTP 404: ' + url)
                body = (FIX / (pages[no] + '.html')).read_bytes()
                if transform:
                    body = transform(body.decode('utf-8'), no).encode('utf-8')
            return body, url, 'text/html; charset=utf-8'

        def check(url, **kw):
            if url in IMAGES:
                with Image.open(io.BytesIO(IMAGES[url])) as im:
                    w, h, f = im.width, im.height, im.format
                return dict(status='accessible', data=IMAGES[url], reasons=[], url=url, final_url=url, warnings=[], width=w, height=h, format=f)
            return dict(status='inaccessible', data=None, reasons=['404'], url=url, final_url=url, warnings=[])
        meta = json.loads((ROOT / 'brands' / 'passardi_official.json').read_text(encoding='utf-8'))
        events, error = [], None
        selected = ['size', 'price', 'regular_price', 'category', 'main_image', 'additional_images', 'detail_page']
        with tempfile.TemporaryDirectory() as folder, patch.object(m, 'fetch', fetch), patch.object(m, 'check_public_image', check):
            ctx = CrawlContext('unused', Path(folder) / 'r.xlsx', 0, selected, meta['output_headers'], lambda: None,
                               lambda kind, **data: events.append((kind, data)), input_item={'품번': code},
                               mapping_mode=meta['mapping_mode'], image_mode=meta['image_mode'])
            try:
                m.crawl(ctx)
                ctx.finish()
            except Exception as exc:  # noqa: BLE001
                error = exc
        heads = [d['row'] for k, d in events if k == 'row' and d.get('header')]
        rows = [dict(dict(zip(heads[-1], d['row'])), _unmapped=d.get('unmapped')) for k, d in events if k == 'row' and not d.get('header')]
        logs = [d.get('message', '') for k, d in events if k == 'log']
        return rows, [d['message'] for k, d in events if k == 'item_failure'], error, fetched, logs

    def test_code_collects_colour_pages_automatically(self):
        rows, failures, error, fetched, logs = self.run_crawl('P26WSL553M')
        self.assertIsNone(error, failures)
        self.assertEqual([(r['품번'], r['색상명'], r['사이즈'], r['판매가'], r['정상가'], r['상품명']) for r in rows],
                         [('P26WSL553M', 'BLACK', 'SMALL,MEDIUM,LARGE', 289800, 414000, '오비 로고 일자통 팬츠'),
                          ('P26WSL553M', 'BEIGE', 'SMALL,MEDIUM,LARGE', 289800, 414000, '오비 로고 일자통 팬츠')])
        self.assertTrue(all(r['_unmapped'] is None for r in rows))
        black, beige = rows
        self.assertEqual(beige['대표이미지'], GODO + '1000002040/image/magnify/1000002040_magnify_058.png')
        extras = beige['추가이미지'].split(',')
        self.assertEqual(len(extras), 5)
        self.assertEqual(extras[:3], [EDITOR + '82a8f786d7d71cd4e39eb0eb650865bf_175725.png', EDITOR + '42f5d04bfeb6e824f3335902481749c0_175725.png',
                                      EDITOR + '1335d518093bff3533fd2556f3639447_175726.png'])
        self.assertTrue(all('1000002041' not in u and '175922' not in u for u in [beige['대표이미지']] + extras))  # 다른 색 사진 안 섞임
        self.assertEqual(black['대표이미지'], GODO + '1000002041/image/magnify/1000002041_magnify_047.png')
        html = beige['상세페이지 HTML']
        self.assertIn('175725.png', html)
        self.assertIn('175922.png', html)   # 두 색상 페이지 본문 합침
        self.assertNotIn('data:image', html)
        self.assertTrue(any('본문 내장 이미지' in l for l in logs))

    def test_goods_number_input_and_unknown_code(self):
        rows, failures, error, fetched, _ = self.run_crawl('1000002041')
        self.assertIsNone(error, failures)
        self.assertEqual([r['색상명'] for r in rows], ['BLACK'])
        self.assertFalse(any('goods_search' in u for u in fetched))
        rows, failures, error, _, _ = self.run_crawl('P26ZZZ999X')
        self.assertIsNotNone(error)
        self.assertEqual(rows, [])

    def test_duplicate_colour_page_skipped(self):
        rows, failures, error, _, logs = self.run_crawl('P26WSL553M', transform=lambda text, no: text.replace('BLACK', 'BEIGE'))
        self.assertIsNone(error, failures)
        self.assertEqual([r['색상명'] for r in rows], ['BEIGE'])
        self.assertTrue(any('중복 상품 페이지' in l for l in logs))

    def test_input_only_rejects_empty_and_matches_exact_model(self):
        sku = '9X-1'
        rows, failures, error, fetched, _ = self.run_crawl(' \u200b9x-1 ', transform=lambda text, no: text.replace('P26WSL553M', sku))
        self.assertIsNone(error, failures)
        self.assertEqual([r['품번'] for r in rows], [sku, sku])
        self.assertEqual(sum('goods_search' in u for u in fetched), 1)
        rows, _, error, fetched, _ = self.run_crawl('P26WSL55')
        self.assertFalse(rows)
        self.assertIn('자체상품코드', str(error))
        self.assertTrue(any('keyword=P26WSL55' in url for url in fetched))
        _, _, error, fetched, _ = self.run_crawl('12345')
        self.assertTrue(any('keyword=12345' in url for url in fetched))

    def test_official_product_link_only_reads_that_color(self):
        rows, failures, error, fetched, _ = self.run_crawl(SITE + '/goods/goods_view.php?goodsNo=1000002040&cateCd=1')
        self.assertIsNone(error, failures)
        self.assertEqual([r['색상명'] for r in rows], ['BEIGE'])
        self.assertEqual(len(fetched), 1)
        self.assertEqual(m.goods_number('https://other.example/goods/goods_view.php?goodsNo=1000002040'), '')

    def test_multi_color_page_keeps_sizes_and_slashes(self):
        def options(text, no):
            return (text.replace('사이즈/컬러', '색상/사이즈').replace('SMALL/BLACK', 'I/BEIGE/SMALL')
                    .replace('MEDIUM/BLACK', 'C/GREY/MEDIUM').replace('LARGE/BLACK', 'C/GREY/LARGE'))
        rows, failures, error, _, _ = self.run_crawl('1000002041', transform=options)
        self.assertIsNone(error, failures)
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(r['_unmapped'] for r in rows))
        palette = rows[0]['_unmapped']['colors']
        self.assertEqual([(c['color_name'], c['size']) for c in palette], [('I/BEIGE', 'SMALL'), ('C/GREY', 'MEDIUM,LARGE')])

    def test_partial_image_error_cache_and_length(self):
        asset = next(iter(IMAGES.values()))
        ok = dict(status='accessible', data=asset, width=600, height=600, format='PNG')
        ctx, cache = Mock(), {}
        good = GODO + 'photo.png'
        with patch.object(m, 'check_public_image', side_effect=[TimeoutError(), ok]) as get:
            self.assertEqual(m.detail_images(ctx, [GODO+'bad.png',good], cache), [good])
            self.assertEqual(m.screen_shots(ctx, [good], cache), [good])
            self.assertEqual(get.call_count, 2)
        self.assertIn('200자', m.shot_problem(ok, GODO + 'a' * 210))

    def test_metadata(self):
        meta = json.loads((ROOT / 'brands' / 'passardi_official.json').read_text(encoding='utf-8'))
        self.assertEqual((meta['id'], meta['mapping_mode'], meta['hybrid_mapping'], meta['image_mode']), ('passardi_official', 'manual', True, 'url'))


CHART_2041 = (['사이즈', '총장', '허리둘레', '엉덩이둘레', '앞밑위길이', '밑단둘레',
               'SMALL', '102', '70', '94', '27,5', '64',
               'MEDIUM', '103', '75', '99', '28.2', '66.5',
               'LARGE', '104', '80', '104', '28.9', '69'],
              ['SIZE SPEC', '(단위 : CM)'], ['앞: 나일론 85, 폴리우레탄 15', '뒤: 폴리에스터 95, 폴리우레탄 5'],
              ['-사이즈 측정 단위는 CM이며, 제품/소재별 측정 위치에 따라 약간의 오차가 있을 수 있습니다.',
               '-모니터 및 컴퓨터 사양에 따라 보이는 컬러가 실제와 다를 수 있습니다.'])


def fake_ocr(cells, above, side, below, full_words=None):
    """tiles[0] = 칸선 지운 표 전체 이미지(단어 위치로 칸 배정), 그 뒤 칸 하나씩, 위·옆·아래 글 줄."""
    def ocr(ctx, tiles, work):
        texts = [{'text': '', 'words': full_words or []}] + cells + above + side + below
        assert len(tiles) == len(texts) + 2 + len(side), (len(tiles), len(texts))
        return dict(enumerate(texts))
    return ocr


def words_for(blob, cells):
    """실제 Windows OCR이 표 전체 이미지에서 돌려줄 단어 위치를 흉내: 칸 가운데에 그 칸 글자."""
    gray = m.flat_gray(blob)
    hlines, vlines = m.chart_grid(gray)
    _, factor = m.full_chart_image(gray, hlines, vlines)
    cols = len(vlines) - 1
    words = []
    for i, text in enumerate(cells):
        r, c = divmod(i, cols)
        x0, x1 = vlines[c][2], vlines[c + 1][1]
        y0, y1 = hlines[r][2], hlines[r + 1][1]
        if text:
            words.append({'t': text, 'x': (x0 + 10) * factor, 'y': (y0 + 8) * factor, 'w': (x1 - x0 - 20) * factor, 'h': (y1 - y0 - 16) * factor})
    return words


class PassardiSizeChart(unittest.TestCase):
    def ctx(self):
        c = Mock(); c.logs = []
        c.log.side_effect = lambda msg, level='INFO': c.logs.append((level, msg))
        return c

    def test_chart_image_rebuilt_as_table(self):
        blob = (FIX / 'sizechart_1000002041.png').read_bytes()
        html = m.size_chart_html(self.ctx(), blob, ocr=fake_ocr(*CHART_2041))
        self.assertIn('<h3>SIZE SPEC</h3><p>(단위 : CM)</p>', html)
        self.assertIn('<thead><tr><th>사이즈</th><th>총장</th><th>허리둘레</th><th>엉덩이둘레</th><th>앞밑위길이</th><th>밑단둘레</th></tr></thead>', html)
        self.assertIn('<tr><th>SMALL</th><td>102</td><td>70</td><td>94</td><td>27.5</td><td>64</td></tr>', html)   # 27,5 → 27.5
        self.assertIn('<tr><th>LARGE</th><td>104</td><td>80</td><td>104</td><td>28.9</td><td>69</td></tr>', html)
        self.assertIn('<p>앞: 나일론 85, 폴리우레탄 15</p><p>뒤: 폴리에스터 95, 폴리우레탄 5</p>', html)
        self.assertIn('오차가 있을 수 있습니다', html)
        from detail_store import excel_detail
        cell = excel_detail('<div>' + html + '</div>')[0]
        self.assertIn('<th', cell)
        self.assertIn('28.9', cell)

    def test_material_lines_below_table_stay_separate(self):
        """소재 4줄 중 마지막 줄이 표 아래로 내려온 사이즈표(1000002061): 소재·안내문이 한 줄로 섞이지 않고 모두 보존."""
        side = ['표면: 폴리에스터 92, 폴리우레탄 8', '이면: 폴리에스터 94, 폴리우레탄 6', '배색1: 아크릴 85, 모 15', '배색2: 레이온 67, 폴리에스터 25, 폴리우레탄 8']
        below = ['-사이즈 측정 단위는 CM이며, 제품/소재별 측정 위치에 따라 약간의 오차가 있을 수 있습니다.',
                 '-모니터 및 컴퓨터 사양에 따라 보이는 컬러가 실제와 다를 수 있습니다.']
        cells = ['사이즈', '총장', '어깨넓이', '가슴둘레', '밑단둘레', '소매길이',
                 'SMALL', '55', '58', '107', '95', '47', 'MEDIUM', '58', '60.4', '114', '102', '48']
        html = m.size_chart_html(self.ctx(), (FIX / 'sizechart_1000002061.png').read_bytes(),
                                 ocr=fake_ocr(cells, ['SIZE SPEC', '(단위 : CM)'], side, below))
        self.assertIn(''.join('<p>' + t + '</p>' for t in side + below), html)
        self.assertIn('<tr><th>MEDIUM</th><td>58</td><td>60.4</td><td>114</td><td>102</td><td>48</td></tr>', html)

    def test_whole_table_ocr_fills_cells_windows_could_not_read_alone(self):
        """회사 PC 증상: 칸 하나씩 OCR하면 짧은 숫자가 빈칸 → 표 전체 OCR 단어 위치로 채움."""
        blob = (FIX / 'sizechart_1000002041.png').read_bytes()
        cells = CHART_2041[0]
        blank = [''] * len(cells)
        words = words_for(blob, [c.replace('27,5', '27.5') for c in cells])
        html = m.size_chart_html(self.ctx(), blob, ocr=fake_ocr(blank, *CHART_2041[1:], full_words=words))
        self.assertIn('<tr><th>SMALL</th><td>102</td><td>70</td><td>94</td><td>27.5</td><td>64</td></tr>', html)
        self.assertIn('<th>엉덩이둘레</th>', html)
        # 한쪽만 읽혀도 됨: 전체 OCR이 놓친 칸은 칸 하나 OCR 결과로
        partial = words_for(blob, [c if i % 2 else '' for i, c in enumerate(cells)])
        html = m.size_chart_html(self.ctx(), blob, ocr=fake_ocr([c if not i % 2 else '' for i, c in enumerate(cells)], *CHART_2041[1:], full_words=partial))
        self.assertIn('<tr><th>LARGE</th><td>104</td><td>80</td><td>104</td><td>28.9</td><td>69</td></tr>', html)

    def test_q26fwv641x_table_material_and_notes_from_whole_table_ocr(self):
        """Q26FWV641X(1000002009) 사이즈표: 표 + 오른쪽 소재(나일론 100) + 아래 유의사항까지. 줄 하나씩 OCR이 모두 비어도 표 전체 OCR로."""
        blob = (FIX / 'sizechart_1000002009.png').read_bytes()
        gray = m.flat_gray(blob)
        hlines, vlines = m.chart_grid(gray)
        _, factor = m.full_chart_image(gray, hlines, vlines)
        cells = ['사이즈', '총장', '어깨너비', '가슴둘레', '밑단둘레', '95', '64.5', '44', '110', '107', '100', '66', '46', '115', '112',
                 '105', '67.5', '48', '120', '117', '110', '69.5', '50.5', '127', '124']
        words = words_for(blob, cells)
        notes = ['-사이즈 측정 단위는 CM이며, 제품/소재별 측정 위치에 따라 약간의 오차가 있을 수 있습니다.',
                 '-모니터 및 컴퓨터 사양에 따라 보이는 컬러가 실제와 다를 수 있습니다.']
        for text, box in [('SIZE SPEC', (242, 17, 344, 34)), ('(단위 : CM)', (499, 60, 563, 72)), ('나일론 100', (679, 85, 746, 99)),
                          (notes[0], (24, 258, 505, 270)), (notes[1], (24, 284, 385, 296))]:
            x0, y0, x1, y1 = box
            words.append({'t': text, 'x': x0 * factor, 'y': y0 * factor, 'w': (x1 - x0) * factor, 'h': (y1 - y0) * factor})
        html = m.size_chart_html(self.ctx(), blob, ocr=fake_ocr([''] * 25, ['', ''], [''], ['', ''], full_words=words))
        self.assertIn('<h3>SIZE SPEC</h3><p>(단위 : CM)</p>', html)
        self.assertIn('<tr><th>110</th><td>69.5</td><td>50.5</td><td>127</td><td>124</td></tr>', html)
        self.assertIn('</table><p>나일론 100</p><p>' + notes[0] + '</p><p>' + notes[1] + '</p>', html)

    def test_header_from_original_scale_repairs_missing_short_word(self):
        blob = (FIX / 'sizechart_1000002041.png').read_bytes()
        cells = list(CHART_2041[0]); cells[1] = ''
        def ocr(ctx, tiles, work):
            readings = fake_ocr(cells, *CHART_2041[1:])(ctx, tiles, work)
            index = 1 + len(cells) + sum(len(lines) for lines in CHART_2041[1:]) + 1
            readings[index] = {'words': [dict(t='총장', x=175, y=35, w=30, h=16)]}
            return readings
        markup = m.size_chart_html(self.ctx(), blob, ocr=ocr)
        self.assertIn('<th>총장</th>', markup)

    def test_common_number_misreads(self):
        self.assertEqual(m.number_cell('6S'), '65')
        self.assertEqual(m.number_cell('2B.5'), '28.5')
        self.assertEqual(m.number_cell('104.'), '104')
        self.assertIsNone(m.number_cell('SMALL'))

    def test_unreadable_number_drops_table(self):
        cells = list(CHART_2041[0]); cells[9] = '9A'
        ctx = self.ctx()
        self.assertEqual(m.size_chart_html(ctx, (FIX / 'sizechart_1000002041.png').read_bytes(), ocr=fake_ocr(cells, *CHART_2041[1:])), '')
        self.assertTrue(any('글자 확인 실패' in msg and '9A' in msg for _, msg in ctx.logs))

    def test_missed_decimal_point_drops_table(self):
        cells = list(CHART_2041[0]); cells[22] = '289'   # 28.9 → 289
        ctx = self.ctx()
        self.assertEqual(m.size_chart_html(ctx, (FIX / 'sizechart_1000002041.png').read_bytes(), ocr=fake_ocr(cells, *CHART_2041[1:])), '')
        self.assertTrue(any('차이 큼' in msg for _, msg in ctx.logs))

    def test_not_a_table_or_no_ocr(self):
        buf = io.BytesIO(); Image.new('RGB', (800, 300), 'white').save(buf, 'PNG')
        self.assertEqual(m.size_chart_html(self.ctx(), buf.getvalue(), ocr=fake_ocr([], [], [], [])), '')
        self.assertEqual(m.size_chart_html(self.ctx(), (FIX / 'sizechart_1000002041.png').read_bytes(), ocr=lambda *a: {}), '')

    def test_crawl_puts_rebuilt_chart_in_detail(self):
        import base64
        chart = base64.b64encode((FIX / 'sizechart_1000002041.png').read_bytes()).decode()
        original = (FIX / 'p41.html').read_text(encoding='utf-8')
        page_with_chart = original.replace('data:image/png;base64,AAAA', 'data:image/png;base64,' + chart)
        self.assertNotEqual(page_with_chart, original)
        with patch.object(m, 'ocr_tiles', fake_ocr(*CHART_2041)):
            rows, failures, error, _, logs = Passardi().run_crawl('1000002041', transform=lambda text, no: page_with_chart)
        self.assertIsNone(error, failures)
        html = rows[0]['상세페이지 HTML']
        self.assertIn('앞밑위길이', html)
        self.assertIn('27.5', html)
        self.assertIn('175922.png', html)
        self.assertNotIn('base64', html)


if __name__ == '__main__':
    unittest.main()
