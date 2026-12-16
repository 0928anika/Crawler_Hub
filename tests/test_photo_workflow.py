"""Both orders of photo filtering and color mapping, with real workbook output."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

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
        for row,values,main,extras in zip(rows,sheet[1:],'27',['14567','88888']):
            raw={field_for(h):v for h,v in row.items()}
            self.assertEqual(raw['main_image'],'https://img.example/'+main+'.jpg')
            self.assertEqual(raw['additional_images'].split(','),['https://img.example/'+n+'.jpg' for n in extras])
            self.assertEqual(values[sheet[0].index('추가이미지')],raw['additional_images'])
            self.assertNotIn('/3.jpg',raw['detail_page'])
            self.assertIn('면 100%',raw['detail_page'])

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
        with self.assertRaisesRegex(ValueError,'화이트'):
            self.exclude(3,7,8)
        self.check_output()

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
