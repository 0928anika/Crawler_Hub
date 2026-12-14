"""비너스 네이버 브랜드스토어(venus_naver_official): 스마트스토어 통합 크롤러를 brand.naver.com/venus 전용으로 바꾼 버전."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
import venus_naver_official as v  # noqa: E402
import naver_smartstore_integrated as base  # noqa: E402


class VenusNaver(unittest.TestCase):
    def test_store_is_fixed_to_venus_brand_store(self):
        for value in ('', 'venus', 'https://brand.naver.com/venus', 'https://brand.naver.com/venus/products/12345678'):
            self.assertEqual(v.store_slug(value), 'venus')
        for value in ('palmsprings_', 'https://brand.naver.com/castelbajac', 'https://smartstore.naver.com/venus',
                      'https://brand.naver.com.evil.com/venus', 'https://user@brand.naver.com/venus'):
            with self.assertRaises(ValueError):
                v.store_slug(value)

    def test_brand_store_channel_url_or_brand_url(self):
        self.assertTrue(v.channel_matches({'url': 'venusofficial', 'brandUrl': 'venus'}))
        self.assertTrue(v.channel_matches({'url': 'venus'}))
        self.assertFalse(v.channel_matches({'url': 'other', 'brandUrl': 'other'}))

    def test_brand_host_everywhere(self):
        source = (ROOT / 'brands' / 'venus_naver_official.py').read_text(encoding='utf-8')
        self.assertNotIn("'smartstore.naver.com'", source)
        self.assertEqual((v.SITE, v.STORE), ('https://brand.naver.com', 'venus'))
        self.assertIn('venus_naver_official', str(v.broker_folder()))
        self.assertNotEqual(v.broker_version(), base.broker_version())  # 통합 크롤러 연결과 섞이지 않음

    def test_identifiers_and_model_match(self):
        self.assertEqual(v.input_identifier('VBR1823'), 'VBR1823')
        self.assertTrue(v.exact_model({'naverShoppingSearchInfo': {'modelName': 'VBR1823'}}, 'vbr1823'))
        self.assertTrue(v.exact_model({'name': '비너스 몰드브라 VBR1823 블랙'}, 'VBR1823'))
        self.assertFalse(v.exact_model({'name': '비너스 몰드브라 VBR18230'}, 'VBR1823'))

    def test_shared_helpers_behave_like_integrated(self):
        product = {'productInfoProvidedNoticeView': {'basic': {'제품소재': '나일론 80%', 'A/S 책임자와 전화번호': '080-000-0000', '색상': '블랙'}}}
        self.assertEqual(v.notice_table(Mock(), product), base.notice_table(Mock(), product))
        self.assertEqual(v.selected_price(Mock(), {'salePrice': 59000, 'benefitsView': {'discountedSalePrice': 35400}}, []), 35400)

    def test_crawl_accepts_brand_store_response_and_uses_model(self):
        ctx = Mock(product_code='VBR1823', item={})
        ctx.enabled.side_effect = lambda k: False
        product = {'id': '12345678901', 'name': '비너스 몰드브라 VBR1823', 'channel': {'url': 'venusshop', 'brandUrl': 'venus'},
                   'naverShoppingSearchInfo': {'modelName': 'VBR1823'}, 'productInfoProvidedNoticeView': {'basic': {'색상': '블랙'}}}
        with patch.object(v, 'broker_collect', return_value=[{'product': product, 'source': ''}]):
            v.crawl(ctx)
        row = ctx.emit_result.call_args.args[0]
        self.assertEqual((row['product_code'], row['상품번호'], row['스토어 주소']), ('VBR1823', '12345678901', 'https://brand.naver.com/venus'))
        self.assertEqual(row['product_url'], 'https://brand.naver.com/venus/products/12345678901')

    def test_other_store_response_is_rejected(self):
        ctx = Mock(product_code='12345678901', item={})
        with patch.object(v, 'broker_collect', return_value=[{'product': {'id': '12345678901', 'channel': {'url': 'other', 'brandUrl': 'other'}}}]):
            with self.assertRaisesRegex(ValueError, '스토어'):
                v.crawl(ctx)

    def test_detail_images_on_brand_server_and_proxy_are_kept(self):
        import base64
        original = 'https://www.venus-eshop.co.kr/detail/VBR1823_01.jpg'
        proxy = 'https://proxy-smartstore.naver.net/img/' + base64.urlsafe_b64encode(original.encode()).decode().rstrip('=') + '?token=abc'
        source = ('<div class="se-main-container"><img src="' + proxy + '"><img src="https://shop-phinf.pstatic.net/a.jpg">'
                  '<img src="data:image/png;base64,AAA"><img src="http://insecure.example.com/x.jpg"></div>')
        self.assertEqual(v.body_image_urls(source), [original, 'https://shop-phinf.pstatic.net/a.jpg'])
        with self.assertRaises(ValueError):  # 썸네일(갤러리)은 네이버 이미지 서버만
            v.public_image(Mock(), original, {}, False)

    def test_set_shot_on_white_is_not_collage(self):
        from PIL import Image, ImageDraw
        img = Image.new('RGB', (1000, 1000), 'white')
        d = ImageDraw.Draw(img)
        d.rectangle((250, 120, 750, 430), fill=(30, 30, 30))   # 브라
        d.rectangle((300, 560, 700, 880), fill=(30, 30, 30))   # 팬티 — 사이에 가로 흰 틈
        self.assertFalse(v.internal_gutter(img))
        panels = Image.new('RGB', (1000, 1000), (120, 110, 100))
        ImageDraw.Draw(panels).rectangle((0, 480, 999, 520), fill='white')  # 배경 있는 사진 두 장 사이 흰 띠
        self.assertTrue(v.internal_gutter(panels))

    def test_metadata(self):
        meta = json.loads((ROOT / 'brands' / 'venus_naver_official.json').read_text(encoding='utf-8'))
        self.assertEqual((meta['id'], meta['script'], meta['store_input'], meta['mapping_mode']),
                         ('venus_naver_official', 'venus_naver_official.py', False, 'manual'))


if __name__ == '__main__':
    unittest.main()
