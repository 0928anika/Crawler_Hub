import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app'),str(ROOT/'tests')]
import test_brentwood_photo_review as legacy
import color_mapping as mapping
import photo_exclusion as photos
import local_images
from tasks import Job
from openpyxl import load_workbook


class PhotoExtraSlotTests(unittest.TestCase):
    def old_eight_extra_job(self,folder):
        job=legacy.BrentwoodPhotoReviewTests().old_job(folder)
        path=job.dir/'results.jsonl';events=[json.loads(line) for line in path.read_text('utf-8').splitlines()]
        headers=job.brand['output_headers'];index=headers.index('추가이미지');color_index=headers.index('색상코드')
        for event in events:
            if event.get('kind')=='row' and not event.get('header'):
                code=event['row'][color_index]
                event['row'][index]=','.join('https://img.kolonmall.com/'+code+'-extra-'+str(i)+'.jpg' for i in range(8))
        path.write_text(''.join(json.dumps(event,ensure_ascii=False)+'\n' for event in events),'utf-8')
        data=json.loads((job.dir/'progress.json').read_text('utf-8'))
        data['brand_metadata'].update(additional_image_count=9,export_all_additional_images=True)
        (job.dir/'progress.json').write_text(json.dumps(data,ensure_ascii=False),'utf-8')
        return Job.load(job.dir)

    def check_sheet(self,job):
        book=load_workbook(job.dir/'result.xlsx',read_only=True,data_only=True)
        rows=list(book['결과'].values);book.close();column=rows[0].index('추가이미지')
        self.assertEqual(len(rows),3)
        for row in rows[1:]:self.assertEqual(len(row[column].split(',')),5)

    def test_old_eight_slot_results_download_as_five_before_any_photo_review(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_eight_extra_job(folder);original=copy.deepcopy(job.items);journal=(job.dir/'results.jsonl').read_bytes()
            job.save();self.check_sheet(job)
            self.assertEqual(job.items,original);self.assertEqual((job.dir/'results.jsonl').read_bytes(),journal)
            reopened=Job.load(job.dir);reopened.save();self.check_sheet(reopened)

    def test_existing_cached_preview_rows_cannot_keep_eight_slots(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_eight_extra_job(folder);original=copy.deepcopy(job.items)
            job._mapping_result_cache=(mapping.view_stamp(job),copy.deepcopy(job.items))
            for row in mapping.visible_items(job):
                self.assertEqual(len(row['raw']['추가이미지'].split(',')),5)
                self.assertEqual(len(row['additional_images']),5);self.assertEqual(len(row['additional_slots']),5)
                self.assertEqual(len(row['normalized']['additional_images'].split(',')),5)
            self.assertEqual(job.items,original)

    def test_giordano_automatic_rows_and_export_all_flags_also_stop_at_five(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_eight_extra_job(folder)
            job.brand.update(id='giordano_official',mapping_mode='manual',hybrid_mapping=True,photo_exclusion=True)
            job.save();self.check_sheet(job)
            for row in mapping.visible_items(job):self.assertEqual(len(row['raw']['추가이미지'].split(',')),5)

    def test_automatic_export_without_mapping_also_has_a_final_five_slot_guard(self):
        with tempfile.TemporaryDirectory() as folder:
            job=self.old_eight_extra_job(folder)
            job.brand.update(id='saved_photo_review_job',mapping_mode='automatic',photo_exclusion=True)
            self.assertTrue(mapping.is_manual(job))  # All image jobs now support photo review.
            job.save();self.check_sheet(job)

    def test_photo_review_file_exports_use_five_even_with_old_nine_slot_metadata(self):
        job=SimpleNamespace(brand=dict(id='giordano_official',mapping_mode='manual',photo_exclusion=True,image_mode='local',additional_image_count=9))
        self.assertEqual(local_images.additional_count(job),5)
        job.brand['photo_exclusion']=False
        self.assertEqual(local_images.additional_count(job),9)

    def test_export_guard_pads_missing_extras_and_preserves_existing_order(self):
        job=SimpleNamespace(brand=dict(id='brentwood_official',mapping_mode='automatic'),selected=['main_image','additional_images'])
        headers=['품번','대표이미지','추가이미지','상세페이지 HTML']
        main='https://img.kolonmall.com/main.jpg';front='https://img.kolonmall.com/front.jpg';back='https://img.kolonmall.com/back.jpg'
        for original,expected in (('',[main]*5),(front,[front]*5),(front+','+back,[front]+[back]*4)):
            with self.subTest(original=original):
                row=['CODE',main,original,'<div>unchanged detail</div>'];before=copy.deepcopy(row)
                output=photos.limit_row(job,headers,row)
                self.assertEqual(output[2].split(','),expected);self.assertEqual(output[3],row[3]);self.assertEqual(row,before)


if __name__=='__main__':unittest.main()
