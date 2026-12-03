import sys,json,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import castelbajac_official as c
FIX=ROOT/'tests/fixtures/castelbajac'
def ok(w=1000,h=1000):return dict(status='accessible',format='JPEG',width=w,height=h,reasons=[])
class Ctx:
 def __init__(self,code='BGFWDW702',fields=('size','price','regular_price','category','main_image','additional_images','detail_page')):
  self.product_code=code;self.fields=set(fields);self.rows=[];self.logs=[];self.failed=None
 def checkpoint(self):pass
 def stage(self,*a):pass
 def log(self,m,level='INFO'):self.logs.append((level,m))
 def enabled(self,f):return f in self.fields
 def emit_result(self,r):self.rows.append(r)
 def fail_item(self,m):self.failed=m
class Fake:
 """Client 대체: URL 별 고정 응답"""
 def __init__(self,routes):self.routes=routes;self.calls=[]
 def get(self,url,referer,json_api=False):
  self.calls.append((url,referer,json_api))
  for key,value in self.routes.items():
   if key in url:
    if isinstance(value,Exception):raise value
    return value
  raise ValueError('HTTP 404 '+url)
class CastelbajacTests(unittest.TestCase):
 def setUp(self):
  self.product=json.loads((FIX/'13828048787.json').read_text(encoding='utf-8'))
  self.contents=json.loads((FIX/'contents.json').read_text(encoding='utf-8'))
  self.state=json.loads((FIX/'search.json').read_text(encoding='utf-8'))
  rows=self.state['keywordSearch']['simpleProducts']
  rows[0].update(productNo=13780000001,name=self.product['name'],category=self.product['category'],
   representativeImageUrl='https://shop-phinf.pstatic.net/a/rep.jpg?type=m510',optionalImageUrls=['//shop-phinf.pstatic.net/a/o1.jpg','https://shop-phinf.pstatic.net/a/o2.jpg'],
   salePrice=381200,benefitsView={'discountedSalePrice':343080})
 def page(self):return '<html><script>window.__PRELOADED_STATE__='+json.dumps(self.state).replace('null','undefined')+'</script></html>'
 def routes(self,**extra):
  return {'/search?q=':self.page(),'/products/13828048787/contents/':self.contents,'/products/13828048787?':self.product,**extra}
 def test_model_boundary_and_color_sku(self):
  self.assertTrue(c.matches('BGFWDW702BK','BGFWDW702'));self.assertTrue(c.matches('BGFWDW702BK','BGFWDW702BK'))
  self.assertFalse(c.matches('BGFWDW7020BK','BGFWDW702'));self.assertFalse(c.matches('XBGFWDW702BK','BGFWDW702'))
  self.assertTrue(c.matches('BGFWDW702','BGFWDW702BK'))  # '2종 택1' 상품: 모델명이 스타일뿐
  self.assertFalse(c.matches('BGFWDW702DB','BGFWDW702BK'))
 def test_state_parses_undefined_and_rejects_other_store(self):
  self.assertEqual(c.state_from(self.page())['keywordSearch']['totalCount'],2)
  self.state['channel']['brandUrl']='other'
  with self.assertRaisesRegex(ValueError,'공식 스토어의 응답이 아닙니다'):c.state_from(self.page())
  with self.assertRaisesRegex(ValueError,'PRELOADED_STATE'):c.state_from('<html>blocked</html>')
 def test_search_both_colors_or_one_color_and_zero(self):
  f=Fake({'/search?q=':self.page()})
  self.assertEqual([str(r['id']) for r in c.search(f,'BGFWDW702')],['13828048787','13828048590'])
  self.assertEqual([str(r['id']) for r in c.search(f,'BGFWDW702DB')],['13828048590'])
  self.assertIn('/castelbajac/search?q=BGFWDW702',f.calls[0][0]);self.assertEqual(f.calls[0][1],c.SITE+'/castelbajac')
  with self.assertRaisesRegex(ValueError,'동일 품번 없음'):c.search(f,'BGFWDW799')
  self.state['keywordSearch']['simpleProducts']=[]
  with self.assertRaisesRegex(ValueError,'검색 결과 0건'):c.search(Fake({'/search?q=':self.page()}),'BGFWDW702')
 def test_options_sizes_free_and_color_groups(self):
  self.assertEqual(c.sizes(self.product),'085,090,095,100')
  self.assertEqual(c.parse_options({'optionCombinations':[]}),{'':['FREE']})
  two={'options':[{'groupName':'색상'},{'groupName':'사이즈'}],'optionCombinations':[
   {'optionName1':'블랙','optionName2':'M'},{'optionName1':'블랙','optionName2':'L'},{'optionName1':'화이트','optionName2':'M'}]}
  self.assertEqual(dict(c.parse_options(two)),{'블랙':['M','L'],'화이트':['M']})
 def test_notice_table_from_korean_keys_without_masked_values(self):
  rows=dict(c.notice_rows(self.product))
  self.assertEqual(rows['색상'],'BLACK');self.assertNotIn('A/S 책임자와 전화번호',rows)
  self.assertEqual(c.notice_color(self.product),'BLACK')
  self.assertEqual(dict(c.notice_rows({'productInfoProvidedNoticeView':{'type':'WEAR','wear':{'material':'면','color':'상세설명참조'}}})),{'제품소재':'면','색상':'상세설명참조'})
  self.assertIn('<table',c.notice_html(c.notice_rows(self.product)))
 def test_prices(self):
  item=self.state['keywordSearch']['simpleProducts'][0]
  self.assertEqual(c.sale_price(Ctx(),item,self.product),343080);self.assertEqual(c.regular_price(Ctx(),item),490000)
  self.assertEqual(c.sale_price(Ctx(),{'id':1},{'salePrice':50400}),50400);self.assertIsNone(c.regular_price(Ctx(),{'name':'상품'}))
 def test_clean_name(self):
  self.assertEqual(c.product_name(self.product['name'],'BGFWDW702BK'),'여성 퀼팅 후드 다운 점퍼')
 def test_detail_original_from_linkdata_and_proxy(self):
  self.assertEqual(c.detail_urls(self.contents),['https://castelgolf.cafe24.com/BG/DB/BGFWDW702BK/BGFWDW702BK.jpg'])
  for row in json.loads((FIX/'proxy_details.json').read_text(encoding='utf-8')):
   self.assertEqual(c.detail_original(row['proxy']),row['original'])
  html='<img src="data:image/png;base64,xx" data-src="'+row['proxy']+'">'
  self.assertEqual(c.detail_urls({'renderContent':html}),[row['original']])
  self.assertEqual(c.detail_original('https://x.test/a.html'),'')
 def test_crawl_end_to_end_single_color(self):
  ctx=Ctx('BGFWDW702BK');f=Fake(self.routes())
  with patch.object(c,'Client',return_value=f),patch.object(c,'check_public_image',return_value=ok()):c.crawl(ctx)
  self.assertIsNone(ctx.failed);self.assertEqual(len(ctx.rows),1);r=ctx.rows[0]
  self.assertEqual((r['product_code'],r['color'],r['color_name'],r['color_code']),('BGFWDW702','BLACK','BLACK','BK'))
  self.assertEqual(r['product_url'],c.SITE+'/castelbajac/products/13828048787');self.assertEqual(r['size'],'085,090,095,100')
  self.assertEqual((r['price'],r['regular_price']),(343080,490000));self.assertEqual(r['product_name'],'여성 퀼팅 후드 다운 점퍼')
  self.assertEqual(r['main_image'],'https://shop-phinf.pstatic.net/a/rep.jpg')
  self.assertEqual(r['additional_images'].split(','),['https://shop-phinf.pstatic.net/a/o1.jpg','https://shop-phinf.pstatic.net/a/o2.jpg']*2+['https://shop-phinf.pstatic.net/a/o1.jpg'])
  self.assertIn('https://castelgolf.cafe24.com/BG/DB/BGFWDW702BK/BGFWDW702BK.jpg',r['detail_page']);self.assertIn('상품정보제공고시',r['detail_page'])
  urls=[u for u,_,_ in f.calls]
  self.assertTrue(any('/n/v2/channels/'+c.CHANNEL_UID+'/products/13828048787?withWindow=false' in u for u in urls))
  self.assertTrue(any('/contents/13780000001/PC?isResponsive=true' in u for u in urls))
  self.assertTrue(all(ref.endswith('/products/13828048787') for u,ref,_ in f.calls if '/n/v2/' in u))
 def test_api_failure_still_emits_and_rate_limit_stops(self):
  ctx=Ctx('BGFWDW702BK',('size',));f=Fake(self.routes(**{'/products/13828048787?':ValueError('HTTP 403')}))
  with patch.object(c,'Client',return_value=f):c.crawl(ctx)
  self.assertEqual(ctx.rows[0]['color'],'BK');self.assertTrue(any('상품 API 조회 실패' in m for _,m in ctx.logs))
  ctx=Ctx('BGFWDW702BK',('size',));f=Fake(self.routes(**{'/products/13828048787?':c.RateLimited('/x',429)}))
  with patch.object(c,'Client',return_value=f):
   with self.assertRaises(c.RateLimited):c.crawl(ctx)
  self.assertIn('요청 제한',ctx.failed)
 def test_bad_images_are_skipped_not_fatal(self):
  ctx=Ctx('BGFWDW702BK',('main_image','additional_images','detail_page'))
  def check(url,**k):return ok(300,300) if 'rep.jpg' in url else dict(status='inaccessible',reasons=['HTTP 404']) if 'cafe24' in url else ok()
  with patch.object(c,'Client',return_value=Fake(self.routes())),patch.object(c,'check_public_image',side_effect=check):c.crawl(ctx)
  r=ctx.rows[0];self.assertEqual(r['main_image'],'https://shop-phinf.pstatic.net/a/o1.jpg');self.assertNotIn('cafe24',r['detail_page']);self.assertIn('<table',r['detail_page'])
 def test_color_option_product_rows_per_color_without_guessed_photos(self):
  item=self.state['keywordSearch']['simpleProducts'][0];item['naverShoppingSearchInfo']['modelName']='BGFWDW702'
  self.state['keywordSearch']['simpleProducts']=[item]
  self.product.update(options=[{'groupName':'색상'},{'groupName':'사이즈'}],optionCombinations=[{'optionName1':'BK 블랙','optionName2':'M','price':0},{'optionName1':'WH 화이트','optionName2':'L','price':0}])
  ctx=Ctx('BGFWDW702')
  with patch.object(c,'Client',return_value=Fake(self.routes())),patch.object(c,'check_public_image',return_value=ok()):c.crawl(ctx)
  self.assertEqual([(r['color'],r['size']) for r in ctx.rows],[('BK 블랙','M'),('WH 화이트','L')]);self.assertNotIn('main_image',ctx.rows[0])
  ctx=Ctx('BGFWDW702BK')
  with patch.object(c,'Client',return_value=Fake(self.routes())),patch.object(c,'check_public_image',return_value=ok()):c.crawl(ctx)
  self.assertEqual([r['color'] for r in ctx.rows],['BK 블랙'])
 def test_client_retries_then_raises_rate_limited(self):
  from urllib.error import HTTPError
  client=c.Client(Ctx())
  class Opener:
   n=0
   def open(self,req,timeout):
    Opener.n+=1;raise HTTPError(req.full_url,429,'x',{},None)
  client.opener=Opener()
  with patch.object(c,'pause') as p:
   with self.assertRaises(c.RateLimited):client.get(c.SITE+'/castelbajac/search?q=X',c.SITE)
  self.assertEqual(Opener.n,4);self.assertEqual([a.args[1] for a in p.call_args_list],[5,15,40])
 def test_client_ssl_fallback_and_json(self):
  import ssl,io
  from urllib.error import URLError
  client=c.Client(Ctx())
  class Resp(io.BytesIO):
   def geturl(self):return c.SITE+'/n/v2/x'
   def __enter__(self):return self
   def __exit__(self,*a):pass
  class Bad:
   def open(self,req,timeout):raise URLError(ssl.SSLCertVerificationError('self signed'))
  class Good:
   def open(self,req,timeout):
    assert req.get_header('Referer')==c.SITE+'/castelbajac/products/1';return Resp(b'{"id":1}')
  client.opener=Bad()
  with patch.object(c,'build_opener',return_value=Good()):
   self.assertEqual(client.get(c.SITE+'/n/v2/x',c.SITE+'/castelbajac/products/1',True),{'id':1})
  self.assertTrue(client.insecure)
if __name__=='__main__':unittest.main()
