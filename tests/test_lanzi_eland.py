"""LANZI's alternate gallery codes, job-scoped seller exception and partial failures."""
import io
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'brands')]
import lanzi_eland as lanzi
from registry import get_brand
from storage import parse_input

SELLER = 'LV20026391'
OTHER = 'LV19017460'
CODE = 'LAJK26T01'
CDN = 'https://item.elandrs.com/r/image/item/2026-09-17/'
BODY = CDN + 'a70e30ca-7af4-40b2-b4b8-81d30f7da3fc.jpg'
NOTICE = CDN + 'd83efa5a-ba34-43cd-aff9-714535d32900.jpg'
SIZE = 'https://img-studio.elandmall.com/Winstudio/MA-SIZE.jpg'


def context(vendor=SELLER):
    return Mock(product_code=CODE, eland_vendor_no=vendor,
                enabled=lambda field: field in ('main_image', 'additional_images', 'detail_page'))


def listing(vendor=SELLER, codes=('150', '170')):
    return dict(itemMain=dict(lowerVendNo=vendor, itemNo='2609583895', itemName='란찌 스판 자켓 ' + CODE,
                              itemImage=[dict(imageDcode=c, imagePath=CDN + c + '.jpg') for c in codes]),
                itemDesc=dict(itemDescdocumentCon=f'<img src="{BODY}">'))


def image_info(ctx, url, cache, connection=None):
    return ('JPEG', 1050, 1400, False, url, '')


