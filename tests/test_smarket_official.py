"""에스마켓(smarket.co.kr, 고도몰) 오프라인 검사 — 2026-12-17 실사이트 검색·상품 HTML(#contents + 메뉴 분류 링크, 스크립트 제거)."""
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
from crawler_sdk import CrawlContext  # noqa: E402
import smarket_official as m  # noqa: E402

FIX = ROOT / 'tests' / 'fixtures' / 'smarket'
BANNER = '2ecf846c57fcebdb538d396aa5e613c9_144556.jpg'


def jpg(seed, size):
    im = Image.new('RGB', size, 'white')
    ImageDraw.Draw(im).rectangle((size[0] // 6, size[1] // 8, size[0] * 5 // 6, size[1] * 7 // 8), fill=((seed * 53) % 255, (seed * 97) % 255, 90))
    b = io.BytesIO(); im.save(b, 'JPEG', quality=85); return b.getvalue()


class Response:
    def __init__(self, text, url):
        self.data, self.url = text.encode('utf-8'), url
        self.headers = type('H', (), {'get_content_charset': staticmethod(lambda: 'utf-8')})()
    def geturl(self):
        return self.url
    def read(self, n=-1):
        return self.data
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


class Smarket(unittest.TestCase):
    def run_crawl(self, code):
        fetched, checked = [], []

        def urlopen(request, timeout=0):
            url = request.full_url
            fetched.append(url)
            q = parse_qs(urlsplit(url).query)
            if 'goods_search.php' in url:
                path = FIX / ('search_' + q['keyword'][0] + '.html')
                text = path.read_text(encoding='utf-8') if path.exists() else (FIX / 'search_KI5248.html').read_text(encoding='utf-8')
                return Response(text, url)
            path = FIX / ('p' + q['goodsNo'][0] + '.html')
            if not path.exists():
                raise OSError('404 ' + url)
            return Response(path.read_text(encoding='utf-8'), url)

        def check(url, **kw):
            checked.append(url)
            if BANNER in url:
                size = (910, 436)
            elif '/data/editor/' in url:
                size = (900, 9000)
            elif '/data/goods/' in url or '/image/detail/' in url:
                size = (600, 600)
            else:
                return dict(status='inaccessible', data=None, reasons=['404'], url=url, final_url=url, warnings=[])
            data = jpg(len(url) + sum(map(ord, url)), size)
            return dict(status='accessible', data=data, reasons=[], url=url, final_url=url, warnings=[], width=size[0], height=size[1], format='JPEG')
        m.urlopen, m.check_public_image = urlopen, check
        meta = json.loads((ROOT / 'brands' / 'smarket_official.json').read_text(encoding='utf-8'))
        events, error = [], None
        sel = ['size', 'price', 'regular_price', 'category', 'main_image', 'additional_images', 'detail_page']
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
        logs = [d.get('message', '') for k, d in events if k == 'log']
        return rows, error, fetched, logs

    def test_style_code_collects_every_colour_page(self):
        rows, error, fetched, _ = self.run_crawl('M2503')
        self.assertIsNone(error)
        self.assertEqual([(r['품번'], r['색상명'], r['사이즈']) for r in rows],
                         [('M2503', 'IVORY', '230,240,250'), ('M2503', 'BLACK', '230,240,250'), ('M2503', 'PINK', '230,240,250')])
        row = rows[0]
        self.assertEqual((row['상품명'], row['판매가'], row['정상가'], row['카테고리'], row['브랜드']),
                         ('FREESIA', 39000, 49000, 'SHOES', '몰링블링 | MOLING BLING'))
        self.assertIn('/data/goods/25/05/22/7855/7855_detail_036.jpg', row['대표이미지'])
        extras = row['추가이미지'].split(',')
        self.assertEqual(len(extras), 5)
        self.assertTrue(all('/7855/7855_detail_' in u and '/t50_' not in u for u in extras))
        html = row['상세페이지 HTML']
        self.assertIn('904e7e1c77b29bb78b9ef10587f9269b_141135.jpg', html)   # 상품별 상세 이미지
        for gone in ('product_top_01', 'product_top_02', 'common-content', '031-609-4041', '고객센터'):
            self.assertNotIn(gone, html)
        for keep in ('상품정보고시', 'KNIT', 'IVORY', '230~250mm', '품질보증기준'):
            self.assertIn(keep, html)

    def test_colour_suffix_keeps_one_colour(self):
        rows, error, fetched, _ = self.run_crawl('M2503-BLACK')
        self.assertIsNone(error)
        self.assertEqual([r['색상명'] for r in rows], ['BLACK'])
        self.assertIn(m.SITE + '/goods/goods_search.php?keyword=M2503', fetched)

    def test_unsearchable_product_by_goods_number_drops_wide_gift_banner(self):
        rows, error, _, logs = self.run_crawl('KI5248')
        self.assertIsNotNone(error)
        self.assertIn('상품번호나 상품 URL', str(error))
        rows, error, _, logs = self.run_crawl('9079')
        self.assertIsNone(error)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row['품번'], row['상품명'], row['판매가'], row['정상가']), ('KI5248', 'JUMP HOOK LOW', 48300, 69000))
        self.assertIn('KI5248_de_161525.jpg', row['상세페이지 HTML'])
        self.assertNotIn(BANNER, row['상세페이지 HTML'])
        self.assertTrue(any('가로형 배너' in line for line in logs))
        rows2, error2, _, _ = self.run_crawl('https://www.smarket.co.kr/goods/goods_view.php?goodsNo=9079')
        self.assertIsNone(error2)
        self.assertEqual(rows2[0]['품번'], 'KI5248')

    def test_new_storage_gallery_gives_main_image(self):
        # 2026-12 신규 등록 상품(H2608=9191 등)은 갤러리가 godomall-storage …/goods/{no}/image/detail/ 에 있음
        rows, error, _, _ = self.run_crawl('H2608')
        self.assertIsNone(error)
        row = next(r for r in rows if '9191' in r['상품 링크'])
        self.assertEqual(row['품번'], 'H2608')
        self.assertEqual(row['대표이미지'], 'https://godomall-storage.cdn-nhncommerce.com/07e8381b4d30b779284b473a90f5cd92/goods/9191/image/detail/9191_detail_025.jpg')
        self.assertEqual(row['추가이미지'].split(','), [row['대표이미지']] * 5)
        self.assertIn('904e7e1c77b29bb78b9ef10587f9269b_090828.jpg', row['상세페이지 HTML'])

    def test_gallery_photo_only_this_product(self):
        g = m.gallery_photo
        self.assertEqual(g('https://godomall-storage.cdn-nhncommerce.com/h/goods/9191/image/detail/thumb/9191_detail_025.jpg', '9191'),
                         'https://godomall-storage.cdn-nhncommerce.com/h/goods/9191/image/detail/9191_detail_025.jpg')
        self.assertEqual(g('https://godomall-storage.cdn-nhncommerce.com/h/goods/9191/image/magnify/9191_magnify_098.jpg', '9191'), '')
        self.assertEqual(g('https://godomall-storage.cdn-nhncommerce.com/h/goods/9190/image/detail/9190_detail_047.jpg', '9191'), '')
        self.assertEqual(g('https://cdn-saas-web-116-30.cdn-nhncommerce.com/s/data/goods/25/05/22/7855/t50_7855_detail_036.jpg', '7855'),
                         'https://cdn-saas-web-116-30.cdn-nhncommerce.com/s/data/goods/25/05/22/7855/7855_detail_036.jpg')
        self.assertEqual(g('https://cdn-saas-web-116-30.cdn-nhncommerce.com/s/data/goods/26/01/05/8564/8564_main_071.png', '7855'), '')

    def test_helpers(self):
        self.assertEqual([m.size_label(s) for s in ('230\n[품절]', 'FF', '1', ' 245 ')], ['230', 'FREE', '1', '245'])
        self.assertEqual([m.color_code_of(c) for c in ('004', 'WWT', 'IVORY', 'LIGHT BROWN/WARM')], ['004', 'WWT', '', ''])
        self.assertTrue(m.detail_allowed('https://ai.esmplus.com/sretail/SMARKET/EXR/A/A_WWT_02.jpg'))
        self.assertFalse(m.detail_allowed('https://gi.esmplus.com/sretail/info/guide_04.jpg'))
        self.assertFalse(m.detail_allowed('https://www.smarket.co.kr/data/detail/product_top_01.jpg'))


if __name__ == '__main__':
    unittest.main()
