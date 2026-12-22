import json,sys,tempfile,unittest
from pathlib import Path
from copy import deepcopy
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'app'),str(ROOT/'tests')]
from test_hybrid_mapping import HybridMappingTests,item,PALETTE,HEADERS
import photo_exclusion as photos
import color_mapping as mapping
from storage import atomic_json
from openpyxl import Workbook

class Tests(unittest.TestCase):
 def job(self,folder,models=2):
  items=[]
  for n in range(models):
   for color in PALETTE:
    for role in ('front','model','back'):
     row=item(len(items),'STYLE'+str(n),color['color_code'],'https://img/'+str(n)+'-'+color['color_code']+'-'+role+'.jpg',True)
     row['raw']['상세페이지 HTML']='<h3>사이즈표</h3><table><tr><th>총장</th><td>72 cm</td></tr></table>'
     row['unmapped'].update(colors=[color],preassigned_color_id=color['id'],review_required=True,detail_mode='site_shared')
     items.append(row)
  job=HybridMappingTests().job(folder,items)
  job.brand.update(id='phantom_official_no_model',output_headers=HEADERS+['상세페이지 HTML'],mapping_detail_mode='selected_images_with_tail',mapping_tail_scope='color')
  job.selected.append('detail_page')
  def save():
   sheet=mapping.export_sheet(job);wb=Workbook()
   for row in sheet:wb.active.append(row)
   wb.save(job.dir/'result.xlsx')
  job.save=save
  return job
 def test_old_job_bulk_save_restore_and_raw_preservation(self):
  with tempfile.TemporaryDirectory() as folder:
   job=self.job(folder);before=deepcopy(job.items);view=photos.gallery(job)
   self.assertFalse('photo_exclusion' in job.brand);self.assertEqual(len(view['photos']),12)
   self.assertFalse((job.dir/'color_mapping.json').exists())
   excluded=[p['id'] for p in view['photos'] if 'model.jpg' in p['url']]
   result=photos.save(job,dict(expected_revision=0,excluded_ids=excluded))
   self.assertEqual(result['excluded'],4);self.assertEqual(result['rows'],4)
   rows=mapping.visible_items(job);self.assertEqual(len(rows),4)
   for row in rows:
    markup=row['raw']['상세페이지 HTML'];self.assertNotIn('model.jpg',markup)
    self.assertEqual(markup.count('72 cm'),1)
    self.assertEqual(markup.count('<img'),4)
    self.assertTrue(all((row['code'][-1]+'-'+color['color_code']+'-front.jpg') in markup for color in PALETTE))
   self.assertEqual(job.items,before)
   self.assertEqual(sum(p['excluded'] for p in photos.gallery(job)['photos']),4)
   photos.save(job,dict(expected_revision=result['revision'],excluded_ids=[]))
   self.assertFalse(any(p['excluded'] for p in photos.gallery(job)['photos']))
   self.assertTrue(any('model.jpg' in row['raw']['상세페이지 HTML'] for row in mapping.visible_items(job)))
   self.assertEqual(job.items,before)
 def test_all_photos_of_color_can_be_excluded_and_restored(self):
  with tempfile.TemporaryDirectory() as folder:
   job=self.job(folder,1);view=photos.gallery(job)
   excluded=[p['id'] for p in view['photos'] if '60-' in p['url']]
   saved=photos.save(job,dict(expected_revision=0,excluded_ids=excluded))
   self.assertEqual(saved['rows'],1);self.assertEqual(mapping.visible_items(job)[0]['raw']['색상코드'],'AC')
   photos.save(job,dict(expected_revision=saved['revision'],excluded_ids=[]))
   self.assertEqual(len(mapping.visible_items(job)),2)
 def test_omitted_hybrid_rows_do_not_return_from_original_automatic_results(self):
  with tempfile.TemporaryDirectory() as folder:
   job=self.job(folder,1)
   job.items.append(item(6,'AUTO','AC','https://img/auto.jpg'))
   auto=next(p for p in photos.gallery(job)['photos'] if p['code']=='AUTO')
   result=photos.save(job,dict(expected_revision=0,excluded_ids=[auto['id']],map_next=True))
   self.assertFalse(result['finalized'])
   self.assertNotIn('AUTO',[r['code'] for r in mapping.visible_items(job)])
   mapping.finalize(job,dict(expected_revision=result['revision']))
   self.assertEqual([r['code'] for r in mapping.visible_items(job)],['STYLE0','STYLE0'])
   photos.save(job,dict(expected_revision=mapping.snapshot(job)['revision'],excluded_ids=[]))
   self.assertIn('AUTO',[r['code'] for r in mapping.visible_items(job)])
 def test_existing_manual_exclusions_survive_first_open_and_save(self):
  with tempfile.TemporaryDirectory() as folder:
   job=self.job(folder,1);v=mapping.snapshot(job);g=v['groups'][0];color=g['colors'][0]
   kept=[i['id'] for i in g['images'] if color['id'] in i['assigned_colors'] and 'model.jpg' not in i['url']]
   v=mapping.save_color(job,dict(group_id=g['id'],color_id=color['id'],image_ids=kept,expected_revision=0))
   gallery=photos.gallery(job);excluded=[p['id'] for p in gallery['photos'] if p['excluded']]
   self.assertEqual(len(excluded),1)
   saved=photos.save(job,dict(expected_revision=v['revision'],excluded_ids=excluded))
   self.assertEqual(sum(p['excluded'] for p in photos.gallery(job)['photos']),1)
   photos.save(job,dict(expected_revision=saved['revision'],excluded_ids=[]))
   self.assertFalse(any(p['excluded'] for p in photos.gallery(job)['photos']))
 def test_draft_survives_reopen_without_replacing_final_export(self):
  with tempfile.TemporaryDirectory() as folder:
   job=self.job(folder,1);photos.save(job,dict(expected_revision=0,excluded_ids=[]))
   original=(job.dir/'result.xlsx').read_bytes()
   target=photos.gallery(job)['photos'][0]['id']
   result=photos.save(job,dict(expected_revision=1,excluded_ids=[target],draft=True))
   self.assertTrue(result['draft']);self.assertEqual((job.dir/'result.xlsx').read_bytes(),original)
   reopened=photos.gallery(job);self.assertTrue(reopened['draft']);self.assertFalse(reopened['finalized']);self.assertEqual(sum(p['excluded'] for p in reopened['photos']),1)
   self.assertFalse(any('front.jpg' not in row['raw']['상세페이지 HTML'] for row in mapping.visible_items(job)))
   photos.save(job,dict(expected_revision=result['revision'],excluded_ids=[target]))
   self.assertFalse(photos.gallery(job)['draft']);self.assertNotEqual((job.dir/'result.xlsx').read_bytes(),original)
 def test_final_rows_built_once_for_export_and_review_and_invalidated_on_edit(self):
  with tempfile.TemporaryDirectory() as folder:
   job=self.job(folder,2);job.revision=1;job.brand['output_headers'].append('판매가');job.selected.append('price')
   with patch.object(mapping,'final_items',wraps=mapping.final_items) as build:
    result=photos.save(job,dict(expected_revision=0,excluded_ids=[]))
    self.assertEqual(result['rows'],4)
    mapping.export_sheet(job);mapping.visible_items(job)
    self.assertEqual(build.call_count,1)
    job.items[0]['raw']['판매가']=20000;job.revision+=1
    rows=mapping.visible_items(job)
    self.assertEqual(build.call_count,2);self.assertEqual(rows[0]['raw']['판매가'],20000)
 def test_preformatted_output_does_not_format_html_again_in_preview(self):
  import schema
  with tempfile.TemporaryDirectory() as folder:
   job=self.job(folder,1);view=mapping.snapshot(job)
   with patch.object(schema,'excel_detail',side_effect=AssertionError('duplicate format')):
    rows=mapping.final_items(job,view)
   self.assertEqual(len(rows),2);self.assertIn('72 cm',rows[0]['raw']['상세페이지 HTML'])
   with self.assertRaises(ValueError):schema.preview(['품번','상세페이지 HTML'],['CODE','<p>one</p>'],['detail_page'],prepared_detail=('<p>other</p>',False))
 def test_stale_or_invalid_save_does_not_change_saved_state(self):
  with tempfile.TemporaryDirectory() as folder:
   job=self.job(folder,1);photos.save(job,dict(expected_revision=0,excluded_ids=[]))
   before=(job.dir/'color_mapping.json').read_bytes()
   for data in (dict(expected_revision=0,excluded_ids=[]),dict(expected_revision=1,excluded_ids=['not-a-photo'])):
    with self.assertRaises(ValueError):photos.save(job,data)
    self.assertEqual((job.dir/'color_mapping.json').read_bytes(),before)
 def test_busy_job_reports_wait_without_writing_or_leaving_save_locked(self):
  from unittest.mock import Mock
  with tempfile.TemporaryDirectory() as folder:
   job=self.job(folder,1)
   with patch.object(job,'data_lock',Mock()) as lock:
    lock.acquire.return_value=False
    with self.assertRaisesRegex(ValueError,'데이터를 사용 중'):
     photos.save(job,dict(expected_revision=0,excluded_ids=[],map_next=True))
    lock.acquire.assert_called_once_with(timeout=10)
    lock.release.assert_not_called()
   self.assertIsNone(job._photo_save_progress)
   self.assertFalse((job.dir/'color_mapping.json').exists())
   self.assertEqual(photos.save(job,dict(expected_revision=0,excluded_ids=[],map_next=True))['revision'],1)

 def test_save_then_map_skips_final_build_and_workbook_until_finish(self):
  with tempfile.TemporaryDirectory() as folder:
   job=self.job(folder);job.revision=1
   original=job.dir/'result.xlsx'
   original.write_bytes(b'previous workbook')
   review=photos.gallery(job)
   ids=[p['id'] for p in review['photos'] if 'model.jpg' in p['url']]
   with patch.object(mapping,'final_items',side_effect=AssertionError('매핑 전 결과 생성')),patch.object(job,'save',side_effect=AssertionError('매핑 전 엑셀 저장')):
    saved=photos.save(job,dict(expected_revision=0,excluded_ids=ids,map_next=True))
    self.assertFalse(saved['finalized'])
    self.assertEqual(original.read_bytes(),b'previous workbook')
    self.assertFalse((Path(saved['backup'])/'result.xlsx').exists())
    job._mapping_view_cache=None
    view=mapping.snapshot(job)
    self.assertFalse(view['finalized'])
    self.assertEqual(view['saved_colors'],4)
    self.assertEqual(sum(len(g['images']) for g in view['groups']),8)
    self.assertEqual(sum(p['excluded'] for p in photos.gallery(job)['photos']),4)
   result=mapping.finalize(job,dict(expected_revision=saved['revision']))
   self.assertTrue(result['finalized'])
   self.assertNotEqual(original.read_bytes(),b'previous workbook')
   self.assertFalse(any('model.jpg' in row['raw']['상세페이지 HTML'] for row in mapping.visible_items(job)))

 def test_failed_export_rolls_back_and_keeps_backup(self):
  with tempfile.TemporaryDirectory() as folder:
   job=self.job(folder,1);job.revision=1;photos.save(job,dict(expected_revision=0,excluded_ids=[]))
   before=(job.dir/'color_mapping.json').read_bytes();book=(job.dir/'result.xlsx').read_bytes();previous_rows=mapping.visible_items(job)
   def broken():
    (job.dir/'result.xlsx').write_bytes(b'partial');raise OSError('export failed')
   job.save=broken
   with self.assertRaises(OSError):photos.save(job,dict(expected_revision=1,excluded_ids=[photos.gallery(job)['photos'][0]['id']]))
   self.assertEqual((job.dir/'color_mapping.json').read_bytes(),before);self.assertEqual((job.dir/'result.xlsx').read_bytes(),book);self.assertEqual(mapping.visible_items(job),previous_rows)
   self.assertTrue(list((job.dir/'photo-review-backups').glob('*/result.xlsx')))

if __name__=='__main__':unittest.main()