class LanziSellerTests(unittest.TestCase):
    def test_new_codes_require_exact_exception_and_do_not_disable_safety_checks(self):
        brand = get_brand('lanzi_eland')
        headers, rows = parse_input(dict(codes=CODE, eland_vendor_no='lowerVendNo=lv20026391'), brand)
        self.assertEqual(dict(zip(headers, rows[0]))['이랜드몰 예외 판매자번호'], SELLER)
        main = listing()['itemMain']
        main['itemImage'].extend([
            dict(imageDcode='170', imagePath=CDN+'ad.jpg', imageName='배송 배너'),
            dict(imageDcode='170', imagePath=CDN+'small.jpg'),
            dict(imageDcode='170', imagePath=CDN+'collage-test.jpg'),
            dict(imageDcode='170', imagePath=CDN+'guide.jpg'),
            dict(imageDcode='990', imagePath=CDN+'unknown.jpg')])
        def check(ctx, url, cache, connection=None):
            if url.endswith('small.jpg'):
                return ('JPEG', 140, 150, False, 'small', '')
            if url.endswith('guide.jpg'):
                return ('JPEG', 900, 900, False, 'guide', '고시')
            return image_info(ctx, url, cache)
        with patch.object(lanzi, 'image_info', side_effect=check):
            for vendor in (None, OTHER, SELLER+'1'):
                self.assertEqual(lanzi.gallery(context(vendor), main, {}), [])
            self.assertEqual([u for u, _ in lanzi.gallery(context(), main, {})],
                             [CDN+'150.jpg', CDN+'170.jpg'])

    def test_only_store_photos_in_verified_body_not_announcements_or_other_hosts(self):
        data = listing()
        data['itemDesc'].update(
            itemAnnounceList=[dict(itemAnnounceCon=f'<img src="{NOTICE}">')],
            itemDescdocumentCon=f'<img src="{NOTICE}"><img src="{BODY}" alt="쿠폰">' +
                f'<img src="{BODY.replace("item.elandrs.com", "other.example")}">' +
                f'<img data-src="{BODY}"><img src="{BODY}"><img src="{SIZE}">')
        with patch.object(lanzi, 'image_info', side_effect=image_info) as check:
            self.assertEqual(lanzi.detail(context(), data, CODE, {}), [
                ('photo', f'<img src="{BODY}">'), ('size', f'<img src="{SIZE}">')])
            self.assertEqual(check.call_count, 2)
            self.assertEqual(lanzi.detail(context(OTHER), data, CODE, {}), [('size', f'<img src="{SIZE}">')])

    def test_nonstudio_gallery_survives_another_seller_failure(self):
        ctx = context()
        first = listing()
        second = listing(OTHER)
        with patch.object(lanzi, 'search', return_value=['first', 'second']), \
                patch.object(lanzi, 'product', side_effect=[(first, 'first'), (second, 'second')]), \
                patch.object(lanzi, 'options', return_value=[
                    dict(itemOptionTcode='10', itemOptionName='03 GREY'),
                    dict(itemOptionTcode='10', itemOptionName='AA 대표칼라')]), \
                patch.object(lanzi, 'image_info', side_effect=image_info), \
                patch.object(lanzi, 'studio_gate', side_effect=lanzi.CrawlError('010 없음')) as gate:
            lanzi.crawl(ctx)
        self.assertEqual(gate.call_count, 1)
        self.assertEqual(gate.call_args.args[1]['lowerVendNo'], OTHER)
        ctx.fail_item.assert_not_called()
        self.assertEqual(ctx.emit_unmapped.call_count, 2)
        self.assertEqual(ctx.emit_unmapped.call_args.args[1], [dict(color_code='03', color_name='GREY')])
        self.assertIn(BODY, ctx.emit_unmapped.call_args.kwargs['shared_detail_html'])

    def test_store_only_listing_without_exception_is_filtered_before_downloading(self):
        ctx = context(None)
        with patch.object(lanzi, 'fetch') as fetch:
            self.assertFalse(lanzi.studio_gate(ctx, listing()['itemMain'], {}))
            fetch.assert_not_called()
        ctx.fail_item.assert_not_called()
        self.assertIn('매장 사진만', ctx.log.call_args.args[0])

    def test_plain_job_still_rejects_store_photos(self):
        for vendor in (None, OTHER):
            ctx = context(vendor)
            with patch.object(lanzi, 'search', return_value=['one']), \
                    patch.object(lanzi, 'product', return_value=(listing(codes=['010','030']), 'one')), \
                    patch.object(lanzi, 'studio_gate', return_value=False) as gate:
                with self.assertRaisesRegex(lanzi.CrawlError, '스튜디오컷'):
                    lanzi.crawl(ctx)
                gate.assert_called_once()
                ctx.emit_unmapped.assert_not_called()

    def test_store_fallback_uses_accepted_gallery_when_no_body_is_usable(self):
        ctx = context()
        data = listing()
        data['itemDesc'] = dict(itemDescdocumentCon='<img src="https://example.org/shipping.jpg">')
        with patch.object(lanzi, 'search', return_value=['one']), \
                patch.object(lanzi, 'product', return_value=(data, 'one')), \
                patch.object(lanzi, 'options', return_value=[dict(itemOptionTcode='10', itemOptionName='09 BLACK')]), \
                patch.object(lanzi, 'image_info', side_effect=image_info):
            lanzi.crawl(ctx)
        body = ctx.emit_unmapped.call_args.kwargs['shared_detail_html']
        self.assertEqual(body, f'<img src="{CDN}150.jpg"><img src="{CDN}170.jpg">')

    def test_original_studio_path_and_size_image_are_kept(self):
        data = listing(OTHER, ('010', '030', '150', '170'))
        url = SIZE.replace('MA-SIZE', CODE)
        banner = SIZE.replace('MA-SIZE', 'LA-BANNER')
        data['itemDesc']['itemDescdocumentCon'] = f'<img src="{banner}"><img src="{url}"><img src="{SIZE}">'
        for vendor in (None, SELLER):
            ctx = context(vendor)
            with patch.object(lanzi, 'image_info', side_effect=image_info):
                self.assertEqual([u for u, _ in lanzi.gallery(ctx, data['itemMain'], {})],
                                 [CDN+'010.jpg', CDN+'030.jpg'])
                self.assertEqual(lanzi.detail(ctx, data, CODE, {}), [
                    ('photo', f'<img src="{url}">'), ('size', f'<img src="{SIZE}">')])

    def test_redirect_to_a_different_seller_cannot_grant_an_exception(self):
        url = lanzi.SITE + '/i/item?itemNo=2609583895&lowerVendNo=' + OTHER
        page = listing()
        page['itemMain'].update(brandNo=lanzi.BRAND_NO, modelNo=CODE)
        soup = lanzi.BeautifulSoup('<script>itemDetailJson = ' +
            lanzi.json.dumps(dict(itemDetail=page)) + ';</script>', 'html.parser')
        with patch.object(lanzi, 'page', return_value=(soup, url.replace(OTHER, SELLER))):
            with self.assertRaisesRegex(lanzi.CrawlError, '판매자 ID 불일치'):
                lanzi.product(context(), url, CODE)

    def test_retry_connection_resets_but_never_retry_a_refusal(self):
        conn = Mock()
        response = io.BytesIO(b'bytes')
        response.status, response.headers = 200, {'Content-Type':'image/jpeg'}
        conn.getresponse.side_effect = [ConnectionResetError() for _ in range(3)] + [response]
        with patch.object(lanzi.time, 'sleep'):
            self.assertEqual(lanzi.fetch(context(), BODY, connection=conn),
                             (b'bytes', BODY, 'image/jpeg'))
        self.assertEqual(conn.close.call_count, 3)
        conn = Mock()
        response = io.BytesIO()
        response.status, response.reason, response.headers = 429, 'Too Many Requests', {}
        conn.getresponse.return_value = response
        with self.assertRaisesRegex(lanzi.CrawlError, 'HTTP 429'):
            lanzi.fetch(context(), BODY, connection=conn)
        conn.request.assert_called_once()

    def test_lajk25t52_prefers_official_body_in_either_search_order(self):
        code = 'LAJK25T52'
        official = listing('CN003561', ('010', '030'))
        official['itemMain']['itemNo'] = '2510135153'
        url = SIZE.replace('MA-SIZE', code)
        official['itemDesc']['itemDescdocumentCon'] = (
            f'<img src="{SIZE.replace("MA-SIZE", "LA-BANNER")}">'
            f'<img src="{url}"><img src="{SIZE}">').replace('https:', 'http:')
        store = listing()
        store['itemMain']['itemNo'] = '2610608006'
        for order in (['studio', 'store'], ['store', 'studio']):
            for vendor in (None, SELLER):
                ctx = context(vendor)
                ctx.product_code = code
                data = {'studio': official, 'store': store}
                for row in data.values():
                    row['itemMain']['itemName'] = '울 혼방 헤링본 싱글 자켓 ' + code
                with self.subTest(vendor=vendor, order=order), \
                        patch.object(lanzi, 'search', return_value=order), \
                        patch.object(lanzi, 'product', side_effect=[(data[name], name) for name in order]), \
                        patch.object(lanzi, 'options', return_value=[dict(itemOptionTcode='10', itemOptionName='07 DARK GREY')]), \
                        patch.object(lanzi, 'image_info', side_effect=image_info), \
                        patch.object(lanzi, 'studio_gate', side_effect=lambda ctx, main, cache: main['lowerVendNo'] == 'CN003561'):
                    lanzi.crawl(ctx)
                    ctx.fail_item.assert_not_called()
                    self.assertEqual(ctx.emit_unmapped.call_count, 4 if vendor else 2)
                    for call in ctx.emit_unmapped.call_args_list:
                        self.assertEqual(call.kwargs['shared_detail_html'], f'<img src="{url}"><img src="{SIZE}">')

    def test_studio_gallery_replaces_empty_body_and_keeps_a_valid_size_guide(self):
        for guide in ('', f'<img src="{SIZE}">'):
            ctx = context(None)
            data = listing(OTHER, ('010', '030'))
            data['itemDesc']['itemDescdocumentCon'] += guide
            with patch.object(lanzi, 'search', return_value=['studio']), \
                    patch.object(lanzi, 'product', return_value=(data, 'studio')), \
                    patch.object(lanzi, 'options', return_value=[dict(itemOptionTcode='10', itemOptionName='34 BEIGE')]), \
                    patch.object(lanzi, 'studio_gate', return_value=True), \
                    patch.object(lanzi, 'image_info', side_effect=image_info):
                lanzi.crawl(ctx)
            ctx.fail_item.assert_not_called()
            body = ctx.emit_unmapped.call_args.kwargs['shared_detail_html']
            self.assertEqual(body, f'<img src="{CDN}010.jpg"><img src="{CDN}030.jpg">' + guide)
            self.assertNotIn(BODY, body)

    def test_empty_detail_on_one_studio_listing_does_not_discard_another(self):
        ctx = context(None)
        first = listing(OTHER, ('010',))
        second = listing('CN003561', ('010', '030'))
        url = SIZE.replace('MA-SIZE', CODE)
        second['itemDesc']['itemDescdocumentCon'] = f'<img src="{url}">'
        with patch.object(lanzi, 'image_info', side_effect=image_info):
            self.assertEqual(lanzi.product_detail(ctx, [
                (first, 'empty', [('unused', 'a')]), (second, 'studio', [('gallery', 'b')])],
                CODE, {}), [('photo', f'<img src="{url}">')])

    def test_gallery_fallback_deduplicates_and_does_not_mix_sellers(self):
        sources = [(listing(), 'store', [('store.jpg', 's')]),
                   (listing(OTHER), 'studio', [('front.jpg', 'a'), ('same.jpg', 'a'), ('back.jpg', 'b')])]
        with patch.object(lanzi, 'detail', return_value=[]):
            self.assertEqual(lanzi.product_detail(context(), sources, CODE, {}), [
                ('photo', '<img src="front.jpg">'), ('photo', '<img src="back.jpg">')])

    @staticmethod
    def shifted_hdr(mode='L', size=(128, 128)):
        # LATX25W01 has a valid base JPEG followed by a gain map. Reproduce
        # a stale MPF offset by inserting a comment after the MPF index.
        stream = io.BytesIO()
        aux = lanzi.Image.new(mode, size)
        aux.encoderinfo = {'xmp': b'http://ns.adobe.com/hdr-gain-map/1.0/ hdrgm:GainMapMax'}
        lanzi.Image.new('RGB', (512, 512), 'white').save(
            stream, format='MPO', save_all=True, append_images=[aux])
        data = stream.getvalue()
        index = data.index(b'\xff\xda', data.index(b'MPF\x00'))
        return data[:index] + b'\xff\xfe\x00\x06test' + data[index:]

    def test_latx25w01_recovers_still_when_hdr_offset_is_stale(self):
        data = self.shifted_hdr()
        with lanzi.Image.open(io.BytesIO(data)) as im:
            self.assertEqual(im.format, 'MPO')
            with self.assertRaises((SyntaxError, ValueError, OSError)):
                im.seek(1)
        with patch.object(lanzi, 'fetch', return_value=(data, BODY, 'image/jpeg')):
            info = lanzi.image_info(context(), BODY, {})
            self.assertTrue(lanzi.usable_photo(info))
            self.assertEqual(info[:4], ('JPEG', 512, 512, False))
            with patch.object(lanzi, 'studio_background', return_value=(True, 'studio')):
                self.assertTrue(lanzi.studio_gate(context(None), listing(OTHER, ('010',))['itemMain'], {}))

    def test_shifted_rgb_full_sized_and_truncated_frames_are_not_gain_maps(self):
        for data in (self.shifted_hdr('RGB'), self.shifted_hdr(size=(512, 512)), self.shifted_hdr()[:-40]):
            with patch.object(lanzi, 'fetch', return_value=(data, BODY, 'image/jpeg')):
                self.assertFalse(lanzi.usable_photo(lanzi.image_info(context(), BODY, {})))

    def test_one_indecodable_image_does_not_abort_gallery_or_studio_check(self):
        data = self.shifted_hdr()
        with patch.object(lanzi, 'fetch', return_value=(data, BODY, 'image/jpeg')), \
                patch.object(lanzi.Image, 'open', side_effect=[SyntaxError('invalid jpeg'), SyntaxError('invalid jpeg')]):
            self.assertIsNone(lanzi.image_info(context(), BODY, {}))
            with self.assertRaisesRegex(lanzi.CrawlError, '대표이미지 판정 실패'):
                lanzi.studio_gate(context(None), listing(OTHER, ('010',))['itemMain'], {})
        with patch.object(lanzi, 'fetch', side_effect=[(b'not a photo', NOTICE, 'image/jpeg'),
                                                       (data, BODY, 'image/jpeg')]):
            photos = lanzi.check_photos(context(), [NOTICE, BODY], {})
            self.assertEqual([url for url, _ in photos], [BODY])

    def test_only_auxiliary_hdr_frame_is_a_still(self):
        image = Mock(format='MPO', n_frames=2, is_animated=True, size=(1050,1400), width=263, height=350, mode='L')
        data = b'\xff\xd8hdr-gain-map GainMap'
        self.assertEqual(lanzi.still_format(image, data), ('JPEG', False))
        image.mode = 'RGB'
        self.assertEqual(lanzi.still_format(image, data), ('MPO', True))
        self.assertEqual(lanzi.still_format(image, b'no hdr metadata'), ('MPO', True))


if __name__ == '__main__':
    unittest.main()
