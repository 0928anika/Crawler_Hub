import base64
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands'), str(ROOT / 'tests')]
import color_mapping as mapping
import fashionplus_item as crawler
import test_hybrid_mapping as hybrid
from crawler_sdk import CrawlContext
from schema import preview

META = json.loads((ROOT / 'brands/fashionplus_item.json').read_text('utf-8'))
SKU = '772956_YAFWBS846_ELC'
PARENT = '445254825'
HEADERS = META['output_headers']
SELECTED = ['main_image', 'additional_images', 'detail_page', 'size', 'price']
BODY = '<p>원본 상품 설명</p><img src="https://images.example/body.jpg"><h3>상품정보제공고시</h3><table><tr><th>소재</th><td>가죽</td></tr></table>'


def legacy_job(folder, count=10, full_photos=True):
    photos = ['https://images.example/' + str(i) + '.jpg' for i in range(count)]
    raw = dict(zip(HEADERS, [None] * len(HEADERS)))
    raw.update({'상위품목ID': PARENT, '품번': SKU, '상품명': '상품', '색상': '옵션 미표시', '색상명': '옵션 미표시',
                '상품 링크': crawler.BASE + '/goods/detail/' + PARENT, '대표이미지': photos[0],
                '추가이미지': ','.join(photos[1:6] or photos[:1]), '상세페이지 HTML': BODY,
                '전체 상품사진': '\n'.join(photos) if full_photos else None})
    item = preview(HEADERS, [raw[h] for h in HEADERS], SELECTED)
    item.update(id='0', task_id='0', raw=raw)
    job = hybrid.HybridMappingTests().job(folder, [item])
    job.brand.update(copy.deepcopy(META))
    job.selected = SELECTED
    job.queue[0]['code'] = PARENT
    return job


def collected_job(folder):
    events = []
    path = Path(folder) / 'candidates.xlsx'
    ctx = CrawlContext(path, path, 0, SELECTED, HEADERS, lambda: None,
                       lambda kind, **data: events.append(dict(kind=kind, **data)), {'품번': PARENT}, mapping_mode='manual')
    record = dict(product_code=SKU, product_name='상품', product_url=crawler.BASE + '/goods/detail/' + PARENT,
                  **{'상위품목ID': PARENT, '브랜드': '에스콰이아'})
    photos = ['https://images.example/' + str(i) + '.jpg' for i in range(10)]
    with patch.object(crawler, 'resolve_product', return_value=(crawler.BeautifulSoup('', 'html.parser'), record['product_url'], record, None)), \
         patch.object(crawler, 'read_options', return_value=([dict(color_name='옵션 미표시', color_code='')], [], [])), \
         patch.object(crawler, 'detail', return_value=BODY), \
         patch.object(crawler, 'gallery', return_value=photos), \
         patch.object(crawler, 'detail_candidates', return_value=[]):
        crawler.crawl(ctx)
        ctx.finish()
    items = []
    for event in events:
        if event['kind'] != 'row' or event.get('header'):
            continue
        item = preview(HEADERS, event['row'], SELECTED)
        item.update(id=str(len(items)), task_id='0', raw=dict(zip(HEADERS, event['row'])), unmapped=event.get('unmapped'))
        items.append(item)
    job = hybrid.HybridMappingTests().job(folder, items)
    job.brand.update(copy.deepcopy(META))
    job.selected = SELECTED
    job.queue[0]['code'] = PARENT
    return job


