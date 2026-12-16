import copy
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import brentwood_official as crawler
import automatic_photo_review as adapter
import color_mapping as mapping
import photo_exclusion as photos
from tasks import Job
from detail_store import excel_detail
from openpyxl import load_workbook


class BrentwoodPhotoReviewTests(unittest.TestCase):
    def setUp(self):
        import detail_information as info
        image_patch=patch.object(info,'image_information',side_effect=lambda job,url,hint='': [dict(kind=info.kind(hint),url=url)] if info.kind(hint) and len(url)<=200 else [])
        image_patch.start();self.addCleanup(image_patch.stop)
        self.image_patch=patch.object(adapter,'check_public_image',return_value=dict(status='inaccessible',reasons=['HTTP 404']))
        self.images=self.image_patch.start();self.addCleanup(self.image_patch.stop)

    def eligible_image(self,size=(800,1000)):
        buf=io.BytesIO();Image.new('RGB',size,'#7a6045').save(buf,'JPEG')
        return dict(status='accessible',data=buf.getvalue(),width=size[0],height=size[1],format='JPEG',warnings=[])

    def old_job(self,folder):
        path=Path(folder)/('b'*32);path.mkdir()
        meta=json.loads((ROOT/'brands/brentwood_official.json').read_text('utf-8'))
        meta.pop('photo_exclusion',None)  # exact old automatic metadata, no new capability flag
        selected=['main_image','additional_images','detail_page','size','price']
        headers=meta['output_headers'];rows=[]
        for code,name,price in [('BK','BLACK',100000),('GR','GREY',120000)]:
            prefix='https://img.kolonmall.com/'+code
            tail=crawler.notice_table([('소재',code+' wool'),('색상',name)])
            tail+=crawler.size_section([([prefix+'-diagram.jpg'],crawler.grid_table([['사이즈','095'],['총장','72']]),['단위: cm'])])
            detail=crawler.build_detail(Mock(),[prefix+'-original-detail.jpg'],tail,'')
            record={'품번':'BRUAW26451','상품명':'울 블레이저','색상':name,'색상명':name,'색상코드':code,'상품 링크':'https://www.kolonmall.com/Brands/BRENTWOOD/Product/BRUAW26451'+code,'대표이미지':prefix+'-model.jpg','추가이미지':','.join([prefix+'-front.jpg',prefix+'-back.jpg']*2+[prefix+'-front.jpg']),'상세페이지 HTML':detail,'사이즈':'095','판매가':price}
            rows.append([record.get(h) for h in headers])
        events=[dict(kind='row',sheet='결과',header=True,row=headers,task_id='0')]
        events += [dict(kind='row',sheet='결과',header=False,row=row,headers=headers,task_id='0') for row in rows]
        events.append(dict(kind='task_commit',task_id='0',status='SUCCESS',duration=1,error=''))
        (path/'results.jsonl').write_text(''.join(json.dumps(event,ensure_ascii=False)+'\n' for event in events),'utf-8')
        engine=path/'engine';engine.mkdir();(engine/'old-brentwood.py').write_text('# frozen old automatic crawler\n','utf-8')
        engine_hash=hashlib.sha256((engine/'old-brentwood.py').read_bytes()).hexdigest()
        progress=dict(id=path.name,name='기존 브렌우드 수집',brand_id='brentwood_official',brand_metadata=meta,state='completed',headers=['품번'],rows=[['BRUAW26451']],selected=selected,done=1,failed=0,started=1,ended=2,crawler_hash=engine_hash,engine_script='old-brentwood.py',engine_manifest={'old-brentwood.py':engine_hash},queue=[dict(id='0',code='BRUAW26451',status='SUCCESS',source_row=2,result_ids=['0','1'],duration=1,error='')])
        (path/'progress.json').write_text(json.dumps(progress,ensure_ascii=False),'utf-8');(path/'control.txt').write_text('run','utf-8')
        return Job.load(path)

    def test_old_automatic_job_exposes_trash_without_changing_frozen_worker_or_rows(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder);before=copy.deepcopy(job.items);brand=copy.deepcopy(job.brand);manifest=copy.deepcopy(job.engine_manifest)
            self.assertNotIn('photo_exclusion',job.brand)
            self.assertTrue(photos.enabled(job));view=photos.gallery(job)
            self.assertEqual(len(view['photos']),6);self.assertTrue(all(not photo['excluded'] for photo in view['photos']))
            self.assertEqual(job.summary()['mapping_mode'],'manual');self.assertTrue(job.summary()['photo_exclusion'])
            self.assertEqual(job.brand,brand);self.assertEqual(job.brand['mapping_mode'],'automatic')
            self.assertEqual(job.engine_manifest,manifest);self.assertEqual(job.items,before)
            self.assertFalse((job.dir/'color_mapping.json').exists())
            sheet=mapping.export_sheet(job)
            self.assertNotIn('매핑상태',sheet[0]);self.assertEqual(len(sheet),3)
            for item,row in zip(job.items,sheet[1:]):self.assertEqual(row,[item['raw'].get(header) for header in sheet[0]])

    def test_no_exclusions_preserve_original_details_and_restore_after_exclusion(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder);original={item['raw']['색상코드']:item['raw']['상세페이지 HTML'] for item in job.items}
            journal=(job.dir/'results.jsonl').read_bytes();engine=(job.dir/'engine/old-brentwood.py').read_bytes()
            saved=photos.save(job,dict(expected_revision=0,excluded_ids=[]))
            for item in mapping.visible_items(job):
                self.assertIn(item['raw']['색상코드']+'-model',item['raw']['상세페이지 HTML']);self.assertNotIn('original-detail',item['raw']['상세페이지 HTML'])
            removed=[photo['id'] for photo in photos.gallery(job)['photos'] if 'BK-model' in photo['url']]
            saved=photos.save(job,dict(expected_revision=saved['revision'],excluded_ids=removed))
            by_color={item['raw']['색상코드']:item['raw'] for item in mapping.visible_items(job)}
            black=by_color['BK'];self.assertNotIn('BK-model',str(black));self.assertNotIn('BK-original-detail',black['상세페이지 HTML'])
            for part in ('BK-front','BK-back','BK-diagram','BK wool','72','단위: cm'):self.assertIn(part,black['상세페이지 HTML'])
            self.assertIn('GR-front',by_color['GR']['상세페이지 HTML']);self.assertNotIn('GR-original-detail',by_color['GR']['상세페이지 HTML'])
            self.assertEqual((job.dir/'results.jsonl').read_bytes(),journal);self.assertEqual((job.dir/'engine/old-brentwood.py').read_bytes(),engine)
            photos.save(job,dict(expected_revision=saved['revision'],excluded_ids=[]))
            for item in mapping.visible_items(job):
                self.assertIn(item['raw']['색상코드']+'-model',item['raw']['상세페이지 HTML']);self.assertNotIn('original-detail',item['raw']['상세페이지 HTML'])
            self.assertEqual((job.dir/'results.jsonl').read_bytes(),journal)

    def test_exclusion_persists_in_excel_and_reloaded_old_job(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder)
            removed=[photo['id'] for photo in photos.gallery(job)['photos'] if 'BK-model' in photo['url']]
            photos.save(job,dict(expected_revision=0,excluded_ids=removed))
            book=load_workbook(job.dir/'result.xlsx',read_only=True,data_only=True);values=list(book['결과'].values);book.close()
            self.assertEqual(len(values),3);self.assertNotIn('BK-model',str(values));self.assertIn('GR-front',str(values))
            reopened=Job.load(job.dir)
            self.assertEqual(sum(photo['excluded'] for photo in photos.gallery(reopened)['photos']),1)
            self.assertNotIn('BK-model',str(mapping.visible_items(reopened)))
            self.assertIn('BK-model',str(reopened.items))

    def test_running_old_worker_can_finish_automatic_rows_then_use_trash(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder);job.state='running';engine=(job.dir/'engine/old-brentwood.py').read_bytes()
            with self.assertRaisesRegex(ValueError,'수집 완료 후'):photos.save(job,dict(expected_revision=0,excluded_ids=[]))
            job.queue.append(dict(id='1',code='BRUAW26452',status='RUNNING',result_ids=[]))
            row=dict(job.items[0]['raw']);row['품번']='BRUAW26452';row['대표이미지']='https://img.kolonmall.com/new-model.jpg'
            headers=job.brand['output_headers']
            job.apply_row(dict(sheet='결과',row=[row.get(h) for h in headers],header=False,task_id='1'),{'결과':headers});job.revision+=1
            self.assertEqual(len(photos.gallery(job)['photos']),6)  # incomplete task remains hidden
            job.queue[-1]['status']='SUCCESS';job.state='completed';job.revision+=1
            self.assertEqual(len(photos.gallery(job)['photos']),9)
            saved=photos.save(job,dict(expected_revision=0,excluded_ids=[]));self.assertEqual(saved['rows'],3)
            self.assertEqual(job.brand['mapping_mode'],'automatic');self.assertEqual((job.dir/'engine/old-brentwood.py').read_bytes(),engine)

    def test_shared_photo_exclusion_updates_both_colors_and_preserves_color_prices(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder)
            for item in job.items:item['raw']['대표이미지']='https://img.kolonmall.com/shared-model.jpg'
            view=photos.gallery(job);self.assertEqual(len(view['photos']),5)
            removed=[photo['id'] for photo in view['photos'] if 'shared-model' in photo['url']]
            photos.save(job,dict(expected_revision=0,excluded_ids=removed))
            values={item['raw']['색상코드']:item['raw'] for item in mapping.visible_items(job)}
            self.assertEqual(values['BK']['판매가'],100000);self.assertEqual(values['GR']['판매가'],120000)
            self.assertTrue(all('shared-model' not in str(raw) and 'original-detail' not in raw['상세페이지 HTML'] for raw in values.values()))

    def test_whole_color_exclusion_does_not_resurrect_its_old_automatic_row(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder);original=copy.deepcopy(job.items)
            excluded=[photo['id'] for photo in photos.gallery(job)['photos'] if '/BK-' in photo['url']]
            saved=photos.save(job,dict(expected_revision=0,excluded_ids=excluded))
            rows=mapping.visible_items(job)
            self.assertEqual(len(rows),1);self.assertEqual(rows[0]['raw']['색상코드'],'GR')
            self.assertIn('GR-front',rows[0]['raw']['상세페이지 HTML']);self.assertNotIn('GR-original-detail',rows[0]['raw']['상세페이지 HTML'])
            self.assertEqual(job.items,original)
            photos.save(job,dict(expected_revision=saved['revision'],excluded_ids=[]))
            self.assertEqual(len(mapping.visible_items(job)),2)

    def test_legacy_tail_does_not_guess_information_from_body_photos(self):
        body='<div><img src="https://img.kolonmall.com/model.jpg"></div>'
        self.assertEqual(adapter.notice_and_sizes(body),'')
        self.assertFalse(adapter.enabled(Mock(brand={'id':'giordano_official','mapping_mode':'manual'})))

    def test_saved_detail_shots_can_replace_all_model_gallery_photos_without_recrawling(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder);original=copy.deepcopy(job.items);self.images.return_value=self.eligible_image()
            view=photos.gallery(job);self.assertEqual(len(view['photos']),8)
            self.assertEqual(self.images.call_count,2)
            self.assertTrue(all('original-detail.jpg' in call.args[0] for call in self.images.call_args_list))
            removed=[photo['id'] for photo in view['photos'] if 'original-detail.jpg' not in photo['url']]
            saved=photos.save(job,dict(expected_revision=0,excluded_ids=removed));self.assertEqual(saved['rows'],2)
            for row in mapping.visible_items(job):
                raw=row['raw'];code=raw['색상코드']
                self.assertEqual(raw['대표이미지'],'https://img.kolonmall.com/'+code+'-original-detail.jpg')
                self.assertIn(code+'-original-detail.jpg',raw['추가이미지']);self.assertIn(code+'-diagram.jpg',raw['상세페이지 HTML'])
                for suffix in ('-model.jpg','-front.jpg','-back.jpg'):self.assertNotIn(suffix,str(raw))
            self.assertEqual(job.items,original)
            reopened=Job.load(job.dir)
            self.assertEqual(len(photos.gallery(reopened)['photos']),8);self.assertEqual(self.images.call_count,2)
            self.assertTrue(all('original-detail.jpg' in row['raw']['대표이미지'] for row in mapping.visible_items(reopened)))

    def test_detail_candidates_omit_notice_diagrams_banners_and_long_images(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder)
            raw=job.items[0]['raw'];raw['상세페이지 HTML']='<div><img src="https://img.kolonmall.com/banner-sale.jpg"><img src="https://img.kolonmall.com/long.jpg"><img src="https://img.kolonmall.com/tiny.jpg">'+raw['상세페이지 HTML']+'</div>'
            def check(url,**kwargs):
                self.assertNotIn('diagram',url);self.assertNotIn('banner',url)
                return self.eligible_image((1000,9000) if 'long.jpg' in url else (200,300) if 'tiny.jpg' in url else (800,1000))
            self.images.side_effect=check
            view=photos.gallery(job)
            self.assertEqual(len(view['photos']),8)
            self.assertTrue(any('long.jpg' in call.args[0] for call in self.images.call_args_list))
            self.assertTrue(any('tiny.jpg' in call.args[0] for call in self.images.call_args_list))
            self.assertFalse(any('diagram' in call.args[0] or 'banner' in call.args[0] for call in self.images.call_args_list))
            self.assertFalse(any('long.jpg' in photo['url'] or 'tiny.jpg' in photo['url'] or 'diagram' in photo['url'] for photo in view['photos']))
            calls=self.images.call_count;photos.gallery(job);self.assertEqual(self.images.call_count,calls)

    def test_detail_candidates_start_in_gallery_and_keep_existing_explicit_exclusions(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder);group=mapping.snapshot(job)['groups'][0]
            excluded=[photos.photo_key(group,image) for image in group['images'] if 'BK-model' in image['url']]
            photos.save(job,dict(expected_revision=0,excluded_ids=excluded))
            original_grey=job.items[1]['raw']['상세페이지 HTML']
            self.images.return_value=self.eligible_image();view=photos.gallery(job)
            self.assertEqual(sum(photo['excluded'] for photo in view['photos']),1)  # only the model explicitly discarded before
            self.assertTrue(all(not photo['excluded'] for photo in view['photos'] if 'original-detail' in photo['url']))
            rows={row['raw']['색상코드']:row['raw'] for row in mapping.visible_items(job)}
            self.assertNotIn('BK-model',str(rows['BK']));self.assertIn('BK-original-detail',rows['BK']['추가이미지'])
            self.assertIn('GR-front',rows['GR']['상세페이지 HTML']);self.assertIn('GR wool',rows['GR']['상세페이지 HTML'])
            self.assertNotIn('BK-model',str(mapping.export_sheet(job)))
            excluded=[photo['id'] for photo in view['photos'] if photo['excluded']]
            photos.save(job,dict(expected_revision=view['revision'],excluded_ids=excluded))
            black=next(row['raw'] for row in mapping.visible_items(job) if row['raw']['색상코드']=='BK')
            self.assertIn('BK-original-detail',black['추가이미지']);self.assertNotIn('BK-model',str(black))

    def test_new_detail_candidates_start_in_gallery_after_manual_color_save(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder);group=mapping.snapshot(job)['groups'][0];color=group['colors'][0]
            selected=[image['id'] for image in group['images'] if color['id'] in image['assigned_colors'] and 'model' not in image['url']]
            mapping.save_color(job,dict(expected_revision=0,group_id=group['id'],color_id=color['id'],image_ids=selected))
            self.images.return_value=self.eligible_image();view=photos.gallery(job)
            self.assertEqual(len([photo for photo in view['photos'] if 'original-detail' in photo['url']]),2)
            self.assertTrue(all(not photo['excluded'] for photo in view['photos'] if 'original-detail' in photo['url']))

    def test_additional_images_stop_at_five_while_details_keep_all_surviving_photos(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder);self.images.return_value=self.eligible_image()
            added=''.join('<img src="https://img.kolonmall.com/BK-detail-'+str(index)+'.jpg">' for index in range(8))
            job.items[0]['raw']['상세페이지 HTML']='<div>'+added+job.items[0]['raw']['상세페이지 HTML']+'</div>'
            job.brand['additional_image_count']=9;job.brand['export_all_additional_images']=True
            view=photos.gallery(job);excluded=[photo['id'] for photo in view['photos'] if '-model.jpg' in photo['url']]
            photos.save(job,dict(expected_revision=0,excluded_ids=excluded))
            black=next(row['raw'] for row in mapping.visible_items(job) if row['raw']['색상코드']=='BK')
            extras=black['추가이미지'].split(',')
            self.assertEqual(len(extras),5);self.assertNotIn('https://img.kolonmall.com/BK-detail-7.jpg',extras)
            self.assertIn('BK-detail-7.jpg',black['상세페이지 HTML']);self.assertNotIn('-model.jpg',str(black))
            group=mapping.snapshot(job)['groups'][0];color=next(color for color in group['colors'] if color['color_code']=='BK')
            kept=sum(color['id'] in image['assigned_colors'] for image in group['images'])
            self.assertEqual(black['상세페이지 HTML'].count('<img'),kept+1)  # the size diagram remains after every kept photo

    def test_additional_only_export_keeps_the_first_photo_and_stops_at_five(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder);job.selected.remove('main_image');self.images.return_value=self.eligible_image()
            added=''.join('<img src="https://img.kolonmall.com/BK-extra-'+str(index)+'.jpg">' for index in range(8))
            job.items[0]['raw']['상세페이지 HTML']='<div>'+added+job.items[0]['raw']['상세페이지 HTML']+'</div>'
            job.brand['export_all_additional_images']=True;job.brand['additional_image_count']=9
            photos.gallery(job);photos.save(job,dict(expected_revision=0,excluded_ids=[]))
            black=next(row['raw'] for row in mapping.visible_items(job) if row['raw']['색상코드']=='BK')
            self.assertNotIn('대표이미지',black);self.assertEqual(len(black['추가이미지'].split(',')),5)
            self.assertEqual(black['추가이미지'].split(',')[0],'https://img.kolonmall.com/BK-model.jpg')

    def test_one_kept_photo_fills_all_five_additional_slots_with_duplicates(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder);view=photos.gallery(job)
            kept='https://img.kolonmall.com/BK-front.jpg'
            excluded=[photo['id'] for photo in view['photos'] if photo['url']!=kept]
            photos.save(job,dict(expected_revision=0,excluded_ids=excluded))
            rows=mapping.visible_items(job);self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]['raw']['대표이미지'],kept)
            self.assertEqual(rows[0]['raw']['추가이미지'].split(','),[kept]*5)

    def test_fewer_than_five_additional_photos_repeat_the_last_remaining_cut(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder);photos.gallery(job)
            photos.save(job,dict(expected_revision=0,excluded_ids=[]))
            for row in mapping.visible_items(job):
                code=row['raw']['색상코드'];prefix='https://img.kolonmall.com/'+code
                self.assertEqual(row['raw']['추가이미지'].split(','),[prefix+'-front.jpg']+[prefix+'-back.jpg']*4)

    def test_all_discarded_photos_remove_the_entire_product_from_results_and_excel(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder);self.images.return_value=self.eligible_image();original=copy.deepcopy(job.items)
            view=photos.gallery(job);self.assertEqual(len(view['photos']),8)
            saved=photos.save(job,dict(expected_revision=0,excluded_ids=[photo['id'] for photo in view['photos']]))
            self.assertEqual(saved['rows'],0);self.assertEqual(saved['kept'],0)
            self.assertEqual(mapping.visible_items(job),[]);self.assertEqual(job.summary()['count'],0)
            book=load_workbook(job.dir/'result.xlsx',read_only=True,data_only=True)
            self.assertEqual(book['결과'].max_row,1);book.close()
            reopened=Job.load(job.dir);self.assertEqual(mapping.visible_items(reopened),[])
            self.assertTrue(all(photo['excluded'] for photo in photos.gallery(reopened)['photos']))
            self.assertEqual(job.items,original)
            photos.save(reopened,dict(expected_revision=saved['revision'],excluded_ids=[]))
            self.assertEqual(len(mapping.visible_items(reopened)),2)

    def test_excluded_detail_candidate_does_not_remain_in_original_detail(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder);self.images.return_value=self.eligible_image()
            view=photos.gallery(job);excluded=[photo['id'] for photo in view['photos'] if 'BK-original-detail' in photo['url']]
            photos.save(job,dict(expected_revision=0,excluded_ids=excluded))
            black=next(row['raw'] for row in mapping.visible_items(job) if row['raw']['색상코드']=='BK')
            self.assertNotIn('BK-original-detail',str(black));self.assertIn('BK-diagram',black['상세페이지 HTML'])

    def test_detail_photo_timeout_is_unknown_and_can_be_rechecked(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder);self.images.return_value=dict(status='unknown',reasons=['timeout'])
            self.assertEqual(len(photos.gallery(job)['photos']),6)
            data=adapter.detail_cache(job)
            for entry in data['images'].values():entry['checked']=0
            from storage import atomic_json
            atomic_json(job.dir/adapter.DETAIL_CACHE,data)
            self.images.return_value=self.eligible_image()
            self.assertEqual(len(photos.gallery(job)['photos']),8)

    def test_new_detail_candidates_invalidate_existing_mapping_and_thumbnail_indexes(self):
        import photo_thumbnails
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder)
            self.assertEqual(len(photo_thumbnails.sources(job)),6)
            self.assertEqual(len(mapping.snapshot(job)['groups'][0]['images']),6)
            self.images.return_value=self.eligible_image();photos.gallery(job)
            self.assertEqual(len(mapping.snapshot(job)['groups'][0]['images']),8)
            self.assertEqual(len(photo_thumbnails.sources(job)),8)


if __name__=='__main__':unittest.main()
