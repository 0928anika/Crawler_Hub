import json,sys,hashlib,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import arena_official as c
from crawler_sdk import CrawlContext
FIX=ROOT/'tests/fixtures/arena'
class Context:
 def checkpoint(self):pass
 def stage(self,*a):pass
 def log(self,*a):pass
class ArenaTests(unittest.TestCase):
 def source(self,no=12803):return (FIX/f'{no}.html').read_text(encoding='utf-8')
 def doc(self,no=12803):return c.soup(self.source(no))
 def test_identity_uses_exact_published_model_color_not_recommendations(self):
  doc=self.doc();info=c.identity(doc,'A7SL1LO81')
  self.assertEqual((info['base'],info['sku'],info['color_code'],info['color_name']),('A7SL1LO81','A7SL1LO81WHT','WHT','WHITE'))
  self.assertIsNone(c.identity(doc,'A7SL1LO82'))
  self.assertIsNone(c.identity(doc,'A7SL1LO81BLK'))
  self.assertNotIn('ARENA',info['product_name'])
  doc.select_one('.productInfoBox .div3').string='A7SL1LO81BLK'
  with self.assertRaisesRegex(c.CrawlError,'품번 불일치'):c.identity(doc,'A7SL1LO81')
 def test_original_sizes_include_soldout_and_are_not_extra_product_options(self):
  self.assertEqual(c.stock_sizes(self.source(),'12803'),'S(85),M(90),L(95),XL(100),2XL(105)')
  self.assertEqual(c.stock_sizes(self.source(10547),'10547'),'XS(80),S(85),M(90),L(95),XL(100),2XL(105)')
  self.assertEqual(c.stock_sizes(self.source(6379),'6379'),'000')
 def test_gallery_keeps_only_actual_sku_and_excludes_additional_purchases(self):
  doc=self.doc(10547);sku=c.identity(doc,'')['sku'];urls=c.gallery_urls(doc,c.SITE,sku)
  self.assertEqual(len(urls),2)
  self.assertTrue(all('/'+sku+'/' in u for u in urls))
  self.assertFalse(any('A5AC1AU02' in u or 'custom_141683' in u for u in urls))
 def test_product_body_and_notice_are_kept_but_promotional_banners_are_removed(self):
  doc=self.doc();urls=c.detail_urls(doc,c.SITE,'A7SL1LO81WHT')
  self.assertTrue(any('model1.webp' in u for u in urls))
  self.assertTrue(any('/fit_guide/' in u for u in urls))
  self.assertTrue(any('/wash/' in u for u in urls))
  self.assertFalse(any('/banner/' in u or u.endswith('/notice/notice.jpg') for u in urls))
  self.assertEqual(dict(c.notice_pairs(doc))['색상'],'WHITE')
  with patch.object(c,'pictures',side_effect=lambda ctx,urls,cache,detail=False:urls):
   markup=c.detail_markup(Context(),doc,c.SITE,c.identity(doc,''),{},[])
  self.assertEqual(markup.count('<table'),1)
  self.assertIn('폴리에스터',markup)
  self.assertIn('26년 7월',markup)
  self.assertNotIn('배송비',markup)
 def test_independent_sale_and_regular_prices(self):
  d=self.doc();d.select_one('[data-title="판매가"] .desc').string='99,000원'
  self.assertEqual(c.sale_price(d),99000)
  self.assertEqual(c.amount(c.field(d,'소비자가')),129000)
  n=d.new_tag('span',id='span_product_price_sale');n.append('79,000원 ');n.append(c.soup('<span>(20,000원 할인)</span>').span);d.body.append(n)
  self.assertEqual(c.sale_price(d),79000)
 def test_search_and_input_links_are_official_and_access_failure_is_distinct(self):
  self.assertEqual(c.product_number('https://www.arena.co.kr/product/detail.html?product_no=12803'),'12803')
  with self.assertRaises(c.CrawlError):c.product_number('https://other.example/product/detail.html?product_no=12803')
  with patch.object(c,'fetch',return_value='<html>Access denied</html>'):
   with self.assertRaisesRegex(c.CrawlError,'검색 0건 아님'):c.search(Context(),'A7SL1LO81')
  with patch.object(c,'fetch',return_value=(FIX/'search.html').read_text(encoding='utf-8')):
   self.assertEqual(len(c.search(Context(),'A7SL1LO81')),1)
 def test_sdk_unselected_images_and_detail_do_not_make_requests(self):
  m=json.loads((ROOT/'brands/arena_official.json').read_text(encoding='utf-8'));events=[]
  with tempfile.TemporaryDirectory() as t:
   ctx=CrawlContext('unused',Path(t)/'out.xlsx',0,['size','price','regular_price'],m['output_headers'],lambda:None,lambda kind,**data:events.append(dict(kind=kind,**data)),input_item={'품번':'A7SL1LO81'})
   with patch.object(c,'search',return_value=[c.SITE+'/product/detail.html?product_no=12803']),patch.object(c,'fetch',return_value=self.source()),patch.object(c,'pictures',side_effect=AssertionError('unselected image network')),patch.object(c,'detail_markup',side_effect=AssertionError('unselected detail network')):
    c.crawl(ctx);ctx.finish()
  rows=[e for e in events if e['kind']=='row' and not e.get('header')];self.assertEqual(len(rows),1)
  row=dict(zip(m['output_headers'],rows[0]['row']));self.assertEqual(row['색상코드'],'WHT');self.assertEqual(row['판매가'],129000)
 def test_hash_and_automatic_mapping_metadata(self):
  m=json.loads((ROOT/'brands/arena_official.json').read_text(encoding='utf-8'));self.assertEqual(m['code_hash'],hashlib.sha256((ROOT/'brands/arena_official.py').read_bytes()).hexdigest());self.assertEqual(m['mapping_mode'],'automatic')
if __name__=='__main__':unittest.main()
