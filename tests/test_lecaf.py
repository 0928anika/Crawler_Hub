import sys,json,hashlib,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import lecaf_official as c
from crawler_sdk import CrawlContext

class Context:
 def checkpoint(self):pass
 def log(self,*args):pass
 def stage(self,*args):pass

class LecafTests(unittest.TestCase):
 def source(self,no=52):return (ROOT/'tests/fixtures/lecaf'/f'{no}.html').read_text(encoding='utf-8')
 def doc(self,no=52):return c.soup(self.source(no))
 def test_exact_model_match_excludes_related_products(self):
  d=self.doc()
  self.assertEqual(c.identity(d,'LCF044')[0],'써멀 울워크 [남여공용]')
  self.assertIsNone(c.identity(d,'LCF-043',search_confirmed=True))
  self.assertEqual(c.published_codes(d,c.field(d,'상품명')),['LCF-044'])
 def test_official_link_and_product_number(self):
  self.assertEqual(c.product_number('https://lecafmall.com/product/detail.html?product_no=52'),'52')
  self.assertEqual(c.product_number('https://www.lecafmall.co.kr/product/name/52/category/1/'),'52')
  self.assertEqual(c.product_number('123456789012'),'')
  with self.assertRaises(c.CrawlError):c.product_number('https://other.test/product/detail.html?product_no=52')
  with self.assertRaises(c.CrawlError):c.identity(self.doc(),'134')
 def test_actual_color_size_combinations_and_soldout_options(self):
  colors=c.palette(self.source())
  self.assertEqual([x['color_name'] for x in colors],['블랙(남)','블랙(여)','아이보리(여)'])
  self.assertEqual(colors[0]['sizes'],['250','255','260','265','270','275','280'])
  self.assertEqual(colors[1]['sizes'],['230','235','240','245','250'])
  self.assertTrue(all(not x['color_code'] for x in colors))
  others=c.palette(self.source(134))
  self.assertEqual(len(others),6)
  self.assertIn('250',others[0]['sizes']) # published sold-out stock entry stays present
 def test_banner_names_hex_and_nfd_and_product_footer(self):
  d=self.doc();urls=c.detail_urls(d,c.SITE,'LCF-044')
  self.assertEqual(len(urls),7)
  self.assertTrue(any(u.endswith('.gif') for u in urls))
  self.assertIn('하단정보',c.image_path_text(urls[-1]))
  for url in urls:self.assertNotRegex(c.image_path_text(url),r'리뷰|배너|배송|할인')
  self.assertEqual(c.image_path_text('EBB0B0EC86A1'),'배송')
  self.assertIn('배너',c.image_path_text('E18487E185A2E18482E185A5'))
 def test_unmapped_gallery_is_explicit_not_guessed_color(self):
  self.assertEqual(c.linked_gallery(self.doc(),c.SITE),{})
  urls=c.gallery_urls(self.doc(),c.SITE)
  self.assertTrue(urls[0].startswith('https://lecafmall.com/web/product/big/'))
  self.assertTrue(any('/extra/small/' in u for u in urls))
  self.assertTrue(all('/web/product/' in u for u in urls))
 def test_api_failure_is_not_search_zero_and_compact_search_tries_hyphen(self):
  with patch.object(c,'fetch',return_value='<html>접근 오류</html>'):
   with self.assertRaisesRegex(c.CrawlError,'검색 0건 아님'):c.search(Context(),'LCF044')
  seen=[]
  def fetch(ctx,url):seen.append(url);return '<div class="xans-search-result"></div>'
  with patch.object(c,'fetch',side_effect=fetch):self.assertEqual(c.search(Context(),'LCF044'),[])
  self.assertTrue(any('LCF-044' in u for u in seen))
 def test_sdk_manual_candidates_preserve_size_and_independent_prices(self):
  metadata=json.loads((ROOT/'brands/lecaf_official.json').read_text(encoding='utf-8'));events=[]
  photos=c.gallery_urls(self.doc(),c.SITE)[:2]
  with tempfile.TemporaryDirectory() as temp:
   ctx=CrawlContext('unused',Path(temp)/'result.xlsx',0,['size','price','regular_price','main_image','detail_page'],metadata['output_headers'],lambda:None,lambda kind,**data:events.append(dict(kind=kind,**data)),input_item={'품번':'https://lecafmall.com/product/detail.html?product_no=52'},mapping_mode='manual')
   with patch.object(c,'fetch',return_value=self.source()),patch.object(c,'gallery',return_value=photos),patch.object(c,'detail',return_value='<p>실제 본문</p>'),patch.object(c,'checked',return_value={'data':b'photo'}):
    c.crawl(ctx);ctx.finish()
  rows=[e for e in events if e['kind']=='row' and not e.get('header')]
  self.assertEqual(len(rows),2)
  row=dict(zip(metadata['output_headers'],rows[0]['row']))
  self.assertEqual((row['품번'],row['판매가'],row['정상가']),('LCF-044',34000,129000))
  self.assertEqual(rows[0]['unmapped']['colors'][0]['size'],'250,255,260,265,270,275,280')
  self.assertEqual(rows[0]['unmapped']['shared_detail_html'],'<p>실제 본문</p>')
 def test_unselected_images_and_details_are_not_requested(self):
  m=json.loads((ROOT/'brands/lecaf_official.json').read_text(encoding='utf-8'));events=[]
  with tempfile.TemporaryDirectory() as temp:
   ctx=CrawlContext('unused',Path(temp)/'result.xlsx',0,['size','price','regular_price'],m['output_headers'],lambda:None,lambda kind,**data:events.append(dict(kind=kind,**data)),input_item={'품번':'52'},mapping_mode='manual')
   with patch.object(c,'fetch',return_value=self.source()),patch.object(c,'gallery',side_effect=AssertionError('unselected image request')),patch.object(c,'detail',side_effect=AssertionError('unselected detail request')):
    c.crawl(ctx);ctx.finish()
  rows=[e for e in events if e['kind']=='row' and not e.get('header')]
  self.assertEqual(len(rows),3)
 def test_registered_code_hash(self):
  m=json.loads((ROOT/'brands/lecaf_official.json').read_text(encoding='utf-8'))
  self.assertEqual(m['code_hash'],hashlib.sha256((ROOT/'brands/lecaf_official.py').read_bytes()).hexdigest())
  self.assertEqual(m['mapping_mode'],'manual')

if __name__=='__main__':unittest.main()
