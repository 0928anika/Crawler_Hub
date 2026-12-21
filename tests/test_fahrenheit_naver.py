import json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch,MagicMock
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import fahrenheit_naver_official as c
from crawler_sdk import CrawlContext
class Ctx:
 def checkpoint(self):pass
 def log(self,*a):pass
 def stage(self,*a):pass
def use_store_tab(page):
 return patch.object(c,'broker_collect',side_effect=lambda ctx,code:c.collect_browser_items(ctx,MagicMock(pages=[page]),code))


class ExistingChromeTests(unittest.TestCase):
 def test_only_the_official_store_tab_is_controlled_and_released_on_failure(self):
  pages=[MagicMock(url=url) for url in ['about:blank','https://brand.naver.com/fahrenheit2',
    'https://example.org/fahrenheit','https://brand.naver.com/other']]
  browser=MagicMock(pages=pages)
  with self.assertRaisesRegex(ValueError,'파렌하이트 탭 필요'):
   c.collect_browser_items(Ctx(),browser,'FPFBH4204')
  browser.new_cdp_session.assert_not_called()
  page=MagicMock(url='https://brand.naver.com/fahrenheit?x=1')
  pages.append(page)
  with patch.object(c,'resolve_product',side_effect=ValueError('상품 오류')),self.assertRaisesRegex(ValueError,'상품 오류'):
   c.collect_browser_items(Ctx(),browser,'FPFBH4204')
  browser.new_cdp_session.assert_called_once_with(page)
  session=browser.new_cdp_session.return_value
  self.assertEqual([call.args for call in session.send.call_args_list],[
   ('Emulation.setFocusEmulationEnabled',{'enabled':True}),
   ('Page.setWebLifecycleState',{'state':'active'}),
   ('Emulation.setFocusEmulationEnabled',{'enabled':False})])
  session.detach.assert_called_once()
  for tab in pages:
   tab.bring_to_front.assert_not_called();tab.close.assert_not_called();tab.route.assert_not_called()
  browser.new_page.assert_not_called()
 def test_tab_navigated_elsewhere_is_left_alone(self):
  page=MagicMock(url='https://brand.naver.com/other')
  with self.assertRaisesRegex(ValueError,'탭이 변경'):
   c.navigate(Ctx(),page,c.SITE+'/fahrenheit/search?q=FPFBH4204')
  page.goto.assert_not_called()
 def test_no_browser_launch_without_opt_in(self):
  with tempfile.TemporaryDirectory() as folder,patch.object(c,'broker_folder',return_value=Path(folder)),patch.object(c,'chrome_endpoint',return_value=None),patch.object(c.subprocess,'Popen') as spawn:
   with self.assertRaisesRegex(ValueError,'chrome://inspect/#remote-debugging'):c.ensure_broker(Ctx())
   spawn.assert_not_called()
 def test_endpoint_is_local_and_opt_in_only(self):
  with tempfile.TemporaryDirectory() as folder:
   profile=Path(folder);port=profile/'DevToolsActivePort'
   for value in ['0\n/devtools/browser/abc','9222\nws://example.org','9222\n/devtools/page/abc','9222\n/devtools/browser/foo/bar']:
    port.write_text(value,encoding='utf-8')
    self.assertIsNone(c.chrome_endpoint_once(profile))
   port.write_text('9222\n/devtools/browser/abc-123',encoding='utf-8')
   self.assertEqual(c.chrome_endpoint_once(profile),'ws://127.0.0.1:9222/devtools/browser/abc-123')
 def test_connection_reuse(self):
  info={'port':1234,'version':c.broker_version()}
  with tempfile.TemporaryDirectory() as folder,patch.object(c,'broker_folder',return_value=Path(folder)),patch.object(c,'broker_info',return_value=info),patch.object(c,'broker_request',return_value=c.broker_version()),patch.object(c.subprocess,'Popen') as spawn:
   self.assertIs(c.ensure_broker(Ctx()),info)
   spawn.assert_not_called()

