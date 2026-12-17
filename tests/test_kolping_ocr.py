"""콜핑 OCR 추천 버전(kolping_official_ocr) 오프라인 검사.

2026-12-08 실조회한 KVP9610M(틸로(남)) 상세 통이미지 구조(758px 폭: 큰 착용 컷 → 색상별 라인업(약 220px, 저장 규격 미달)
+ 바로 아래 '블랙_BLK · 베이지_BEI · 네이비_NVY' → 디테일 컷)를 본뜬 fixture. 옵션은 영문(BLACK/BEIGE/NAVY).
Windows OCR은 가짜 함수로 대체한다.
"""
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_oberon_brands import ALL, ROOT, CrawlContext, load  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

BLACK, BEIGE, NAVY = (25, 25, 25), (205, 185, 150), (35, 45, 95)
SEEN = []


def jpeg(img):
    buf = io.BytesIO()
    img.save(buf, 'JPEG', quality=92)
    return buf.getvalue()


def product_shot(color, size=(1000, 1000)):
    img = Image.new('RGB', size, 'white')
    ImageDraw.Draw(img).rectangle((200, 150, 800, 900), fill=color)
    return jpeg(img)


def strip():
    img = Image.new('RGB', (758, 2900), 'white')
    d = ImageDraw.Draw(img)
    d.rectangle((300, 40, 460, 70), fill=(20, 20, 20))              # 제목 (폭 161)
    d.rectangle((120, 150, 640, 950), fill=NAVY)                    # 착용 컷(네이비) 521x801
    for (l, r), c in (((19, 219), BLACK), ((279, 479), BEIGE), ((539, 739), NAVY)):  # 라인업 201x601
        d.rectangle((l, 1100, r, 1700), fill=c)
    for cx, half in ((119, 45), (379, 50), (639, 55)):              # 블랙_BLK / 베이지_BEI / 네이비_NVY (폭 91·101·111)
        d.rectangle((cx - half, 1740, cx + half, 1762), fill=(20, 20, 20))
    d.rectangle((120, 1900, 640, 2700), fill=BEIGE)                 # 디테일 컷(베이지)
    return jpeg(img)


