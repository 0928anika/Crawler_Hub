"""대백몰의 두 조회 경로와 사이트별 사진·옵션 처리 회귀 검사."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
import debecmall_integrated as db


CODE = '865262139952'
STYLE = 'MB62BLM302Z'
ROW = dict(PRODUCT_CODE=CODE, PRODUCT_ID='193283613', VENDOR_PRODUCT_CODE=STYLE,
           PRODUCT_NAME='엠보티셔츠형블라우스', BRAND_NAME='미센스',
           SALE_PRICE=19800, LAST_SALE_PRICE=17230, LIST_PRICE=66000, SALE_STATUS='N')
ATTRS = [
    dict(ATTR_NAME='상세설명', ATTR_VALUE='<p>*실측사이즈*</p><p>(FREE 사이즈 기준)</p>'
         '<p>가슴둘레 단면 약 44CM</p><p>총기장 약 56.5CM</p><p>교환/반품 안내</p>'),
    dict(ORDER_NAME='색상', ATTR_VALUE='아이보리, 블랙'),
    dict(ORDER_NAME='제품소재', ATTR_VALUE='폴리에스터98%, 폴리우레탄2%'),
    dict(ORDER_NAME='제조국', ATTR_VALUE='상세페이지 참조'),
    dict(ORDER_NAME='예상배송일', ATTR_VALUE='5일'),
]
GALLERY = [dict(SEQ=i, SIZE_600=f'/files/PRODUCT/86526/{CODE}_{i:02}.jpg') for i in range(9, 0, -1)]


def context(value, *selected):
    ctx = Mock(product_code=value, metadata_only=not {'main_image', 'additional_images'}.intersection(selected))
    ctx.enabled.side_effect = selected.__contains__
    return ctx


def fetch(ctx, route, **args):
    if route.endswith('searchProductPage'):
        return [dict(ROW, VENDOR_PRODUCT_CODE=STYLE + '1', PRODUCT_CODE='123'), ROW]
    if route.endswith('prdDetail'):
        return [ROW] if args['productCode'] == CODE else []
    if route.endswith('listSkuInfo'):
        return [dict(SKU_NAME='블랙 FREE')]
    if route.endswith('prdProductImage'):
        return GALLERY
    if args.get('sqlId') == 'product.prd_attr':
        return ATTRS
    raise AssertionError(route)


class DebecMallTests(unittest.TestCase):
    def test_both_codes_and_link_resolve_same_item_without_photos(self):
        for key in (STYLE.lower(), CODE, CODE + '.0', db.product_link(CODE)):
            with self.subTest(key=key), patch.object(db, 'fetch', side_effect=fetch) as api, \
                    patch.object(db, 'check_public_image') as image:
                ctx = context(key, 'price', 'regular_price', 'size')
                db.crawl(ctx)
                image.assert_not_called()
                routes = [call.args[1] for call in api.call_args_list]
                self.assertNotIn(db.PRODUCT + 'prdProductImage', routes)
                self.assertEqual(db.PRODUCT + 'searchProductPage' in routes, key == STYLE.lower())
                ctx.emit_result.assert_called_once()
                record = ctx.emit_result.call_args.args[0]
                self.assertEqual((record['product_code'], record['대백몰 상품코드']), (STYLE, CODE))
                self.assertEqual((record['color'], record['size']), ('블랙', 'FREE'))
                self.assertEqual(record['price'], 19800)
                self.assertIsNone(record['regular_price'])

    def test_numeric_vendor_number_falls_back_after_empty_product_code(self):
        row = dict(ROW, VENDOR_PRODUCT_CODE='00123456')
        with patch.object(db, 'fetch', side_effect=[[], [row], [row]]) as api:
            self.assertEqual(db.resolve(context('00123456')), (row, '00123456'))
            self.assertEqual(api.call_args_list[1].kwargs['q'], '00123456')

    def test_no_near_matches_or_wrong_detail_and_errors_are_distinct(self):
        for value, responses, error in [
            (STYLE, [[]], '조회 결과 없음'),
            (STYLE, [[dict(ROW, VENDOR_PRODUCT_CODE=STYLE + '1')]], '일치하는 판매자 품번'),
            (STYLE, [[ROW], [dict(ROW, VENDOR_PRODUCT_CODE='ZZZ')]], '상세 정보에서 품번'),
            (CODE, [[dict(ROW, PRODUCT_CODE='123')]], '상품 ID 불일치'),
            (db.product_link(CODE).replace('debecmall.co.kr', 'example.org'), [], '상세 링크')
        ]:
            with self.subTest(value=value), patch.object(db, 'fetch', side_effect=responses):
                ctx = context(value, 'price')
                db.crawl(ctx)
                ctx.emit_result.assert_not_called()
                self.assertIn(error, ctx.fail_item.call_args.args[0])

    def test_mixed_photos_with_one_purchasable_color_still_need_mapping(self):
        ctx = context(CODE, 'main_image', 'additional_images', 'detail_page', 'size')
        with patch.object(db, 'fetch', side_effect=fetch), \
             patch.object(db, 'inspect_image', side_effect=lambda ctx, url, body: (url, True, '')):
            db.crawl(ctx)
        ctx.emit_result.assert_not_called()
        emitted = ctx.emit_unmapped.call_args_list
        self.assertEqual(len(emitted), 9)
        self.assertTrue(emitted[4].args[2].endswith('_05.jpg'))
        record, palette, _ = emitted[0].args
        self.assertEqual(record['고시 색상'], '아이보리, 블랙')
        self.assertEqual([c['color_name'] for c in palette], ['블랙'])
        body = record['detail_page']
        self.assertEqual(body.count('<img'), 9)
        for text in ('44CM', '56.5CM', '폴리에스터98%'):
            self.assertIn(text, body)
        for text in ('배송', '반품', '상세페이지 참조'):
            self.assertNotIn(text, body)

    def test_multiple_colors_and_per_color_sizes(self):
        ctx = context('OTHER', 'size')
        skus = [dict(SKU_NAME=s) for s in ('다크 네이비 90', '화이트 95', '화이트 100', '화이트 95')]
        colors, _, manual = db.options(ctx, skus, [])
        self.assertTrue(manual)
        self.assertEqual([(c['color_name'], c['size']) for c in colors], [('다크 네이비', '90'), ('화이트', '95,100')])

    def test_other_brand_with_one_color_uses_original_detail_and_extra_slots(self):
        ctx = context('KR3TPU247', 'detail_page', 'main_image', 'additional_images')
        row = dict(ROW, BRAND_NAME='지프키즈', PRODUCT_NAME='티셔츠', VENDOR_PRODUCT_CODE='KR3TPU247\t')
        attrs = [dict(ATTR_NAME='상세설명', ATTR_VALUE='<img src="/files//DETAIL/original.jpg">'
                      '<img src="/files/DETAIL/banner.jpg"><img src="https://example.org/files/DETAIL/img.jpg">'),
                 dict(ORDER_NAME='색상', ATTR_VALUE='블랙')]
        with patch.object(db, 'fetch', side_effect=[[row], [row], [dict(SKU_NAME='블랙 130')], attrs, GALLERY[-1:]]), \
                patch.object(db, 'inspect_image', side_effect=lambda ctx, url, body: (url, not body, '')):
            db.crawl(ctx)
        ctx.emit_unmapped.assert_not_called()
        record = ctx.emit_result.call_args.args[0]
        self.assertEqual(record['브랜드'], '지프키즈')
        self.assertEqual(record['additional_images'].split(','), [record['main_image']] * 5)
        self.assertEqual(record['detail_page'].count('<img'), 1)
        self.assertIn('/files//DETAIL/original.jpg', record['detail_page'])
        self.assertNotIn(record['main_image'], record['detail_page'])


if __name__ == '__main__':
    unittest.main()
