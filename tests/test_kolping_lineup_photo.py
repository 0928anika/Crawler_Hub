"""콜핑: 흰 배경에 상품 2벌을 나란히 놓은 컷(스테네(여) KVP9620W 베이지·브라운)은 콜라주가 아니라 추가이미지 후보."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_oberon_brands import load  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402


class KolpingLineupPhoto(unittest.TestCase):
    def setUp(self):
        self.module = load('kolping_official')

    def test_two_garments_on_white_are_kept(self):
        img = Image.new('RGB', (1000, 1000), 'white')
        d = ImageDraw.Draw(img)
        d.rectangle((180, 120, 470, 900), fill=(205, 190, 165))   # 베이지 팬츠
        d.rectangle((530, 120, 820, 900), fill=(140, 100, 70))    # 브라운 팬츠 — 사이에 세로 흰 틈
        self.assertEqual(self.module.content_signal(img), '')

    def test_photo_panel_collage_is_still_rejected(self):
        img = Image.new('RGB', (1000, 1000), (120, 120, 120))
        ImageDraw.Draw(img).rectangle((480, 0, 520, 999), fill='white')  # 사진 두 장 사이 전폭 흰 구분선
        self.assertIn('콜라주', self.module.content_signal(img))


if __name__ == '__main__':
    unittest.main()
