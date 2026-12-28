import copy
import hashlib
import io
import json
import sys
import tempfile
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch
from bs4 import BeautifulSoup
from openpyxl import load_workbook
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import automatic_photo_review as adapter
import color_mapping as mapping
import photo_exclusion as photos
import fila_images
import fila_official as crawler
import test_fila_official as fixtures
from tasks import Job
import tasks


class FilaPhotoReviewTests(unittest.TestCase):
    def setUp(self):
        stream=io.BytesIO();Image.new('RGB',(1000,1000),'white').save(stream,'JPEG');self.data=stream.getvalue()
        def checked(url,**kwargs):
            return dict(status='accessible',data=self.data,width=1000,height=1000,format='JPEG',image_url=fila_images.square_url(url))
        self.check=patch.object(adapter,'check_fila_photo',side_effect=checked).start()
        self.addCleanup(patch.stopall)

    def old_job(self,folder):
        fixture=fixtures.FilaTests();fixture.setUp();records,_,_=fixture.run_sdk()
        sizes=crawler.clean_size_tables((fixtures.FIXTURE/'size-frame.html').read_text('utf-8'))
        for row in records:
            row['상세페이지 HTML']=row['상세페이지 HTML'].removesuffix('</div>')+sizes+'</div>'
        path=Path(folder)/('f'*32);path.mkdir();meta=fixture.meta;meta.pop('photo_exclusion',None)
        headers=meta['output_headers'];selected=['main_image','additional_images','detail_page','size','price','regular_price']
        events=[dict(kind='row',sheet='결과',header=True,row=headers,task_id='0')]
        events += [dict(kind='row',sheet='결과',header=False,row=[row.get(h) for h in headers],headers=headers,task_id='0') for row in records]
        events.append(dict(kind='task_commit',task_id='0',status='SUCCESS',duration=1,error=''))
        (path/'results.jsonl').write_text(''.join(json.dumps(event,ensure_ascii=False)+'\n' for event in events),'utf-8')
        engine=path/'engine';engine.mkdir();(engine/'old-fila.py').write_text('# frozen original automatic FILA\n','utf-8')
        digest=hashlib.sha256((engine/'old-fila.py').read_bytes()).hexdigest()
        progress=dict(id=path.name,name='기존 휠라',brand_id='fila_official',brand_metadata=meta,state='completed',headers=['품번'],rows=[[fixtures.BASE]],selected=selected,done=1,failed=0,started=1,ended=2,crawler_hash=digest,engine_script='old-fila.py',engine_manifest={'old-fila.py':digest},queue=[dict(id='0',code=fixtures.BASE,status='SUCCESS',source_row=2,result_ids=['0','1','2'],duration=1,error='')])
        (path/'progress.json').write_text(json.dumps(progress,ensure_ascii=False),'utf-8');(path/'control.txt').write_text('run','utf-8')
        return Job.load(path)

    def test_preview_can_reconcile_fila_originals_with_the_verified_square_urls(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder)
            preview=photos.gallery(job,preview=True)
            self.check.assert_not_called()
            self.assertTrue(preview['details_pending'])
            self.assertEqual(len(preview['photos']),18)
            complete=photos.gallery(job)
            targets={p.get('source_id',p['id']):p['id'] for p in complete['photos']}
            self.assertTrue(all(p['id'] in targets for p in preview['photos']))
            removed=targets[preview['photos'][0]['id']]
            self.assertNotEqual(removed,preview['photos'][0]['id'])
            photos.save(job,dict(expected_revision=0,excluded_ids=[removed]))
            cached=photos.gallery(job,preview=True)
            self.assertFalse(cached['details_pending'])
            self.assertEqual([p['id'] for p in cached['photos'] if p['excluded']],[removed])

    def test_old_automatic_gallery_contains_all_detail_photos_and_caches_checks(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder);original=copy.deepcopy(job.items);brand=copy.deepcopy(job.brand)
            journal=(job.dir/'results.jsonl').read_bytes();engine=(job.dir/'engine/old-fila.py').read_bytes()
            view=photos.gallery(job)
            self.assertEqual(len(view['photos']),54);self.assertTrue(all(not p['excluded'] and p['mapped'] for p in view['photos']))
            self.assertEqual(self.check.call_count,54);photos.gallery(job);self.assertEqual(self.check.call_count,54)
            self.assertTrue(all('pad_color=fff' in p['url'] and len(p['url'])<=200 for p in view['photos']))
            self.assertTrue((job.dir/'fila-detail-photos.json').exists());self.assertFalse((job.dir/adapter.DETAIL_CACHE).exists())
            self.assertEqual(job.items,original);self.assertEqual(job.brand,brand);self.assertEqual(job.brand['mapping_mode'],'automatic')
            self.assertEqual((job.dir/'results.jsonl').read_bytes(),journal);self.assertEqual((job.dir/'engine/old-fila.py').read_bytes(),engine)
            reopened=Job.load(job.dir);self.assertEqual(len(photos.gallery(reopened)['photos']),54);self.assertEqual(self.check.call_count,54)

    def test_kept_photos_only_build_main_five_extras_detail_and_preserve_per_color_data(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder);view=photos.gallery(job)
            kept={code:next(p for p in view['photos'] if fixtures.BASE+code+'_31' in p['url']) for code in ('041','091','586')}
            excluded=[p['id'] for p in view['photos'] if p['id'] not in {p['id'] for p in kept.values()}]
            photos.save(job,dict(expected_revision=0,excluded_ids=excluded))
            items=mapping.visible_items(job);self.assertEqual(len(items),3)
            for item in items:
                raw=item['raw'];code=raw['색상코드'];url=kept[code]['url']
                self.assertEqual(raw['대표이미지'],url);self.assertEqual(raw['추가이미지'].split(','),[url]*5)
                doc=BeautifulSoup(raw['상세페이지 HTML'],'html.parser');self.assertEqual([n['src'] for n in doc.select('img')],[p['url'] for p in view['photos'] if p['id'] not in excluded])
                self.assertIn('베트남',doc.get_text());self.assertIn('상품정보고시',doc.get_text());self.assertIn('사이즈 정보',doc.get_text());self.assertIn('60.5',doc.get_text());self.assertIn('cm',doc.get_text())
                self.assertEqual(raw['판매가'],259000)
                self.assertEqual('2XL(110)' in raw['사이즈'],code!='586')
            workbook=load_workbook(job.dir/'result.xlsx',read_only=True,data_only=True);sheet=list(workbook['결과'].values);workbook.close()
            self.assertEqual(len(sheet),4);self.assertNotIn('매핑상태',sheet[0])
            reopened=Job.load(job.dir);self.assertEqual(sum(p['excluded'] for p in photos.gallery(reopened)['photos']),51)
            self.assertEqual([i['raw'] for i in mapping.visible_items(reopened)],[i['raw'] for i in items])

    def test_all_excluded_color_and_product_omit_then_restore_without_changing_originals(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder);original=copy.deepcopy(job.items);view=photos.gallery(job)
            removed=[p['id'] for p in view['photos'] if p['colors'].startswith('GRAY/DARK GRAY')]
            saved=photos.save(job,dict(expected_revision=0,excluded_ids=removed))
            self.assertEqual({i['raw']['색상코드'] for i in mapping.visible_items(job)},{'091','586'})
            saved=photos.save(job,dict(expected_revision=saved['revision'],excluded_ids=[p['id'] for p in view['photos']]))
            self.assertEqual(mapping.visible_items(job),[])
            photos.save(job,dict(expected_revision=saved['revision'],excluded_ids=[]));self.assertEqual(len(mapping.visible_items(job)),3)
            self.assertEqual(job.items,original)

    def test_more_than_five_kept_photos_are_in_detail_but_extras_are_five(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder);photos.gallery(job);photos.save(job,dict(expected_revision=0,excluded_ids=[]))
            for item in mapping.visible_items(job):
                raw=item['raw'];self.assertEqual(len(raw['추가이미지'].split(',')),5)
                self.assertEqual(len(BeautifulSoup(raw['상세페이지 HTML'],'html.parser').select('img')),54)

    def test_running_original_worker_can_finish_then_review_without_modifying_engine(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder);job.state='running';engine=(job.dir/'engine/old-fila.py').read_bytes()
            photos.gallery(job)
            with self.assertRaisesRegex(ValueError,'수집 완료 후'):photos.save(job,dict(expected_revision=0,excluded_ids=[]))
            job.state='completed';photos.save(job,dict(expected_revision=0,excluded_ids=[]))
            self.assertEqual((job.dir/'engine/old-fila.py').read_bytes(),engine)

    def test_unsafe_detail_tail_cannot_reintroduce_excluded_images(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder);job.items[0]['raw']['상세페이지 HTML']+='<img src="https://bad.test/shipping.jpg">'
            photos.gallery(job);photos.save(job,dict(expected_revision=0,excluded_ids=[]))
            self.assertNotIn('bad.test',str(mapping.visible_items(job)))

    def test_new_worker_snapshot_contains_and_imports_fila_image_helper(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(tasks,'HOME',Path(folder)):
            meta=json.loads((ROOT/'brands/fila_official.json').read_text('utf-8'))
            job=Job(meta,['품번'],[[fixtures.BASE]],False,selected=['main_image','detail_page'])
            self.assertIn('fila_images.py',job.engine_manifest);job.verify_engine()
            result=subprocess.run([sys.executable,'-c',"import sys; sys.path.insert(0,'brands'); import fila_official; print(fila_official.REVISION)"],cwd=job.engine_root,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr);self.assertIn('photo-tls',result.stdout)

    def test_previous_fila_failure_can_refresh_to_installed_image_fix(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_job(folder);old=job.engine_root;original=(old/'old-fila.py').read_bytes()
            job.queue[0]['status']='FAILED'
            job.prepare_rerun('retry-failed')
            self.assertEqual(job.queue[0]['status'],'WAITING');self.assertNotEqual(job.engine_root,old)
            self.assertEqual(job.crawler_hash,hashlib.sha256((ROOT/'brands/fila_official.py').read_bytes()).hexdigest())
            self.assertIn('fila_images.py',job.engine_manifest);job.verify_engine()
            result=subprocess.run([sys.executable,'-c',"import sys; sys.path.insert(0,'brands'); import fila_official; print(fila_official.REVISION)"],cwd=job.engine_root,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr);self.assertIn('photo-tls',result.stdout)
            self.assertEqual((old/'old-fila.py').read_bytes(),original)


if __name__=='__main__':unittest.main()
