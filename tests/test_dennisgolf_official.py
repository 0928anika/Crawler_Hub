import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
from crawler_sdk import CrawlContext
import dennisgolf_official as dennis

BRAND = json.loads((ROOT / 'brands/dennisgolf_official.json').read_bytes())
LINK = dennis.SITE + '/goods/goods_detail.html?cate1=120&gidx=2846'
CDN = 'https://jackfield.diskn.com/'
LIST = '''
<input id="totolcnt" value="2">
<div class="product"><h6 class="product_title"><a href="{link}190">상의_NARFMTS0140</a></h6></div>
<div class="product"><h6 class="product_title"><a href="{link}2846">상의_NARFMTS014</a></h6></div>'''
DETAIL = '''
<script>var a={goods_cd:'NARFMTS014',color_cd:cd,saleyn:'N'};</script>
<input name="gidx" value="2846"><input name="sale_price" value="46900">
<h4 class="product_title">[DENNIS] 26FW신상 남성 스웨트셔츠_NARFMTS014</h4>
<del class="del-price">238,000원</del>
<div class="color-opt">
<input name="color" value="DN^다크네이비^#191970">
<input name="color" value="DV^도브^#EAEAE0">
</div>
<div class="goods-detail-img">
<img src="https://jackfield.diskn.com/fw_deenis_intro_0730.gif">
<img src="https://jackfield.diskn.com/NARFMTS014_TOP1.jpg">
<img src="https://jackfield.diskn.com/NARFMTS014_TOP2.jpg">
<img src="https://jackfield.diskn.com/NARFMTS014_TOP3.jpg">
<img src="https://jackfield.diskn.com/notice.jpg"><img src="">
</div><img src="https://jackfield.diskn.com/unrelated.jpg">
'''
GALLERY = ('NARFMTS014_DN_1000.jpg', 'NARFMTS014_1000.jpg', 'NARFMTS014_DV.jpg',
           'NARFMTS014_DN.jpg', 'NARFMTS014_DN(1).jpg')
ALL = ['main_image', 'additional_images', 'detail_page', 'price', 'regular_price', 'size']


