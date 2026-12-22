"""Both orders of photo filtering and color mapping, with real workbook output."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup
from openpyxl import load_workbook

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app'),str(ROOT/'tests')]
import color_mapping as mapping
import photo_exclusion as photos
import tasks
from color_palette import normalize_palette
from registry import get_brand
from schema import field_for


def fixture(name='manual',selected=None):
    brand=get_brand('cindykids_eland_studio')
    job=tasks.Job(brand,['품번'],[['CITM12345']],True,selected or ['main_image','additional_images','detail_page'],name)
    colors=normalize_palette([dict(color_name='블랙',color_code='19'),dict(color_name='화이트',color_code='10')])
    headers=brand['output_headers']
    job.current_task='0'
    job.accept(dict(kind='row',sheet='결과',header=True,row=headers),{})
    for n in range(9):
        url='https://img.example/'+str(n)+'.jpg'
        values=dict(product_code='CITM12345',product_name='라운드 티셔츠',product_url='https://shop.example/p/1',
                    color='블랙,화이트',main_image=url,price=19900,
                    detail_page='<h3>상품정보고시</h3><table><tr><th>소재</th><td>면 100%</td></tr></table>')
        row=[values.get(field_for(h)) if field_for(h) in ('product_code','product_name','product_url','color',*job.selected) else None for h in headers]
        data=dict(kind='row',sheet='결과',row=row,header=False)
        if 'main_image' in job.selected:data['unmapped']=dict(colors=colors,image_url=url,detail_mode='site_shared')
        job.accept(data,{'결과':headers})
    job.current_task=None
    job.state='completed'
    job.queue[0]['status']='SUCCESS'
    job.done=1
    job.checkpoint()
    return job


class PhotoWorkflow(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for context in (patch.object(tasks,'HOME',Path(folder.name)),
                        patch('detail_information.source_text_sections',return_value={})):
            context.start()
            self.addCleanup(context.stop)
        self.job=fixture()

    def exclude(self,*numbers):
        view=photos.gallery(self.job)
        return photos.save(self.job,dict(expected_revision=view['revision'],
            excluded_ids=[view['photos'][i]['id'] for i in numbers]))

    def assign(self):
        job=self.job
        view=mapping.snapshot(job)
        group=view['groups'][0]
        ids={i['url'].rsplit('/',1)[1][0]:i['id'] for i in group['images']}
        entries=[dict(group_id=group['id'],color_id=color['id'],image_ids=[ids[n] for n in seq])
                 for color,seq in zip(group['colors'],['3214567','378'])]
        saved=mapping.save_colors(job,dict(expected_revision=view['revision'],entries=entries))
        mapping.finalize(job,dict(expected_revision=saved['revision']))

    def check_output(self):
        job=tasks.Job.load(self.job.dir)
        self.assertTrue(job.summary()['mapping_finalized'])
        rows=[row['raw'] for row in mapping.visible_items(job)]
        self.assertEqual(len(rows),2)
        book=load_workbook(job.dir/'result.xlsx',read_only=True,data_only=True)
        sheet=list(book['결과'].values)
        book.close()
        self.assertEqual(len(sheet),3)
        self.assertNotIn('img.example/3.jpg',str(sheet))
        self.assertEqual(len({r['상세페이지 HTML'] for r in rows}),1)
        kept=[p['url'] for p in photos.gallery(job)['photos'] if not p['excluded']]
        for row,values,main,extras in zip(rows,sheet[1:],'27',['14567','88888']):
            raw={field_for(h):v for h,v in row.items()}
            self.assertEqual(raw['main_image'],'https://img.example/'+main+'.jpg')
            self.assertEqual(raw['additional_images'].split(','),['https://img.example/'+n+'.jpg' for n in extras])
            self.assertEqual(values[sheet[0].index('추가이미지')],raw['additional_images'])
            self.assertNotIn('/3.jpg',raw['detail_page'])
            self.assertEqual(raw['detail_page'].count('면 100%'),1)
            self.assertEqual([n['src'] for n in BeautifulSoup(raw['detail_page'],'html.parser').select('img')],kept)
            self.assertEqual(values[sheet[0].index('상세페이지 HTML')],raw['detail_page'])

    def test_exclude_first_then_map_then_exclude_and_restore(self):
        self.assertFalse(self.exclude(0)['finalized'])
        view=mapping.snapshot(self.job)
        self.assertEqual(len(view['groups'][0]['images']),8)
        self.assertEqual(view['saved_colors'],0)
        self.assertFalse(view['finalized'])
        self.assign()
        self.assertTrue(self.exclude(0,3)['finalized'])
        self.check_output()
        self.exclude(0)
        for row in mapping.visible_items(self.job):
            self.assertTrue(row['raw']['대표이미지'].endswith('/3.jpg'))

    def test_map_first_exclusion_retains_click_order_and_shared_images(self):
        self.assign()
        self.assertTrue(self.exclude(3)['finalized'])
        self.check_output()
        saved=self.exclude(3,7,8)
        self.assertTrue(saved['finalized'])
        self.assertEqual(saved['omitted_colors'],1)
        job=tasks.Job.load(self.job.dir)
        self.assertEqual([c['color_name'] for c in mapping.snapshot(job)['groups'][0]['colors']],['블랙'])
        self.assertEqual([r['raw']['색상명'] for r in mapping.visible_items(job)],['블랙'])
        self.assertEqual(len(mapping.export_sheet(job)),2)
        self.assertEqual(len(photos.gallery(job)['photos']),9)
        self.exclude(3)
        self.check_output()

    def test_empty_before_mapping_saves_an_empty_workbook_even_with_map_next(self):
        gallery=photos.gallery(self.job)
        saved=photos.save(self.job,dict(expected_revision=gallery['revision'],map_next=True,
                                       excluded_ids=[p['id'] for p in gallery['photos']]))
        self.assertTrue(saved['finalized'])
        self.assertFalse(saved['color_mapping_required'])
        self.assertEqual(saved['omitted_products'],1)
        job=tasks.Job.load(self.job.dir)
        self.assertEqual(mapping.snapshot(job)['groups'],[])
        self.assertEqual(mapping.visible_items(job),[])
        self.assertEqual(job.summary()['count'],0)
        book=load_workbook(job.dir/'result.xlsx',read_only=True)
        self.assertEqual(len(list(book['결과'].values)),1)
        book.close()
        self.assertTrue(all(p['excluded'] for p in photos.gallery(job)['photos']))
        self.assertFalse(self.exclude()['finalized'])
        self.assertEqual(len(mapping.snapshot(self.job)['groups'][0]['images']),9)

    def test_exclude_every_mapped_photo_then_restore_without_remapping(self):
        self.assign()
        self.exclude()  # Compare two exports using the photo-review detail layout.
        before=mapping.export_sheet(self.job)
        saved=self.exclude(*range(9))
        self.assertEqual((saved['finalized'],saved['rows']),(True,0))
        self.assertEqual(mapping.visible_items(tasks.Job.load(self.job.dir)),[])
        self.assertTrue(self.exclude()['finalized'])
        self.assertEqual(mapping.export_sheet(tasks.Job.load(self.job.dir)),before)

    def test_review_replaces_custom_detail_selection_even_if_all_its_photos_are_removed(self):
        self.job.brand['mapping_detail_mode']='manual_ordered'
        group=mapping.snapshot(self.job)['groups'][0]
        mapping.save_color(self.job,dict(expected_revision=0,group_id=group['id'],
            color_id=mapping.DETAIL_OPTION_ID,image_ids=[group['images'][3]['id']]))
        self.assign()
        saved=self.exclude(3)
        self.assertTrue(saved['finalized'])
        self.assertNotIn('detail',mapping.snapshot(self.job)['groups'][0])
        for item in mapping.visible_items(self.job):
            markup=item['raw']['상세페이지 HTML']
            self.assertEqual(markup.count('<img'),8)
            self.assertNotIn('/3.jpg',markup)

    def test_empty_confirmed_color_does_not_confirm_an_unmapped_option(self):
        group=mapping.snapshot(self.job)['groups'][0]
        mapping.save_color(self.job,dict(expected_revision=0,group_id=group['id'],
            color_id=group['colors'][0]['id'],image_ids=[group['images'][0]['id']]))
        self.assertFalse(self.exclude(0)['finalized'])
        view=mapping.snapshot(self.job)
        self.assertEqual((view['saved_colors'],view['total_colors']),(0,1))
        self.assertEqual(view['groups'][0]['colors'][0]['color_name'],'화이트')
        self.assertFalse(self.exclude()['finalized'])
        self.assertEqual(mapping.snapshot(self.job)['saved_colors'],1)

    def test_finish_after_exclusion_reuses_evidence_and_validated_rows(self):
        self.exclude(0)
        job=self.job
        for item in job.items:
            item['raw']['상세페이지 HTML']='<img src="https://img.example/detail.jpg">'
        def missing(job,item):
            self.assertEqual(job._mapping_finish_progress,dict(stage='building',index=1,total=1,code='CITM12345'))
            return {}
        with patch.object(mapping,'final_items',wraps=mapping.final_items) as build, \
             patch('detail_information.image_information',return_value=[]) as image, \
             patch('detail_information.source_text_sections',side_effect=missing) as facts:
            self.assign()
            mapping.export_sheet(job)
            mapping.visible_items(job)
            self.assertEqual((build.call_count,image.call_count,facts.call_count),(1,1,1))
        self.assertIsNone(job._mapping_finish_progress)
        self.assertTrue(mapping.snapshot(job)['finalized'])

    def test_transient_windows_lock_does_not_lose_mapping(self):
        import storage
        path=self.job.dir/'color_mapping.json'
        storage.atomic_json(path,dict(revision=1,groups={}))
        replace=storage.os.replace
        locked=PermissionError('locked')
        locked.winerror=5
        def retry_once(source,target):
            if swap.call_count==1:raise locked
            return replace(source,target)
        with patch.object(storage.os,'replace',side_effect=retry_once) as swap:
            storage.atomic_json(path,dict(revision=2,groups={}))
            self.assertEqual(swap.call_count,2)
        with patch.object(storage.os,'replace',side_effect=locked),patch.object(storage.time,'sleep'):
            with self.assertRaises(PermissionError):
                storage.atomic_json(path,dict(revision=3,groups={}))
        self.assertEqual(mapping.read_state(self.job)['revision'],2)
        self.assertFalse(list(self.job.dir.glob('color_mapping.json.*.tmp')))

    def test_failed_save_retains_color_choices_and_can_retry(self):
        self.exclude(0)
        job=self.job
        def fail():
            self.assertEqual(job._mapping_finish_progress,dict(stage='saving'))
            raise OSError('workbook locked')
        with patch.object(job,'save',side_effect=fail),self.assertRaisesRegex(OSError,'workbook locked'):
            self.assign()
        self.assertIsNone(job._mapping_finish_progress)
        view=mapping.snapshot(job)
        self.assertFalse(view['finalized'])
        self.assertEqual(view['saved_colors'],2)
        self.assertEqual(len(view['groups'][0]['images']),8)
        with patch('detail_information.source_text_sections',return_value={}) as facts:
            saved=mapping.finalize(job,dict(expected_revision=view['revision']))
            self.assertEqual(facts.call_count,1)
        self.assertTrue(saved['finalized'])

    def test_pending_exclusion_is_not_a_confirmation(self):
        group=mapping.snapshot(self.job)['groups'][0]
        mapping.save_color(self.job,dict(expected_revision=0,group_id=group['id'],color_id=group['colors'][0]['id'],
                                         image_ids=[i['id'] for i in group['images'][:2]]))
        self.assertFalse(self.exclude(0)['finalized'])
        view=mapping.snapshot(self.job)
        self.assertEqual(view['saved_colors'],1)
        self.assertEqual(view['groups'][0]['images'][0]['assigned_colors'],[group['colors'][0]['id']])
        self.assertFalse(view['finalized'])

if __name__=='__main__':unittest.main()
