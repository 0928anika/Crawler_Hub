"""SDK -> manual color selection -> trash -> detail preview and Excel export."""
import copy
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

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import tandy_naver_official as c
import color_mapping as mapping
import photo_exclusion as photos
from crawler_sdk import CrawlContext
from schema import preview

FIXTURE=ROOT/'tests/fixtures/tandy_naver'
CODE='HA18001'
NUMBER='4856118807'


class TandyPhotoReviewTests(unittest.TestCase):
    def setUp(self):
        import detail_information as info
        image_patch=patch.object(info,'image_information',side_effect=lambda job,url,hint='': [dict(kind=info.kind(hint),url=url)] if info.kind(hint) and len(url)<=200 else [])
        image_patch.start();self.addCleanup(image_patch.stop)
        self.meta=json.loads((ROOT/'brands/tandy_naver_official.json').read_text('utf-8'))
        self.product=json.loads((FIXTURE/(NUMBER+'-product.json')).read_text('utf-8'))
        self.source=(FIXTURE/(NUMBER+'-body.html')).read_text('utf-8')
        self.candidates=json.loads((FIXTURE/(NUMBER+'-photos.json')).read_text('utf-8'))['photos']

    def job(self,folder,selected=None,single=False):
        folder=Path(folder);selected=selected or ['main_image','additional_images','detail_page','size','price']
        product=copy.deepcopy(self.product)
        if single:product['optionCombinations']=[row for row in product['optionCombinations'] if row['optionName1'].startswith('블랙')]
        events=[]
        ctx=CrawlContext('unused',folder/'raw.xlsx',0,selected,self.meta['output_headers'],lambda:None,
                         lambda kind,**data:events.append((kind,data)),input_item={'품번':CODE},mapping_mode='manual')
        with patch.object(c,'broker_collect',return_value=[dict(product=product,source=self.source)]),patch.object(c,'collect_photos',return_value=copy.deepcopy(self.candidates)):
            c.crawl(ctx);ctx.finish()
        items=[]
        for kind,event in events:
            if kind!='row' or event.get('header'):continue
            entry=preview(ctx.headers,event['row'],selected)
            entry.update(id=str(len(items)),index=len(items),task_id='0',raw=dict(zip(ctx.headers,event['row'])))
            if event.get('unmapped'):entry['unmapped']=event['unmapped']
            items.append(entry)
        job=SimpleNamespace(brand=self.meta,items=items,selected=selected,queue=[dict(id='0',status='SUCCESS',code=CODE)],
                            dir=folder,state='completed',data_lock=threading.RLock(),save_lock=threading.RLock(),checkpoint=lambda:None)
        def save():
            book=Workbook()
            for row in mapping.export_sheet(job):book.active.append(row)
            book.save(folder/'result.xlsx');book.close()
        job.save=save
        return job

    def assign(self,job,first_count=5):
        view=mapping.snapshot(job);group=view['groups'][0]
        # Explicit simulated user choices, not a crawler color inference.
        for color,images in zip(group['colors'],[group['images'][:first_count],group['images'][first_count:]]):
            view=mapping.save_color(job,dict(expected_revision=view['revision'],group_id=group['id'],color_id=color['id'],image_ids=[image['id'] for image in images]))
        return photos.gallery(job)

    def body_urls(self,raw):
        return [node['src'] for node in BeautifulSoup(raw['상세페이지 HTML'],'html.parser').select('img')]

    def test_unmapped_photos_are_visible_but_never_guessed_as_a_color(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.job(folder);view=photos.gallery(job)
            self.assertEqual(len(view['photos']),9);self.assertTrue(all(not p['mapped'] for p in view['photos']))
            self.assertFalse(any(p['excluded'] for p in view['photos']))
            saved=photos.save(job,dict(expected_revision=view['revision'],excluded_ids=[view['photos'][0]['id']]))
            self.assertFalse(saved['finalized'])
            group=mapping.snapshot(job)['groups'][0]
            self.assertEqual(len(group['images']),8)
            self.assertFalse(any(i['assigned_colors'] for i in group['images']))
            self.assertTrue(all('<img' not in row['raw']['상세페이지 HTML'] for row in job.items))

    def test_excluded_photo_never_returns_in_main_extras_detail_preview_or_excel(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.job(folder);original=copy.deepcopy(job.items);view=self.assign(job)
            self.assertTrue(all(photo['mapped'] and not photo['excluded'] for photo in view['photos']))
            excluded=[view['photos'][0],view['photos'][-1]]
            saved=photos.save(job,dict(expected_revision=view['revision'],excluded_ids=[photo['id'] for photo in excluded]))
            rows=mapping.visible_items(job);self.assertEqual(len(rows),2)
            by_url={photo['url']:photo for photo in photos.gallery(job)['photos']}
            for row in rows:
                raw=row['raw'];body=self.body_urls(raw);self.assertEqual(len(raw['추가이미지'].split(',')),5)
                self.assertIn(raw['대표이미지'],body);self.assertTrue(all(url in by_url and not by_url[url]['excluded'] for url in body))
                self.assertTrue(all(url in body for url in raw['추가이미지'].split(',')))
                for photo in excluded:self.assertNotIn(photo['url'],str(raw))
                self.assertTrue(all(len(url)<=200 for url in body))
                for token in ('배송','반품','상세정보 확인','상세페이지 참조','***','A/S'):self.assertNotIn(token,raw['상세페이지 HTML'])
                self.assertEqual(len(BeautifulSoup(raw['상세페이지 HTML'],'html.parser').select('table')),1)
            self.assertEqual(len({row['raw']['상세페이지 HTML'] for row in rows}),1)
            self.assertEqual(self.body_urls(rows[0]['raw']),[url for url,p in by_url.items() if not p['excluded']])
            group=mapping.snapshot(job)['groups'][0];detail=mapping.detail_preview(job,group['id'])['html']
            for photo in excluded:self.assertNotIn(photo['url'],self.body_urls({'상세페이지 HTML':detail}))
            original_body=[node['src'] for node in BeautifulSoup(self.source,'html.parser').select('img')]
            self.assertFalse(set(original_body)&set(self.body_urls(rows[0]['raw'])))
            book=load_workbook(Path(folder)/'result.xlsx',read_only=True,data_only=True);sheet=list(book.active.values);book.close()
            self.assertEqual(len(sheet),3)
            for values in sheet[1:]:
                raw=dict(zip(sheet[0],values));self.assertEqual(len(raw['추가이미지'].split(',')),5)
                for photo in excluded:self.assertNotIn(photo['url'],str(raw))
            self.assertEqual(job.items,original)
            photos.save(job,dict(expected_revision=saved['revision'],excluded_ids=[]))
            restored=mapping.visible_items(job)
            for photo in excluded:self.assertTrue(any(photo['url'] in self.body_urls(row['raw']) for row in restored))
            self.assertEqual(job.items,original)

    def test_one_kept_photo_fills_five_extras_and_all_excluded_omits_sku(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.job(folder);view=self.assign(job);kept=view['photos'][1]
            saved=photos.save(job,dict(expected_revision=view['revision'],excluded_ids=[photo['id'] for photo in view['photos'] if photo['id']!=kept['id']]))
            rows=mapping.visible_items(job);self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]['raw']['대표이미지'],kept['url']);self.assertEqual(rows[0]['raw']['추가이미지'].split(','),[kept['url']]*5)
            self.assertEqual(self.body_urls(rows[0]['raw']),[kept['url']])
            saved=photos.save(job,dict(expected_revision=saved['revision'],excluded_ids=[photo['id'] for photo in view['photos']]))
            self.assertEqual(mapping.visible_items(job),[]);self.assertEqual(len(mapping.export_sheet(job)),1)
            photos.save(job,dict(expected_revision=saved['revision'],excluded_ids=[]));self.assertEqual(len(mapping.visible_items(job)),2)

    def test_more_than_five_extras_stay_in_detail_but_not_extra_slots(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.job(folder);view=self.assign(job,first_count=7)
            photos.save(job,dict(expected_revision=view['revision'],excluded_ids=[]))
            raw=mapping.visible_items(job)[0]['raw'];body=self.body_urls(raw)
            self.assertEqual(body,[p['url'] for p in view['photos']]);self.assertEqual(raw['추가이미지'].split(','),body[1:6]);self.assertNotIn(body[-1],raw['추가이미지'])

    def test_single_color_uses_photo_review_without_manual_color_choice(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.job(folder,single=True);view=photos.gallery(job)
            self.assertTrue(all(photo['mapped'] for photo in view['photos']))
            photos.save(job,dict(expected_revision=view['revision'],excluded_ids=[]))
            self.assertEqual(len(mapping.visible_items(job)),1);self.assertEqual(len(self.body_urls(mapping.visible_items(job)[0]['raw'])),9)

    def test_additional_only_output_also_has_five_and_kept_only_detail(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.job(folder,['additional_images','detail_page']);view=self.assign(job)
            photos.save(job,dict(expected_revision=view['revision'],excluded_ids=[view['photos'][0]['id']]))
            for row in mapping.visible_items(job):
                raw=row['raw'];self.assertNotIn('대표이미지',raw);self.assertEqual(len(raw['추가이미지'].split(',')),5)
                self.assertNotIn(view['photos'][0]['url'],raw['상세페이지 HTML'])


if __name__=='__main__':unittest.main()
