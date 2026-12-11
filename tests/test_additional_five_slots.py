"""검수·결과 단계: 추가이미지는 최소 5칸(마지막 사진 반복, 추가가 없으면 대표 재사용). 매핑 후보 행에는 적용 안 함."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
from crawler_sdk import pad_additional  # noqa: E402


class FiveSlots(unittest.TestCase):
    def test_pads_with_last_photo(self):
        record = {'main_image': 'https://a/m.jpg', 'additional_images': 'https://a/1.jpg,https://a/2.jpg'}
        pad_additional(record)
        self.assertEqual(record['additional_images'].split(','), ['https://a/1.jpg', 'https://a/2.jpg'] + ['https://a/2.jpg'] * 3)

    def test_reuses_main_when_no_extra(self):
        record = {'main_image': 'https://a/m.jpg', 'additional_images': ''}
        pad_additional(record)
        self.assertEqual(record['additional_images'].split(','), ['https://a/m.jpg'] * 5)

    def test_header_named_columns_and_lists(self):
        record = {'대표이미지': 'https://a/m.jpg', '추가이미지': ['https://a/1.jpg']}
        pad_additional(record)
        self.assertEqual(record['추가이미지'].split(','), ['https://a/1.jpg'] * 5)

    def test_more_than_five_kept(self):
        urls = ','.join(f'https://a/{n}.jpg' for n in range(7))
        record = {'main_image': 'https://a/m.jpg', 'additional_images': urls}
        pad_additional(record)
        self.assertEqual(record['additional_images'], urls)

    def test_no_images_left_alone(self):
        record = {'additional_images': ''}
        pad_additional(record)
        self.assertEqual(record['additional_images'], '')


class ResaveOldHybridJob(unittest.TestCase):
    """예전에 수집한 혼합 매핑 작업: 바로 완료된 행(추가 1장)도 '결과 다시 저장' 때 5칸으로."""
    def test_automatic_rows_are_padded_on_finalize(self):
        import tempfile
        sys.path.insert(0, str(ROOT / 'tests'))
        import test_hybrid_mapping as helper
        import color_mapping as m
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as folder:
            auto = helper.item(0, 'AUTO', '60', 'https://img/auto.jpg')
            auto['raw']['추가이미지'] = 'https://img/auto-extra.jpg'  # 예전 크롤러 결과: 추가 1장
            manual = helper.item(1, 'MAP', '60', 'https://img/map.jpg', True)
            job = helper.HybridMappingTests().job(folder, [auto, manual])
            view = m.snapshot(job)
            group = view['groups'][0]
            for color in group['colors']:
                if color['color_code'] != '60':
                    view = m.edit_options(job, dict(expected_revision=view['revision'], group_id=group['id'], action='delete', color_id=color['id']))
                    continue
                view = m.save_color(job, dict(expected_revision=view['revision'], group_id=group['id'], color_id=color['id'], image_ids=[group['images'][0]['id']]))
            view = m.finalize(job, dict(expected_revision=view['revision']))
            rows = {r['raw']['품번']: r['raw'] for r in m.final_items(job, view)}
            self.assertEqual(rows['AUTO']['추가이미지'].split(','), ['https://img/auto-extra.jpg'] * 5)
            self.assertEqual(rows['MAP']['추가이미지'].split(','), ['https://img/map.jpg'] * 5)


if __name__ == '__main__':
    unittest.main()