class Tests(unittest.TestCase):
 def setUp(self):
  self.product=json.loads((ROOT/'tests/fixtures/fahrenheit/product.json').read_text(encoding='utf8'));self.contents=json.loads((ROOT/'tests/fixtures/fahrenheit/contents.json').read_text(encoding='utf8'))
 def test_registration(self):
  from registry import get_brand
  self.assertTrue(get_brand('fahrenheit_naver_official')['available']);self.assertEqual(c.STORE,'fahrenheit')
 def test_search_keeps_original_english_query_and_validates_model(self):
  state=dict(channel=dict(brandUrl='fahrenheit',channelUid='official'),keywordSearch=dict(keyword='FPFAH4203',totalCount=1,simpleProducts=[dict(id=13751254548,naverShoppingSearchInfo=dict(modelName='FPFAH4203'))]))
  page=MagicMock();page.content.return_value='<script>window.__PRELOADED_STATE__ = '+json.dumps(state)+';</script>'
  with patch.object(c,'navigate') as nav:links,uid=c.discover(Ctx(),page,'FPFAH4203')
  self.assertIn('ignoreExp=1',nav.call_args.args[2]);self.assertEqual(uid,'official');self.assertEqual(len(links),1)
  state['channel']['brandUrl']='other';page.content.return_value='<script>window.__PRELOADED_STATE__ = '+json.dumps(state)+';</script>'
  with patch.object(c,'navigate'),self.assertRaises(ValueError):c.discover(Ctx(),page,'FPFAH4203')
 def test_official_options_price_name(self):
  colors,pos,labels=c.color_rows(self.product);self.assertEqual(colors,[dict(color_code='GYD',color_name='다크그레이')]);self.assertEqual(c.common_sizes(Ctx(),self.product,pos,labels),'78,82');self.assertEqual(c.common_price(Ctx(),self.product),119400)
  self.assertEqual(c.product_name(self.product['name'],'FPFAH4203'),'스탠다드핏 카치온 다잉 스트레치 팬츠')
 def test_detail_excludes_common_assets_before_requests(self):
  with patch.object(c,'public_image',return_value={'data':b'valid'}) as image:markup=c.detail(Ctx(),self.product,self.contents,'FPFAH4203',{})
  self.assertEqual(image.call_count,1);self.assertIn('/frht/2026P/FPFAH4203/',markup);self.assertNotIn('/event/',markup);self.assertNotIn('/styleid_public/',markup)
 def test_wrong_product_detail_fails(self):
  with patch.object(c,'public_image',side_effect=AssertionError('unrelated image')):
   with self.assertRaises(ValueError):c.detail(Ctx(),self.product,self.contents,'OTHER',{})
 def test_access_limit_remains_explicit(self):
  page=MagicMock();page.goto.return_value.status=429
  with self.assertRaisesRegex(ValueError,'429'):c.navigate(Ctx(),page,c.SITE+'/fahrenheit/search?q=CODE')
 def test_full_input_is_always_queried_first(self):
  with patch.object(c,'discover',return_value=({'1':'url'},'official')) as discover:
   self.assertEqual(c.resolve_product(Ctx(),None,'FPEAH43310'),({'1':'url'},'official','FPEAH43310'))
  self.assertEqual([call.args[2] for call in discover.call_args_list],['FPEAH43310'])
 def test_missing_exact_input_retries_only_one_character_shorter(self):
  for code in ['FPEAH43310','FPEAX4105A']:
   with patch.object(c,'discover',side_effect=[c.ProductNotFound('0건'),({'1':'url'},'official')]) as discover:
    self.assertEqual(c.resolve_product(Ctx(),None,code)[2],code[:-1])
   self.assertEqual([call.args[2] for call in discover.call_args_list],[code,code[:-1]])
 def test_access_or_parse_errors_never_trigger_model_fallback(self):
  for message in ['네이버 접근 제한 HTTP 429','공식 품번 검색 응답/검색어 확인 실패','공식 스토어 채널 식별자 누락']:
   with patch.object(c,'discover',side_effect=ValueError(message)) as discover:
    with self.assertRaisesRegex(ValueError,message):c.resolve_product(Ctx(),None,'FPEAH43310')
   self.assertEqual(discover.call_count,1)
 def test_both_absent_inputs_are_reported_without_further_trimming(self):
  with patch.object(c,'discover',side_effect=c.ProductNotFound('0건')) as discover:
   with self.assertRaisesRegex(c.ProductNotFound,'모두 공식 모델 일치 없음'):c.resolve_product(Ctx(),None,'FPEAH43310')
  self.assertEqual(discover.call_count,2)
 def test_419_retries_product_and_contents_without_partial_output(self):
  ctx=MagicMock();ctx.enabled.return_value=True;page=MagicMock();captured={'old':True}
  with patch.object(c,'navigate'),patch.object(c,'wait_data',side_effect=[{'id':1},c.Retryable419('공식 contents HTTP 419'),{'id':1},{'body':'ok'}]) as wait:
   self.assertEqual(c.load_product(ctx,page,'url',captured),({'id':1},{'body':'ok'}))
  self.assertEqual(wait.call_count,4);page.wait_for_timeout.assert_called_once_with(2000);self.assertEqual(captured,{})
 def test_419_retry_limit_and_other_errors(self):
  ctx=MagicMock();page=MagicMock()
  with patch.object(c,'navigate') as nav,patch.object(c,'wait_data',side_effect=c.Retryable419('HTTP 419')):
   with self.assertRaisesRegex(c.Retryable419,'2회'):c.load_product(ctx,page,'url',{})
  self.assertEqual(nav.call_count,3);self.assertEqual([x.args[0] for x in page.wait_for_timeout.call_args_list],[2000,4000])
  for error in [ValueError('HTTP 403'),ValueError('HTTP 429'),ValueError('잘못된 응답')]:
   with patch.object(c,'navigate') as nav,patch.object(c,'wait_data',side_effect=error):
    with self.assertRaises(ValueError):c.load_product(ctx,page,'url',{})
   self.assertEqual(nav.call_count,1)
 def test_product_429_then_success_honors_retry_after_and_emits_once(self):
  meta=json.loads((ROOT/'brands/fahrenheit_naver_official.json').read_bytes())
  number=str(self.product['id']);uid=self.product['channel']['channelUid']
  url=c.SITE+'/fahrenheit/products/'+number
  events=[];page=MagicMock()
  page.url=url
  for endpoint in ('product','contents'):
   with self.subTest(endpoint=endpoint),tempfile.TemporaryDirectory() as folder:
    events.clear();attempts=[]
    ctx=CrawlContext('unused',Path(folder)/'out.xlsx',0,['main_image','detail_page'],meta['output_headers'],lambda:None,lambda kind,**data:events.append((kind,data)),input_item={'품번':'FPFAH4203'},mapping_mode='manual')
    def navigate(*args):
     attempts.append(args[-1])
     receive=page.on.call_args.args[1]
     for key,data in [('product',self.product),('contents',self.contents)]:
      response=MagicMock(status=200,headers={})
      response.url=c.SITE+'/n/v2/channels/'+uid+'/products/'+number+('/contents/1/PC' if key=='contents' else '')
      if key==endpoint and len(attempts)==1:
       response.status=429;response.headers={'retry-after':'19'}
       receive(response);response.body.assert_not_called();return
      response.body.return_value=json.dumps(data).encode()
      receive(response)
    with use_store_tab(page),patch.object(c,'discover',return_value=({number:url},uid)) as discover,patch.object(c,'navigate',side_effect=navigate),patch.object(c,'pause') as pause,patch.object(c,'gallery',return_value=['https://shop-phinf.pstatic.net/one.jpg']),patch.object(c,'public_image',return_value={'data':b'valid'}):
     c.crawl(ctx);ctx.finish()
    self.assertEqual(attempts,[url,url]);discover.assert_called_once()
    self.assertEqual([v.args[2] for v in pause.call_args_list],[19])
    self.assertEqual(ctx._unmapped_count,1)
    self.assertTrue(any(kind=='log' and '429' in event['message'] and endpoint in event['message'] for kind,event in events))
 def test_repeated_429_is_bounded_and_next_item_respects_cooldown(self):
  with tempfile.TemporaryDirectory() as folder:
   ctx=MagicMock(output_dir=Path(folder));page=MagicMock()
   with patch.object(c.time,'time',return_value=100),patch.object(c,'pause') as pause,patch.object(c,'navigate',side_effect=c.RateLimited('product')) as nav:
    with self.assertRaisesRegex(c.RateLimited,'자동 재시도 중단'):c.load_product(ctx,page,'url',{})
    self.assertEqual(nav.call_count,3)
    self.assertEqual([v.args[2] for v in pause.call_args_list],[15,30])
    c.respect_cooldown(MagicMock(output_dir=Path(folder)),page)
    self.assertEqual(pause.call_args.args[2],60)
 def test_search_429_is_not_a_missing_or_shortened_model(self):
  page=MagicMock();page.goto.return_value.status=429;page.goto.return_value.headers={'retry-after':'300'}
  with patch.object(c,'pause') as pause,self.assertRaisesRegex(c.RateLimited,'300초'):
   c.resolve_product(Ctx(),page,'FPFBH4204')
  page.goto.assert_called_once();pause.assert_not_called()
 def test_retry_after_http_date_and_invalid_value(self):
  with patch.object(c.time,'time',return_value=100):
   self.assertEqual(c.retry_seconds('Thu, 01 Jan 1970 00:02:03 GMT',15),23)
   for value in ('',None,'-1','bad','NaN'):
    self.assertEqual(c.retry_seconds(value,15),15)
 def test_sdk_end_to_end_with_real_public_response_fixtures(self):
  meta=json.loads((ROOT/'brands/fahrenheit_naver_official.json').read_text(encoding='utf8'));events=[]
  with tempfile.TemporaryDirectory() as folder:
   ctx=CrawlContext('unused',Path(folder)/'out.xlsx',0,['size','price','main_image','additional_images','detail_page'],meta['output_headers'],lambda:None,lambda kind,**data:events.append((kind,data)),input_item={'품번':'FPFAH4203'},mapping_mode='manual')
   page=MagicMock();page.url=c.SITE+'/fahrenheit/products/13751254548'
   with use_store_tab(page),patch.object(c,'discover',return_value=({'13751254548':page.url},self.product['channel']['channelUid'])),patch.object(c,'navigate'),patch.object(c,'wait_data',side_effect=lambda *a:self.product if a[-1]=='product' else self.contents),patch.object(c,'gallery',return_value=['https://shop-phinf.pstatic.net/one.jpg','https://shop-phinf.pstatic.net/two.jpg']),patch.object(c,'public_image',return_value={'data':b'valid'}):c.crawl(ctx);ctx.finish()
   self.assertEqual(ctx._unmapped_count,2)
   raw=next(d for k,d in events if k=='row' and not d.get('header'));self.assertEqual(raw['unmapped']['colors'][0]['size'],'78,82');self.assertEqual(raw['unmapped']['colors'][0]['color_code'],'GYD')
 def test_sdk_fallback_preserves_input_and_uses_official_model(self):
  meta=json.loads((ROOT/'brands/fahrenheit_naver_official.json').read_text(encoding='utf8'));events=[]
  with tempfile.TemporaryDirectory() as folder:
   ctx=CrawlContext('unused',Path(folder)/'out.xlsx',0,['size','price','main_image','additional_images','detail_page'],meta['output_headers'],lambda:None,lambda kind,**data:events.append((kind,data)),input_item={'품번':'FPFAH42030'},mapping_mode='manual')
   page=MagicMock();page.url=c.SITE+'/fahrenheit/products/13751254548'
   with use_store_tab(page),patch.object(c,'discover',side_effect=[c.ProductNotFound('0건'),({'13751254548':page.url},self.product['channel']['channelUid'])]),patch.object(c,'navigate'),patch.object(c,'wait_data',side_effect=lambda *a:self.product if a[-1]=='product' else self.contents),patch.object(c,'gallery',return_value=['https://shop-phinf.pstatic.net/one.jpg','https://shop-phinf.pstatic.net/two.jpg']),patch.object(c,'public_image',return_value={'data':b'valid'}):c.crawl(ctx);ctx.finish()
   self.assertEqual(ctx._unmapped_count,2)
   raw=next(d for k,d in events if k=='row' and not d.get('header'));self.assertEqual(raw['unmapped']['colors'][0]['size'],'78,82');self.assertEqual(raw['unmapped']['colors'][0]['color_code'],'GYD')
   self.assertEqual(raw['row'][0],'FPFAH42030');self.assertEqual(raw['row'][meta['output_headers'].index('공식 모델명')],'FPFAH4203');self.assertIn('/FPFAH4203/',raw['unmapped']['shared_detail_html'])
if __name__=='__main__':unittest.main()
