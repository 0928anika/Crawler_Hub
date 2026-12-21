import sys, tempfile, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app'),str(ROOT/'tests')]
from test_phantom import Tests as OfficialTests, fixture
from test_oberon_brands import load,run,ALL
from test_hybrid_mapping import HybridMappingTests
from schema import preview
import color_mapping as mapping

class Tests(unittest.TestCase):
 def test_preselected_gallery_can_remove_model_from_both_exports(self):
  module=load('phantom_official_no_model')
  routes=OfficialTests().routes()
  goods=fixture('product')
  goods['imageList']=['https://cdn.bucketstore.com/product.jpg','https://cdn.bucketstore.com/model.jpg','https://cdn.bucketstore.com/back.jpg']
  import json
  routes['https://bucketstore.com/goods/detail/211F3CB201_TQ']='1:'+json.dumps({'goodsDetail':goods,'actualMeasurementSizeList':fixture('measure')})
  rows,fail,error,net=run(module,'phantom_official_no_model','211F3CB201',ALL,routes)
  self.assertIsNone(error,fail);self.assertEqual(len(rows),3)
  self.assertTrue(all(r['_unmapped']['preassigned_color_id'] for r in rows))
  self.assertFalse(any('model.jpg' in r['상세페이지 HTML'] for r in rows))
  self.assertTrue(all('제품소재' in r['상세페이지 HTML'] and '가로' in r['상세페이지 HTML'] for r in rows))
  with tempfile.TemporaryDirectory() as folder:
   items=[]
   for index,row in enumerate(rows):
    raw={k:v for k,v in row.items() if k!='_unmapped'}
    item=preview(list(raw),list(raw.values()),ALL)
    item.update(id=str(index),task_id='0',raw=raw,unmapped=row['_unmapped']);items.append(item)
   job=HybridMappingTests().job(folder,items)
   job.brand.update(json.loads((ROOT/'brands/phantom_official_no_model.json').read_text('utf-8')))
   job.selected=list(ALL)
   view=mapping.snapshot(job);g=view['groups'][0];c=g['colors'][0]
   self.assertFalse(g['complete']);self.assertEqual(sum(bool(i['assigned_colors']) for i in g['images']),3)
   view=mapping.save_color(job,dict(group_id=g['id'],color_id=c['id'],image_ids=[i['id'] for i in g['images'] if 'model.jpg' not in i['url']],expected_revision=view['revision']))
   view=mapping.finalize(job,dict(expected_revision=view['revision']))
   result=mapping.final_items(job,view)[0]['raw']
   self.assertNotIn('model.jpg',result['대표이미지']+result['추가이미지']+result['상세페이지 HTML'])
   self.assertIn('back.jpg',result['상세페이지 HTML']);self.assertIn('제품소재',result['상세페이지 HTML'])
   self.assertEqual(result['상세페이지 HTML'].count('제품소재'),1)
 def test_color_tails_stay_separate_and_shared_photo_keeps_both_assignments(self):
  from test_hybrid_mapping import item,PALETTE
  import json
  with tempfile.TemporaryDirectory() as folder:
   items=[item(0,'STYLE','60','https://img/shared.jpg',True),item(1,'STYLE','AC','https://img/shared.jpg',True)]
   for row,color in zip(items,PALETTE):
    row['raw']['상세페이지 HTML']='<table><tr><td>'+color['color_code']+' notice</td></tr></table>'
    row['unmapped'].update(colors=[color],preassigned_color_id=color['id'],review_required=True,detail_mode='site_shared')
   job=HybridMappingTests().job(folder,items)
   job.brand.update(json.loads((ROOT/'brands/phantom_official_no_model.json').read_text('utf-8')))
   job.selected.append('detail_page')
   view=mapping.snapshot(job);g=view['groups'][0]
   self.assertEqual(len(g['images']),1);self.assertEqual(len(g['images'][0]['assigned_colors']),2)
   for color in g['colors']:
    view=mapping.save_color(job,dict(group_id=g['id'],color_id=color['id'],image_ids=[g['images'][0]['id']],expected_revision=view['revision']))
   view=mapping.finalize(job,dict(expected_revision=view['revision']))
   for row in mapping.final_items(job,view):
    markup=row['raw']['상세페이지 HTML'];code=row['raw']['색상코드']
    self.assertIn(code+' notice',markup)
    self.assertNotIn(('AC' if code=='60' else '60')+' notice',markup)
   original=mapping.detail_preview(job,g['id'])['html']
   self.assertNotIn('shared.jpg',original)
   self.assertIn('60 notice',original)
   self.assertIn('AC notice',original)
 def test_photo_save_reuses_collected_tables_without_product_or_image_requests(self):
  import json
  from unittest.mock import patch
  from bs4 import BeautifulSoup
  import photo_exclusion as photos
  import detail_information as info
  diagram='https://cdn.bucketstore.com/size/bag.png'
  for brand in ('phantom_official_no_model','phantom_official'):
   with self.subTest(brand=brand),tempfile.TemporaryDirectory() as folder:
    routes=OfficialTests().routes()
    goods=fixture('product')
    goods['imageList']=['https://cdn.bucketstore.com/'+name+'.jpg' for name in ('product','model','back')]
    routes['https://bucketstore.com/goods/detail/211F3CB201_TQ']='1:'+json.dumps({
     'goodsDetail':goods,'actualMeasurementSizeList':fixture('measure'),
     'figure':dict(src=diagram,alt='사이즈 측정 안내')},ensure_ascii=False,separators=(',',':'))
    rows,fail,error,_=run(load(brand),brand,'211F3CB201',ALL,routes)
    self.assertIsNone(error,fail)
    items=[]
    for index,row in enumerate(rows):
     raw={k:v for k,v in row.items() if k!='_unmapped'}
     item=preview(list(raw),list(raw.values()),ALL)
     item.update(id=str(index),task_id='0',raw=raw,unmapped=row.get('_unmapped'))
     items.append(item)
    job=HybridMappingTests().job(folder,items)
    job.brand.update(json.loads((ROOT/'brands'/(brand+'.json')).read_text('utf-8')))
    job.selected=list(ALL)
    with patch('automatic_photo_review.prepare_detail_photos'):
     gallery=photos.gallery(job)
    removed=[p['id'] for p in gallery['photos'] if 'model.jpg' in p['url']]
    self.assertEqual(len(removed),1)
    with patch.object(info,'source_text_sections',return_value={}) as source,patch.object(info,'image_information',return_value=[]) as image:
     saved=photos.save(job,dict(expected_revision=gallery['revision'],excluded_ids=removed))
     self.assertEqual(saved['rows'],1)
     self.assertTrue(mapping.snapshot(job)['finalized'])
     raw=mapping.visible_items(job)[0]['raw']
     self.assertEqual((source.call_count,image.call_count),(0,0))
    markup=raw['상세페이지 HTML']
    doc=BeautifulSoup(markup,'html.parser')
    self.assertNotIn('model.jpg',raw['대표이미지']+raw['추가이미지']+markup)
    self.assertEqual([n['src'] for n in doc.select('img')],[goods['imageList'][0],goods['imageList'][2],diagram])
    self.assertEqual(len(doc.select('table')),2)
    tables={n.get_text():n.find_next('table').get_text() for n in doc.select('h3')}
    self.assertIn('제품소재',tables['상품정보고시'])
    self.assertIn('127',tables['사이즈 정보'])
    self.assertIn('단위: cm',markup)

 def test_missing_phantom_tables_do_not_trigger_network_or_restore_photos(self):
  from unittest.mock import patch
  from types import SimpleNamespace
  import detail_information as info
  job=SimpleNamespace(brand={'id':'phantom_official_no_model'})
  diagram='https://cdn.bucketstore.com/size/guide.jpg'
  raw='<img src="https://cdn.bucketstore.com/model.jpg"><h3>사이즈 정보</h3><p><img src="'+diagram+'"></p>'
  with patch.object(info,'source_text_sections',return_value={}) as source,patch.object(info,'image_information',return_value=[]) as image:
   for markup in ('',raw):
    self.assertEqual(info.sections(job,[dict(unmapped=dict(shared_detail_html=markup))],blocked=[diagram]),'')
   self.assertEqual((source.call_count,image.call_count),(0,0))

 def test_transient_cdn_reset_recovers_with_public_get(self):
  from unittest.mock import patch
  from test_oberon_brands import image
  module=load('phantom_official_no_model');url='https://cdn.bucketstore.com/test.jpg'
  class C:
   def checkpoint(self):pass
   def log(self,*args):pass
  unknown=dict(status='unknown',reasons=['WinError 10054'],data=None)
  with patch.object(module,'check_public_image',return_value=unknown),patch.object(module,'fetch',return_value=(image(url)[0],url,'image/png')) as fetch:
   result=module.inspect(C(),url,{})
  self.assertEqual(result['status'],'accessible');self.assertEqual(result['width'],800)
  self.assertNotIn('Referer',fetch.call_args.kwargs['headers'])
 def test_hard_404_is_not_retried_as_transient(self):
  from unittest.mock import patch
  module=load('phantom_official_no_model')
  class C:
   def checkpoint(self):pass
   def log(self,*args):pass
  with patch.object(module,'check_public_image',return_value=dict(status='inaccessible',reasons=['HTTP 404'],data=None)),patch.object(module,'fetch') as fetch:
   module.inspect(C(),'https://cdn.bucketstore.com/404.jpg',{})
  fetch.assert_not_called()
 def test_network_failure_is_not_reported_as_dimensions_failure(self):
  from unittest.mock import patch
  module=load('phantom_official_no_model')
  def unavailable(ctx,url,cache,max_bytes=None):
   result=dict(status='unknown',reasons=['WinError 10054'],data=None)
   cache[(url,max_bytes or module.POLICY['max_bytes'])]=result
   return result
  with patch.object(module,'inspect',side_effect=unavailable):
   rows,fail,error,_=run(module,'phantom_official_no_model','211F3CB201',ALL,OfficialTests().routes())
  self.assertFalse(rows);self.assertIn('일시 연결 오류, 규격 탈락 아님',str(error))
 def test_no_gallery_fails_instead_of_unreviewable_detail(self):
  goods=fixture('product');goods['imageList']=[]
  rows,fail,error,_=run(load('phantom_official_no_model'),'phantom_official_no_model','211F3CB201',ALL,OfficialTests().routes(goods=goods))
  self.assertIsNotNone(error);self.assertFalse(rows)

if __name__=='__main__':unittest.main()
