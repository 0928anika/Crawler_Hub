import copy
import hashlib
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import giordano_official as c
import color_mapping as mapping
import photo_exclusion as photos
from crawler_sdk import CrawlContext
from schema import preview
from openpyxl import Workbook,load_workbook


class GiordanoPhotoReviewTests(unittest.TestCase):
    def setUp(self):
        import detail_information as info
        image_patch=patch.object(info,'image_information',side_effect=lambda job,url,hint='': [dict(kind=info.kind(hint),url=url)] if info.kind(hint) and len(url)<=200 else [])
        image_patch.start();self.addCleanup(image_patch.stop)
        self.meta=json.loads((ROOT/'brands/giordano_official.json').read_text('utf-8'))
        self.doc=c.parse((ROOT/'tests/fixtures/giordano/05586901.html').read_text('utf-8'))

    def job(self,folder,selected=None):
        folder=Path(folder)
        selected=selected or ['main_image','additional_images','detail_page']
        events=[]
        ctx=CrawlContext('unused',folder/'raw.xlsx',0,selected,self.meta['output_headers'],lambda:None,lambda kind,**data:events.append((kind,data)),input_item={'품번':'05586901'},mapping_mode='manual')
        options=c.colors(self.doc,'05586901')[:2]
        def urls(ctx,doc,option_id):
            return [c.SITE+'/_data/attach/'+option_id+'-'+role+'.jpg' for role in ('model','front','back','detail1','detail2','detail3','detail4')]
        def accepted(ctx,urls,*args):return [dict(url=url) for url in urls]
        tail='<div><img src="'+c.SITE+'/_gio_on/2026/05586901size.jpg"><img src="'+c.SITE+'/_gio_on/2026/05586901info.jpg"></div>'
        with patch.object(c,'colors',return_value=options),patch.object(c,'gallery_urls',side_effect=urls),patch.object(c,'gallery_candidates',side_effect=accepted),patch.object(c,'prefetch'),patch.object(c,'detail',return_value=tail):
            self.assertFalse(c.collect(ctx,self.doc,c.SITE+'/shop/detail.php?pno=verified','05586901',None,set(),{}))
            ctx.finish()
        items=[]
        for kind,event in events:
            if kind!='row' or event.get('header'):continue
            entry=preview(ctx.headers,event['row'],selected)
            entry.update(id=str(len(items)),index=len(items),task_id='0',unmapped=event['unmapped'],raw=dict(zip(ctx.headers,event['row'])))
            items.append(entry)
        job=SimpleNamespace(brand=self.meta,items=items,selected=selected,queue=[dict(id='0',status='SUCCESS',code='05586901')],dir=folder,state='completed',data_lock=threading.RLock(),save_lock=threading.RLock(),checkpoint=lambda:None)
        def save():
            book=Workbook()
            for row in mapping.export_sheet(job):book.active.append(row)
            book.save(folder/'result.xlsx')
        job.save=save
        return job

    def test_metadata_enables_existing_trash_with_color_specific_gallery_details(self):
        for key,value in dict(mapping_mode='manual',photo_exclusion=True,mapping_detail_mode='selected_images_with_tail',mapping_tail_scope='color',mapping_image_order='source').items():
            self.assertEqual(self.meta[key],value)
        self.assertEqual(self.meta['code_hash'],hashlib.sha256((ROOT/'brands/giordano_official.py').read_bytes()).hexdigest())

    def test_trash_removes_models_from_main_extras_detail_preview_and_excel_then_restores(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.job(folder);original=copy.deepcopy(job.items);view=photos.gallery(job)
            self.assertTrue(photos.enabled(job));self.assertEqual(len(view['photos']),14)
            removed=[photo['id'] for photo in view['photos'] if '-model.jpg' in photo['url']]
            saved=photos.save(job,dict(expected_revision=0,excluded_ids=removed))
            self.assertEqual(saved['rows'],2)
            rows=mapping.visible_items(job)
            for row in rows:
                raw=row['raw'];markup=raw['상세페이지 HTML'];urls=[img['src'] for img in c.parse(markup).select('img')]
                self.assertNotIn('-model.jpg',str(raw));self.assertTrue(raw['대표이미지'].endswith('-front.jpg'))
                self.assertEqual(len(urls),8)  # all six kept photos, then size and notice
                self.assertTrue(urls[5].endswith('-detail4.jpg'));self.assertTrue(urls[-2].endswith('size.jpg'));self.assertTrue(urls[-1].endswith('info.jpg'))
                option=next(option for option in c.colors(self.doc,'05586901') if option['color_code']==raw['색상코드'])
                self.assertTrue(all('/'+option['option_id']+'-' in url for url in urls[:-2]))
            group=mapping.snapshot(job)['groups'][0]
            self.assertNotIn('-model.jpg',mapping.detail_preview(job,group['id'])['html'])
            book=load_workbook(Path(folder)/'result.xlsx',read_only=True,data_only=True)
            saved_rows=list(book.active.values);book.close()
            self.assertEqual(len(saved_rows),3);self.assertNotIn('-model.jpg',str(saved_rows))
            self.assertEqual(job.items,original)
            photos.save(job,dict(expected_revision=saved['revision'],excluded_ids=[]))
            self.assertTrue(all('-model.jpg' in row['raw']['상세페이지 HTML'] for row in mapping.visible_items(job)))
            self.assertEqual(job.items,original)

    def test_removing_a_whole_color_does_not_pull_its_photos_into_other_colors(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.job(folder);view=photos.gallery(job)
            prefix=c.colors(self.doc,'05586901')[0]['option_id']+'-'
            removed=[photo['id'] for photo in view['photos'] if prefix in photo['url']]
            self.assertEqual(len(removed),7)
            photos.save(job,dict(expected_revision=0,excluded_ids=removed))
            rows=mapping.visible_items(job)
            self.assertEqual(len(rows),1);self.assertNotIn(prefix,str(rows[0]['raw']))

    def test_metadata_only_stays_automatic_without_photo_requests(self):
        with tempfile.TemporaryDirectory() as folder:
            events=[];ctx=CrawlContext('unused',Path(folder)/'result.xlsx',0,['price'],self.meta['output_headers'],lambda:None,lambda kind,**data:events.append((kind,data)),input_item={'품번':'05586901'},mapping_mode='manual')
            with patch.object(c,'gallery_urls') as gallery,patch.object(c,'detail_urls') as tail:
                self.assertFalse(c.collect(ctx,self.doc,c.SITE+'/shop/detail.php?pno=verified','05586901',None,set(),{}));ctx.finish()
            gallery.assert_not_called();tail.assert_not_called()
            self.assertEqual(len([data for kind,data in events if kind=='row' and not data.get('header')]),6)


if __name__=='__main__':unittest.main()
