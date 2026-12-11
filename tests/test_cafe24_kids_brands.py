"""애플핑크·제이씨비·오션스카이·TL컬렉션(Cafe24 공식몰) 오프라인 검사.

2026-12-08 브라우저로 실사이트 구조를 확인해 본뜬 fixture(상품명·option_stock_data·갤러리·상세 영역).
한 상품 한 색상 → 자동 완료, 한 상품 여러 색상 → 수동 매핑 후보(혼합 매핑).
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

CDN = 'https://ecimg.cafe24img.com/pg1/shop/web/'


def shot(seed, size=(1000, 1000)):
    img = Image.new('RGB', size, 'white')
    ImageDraw.Draw(img).rectangle((200, 150, 800, 900), fill=((seed * 53) % 255, (seed * 97) % 255, (seed * 31) % 255))
    buf = io.BytesIO()
    img.save(buf, 'JPEG', quality=90)
    return buf.getvalue()


def stock_js(rows, names=('색상', '사이즈')):
    data = {}
    for i, values in enumerate(rows):
        data['P000%03d' % i] = {'option_name_original': list(names), 'option_value_orginal': list(values), 'option_value': '-'.join(values),
                                'is_display': 'T', 'is_selling': 'T', 'use_stock': False, 'stock_number': 0}
    return json.dumps(json.dumps(data, ensure_ascii=False))[1:-1].replace("'", "\\'")


def page(name, rows, gallery, detail, names=('색상', '사이즈'), og=None, area='prdDetail', price='59,900원', custom=None, canonical=None):
    head = ('<meta property="og:image" content="' + og + '">' if og else '') + ('<link rel="canonical" href="' + canonical + '">' if canonical else '')
    images = ''.join('<img src="' + g + '" class="ThumbImage">' for g in gallery[1:])
    detail_html = ''.join('<img ec-data-src="' + d + '">' for d in detail)
    if area == 'prdDetail':
        body = ('<div class="xans-product-image"><img class="BigImage" src="' + gallery[0] + '"></div>'
                '<div class="xans-product-addimage">' + images + '</div><div id="prdDetail"><div id="prdDetailContent">' + detail_html + '</div></div>')
    else:  # 오션스카이: 추가 이미지와 상세가 둘 다 .xans-product-additional 안
        body = ('<div class="xans-product-additional"><div class="xans-product-addimage">' + images + '</div></div>'
                '<div class="xans-product-additional cont2">' + detail_html + '</div>')
    info = '<div class="infoArea"><table><tr><th>판매가</th><td><strong id="span_product_price_text">' + price + '</strong></td></tr>'
    if custom:
        info += '<tr><th>소비자가</th><td><span id="span_product_price_custom"><strike>' + custom + '</strike></span></td></tr>'
    info += '</table></div>'
    return ('<html><head>' + head + '</head><body><script>var product_name = \'' + name + '\';\nvar product_price = \'59900\';\n'
            "var option_stock_data = '" + stock_js(rows, names) + "';</script>" + info + body + '</body></html>')


def search_page(*links):
    return '<div class="xans-search-result"><ul class="prdList">' + ''.join('<li><a href="' + l + '">상품</a></li>' for l in links) + '</ul></div>'


class Cafe24KidsBrands(unittest.TestCase):
    def run_crawl(self, brand, code, routes, images, selected=ALL):
        module = load(brand)
        module.REQUEST_GAP = 0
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
        meta = json.loads((ROOT / 'brands' / (brand + '.json')).read_text(encoding='utf-8'))
        events, error = [], None
        with tempfile.TemporaryDirectory() as folder:
            ctx = CrawlContext('unused', Path(folder) / 'r.xlsx', 0, selected, meta['output_headers'], lambda: None,
                               lambda kind, **data: events.append((kind, data)), input_item={'품번': code},
                               mapping_mode=meta['mapping_mode'], image_mode=meta['image_mode'])
            try:
                module.crawl(ctx)
                ctx.finish()
            except Exception as exc:
                error = exc
        heads = [d['row'] for k, d in events if k == 'row' and d.get('header')]
        rows = [dict(dict(zip(heads[-1], d['row'])), _unmapped=d.get('unmapped')) for k, d in events if k == 'row' and not d.get('header')]
        return rows, [d['message'] for k, d in events if k == 'item_failure'], error, fetched

    # ── 애플핑크: 한 상품 한 색상 → 자동 ──
    def applepink_routes(self, name='앞절개 부츠컷 기모 워싱진 APP9A706'):
        site = 'https://applepink.kr'
        link = '/product/앞절개-부츠컷-기모-워싱진-app9a706/233/category/52/display/1/'
        big, extra = CDN + 'product/big/2026/main.jpg', CDN + 'product/extra/big/2026/ex1.jpg'
        detail = [CDN + 'upload/NNEditor/20261120/P9A706_3.jpg', CDN + 'upload/NNEditor/20261120/P9A706_4.jpg']
        routes = {site + '/product/search.html?keyword=APP9A706': search_page(link),
                  site + '/product/detail.html?product_no=233': page(name, [('그레이', s) for s in ('11호', '13호', '15호')],
                                                                    [CDN + 'product/small/2026/s.jpg', CDN + 'product/extra/small/2026/ex1.jpg'], detail, og=big)}
        images = {big: shot(1), extra: shot(2), detail[0]: shot(3, (1626, 10145)), detail[1]: shot(4, (1626, 3074))}
        return routes, images

    def test_applepink_single_colour_is_automatic(self):
        routes, images = self.applepink_routes()
        rows, failures, error, _ = self.run_crawl('applepink_official', 'APP9A706', routes, images)
        self.assertIsNone(error, failures)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertIsNone(row['_unmapped'])
        self.assertEqual((row['품번'], row['상품명'], row['색상명'], row['사이즈']), ('APP9A706', '앞절개 부츠컷 기모 워싱진', '그레이', '11호,13호,15호'))
        self.assertEqual(row['대표이미지'], CDN + 'product/big/2026/main.jpg')
        self.assertEqual(row['추가이미지'].split(','), [CDN + 'product/extra/big/2026/ex1.jpg'] * 5)  # extra/small → extra/big 원본, 5칸 반복
        self.assertIn('P9A706_3.jpg', row['상세페이지 HTML'])
        self.assertEqual(row['판매가'], 59900)

    def test_applepink_other_code_in_search_is_rejected(self):
        routes, images = self.applepink_routes(name='벌룬핏 이중지 데님팬츠 APP9A705')
        rows, failures, error, _ = self.run_crawl('applepink_official', 'APP9A706', routes, images)
        self.assertEqual(rows, [])
        self.assertTrue(any('정확히 일치하는 상품 없음' in f for f in failures))

    # ── 제이씨비: 여러 색상 → 수동 ──
    def test_jcb_multi_colour_goes_to_manual_mapping(self):
        site = 'https://jcbjuniors.co.kr'
        link = '/product/그래피티-특기모-맨투맨-티셔츠-jbk8a701/248/category/42/display/1/'
        g = [CDN + 'product/big/2026/a.jpg', CDN + 'product/extra/small/2026/b.jpg', CDN + 'product/extra/small/2026/c.png']
        routes = {site + '/product/search.html?keyword=JBK8A701': search_page(link),
                  site + '/product/detail.html?product_no=248': page('그래피티 특기모 맨투맨 티셔츠 JBK8A701',
                                                                    [(c, s) for c in ('BLACK', 'D/GREY') for s in ('11', '13')],
                                                                    g, [CDN + 'upload/NNEditor/20261105/JBK8A701-1.jpg'], names=('COLOR', 'SIZE'))}
        images = {g[0]: shot(5), CDN + 'product/extra/big/2026/b.jpg': shot(6), CDN + 'product/extra/big/2026/c.png': shot(7),
                  CDN + 'upload/NNEditor/20261105/JBK8A701-1.jpg': shot(8, (780, 5091))}
        rows, failures, error, _ = self.run_crawl('jcb_official', 'JBK8A701', routes, images)
        self.assertIsNone(error, failures)
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(r['_unmapped'] for r in rows))
        self.assertEqual([c['color_name'] for c in rows[0]['_unmapped']['colors']], ['BLACK', 'D/GREY'])
        self.assertEqual(rows[0]['품번'], 'JBK8A701')
        self.assertIn('JBK8A701-1.jpg', rows[0]['_unmapped']['shared_detail_html'])

    # ── 오션스카이: 색상별 상품을 스타일로 모음 ──
    def oceansky_routes(self):
        site = 'https://oceansky.kr'
        links = ['/product/여아-밍크-기모-체인-자수-후드티셔츠-ffjg5174d09/1406/category/54/display/1/',
                 '/product/여아-밍크-기모-체인-자수-후드티셔츠-ffjg5174d08/1399/category/54/display/1/']
        routes = {site + '/product/search.html?keyword=FFJG5174': search_page(*links)}
        images = {}
        for no, suffix, color, seed in (('1406', 'D09', 'DGREY', 10), ('1399', 'D08', 'BROWN', 20)):
            og = CDN + 'product/big/2026/' + suffix + '.jpg'
            extra = CDN + 'product/extra/small/2026/' + suffix + 'x.jpg'
            detail = ['https://gsgmcorp.diskn.com/chasecult/TOP/os_top.jpg', 'https://gsgmcorp.diskn.com/chasecult/2026/OS/FFJG5174' + suffix + '_01.jpg']
            routes[site + '/product/detail.html?product_no=' + no] = page('여아 밍크 기모 체인 자수 후드티셔츠-FFJG5174' + suffix,
                                                                       [(color, s) for s in ('140', '150', '160')],
                                                                       [CDN + 'product/small/2026/' + suffix + 's.jpg', extra], detail, og=og, area='additional')
            images.update({og: shot(seed), CDN + 'product/extra/big/2026/' + suffix + 'x.jpg': shot(seed + 1),
                           detail[0]: shot(seed + 2, (960, 300)), detail[1]: shot(seed + 3, (960, 2998))})
        return routes, images

    def test_oceansky_style_collects_each_colour_product(self):
        routes, images = self.oceansky_routes()
        rows, failures, error, fetched = self.run_crawl('oceansky_official', 'FFJG5174', routes, images)
        self.assertIsNone(error, failures)
        self.assertEqual([(r['품번'], r['색상명'], r['색상코드'], r['공식 상품코드']) for r in rows],
                         [('FFJG5174', 'DGREY', 'D09', 'FFJG5174D09'), ('FFJG5174', 'BROWN', 'D08', 'FFJG5174D08')])
        self.assertTrue(all(r['_unmapped'] is None for r in rows))
        self.assertEqual(rows[0]['상품명'], '여아 밍크 기모 체인 자수 후드티셔츠')
        self.assertIn('FFJG5174D09_01.jpg', rows[0]['상세페이지 HTML'])
        self.assertNotIn('os_top', rows[0]['상세페이지 HTML'])
        self.assertNotIn('D09x', rows[0]['상세페이지 HTML'])  # 추가 이미지는 상세에 넣지 않음
        self.assertEqual(rows[0]['추가이미지'].split(','), [CDN + 'product/extra/big/2026/D09x.jpg'] * 5)

    def test_oceansky_full_code_keeps_only_that_colour(self):
        routes, images = self.oceansky_routes()
        rows, failures, error, fetched = self.run_crawl('oceansky_official', 'FFJG5174D08', routes, images)
        self.assertIsNone(error, failures)
        self.assertEqual([r['색상명'] for r in rows], ['BROWN'])
        self.assertIn('https://oceansky.kr/product/search.html?keyword=FFJG5174', fetched)  # 전체 코드는 사이트 검색이 못 찾음 → 스타일로

    # ── TL컬렉션: 품번은 상세 이미지 파일명, 옵션 순서 사이즈·색상 ──
    def test_tlcollection_number_input_code_from_detail_image(self):
        site = 'https://tlcollection.co.kr'
        g = [CDN + 'product/big/202307/m.jpg', CDN + 'product/extra/big/202312/x.jpg']
        detail = ['https://tlkid.openhost.cafe24.com/2306/ZD15H55041.jpg', 'https://tlkid.openhost.cafe24.com/image/delivery_information.jpg']
        routes = {site + '/product/detail.html?product_no=4198': page('남성 체크리플 5부 하의 1호 NY', [(s, '네이비') for s in ('95', '100', '105')],
                                                                    g, detail, names=('사이즈', '색상'), og='http://tlkid.cafe24.com/2005/title.jpg',
                                                                    price='9,000원', custom='9,900원')}
        images = {g[0]: shot(30), g[1]: shot(31), detail[0]: shot(32, (1000, 12823)), detail[1]: shot(33, (1000, 400))}
        rows, failures, error, _ = self.run_crawl('tlcollection_official', 'https://tlcollection.co.kr/product/남성-체크리플-5부-하의-1호-ny/4198/category/556/display/1/', routes, images)
        self.assertIsNone(error, failures)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row['품번'], row['색상명'], row['사이즈'], row['판매가']), ('ZD15H55041', '네이비', '95,100,105', 9000))
        self.assertEqual(row['대표이미지'], g[0])
        self.assertIn('ZD15H55041.jpg', row['상세페이지 HTML'])
        self.assertNotIn('delivery_information', row['상세페이지 HTML'])

    def test_tlcollection_code_input_explains_link_input(self):
        site = 'https://tlcollection.co.kr'
        routes = {site + '/product/search.html?keyword=ZF3TU47185': search_page()}
        rows, failures, error, _ = self.run_crawl('tlcollection_official', 'ZF3TU47185', routes, {})
        self.assertEqual(rows, [])
        self.assertTrue(any('상품 링크' in f for f in failures), failures)

    def test_registered_as_hybrid(self):
        for brand in ('applepink_official', 'jcb_official', 'oceansky_official', 'tlcollection_official'):
            meta = json.loads((ROOT / 'brands' / (brand + '.json')).read_text(encoding='utf-8'))
            self.assertEqual((meta['mapping_mode'], meta['image_mode'], meta['hybrid_mapping']), ('manual', 'url', True))


if __name__ == '__main__':
    unittest.main()
