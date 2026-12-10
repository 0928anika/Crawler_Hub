import sys,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch,Mock
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import roem_official as c
from crawler_sdk import CrawlContext
class Tests(unittest.TestCase):
 def setUp(self):self.source=(ROOT/'tests/fixtures/roem/RMJHG4VA11.html').read_text(encoding='utf-8');self.doc=c.soup(self.source)
 def test_current_empty_search_is_not_access_error(self):
  source='<div class="prdCount">검색결과 <span class="total_count">0</span></div><div class="xans-search-form"><div class="noData">검색결과가 없습니다.</div></div>'
  with patch.object(c,'fetch',return_value=source):self.assertEqual(c.search(type('C',(),{})(),'RMKAG4VRTA'),[])
 def test_missing_search_structure_still_reports_access_error(self):
  with patch.object(c,'fetch',return_value='<html>접근 제한</html>'):
   with self.assertRaisesRegex(c.CrawlError,'검색 0건 아님'):c.search(type('C',(),{})(),'RMKAG4VRTA')
 def test_registration_separate_from_eland_and_name_keeps_collection(self):
  from registry import get_brand
  self.assertTrue(get_brand('roem_official')['available']);self.assertTrue(get_brand('roem_eland_studio')['available'])
  self.assertEqual(c.identity(self.doc,'RMJHG4VA11')[0],'[올데이코트] 카라 미디코트');self.assertIsNone(c.identity(self.doc,'RMJHG4VA110'))
 def test_english_color_size_labels_codes_and_general_price(self):
  colors=c.palette(self.source);self.assertEqual([r['color_code'] for r in colors],['19','31','60','64'])
  self.assertEqual(colors[0]['color_name'],'Black');self.assertEqual(colors[0]['sizes'],['S(085)','M(088)','L(091)'])
  self.assertTrue(all(set(r['prices'])=={159200} for r in colors));self.assertEqual(c.amount(c.field(self.doc,'소비자가')),199000)
  self.assertNotEqual(colors[0]['prices'][0],c.amount(c.field(self.doc,'최적할인가')))
 def test_original_body_images_preserved_without_common_notice_svg(self):
  urls=c.detail_urls(self.doc,c.SITE,'RMJHG4VA11');self.assertEqual(len(urls),4)
  self.assertTrue(any('RMJHG4VA11_800.jpg' in u for u in urls));self.assertFalse(any('notice.svg' in u for u in urls))
  self.assertTrue(all(u.startswith('https://') for u in urls));self.assertTrue(c.gallery_urls(self.doc,c.SITE))
 def test_actual_elandrs_uuid_body_images_are_not_dropped(self):
  doc=c.soup((ROOT/'tests/fixtures/roem/RMBLG12R02.html').read_text('utf-8'))
  urls=c.detail_urls(doc,c.SITE,'RMBLG12R02')
  self.assertEqual(len(urls),3)
  self.assertTrue(all('item.elandrs.com/r/image/item/' in u for u in urls))
  self.assertTrue(any('54671ba5-b265-4f3d-b6b4-ac50c4b4dff4.jpg' in u for u in urls))
  self.assertTrue(any('267c58df-c50b-4531-808d-db75fac09abe.jpg' in u for u in urls))
  self.assertTrue(c.identity(doc,'RMBLG12R02'))
 def test_other_actual_official_body_formats_keep_all_three_images(self):
  for code in ('RMBLG4TR12','RMYWG38R13'):
   doc=c.soup((ROOT/('tests/fixtures/roem/'+code+'-detail.html')).read_text('utf-8'))
   urls=c.detail_urls(doc,c.SITE,code)
   self.assertEqual(len(urls),3)
   self.assertTrue(any('%EC%83%81%EC%84%B8_800' in u for u in urls))
   self.assertTrue(any('-MODEL' in u for u in urls));self.assertTrue(any('-BASE' in u for u in urls))
 def test_detail_accepts_declared_cdn_extensionless_urls_and_lazy_sources(self):
  doc=c.soup('<img src="https://outside.example/header.jpg"><div id="prdDetail"><div class="cont"></div><p><img data-original="https://cdn.example/product/banner-detail?id=5"></p><img ec-data-src="data:image/gif;base64,AAA" data-lazy-src="//item.elandrs.com/photo.gif"><img src="https://item.elandrs.com/photo.gif"><div class="qna_box"><img src="https://cdn.example/support.jpg"></div></div>')
  self.assertEqual(c.detail_urls(doc,c.SITE,'MODEL'),['https://cdn.example/product/banner-detail?id=5','https://item.elandrs.com/photo.gif'])
 def test_detail_excludes_non_http_and_local_images(self):
  doc=c.soup('<div id="prdDetail"><img src="javascript:alert(1)"><img src="http://127.0.0.1/a.jpg"><img src="https://localhost/a.jpg"><img src="https://name:pass@cdn.example/a.jpg"><img src="/morenvyimg/notice.svg"></div>')
  self.assertEqual(c.detail_urls(doc,c.SITE,'MODEL'),[])
 def test_detail_does_not_apply_gallery_minimum_size_or_aspect(self):
  ctx=Mock();result=dict(status='accessible',format='JPEG',width=800,height=97,data=b'image')
  with patch.object(c,'check_public_image',return_value=result):
   self.assertEqual(c.checked(ctx,'https://item.elandrs.com/a.jpg',{},True),result)
   with self.assertRaisesRegex(c.CrawlError,'갤러리'):c.checked(ctx,'https://item.elandrs.com/a.jpg',{})
  result.update(format='GIF',height=10032)
  with patch.object(c,'check_public_image',return_value=result):self.assertEqual(c.checked(ctx,'https://item.elandrs.com/a',{},True),result)
 def test_empty_detail_returns_empty_string_for_next_product_retry(self):
  self.assertEqual(c.detail(Mock(),c.soup('<div id="prdDetail"><div class="cont"></div></div>'),c.SITE,'MODEL',{}),'')
 def test_failed_image_does_not_remove_the_rest_of_the_official_body(self):
  doc=c.soup('<div id="prdDetail"><img src="https://item.elandrs.com/a.jpg"><img src="https://item.elandrs.com/b.jpg"></div>')
  with patch.object(c,'checked',side_effect=[c.CrawlError('HTTP 404'),{}]):markup=c.detail(Mock(),doc,c.SITE,'MODEL',{})
  self.assertNotIn('/a.jpg',markup);self.assertIn('/b.jpg',markup)
  with patch.object(c,'checked',side_effect=c.CrawlError('HTTP 404')):self.assertEqual(c.detail(Mock(),doc,c.SITE,'MODEL',{}),'')
 def test_crawl_retries_empty_first_detail_and_does_not_merge_sources(self):
  ctx=Mock();ctx.product_code='RMJHG4VA11';ctx.enabled.side_effect=lambda key:key=='detail_page'
  with patch.object(c,'search',return_value=[c.SITE+'/product/detail.html?product_no=1',c.SITE+'/product/detail.html?product_no=2',c.SITE+'/product/detail.html?product_no=3']),patch.object(c,'fetch',return_value=self.source),patch.object(c,'detail',side_effect=['','<p><img src="https://item.elandrs.com/body.jpg"></p>']) as detail:
   c.crawl(ctx)
  self.assertEqual(detail.call_count,2)
  self.assertTrue(all(call.args[0]['detail_page']=='<p><img src="https://item.elandrs.com/body.jpg"></p>' for call in ctx.emit_result.call_args_list))
 def test_all_empty_details_are_reported_as_missing_instead_of_success(self):
  ctx=Mock();ctx.product_code='RMJHG4VA11';ctx.enabled.side_effect=lambda key:key=='detail_page'
  with patch.object(c,'search',return_value=[c.SITE+'/product/detail.html?product_no=1']),patch.object(c,'fetch',return_value=self.source),patch.object(c,'detail',return_value=''):
   with self.assertRaisesRegex(c.CrawlError,'상세페이지 미수집'):c.crawl(ctx)
  ctx.emit_result.assert_not_called();ctx.emit_unmapped.assert_not_called();ctx.fail_item.assert_called_once()
 def test_unselected_detail_does_not_trigger_body_collection(self):
  ctx=Mock();ctx.product_code='RMJHG4VA11';ctx.enabled.return_value=False
  with patch.object(c,'search',return_value=[c.SITE+'/product/detail.html?product_no=1']),patch.object(c,'fetch',return_value=self.source),patch.object(c,'detail') as detail:c.crawl(ctx)
  detail.assert_not_called()
 def test_published_script_hash_matches_definition(self):
  import hashlib
  meta=json.loads((ROOT/'brands/roem_official.json').read_text('utf-8'))
  self.assertEqual(meta['code_hash'],hashlib.sha256((ROOT/'brands/roem_official.py').read_bytes()).hexdigest())
 def test_crawl_merges_photos_and_uses_one_detail_source(self):
  meta=json.loads((ROOT/'brands/roem_official.json').read_text(encoding='utf-8'));events=[]
  with tempfile.TemporaryDirectory() as folder:
   ctx=CrawlContext('unused',Path(folder)/'out.xlsx',0,['size','price','main_image','detail_page'],meta['output_headers'],lambda:None,lambda k,**d:events.append((k,d)),input_item={'품번':'RMJHG4VA11'},mapping_mode='manual',image_mode='url')
   with patch.object(c,'search',return_value=[c.SITE+'/product/detail.html?product_no=1',c.SITE+'/product/detail.html?product_no=2']),patch.object(c,'fetch',side_effect=[self.source,self.source.replace('Black','Back')]),patch.object(c,'gallery',side_effect=[['https://roem.com/a.jpg'],['https://roem.com/b.jpg']]),patch.object(c,'checked',side_effect=lambda ctx,url,cache:{'data':url.encode()}),patch.object(c,'detail',return_value='<p>공식 본문</p>') as detail:
    c.crawl(ctx);ctx.finish()
   detail.assert_called_once()
  rows=[d for k,d in events if k=='row' and not d.get('header')];self.assertEqual(len(rows),2)
  for row in rows:
   self.assertEqual(len(row['unmapped']['colors']),4);self.assertEqual(row['unmapped']['shared_detail_html'],'<p>공식 본문</p>')
   self.assertEqual(next(v for v in row['unmapped']['colors'] if v['color_code']=='19')['color_name'],'Black')
if __name__=='__main__':unittest.main()
