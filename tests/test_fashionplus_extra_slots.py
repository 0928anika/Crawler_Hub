import copy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands'), str(ROOT / 'tests')]
import color_mapping as mapping
import fashionplus_item as crawler
import local_images
import photo_exclusion
import test_fashionplus_item as legacy
import test_photo_extra_slots as old_results
from tasks import Job


class FashionplusExtraSlotTests(unittest.TestCase):
    def old_job(self, folder):
        job = old_results.PhotoExtraSlotTests().old_eight_extra_job(folder)
        job.brand.update(id='fashionplus_item', mapping_mode='manual', hybrid_mapping=True,
                         photo_exclusion=False, additional_image_count=9, export_all_additional_images=True)
        return job

    def assert_five_in_excel(self, job):
        book = load_workbook(job.dir / 'result.xlsx', read_only=True, data_only=True)
        rows = list(book['결과'].values)
        book.close()
        column = rows[0].index('추가이미지')
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(len(row[column].split(',')) == 5 for row in rows[1:]))

    def test_old_single_color_mapping_pads_or_truncates_but_keeps_every_candidate(self):
        from test_fashionplus_single_mapping import legacy_job
        for count in (1, 2, 3, 10):
            with self.subTest(source_photos=count), tempfile.TemporaryDirectory() as folder:
                photos = ['https://images.example/' + str(i) + '.jpg' for i in range(count)]
                job = legacy_job(folder, count=count)
                view = mapping.snapshot(job)
                group = view['groups'][0]
                view = mapping.save_color(job, dict(group_id=group['id'], color_id=group['colors'][0]['id'], image_ids=[image['id'] for image in group['images']], expected_revision=view['revision']))
                mapping.finalize(job, dict(expected_revision=view['revision']))
                sheet = mapping.export_sheet(job)
                row = dict(zip(sheet[0], sheet[1]))
                extras = row['추가이미지'].split(',')
                self.assertEqual(len(extras), 5)
                self.assertEqual(row['대표이미지'], photos[0])
                self.assertEqual(row['전체 상품사진'].splitlines(), photos)
                self.assertTrue(set(extras).issubset(photos[1:] or photos))
                if count == 10:
                    self.assertEqual(extras, photos[1:6])
                if count == 1:
                    self.assertEqual(extras, photos * 5)

    def test_old_eight_slot_job_exports_five_without_changing_source_rows(self):
        with tempfile.TemporaryDirectory() as folder:
            job = self.old_job(folder)
            before = copy.deepcopy(job.items)
            journal = (job.dir / 'results.jsonl').read_bytes()
            self.assertFalse(photo_exclusion.enabled(job))
            self.assertEqual(local_images.additional_count(job), 5)
            job.save()
            self.assert_five_in_excel(job)
            self.assertEqual(job.items, before)
            self.assertEqual((job.dir / 'results.jsonl').read_bytes(), journal)
            reopened = Job.load(job.dir)
            reopened.save()
            self.assert_five_in_excel(reopened)

    def test_old_eight_slot_preview_cache_is_limited_to_five(self):
        with tempfile.TemporaryDirectory() as folder:
            job = self.old_job(folder)
            before = copy.deepcopy(job.items)
            job._mapping_result_cache = (mapping.view_stamp(job), copy.deepcopy(job.items))
            for row in mapping.visible_items(job):
                self.assertEqual(len(row['raw']['추가이미지'].split(',')), 5)
                self.assertEqual(len(row['additional_slots']), 5)
                self.assertEqual(len(row['additional_images']), 5)
            self.assertEqual(job.items, before)

    def test_legacy_export_all_flag_cannot_override_manual_five_slot_output(self):
        import test_hybrid_mapping as hybrid
        with tempfile.TemporaryDirectory() as folder:
            rows = [hybrid.item(i, 'SELLER_MODEL', 'BK', 'https://images.example/' + str(i) + '.jpg', True) for i in range(10)]
            job = hybrid.HybridMappingTests().job(folder, rows)
            job.brand.update(id='fashionplus_item', export_all_additional_images=True, additional_image_count=9)
            view = mapping.snapshot(job)
            group = view['groups'][0]
            for color in group['colors']:
                view = mapping.save_color(job, dict(expected_revision=view['revision'], group_id=group['id'],
                                                    color_id=color['id'], image_ids=[image['id'] for image in group['images']]))
            mapping.finalize(job, dict(expected_revision=view['revision']))
            sheet = mapping.export_sheet(job)
            column = sheet[0].index('추가이미지')
            self.assertTrue(all(len(row[column].split(',')) == 5 for row in sheet[1:]))
            self.assertEqual(len(group['images']), 10)


if __name__ == '__main__':
    unittest.main()
