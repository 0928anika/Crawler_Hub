import copy
import hashlib
import io
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bs4 import BeautifulSoup
from openpyxl import Workbook,load_workbook
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import polhamkids_official as c
import color_mapping as mapping
import photo_exclusion as photos
from crawler_sdk import CrawlContext
from schema import preview


class PolhamKidsPhotoReviewTests(unittest.TestCase):
    def setUp(self):
        import detail_information as info
        image_patch=patch.object(info,'image_information',side_effect=lambda job,url,hint='': [dict(kind=info.kind(hint),url=url)] if info.kind(hint) and len(url)<=200 else [])
        image_patch.start();self.addCleanup(image_patch.stop)
        self.meta=json.loads((ROOT/'brands/polhamkids_official.json').read_text('utf-8'))
        original=json.loads((ROOT/'tests/fixtures/polhamkids/PKF4DP2016DIN.json').read_text('utf-8'))
        self.products={}
        for code,name in [('DIN','다크 인디고'),('MIN','미디엄 인디고')]:
            data=json.loads(json.dumps(original,ensure_ascii=False).replace('PKF4DP2016DIN','PKF4DP2016'+code).replace('DIN(다크 인디고)',code+'('+name+')'))
            goods=data['goods'];goods['god'].update(colorCd=code,colorNm=name)
            goods['colorList']=[dict(god=dict(dsgnGrpNo='PKF4DP2016',godNo='PKF4DP2016'+other)) for other in ('DIN','MIN')]
            goods['god']['godDetailCont']='<img src="/goods/PKF4DP/PKF4DP2016'+code+'_BODY.jpg">'
            self.products['PKF4DP2016'+code]=data

    def job(self,folder,selected=None):
        folder=Path(folder);selected=selected or ['main_image','additional_images','detail_page','size']
        events=[]
        ctx=CrawlContext('unused',folder/'raw.xlsx',0,selected,self.meta['output_headers'],lambda:None,
                         lambda kind,**data:events.append((kind,data)),input_item={'품번':'PKF4DP2016'},mapping_mode='manual')
        def fetch(ctx,path,params=None):
            url=c.SITE+path
            return '<meta property="og:url" content="'+url+'">',url
        def checked(ctx,url,cache,detail=False):
            # Real file validation, independent pixels for each fixture URL.
            if (url,detail) not in cache:
                color=tuple(hashlib.sha256(url.encode()).digest()[:3]);stream=io.BytesIO()
                Image.new('RGB',(1000,1200),color).save(stream,format='JPEG')
                cache[(url,detail)]=dict(status='accessible',data=stream.getvalue(),reasons=[])
            return cache[(url,detail)]
        with patch.object(c,'search',return_value=['PKF4DP2016DIN']),patch.object(c,'api',side_effect=lambda ctx,path,params:self.products[params['godNo']]),patch.object(c,'fetch',side_effect=fetch),patch.object(c,'checked',side_effect=checked):
            c.crawl(ctx);ctx.finish()
        items=[]
        for kind,event in events:
            if kind!='row' or event.get('header'):continue
            entry=preview(ctx.headers,event['row'],selected)
            entry.update(id=str(len(items)),index=len(items),task_id='0',raw=dict(zip(ctx.headers,event['row'])))
            if event.get('unmapped'):entry['unmapped']=event['unmapped']
            items.append(entry)
        job=SimpleNamespace(brand=self.meta,items=items,selected=selected,queue=[dict(id='0',status='SUCCESS',code='PKF4DP2016')],
                            dir=folder,state='completed',data_lock=threading.RLock(),save_lock=threading.RLock(),checkpoint=lambda:None)
        def save():
            book=Workbook()
            for row in mapping.export_sheet(job):book.active.append(row)
            book.save(folder/'result.xlsx');book.close()
        job.save=save
        return job

    def test_registration_uses_existing_trash_and_color_specific_tails(self):
        for key,value in dict(mapping_mode='manual',hybrid_mapping=True,photo_exclusion=True,mapping_detail_mode='selected_images_with_tail',mapping_tail_scope='color',mapping_image_order='source',additional_image_count=5).items():
            self.assertEqual(self.meta[key],value)
        self.assertEqual(self.meta['code_hash'],hashlib.sha256((ROOT/'brands/polhamkids_official.py').read_bytes()).hexdigest())

    def test_all_gallery_and_body_photos_visible_and_trash_rebuilds_every_output(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.job(folder);original=copy.deepcopy(job.items);view=photos.gallery(job)
            self.assertEqual(len(view['photos']),24)
            self.assertTrue(all(not photo['excluded'] and photo['mapped'] for photo in view['photos']))
            for ending in ('DIN_1.jpg','MIN_1.jpg','DIN_BODY.jpg','MIN_BODY.jpg'):
                self.assertTrue(any(photo['url'].endswith(ending) for photo in view['photos']))
            removed=[photo['id'] for photo in view['photos'] if photo['url'].endswith('_M.jpg')]
            saved=photos.save(job,dict(expected_revision=0,excluded_ids=removed))
            self.assertEqual(saved['rows'],2)
            for row in mapping.visible_items(job):
                raw=row['raw'];code=raw['색상코드'];body=raw['상세페이지 HTML']
                self.assertNotIn('_M.jpg',str(raw));self.assertTrue(raw['대표이미지'].endswith(code+'_2.jpg'))
                extras=raw['추가이미지'].split(',');self.assertEqual(len(extras),5)
                self.assertEqual([url.rsplit('_',1)[-1] for url in extras],['3.jpg','4.jpg','5.jpg','6.jpg','7.jpg'])
                self.assertNotIn(code+'_BODY.jpg',raw['추가이미지']);self.assertIn(code+'_BODY.jpg',body)
                doc=BeautifulSoup(body,'html.parser');urls=[node['src'] for node in doc.select('img')]
                self.assertEqual(len(urls),12)  # eleven kept product photos, then measurement diagram
                self.assertTrue(all('PKF4DP2016'+code in url for url in urls[:-1]));self.assertTrue(urls[-1].endswith('/realsize/pants.jpg'))
                self.assertEqual(len(doc.select('table')),2);self.assertLess(body.index('사이즈 정보'),body.index('상품정보고시'))  # A measurement diagram does not replace the actual size table.
                other='MIN' if code=='DIN' else 'DIN';self.assertNotIn(other+'(',doc.get_text(' ',strip=True))
                self.assertEqual(raw['사이즈'],'120,130,140,150,160,170')
            group=mapping.snapshot(job)['groups'][0]
            self.assertNotIn('_M.jpg',mapping.detail_preview(job,group['id'])['html'])
            book=load_workbook(Path(folder)/'result.xlsx',read_only=True,data_only=True)
            sheet=list(book.active.values);book.close();self.assertEqual(len(sheet),3)
            for values in sheet[1:]:
                row=dict(zip(sheet[0],values));self.assertEqual(len(row['추가이미지'].split(',')),5);self.assertNotIn('_M.jpg',str(row))
            self.assertEqual(job.items,original)
            photos.save(job,dict(expected_revision=saved['revision'],excluded_ids=[]))
            self.assertTrue(all('_M.jpg' in row['raw']['상세페이지 HTML'] for row in mapping.visible_items(job)))
            self.assertEqual(job.items,original)

    def test_one_kept_photo_fills_five_extras_without_reintroducing_trash(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.job(folder);view=photos.gallery(job)
            removed=[photo['id'] for photo in view['photos'] if not photo['url'].endswith('_2.jpg')]
            photos.save(job,dict(expected_revision=0,excluded_ids=removed))
            for row in mapping.visible_items(job):
                raw=row['raw'];self.assertEqual(raw['추가이미지'].split(','),[raw['대표이미지']]*5)
                urls=[node['src'] for node in BeautifulSoup(raw['상세페이지 HTML'],'html.parser').select('img')]
                self.assertEqual(urls[0],raw['대표이미지']);self.assertEqual(len(urls),2)

    def test_removing_whole_color_or_all_photos_omits_rows_and_can_restore(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.job(folder);view=photos.gallery(job)
            removed=[photo['id'] for photo in view['photos'] if 'PKF4DP2016DIN' in photo['url']]
            saved=photos.save(job,dict(expected_revision=0,excluded_ids=removed))
            rows=mapping.visible_items(job);self.assertEqual(len(rows),1);self.assertEqual(rows[0]['raw']['색상코드'],'MIN')
            for field in ('대표이미지','추가이미지','상세페이지 HTML'):
                self.assertFalse('PKF4DP2016DIN' in rows[0]['raw'][field],field)
            saved=photos.save(job,dict(expected_revision=saved['revision'],excluded_ids=[photo['id'] for photo in view['photos']]))
            self.assertEqual(mapping.visible_items(job),[]);self.assertEqual(len(mapping.export_sheet(job)),1)
            photos.save(job,dict(expected_revision=saved['revision'],excluded_ids=[]))
            self.assertEqual(len(mapping.visible_items(job)),2)

    def test_additional_only_output_still_has_exactly_five_slots(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.job(folder,['additional_images','detail_page']);photos.save(job,dict(expected_revision=0,excluded_ids=[]))
            for row in mapping.visible_items(job):
                self.assertNotIn('대표이미지',row['raw']);self.assertEqual(len(row['raw']['추가이미지'].split(',')),5)

    def test_metadata_only_stays_automatic_and_does_not_fetch_photos(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(c,'review_photo_urls') as urls:
            job=self.job(folder,['size'])
        urls.assert_not_called();self.assertEqual(len(job.items),2);self.assertTrue(all(not row.get('unmapped') for row in job.items))

    def test_detail_only_requires_photo_review_instead_of_preserving_model_body(self):
        ctx=SimpleNamespace(product_code='PKF4DP2016',enabled=lambda key:key=='detail_page',fail_item=lambda message:None)
        with patch.object(c,'search') as search:
            with self.assertRaisesRegex(ValueError,'대표이미지 또는 추가이미지'):c.crawl(ctx)
        search.assert_not_called()


if __name__=='__main__':unittest.main()
