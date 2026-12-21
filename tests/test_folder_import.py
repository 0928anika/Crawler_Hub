"""Regression coverage for local photos, including real workbook and file exports."""
import io
import json
import sys
import threading
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from openpyxl import load_workbook

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import color_mapping as mapping
import folder_import as folder
import local_images
import photo_exclusion as photos
import tasks


class FolderTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(dir=local_images.fs_path(tempfile.gettempdir()))
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name.removeprefix('\\\\?\\'))
        home=patch.object(tasks,'HOME',self.home)
        home.start()
        self.addCleanup(home.stop)

    def make(self,items,split=False,size=(260,260),start=True):
        rows=[]
        data=[]
        for name,code,color,tint in items:
            source=io.BytesIO()
            Image.new('RGB',size,tint).save(source,'PNG')
            binary=source.getvalue() if tint!='black' else b'broken'
            rows.append(dict(code=code,color=color,name=name+'.png',size=len(binary)))
            data.append(binary)
        payload=json.dumps(dict(rows=rows,split=split)).encode()+b'\n'+b''.join(data)
        job=folder.receive(self.home,io.BytesIO(payload),len(payload))
        if not start:return job
        job.run()
        self.assertEqual(job.state,'completed',job.logs[-2:])
        self.assertTrue(job.summary()['mapping_finalized'])
        return job

    def test_natural_order_square_padding_and_all_detail_photos(self):
        items=[('A_BK_'+str(n),'A','BK','red' if n==1 else 'blue') for n in [10,4,3,7,6,5,2,1]]
        items.extend([('A_002_1','A','002','yellow'),('B_01','B','','green')])
        job=self.make(items,size=(200,300))
        book=load_workbook(job.dir/'result.xlsx')
        self.assertTrue(all(ws.auto_filter.ref for ws in book))
        rows={row[3]:row for row in list(book['결과'].values)[1:]}
        book.close()
        self.assertEqual(set(rows),{'A_BK.jpg','A_002.jpg','B.jpg'})
        self.assertIsNone(rows['B.jpg'][1])
        self.assertEqual(rows['A_002.jpg'][1],'002')
        location,files=local_images.export_folder(job)
        self.assertEqual(len(files),3*7)
        for row in rows.values():
            extras=row[4].split(',')
            self.assertEqual(len(extras),5)
            self.assertTrue(all('추가이미지/'+n in files for n in extras))
        with Image.open(location/'대표이미지'/'A_BK.jpg') as img:
            self.assertEqual(img.size,(1000,1000))
            self.assertGreater(min(img.getpixel((20,20))),240)
            self.assertGreater(img.getpixel((500,500))[0],240)
        with Image.open(location/'상세이미지'/'A_BK_detail.jpg') as detail:
            self.assertEqual(detail.size,(780,1170*8))
            self.assertGreater(detail.getpixel((20,50))[0],240)
            self.assertGreater(detail.getpixel((20,1200))[2],240)
        self.assertEqual(mapping.export_sheet(tasks.Job.load(job.dir)),mapping.export_sheet(job))
        self.assertFalse(any(item['missing'] for item in mapping.visible_items(job)))

    def test_exclusion_rebuild_and_am_after_reload(self):
        job=self.make([('AB12345_1','AB12345','','red'),('AB12345_2','AB12345','','blue')])
        view=photos.gallery(job)
        first=view['photos'][0]['id']
        photos.save(job,dict(expected_revision=view['revision'],excluded_ids=[first]))
        location,_=local_images.export_folder(job)
        with Image.open(location/'대표이미지'/'AB12345.jpg') as img:
            self.assertGreater(img.getpixel((500,500))[2],240)
        with Image.open(location/'상세이미지'/'AB12345_detail.jpg') as detail:
            self.assertEqual(detail.size,(780,780))
        job=tasks.Job.load(job.dir)
        view=mapping.import_am(job,dict(text='AB12345 BK',expected_revision=mapping.snapshot(job)['revision']))
        group=view['groups'][0]
        view=mapping.save_color(job,dict(expected_revision=view['revision'],group_id=group['id'],
            color_id=group['colors'][0]['id'],image_ids=[group['images'][0]['id']]))
        mapping.finalize(job,dict(expected_revision=view['revision']))
        self.assertEqual(mapping.export_sheet(job)[1][1],'BK')
        self.assertIn('상세이미지/AB12345_BK_detail.jpg',local_images.export_folder(job)[1])

    def test_split_and_bad_input_do_not_discard_valid_images(self):
        job=self.make([('S_'+str(n),'S','01',tint) for n,tint in enumerate(['red','black','blue','yellow'])],
                      split=True,size=(260,800))
        location,_=local_images.export_folder(job)
        names=mapping.export_sheet(job)[1][-1].split(',')
        self.assertEqual(names,['S_01_detail_01.jpg','S_01_detail_02.jpg'])
        self.assertTrue(any('S_1.png' in line['text'] for line in job.logs))
        resumed=tasks.Job.load(job.dir)
        item=mapping.visible_items(resumed)[0]
        item['html']=''
        previews,_=folder.review_detail(resumed,item)
        self.assertEqual([p['filename'] for p in previews],names)
        self.assertTrue(all('/image?path=images/exports/' in p['url'].replace('%2F','/') for p in previews))
        self.assertEqual(mapping.visible_items(job)[0]['html'].count('<img'),2)
        for name in names:
            path=location/'상세이미지'/name
            self.assertLessEqual(path.stat().st_size,folder.DETAIL_BYTES)
            with Image.open(path) as img:
                self.assertEqual(img.width,780)
                self.assertLessEqual(img.height,5000)

    def test_edit_during_automatic_export_never_overwrites_exclusions(self):
        job=self.make([('A1_1','A1','','red'),('A1_2','A1','','blue')],start=False)
        entered=threading.Event()
        actual=folder.merge
        def wait_for_edit(paths,split,advance=None):
            entered.set()
            if not job.folder_yield.wait(8):raise RuntimeError('edit request timeout')
            yield from actual(paths,split,advance)
        with patch.object(folder,'merge',wait_for_edit):
            job.thread=threading.Thread(target=job.run,daemon=True)
            job.thread.start()
            self.assertTrue(entered.wait(6))
            summary=job.summary()
            self.assertEqual(summary['state'],'saving')
            self.assertTrue(summary['folder_editable'] and summary['color_mapping_required'])
            self.assertIsNone(job.ended)
            self.assertIn('병합',summary['stage'])
            view=photos.gallery(job)
            self.assertFalse(job.folder_yield.is_set())
            data=dict(expected_revision=view['revision'],excluded_ids=[view['photos'][0]['id']])
            folder.before_edit(job,data)
            self.assertFalse(job.thread.is_alive())
        self.assertFalse(job.summary()['mapping_finalized'])
        result=photos.save(job,data)
        self.assertTrue(result['finalized'])
        root,_=local_images.export_folder(job)
        with Image.open(root/'상세이미지'/'A1_detail.jpg') as img:
            self.assertEqual(img.size,(780,780))
            self.assertGreater(img.getpixel((100,100))[2],245)
        self.assertEqual(len(photos.gallery(job)['photos']),2)

    def test_automatic_export_does_not_invalidate_an_open_editor(self):
        job=self.make([('AB_01','AB','','red')],start=False)
        revision=mapping.read_state(job)['revision']
        job.run()
        self.assertEqual(mapping.snapshot(job)['revision'],revision)
        self.assertTrue(photos.save(job,dict(expected_revision=revision,excluded_ids=[]))['finalized'])

    def test_large_jpg_preserves_width_and_all_rows(self):
        canvas=Image.effect_noise((780,9000),100).convert('RGB')
        data=list(folder.encode_panel(canvas,[3000,6000,9000]))
        self.assertTrue(all(len(raw)<=3_000_000 for raw in data))
        shapes=[Image.open(io.BytesIO(raw)).size for raw in data]
        self.assertEqual(sum(h for _,h in shapes),9000)
        self.assertEqual({w for w,_ in shapes},{780})

    def test_reject_invalid_input_before_writing(self):
        for change in [dict(code='..'),dict(name='../outside.jpg'),dict(color='A/B'),dict(size=-1),dict(size=17)]:
            row=dict(code='S',name='S.jpg',size=1)
            row.update(change)
            with self.assertRaises(ValueError):folder.manifest(json.dumps(dict(rows=[row])).encode()+b'\n',1)


if __name__=='__main__':unittest.main()
