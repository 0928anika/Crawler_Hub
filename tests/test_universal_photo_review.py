import json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from copy import deepcopy
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'app'),str(ROOT/'tests')]
import color_mapping as mapping
import photo_exclusion as photos
import automatic_photo_review as adapter
import detail_information as info
from test_hybrid_mapping import HybridMappingTests,item,HEADERS
class UniversalPhotoReviewTests(unittest.TestCase):
 def make_job(self,folder,brand='brand_without_photo_flag'):
  source=item(0,'STYLE','60','https://img/cover.jpg')
  source['raw'].update({'대표이미지':'https://img/cover.jpg','추가이미지':'https://img/model.jpg,https://img/back.jpg','판매가':12345,'상세페이지 HTML':'<img src="https://img/model.jpg"><img src="https://img/unselected-body.jpg"><h3>상품정보고시</h3><table><tr><th>소재</th><td>면 100%</td></tr></table>'})
  job=HybridMappingTests().job(folder,[source]);job.brand.update(id=brand,mapping_mode='automatic',output_headers=HEADERS+['판매가','상세페이지 HTML']);job.selected+=['price','detail_page'];return job
 def test_any_automatic_crawler_can_exclude_and_rebuild_without_raw_mutation(self):
  with tempfile.TemporaryDirectory(dir=ROOT/'tests') as folder,patch.object(adapter,'prepare_detail_photos'),patch.object(info,'image_information',return_value=[]):
   job=self.make_job(folder);before=deepcopy(job.items);v=photos.gallery(job);self.assertTrue(photos.enabled(job));self.assertEqual(len(v['photos']),3)
   rejected=[p['id'] for p in v['photos'] if 'model.jpg' in p['url']]
   saved=photos.save(job,dict(expected_revision=v['revision'],excluded_ids=rejected))
   rows=mapping.visible_items(job);self.assertEqual(len(rows),1);raw=rows[0]['raw'];self.assertEqual(raw['판매가'],12345)
   self.assertNotIn('model.jpg',raw['대표이미지']+raw['추가이미지']+raw['상세페이지 HTML']);self.assertNotIn('unselected-body.jpg',raw['상세페이지 HTML']);self.assertIn('면 100%',raw['상세페이지 HTML']);self.assertEqual(job.items,before)
   photos.save(job,dict(expected_revision=saved['revision'],excluded_ids=[]));self.assertIn('model.jpg',mapping.visible_items(job)[0]['raw']['상세페이지 HTML'])
 def test_zishen_preview_uses_collected_images_before_checking_detail_photos(self):
  import time
  with tempfile.TemporaryDirectory() as folder,patch.object(adapter,'checked_detail_photo',return_value=dict(status='eligible',checked=time.time())) as check,patch.object(info,'image_information',return_value=[]):
   job=self.make_job(folder,'zishen_official')
   before=deepcopy(job.items)
   quick=photos.gallery(job,preview=True)
   self.assertTrue(quick['progressive'] and quick['details_pending'])
   self.assertEqual(len(quick['photos']),3)
   check.assert_not_called()
   full=photos.gallery(job)
   check.assert_called_once_with('https://img/unselected-body.jpg')
   self.assertEqual(full['photos'][:3],quick['photos'])
   self.assertEqual(len(full['photos']),4)
   removed=[quick['photos'][0]['id'],full['photos'][-1]['id']]
   photos.save(job,dict(expected_revision=0,excluded_ids=removed))
   cached=photos.gallery(job,preview=True)
   self.assertFalse(cached['details_pending'])
   self.assertEqual([p['id'] for p in cached['photos'] if p['excluded']],removed)
   self.assertEqual(check.call_count,1)
   self.assertEqual(job.items,before)
 def test_any_automatic_preview_returns_without_waiting_for_detail_network(self):
  with tempfile.TemporaryDirectory() as folder,patch.object(adapter,'prepare_detail_photos') as prepare:
   job=self.make_job(folder)
   preview=photos.gallery(job,preview=True)
   self.assertTrue(preview['progressive'] and preview['details_pending'])
   self.assertEqual(len(preview['photos']),3)
   prepare.assert_not_called()
   photos.gallery(job)
   prepare.assert_called_once()
   job.selected.remove('detail_page')
   preview=photos.gallery(job,preview=True)
   self.assertTrue(preview['progressive'])
   self.assertFalse(preview['details_pending'])
   prepare.assert_called_once()
 def test_automatic_collection_is_ready_without_mandatory_photo_review(self):
  with tempfile.TemporaryDirectory(dir=ROOT/'tests') as folder:
   job=self.make_job(folder);self.assertTrue(mapping.snapshot(job)['finalized']);self.assertTrue(mapping.visible_items(job));self.assertFalse((job.dir/'color_mapping.json').exists())
 def test_size_barcode_rows_are_not_collapsed_by_color_review(self):
  with tempfile.TemporaryDirectory(dir=ROOT/'tests') as folder,patch.object(adapter,'prepare_detail_photos'),patch.object(info,'image_information',return_value=[]):
   job=self.make_job(folder);second=deepcopy(job.items[0]);second['id']='1';job.items.append(second)
   job.brand['output_headers']+=['사이즈','GTIN'];job.selected+=['size','barcode']
   for row,size,gtin in zip(job.items,['95','100'],['880000000001','880000000002']):row['raw'].update(사이즈=size,GTIN=gtin)
   v=photos.gallery(job);photos.save(job,dict(expected_revision=v['revision'],excluded_ids=[p['id'] for p in v['photos'] if 'model.jpg' in p['url']]))
   rows=mapping.visible_items(job);self.assertEqual(len(rows),2);self.assertEqual([r['raw']['사이즈'] for r in rows],['95','100']);self.assertEqual([r['raw']['GTIN'] for r in rows],['880000000001','880000000002'])
 def test_no_color_option_can_empty_and_restore_a_sku(self):
  with tempfile.TemporaryDirectory() as folder,patch.object(adapter,'prepare_detail_photos'),patch.object(info,'image_information',return_value=[]):
   job=self.make_job(folder)
   row=job.items[0];row['color']=''
   row['raw'].update(색상='',색상명='',색상코드='')
   view=photos.gallery(job)
   self.assertEqual(len(view['photos']),3)
   result=photos.save(job,dict(expected_revision=0,excluded_ids=[p['id'] for p in view['photos']]))
   self.assertEqual(result['omitted_products'],1)
   self.assertFalse(mapping.visible_items(job))
   photos.save(job,dict(expected_revision=result['revision'],excluded_ids=[]))
   self.assertEqual(mapping.visible_items(job)[0]['raw']['대표이미지'],'https://img/cover.jpg')
 def test_price_only_does_not_require_review_or_mapping(self):
  with tempfile.TemporaryDirectory(dir=ROOT/'tests') as folder:
   job=self.make_job(folder);job.brand['mapping_mode']='manual';job.selected=['price'];self.assertFalse(photos.enabled(job));self.assertFalse(mapping.is_manual(job));self.assertEqual(mapping.visible_items(job),job.items)
 def test_price_only_job_summary_does_not_advertise_a_mapping_requirement(self):
  import tasks
  from registry import get_brand
  with tempfile.TemporaryDirectory(dir=ROOT/'tests') as folder,patch.object(tasks,'HOME',Path(folder)):
   brand=get_brand('cindykids_eland_studio');job=tasks.Job(brand,['품번'],[['CITM26T12']],True,['price']);summary=job.summary()
   self.assertEqual(summary['selected'],['price']);self.assertEqual(summary['mapping_mode'],'automatic');self.assertFalse(summary['photo_exclusion'])
 def test_excluding_representative_promotes_retained_photo(self):
  with tempfile.TemporaryDirectory(dir=ROOT/'tests') as folder,patch.object(adapter,'prepare_detail_photos'),patch.object(info,'image_information',return_value=[]):
   job=self.make_job(folder);v=photos.gallery(job);photos.save(job,dict(expected_revision=v['revision'],excluded_ids=[p['id'] for p in v['photos'] if 'cover.jpg' in p['url']]))
   raw=mapping.visible_items(job)[0]['raw'];self.assertEqual(raw['대표이미지'],'https://img/model.jpg');self.assertGreaterEqual(len(raw['추가이미지'].split(',')),5);self.assertNotIn('cover.jpg',raw['상세페이지 HTML'])
if __name__=='__main__':unittest.main()
