import sys,json,copy,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import polhamkids_official as c
class Context:
 def __init__(self,fields=(),code='pkf4dp2016'):self.product_code=code;self.fields=fields;self.rows=[];self.errors=[]
 def checkpoint(self):pass
 def stage(self,*a):pass
 def log(self,*a):pass
 def enabled(self,k):return k in self.fields
 def emit_result(self,r):self.rows.append(r)
 def fail_item(self,m):self.errors.append(m)
class PolhamKidsTests(unittest.TestCase):
 def setUp(self):self.data=json.loads((ROOT/'tests/fixtures/polhamkids/PKF4DP2016DIN.json').read_text('utf-8'));self.g=self.data['goods']
 def test_registration_and_kids_identity(self):
  from registry import get_brand
  b=get_brand('polhamkids_official');self.assertTrue(b['available']);self.assertEqual(b['mapping_mode'],'manual');self.assertTrue(b['photo_exclusion']);self.assertEqual(c.BRAND_GROUP,'KBR')
 def test_actual_sizes_and_order_and_independent_prices(self):
  self.assertEqual(c.sizes(self.g),'120,130,140,150,160,170');self.assertIn('PKF4DP2016DIN',c.gallery_urls(self.g)[0]);self.assertEqual(self.g['god']['brndGrpId'],'KBR');self.assertNotEqual(c.money(self.g['god']['cvrPrc']),c.money(self.g['dspGodPrc']['salePrc']))
 def test_measurement_diagram_before_real_table(self):
  with patch.object(c,'checked',return_value={'status':'accessible'}):body=c.detail(Context(),self.g,{})
  self.assertLess(body.index('/goods/realsize/pants.jpg'),body.index('실측사이즈'));self.assertIn('<table',body);self.assertNotIn('<script',body)
  self.assertLess(body.index('실측사이즈'),body.index('상품정보고시'));self.assertIn('DIN(다크 인디고)',body)
  self.assertFalse(any(url in body for url in c.review_photo_urls(self.g)))
 def test_ai_detail_preserved_without_replacing_it_with_packshots(self):
  self.g['godAiImgList']=[dict(aiDetailImgUseYn='Y',godImgUrl='detail/PKF4DP2016/page.jpg')]
  self.assertIn('https://img.goodwearmall.com/ai_goods/detail/PKF4DP2016/page.jpg',c.body_images(self.g))
  self.assertFalse(any('_10.jpg' in u for u in c.body_images(self.g)))
 def test_search_separates_adult_brand_and_real_empty(self):
  with patch.object(c,'api',return_value={'godList':[dict(BRND_ID='PBR',GOD_NO='adult'),dict(BRND_ID='KBR',GOD_NO='kids')]}):self.assertEqual(c.search(Context(),'PKF4DP2016'),['kids'])
  with patch.object(c,'api',return_value={'searchDTO':{'searchWord':'ABSENT'}}):self.assertEqual(c.search(Context(),'ABSENT'),[])
  with patch.object(c,'api',return_value={}):
   with self.assertRaisesRegex(ValueError,'응답 형식'):c.search(Context(),'ABSENT')
 def test_base_and_color_inputs_and_brand_guard(self):
  self.g['colorList']=[];sku=self.g['god']['godNo'];source='<meta property="og:url" content="'+c.SITE+'/product/'+sku+'/detail">'
  for code in ('pkf4dp2016','PKF4DP2016DIN','PKF4DP2016_DIN','PKF4DP2016-DIN'):
   ctx=Context(code=code)
   with patch.object(c,'search',return_value=[sku]),patch.object(c,'api',return_value=self.data),patch.object(c,'fetch',return_value=(source,c.SITE+'/product/'+sku+'/detail')):c.crawl(ctx)
   self.assertEqual(ctx.rows[0]['color_code'],'DIN');self.assertEqual(ctx.rows[0]['color_name'],'다크 인디고')
  self.g['god']['brndGrpId']='PBR';ctx=Context()
  with patch.object(c,'search',return_value=[sku]),patch.object(c,'api',return_value=self.data),self.assertRaisesRegex(ValueError,'폴햄키즈'):c.crawl(ctx)
 def test_optional_missing_measurement_is_allowed(self):
  self.g.update(gdSizeLktb='',godDetailList=[],acmsrImgUrl='')
  with patch.object(c,'checked',return_value={'status':'accessible'}):body=c.detail(Context(),self.g,{})
  self.assertEqual(body,'')
 def test_review_contains_inactive_gallery_and_all_body_model_and_ai_photos(self):
  self.g['godImgList'] += [dict(imgTurn=101,imgUseYn='N',imgUrl='/goods/model1.jpg'),dict(imgTurn=102,imgUseYn='N',imgUrl='/goods/model2.jpg')]
  self.g['god']['godDetailCont']='<img src="/goods/body.jpg"><img src="/goods/realsize/pants.jpg"><img src="/banner/coupon.jpg">'
  self.g['godAiImgList']=[dict(aiDetailImgUseYn='Y',godImgUrl='detail/photo.jpg')]
  photos=c.review_photo_urls(self.g)
  for ending in ('PKF4DP2016DIN_1.jpg','model1.jpg','model2.jpg','body.jpg','ai_goods/detail/photo.jpg'):self.assertTrue(any(url.endswith(ending) for url in photos),ending)
  self.assertFalse(any('/realsize/' in url or '/banner/' in url for url in photos));self.assertEqual(len(photos),len(set(photos)))
 def test_notice_is_only_official_table_and_scripts_and_image_events_are_removed(self):
  self.g['godDetailList']=[dict(godDetailTpCd='AFF_NTFC_DETAIL_HTML',godDetailCont='<table onclick="bad()"><tr><th>소재</th><td>면<script>bad()</script><img src="x" onerror="bad()"></td></tr></table>')]
  result=c.notice_tables(self.g);self.assertIn('소재',result);self.assertIn('면',result)
  for text in ('script','onclick','onerror','<img','bad()'):self.assertNotIn(text,result)
  self.g['godDetailList']=[];self.assertEqual(c.notice_tables(self.g),'')
if __name__=='__main__':unittest.main()
