"""오닐(oneill.co.kr, Cafe24) 오프라인 검사 — 2026-12-17 실사이트에서 저장한 검색·상품 HTML(스크립트 일부 제거)."""
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
from crawler_sdk import CrawlContext  # noqa: E402
import oneill_official as m  # noqa: E402

FIX = ROOT / 'tests' / 'fixtures' / 'oneill'
SITE = 'https://oneill.co.kr'
DETAIL = 'https://hansungimall.openhost.cafe24.com/oneill/'


def jpg(seed, size):
    im = Image.new('RGB', size, 'white')
    ImageDraw.Draw(im).rectangle((size[0] // 6, size[1] // 8, size[0] * 5 // 6, size[1] * 7 // 8), fill=((seed * 53) % 255, (seed * 97) % 255, 60))
    b = io.BytesIO(); im.save(b, 'JPEG', quality=85); return b.getvalue()


def images():
    out = {}
    for no in ('7119', '7120', '7121'):
        text = (FIX / ('p' + no + '.html')).read_text(encoding='utf-8')
        for i, url in enumerate(sorted(set(re.findall(r'(?:https:)?//cafe24\.poxo\.com/[^"\'\s]+?/web/product/(?:extra/)?big/[^"\'\s]+?\.jpg', text)))):
            out[url if url.startswith('https:') else 'https:' + url] = jpg(int(no) + i, (1000, 1200))
        code = re.search(r'OUTR63201-\d{3}', text)[0]
        out[DETAIL + 'detail/' + code + '.jpg'] = jpg(1, (960, 14612))
    out[DETAIL + 'detail/washingtip_t-shirts2.jpg'] = jpg(2, (960, 950))
    out[DETAIL + 'detail/banner_brand_22.jpg'] = jpg(3, (960, 1595))
    out[DETAIL + 'img/bottom_oneillmall.jpg'] = jpg(4, (1000, 1550))
    return out


class Oneill(unittest.TestCase):
    def run_crawl(self, code):
        imgs, fetched = images(), []

        def fetch_text(ctx, url, limit=0):
            fetched.append(url)
            if 'search.html' in url:
                if 'page=' in url:
                    return '<html></html>', url
                return (FIX / 'search.html').read_text(encoding='utf-8'), url
            no = re.search(r'product_no=(\d+)', url)
            path = FIX / ('p' + (no[1] if no else '') + '.html')
            if not path.exists():
                raise m.CrawlError('HTTP 404: ' + url)
            return path.read_text(encoding='utf-8'), url

        def check(url, **kw):
            if url in imgs and len(imgs[url]) <= kw.get('max_bytes', 10 ** 9):
                with Image.open(io.BytesIO(imgs[url])) as im:
                    w, h, f = im.width, im.height, im.format
                return dict(status='accessible', data=imgs[url], reasons=[], url=url, final_url=url, warnings=[], width=w, height=h, format=f)
            return dict(status='inaccessible', data=None, reasons=['404'], url=url, final_url=url, warnings=[])
        m.fetch_text, m.check_public_image, m.REQUEST_GAP = fetch_text, check, 0
        m.CATES.clear()
        meta = json.loads((ROOT / 'brands' / 'oneill_official.json').read_text(encoding='utf-8'))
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
        rows = [dict(dict(zip(heads[-1], d['row'])), _unmapped=d.get('unmapped')) for k, d in events if k == 'row' and not d.get('header')]
        return rows, error, fetched

    def test_base_code_collects_every_colour_automatically(self):
        rows, error, fetched = self.run_crawl('OUTR63201')
        self.assertIsNone(error)
        self.assertEqual([(r['품번'], r['색상명'], r['색상코드'], r['사이즈'], r['공식 상품코드']) for r in rows],
                         [('OUTR63201', 'NAVY', '915', 'M,L,XL', 'OUTR63201-915'), ('OUTR63201', 'BROWN', '505', 'M,L,XL', 'OUTR63201-505'),
                          ('OUTR63201', 'BURGUNDY', '420', 'M,L,XL', 'OUTR63201-420')])
        self.assertTrue(all(r['_unmapped'] is None for r in rows))
        self.assertIn(SITE + '/product/search.html?keyword=OUTR63201', fetched)
        brown = rows[1]
        self.assertEqual(brown['상품명'], '컷오프 슬라브 롱슬리브 티셔츠_브라운')
        self.assertEqual((brown['판매가'], brown['정상가'], brown['카테고리']), (70400, 88000, 'MEN'))
        self.assertIn('/web/product/big/', brown['대표이미지'])
        self.assertEqual(len(brown['추가이미지'].split(',')), 5)
        html = brown['상세페이지 HTML']
        self.assertIn('OUTR63201-505.jpg', html)          # 상품 상세 통이미지
        self.assertIn('washingtip_t-shirts2.jpg', html)   # 세탁 안내 유지
        for gone in ('banner_brand', 'bottom_oneillmall', 'de_info_arr', 'detail_banner'):
            self.assertNotIn(gone, html)
        self.assertNotIn('OUTR63201-915.jpg', html)      # 다른 색상 상세는 안 섞임

    def test_colour_code_input_keeps_one_colour(self):
        rows, error, fetched = self.run_crawl('OUTR63201-505')
        self.assertIsNone(error)
        self.assertEqual([r['색상명'] for r in rows], ['BROWN'])
        self.assertIn(SITE + '/product/search.html?keyword=OUTR63201', fetched)

    def test_size_label(self):
        self.assertEqual([m.size_label(s) for s in ('00M', '00L', '0XL', '095', 'FREE', '0')], ['M', 'L', 'XL', '95', 'FREE', '0'])


if __name__ == '__main__':
    unittest.main()
