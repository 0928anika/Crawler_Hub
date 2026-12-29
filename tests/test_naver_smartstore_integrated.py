import json, sys, unittest
from pathlib import Path
from unittest.mock import Mock, patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/x) for x in ('app','brands')]
import naver_smartstore_integrated as c
from storage import parse_input

class Tests(unittest.TestCase):
 @unittest.skipUnless(sys.platform=='win32','Windows process creation times')
 def test_reused_pid_is_not_the_previous_broker(self):
  import os,time
  self.assertTrue(c.broker_alive({'pid':os.getpid(),'started':time.time()}))
  self.assertFalse(c.broker_alive({'pid':os.getpid(),'started':1}))
 def test_refused_socket_with_reused_pid_reconnects_once(self):
  import tempfile,time
  from urllib.error import URLError
  stale={'version':c.broker_version(),'ready':True,'pid':42}
  ready=dict(stale,pid=43,started=time.time()+10)
  with tempfile.TemporaryDirectory() as folder, patch.object(c,'broker_folder',return_value=Path(folder)), \
       patch.object(c,'broker_info',side_effect=[stale,ready]),patch.object(c,'broker_alive',return_value=True), \
       patch.object(c,'broker_request',side_effect=[URLError(ConnectionRefusedError()),{'ok':True}]), \
       patch.object(c.subprocess,'Popen') as launch:
   self.assertEqual(c.ensure_broker(Mock()),ready)
   launch.assert_called_once()
 def test_busy_broker_does_not_open_duplicate_connection(self):
  import tempfile
  with tempfile.TemporaryDirectory() as folder, patch.object(c,'broker_folder',return_value=Path(folder)), \
       patch.object(c,'broker_info',return_value={'version':c.broker_version(),'ready':True}), \
       patch.object(c,'broker_request',side_effect=TimeoutError()),patch.object(c,'broker_alive',return_value=True), \
       patch.object(c.subprocess,'Popen') as launch:
   with self.assertRaisesRegex(ValueError,'응답 대기 중'):c.ensure_broker(Mock())
   launch.assert_not_called()
 def test_background_tab_keeps_search_and_detail_on_one_page(self):
  page=Mock(url=c.SITE+'/'+c.STORE+'/search');other=Mock(url='https://example.org/')
  browser=Mock(pages=[other,page]);session=browser.new_cdp_session.return_value
  product={'id':13932123745,'name':'가디건 GQ2KP007B'}
  with patch.object(c,'resolve_numbers',return_value=['13932123745']) as search,patch.object(c,'read_product_page',return_value=(product,'<p>본문</p>','')) as detail:
   items=c.collect_browser_items(Mock(),browser,'GQ2KP007B')
  self.assertEqual(items,[{'product':product,'source':'<p>본문</p>'}])
  self.assertIs(search.call_args.kwargs['page'],page)
  self.assertIs(detail.call_args.kwargs['page'],page)
  browser.new_cdp_session.assert_called_once_with(page)
  self.assertEqual([call.args for call in session.send.call_args_list],[
   ('Emulation.setFocusEmulationEnabled',{'enabled':True}),
   ('Page.setWebLifecycleState',{'state':'active'}),
   ('Emulation.setFocusEmulationEnabled',{'enabled':False})])
  session.detach.assert_called_once()
  page.bring_to_front.assert_not_called();other.goto.assert_not_called()
  browser.new_page.assert_not_called();page.close.assert_not_called()
 def test_background_tab_restores_settings_on_product_failure(self):
  browser=Mock(pages=[Mock(url=c.SITE+'/'+c.STORE)])
  session=browser.new_cdp_session.return_value
  with patch.object(c,'read_product_page',side_effect=ValueError('HTTP 429')):
   with self.assertRaisesRegex(ValueError,'HTTP 429'):
    c.collect_browser_items(Mock(),browser,'13932123745')
  self.assertEqual(session.send.call_args.args,('Emulation.setFocusEmulationEnabled',{'enabled':False}))
  session.detach.assert_called_once()
 def test_unsupported_background_mode_keeps_existing_collection(self):
  page=Mock(url=c.SITE+'/'+c.STORE)
  browser=Mock(pages=[page]);ctx=Mock()
  browser.new_cdp_session.side_effect=RuntimeError('unsupported')
  with c.background_store_tab(ctx,browser) as target:self.assertIs(target,page)
  ctx.log.assert_called_once()
  page.bring_to_front.assert_not_called()
 def test_custom_color_and_size_headings_preserve_combinations(self):
  product={'options':[{'groupName':'신발 사이즈 (mm)'},{'groupName':'컬러 선택'}],
           'optionCombinations':[{'optionName1':'240','optionName2':'블랙','price':0},
                                 {'optionName1':'245','optionName2':'화이트','price':500},
                                 {'optionName1':'250','optionName2':'블랙','price':0}]}
  colors,deltas=c.option_palette(product)
  self.assertEqual([(v['color_name'],v['size']) for v in colors],[('블랙','240,250'),('화이트','245')])
  self.assertEqual(deltas,[0,500,0])
  product['options'][1]['groupName']='포장 색상'
  with self.assertRaisesRegex(ValueError,'복합 옵션'):c.option_palette(product)
 def test_custom_standard_headings_keep_original_values(self):
  product={'optionStandards':[{'optionGroupName':'색상 선택','optionName':'블랙'},
                              {'optionGroupName':'사이즈 선택','optionName':'095'}]}
  color=c.option_palette(product)[0][0]
  self.assertEqual((color['color_name'],color['size']),('블랙','095'))
 def test_seller_size_column_keeps_mapping_and_price(self):
  product={'id':13825218134,'name':'아디다스 테스트화 TEST123','salePrice':83000,
           'naverShoppingSearchInfo':{'modelName':'TEST123'},'productBasicInfo':{'색상(패션)':'블랙'},
           'optionCombinations':[{'optionName1':s,'price':1000} for s in ('230','235','230')]}
  for heading in ('선택','TEST123','블랙','사이즈 선택'):
   product['options']=[{'groupName':heading}]
   ctx=Mock(product_code=str(product['id']),snapshot_collected_at=None)
   ctx.enabled.side_effect=lambda k:k in ('main_image','price','size')
   with patch.object(c,'photo_candidates',return_value=['https://shop-phinf.pstatic.net/test.jpg']),patch.object(c,'prefetch_images'):
    c.collect_one(ctx,ctx.product_code,(product,'',c.SITE+'/nc8425/products/'+ctx.product_code))
   record,choices,_=ctx.emit_unmapped.call_args.args
   self.assertEqual((record['price'],record['size']),(84000,'230,235'))
   self.assertEqual([(v['color_name'],v['size']) for v in choices],[('블랙','230,235')])
 def test_unverified_choices_are_not_sizes(self):
  product={'options':[{'groupName':'선택'}],'productBasicInfo':{'색상':'블랙'}}
  for values in [('230','포장'),('1','2'),('TEST123','TEST456')]:
   with self.assertRaisesRegex(ValueError,'복합 옵션'):
    c.option_palette(dict(product,optionCombinations=[{'optionName1':v} for v in values]))
  with self.assertRaisesRegex(ValueError,'복합 옵션'):
   c.option_palette(dict(product,optionCombinations=[{'optionName1':'230','optionName2':'포장'}]))
 def test_repeated_model_column_must_match_the_same_item(self):
  product={'name':'아디다스 스니커즈 TEST123','naverShoppingSearchInfo':{'modelName':'TEST123'},
           'options':[{'groupName':'품번'},{'groupName':'색상'},{'groupName':'사이즈'}],
           'optionCombinations':[{'optionName1':'TEST123','optionName2':'블랙','optionName3':s,'price':0} for s in ('230','235')]}
  colors,deltas=c.option_palette(product)
  self.assertEqual([(v['color_name'],v['size']) for v in colors],[('블랙','230,235')])
  self.assertEqual(deltas,[0,0])
  product['optionCombinations'][1]['optionName1']='TEST456'
  with self.assertRaisesRegex(ValueError,'품번.*TEST456'):c.option_palette(product)
  product['optionCombinations'][0]['optionName1']='TEST456'
  with self.assertRaisesRegex(ValueError,'품번'):c.option_palette(product)
 def test_nc8425_unreadable_options_keep_photos_in_export_without_mapping(self):
  import io,tempfile
  from crawler_sdk import CrawlContext
  from openpyxl import load_workbook
  number='13825218134'
  main,extra=['https://shop-phinf.pstatic.net/'+name+'.jpg' for name in ('main','extra')]
  product={'id':int(number),'name':'아디다스 테스트 상품','channel':{'url':'nc8425'},
           'options':[{'groupName':'판매자 선택'}],'optionCombinations':[{'optionName1':'세트 A','price':500}],
           'representativeImageUrl':main,'optionalImageUrls':[extra],'salePrice':80000}
  def image(url,**kwargs):
   buf=io.BytesIO();c.Image.new('RGB',(600,600),'blue' if url==main else 'red').save(buf,'JPEG')
   return {'status':'accessible','data':buf.getvalue()}
  headers=['품번','상품명','색상','상품 링크','색상명','색상코드','사이즈','판매가','대표이미지','추가이미지','상세페이지 HTML']
  with tempfile.TemporaryDirectory() as folder,patch.object(c,'STORE','nc8425'),patch.object(c,'check_public_image',side_effect=image),patch.object(c,'broker_collect',return_value=[{'product':product,'source':'<p>상품 본문</p>'}]):
   events=[];out=Path(folder)/'out.xlsx'
   ctx=CrawlContext('unused',out,0,['main_image','additional_images','detail_page','size','price'],headers,lambda:None,lambda kind,**data:events.append((kind,data)),input_item={'품번':number,'스토어 주소':'nc8425'},mapping_mode='manual')
   c.crawl(ctx);ctx.finish()
   records=[data for kind,data in events if kind=='row' and not data.get('header')]
   self.assertEqual(len(records),1);self.assertNotIn('unmapped',records[0])
   self.assertTrue(any(k=='log' and d['level']=='WARNING' and '판매자 선택' in d['message'] and '미수집' in d['message'] for k,d in events))
   book=load_workbook(out,read_only=True)
   try:columns,values=book['결과'].values
   finally:book.close()
   row=dict(zip(columns,values))
   self.assertEqual([row[k] for k in ('색상','색상명','색상코드','사이즈')],[None]*4)
   self.assertEqual(row['대표이미지'],main);self.assertEqual(row['추가이미지'].split(','),[extra]*5)
   self.assertEqual(row['판매가'],80000);self.assertIn('상품 본문',row['상세페이지 HTML'])
 def test_missing_color_allows_photos_but_not_wrong_product_or_failed_images(self):
  ctx=Mock(product_code='13825218134',snapshot_collected_at=None)
  ctx.enabled.side_effect=lambda k:k=='main_image'
  product={'id':int(ctx.product_code),'name':'테스트','options':[{'groupName':'사이즈'}],'optionCombinations':[{'optionName1':'245'}]}
  with patch.object(c,'photo_candidates',return_value=['https://shop-phinf.pstatic.net/main.jpg']) as photos:
   with self.assertRaisesRegex(ValueError,'불일치'):c.collect_one(ctx,'99999999',(product,'',''))
   photos.assert_not_called()
   c.collect_one(ctx,ctx.product_code,(product,'',''))
   self.assertEqual(ctx.emit_result.call_args.args[0]['color_name'],'')
   ctx.emit_unmapped.assert_not_called()
  with self.assertRaisesRegex(ValueError,'상품컷 없음'):c.collect_one(ctx,ctx.product_code,(product,'',''))
  ctx.emit_result.assert_called_once()
 def test_store_and_identifiers(self):
  self.assertEqual(c.store_slug('https://smartstore.naver.com/ncsongpa269/products/13885830324'),'ncsongpa269')
  for value in ['https://evil.com/shop','https://smartstore.naver.com.evil.com/shop','https://user@smartstore.naver.com/shop']:
   with self.assertRaises(ValueError):c.store_slug(value)
  self.assertEqual(c.input_identifier('AB-123'),'AB-123')
 def test_store_once_applies_to_every_input(self):
  heads,rows=parse_input({'codes':'13885830324\nMODEL123','store_url':'https://smartstore.naver.com/ncsongpa269'},{'store_input':True})
  self.assertEqual(heads,['품번','스토어 주소'])
  self.assertTrue(all(r[1]=='https://smartstore.naver.com/ncsongpa269' for r in rows))
  with self.assertRaisesRegex(ValueError,'스토어 주소'):parse_input({'codes':'13885830324'},{'store_input':True})
 def test_notice_omits_masked_contact_shipping_but_keeps_material(self):
  markup=c.notice_table(Mock(),{'productInfoProvidedNoticeView':{'basic':{'제품소재':'면 100%','제조국':'***','A/S 책임자와 전화번호':'02-123-4567','배송안내':'택배 발송','색상':'블랙'}}})
  self.assertIn('면 100%',markup);self.assertIn('블랙',markup)
  for word in ['제조국','책임자','배송','02-123']:self.assertNotIn(word,markup)
 def test_detail_uses_declared_lazy_original_and_filters_shipping(self):
  import io
  from PIL import Image
  buf=io.BytesIO();Image.new('RGB',(600,800),'white').save(buf,'JPEG')
  source='<div class="se-main-container"><div class="se-image"><a data-linkdata=\'{"src":"https://shop-phinf.pstatic.net/product.jpg"}\'></a><img src="data:image/png;base64,AAA"></div><img src="https://shop-phinf.pstatic.net/notice.jpg"></div>'
  cache={}
  def public(ctx,url,values,detail=False):
   result={'data':buf.getvalue(),'status':'accessible'};values[(url,detail)]=result;return result
  with patch.object(c,'public_image',side_effect=public),patch.object(c,'ocr_many',return_value=['상품 사진','배송 안내 교환 반품']):
   markup=c.detail_markup(Mock(),source,{},cache)
  self.assertIn('product.jpg',markup);self.assertNotIn('notice.jpg',markup);self.assertNotIn('data:image',markup)
 def test_display_price_is_preserved_without_combination_prices(self):
  self.assertEqual(c.selected_price(Mock(),{'salePrice':139000,'benefitsView':{'discountedSalePrice':54210}},[]),54210)
 def test_information_merges_concrete_values_without_duplicate_labels(self):
  product={'productBasicInfo':{'모델명':'JP4SHU131','색상':'레드, 브라운','제품 소재':'면 100%','상품번호':'13885830324'},'productInfoProvidedNoticeView':{'basic':{'색상':'상품상세참조','제품소재':'상품상세참조','제조국':'국산','A/S':'***'}}}
  result=c.merged_information(product)
  self.assertEqual(result['색상'],'레드, 브라운');self.assertEqual(result['제품 소재'],'면 100%')
  markup=c.notice_table(Mock(),product)
  self.assertEqual(markup.count('<table'),1);self.assertEqual(markup.count('<th>색상</th>'),1)
  self.assertIn('JP4SHU131',markup);self.assertIn('국산',markup);self.assertNotIn('***',markup)
 def test_basic_information_reads_all_header_value_pairs(self):
  page=Mock();page.get_by_role.return_value.count.return_value=0;page.content.return_value='<table><tr><th>상품번호</th><td>13885830324</td><th>상품상태</th><td>새상품</td></tr><tr><th>배송비</th><td>2500원</td></tr></table>'
  result=c.read_basic_information(page,{'naverShoppingSearchInfo':{'modelName':'JP4SHU131'}})
  self.assertEqual(result,{'상품번호':'13885830324','상품상태':'새상품','모델명':'JP4SHU131','배송비':'2500원'})
 def test_image_download_is_reused_across_detail_and_gallery(self):
  cache={};result={'status':'accessible','data':b'image'}
  with patch.object(c,'check_public_image',return_value=result) as check:
   c.public_image(Mock(),'https://shop-phinf.pstatic.net/product.jpg',cache,True)
   c.public_image(Mock(),'https://shop-phinf.pstatic.net/product.jpg',cache,False)
  self.assertEqual(check.call_count,1)
 def test_real_product_information_list_is_collected(self):
  source=(Path(__file__).resolve().parent/'fixtures/naver_smartstore_integrated/basic_information.html').read_text(encoding='utf-8')
  result=c.parse_basic_information(source)
  self.assertEqual(result['제조일자'],'2026.10.31.')
  self.assertEqual(result['주요소재'],'면, 폴리에스테르')
  self.assertEqual(result['핏'],'루즈핏/오버핏')
  self.assertEqual(result['상품번호'],'13884123546')
 def test_semantic_duplicate_uses_concrete_value_from_either_source(self):
  for basic,notice in [({'제조일자':'2026.10.31.','주요소재':'면, 폴리에스테르'},{'제조연월':'상품 상세페이지 참조','제품소재':'상세 참조'}),({'제조일자':'상세페이지 참조','주요소재':'상세 정보 확인'},{'제조연월':'2026.10.31.','제품소재':'면, 폴리에스테르'})]:
   result=c.merged_information({'productBasicInfo':basic,'productInfoProvidedNoticeView':{'basic':notice}})
   self.assertEqual(result,{'제조일자':'2026.10.31.','주요소재':'면, 폴리에스테르'})
 def test_naver_product_number_is_omitted_from_information_table(self):
  markup=c.notice_table(Mock(),{'productBasicInfo':{'상품번호':'13885830324','모델명':'JP4SHU131'}})
  self.assertNotIn('상품번호',markup);self.assertNotIn('13885830324',markup)
  self.assertIn('JP4SHU131',markup)
 def test_songpa_13886099797_named_color_cross_checks_description(self):
  product={'id':13886099797,'name':'GGPX 골지 니트 가디건 세트 GOAOP032F',
           'options':[{'groupName':'베이지'}],'optionCombinations':[{'optionName1':'베이지','price':0}],
           'productBasicInfo':{'색상(패션)':'베이지','사이즈':'88, FREE'},
           'salePrice':119000,'benefitsView':{'discountedSalePrice':47600}}
  src='<div class="se-main-container"><p>상품품번 : GOAOP032F</p><p><span>색상</span><span> : 033(베이지)</span></p><p>사이즈 : FREE</p></div>'
  palette,prices=c.option_palette(product,src)
  self.assertEqual([(v['color_name'],v['color_code'],v['size']) for v in palette],[('베이지','033','FREE')])
  self.assertEqual(prices,[0])
  ctx=Mock(product_code=str(product['id']),snapshot_collected_at=None)
  ctx.enabled.side_effect=lambda k:k in ('detail_page','price','regular_price','size')
  c.collect_one(ctx,str(product['id']),(product,src,c.SITE+'/ncsongpa318/products/13886099797'))
  result=ctx.emit_result.call_args.args[0]
  self.assertEqual([result[k] for k in ('color_name','color_code','size','price','regular_price')],['베이지','033','FREE',47600,119000])
  self.assertIn('033(베이지)',result['detail_page'])
  self.assertEqual(c.option_palette(product)[0][0]['size'],'')
  product['options']=[{'groupName':'색상 선택'}]
  self.assertEqual(c.option_palette(product,src)[0],palette)
  standard={'optionStandards':[{'optionGroupName':'색상 선택','optionName':'베이지'}]}
  self.assertEqual(c.option_palette(standard,src)[0],palette)
 def test_single_color_standard_uses_only_supported_fields(self):
  product={'optionStandards':[{'optionGroupName':'네이비','optionName':'네이비'}]}
  src='<p>색상：029(네이비)<br>사이즈 : M</p>'
  color=c.option_palette(product,src)[0][0]
  self.assertEqual((color['color_name'],color['color_code'],color['size']),('네이비','029','M'))
 def test_ambiguous_options_are_not_projected_onto_one_color(self):
  product={'options':[{'groupName':'베이지'}],'optionCombinations':[{'optionName1':'베이지'}]}
  with self.assertRaisesRegex(ValueError,'복합 옵션'):c.option_palette(product,'<p>색상 : 123(블랙)</p>')
  src='<p>색상 : 033(베이지)</p><p>사이즈 : FREE</p>'
  with self.assertRaisesRegex(ValueError,'복합 옵션'):
   c.option_palette(dict(product,optionCombinations=[{'optionName1':'베이지'},{'optionName1':'핑크'}]),src)
  with self.assertRaisesRegex(ValueError,'포장'):
   c.option_palette(dict(product,options=[{'groupName':'색상'},{'groupName':'포장'}]),src)
 def test_regular_combination_sizes_still_follow_each_row(self):
  product={'options':[{'groupName':'사이즈'},{'groupName':'색상'}],
           'optionCombinations':[{'optionName1':'M','optionName2':'블랙','price':0},
                                 {'optionName1':'S','optionName2':'화이트','price':500}]}
  palette,deltas=c.option_palette(product,'<p>사이즈 : FREE</p>')
  self.assertEqual([(v['color_name'],v['size']) for v in palette],[('블랙','M'),('화이트','S')])
  self.assertEqual(deltas,[0,500])
 def test_no_options_keeps_real_blank_color_and_size(self):
  colors,deltas=c.option_palette({'id':'13626441762','name':'옵션 없는 상품','optionUsable':False})
  self.assertEqual(colors[0]['color_name'],'');self.assertEqual(colors[0]['color_code'],'');self.assertEqual(colors[0]['size'],'')
 def test_declared_but_unread_color_options_are_not_silently_discarded(self):
  with self.assertRaises(ValueError):c.option_palette({'options':[{'groupName':'색상'}],'optionUsable':True})
 def test_legacy_detail_content_formats(self):
  for data in [{'renderContent':'<img src="a.jpg">'},{'detailContent':'<div>본문</div>'},{'content':{'renderContent':'<p>본문</p>'}}]:self.assertTrue(c.content_html(data))
  self.assertEqual(c.content_html({'content':'상품 없음'}),'')
 def test_no_options_real_sdk_accepts_blank_result_without_mapping(self):
  import tempfile
  from crawler_sdk import CrawlContext
  with tempfile.TemporaryDirectory() as folder:
   events=[];ctx=CrawlContext('unused',Path(folder)/'out.xlsx',0,['main_image'],['품번','상품명','색상','상품 링크','대표이미지'],lambda:None,lambda kind,**data:events.append((kind,data)),input_item={'품번':'13626441762'},mapping_mode='manual')
   product={'id':'13626441762','name':'옵션없는상품','optionUsable':False}
   with patch.object(c,'photo_candidates',return_value=['https://shop-phinf.pstatic.net/photo.jpg']),patch.object(c,'prefetch_images'):
    c.collect_one(ctx,'13626441762',(product,'','https://smartstore.naver.com/ncsongpa269/products/13626441762'))
   ctx.finish()
   row=next(data for kind,data in events if kind=='row' and not data.get('header'))
   self.assertEqual(row['row'][2],'');self.assertNotIn('unmapped',row)
 def test_information_expand_timeout_does_not_fail_product(self):
  page=Mock();page.content.return_value='<div><strong>상품정보</strong><ul><li><div>모델명</div><div>MODEL123</div></li></ul></div>'
  page.get_by_role.return_value.count.return_value=1;page.get_by_role.return_value.first.click.side_effect=TimeoutError('click timeout')
  result=c.read_basic_information(page,{},Mock())
  self.assertEqual(result['모델명'],'MODEL123')
 def test_existing_chrome_keeps_native_download_settings(self):
  runtime=Mock();browser=Mock();browser.contexts=[Mock()];calls=[]
  def connect(endpoint,*,timeout,no_defaults=False):calls.append(no_defaults);return browser
  runtime.chromium.connect_over_cdp=connect
  manager=Mock();manager.__enter__=Mock(return_value=runtime);manager.__exit__=Mock(return_value=False)
  with patch('playwright.sync_api.sync_playwright',return_value=manager),patch.object(c,'chrome_endpoint',return_value='ws://127.0.0.1:9222/devtools/browser/test'):
   with c.naver_browser_session(Mock()) as context:self.assertIs(context,browser.contexts[0])
  self.assertEqual(calls,[True])
  browser.new_browser_cdp_session.return_value.send.assert_called_once_with('Browser.setDownloadBehavior',{'behavior':'default'})
  browser.close.assert_not_called()
 def test_suspended_product_returns_public_info_without_waiting_for_detail(self):
  from contextlib import nullcontext
  page=Mock();page.url='https://smartstore.naver.com/ncsongpa269/products/13628486064';page.content.return_value='<body>이 상품은 현재 판매중지된 상품입니다.</body>'
  product={'id':13628486064,'name':'백팩','optionUsable':False}
  with patch.object(c,'existing_product_tab',return_value=page),patch.object(c,'state_from',return_value={'simpleProductForDetailPage':product}),patch.object(c,'read_basic_information',return_value={}),patch.object(c,'wait_access',side_effect=AssertionError('must not wait')):
   result,body,url=c.read_product_page(Mock(),Mock(),'13628486064')
  self.assertEqual(result['_sourceUnavailable'],'판매중지: 공홈에서 상세 본문 미제공');self.assertEqual(body,'')
 def test_struck_original_price_is_distinct_from_red_selling_price(self):
  product={'salePrice':79000,'benefitsView':{'discountedSalePrice':16900}}
  self.assertEqual(c.selected_regular_price(product),79000)
  self.assertEqual(c.selected_price(Mock(),product,[]),16900)
 def test_regular_price_is_not_invented_without_distinct_discount(self):
  for product in [{'salePrice':79000},{'salePrice':16900,'discountedSalePrice':16900},{'salePrice':None,'discountedSalePrice':16900}]:
   self.assertIsNone(c.selected_regular_price(product))
 def test_model_matching_is_exact(self):
  self.assertTrue(c.exact_model({'naverShoppingSearchInfo':{'modelName':'MODEL123'}},'model123'))
  self.assertTrue(c.exact_model({'name':'블라우스 MODEL123 블랙'},'MODEL123'))
  self.assertFalse(c.exact_model({'name':'블라우스 MODEL1234'},'MODEL123'))
 def test_numeric_input_does_not_search(self):
  browser=Mock()
  self.assertEqual(c.resolve_numbers(Mock(),browser,'13885830324'),['13885830324'])
  browser.assert_not_called()
 def test_single_search_result_ignores_recommendations_and_stops(self):
  page=Mock();page.url=c.SITE+'/ncsongpa318/search?q=GPCJK006F&page=1'
  page.goto.return_value.status=200
  state={'channel':{'url':'ncsongpa318'},'keywordSearch':{'keyword':'GPCJK006F','page':1,
         'totalCount':1,'pageSize':40,'simpleProducts':[{'id':13936409792,'name':'GGPX 블랙 퍼 라운드 자켓 GPCJK006F'}]}}
  page.content.return_value='<script>window.__PRELOADED_STATE__='+json.dumps(state)+'</script>'
  page.locator.return_value.evaluate_all.return_value=[c.SITE+'/ncsongpa318/products/13932123745']
  with patch.object(c,'STORE','ncsongpa318'):
   self.assertEqual(c.resolve_numbers(Mock(),Mock(pages=[page]),'GPCJK006F'),['13936409792'])
  page.goto.assert_called_once()
 def test_late_search_results_stop_after_real_next_link(self):
  page=Mock();page.url=c.SITE+'/ncsongpa318/search?q=GPCJK006F&page=1'
  page.goto.return_value.status=200;page.content.return_value='<body></body>'
  page.locator.return_value.inner_text.return_value='불러오는 중'
  page.locator.return_value.evaluate_all.side_effect=[[],[
     c.SITE+'/ncsongpa318/products/13936409792?',c.SITE+'/other/products/111111',
     c.SITE+'/ncsongpa318/search?q=GPCJK006F&page=2'],[c.SITE+'/ncsongpa318/products/13932123745/']]
  with patch.object(c,'STORE','ncsongpa318'):
   self.assertEqual(c.resolve_numbers(Mock(),Mock(pages=[page]),'GPCJK006F'),['13936409792','13932123745'])
  self.assertEqual(page.goto.call_count,2)
 def test_rate_limited_product_fails_without_waiting_for_login(self):
  page=Mock()
  with self.assertRaisesRegex(ValueError,'HTTP 429.*13936409792'):
   c.wait_access(Mock(),page,'13936409792',429,{})
  page.wait_for_timeout.assert_not_called()
 def test_preopened_product_recovers_finished_product_response(self):
  number='13932123745'
  page=Mock();page.url=c.SITE+'/ncsongpa318/products/'+number+'/'
  page.is_closed.return_value=False;page.content.return_value='<main></main>'
  request=Mock();request.url=c.SITE+'/n/v2/channels/abc/products/'+number
  product={'id':int(number),'name':'GGPX 레이스 셔링 니트 가디건 GQ2KP007B','channel':{'channelUid':'abc'},
           'optionStandards':[{'optionGroupName':'색상','optionName':name} for name in ('핑크','아이보리')],
           'renderContent':'<img src="https://shop-phinf.pstatic.net/item.jpg">'}
  request.response.return_value.status=200;request.response.return_value.body.return_value=json.dumps(product).encode()
  def reload(**kwargs):
   event,handler=page.on.call_args.args
   self.assertEqual(event,'requestfinished')
   handler(request)
   return Mock(status=200)
  page.reload.side_effect=reload
  with patch.object(c,'STORE','ncsongpa318'),patch.object(c,'enrich_notice'):
   result,body,url=c.read_product_page(Mock(),Mock(pages=[page]),number)
  self.assertEqual([v['color_name'] for v in c.option_palette(result)[0]],['핑크','아이보리'])
  self.assertIn('item.jpg',body)
  page.reload.assert_called_once()
  page.remove_listener.assert_called_once_with(*page.on.call_args.args)
 def test_detail_placeholder_uses_matching_search_row_then_reads_real_detail_area(self):
  number='13932123745';name='GGPX 레이스 셔링 니트 가디건 GQ2KP007B'
  page=Mock();page.url=c.SITE+'/ncsongpa318/search?q=GQ2KP007B'
  def goto(url,**kwargs):
   page.url=url
   return Mock(status=200)
  page.goto.side_effect=goto
  page.is_closed.return_value=False
  page.content.return_value='<title>'+name+' : NC송파 GGPX</title><script>window.__PRELOADED_STATE__={"channel":{"url":"ncsongpa318"},"product":{}}</script>'
  page.locator.return_value.first.count.return_value=1
  page.locator.return_value.first.evaluate.return_value='<div class="se-main-container"><img src="https://shop-phinf.pstatic.net/actual.jpg"></div>'
  row={'id':int(number),'name':name,'salePrice':69000,'benefitsView':{'discountedSalePrice':39000},
       'representativeImageUrl':'https://shop-phinf.pstatic.net/main.jpg','optionUsable':True,
       'optionStandards':[{'optionGroupName':'색상','optionName':name} for name in ['핑크','아이보리']]}
  with patch.object(c,'STORE','ncsongpa318'),patch.object(c,'enrich_notice'),patch.object(c,'public_store_product') as home,patch.object(c.time,'monotonic',side_effect=iter(range(100))):
   result,source,url=c.read_product_page(Mock(),Mock(pages=[page]),number,row)
  home.assert_not_called()
  self.assertEqual(result['id'],int(number))
  self.assertEqual(c.selected_price(Mock(),result,[]),39000)
  self.assertEqual(c.selected_regular_price(result),69000)
  self.assertEqual(c.body_image_urls(source),['https://shop-phinf.pstatic.net/actual.jpg'])
  self.assertEqual([o['color_name'] for o in c.option_palette(result)[0]],['핑크','아이보리'])

 def test_store_fallback_only_accepts_exact_title_and_store(self):
  number='13936409792';row={'id':int(number),'name':'GGPX 블랙 퍼 라운드 자켓 GPCJK006F'}
  html='<title>'+row['name']+' : NC송파 GGPX</title>'
  state={'channel':{'url':'ncsongpa318'}}
  with patch.object(c,'STORE','ncsongpa318'),patch.object(c,'public_store_product',return_value=row):
   self.assertEqual(c.listing_for_page(Mock(),number,html,state,None),row)
   self.assertFalse(c.listing_for_page(Mock(),number,html.replace('006F','006FX'),state,None))
   self.assertFalse(c.listing_for_page(Mock(),number,html,{'channel':{'url':'other'}},None))
   with self.assertRaisesRegex(ValueError,'접근 제한'):c.listing_for_page(Mock(),number,html+'<p>서비스 접속이 불가합니다</p>',state,None)

 def test_only_requested_product_containers_are_unwrapped(self):
  number='13936409792'
  row={'id':int(number),'name':'GGPX 블랙 퍼 라운드 자켓 GPCJK006F'}
  self.assertEqual(c.matching_product({'product':{'data':{number:row}}},number,{}),row)
  self.assertFalse(c.matching_product({'product':{'recommended':[row]}},number,{}))
  self.assertFalse(c.matching_product({'product':dict(row,id=12345)},number,{}))
  self.assertFalse(c.matching_product({'product':dict(row,channel={'url':'different'})},number,{}))

 def test_access_failure_never_uses_catalog(self):
  page=Mock();page.url=c.SITE+'/'+c.STORE+'/products/13936409792';page.is_closed.return_value=False
  page.content.return_value='<title>상품</title>'
  with patch.object(c,'listing_for_page') as fallback,patch.object(c.time,'monotonic',side_effect=iter(range(100))):
   with self.assertRaisesRegex(ValueError,'시간 초과'):c.wait_access(Mock(),page,'13936409792',403,{},timeout=6)
   fallback.assert_not_called()

 def test_product_response_variant_must_match_both_channel_and_number(self):
  number='13932123745'
  page=Mock();page.url=c.SITE+'/ncsongpa318/products/'+number
  page.is_closed.return_value=False;page.content.return_value='<main></main>'
  request=Mock();request.url=c.SITE+'/i/v3/channels/abc/products/'+number
  request.response.return_value.status=200
  def reload(**kwargs):
   page.on.call_args.args[1](request)
   return Mock(status=200)
  page.reload.side_effect=reload
  with patch.object(c,'STORE','ncsongpa318'),patch.object(c,'enrich_notice'):
   for uid in ('abc','mismatch'):
    data={'id':int(number),'name':'GGPX GQ2KP007B','channel':{'channelUid':uid},'content':'<p>상품</p>'}
    request.response.return_value.body.return_value=json.dumps({'result':{'product':data}}).encode()
    if uid=='abc':
     result,source,url=c.read_product_page(Mock(),Mock(pages=[page]),number)
     self.assertEqual(result,data);self.assertIn('상품',source)
    else:
     with self.assertRaisesRegex(ValueError,'채널 불일치'):c.read_product_page(Mock(),Mock(pages=[page]),number)

 def test_same_photo_is_screened_once_without_changing_html_or_gallery_order(self):
  import io
  root='https://shop-phinf.pstatic.net/'
  a,b,d,e=[root+s+'.jpg' for s in ('cover','body-copy','second','notice')]
  cache={}
  for url,color in ((a,'red'),(b,'red'),(d,'green'),(e,'blue')):
   buf=io.BytesIO()
   c.Image.new('RGB',(550,600),color).save(buf,format='JPEG')
   cache[(url,True)]={'data':buf.getvalue(),'status':'accessible'}
  source=''.join('<img src="'+u+'">' for u in (b,d,e))
  product={'productImages':[{'imageType':'REPRESENTATIVE','url':a}]}
  with patch.object(c,'ocr_many',return_value=['사진','사진','배송 안내']) as ocr,patch.object(c,'internal_gutter',wraps=c.internal_gutter) as gutter:
   markup=c.detail_markup(Mock(),source,product,cache)
   photos=c.photo_candidates(Mock(),product,source,cache)
  self.assertEqual(photos,[a,d])
  self.assertEqual(c.body_image_urls(markup),[b,d])
  ocr.assert_called_once()
  self.assertEqual(gutter.call_count,3)
 def test_images_only_still_screened_and_ocr_errors_not_dropped(self):
  import io
  url='https://shop-phinf.pstatic.net/1.jpg'
  buf=io.BytesIO();c.Image.new('RGB',(600,600),'blue').save(buf,format='JPEG')
  cache={(url,True):{'status':'accessible','data':buf.getvalue()}}
  with patch.object(c,'ocr_many',return_value=[ValueError('ocr failed')]):
   with self.assertRaisesRegex(ValueError,'ocr failed'):
    c.body_gallery(Mock(),'<img src="'+url+'">',cache)
  with patch.object(c,'ocr_many',return_value=['교환 반품 안내']):
   self.assertEqual(c.body_gallery(Mock(),'<img src="'+url+'">',cache),[])
 def test_parallel_tile_preparation_preserves_pixels_overlap_and_order(self):
  import base64,io,re
  photos=[]
  for w,h,color in [(640,2500,'red'),(1500,900,'green')]:
   buf=io.BytesIO();c.Image.new('RGB',(w,h),color).save(buf,format='PNG');photos.append(buf.getvalue())
  def launch(command,**kwargs):
   script=base64.b64decode(command[-1]).decode('utf-16le')
   manifest=Path(re.search(r"LiteralPath '(.+)' -Raw",script)[1].replace("''","'"))
   tiles=json.loads(manifest.read_text('utf-8'))
   self.assertEqual(len(tiles),3)
   for filename,size,pixel in zip(tiles,[(640,2300),(640,400),(1200,720)],[(255,0,0),(255,0,0),(0,128,0)]):
    with c.Image.open(filename) as im:
     self.assertEqual(im.size,size);self.assertEqual(im.getpixel((0,0)),pixel)
   proc=Mock(returncode=0)
   proc.communicate.return_value=('\n'.join(json.dumps({'text':v}) for v in ['a','b','c']),'')
   return proc
  with patch.object(c.subprocess,'Popen',side_effect=launch):
   self.assertEqual(c.ocr_many(Mock(),photos),['a\nb\n','c\n'])
 def test_live_result_uses_model_and_keeps_input_number(self):
  ctx=Mock(product_code='13885830324',item={'스토어 주소':'https://smartstore.naver.com/ncsongpa269'})
  ctx.enabled.side_effect=lambda k:False
  product={'id':'13885830324','name':'상품 MODEL123','channel':{'url':'ncsongpa269'},'naverShoppingSearchInfo':{'modelName':'MODEL123'},'productInfoProvidedNoticeView':{'basic':{'색상':'블랙'}}}
  with patch.object(c,'broker_collect',return_value=[{'product':product,'source':''}]):c.crawl(ctx)
  row=ctx.emit_result.call_args.args[0]
  self.assertEqual(row['product_code'],'MODEL123');self.assertEqual(row['상품번호'],'13885830324')
 def test_other_store_response_is_rejected(self):
  ctx=Mock(product_code='13885830324',item={'스토어 주소':'https://smartstore.naver.com/ncsongpa269'})
  with patch.object(c,'broker_collect',return_value=[{'product':{'id':'13885830324','channel':{'url':'other'}}}]):
   with self.assertRaisesRegex(ValueError,'스토어'):c.crawl(ctx)

