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


if __name__ == '__main__':
    unittest.main()