class FashionplusSingleMappingTests(unittest.TestCase):
    def test_new_single_color_is_pending_with_every_photo(self):
        with tempfile.TemporaryDirectory() as folder:
            job = collected_job(folder)
            self.assertEqual(len(job.items), 10)
            self.assertTrue(all(item.get('unmapped') for item in job.items))
            view = mapping.snapshot(job)
            self.assertEqual(len(view['groups']), 1)
            self.assertEqual(len(view['groups'][0]['original_colors']), 1)
            self.assertEqual(len(view['groups'][0]['images']), 10)
            self.assertEqual(view['saved_colors'], 0)
            self.assertFalse(view['finalized'])
            self.assertEqual(mapping.automatic_items(job), [])

    def test_existing_single_color_restores_all_photos_without_recollection(self):
        with tempfile.TemporaryDirectory() as folder:
            job = legacy_job(folder)
            original = copy.deepcopy(job.items)
            job.brand.update(mapping_mode='automatic', hybrid_mapping=False)
            view = mapping.snapshot(job)
            self.assertTrue(mapping.is_manual(job))
            self.assertFalse(view['finalized'])
            self.assertEqual(len(view['groups'][0]['images']), 10)
            self.assertEqual(view['saved_colors'], 0)
            self.assertEqual(job.items, original)

    def test_old_job_without_full_photo_column_uses_saved_main_and_extras(self):
        with tempfile.TemporaryDirectory() as folder:
            job = legacy_job(folder, count=3, full_photos=False)
            self.assertEqual(len(mapping.snapshot(job)['groups'][0]['images']), 3)

    def test_am_names_from_parent_id_survive_mapping_and_excel(self):
        for factory in (legacy_job, collected_job):
            with self.subTest(source=factory.__name__), tempfile.TemporaryDirectory() as folder:
                job = factory(folder)
                original = copy.deepcopy(job.items)
                view = mapping.snapshot(job)
                view = mapping.import_am(job, dict(text='상위품목ID\t색상명\t색상코드\n' + PARENT + '\t요청블랙\tBK\n' + PARENT + '\t요청베이지\tBE', expected_revision=view['revision']))
                group = view['groups'][0]
                self.assertTrue(group['am_mode'])
                self.assertEqual([c['color_name'] for c in group['colors']], ['요청블랙', '요청베이지'])
                self.assertEqual(len(group['original_colors']), 1)
                self.assertEqual(view['saved_colors'], 0)
                view = mapping.save_color(job, dict(group_id=group['id'], color_id=group['colors'][0]['id'], image_ids=[group['images'][0]['id']], expected_revision=view['revision']))
                with self.assertRaises(ValueError):
                    mapping.finalize(job, dict(expected_revision=view['revision']))
                view = mapping.edit_options(job, dict(action='delete-unsaved', group_id=group['id'], expected_revision=view['revision']))
                view = mapping.finalize(job, dict(expected_revision=view['revision']))
                sheet = mapping.export_sheet(job)
                self.assertEqual(len(sheet), 2)
                record = dict(zip(sheet[0], sheet[1]))
                self.assertEqual(record['품번'], SKU)
                self.assertEqual(record['상위품목ID'], PARENT)
                self.assertEqual(record['색상명'], '요청블랙')
                self.assertEqual(record['색상코드'], 'BK')
                self.assertEqual(record['추가이미지'].split(','), [record['대표이미지']] * 5)
                self.assertIn('상품정보제공고시', record['상세페이지 HTML'])
                path = Path(folder) / 'mapped.xlsx'
                book = Workbook()
                for row in sheet:
                    book.active.append(row)
                book.save(path)
                check = load_workbook(path, read_only=True, data_only=True)
                try:
                    rows = list(check.active.values)
                finally:
                    check.close()
                self.assertEqual(dict(zip(rows[0], rows[1]))['색상명'], '요청블랙')
                self.assertEqual(job.items, original)

    def test_sku_and_alias_first_data_rows_both_import_all_am_options(self):
        for identifier in (SKU, PARENT):
            with self.subTest(identifier=identifier), tempfile.TemporaryDirectory() as folder:
                job = legacy_job(folder)
                data = mapping.preview_am(job, dict(text=identifier + '\t요청블랙\n' + identifier + '\t요청베이지'))
                self.assertEqual(data['columns']['header_row'], -1)
                self.assertEqual(data['option_count'], 2)
                self.assertEqual(data['matched_codes'], [SKU])

    def test_excel_with_reordered_parent_id_column_matches_the_group(self):
        with tempfile.TemporaryDirectory() as folder:
            job = legacy_job(folder)
            book = Workbook()
            book.active.append(['상품명', '색상', '사이즈', '상위품목ID'])
            book.active.append(['신발', '요청블랙', '240', PARENT])
            stream = io.BytesIO()
            book.save(stream)
            data = mapping.preview_am(job, dict(file=base64.b64encode(stream.getvalue()).decode(), file_name='AM.xlsx'))
            self.assertEqual(data['matched_codes'], [SKU])
            self.assertEqual(data['products'][SKU][0]['color_name'], '요청블랙')

    def test_unmatched_or_ambiguous_ids_never_replace_current_options(self):
        with tempfile.TemporaryDirectory() as folder:
            job = legacy_job(folder)
            before = mapping.read_state(job)
            with self.assertRaises(ValueError):
                mapping.import_am(job, dict(text='999999999 요청블랙', expected_revision=0))
            self.assertEqual(mapping.read_state(job), before)
            other = copy.deepcopy(job.items[0])
            other.update(id='1', code='OTHER_SKU')
            other['raw']['품번'] = 'OTHER_SKU'
            job.items.append(other)
            preview_data = mapping.preview_am(job, dict(text=PARENT + ' 요청블랙'))
            self.assertFalse(preview_data['matched_codes'])
            self.assertTrue(preview_data['warnings'])
            with self.assertRaises(ValueError):
                mapping.import_am(job, dict(text=PARENT + ' 요청블랙', expected_revision=0))
            self.assertEqual(mapping.read_state(job), before)


if __name__ == '__main__':
    unittest.main()
