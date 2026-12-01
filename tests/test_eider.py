import sys,json,tempfile,unittest,copy,hashlib
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import eider_official as c
from crawler_sdk import CrawlContext
class Context:
 def checkpoint(self):pass
 def log(self,*a):pass
 def stage(self,*a):pass
class Tests(unittest.TestCase):
 def doc(self,sku='DUU26511C2'):return c.BeautifulSoup((ROOT/('tests/fixtures/eider/'+sku+'.html')).read_text('utf-8'),'html.parser')
 def data(self,name):return json.loads((ROOT/('tests/fixtures/eider/'+name+'.json')).read_text('utf-8'))
 def test_full_base_and_official_url_inputs(self):
  self.assertEqual(c.input_code('duu26511'),('DUU26511',False));self.assertEqual(c.input_code('DUU26511C2'),('DUU26511C2',True));self.assertEqual(c.input_code('https://www.k-village.co.kr/goods/DUU26511C2'),('DUU26511C2',True))
  for raw in ['BAD','https://evil.example/goods/DUU26511C2']:
   with self.assertRaises(c.CrawlError):c.input_code(raw)
 def test_real_model_first_is_excluded_but_real_product_first_is_retained(self):
  for sku in ['DUU26511C2','DMW26511C5']:
   d=self.doc(sku);gallery=c.cut_urls(d,sku);self.assertTrue(gallery);self.assertIn('_DG_01.',gallery[0]);self.assertTrue(all('_DM_' not in u for u in gallery+c.cut_urls(d,sku,True)))
  self.assertIn('_DM_01.',str(self.doc('DMW26511C5').select_one('#swiper-goods img')))
 def test_own_product_cut_roles_only_not_recommendations_or_models(self):
  root='https://contents.k-village.co.kr/Prod/2026/D/DUU26511C2/'
  for file in ['DUU26511C2_DM_01.jpg','DUU26511C2_DM_10.jpg','DUU26511C2_DM_30.jpg','OTHER_DG_01.jpg']:self.assertIsNone(c.cut_url(root+file,'DUU26511C2'))
  self.assertIsNone(c.cut_url('https://evil.example/DUU26511C2_DG_01.jpg','DUU26511C2'))
  self.assertTrue(c.cut_url(root+'DUU26511C2_DF_01.jpg/k2dims/optimize?t=1','DUU26511C2'))
 def test_identity_preserves_model_parentheses_and_removes_color(self):
  d=self.doc();info=c.identity(d,'DUU26511C2');self.assertEqual(info['product_name'],'GRATINUM (그래티넘) UNI 라이트 다운 자켓');self.assertEqual(info['color_code'],'C2');self.assertEqual(info['color_name'],'Light Grey')
  with self.assertRaises(c.CrawlError):c.identity(d,'DUU26511Z1')
 def test_search_anonymous_csrf_pagination_and_exact_family(self):
  data=self.data('search');data['response']['searchResult'].append(dict(goodsCd='OTHER999C2',colrList=[]))
  with patch.object(c,'fetch',return_value='<meta name="_csrf" content="test">'),patch.object(c,'api',return_value=data['response']) as api:
   ids=c.search(Context(),'DUU26511')
  self.assertEqual(len(ids),6);self.assertIn('DUU26511C2',ids);self.assertNotIn('OTHER999C2',ids);self.assertEqual(api.call_count,1)
  with patch.object(c,'fetch',return_value='<html>denied</html>'):
   with self.assertRaisesRegex(c.CrawlError,'검색 0건 아님'):c.search(Context(),'DUU26511')
 def test_model_free_detail_has_product_text_real_size_table_and_notice(self):
  d=self.doc();info=c.identity(d,'DUU26511C2')
  with patch.object(c,'pictures',side_effect=lambda ctx,urls,cache,**kw:urls),patch.object(c,'api',return_value=self.data('notice')['response']):body=c.detail_markup(Context(),d,info,[],{})
  doc=c.BeautifulSoup(body,'html.parser');self.assertEqual(len(doc.select('table')),2);self.assertTrue(doc.select('img'));self.assertTrue(all('_DM_' not in n['src'] for n in doc.select('img')));self.assertIn('제품소재',body);self.assertIn('베트남',body);self.assertIn('3XL',body)
 def run_sdk(self,selected,doc=None):
  d=doc or self.doc();m=json.loads((ROOT/'brands/eider_official.json').read_text('utf-8'));events=[]
  def api(ctx,path,data=None):
   self.assertIn('size',selected);self.assertIn('/goods/api/order/size/',path);return self.data('sizes')['response']
  with tempfile.TemporaryDirectory() as f:
   ctx=CrawlContext('unused',Path(f)/'out.xlsx',0,selected,m['output_headers'],lambda:None,lambda k,**d:events.append((k,d)),input_item={'품번':'DUU26511C2'})
   with patch.object(c,'fetch',return_value=str(d)),patch.object(c,'api',side_effect=api),patch.object(c,'pictures',side_effect=AssertionError('unselected image request')):c.crawl(ctx);ctx.finish()
  return [dict(zip(m['output_headers'],d['row'])) for k,d in events if k=='row' and not d.get('header')][0]
 def test_stock_sizes_include_soldout_but_not_sizes_only_in_measurement_chart(self):
  row=self.run_sdk(['size']);self.assertEqual(row['사이즈'],'XS,S,M,L,XL,XXL');self.assertNotIn('3XL',row['사이즈'])
 def test_independent_prices_do_not_use_coupon_benefit_price(self):
  d=self.doc();d.find(id='sell-price')['value']='129,000';d.find(id='tag-price')['value']='299,000';row=self.run_sdk(['price','regular_price'],d);self.assertEqual(row['판매가'],129000);self.assertEqual(row['정상가'],299000)
 def test_metadata_code_hash_and_automatic_mode(self):
  m=json.loads((ROOT/'brands/eider_official.json').read_text('utf-8'));self.assertEqual(m['code_hash'],hashlib.sha256((ROOT/'brands/eider_official.py').read_bytes()).hexdigest());self.assertEqual(m['mapping_mode'],'automatic')
if __name__=='__main__':unittest.main()
