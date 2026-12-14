import json,sys,unittest
from pathlib import Path
from unittest.mock import patch
from bs4 import BeautifulSoup
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import benettonkids_official as c
FIX=ROOT/'tests/fixtures/benettonkids'
class Context:
 product_code='QAMT09511'
 def __init__(self,fields=()):self.fields=fields;self.rows=[];self.errors=[]
 def checkpoint(self):pass
 def stage(self,*a):pass
 def log(self,*a):pass
 def enabled(self,k):return k in self.fields
 def emit_result(self,r):self.rows.append(r)
 def fail_item(self,m):self.errors.append(m)
def doc(color='MT'):return BeautifulSoup((FIX/(color+'.html')).read_bytes(),'html.parser')
def fetch(ctx,url,payload=None):
 if payload is not None:return (FIX/'search.json').read_bytes()
 pid=c.parse_qs(c.urlsplit(url).query)['productcode'][0]
 return (FIX/('MT.html' if pid.endswith('57473') else 'IV.html')).read_bytes()
class Tests(unittest.TestCase):
 def test_registered_brand(self):
  from registry import get_brand
  b=get_brand('benettonkids_official');self.assertTrue(b['available']);self.assertEqual(b['mapping_mode'],'automatic')
 def test_search_uses_kids_only_and_exact_model(self):
  data=json.loads((FIX/'search.json').read_bytes());data['result'] += [dict(data['result'][0],productcode='adult',shop_div_code='B'),dict(data['result'][0],productcode='wrong',prodcode='QAMT095110')];data['count']=4
  with patch.object(c,'fetch',return_value=json.dumps(data).encode()) as request:ids=c.search(Context(),'QAMT09511')
  self.assertEqual(set(ids),{'004002000000057473','004002000000057472'});self.assertEqual(request.call_args.args[2]['shopcode'],'O')
 def test_product_rejects_adult_brand_and_wrong_model(self):
  with patch.object(c,'fetch',side_effect=fetch):
   self.assertIsNotNone(c.product(Context(),'004002000000057473','QAMT09511'));self.assertIsNone(c.product(Context(),'004002000000057473','QAMT095110'))
  source=(FIX/'MT.html').read_text('utf-8').replace('"shop_div_code":"O"','"shop_div_code":"B"')
  d=doc();node=next(n for n in d.select('script:not([src])') if 'let productInfo' in n.get_text() or 'var productInfo' in n.get_text() or 'const productInfo' in n.get_text());info=c.inline_json(d,'productInfo');info['shop_div_code']='B';node.string='let productInfo='+json.dumps(info)+';'
  with patch.object(c,'fetch',return_value=str(d).encode()),self.assertRaisesRegex(ValueError,'키즈 브랜드'):c.product(Context(),'004002000000057473','QAMT09511')
 def test_gallery_matches_own_color_and_not_recommendations(self):
  for color in ('MT','IV'):
   d=doc(color);info=c.inline_json(d,'productInfo');urls=c.gallery_urls(d,info)
   self.assertGreater(len(urls),1);self.assertTrue(all('QAMT09511'+color+'_PB_' in url for url in urls))
 def test_detail_preserves_description_notice_size_and_diagram(self):
  d=doc();info=c.inline_json(d,'productInfo')
  with patch.object(c,'image_info',return_value={'status':'accessible'}):body=c.detail(Context(),d,info,{})
  text=BeautifulSoup(body,'html.parser').get_text(' ',strip=True)
  for word in ('배색 카라','제조국','중국','면 58%','68','100.4','단위 (cm)'):self.assertIn(word,text)
  self.assertIn('/real_size/',body);self.assertNotIn('배송안내',text);self.assertNotIn('상품평',text);self.assertNotIn('<script',body)
 def test_both_colors_options_and_independent_prices(self):
  ctx=Context(('size','price','regular_price','detail_page'))
  with patch.object(c,'fetch',side_effect=fetch),patch.object(c,'image_info',return_value={'status':'accessible'}):c.crawl(ctx)
  self.assertEqual({r['color_code'] for r in ctx.rows},{'MT','IV'});self.assertFalse(ctx.errors)
  for r in ctx.rows:self.assertEqual((r['price'],r['regular_price']),(33000,69000));self.assertIn('150',r['size']);self.assertIn('real_size',r['detail_page'])
 def test_direct_link_expands_other_colors_without_search(self):
  ctx=Context();ctx.product_code=c.SITE+'/product/view?productcode=004002000000057473'
  with patch.object(c,'fetch',side_effect=fetch),patch.object(c,'search',side_effect=AssertionError('must not search')):c.crawl(ctx)
  self.assertEqual({r['color_code'] for r in ctx.rows},{'MT','IV'})
if __name__=='__main__':unittest.main()
