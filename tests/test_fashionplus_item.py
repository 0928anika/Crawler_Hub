import sys,json,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import fashionplus_item as c
class C:
 def __init__(self,fields=()):self.fields=fields;self.product_code='432217746';self.rows=[];self.unmapped=[];self.errors=[]
 def checkpoint(self):pass
 def stage(self,*a):pass
 def log(self,*a):pass
 def enabled(self,k):return k in self.fields
 def emit_result(self,r):self.rows.append(r)
 def emit_unmapped(self,*a,**kw):self.unmapped.append((a,kw))
 def fail_item(self,m):self.errors.append(m)
class FashionplusItemTests(unittest.TestCase):
 def test_number_or_link_and_external_rejection(self):
  self.assertEqual(c.item_number('432217746'),'432217746');self.assertEqual(c.item_number('https://www.fashionplus.co.kr/goods/detail/432217746?x=1'),'432217746')
  for v in ('CODE123','https://evil.test/goods/detail/432217746'):
   with self.assertRaises(c.CollectionError):c.item_number(v)
 def test_original_product_name_and_standard_prices(self):
  doc=c.BeautifulSoup((ROOT/'tests/fixtures/fashionplus_item/432217746_product.html').read_text(encoding='utf-8'),'html.parser')
  doc.append(c.BeautifulSoup('<script type="application/ld+json">{"@type":"Product","sku":"seller_MODEL","mpn":432217746}</script>','html.parser'))
  self.assertIn('RMDVM4382',c.product_info(doc,'432217746')['product_name']);self.assertEqual(c.read_price(doc),99000);self.assertEqual(c.read_price(doc,True),319000)
 def test_category_from_official_script_full_category(self):
  # 2026-11-20 실조회(416083574): 화면 분류 링크는 브랜드샵뿐, 스크립트 fullCategory에 공식 분류가 있음
  doc=c.BeautifulSoup("<div class='mm_breadcrumb'><a href='/goods/brand-shop/13340'>레드페이스 ></a></div><script>var x={fullCategory: '아웃도어/레저>등산잡화>장갑', brand_name: '레드페이스'};var y={'1st_category_name': '추천', '2nd_category_name': '상품'};</script>",'html.parser')
  self.assertEqual(c.read_category(doc),'아웃도어/레저 > 등산잡화 > 장갑')
  doc=c.BeautifulSoup("<script>fullCategory: '',\n'1st_category_name': '여성', '2nd_category_name': '신발', '3rd_category_name': ''</script>",'html.parser')
  self.assertEqual(c.read_category(doc),'여성 > 신발')
  doc=c.BeautifulSoup("<div class='mm_breadcrumb'><a href='/goods/brand-shop/1'>브랜드</a></div><script>fullCategory: '',</script>",'html.parser')
  self.assertIsNone(c.read_category(doc))                              # 브랜드를 분류로 쓰지 않음
  import importlib.util
  spec=importlib.util.spec_from_file_location('fp_crop_cat',ROOT/'brands'/'fashionplus_item_crop.py');crop=importlib.util.module_from_spec(spec);spec.loader.exec_module(crop)
  self.assertEqual(crop.read_category(c.BeautifulSoup("<script>fullCategory: '여성>잡화'</script>",'html.parser')),'여성 > 잡화')
 def test_phone_mpo_detail_photo_is_kept(self):
  # 2026-12-21 452980380: KakaoTalk_..._08.jpg는 삼성폰 MPO(JPEG 2프레임). 예전엔 '움직이는 이미지'로 몰래 제외됨
  import io
  from PIL import Image
  def jpg(color,mpo=False):
   b=io.BytesIO();im=Image.new('RGB',(1050,1400),color)
   if mpo:im.save(b,'MPO',save_all=True,append_images=[Image.new('RGB',(320,240),color)])
   else:im.save(b,'JPEG')
   return b.getvalue()
  gif=io.BytesIO();Image.new('RGB',(600,800),'red').save(gif,'GIF',save_all=True,append_images=[Image.new('RGB',(600,800),'blue')])
  files={'https://shop-phinf.pstatic.net/a/KakaoTalk_07.jpg':jpg('gray'),'https://shop-phinf.pstatic.net/a/KakaoTalk_08.jpg':jpg('black',True),'https://img.test/move.gif':gif.getvalue()}
  doc=c.BeautifulSoup('<div class="m_prodetail-desc"><div class="mm_pinchzoom-wrapper">'+''.join('<img src="data:image/gif;base64,R0lGOD" data-preload="{ \'_src\': \'%s\', \'_src2\': \'\', \'_isPass\': true }">'%u for u in files)+'</div></div>','html.parser')
  self.assertEqual(Image.open(io.BytesIO(files['https://shop-phinf.pstatic.net/a/KakaoTalk_08.jpg'])).format,'MPO')
  logs=[]
  class L(C):
   def log(self,*a):logs.append(a[0])
  with patch.object(c,'soup_get',return_value=doc),patch.object(c,'fetch',side_effect=lambda ctx,u,limit=0:files[u]):photos=c.detail_candidates(L(),'link',{})
  self.assertEqual(photos,list(files)[:2])
  self.assertTrue(any('상세 사진 제외' in m and 'move.gif' in m for m in logs),logs)
 def test_wrong_canonical_is_not_adopted(self):
  doc=c.BeautifulSoup('<meta property="og:url" content="https://www.fashionplus.co.kr/goods/detail/2"><div class="m__product-info"><p class="text_product">상품</p></div><script type="application/ld+json">{"@type":"Product","sku":"seller_MODEL","mpn":432217746}</script>','html.parser')
  with self.assertRaises(c.CollectionError):c.product_info(doc,'1')
 def test_flat_official_options_and_stock_are_preserved(self):
  raw=(ROOT/'tests/fixtures/fashionplus_item/432217746_options.json').read_bytes()
  with patch.object(c,'fetch',return_value=raw):colors,sizes,rows=c.read_options(C(),'link')
  self.assertEqual(colors,[{'color_name':'BLACK','color_code':''}]);self.assertEqual(sizes,['100','105','110']);self.assertEqual(rows[0]['option_id'],432217748);self.assertEqual(rows[0]['stock'],1)
 def test_nested_unknown_and_no_options_are_not_discarded(self):
  raw=[{'options':[{'_name':'RED','options':[{'_name':'S','_stock':0,'_id':1}]},{'_name':'특수옵션: A+B'}]}]
  with patch.object(c,'fetch',return_value=json.dumps(raw).encode()):colors,sizes,rows=c.read_options(C(),'link')
  self.assertEqual(rows[0]['label'],'RED / S');self.assertEqual(rows[0]['stock'],0);self.assertEqual(sizes,['S']);self.assertEqual(len(colors),2)
  with patch.object(c,'fetch',return_value=b'[]'):colors,_,_=c.read_options(C(),'link')
  self.assertEqual(colors[0]['color_name'],'옵션 미표시')
 def test_gallery_keeps_all_source_photos_without_studio_filter(self):
  doc=c.BeautifulSoup('<div class="m_prodetail-head-thumbnail">'+''.join('<button class="btn_thumbnail"><img src="https://example.test/'+str(i)+'.jpg"></button>' for i in range(8))+'</div>','html.parser')
  with patch.object(c,'image_info',return_value={'width':900,'height':2100}):photos=c.gallery(C(),doc,{})
  self.assertEqual(len(photos),8);self.assertTrue(photos[0].endswith('/0.jpg'))
 def test_original_body_text_tables_and_all_product_images_preserved(self):
  doc=c.BeautifulSoup('<div class="m_prodetail-desc"><div class="mm_pinchzoom-wrapper"><p>원본 상품 설명</p><img src="https://example.test/product.jpg"><table><tr><th>사이즈</th><td>100</td></tr></table><img src="https://example.test/shipping/banner.jpg"><script>alert(1)</script></div></div>','html.parser')
  with patch.object(c,'soup_get',return_value=doc),patch.object(c,'image_info',return_value={'width':900,'height':3000}):body=c.detail(C(),'link',{})
  self.assertIn('원본 상품 설명',body);self.assertIn('<table',body);self.assertEqual(body.count('<img'),1);self.assertNotIn('<script',body);self.assertNotIn('shipping',body)
 def test_image_lists_do_not_export_bullet_markers_or_empty_rows(self):
  doc=c.BeautifulSoup('<div class="m_prodetail-desc"><div class="mm_pinchzoom-wrapper"><ul><li><img src="https://img.test/product.jpg"></li><li></li><li><img src="https://img.test/shipping.jpg"></li></ul><ul><li>원본 설명</li></ul><ol><li>첫 번째 순서</li></ol></div></div>','html.parser')
  with patch.object(c,'soup_get',return_value=doc),patch.object(c,'image_info',return_value={'width':900,'height':3000}):body=c.detail(C(),'link',{})
  result=c.BeautifulSoup(body,'html.parser');self.assertFalse(result.select('ul'));self.assertEqual(len(result.select('li')),1);self.assertEqual(len(result.select('img')),1);self.assertIn('원본 설명',body);self.assertTrue(result.select('ol li'))
 def test_optional_fields_do_not_download_images_or_body(self):
  ctx=C();doc=c.BeautifulSoup('<div class="m__product-info"><p class="text_product">상품</p></div><script type="application/ld+json">{"@type":"Product","sku":"seller_MODEL","mpn":432217746}</script>','html.parser')
  with patch.object(c,'soup_get',return_value=doc),patch.object(c,'read_options',return_value=([dict(color_name='BLACK',color_code='')],['100'],[])),patch.object(c,'gallery') as images,patch.object(c,'detail') as detail:c.crawl(ctx)
  self.assertEqual(len(ctx.rows),1);images.assert_not_called();detail.assert_not_called()
 def test_multicolor_keeps_every_photo_for_manual_mapping(self):
  ctx=C(['main_image']);doc=c.BeautifulSoup('<div class="m__product-info"><p class="text_product">다른 브랜드 상품</p></div><script type="application/ld+json">{"@type":"Product","sku":"seller_MODEL","mpn":432217746}</script>','html.parser')
  palette=[dict(color_name='BLACK',color_code=''),dict(color_name='WHITE',color_code='')]
  with patch.object(c,'soup_get',return_value=doc),patch.object(c,'read_options',return_value=(palette,[],[])),patch.object(c,'gallery',return_value=['https://img.test/a.jpg','https://img.test/b.jpg']),patch.object(c,'detail_candidates',return_value=[]):c.crawl(ctx)
  self.assertEqual(len(ctx.unmapped),2);self.assertEqual(ctx.unmapped[0][0][1],palette);self.assertIn('a.jpg',ctx.unmapped[0][0][0]['전체 상품사진'])
 def test_multicolor_metadata_only_does_not_require_photo_mapping(self):
  ctx=C();doc=c.BeautifulSoup('<div class="m__product-info"><p class="text_product">상품</p></div><script type="application/ld+json">{"@type":"Product","sku":"seller_MODEL","mpn":432217746}</script>','html.parser')
  palette=[dict(color_name='BLACK',color_code=''),dict(color_name='WHITE',color_code='')]
  with patch.object(c,'soup_get',return_value=doc),patch.object(c,'read_options',return_value=(palette,[],[])),patch.object(c,'gallery') as images:c.crawl(ctx)
  self.assertEqual(len(ctx.rows),2);images.assert_not_called()
 def test_body_candidates_keep_individual_cuts_but_not_long_panels_or_charts(self):
  from io import BytesIO
  from PIL import Image
  doc=c.BeautifulSoup('<div class="m_prodetail-desc"><div class="mm_pinchzoom-wrapper">'+''.join('<img src="https://img.test/'+name+'">' for name in ('cut.jpg','portrait.jpg','long.jpg','size.jpg','shipping.jpg'))+'</div></div>','html.parser')
  def info(ctx,url,cache,detail=False):
   w,h=(900,4000) if 'long' in url else (900,1600) if 'portrait' in url else (900,900)
   b=BytesIO();Image.new('RGB',(w,h)).save(b,format='JPEG');return dict(width=w,height=h,data=b.getvalue(),format='JPEG')
  with patch.object(c,'soup_get',return_value=doc),patch.object(c,'image_info',side_effect=info):photos=c.detail_candidates(C(),'link',{})
  self.assertEqual([u.rsplit('/',1)[-1] for u in photos],['cut.jpg','portrait.jpg'])
 def test_cover_stays_first_and_resized_duplicate_is_not_added_again(self):
  cover='https://img.fashionplus.co.kr/product.jpg?RS=800x1000&AR=0';extra='https://img.test/extra.jpg';body='https://img.fashionplus.co.kr/product.jpg';new='https://img.test/detail-cut.jpg'
  self.assertEqual(c.merge_photos([cover,extra],[body,new],{}),[cover,extra,new])
 def test_body_document_requested_once_for_detail_and_mapping(self):
  doc=c.BeautifulSoup('<div class="m_prodetail-desc"><div class="mm_pinchzoom-wrapper"><p>상품 설명</p></div></div>','html.parser');cache={}
  with patch.object(c,'soup_get',return_value=doc) as request:
   c.detail(C(),'link',cache);self.assertEqual(c.detail_candidates(C(),'link',cache),[])
  self.assertEqual(request.call_count,1)
 def test_long_options_are_preserved_without_excel_cell_truncation(self):
  text='옵션😀'*10000;record={};c.preserve_text(record,'원본 옵션',text)
  self.assertEqual(''.join(record.values()),text)
  self.assertTrue(all(len(v.encode('utf-16-le'))//2<=28000 for v in record.values()))
 def test_parent_id_and_sku_are_not_derived_from_name(self):
  doc=c.BeautifulSoup('<meta property="og:url" content="https://www.fashionplus.co.kr/goods/detail/446631636"><div class="m__product-info"><p class="text_product">품번 없는 상품명</p></div><script type="application/ld+json">{"@type":"Product","sku":"775951_IF95NSEJ6230","mpn":446631636}</script>','html.parser')
  record=c.product_info(doc,'446631636');self.assertEqual(record['product_code'],'775951_IF95NSEJ6230');self.assertEqual(record['상위품목ID'],'446631636')
  doc.select_one('script').decompose();doc.append(c.BeautifulSoup('<table><tr><th>상품번호</th><td>775951_IF95NSEJ6230</td></tr></table>','html.parser'))
  self.assertEqual(c.product_info(doc,'446631636')['product_code'],'775951_IF95NSEJ6230')
  doc.select_one('table').decompose()
  with self.assertRaisesRegex(c.CollectionError,'SKU'):c.product_info(doc,'446631636')
 def test_export_keeps_parent_before_sku_and_mapping_preserves_values(self):
  import color_mapping
  from types import SimpleNamespace
  from unittest.mock import patch
  brand=json.loads((ROOT/'brands/fashionplus_item.json').read_text('utf-8'))
  job=SimpleNamespace(brand=brand,items=[dict(raw={'상위품목ID':'446631636','품번':'775951_IF95NSEJ6230'})],selected=['main_image'])
  self.assertEqual(color_mapping.result_headers(job)[:2],['상위품목ID','품번'])
  with patch.object(color_mapping,'snapshot',return_value={'finalized':True}),patch.object(color_mapping,'final_items',return_value=job.items):sheet=color_mapping.export_sheet(job)
  self.assertEqual(sheet[1][:2],['446631636','775951_IF95NSEJ6230'])
 def test_detail_only_gallery_and_all_body_cuts_reach_mapping(self):
  ctx=C(['main_image']);doc=c.BeautifulSoup('<div class="m__product-info"><p class="text_product">상품</p></div><table><tr><th>상품번호</th><td>seller_MODEL</td></tr></table>','html.parser')
  colors=[dict(color_name='BLACK',color_code=''),dict(color_name='WHITE',color_code='')]
  photos=['https://img.test/body'+str(i)+'.jpg' for i in range(8)]
  with patch.object(c,'soup_get',return_value=doc),patch.object(c,'read_options',return_value=(colors,[],[])),patch.object(c,'gallery',return_value=[]),patch.object(c,'detail_candidates',return_value=photos):c.crawl(ctx)
  self.assertEqual([a[0][2] for a in ctx.unmapped],photos);self.assertTrue(all(a[0][0]['product_code']=='seller_MODEL' for a in ctx.unmapped))
 def test_single_color_exports_all_detail_photos_not_only_five(self):
  ctx=C(['main_image','additional_images']);doc=c.BeautifulSoup('<div class="m__product-info"><p class="text_product">상품</p></div><table><tr><th>상품번호</th><td>seller_MODEL</td></tr></table>','html.parser')
  photos=['https://img.test/body'+str(i)+'.jpg' for i in range(10)]
  with patch.object(c,'soup_get',return_value=doc),patch.object(c,'read_options',return_value=([dict(color_name='BLACK',color_code='')],[],[])),patch.object(c,'gallery',return_value=photos[:2]),patch.object(c,'detail_candidates',return_value=photos[2:]):c.crawl(ctx)
  self.assertEqual(ctx.rows[0]['main_image'],photos[0]);self.assertEqual(ctx.rows[0]['additional_images'].split(','),photos[1:])
 def test_mapping_final_excel_keeps_parent_sku_and_all_selected_cuts(self):
  import tempfile,color_mapping as m
  from test_hybrid_mapping import HybridMappingTests,item
  from openpyxl import Workbook,load_workbook
  with tempfile.TemporaryDirectory() as folder:
   code='775951_IF95NSEJ6230';items=[item(i,code,'60','https://img/photo'+str(i)+'.jpg',True) for i in range(10)]
   for row in items:row['raw']['상위품목ID']='446631636'
   job=HybridMappingTests().job(folder,items);job.brand.update(json.loads((ROOT/'brands/fashionplus_item.json').read_text('utf-8')))
   view=m.snapshot(job);group=view['groups'][0]
   for color in group['colors']:
    view=m.save_color(job,dict(expected_revision=view['revision'],group_id=group['id'],color_id=color['id'],image_ids=[im['id'] for im in group['images']]))
   view=m.finalize(job,dict(expected_revision=view['revision']));sheet=m.export_sheet(job)
   self.assertEqual(sheet[0][:2],['상위품목ID','품번']);self.assertEqual(sheet[1][:2],['446631636',code]);self.assertEqual(len(sheet[1][sheet[0].index('추가이미지')].split(',')),5)  # 사진 제외 기능 도입 후 추가이미지는 항상 5칸(develop b6cb4b7)
   path=Path(folder)/'result.xlsx';book=Workbook()
   for row in sheet:book.active.append(row)
   book.save(path);check=load_workbook(path);self.assertEqual(check.active['A2'].value,'446631636');self.assertEqual(check.active['B2'].value,code);check.close()
 def test_child_page_resolves_parent_sku_and_all_parent_options(self):
  folder=ROOT/'tests/fixtures/fashionplus_item';child=c.BeautifulSoup((folder/'446631639-child.html').read_text(encoding='utf-8'),'html.parser');parent=c.BeautifulSoup((folder/'446631636-parent.html').read_text(encoding='utf-8'),'html.parser')
  payload=(folder/'446631636-options.json').read_bytes();ctx=C(['size','price']);ctx.product_code='446631639'
  with patch.object(c,'soup_get',side_effect=[child,parent]),patch.object(c,'fetch',return_value=payload):c.crawl(ctx)
  self.assertEqual(len(ctx.rows),1);r=ctx.rows[0]
  self.assertEqual((r['product_code'],r['상위품목ID'],r['하위품목ID'],r['입력품목ID']),('775951_IF95NSEJ6230','446631636','446631639','446631639'))
  self.assertEqual((r['color_name'],r['size'],r['price']),('베이지','55,66',289000));self.assertIn('66',r['size'])
 def test_child_absent_from_current_options_still_collects_verified_parent(self):
  folder=ROOT/'tests/fixtures/fashionplus_item';child=c.BeautifulSoup((folder/'446631639-child.html').read_text(encoding='utf-8'),'html.parser');parent=c.BeautifulSoup((folder/'446631636-parent.html').read_text(encoding='utf-8'),'html.parser');ctx=C(['size']);ctx.product_code='446631639'
  with patch.object(c,'soup_get',side_effect=[child,parent]),patch.object(c,'read_options',return_value=([dict(color_name='베이지',color_code='')],['66'],[dict(label='베이지 66',price=242760,option_id=446631640)])):
   c.crawl(ctx)
  self.assertEqual(len(ctx.rows),1);self.assertEqual(ctx.rows[0]['size'],'66');self.assertEqual(ctx.rows[0]['상위품목ID'],'446631636')
 def test_child_parent_sku_mismatch_is_rejected(self):
  folder=ROOT/'tests/fixtures/fashionplus_item';child=c.BeautifulSoup((folder/'446631639-child.html').read_text(encoding='utf-8'),'html.parser');parent=c.BeautifulSoup((folder/'446631636-parent.html').read_text(encoding='utf-8').replace('775951_IF95NSEJ6230','DIFFERENT_SKU'),'html.parser')
  with patch.object(c,'soup_get',side_effect=[child,parent]):
   with self.assertRaisesRegex(c.CollectionError,'SKU 불일치'):c.resolve_product(C([]),'446631639')
 def _skuless_child(self,name='IF95NSEJ6230   구스후드스트링점퍼'):
  # 실제 하위 페이지(2026-12-04 440726476 등): SOLD OUT·가격 0·SKU 표/JSON-LD 없음, 상위 옵션 주소만 선언
  return c.BeautifulSoup('<meta property="og:url" content="https://www.fashionplus.co.kr/goods/detail/446631639">'
   '<div class="m__product-info"><p class="text_product">'+name+'</p><p class="text_sale"><strong>SOLD OUT</strong></p></div>'
   '<div class="m__product-option __option-empty" data-product="{ \'_src\': \'/goods/detail/446631636/fetch-option-data\', \'onChange\': \'optionChange\' }"></div>','html.parser')
 def test_skuless_child_resolves_parent_by_declared_link_and_name(self):
  parent=c.BeautifulSoup((ROOT/'tests/fixtures/fashionplus_item/446631636-parent.html').read_text(encoding='utf-8'),'html.parser');ctx=C([])
  with patch.object(c,'soup_get',side_effect=[self._skuless_child(),parent]):doc,link,record,child=c.resolve_product(ctx,'446631639')
  self.assertEqual((link,record['product_code'],record['하위품목ID'],child),('https://www.fashionplus.co.kr/goods/detail/446631636','775951_IF95NSEJ6230','446631639','446631639'))
 def test_skuless_child_with_different_name_is_rejected(self):
  parent=c.BeautifulSoup((ROOT/'tests/fixtures/fashionplus_item/446631636-parent.html').read_text(encoding='utf-8'),'html.parser')
  with patch.object(c,'soup_get',side_effect=[self._skuless_child('전혀 다른 상품 ABC1234'),parent]):
   with self.assertRaisesRegex(c.CollectionError,'상품명이 다릅니다'):c.resolve_product(C([]),'446631639')
 def test_fully_sold_out_parent_reports_reason(self):
  doc=c.BeautifulSoup('<meta property="og:url" content="https://www.fashionplus.co.kr/goods/detail/440726475"><div class="m__product-info"><p class="text_product">ADB5NSK06690 스트라이프레터링니트</p> SOLD OUT</div>','html.parser')
  with self.assertRaisesRegex(c.CollectionError,'전체 품절'):c.product_info(doc,'440726475')
 def _sold_out_parent(self):
  # 실제 440726475(2026-12-04): SOLD OUT·가격 0·옵션 없음·상품번호 표 없음, 대표 썸네일은 plg{상품번호}.jpg
  thumbs=''.join('<button class="btn_thumbnail"><i data-preload="{ \'_src\': \'https://img.fashionplus.co.kr/mall/assets/product_img/775951/%s775951_ADB5NSK06690.jpg?RS=800x1072&AR=0\' }"></i></button>'%k for k in ('plg','plgk','plgr'))
  return c.BeautifulSoup('<meta property="og:url" content="https://www.fashionplus.co.kr/goods/detail/440726475">'
   '<div class="m_prodetail-head"><div class="mm_breadcrumb"><a href="/goods/brand-shop/2438">제시뉴욕</a></div></div>'
   '<div class="m_prodetail-head-thumbnail">'+thumbs+'</div>'
   '<div class="m__product-info"><p class="text_product">ADB5NSK06690 스트라이프레터링니트</p><p class="text_sale"><strong>SOLD OUT</strong></p></div>'
   '<div class="m__product-option __option-empty" data-product="{ \'_src\': \'/goods/detail/440726475/fetch-option-data\' }"></div>','html.parser')
 def test_sold_out_parent_sku_from_official_thumbnail_and_images_collected(self):
  child=self._skuless_child('ADB5NSK06690 스트라이프레터링니트')
  child.select_one('meta')['content']='https://www.fashionplus.co.kr/goods/detail/440726476'
  child.select_one('[data-product]')['data-product']="{ '_src': '/goods/detail/440726475/fetch-option-data' }"
  ctx=C(['main_image','additional_images','price','size','detail_page']);ctx.product_code='440726476'
  empty=b'[{"_isBundle": false, "_name": "", "_price": 0, "_stock": 0, "options": []}]'
  with patch.object(c,'soup_get',side_effect=[child,self._sold_out_parent()]),patch.object(c,'fetch',return_value=empty),patch.object(c,'image_info',return_value=dict(width=800,height=1072)),patch.object(c,'detail_document',side_effect=c.CollectionError('상품 상세 본문 영역 확인 실패')):c.crawl(ctx)
  r=ctx.rows[0]
  self.assertEqual((r['product_code'],r['상위품목ID'],r['하위품목ID'],r['판매상태']),('775951_ADB5NSK06690','440726475','440726476','품절'))
  self.assertTrue(r['main_image'].endswith('plg775951_ADB5NSK06690.jpg?RS=800x1072&AR=0'))
  self.assertEqual(len(r['additional_images'].split(',')),5);self.assertEqual(r['detail_page'],'')
 def test_sold_out_without_options_uses_the_single_color_in_the_name(self):
  # 2026-12-23 실페이지 453126964: SOLD OUT, fetch-option-data options=[] → '옵션 미표시'로 나오던 상품
  html_=str(self._sold_out_parent()).replace('ADB5NSK06690 스트라이프레터링니트','카키브라운 비건레더 양가죽배색 무스탕 MWSZ4UA943KH')
  empty=b'[{"_isBundle": false, "_name": "", "_price": 0, "_stock": 0, "options": []}]'
  logs=[]
  class L(C):
   def log(self,*a):logs.append(a[0])
  ctx=L(['main_image','size']);ctx.product_code='440726475'
  with patch.object(c,'soup_get',return_value=c.BeautifulSoup(html_,'html.parser')),patch.object(c,'fetch',return_value=empty),patch.object(c,'image_info',return_value=dict(width=800,height=1072)),patch.object(c,'detail_document',side_effect=c.CollectionError('없음')):c.crawl(ctx)
  self.assertEqual((ctx.rows[0]['color'],ctx.rows[0]['color_name'],ctx.rows[0]['size']),('카키브라운','카키브라운',None))
  self.assertTrue(any('전체 품절' in m and '카키브라운' in m for m in logs),logs)
 def test_color_from_name_never_guesses(self):
  for name,want in (('카키브라운 비건레더 양가죽배색 무스탕 MWSZ4UA943KH','카키브라운'),('캐시미어 블렌드 소프트 반터틀_블랙 WSA4MW13A','블랙'),('울 혼방 수트 세트 다크그레이','다크그레이'),
    ('블랙 화이트 스트라이프 니트',''),('ADB5NSK06690 스트라이프레터링니트',''),('블랙야크 등산 자켓',''),('골드윈 패딩',''),('그린조이 티셔츠','')):self.assertEqual(c.color_from_name(name),want,name)
 def test_notice_table_from_real_page_is_required_in_detail(self):
  # 2026-12-07 사용자 제공 실페이지 441991535: 상품 정보 제공고시 10항목
  doc=c.BeautifulSoup((ROOT/'tests/fixtures/fashionplus_item/441991535.html').read_text(encoding='utf-8'),'html.parser')
  text=c.BeautifulSoup(c.notice_section(doc),'html.parser').get_text(' | ',strip=True)
  for value in ('소재 | 나일론45%,비스코스30%,모20%,케시미어5%','색상 | 베이지,네이비','치수 | FREE','제조자 | 주)제시엔코','제조국 | 중국','제조년월 | 2025년07월','A/S책임자와 전화번호 | 042 543 2733','반품지주소 | 대전 유성구 대정로 5 모다아울렛 대전점 여성관 제시뉴욕'):self.assertIn(value,text)
  with self.assertRaisesRegex(c.CollectionError,'제공고시 표 없음'):c.notice_section(c.BeautifulSoup('<section><h5>상품 일반정보</h5><table><tr><th>상품번호</th><td>1</td></tr></table></section>','html.parser'))
 def test_child_of_multicolor_parent_keeps_photo_mapping_manual(self):
  folder=ROOT/'tests/fixtures/fashionplus_item';child=c.BeautifulSoup((folder/'446631639-child.html').read_text(encoding='utf-8'),'html.parser');parent=c.BeautifulSoup((folder/'446631636-parent.html').read_text(encoding='utf-8'),'html.parser');ctx=C(['main_image']);ctx.product_code='446631639'
  colors=[dict(color_name='베이지',color_code=''),dict(color_name='블랙',color_code='')]
  raw=[dict(label='베이지 55',price=242760,option_id=446631639),dict(label='블랙 66',price=242760,option_id=123)]
  with patch.object(c,'soup_get',side_effect=[child,parent]),patch.object(c,'read_options',return_value=(colors,['55','66'],raw)),patch.object(c,'gallery',return_value=['https://img.test/a.jpg']),patch.object(c,'detail_candidates',return_value=[]):c.crawl(ctx)
  self.assertFalse(ctx.rows);self.assertEqual(len(ctx.unmapped),1);self.assertEqual(ctx.unmapped[0][0][1],colors)
if __name__=='__main__':unittest.main()
