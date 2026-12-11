"""토토헤로스(totoheros.co.kr, Cafe24) 오프라인 검사.

2026-12-10 실사이트 구조(브라우저로 상품 14개 확인)를 본뜬 fixture:
- 상품명에 품번 없음, 품번 = #detail1 .cont 상세 통이미지 파일명(/2026/detail/12672122021_01.jpg)
- 공통 /notice.jpg·/CS_01.jpg, 추가 이미지 첫 칸 product/small(대표 썸네일), 추가 첫 장 = 대표와 같은 사진
- 검색 결과 링크의 cate_no로 상세를 열어야 실제 분류(Outerwear), 번호로만 열면 기획전 경로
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

SITE = 'https://totoheros.co.kr'
WEB = SITE + '/web/product/'


def photo(seed, size=(1000, 1000), quality=90, crop=0, background=(255, 255, 255)):
    img = Image.new('RGB', size, background)
    d = ImageDraw.Draw(img)
    d.rectangle((150 + seed * 7 % 200, 120, 450 + seed * 7 % 200, 900), fill=((seed * 53) % 200, (seed * 97) % 200, (seed * 31) % 200))
    d.ellipse((600 - seed * 5 % 150, 200, 900 - seed * 5 % 150, 700), fill=((seed * 17) % 255, 90, (seed * 71) % 255))
    if crop:
        w, h = img.size
        img = img.crop((crop, crop, w - crop, h - crop)).resize((750, 750))
    buf = io.BytesIO()
    img.save(buf, 'JPEG', quality=quality)
    return buf.getvalue()


def stock(colors, sizes):
    data = {}
    for i, (c, s) in enumerate((c, s) for c in colors for s in sizes):
        data['P%04d' % i] = {'option_name_original': ['색상', '사이즈'], 'option_value_orginal': [c, s], 'is_display': 'T', 'is_selling': 'T'}
    return json.dumps(json.dumps(data, ensure_ascii=False))[1:-1]


def detail_page(no, name, code, year, colors, sizes, seed, cate_path, price='89,900원', custom='179,800원'):
    main = WEB + 'big/202611/m' + no + '.jpg'
    thumb = WEB + 'small/202611/t' + no + '.jpg'
    extras = [WEB + 'extra/small/20261119/e' + no + '_%d.jpg' % i for i in range(3)]
    cats = ''.join('<li><a href="#">' + c + '</a></li>' for c in ['홈'] + cate_path)
    html = ('<html><head><meta property="og:image" content="쇼핑몰 소개 이미지 경로"></head><body><script>\n'
            "var product_name = '" + name + "';\nvar product_price = '89900';\nvar option_stock_data = '" + stock(colors, sizes) + "';\n</script>"
            '<div class="xans-element- xans-product xans-product-headcategory path"><ol>' + cats + '</ol></div>'
            '<div class="xans-element- xans-product xans-product-detail detailArea"><div class="xans-product-image prd_img_wrap">'
            '<div id="prdDetailImg"><img src="' + main + '" class="BigImage"></div></div>'
            '<div class="xans-element- xans-product xans-product-addimage"><ul class="swiper-wrapper">'
            '<li class="swiper-slide"><img src="' + thumb + '" class="ThumbImage"></li>'
            + ''.join('<li class="swiper-slide"><img src="' + e + '" class="ThumbImage"></li>' for e in extras) + '</ul></div>'
            '<div class="infoArea"><span id="span_product_price_custom"><strike>' + custom + '</strike></span>'
            '<strong id="span_product_price_text">' + price + ' </strong></div></div>'
            '<div id="detail1" class="detail_section"><div class="detail_tabWrap"><ul class="detail_tab"><li class="on"><a>DETAIL INFO</a></li></ul></div>'
            '<div class="cont"><center><img src="/notice.jpg"><br></center> <center><img src="/' + year + '/detail/' + code + '_01.jpg"><br></center>'
            ' <center><img src="/CS_01.jpg"><br></center></div></div>'
            '<div id="detail2" class="detail_section"><div class="cont">상품결제정보 고액결제의 경우…</div></div></body></html>')
    images = {main: photo(seed), thumb: photo(seed, crop=60),                          # 썸네일 = 대표를 잘라 줄인 것
              WEB + 'extra/big/20261119/e' + no + '_0.jpg': photo(seed, quality=70),  # 추가 첫 장 = 대표와 같은 사진, 다른 파일
              WEB + 'extra/big/20261119/e' + no + '_1.jpg': photo(seed + 11, background=(150, 120, 90)),  # 모델·연출컷(배경 있음) → 제외
              WEB + 'extra/big/20261119/e' + no + '_2.jpg': photo(seed + 23),
              SITE + '/notice.jpg': photo(99, (860, 573)), SITE + '/CS_01.jpg': photo(98, (800, 908)),
              SITE + '/' + year + '/detail/' + code + '_01.jpg': photo(seed + 5, (860, 14488))}
    return html, images


def search_page(*links):
    return '<div class="xans-search-result"><ul class="prdList">' + ''.join('<li><a href="' + l + '">상품</a></li>' for l in links) + '</ul></div>'


class Totoheros(unittest.TestCase):
    def run_crawl(self, code, routes, images):
        module = load('totoheros_official')
        module.REQUEST_GAP = 0
        module.CATE.clear()
        fetched = []

        def fetch_text(ctx, url, limit=0):
            fetched.append(url)
            if url not in routes:
                raise module.CrawlError('HTTP 404: ' + url)
            return routes[url], url

        def check(url, **kw):
            if url in images:
                return dict(status='accessible', data=images[url], reasons=[], url=url, final_url=url, warnings=[])
            return dict(status='inaccessible', data=None, reasons=['404'], url=url, final_url=url, warnings=[])
        module.fetch_text = fetch_text
        module.check_public_image = check
        meta = json.loads((ROOT / 'brands' / 'totoheros_official.json').read_text(encoding='utf-8'))
        events, error = [], None
        with tempfile.TemporaryDirectory() as folder:
            ctx = CrawlContext('unused', Path(folder) / 'r.xlsx', 0, ALL, meta['output_headers'], lambda: None,
                               lambda kind, **data: events.append((kind, data)), input_item={'품번': code},
                               mapping_mode=meta['mapping_mode'], image_mode=meta['image_mode'])
            try:
                module.crawl(ctx)
                ctx.finish()
            except Exception as exc:
                error = exc
        heads = [d['row'] for k, d in events if k == 'row' and d.get('header')]
        rows = [dict(dict(zip(heads[-1], d['row'])), _unmapped=d.get('unmapped')) for k, d in events if k == 'row' and not d.get('header')]
        logs = [d.get('message', '') for k, d in events if k == 'log']
        return rows, [d['message'] for k, d in events if k == 'item_failure'], error, fetched, logs

    def hatti(self):
        routes, images = {}, {}
        html, imgs = detail_page('7748', 'TH하티롱점퍼', '12672122021', '2026', ['블랙', '베이지', '아이보리'],
                                 ['100', '110', '120', '130', '140', '150'], 10, ['Outerwear'])
        routes[SITE + '/product/detail.html?product_no=7748&cate_no=24'] = html
        routes[SITE + '/product/detail.html?product_no=7748'] = html.replace('<li><a href="#">Outerwear</a></li>',
                                                                            '<li><a href="#">기획전</a></li><li><a href="#">해비아우터</a></li>')
        routes[SITE + '/product/search.html?keyword=12672122021'] = search_page('/product/detail.html?product_no=7748&cate_no=24&display_group=1')
        images.update(imgs)
        return routes, images

    def test_multi_colour_product_goes_to_manual_mapping(self):
        routes, images = self.hatti()
        rows, failures, error, fetched, logs = self.run_crawl('12672122021', routes, images)
        self.assertIsNone(error, failures)
        self.assertTrue(rows and all(r['_unmapped'] for r in rows))
        info = rows[0]['_unmapped']
        self.assertEqual([c['color_name'] for c in info['colors']], ['블랙', '베이지', '아이보리'])
        self.assertEqual({c['size'] for c in info['colors']}, {'100,110,120,130,140,150'})
        row = rows[0]
        self.assertEqual((row['품번'], row['상품명'], row['판매가'], row['정상가'], row['카테고리']),
                         ('12672122021', 'TH하티롱점퍼', 89900, 179800, 'Outerwear'))
        self.assertEqual(row['사이즈'], '100,110,120,130,140,150')
        self.assertIn('블랙: 100:있음', row['색상별 사이즈 재고'])
        # 사진: 대표 + 서로 다른 추가 2장. 썸네일(small)·같은 사진 재업로드(extra 첫 장) 제외
        self.assertEqual(len(rows), 2, logs)  # 대표 + 흰 배경 추가 1장 (모델컷·썸네일·재업로드 제외)
        self.assertTrue(any('모델·연출컷' in m for m in logs), logs)
        detail = info['shared_detail_html']
        self.assertIn(SITE + '/2026/detail/12672122021_01.jpg', detail)
        self.assertNotIn('notice.jpg', detail)
        self.assertNotIn('CS_01', detail)
        self.assertTrue(any('같은 사진' in m for m in logs), logs)
        self.assertIn(SITE + '/product/detail.html?product_no=7748&cate_no=24', fetched)

    def test_number_input_searches_code_for_real_category(self):
        routes, images = self.hatti()
        rows, failures, error, fetched, logs = self.run_crawl('7748', routes, images)
        self.assertIsNone(error, failures)
        self.assertEqual(rows[0]['카테고리'], 'Outerwear')  # 기획전 > 해비아우터 아님
        self.assertEqual(fetched[:3], [SITE + '/product/detail.html?product_no=7748', SITE + '/product/search.html?keyword=12672122021',
                                       SITE + '/product/detail.html?product_no=7748&cate_no=24'])

    def test_duplicate_listings_merge_and_other_codes_are_dropped(self):
        routes, images = {}, {}
        for no, code in (('5946', '12472110062'), ('5944', '12472110062'), ('5941', '12472110099')):
            html, imgs = detail_page(no, 'TH프랭크조거팬츠', code, '2024', ['베이지', 'D그레이', '아이보리'], ['100', '110'], 30, ['Bottoms'],
                                     price='24,000원', custom='59,800원')
            routes[SITE + '/product/detail.html?product_no=' + no + '&cate_no=26'] = html
            images.update(imgs)
        # 5944는 5946과 같은 사진(중복 등록)
        for i in range(3):
            images[WEB + 'extra/big/20261119/e5944_%d.jpg' % i] = images[WEB + 'extra/big/20261119/e5946_%d.jpg' % i]
        images[WEB + 'big/202611/m5944.jpg'] = images[WEB + 'big/202611/m5946.jpg']
        routes[SITE + '/product/search.html?keyword=12472110062'] = search_page(
            *('/product/detail.html?product_no=%s&cate_no=26&display_group=1' % n for n in ('5946', '5944', '5941')))
        rows, failures, error, fetched, logs = self.run_crawl('12472110062', routes, images)
        self.assertIsNone(error, failures)
        self.assertEqual(len(rows), 2, logs)  # 두 상품이 한 묶음, 사진 중복 없이(모델컷 제외) 2장
        self.assertEqual({r['카테고리'] for r in rows}, {'Bottoms'})
        self.assertEqual([c['color_name'] for c in rows[0]['_unmapped']['colors']], ['베이지', 'D그레이', '아이보리'])
        self.assertTrue(any('중복 등록' in m for m in logs), logs)
        self.assertTrue(any('5941' in m and '12472110099' in m for m in logs), logs)  # 다른 품번 제외

    def test_single_colour_product_is_automatic(self):
        routes, images = {}, {}
        html, imgs = detail_page('5843', 'TH예스오버롤스키복', '12472111012', '2024', ['오렌지'], ['S', 'M', 'L'], 50, ['Bottoms'],
                                 price='68,000원', custom='170,000원')
        routes[SITE + '/product/detail.html?product_no=5843&cate_no=26'] = html
        routes[SITE + '/product/search.html?keyword=12472111012'] = search_page('/product/detail.html?product_no=5843&cate_no=26&display_group=1')
        images.update(imgs)
        rows, failures, error, _, logs = self.run_crawl('12472111012', routes, images)
        self.assertIsNone(error, failures)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertIsNone(row['_unmapped'])
        self.assertEqual((row['색상명'], row['사이즈'], row['판매가'], row['정상가']), ('오렌지', 'S,M,L', 68000, 170000))
        self.assertEqual(row['대표이미지'], WEB + 'big/202611/m5843.jpg')
        self.assertEqual(row['추가이미지'].split(','), [WEB + 'extra/big/20261119/e5843_2.jpg'] * 5)  # 모델컷(_1) 제외, 5칸 반복
        self.assertIn('12472111012_01.jpg', row['상세페이지 HTML'])

    def test_single_colour_duplicate_listings_give_one_row(self):
        routes, images = {}, {}
        for no in ('6446', '6445'):
            html, imgs = detail_page(no, 'TH레이스반타이즈', '12092307027', '2020', ['오프화이트'], ['S', 'M'], 60, ['Accessorise'])
            routes[SITE + '/product/detail.html?product_no=' + no + '&cate_no=169'] = html
            images.update(imgs)
        routes[SITE + '/product/search.html?keyword=12092307027'] = search_page(
            '/product/detail.html?product_no=6446&cate_no=169&display_group=1', '/product/detail.html?product_no=6445&cate_no=169&display_group=1')
        rows, failures, error, _, logs = self.run_crawl('12092307027', routes, images)
        self.assertIsNone(error, failures)
        self.assertEqual([(r['색상명'], r['카테고리']) for r in rows], [('오프화이트', 'Accessorise')])
        self.assertEqual(set(rows[0]['추가이미지'].split(',')), {WEB + 'extra/big/20261119/e6446_2.jpg'})  # 두 상품 같은 사진 → 중복 없이
        self.assertTrue(any('중복 등록 → 한 행' in m for m in logs), logs)

    def test_model_main_photo_is_replaced_by_product_shot(self):
        routes, images = {}, {}
        html, imgs = detail_page('7700', 'TH모델대표점퍼', '12672100001', '2026', ['블랙'], ['100'], 70, ['Outerwear'])
        routes[SITE + '/product/detail.html?product_no=7700&cate_no=24'] = html
        routes[SITE + '/product/search.html?keyword=12672100001'] = search_page('/product/detail.html?product_no=7700&cate_no=24&display_group=1')
        imgs[WEB + 'big/202611/m7700.jpg'] = photo(70, background=(90, 110, 130))           # 대표가 모델컷
        imgs[WEB + 'extra/big/20261119/e7700_0.jpg'] = photo(71, background=(120, 90, 60))  # 모델컷
        images.update(imgs)
        rows, failures, error, _, logs = self.run_crawl('12672100001', routes, images)
        self.assertIsNone(error, failures)
        self.assertEqual(rows[0]['대표이미지'], WEB + 'extra/big/20261119/e7700_2.jpg')

    def test_single_product_shot_fills_five_additional_slots(self):
        routes, images = {}, {}
        html, imgs = detail_page('7702', 'TH한장점퍼', '12672100003', '2026', ['블랙'], ['100'], 90, ['Outerwear'])
        routes[SITE + '/product/detail.html?product_no=7702&cate_no=24'] = html
        routes[SITE + '/product/search.html?keyword=12672100003'] = search_page('/product/detail.html?product_no=7702&cate_no=24&display_group=1')
        for i in range(3):  # 추가 사진은 전부 모델컷 → 흰 배경 상품컷은 대표 1장뿐
            imgs[WEB + 'extra/big/20261119/e7702_%d.jpg' % i] = photo(91 + i, background=(100, 120, 140))
        images.update(imgs)
        rows, failures, error, _, logs = self.run_crawl('12672100003', routes, images)
        self.assertIsNone(error, failures)
        self.assertEqual(rows[0]['추가이미지'].split(','), [WEB + 'big/202611/m7702.jpg'] * 5)  # 대표 재사용으로 5칸
        self.assertTrue(any('대표 1장뿐' in m for m in logs), logs)

    def test_only_model_shots_fails_clearly(self):
        routes, images = {}, {}
        html, imgs = detail_page('7701', 'TH모델컷만', '12672100002', '2026', ['블랙'], ['100'], 80, ['Outerwear'])
        routes[SITE + '/product/detail.html?product_no=7701&cate_no=24'] = html
        routes[SITE + '/product/search.html?keyword=12672100002'] = search_page('/product/detail.html?product_no=7701&cate_no=24&display_group=1')
        for key in list(imgs):
            if '/web/product/' in key:
                imgs[key] = photo(80 + len(key) % 7, background=(100, 100, 100))
        images.update(imgs)
        rows, failures, error, _, _ = self.run_crawl('12672100002', routes, images)
        self.assertEqual(rows, [])
        self.assertTrue(any('흰 배경 상품컷 없음' in f for f in failures), failures)

    def test_bad_input(self):
        rows, failures, error, _, _ = self.run_crawl('TH하티', {}, {})
        self.assertEqual(rows, [])
        self.assertTrue(any('11자리' in f for f in failures), failures)


if __name__ == '__main__':
    unittest.main()
