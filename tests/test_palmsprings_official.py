"""팜스프링스 네이버 브랜드스토어(palmsprings_) — 까스텔바작 네이버 fixture(실응답 형태)를 이 스토어로 바꿔 오프라인 검사."""
import copy
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
import palmsprings_official as p  # noqa: E402

FIX = ROOT / 'tests/fixtures/castelbajac'
UID = 'PalmUid0000000000001'


def ok(w=1000, h=1000):
    return dict(status='accessible', format='JPEG', width=w, height=h, reasons=[])


class Ctx:
    def __init__(self, code, fields=('size', 'price', 'regular_price', 'category', 'main_image', 'additional_images', 'detail_page')):
        self.product_code = code
        self.fields = set(fields)
        self.rows, self.unmapped, self.logs, self.failed = [], [], [], None

    def checkpoint(self): pass
    def stage(self, *a): pass
    def log(self, m, level='INFO'): self.logs.append((level, m))
    def enabled(self, f): return f in self.fields
    def emit_result(self, r): self.rows.append(r)
    def fail_item(self, m): self.failed = m

    def emit_unmapped(self, record, colors, url, shared_detail_html=''):
        self.unmapped.append(dict(record=record, colors=colors, url=url, detail=shared_detail_html))


class Fake:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def get(self, url, referer, json_api=False):
        self.calls.append(url)
        for key, value in self.routes.items():
            if key in url:
                if isinstance(value, Exception):
                    raise value
                return copy.deepcopy(value)
        raise ValueError('HTTP 404 ' + url)


class PalmSpringsTests(unittest.TestCase):
    def setUp(self):
        self.product = json.loads((FIX / '13828048787.json').read_text(encoding='utf-8'))
        self.product['name'] = '[팜스프링스] 남성 냉감 카라 반팔티셔츠 PSM24TS101BK'
        self.product['naverShoppingSearchInfo']['modelName'] = 'PSM24TS101BK'
        self.contents = json.loads((FIX / 'contents.json').read_text(encoding='utf-8'))
        self.state = {'channel': {'brandUrl': 'palmsprings_', 'channelUid': UID},
                      'keywordSearch': {'simpleProducts': [
                          {'id': 11, 'productNo': 99, 'name': self.product['name'], 'salePrice': 59000,
                           'benefitsView': {'discountedSalePrice': 41300}, 'representativeImageUrl': 'https://shop-phinf.pstatic.net/a/rep.jpg?type=m510',
                           'optionalImageUrls': ['https://shop-phinf.pstatic.net/a/o1.jpg'],
                           'naverShoppingSearchInfo': {'modelName': 'PSM24TS101BK'}},
                          {'id': 12, 'name': '남성 바지 PSM24PT999', 'naverShoppingSearchInfo': {'modelName': 'PSM24PT999'}}]}}

    def page(self):
        return '<script>window.__PRELOADED_STATE__=' + json.dumps(self.state) + '</script>'

    def routes(self, product=None):
        return {'/search?q=': self.page(), '/products/11/contents/': self.contents, '/products/11?': product or self.product,
                '/palmsprings_/products/11': self.page()}

    def crawl(self, code, routes=None, **kw):
        ctx = Ctx(code, **kw)
        fake = Fake(routes or self.routes())
        with patch.object(p, 'Client', return_value=fake), patch.object(p, 'check_public_image', return_value=ok()), patch.object(p, 'pause'):
            p.crawl(ctx)
        return ctx, fake

    def test_store_and_channel_uid_from_state(self):
        ctx, fake = self.crawl('PSM24TS101')
        self.assertIn('https://brand.naver.com/palmsprings_/search?q=PSM24TS101', fake.calls[0])
        self.assertTrue(any('/n/v2/channels/' + UID + '/products/11?withWindow=false' in u for u in fake.calls))
        self.assertTrue(any('/products/11/contents/99/PC' in u for u in fake.calls))
        self.assertFalse(any('/products/12' in u for u in fake.calls))  # 다른 품번 제외
        row = ctx.rows[0]
        self.assertEqual((row['product_code'], row['color'], row['color_code'], row['size'], row['price']),
                         ('PSM24TS101', 'BLACK', 'BK', '085,090,095,100', 41300))
        self.assertEqual(row['product_name'], '남성 냉감 카라 반팔티셔츠')
        self.assertEqual(row['main_image'], 'https://shop-phinf.pstatic.net/a/rep.jpg')
        self.assertIn('상품정보제공고시', row['detail_page'])
        self.assertIsNone(ctx.failed)

    def test_colour_option_product_goes_to_manual_mapping(self):
        product = dict(self.product, options=[{'groupName': '색상'}, {'groupName': '사이즈'}],
                       optionCombinations=[{'optionName1': '블랙', 'optionName2': '95', 'price': 0}, {'optionName1': '화이트', 'optionName2': '95', 'price': 0}])
        ctx, _ = self.crawl('PSM24TS101', self.routes(product))
        self.assertFalse(ctx.rows)
        self.assertEqual([u['url'] for u in ctx.unmapped], ['https://shop-phinf.pstatic.net/a/rep.jpg', 'https://shop-phinf.pstatic.net/a/o1.jpg'])
        self.assertEqual([c['color_name'] for c in ctx.unmapped[0]['colors']], ['블랙', '화이트'])
        self.assertEqual(ctx.unmapped[0]['record']['size'], '95')
        self.assertIn('castelgolf', ctx.unmapped[0]['detail'])

    def test_product_link_input(self):
        ctx, fake = self.crawl('https://brand.naver.com/palmsprings_/products/11')
        self.assertFalse(any('/search?q=' in u for u in fake.calls))
        self.assertEqual(ctx.rows[0]['product_code'], 'PSM24TS101BK')

    def test_matching_and_zero_results(self):
        self.assertTrue(p.matches('PSM24TS101BK', 'PSM24TS101'))
        self.assertTrue(p.matches('PSM24TS101', 'PSM24TS101BK'))
        self.assertFalse(p.matches('PSM24TS1019999', 'PSM24TS101'))
        self.state['keywordSearch']['simpleProducts'] = []
        with self.assertRaisesRegex(ValueError, '검색 결과 0건'):
            p.search(Fake({'/search?q=': self.page()}), 'PSM24TS101')
        self.state['channel']['brandUrl'] = 'castelbajac'
        with self.assertRaisesRegex(ValueError, '공식 스토어의 응답이 아닙니다'):
            p.state_from(self.page())


if __name__ == '__main__':
    unittest.main()
