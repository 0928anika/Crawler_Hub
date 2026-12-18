import io
import ssl
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from urllib.error import URLError
from urllib.parse import parse_qs,urlsplit
from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import crawler_rules as rules
import fila_images as images
import photo_thumbnails

URL='https://www.fila.co.kr/cdn/shop/files/pants.jpg?v=1785816570'


def asset(size=(1000,1000),fmt='JPEG'):
    buffer=io.BytesIO();Image.new('RGB',size,'red').save(buffer,fmt)
    return dict(status='accessible',data=buffer.getvalue(),width=size[0],height=size[1],format=fmt,warnings=[])


def response():
    result=Mock();result.__enter__=Mock(return_value=result);result.__exit__=Mock(return_value=False)
    result.geturl.return_value=URL;result.headers={'Content-Type':'image/jpeg'};result.read.return_value=asset()['data']
    return result


class FilaImageTests(unittest.TestCase):
    def setUp(self):rules._LEGACY_CA_HOSTS.clear()
    def tearDown(self):rules._LEGACY_CA_HOSTS.clear()

    def test_official_cdn_contains_white_padding_without_crop_and_under_200(self):
        target=images.square_url(URL+'&crop=center&width=100&height=100')
        self.assertEqual(parse_qs(urlsplit(target).query),dict(v=['1785816570'],width=['1000'],height=['1000'],pad_color=['fff']))
        self.assertLessEqual(len(target),200)
        with self.assertRaises(ValueError):images.square_url('https://evil.test/a.jpg')

    def test_one_bounded_get_verifies_square_canvas_no_original_download(self):
        with patch.object(images,'check_public_image',return_value=asset()) as check:
            result=images.check_fila_photo(URL)
        self.assertEqual(check.call_count,1);self.assertEqual(result['image_url'],images.square_url(URL))
        self.assertTrue(check.call_args.kwargs['tls_compatibility']);self.assertTrue(result['digest'])

    def test_native_small_and_rectangular_responses_are_padded_and_verified(self):
        for size in ((300,300),(800,1200),(1400,700)):
            with self.subTest(size=size),patch.object(images,'check_public_image',side_effect=[asset(size),asset()]) as check:
                result=images.check_fila_photo(URL)
            self.assertEqual(result['status'],'accessible');self.assertEqual(check.call_count,2)
            self.assertIn('fit=contain',result['image_url']);self.assertIn('cbg=fff',result['image_url']);self.assertLessEqual(len(result['image_url']),200)

    def test_failed_padding_never_exports_an_unverified_or_rectangular_original(self):
        with patch.object(images,'check_public_image',side_effect=[asset((300,200)),asset((400,300))]):
            result=images.check_fila_photo(URL)
        self.assertEqual(result['status'],'inaccessible');self.assertNotIn('image_url',result)

    def test_200_character_boundary_rejects_before_get(self):
        target=images.square_url(URL);source=URL.replace('pants','pants'+'a'*(200-len(target)))
        self.assertEqual(len(images.square_url(source)),200)
        with patch.object(images,'check_public_image',return_value=asset()) as check:
            self.assertEqual(images.check_fila_photo(source)['status'],'accessible')
            self.assertEqual(images.check_fila_photo(source.replace('.jpg','a.jpg'))['status'],'inaccessible')
        self.assertEqual(check.call_count,1)

    def test_transient_connection_reset_only_has_three_attempts(self):
        with patch.object(images,'check_public_image',side_effect=[dict(status='unknown')]*2+[asset()]) as check,patch.object(images.time,'sleep'):
            result=images.check_fila_photo(URL)
        self.assertEqual(result['attempts'],3);self.assertEqual(check.call_count,3)

    def test_basic_constraints_compatibility_recovers_and_is_reused_per_host(self):
        strict=Mock();strict.open.side_effect=URLError(ssl.SSLCertVerificationError(1,'Basic Constraints of CA cert not marked critical'))
        compat=Mock();compat.open.side_effect=lambda *a,**kw:response()
        with patch.object(rules,'public_opener',side_effect=lambda legacy=False:compat if legacy else strict) as factory:
            first=rules.check_public_image(URL,retries=0,tls_compatibility=True)
            second=rules.check_public_image(URL,retries=0,tls_compatibility=True)
        self.assertEqual((first['status'],second['status']),('accessible','accessible'))
        self.assertEqual(strict.open.call_count,1);self.assertEqual(compat.open.call_count,2)
        self.assertIn('BasicConstraints',' '.join(first['warnings']));self.assertTrue(factory.call_args.args[0])

    def test_other_certificate_failures_fail_immediately_and_never_use_compatibility(self):
        for reason in ('unable to get local issuer certificate','certificate has expired','Hostname mismatch'):
            opener=Mock();opener.open.side_effect=URLError(ssl.SSLCertVerificationError(1,reason))
            with self.subTest(reason=reason),patch.object(rules,'public_opener',return_value=opener) as factory:
                result=rules.check_public_image(URL,retries=2,tls_compatibility=True)
            self.assertEqual(result['status'],'inaccessible');self.assertEqual(result['error_type'],'tls')
            self.assertEqual(opener.open.call_count,1);self.assertEqual(factory.call_count,1)

    def test_compatibility_is_opt_in_and_does_not_ignore_trust_errors_on_retry(self):
        strict=Mock();strict.open.side_effect=URLError(ssl.SSLCertVerificationError(1,'Basic Constraints of CA cert not marked critical'))
        compat=Mock();compat.open.side_effect=URLError(ssl.SSLCertVerificationError(1,'unable to get local issuer certificate'))
        with patch.object(rules,'public_opener',side_effect=lambda legacy=False:compat if legacy else strict):
            self.assertEqual(rules.check_public_image(URL,retries=2)['status'],'inaccessible')
            self.assertEqual(compat.open.call_count,0)
            self.assertEqual(rules.check_public_image(URL,retries=2,tls_compatibility=True)['status'],'inaccessible')
        self.assertEqual(compat.open.call_count,1);self.assertFalse(rules._LEGACY_CA_HOSTS)

    def test_compatibility_context_keeps_ca_and_hostname_verification(self):
        with patch.object(rules,'build_opener') as build:rules.public_opener(True)
        context=build.call_args.args[0]._context
        self.assertEqual(context.verify_mode,ssl.CERT_REQUIRED);self.assertTrue(context.check_hostname)
        self.assertFalse(context.verify_flags & ssl.VERIFY_X509_STRICT)

    def test_fila_thumbnail_download_uses_verified_tls_compatibility(self):
        with patch.object(rules,'check_public_image',return_value=asset()) as check:
            self.assertEqual(photo_thumbnails.download(images.square_url(URL),tls_compatibility=True),asset()['data'])
        self.assertTrue(check.call_args.kwargs['tls_compatibility'])


if __name__=='__main__':unittest.main()