class DennisGolfTests(unittest.TestCase):
    def collect(self, query='narFmts014', fields=ALL, gallery=GALLERY, detail=DETAIL, listing=LIST):
        calls, checked, rows = [], [], []
        def page(ctx, url, params=None, referer=None):
            calls.append((url, params))
            if url.endswith('ajax_goods_list.html'):
                self.assertEqual(params['kwd'], 'NARFMTS014')
                raw = listing
            elif url.endswith('ajax_get_size.html'):
                self.assertEqual((params['gidx'], params['saleyn']), ('2846', 'N'))
                sizes = ('095', '100', '100') if params['color_cd'] == 'DN' else ('100', '105')
                raw = ''.join(f'<input name="size" value="{n}^0" disabled>' for n in sizes)
            else:
                self.assertTrue(url.endswith('gidx=2846'))
                raw = detail + ''.join(f'<img name="detail-img-thumb" src="{CDN}{name}">' for name in gallery)
            return BeautifulSoup(raw, 'html.parser')

        def check(url, **kwargs):
            checked.append(url)
            return dict(status='accessible', width=1000, height=1000, format='JPEG', data=url.encode())

        def event(kind, **data):
            if kind == 'row' and not data['header']:
                rows.append((dict(zip(BRAND['output_headers'], data['row'])), data.get('unmapped')))

        with tempfile.TemporaryDirectory() as folder, patch.object(dennis, 'page', side_effect=page), \
                patch.object(dennis, 'check_public_image', side_effect=check):
            f = Path(folder) / 'test.xlsx'
            ctx = CrawlContext(f, f, 0, fields, BRAND['output_headers'], lambda: None, event,
                               {'품번': query}, mapping_mode=BRAND['mapping_mode'])
            ctx.configure_collection(dennis.__file__)
            dennis.crawl(ctx)
            ctx.finish()
        return rows, calls, checked

    def test_full_match_uses_color_shots_and_keeps_detail_in_order(self):
        rows, _, checked = self.collect()
        self.assertEqual(len(rows), 2)
        for (row, manual), code, sizes in zip(rows, ['DN', 'DV'], ['095,100', '100,105']):
            self.assertIsNone(manual)
            self.assertEqual((row['품번'], row['상품명']), ('NARFMTS014', '남성 스웨트셔츠'))
            self.assertEqual((row['색상코드'], row['사이즈']), (code, sizes))
            self.assertEqual((row['판매가'], row['정상가']), (46900, 238000))
            self.assertEqual(row['대표이미지'], CDN + 'NARFMTS014_' + code + '.jpg')
            extra = row['추가이미지'].split(',')
            self.assertEqual(len(extra), 5)
            self.assertTrue(all('_' + code in u for u in extra))
            doc = BeautifulSoup(row['상세페이지 HTML'], 'html.parser')
            self.assertEqual([n['src'] for n in doc.select('img')], [CDN + f'NARFMTS014_TOP{i}.jpg' for i in (1,2,3)])
        self.assertFalse(any(re.search('intro|notice|unrelated', u) for u in checked))

    def test_encoded_filenames_and_five_slot_limit(self):
        gallery = ['NARFMTS014 DN ' + str(i) + '.png' for i in range(1,9)] + ['NARFMTS014 DV 1.png']
        rows, _, _ = self.collect(LINK, gallery=gallery)
        self.assertEqual(rows[0][0]['대표이미지'], CDN + 'NARFMTS014%20DN%201.png')
        self.assertEqual(rows[0][0]['추가이미지'].split(','), [CDN + f'NARFMTS014%20DN%20{i}.png' for i in range(2,7)])
        self.assertEqual(rows[1][0]['추가이미지'].split(','), [rows[1][0]['대표이미지']] * 5)

    def test_partial_mapping_keeps_known_color_and_per_color_sizes(self):
        rows, _, _ = self.collect(gallery=['NARFMTS014_DN.jpg', 'x8bE123456'])
        self.assertEqual(len(rows), 2)
        first, second = rows[0][1], rows[1][1]
        self.assertEqual(first['preassigned_color_id'], first['colors'][0]['id'])
        self.assertNotIn('preassigned_color_id', second)
        self.assertEqual([c['size'] for c in second['colors']], ['095,100', '100,105'])
        self.assertIn('TOP3', second['shared_detail_html'])

    def test_opaque_photos_are_not_assigned_by_order(self):
        rows, _, _ = self.collect('NARFMTS014_DV', gallery=['u8bE6UnfTC', 'x8bE123456'])
        self.assertTrue(all('preassigned_color_id' not in meta for _, meta in rows))
        self.assertEqual([c['color_code'] for c in rows[0][1]['colors']], ['DV'])

    def test_single_color_input_and_price_selection(self):
        rows, calls, checked = self.collect('NARFMTS014-DV', ['size', 'regular_price'])
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0]['색상코드'], 'DV')
        self.assertIsNone(rows[0][0]['판매가'])
        self.assertFalse(checked)
        rows, calls, checked = self.collect(LINK, ['price'])
        self.assertEqual(len(calls), 1)
        self.assertFalse(checked)
        self.assertIsNone(rows[0][0]['정상가'])
        rows, _, _ = self.collect(LINK, ['regular_price'], detail=DETAIL.replace('238,000원', ''))
        self.assertIsNone(rows[0][0]['정상가'])

    def test_failures_are_distinct(self):
        with self.assertRaisesRegex(RuntimeError, '일치하는 품번'):
            self.collect(listing='<input id="totolcnt" value="0">')
        with self.assertRaisesRegex(RuntimeError, '불일치'):
            self.collect(detail=DETAIL.replace('NARFMTS014', 'NARFMTS015'))
        with self.assertRaisesRegex(RuntimeError, '없는 색상코드'):
            self.collect('NARFMTS014_BK')
        with self.assertRaisesRegex(RuntimeError, '상세 링크'):
            self.collect(LINK.replace('www.dennismall.co.kr', 'example.org'))

    def test_detail_only_skips_gallery_and_keeps_short_links(self):
        rows, _, checked = self.collect(LINK, ['detail_page'], detail=DETAIL.replace('NARFMTS014_TOP1.jpg', 'Y8bE6TXl8w'))
        self.assertEqual(len(rows), 2)
        self.assertIn(CDN + 'Y8bE6TXl8w', checked)
        self.assertEqual(len(checked), 3)
        self.assertIsNone(rows[0][0]['대표이미지'])


if __name__ == '__main__':
    unittest.main()
