import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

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
            for item in mapping.visible_items(job):self.assertEqual(item['raw']['상세페이지 HTML'],original[item['raw']['색상코드']])
            removed=[photo['id'] for photo in photos.gallery(job)['photos'] if 'BK-model' in photo['url']]
            saved=photos.save(job,dict(expected_revision=saved['revision'],excluded_ids=removed))
            by_color={item['raw']['색상코드']:item['raw'] for item in mapping.visible_items(job)}
            black=by_color['BK'];self.assertNotIn('BK-model',str(black));self.assertNotIn('BK-original-detail',black['상세페이지 HTML'])
            for part in ('BK-front','BK-back','BK-diagram','BK wool','72','단위: cm'):self.assertIn(part,black['상세페이지 HTML'])
            self.assertEqual(by_color['GR']['상세페이지 HTML'],original['GR'])
            self.assertEqual((job.dir/'results.jsonl').read_bytes(),journal);self.assertEqual((job.dir/'engine/old-brentwood.py').read_bytes(),engine)
            photos.save(job,dict(expected_revision=saved['revision'],excluded_ids=[]))
            for item in mapping.visible_items(job):self.assertEqual(item['raw']['상세페이지 HTML'],original[item['raw']['색상코드']])
            self.assertEqual((job.dir/'results.jsonl').read_bytes(),journal)

    def test_exclusion_persists_in_excel_and_reloaded_old_job(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder)
            removed=[photo['id'] for photo in photos.gallery(job)['photos'] if 'BK-model' in photo['url']]
            photos.save(job,dict(expected_revision=0,excluded_ids=removed))
            book=load_workbook(job.dir/'result.xlsx',read_only=True,data_only=True);values=list(book['결과'].values);book.close()
            self.assertEqual(len(values),3);self.assertNotIn('BK-model',str(values));self.assertIn('GR-original-detail',str(values))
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
            self.assertEqual(rows[0]['raw']['상세페이지 HTML'],original[1]['raw']['상세페이지 HTML'])
            self.assertEqual(job.items,original)
            photos.save(job,dict(expected_revision=saved['revision'],excluded_ids=[]))
            self.assertEqual(len(mapping.visible_items(job)),2)

    def test_legacy_tail_does_not_guess_information_from_body_photos(self):
        body='<div><img src="https://img.kolonmall.com/model.jpg"></div>'
        self.assertEqual(adapter.notice_and_sizes(body),'')
        self.assertFalse(adapter.enabled(Mock(brand={'id':'giordano_official','mapping_mode':'manual'})))


if __name__=='__main__':unittest.main()