class KolpingOcrRecommend(unittest.TestCase):
    def run_crawl(self, ocr, colors=('BLACK', 'BEIGE', 'NAVY'), model='KVP9610M'):
        module = load('kolping_official_ocr')
        module.ocr_tiles = ocr
        stock = {}
        for n, color in enumerate(colors):
            for m, size in enumerate(('76', '79')):
                stock['P' + str(n) + str(m)] = {'option_name_original': ['색상', '사이즈'], 'option_value_orginal': [color, size], 'option_price': 89000}
        page = ('<html><head><meta property="og:image" content="https://ekolping.co.kr/web/product/big/main.jpg">'
                '<meta property="product:price:amount" content="89000"></head><body>'
                "<script>var product_name = '틸로(남)'; var option_stock_data = '"
                + json.dumps(stock, ensure_ascii=False).replace('"', '\\"') + "';</script>"
                '<div class="infoArea"><table><tr><th>모 델 명</th><td>' + model + '</td></tr></table></div>'
                '<div class="xans-product-addimage"><img src="//ekolping.co.kr/web/product/extra/small/ex1.jpg"></div>'
                '<ul option_title="색상">' + ''.join('<li option_value="' + c + '" link_image=""></li>' for c in colors) + '</ul>'
                '<div id="prdDetail"><img ec-data-src="https://sno525570-sno525570.ktcdn.co.kr/prodDetail/apparel_top_sp.jpg">'
                '<img ec-data-src="https://sno525570-sno525570.ktcdn.co.kr/prodDetail/KVP9610M_spec.jpg"></div>'
                # 실사이트 고시표: th 없이 td.td2/td.td3, 첫 줄은 colspan 안내 (2026-12-08 BFA3273U)
                '<center><table id="desctable"><tbody><tr><td colspan="2" class="td1">※ 상품정보는 상품정보제공고시에 따라 작성되었습니다.</td></tr>'
                '<tr><td class="td2">모델명</td><td class="td3">' + model + '</td></tr>'
                '<tr><td class="td2">소재</td><td class="td3">폴리에스터 100%</td></tr>'
                '<tr><td class="td2">제조국</td><td class="td3">베트남</td></tr></tbody></table></center></body></html>')
        routes = {
            'https://ekolping.co.kr/product/search.html?keyword=KVP9610M':
                '<ul class="prdList"><li><a href="/product/detail.html?product_no=18982">틸로(남)</a></li></ul>',
            'https://ekolping.co.kr/product/detail.html?product_no=18982': page,
            'https://ekolping.co.kr/web/product/big/main.jpg': product_shot(NAVY),
            'https://ekolping.co.kr/web/product/extra/big/ex1.jpg': product_shot(BLACK),
            'https://sno525570-sno525570.ktcdn.co.kr/prodDetail/KVP9610M_spec.jpg': strip(),
        }
        fetched = []

        def request(ctx, url, limit=0, optional=False, site_only=True, timeout=25):
            url = module.public_url(url)
            fetched.append(url)
            if url not in routes:
                if optional:
                    return None
                raise module.CrawlError('HTTP 404: ' + url)
            value = routes[url]
            return value if isinstance(value, bytes) else value.encode()
        module.request = request
        meta = json.loads((ROOT / 'brands' / 'kolping_official_ocr.json').read_text(encoding='utf-8'))
        events, error = [], None
        with tempfile.TemporaryDirectory() as folder:
            ctx = CrawlContext('unused', Path(folder) / 'result.xlsx', 0, ALL, meta['output_headers'], lambda: None,
                               lambda kind, **data: events.append((kind, data)), input_item={'품번': 'KVP9610M'},
                               mapping_mode=meta['mapping_mode'], image_mode=meta['image_mode'])
            try:
                module.crawl(ctx)
                ctx.finish()
            except Exception as exc:
                error = exc
        rows = [d for k, d in events if k == 'row' and not d.get('header')]
        headers = ([d['row'] for k, d in events if k == 'row' and d.get('header')] or [[]])[-1]
        records = [dict(dict(zip(headers, d['row'])), _unmapped=d.get('unmapped')) for d in rows]
        return records, [d['message'] for k, d in events if k == 'item_failure'], error, fetched

    @staticmethod
    def chosen(row):
        info = row['_unmapped']
        pid = info.get('preassigned_color_id')
        return next((c['color_name'] for c in info['colors'] if c.get('id') == pid), pid) if pid else None

    def test_korean_code_labels_map_english_options(self):
        SEEN.clear()
        table = {161: '틸로', 91: '블랙_BLK', 101: '베이지_BEI', 111: '네이비_NVY'}
        widths = {}

        def ocr(ctx, tiles, work):
            SEEN.append(sorted(t.width for t in tiles))
            out = {}
            for i, t in enumerate(tiles):
                out[i] = next((v for k, v in table.items() if abs(t.width - 18 - k) <= 2), '')  # 758px 폭 → 양쪽 여백 9px
                widths[t.width] = out[i]
            return out
        rows, failures, error, fetched = self.run_crawl(ocr)
        self.assertIsNone(error, (failures, SEEN))
        self.assertFalse(any('apparel_top_sp' in u for u in fetched))    # 공통 배너 제외
        picks = [self.chosen(r) for r in rows]
        self.assertEqual(len(rows), 4, (picks, SEEN, widths))           # 갤러리 2 + 착용 컷 + 디테일 컷 (라인업은 저장 안 함)
        self.assertEqual(picks, ['NAVY', 'BLACK', 'NAVY', 'BEIGE'], (SEEN, widths, [r['OCR 근거'] for r in rows]))
        self.assertTrue(any('한글 표기' in r['OCR 근거'] or '약어' in r['OCR 근거'] for r in rows))
        self.assertIn('제조국', rows[0]['상세페이지 HTML'])
        self.assertIn('폴리에스터 100%', rows[0]['상세페이지 HTML'])
        self.assertEqual(rows[0]['상품명'], '틸로(남)')

    def test_abbreviation_only_still_maps(self):
        module = load('kolping_official_ocr')
        colors = [{'color_name': n, 'color_code': ''} for n in ('BLACK', 'BEIGE', 'NAVY')]
        for text, want in (('블랙_BLK', 'BLACK'), ('BEI', 'BEIGE'), ('네이비', 'NAVY'), ('그레이_GRY', None)):
            got, why = module.match_color(text, colors)
            self.assertEqual(got and got['color_name'], want, (text, why))

    def test_wrong_model_is_rejected(self):
        rows, failures, error, _ = self.run_crawl(lambda ctx, tiles, work: {}, model='KVP9999M')
        self.assertEqual(rows, [])
        self.assertTrue(failures or error)

    def test_no_ocr_means_manual(self):
        rows, failures, error, _ = self.run_crawl(lambda ctx, tiles, work: {})
        self.assertIsNone(error, failures)
        self.assertTrue(rows)
        self.assertTrue(all(self.chosen(r) is None for r in rows))

    def test_separate_brand(self):
        meta = json.loads((ROOT / 'brands' / 'kolping_official_ocr.json').read_text(encoding='utf-8'))
        self.assertEqual((meta['id'], meta['script'], meta['image_mode']), ('kolping_official_ocr', 'kolping_official_ocr.py', 'local'))


if __name__ == '__main__':
    unittest.main()
