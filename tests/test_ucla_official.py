"""UCLA(uclakorea.co.kr) 오프라인 검사 — 2026-12-17 실사이트 검색·상품 HTML(스타일/외부 스크립트 제거)."""
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
from crawler_sdk import CrawlContext  # noqa: E402
import ucla_official as auto  # noqa: E402
import ucla_manual as manual  # noqa: E402

FIX = ROOT / 'tests' / 'fixtures' / 'ucla'


class Ucla(unittest.TestCase):
    def run_crawl(self, module, code):
        def fetch(ctx, url, limit=0):
            parts = urlsplit(url)
            if parts.path.endswith('search.html'):
                return (FIX / 'search.html').read_bytes(), url, 'text/html'
            if 'product_no=3971' in parts.query:
                return (FIX / 'p3971.html').read_bytes(), url, 'text/html'
            raise module.CrawlError('HTTP 404: ' + url)

        def image_info(ctx, url, cache):
            size = (860, 3000) if 'GdsImages' in url else (860, 1114)
            return ('JPEG',) + size + (False, hashlib.sha256(url.encode()).hexdigest(), '')
        module.fetch, module.image_info = fetch, image_info
        meta = json.loads((ROOT / 'brands' / (module.__name__ + '.json')).read_text(encoding='utf-8'))
        events, error = [], None
        sel = ['size', 'price', 'regular_price', 'category', 'main_image', 'additional_images', 'detail_page']
        with tempfile.TemporaryDirectory() as folder:
            ctx = CrawlContext('u', Path(folder) / 'r.xlsx', 0, sel, meta['output_headers'], lambda: None,
                               lambda kind, **data: events.append((kind, data)), input_item={'품번': code},
                               mapping_mode=meta['mapping_mode'], image_mode=meta['image_mode'])
            try:
                module.crawl(ctx); ctx.finish()
            except Exception as exc:  # noqa: BLE001
                error = exc
        heads = [d['row'] for k, d in events if k == 'row' and d.get('header')]
        return [dict(zip(heads[-1], d['row'])) for k, d in events if k == 'row' and not d.get('header')], error

    def test_padded_erp_sizes_are_normalised_and_detail_is_complete(self):
        rows, error = self.run_crawl(auto, 'UA3DP83')
        self.assertIsNone(error)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row['색상명'], row['색상코드'], row['사이즈']), ('INDIGO', '04', 'S,M,L,XL'))
        html = row['상세페이지 HTML']
        for name in ('UA3DP83_51.jpg', 'UA3DP83_52.jpg', 'UA3DP83_53.jpg', 'UA3DP83_INFO.jpg'):
            self.assertIn(name, html)
        for gone in ('goods_detail_brand_banner', 'D3_U__', 'detail_bottom'):
            self.assertNotIn(gone, html)

    def test_size_label(self):
        for module in (auto, manual):
            self.assertEqual([module.size_label(s) for s in ('SSS', 'MMM', 'LLL', 'XL.', 'FFF', '2XL', '095', '230', 'XS.')],
                             ['S', 'M', 'L', 'XL', 'FREE', '2XL', '95', '230', 'XS'])


if __name__ == '__main__':
    unittest.main()
