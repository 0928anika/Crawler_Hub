import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bs4 import BeautifulSoup
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
import alaska_official as crawler
from crawler_sdk import CrawlContext

FIXTURES = ROOT / 'tests/fixtures/alaska'
META = json.loads((ROOT / 'brands/alaska_official.json').read_text('utf-8'))
BASE = 'PAE4JP1823'


def source(sku=BASE + 'BK'):
    return json.loads((FIXTURES / (sku + '.json')).read_text('utf-8'))


def products():
    return [source(BASE + color)['goods'] for color in ('BK', 'KH')]


class Context:
    def checkpoint(self): pass
    def stage(self, *args): pass
    def log(self, *args): pass
    def fail_item(self, *args): pass


def picture(ctx, url, cache, **kwargs):
    return dict(url=url, digest=url, validation={'passed': True},
                width=1000, height=1000, format='JPEG')


def assets(ctx, goods, cache, need_gallery, need_detail):
    god = goods['god']
    return [dict(url=crawler.IMAGES + '/goods/' + god['godNo'] + '.jpg',
                 digest=god['godNo'], active=True, detail_role=True,
                 sku=god['godNo'], color=god['colorCd'], validation={'passed': True}),
            dict(url=crawler.IMAGES + '/goods/shared.jpg', digest='shared', active=True,
                 detail_role=True, sku=god['godNo'], color=god['colorCd'], validation={'passed': True})]