class ShoppingWindowTests(unittest.TestCase):
 home='https://shopping.naver.com/window/outlet/store/102352219'
 number='13740806595'
 sku='SHBAX24200'
 link='https://shopping.naver.com/window-products/outlet/13740806595'

 def setUp(self):
  store=patch.object(c,'STORE',c.store_slug(self.home))
  store.start();self.addCleanup(store.stop)
  self.channel={'channelNo':'102352219','channelUid':'si-test','channelName':'SI'}
  name='씨 긴팔 블라우스 '+self.sku
  self.product=dict(id=self.number,name=name,channel=self.channel,
   naverShoppingSearchInfo={'modelName':name},salePrice=239000,discountedSalePrice=19000,
   options=[{'groupName':'색상'},{'groupName':'사이즈'}],
   optionCombinations=[dict(optionName1=color,optionName2=size,price=0)
    for color in ('카키 프린트','네이비 프린트') for size in ('55','66','77')])
  self.page=Mock(url=self.home)
  def navigate(url,**kwargs):
   self.page.url=url
   return Mock(status=200)
  self.page.goto.side_effect=navigate
  self.page.is_closed.return_value=False

 def markup(self):
  state={'channel':{'id':'102352219'},'product':self.product}
  return '<title>SI</title><script>window.__PRELOADED_STATE__='+json.dumps(state)+'</script>'

 def test_entry_and_store_round_trip(self):
  for link in [self.home+'/?tr=swhl#home',self.home.removeprefix('https://')]:
   heads,rows=parse_input({'codes':self.number+'\n'+self.sku,'store_url':link},{'store_input':True})
   self.assertEqual(heads,['품번','스토어 주소'])
   self.assertEqual(rows,[[self.number,self.home],[self.sku,self.home]])
   self.assertEqual(c.store_slug(rows[0][1]),self.home)
  self.assertEqual(c.product_url(self.number),self.link)
  self.assertEqual(c.resolve_numbers(Mock(),Mock(),self.number,page=self.page),[self.number])
  self.page.goto.assert_not_called()

 def test_invalid_hosts_and_product_instead_of_store(self):
  for invalid in (self.link,self.home+'/search',self.home+'x',self.home.replace('shopping.','shopping.naver.com.evil.'),
                  self.home.replace('https://','https://user@'),self.home.replace('outlet','..')):
   with self.subTest(invalid=invalid):
    with self.assertRaises(ValueError):parse_input({'codes':self.sku,'store_url':invalid},{'store_input':True})
    with self.assertRaises(ValueError):c.store_slug(invalid)

 def test_window_results_ignore_other_channel_and_duplicates(self):
  self.page.locator.return_value.inner_text.return_value='상품 검색 중'
  row=[self.link+'?tr=swhl',json.dumps(dict(content_source_origin='chnl_no',content_source='102352219',
   slot_dtl_chnl_prod_nm=self.product['name']))]
  self.page.locator.return_value.evaluate_all.side_effect=[[],[
   row,row,[self.link+'1','{"content_source_origin":"chnl_no","content_source":"555"}'],
   [self.link+'2','{"slot_dtl_chnl_prod_nm":"SHBAX242001"}'],
   [self.link.replace('/outlet/','/department/'),'{}']]]
  self.assertEqual(c.resolve_numbers(Mock(),Mock(),self.sku,page=self.page),[self.number])
  self.assertEqual(self.page.goto.call_args.args[0],self.home+'/search?q='+self.sku)

 def test_no_result_and_access_failure_are_distinct(self):
  self.page.locator.return_value.evaluate_all.return_value=[]
  self.page.locator.return_value.inner_text.return_value='검색된 상품이 없습니다.'
  with self.assertRaisesRegex(ValueError,'0건'):c.window_search(Mock(),self.page,self.sku)
  self.page.goto.side_effect=lambda *a,**k:Mock(status=429)
  with self.assertRaisesRegex(ValueError,'HTTP 429'):c.window_search(Mock(),self.page,self.sku)

 def test_read_window_product_and_contents(self):
  self.page.content.return_value=self.markup()
  source='<div class="se-main-container"><p>블라우스</p></div>'
  request=Mock(url='https://shopping.naver.com/product-detail/v2/channels/si-test/products/'+self.number+'/contents/13680177161/PC')
  request.response.return_value.status=200
  request.response.return_value.body.return_value=json.dumps({'renderContent':source}).encode()
  def goto(url,**kwargs):
   self.page.url=url
   self.page.on.call_args.args[1](request)
   return Mock(status=200)
  self.page.goto.side_effect=goto
  with patch.object(c,'enrich_notice'):
   product,body,link=c.read_product_page(Mock(),Mock(),self.number,page=self.page)
   self.assertEqual((product,body,link),(self.product,source,self.link))
   self.page.url=self.home
   request.url=request.url.replace('/si-test/','/other/')
   with self.assertRaisesRegex(ValueError,'채널 불일치'):
    c.read_product_page(Mock(),Mock(),self.number,page=self.page)

 def test_only_reuse_a_tab_from_this_store(self):
  self.page.url=self.link
  self.page.content.return_value=self.markup()
  wrong=Mock(url=self.link+'8')
  wrong.content.return_value=self.markup().replace('102352219','102352218')
  smart=Mock(url='https://smartstore.naver.com/si')
  self.assertIs(c.existing_product_tab(Mock(pages=[wrong,smart,self.page])),self.page)
  with self.assertRaisesRegex(ValueError,'매장 탭 필요'):c.existing_product_tab(Mock(pages=[smart,wrong]))

 def test_browser_results_must_match_store_and_number(self):
  for product in (dict(self.product,channel={}),dict(self.product,channel=dict(channelNo='102352218')),
                  dict(self.product,id='13740806594')):
   with self.subTest(product=product['id']),patch.object(c,'broker_collect',return_value=[{'product':product}]):
    ctx=Mock(product_code=self.number,item={'스토어 주소':self.home})
    with self.assertRaisesRegex(ValueError,'불일치'):c.crawl(ctx)
    ctx.emit_result.assert_not_called()

 def test_code_and_number_export_same_model_options_and_price(self):
  for identifier in [self.sku,self.number]:
   ctx=Mock(product_code=identifier,item={'스토어 주소':self.home})
   ctx.enabled.side_effect=lambda key:key in {'size','price','regular_price'}
   with patch.object(c,'broker_collect',return_value=[{'product':self.product,'source':''}]):
    c.crawl(ctx)
   rows=[call.args[0] for call in ctx.emit_result.call_args_list]
   self.assertEqual([(r['color_name'],r['size']) for r in rows],[('카키 프린트','55,66,77'),('네이비 프린트','55,66,77')])
   for row in rows:
    self.assertEqual((row['스토어 주소'],row['상품번호'],row['product_url']),(self.home,self.number,self.link))
    self.assertEqual((row['product_code'],row['price'],row['regular_price']),(self.sku,19000,239000))
    self.assertEqual(row['원본 품번'],self.product['name'])
  self.assertFalse(c.window_model({'name':'AB100 CD200'},self.number,''))

 def test_portal_price_only_never_requires_photo_candidates(self):
  import tempfile
  from crawler_sdk import CrawlContext
  with tempfile.TemporaryDirectory() as tmp:
   headers=['품번','상품명','색상','상품 링크','판매가','정상가','사이즈']
   ctx=CrawlContext('unused',Path(tmp)/'out.xlsx',0,['price','regular_price','size'],headers,
                    lambda:None,lambda *a,**k:None,input_item={'품번':self.number,'스토어 주소':self.home},mapping_mode='manual')
   ctx.configure_collection(c.__file__)
   with patch.object(c,'broker_collect',return_value=[{'product':self.product}]),patch.object(c,'photo_candidates') as photos:
    c.crawl(ctx);ctx.finish()
    photos.assert_not_called()


if __name__=='__main__':unittest.main()