class AlaskaTests(unittest.TestCase):
    def test_exact_official_brand_group_and_product_id(self):
        data = source()
        with patch.object(crawler, 'fetch', return_value=json.dumps(data).encode()):
            self.assertEqual(crawler.load_product(Context(), BASE + 'BK', BASE)['sysBrnd']['brndId'], 'PABR')
            self.assertIsNone(crawler.load_product(Context(), BASE + 'BK', BASE + '0'))
            with self.assertRaises(crawler.CollectionError):
                crawler.load_product(Context(), BASE + 'KH', BASE)
        data['goods']['sysBrnd']['brndId'] = 'ABR'
        with patch.object(crawler, 'fetch', return_value=json.dumps(data).encode()):
            self.assertIsNone(crawler.load_product(Context(), BASE + 'BK', BASE))

    def test_search_ignores_unrelated_products_and_domains(self):
        markup = ('<a href="https://www.goodwearmall.com/product/PAE4JP1823BK/detail">one</a>'
                  '<a href="https://www.goodwearmall.com/product/PAE4JP1823BK/detail?x=1">duplicate</a>'
                  '<a href="https://www.goodwearmall.com/product/PAG4JP3850BK/detail">other</a>'
                  '<a href="https://elsewhere.example/product/PAE4JP1823KH/detail">external</a>')
        with patch.object(crawler, 'fetch', return_value=markup.encode()):
            self.assertEqual(crawler.search(Context(), BASE), [BASE + 'BK'])
        with patch.object(crawler, 'fetch', return_value=b'<div>no products</div>'):
            with self.assertRaisesRegex(crawler.CollectionError, '상품 링크 없음'):
                crawler.search(Context(), BASE)

    def test_color_graph_discovers_every_color_from_one_search_seed(self):
        with patch.object(crawler, 'search', return_value=[BASE + 'BK']), \
             patch.object(crawler, 'load_product', side_effect=lambda ctx, sku, code: source(sku)['goods']) as load:
            found, errors = crawler.group_products(Context(), BASE)
        self.assertFalse(errors)
        self.assertEqual([g['god']['colorCd'] for g in found], ['BK', 'KH'])
        self.assertEqual(load.call_count, 2)

    def test_original_long_body_once_before_size_chart_and_notice(self):
        with patch.object(crawler, 'picture', side_effect=picture), \
             patch.object(crawler, 'gallery_assets') as fallback:
            body = crawler.detail_markup(Context(), products(), [], {})
        fallback.assert_not_called()
        self.assertEqual(body.count('/ai_goods/detail/PAE4JP1823/PAE4JP1823-1.jpg'), 1)
        self.assertLess(body.index('상품 상세 본문'), body.index('실측사이즈'))
        self.assertLess(body.index('실측사이즈'), body.index('상품정보제공고시'))
        self.assertIn('가슴둘레', body)
        self.assertIn('제품 주소재', body)
        self.assertEqual(len(BeautifulSoup(body, 'html.parser').select('table')), 2)
        self.assertNotIn('_SPEC_IMG', body)

    def test_missing_long_body_uses_official_product_cuts_and_size(self):
        goods = source()['goods']
        goods['godAiImgList'] = []
        with patch.object(crawler, 'picture', side_effect=picture), \
             patch.object(crawler, 'gallery_assets', side_effect=assets):
            body = crawler.detail_markup(Context(), [goods], [], {})
        self.assertIn('/goods/' + BASE + 'BK.jpg', body)
        self.assertIn('실측사이즈', body)
        self.assertIn('상품정보제공고시', body)

    def test_sdk_all_colors_with_five_repeated_slots_and_exact_prices(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'result.xlsx'
            ctx = CrawlContext(path, path, 0, ['main_image', 'additional_images', 'size', 'price', 'regular_price', 'detail_page'],
                               META['output_headers'], lambda: None, lambda *a, **k: None, {'품번': BASE})
            with patch.object(crawler, 'group_products', return_value=(products(), [])), \
                 patch.object(crawler, 'gallery_assets', side_effect=assets), \
                 patch.object(crawler, 'picture', side_effect=picture):
                crawler.crawl(ctx)
                ctx.finish()
            book = load_workbook(path, read_only=True)
            rows = list(book['결과'].values)
            book.close()
            records = [dict(zip(rows[0], row)) for row in rows[1:]]
            self.assertEqual([r['색상코드'] for r in records], ['BK', 'KH'])
            for row in records:
                self.assertEqual(row['판매가'], 59900)
                self.assertEqual(row['정상가'], 199900)
                self.assertEqual(row['사이즈'], '95,100,105,110')
                self.assertEqual(row['추가이미지'].split(','), [row['대표이미지']] * 5)
                self.assertNotIn('shared.jpg', row['추가이미지'])
                self.assertTrue(row['상세페이지 HTML'])

    def test_color_specific_input_and_unselected_work_is_skipped(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'result.xlsx'
            events = []
            ctx = CrawlContext(path, path, 0, [], META['output_headers'], lambda: None,
                               lambda kind, **data: events.append(dict(kind=kind, **data)), {'품번': BASE + '_KH'})
            with patch.object(crawler, 'group_products', return_value=(products(), [])), \
                 patch.object(crawler, 'gallery_assets', side_effect=AssertionError('unselected gallery')), \
                 patch.object(crawler, 'detail_markup', side_effect=AssertionError('unselected detail')), \
                 patch.object(crawler, 'category', side_effect=AssertionError('unselected category')):
                crawler.crawl(ctx)
                ctx.finish()
            rows = [event['row'] for event in events if event['kind'] == 'row' and not event.get('header')]
            self.assertEqual(len(rows), 1)
            row = dict(zip(ctx.headers, rows[0]))
            self.assertEqual(row['색상코드'], 'KH')
            self.assertIsNone(row['대표이미지'])
            self.assertIsNone(row['판매가'])

    def test_unknown_color_and_missing_gallery_fail_explicitly(self):
        for code in (BASE + '_UNKNOWN', BASE):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / 'result.xlsx'
                ctx = CrawlContext(path, path, 0, ['main_image'], META['output_headers'], lambda: None,
                                   lambda *a, **k: None, {'품번': code})
                with patch.object(crawler, 'group_products', return_value=(products(), [])), \
                     patch.object(crawler, 'prefetch'), \
                     patch.object(crawler, 'gallery_assets', return_value=[]), self.assertRaises(crawler.CollectionError):
                    crawler.crawl(ctx)
                self.assertTrue(ctx._failures)

    def test_joined_color_code_is_split_into_base_and_color(self):
        seen = []
        def group(ctx, code):
            seen.append(code)
            return products(), []
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'result.xlsx'
            events = []
            ctx = CrawlContext(path, path, 0, [], META['output_headers'], lambda: None,
                               lambda kind, **data: events.append(dict(kind=kind, **data)), {'품번': BASE + 'KH'})
            with patch.object(crawler, 'group_products', side_effect=group):
                crawler.crawl(ctx)
        rows = [e['row'] for e in events if e['kind'] == 'row' and not e.get('header')]
        self.assertEqual((seen, len(rows)), ([BASE], 1))

    def test_category_drops_the_seller_name(self):
        # 2026-12-23 실페이지 PAG4JP2841LBL
        page = ''.join("var key = 'stdCtgryNm_%d'; var value = '%s';" % (i, v) for i, v in
                       enumerate(('신성통상', '패션의류', '여성의류', '아우터', '패딩/다운'), 1))
        with patch.object(crawler, 'fetch', return_value=page.encode()):
            self.assertEqual(crawler.category(Context(), 'PAG4JP2841LBL'), '패션의류 > 여성의류 > 아우터 > 패딩/다운')

    def test_parallel_download_gives_the_same_gallery_with_one_request_per_photo(self):
        import io, threading
        from PIL import Image
        lock, state = threading.Lock(), dict(now=0, peak=0, calls=[])

        def fetch(ctx, url, limit=0):
            with lock:
                state['calls'].append(url); state['now'] += 1; state['peak'] = max(state['peak'], state['now'])
            threading.Event().wait(.01)
            with lock:
                state['now'] -= 1
            out = io.BytesIO()
            Image.new('RGB', (1000, 1300), tuple(crawler.hashlib.md5(url.encode()).digest()[:3])).save(out, 'JPEG')
            return out.getvalue()
        with patch.object(crawler, 'fetch', side_effect=fetch):
            plain = [crawler.gallery_assets(Context(), g, {}, True, False) for g in products()]
            count = len(state['calls']); state.update(calls=[], peak=0); cache = {}
            crawler.prefetch(Context(), [j for g in products() for j in crawler.gallery_jobs(g, True, False)], cache)
            self.assertEqual([crawler.gallery_assets(Context(), g, cache, True, False) for g in products()], plain)
        self.assertGreater(count, 4)
        self.assertEqual(len(state['calls']), len(set(state['calls'])))
        self.assertTrue(1 < state['peak'] <= crawler.IMAGE_WORKERS)

    def test_name_removes_only_alaska_brand_and_model(self):
        self.assertEqual(crawler.clean_name('알래스카 ALASKA 공용) 하이넥 숏다운 ' + BASE + 'BK', BASE, BASE + 'BK'),
                         '공용) 하이넥 숏다운')
        self.assertEqual(crawler.BRAND, 'PABR')
        self.assertEqual(META['additional_image_count'], 5)


if __name__ == '__main__':
    unittest.main()
