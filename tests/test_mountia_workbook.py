import copy
import hashlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from urllib.parse import parse_qs,urlsplit
from bs4 import BeautifulSoup
from PIL import Image

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'app'))
spec=importlib.util.spec_from_file_location('workbook_tests',ROOT/'brands/mountia_workbook.py');c=importlib.util.module_from_spec(spec);spec.loader.exec_module(c)
FIXTURE=ROOT/'tests/fixtures/mountia_workbook/1MQPNWV001.json'


class WorkbookTests(unittest.TestCase):
    def setUp(self):self.payload=json.loads(FIXTURE.read_text('utf-8'))

    def test_input_forms_and_origin_restriction(self):
        self.assertEqual(c.input_code('1mqpnwv001'),('1MQPNWV001',''))
        self.assertEqual(c.input_code('1MQPNWV001_NA'),('1MQPNWV001','NA'))
        self.assertEqual(c.input_code(c.product_url('1MQPNWV001')),('1MQPNWV001',''))
        for value in ('누클리본딩팬츠#7','https://www.byn.kr/mountia/shop/detail.php?pno=1','https://user@digitalworkbook.mountia.com/productview/?PROD_CD=1MQPNWV001'):
            with self.assertRaises(ValueError):c.input_code(value)

    def test_url_uses_the_verified_product_lookup_and_preserves_base_code(self):
        parsed=urlsplit(c.product_url('1MQPNWV001_NA'));query=parse_qs(parsed.query,keep_blank_values=True)
        self.assertEqual(parsed.hostname,c.HOST);self.assertEqual(query['PROD_CD'],['1MQPNWV001']);self.assertEqual(query['sKeyword'],['1MQPNWV001'])
        self.assertEqual(query['pagepath'],['search']);self.assertIn('GRP_NM',query)

    def test_actual_structure_has_four_explicit_colors_and_seven_photos_each(self):
        product=c.parse_product(self.payload,'1MQPNWV001')
        self.assertEqual(product['name'],'누클리본딩팬츠#7')
        self.assertEqual(product['colors'],[dict(color_code=code,color_name=name) for code,name in [('BK','BLACK'),('CH','CHARCOAL'),('DN','D/BROWN'),('NA','NAVY')]])
        self.assertEqual(product['size'],'076,081,084,086,091,096,101');self.assertEqual(product['regular_price'],118000)
        for code in ('BK','CH','DN','NA'):
            self.assertEqual(len(product['photos'][code]),7)
            self.assertIn('_FRONT.jpg',product['photos'][code][0]);self.assertIn('_BACK.jpg',product['photos'][code][1])
            self.assertTrue(all('/1MQPNWV001_'+code+'/' in url for url in product['photos'][code]))

    def test_wrong_code_never_uses_the_open_products_data(self):
        with self.assertRaisesRegex(ValueError,'품번 불일치'):c.parse_product(self.payload,'1MQPNWV002')

    def test_missing_manifest_entries_are_not_guessed(self):
        self.payload['files']=[r for r in self.payload['files'] if '_CH_' not in r['source_name']]
        product=c.parse_product(self.payload,'1MQPNWV001')
        self.assertEqual(len(product['photos']['CH']),1)
        self.assertTrue(product['photos']['CH'][0].endswith('_FRONT.jpg'))

    def test_additional_official_view_angles_are_preserved(self):
        self.payload['files'].append(dict(source_name='1MQPNWV001_BK_WMain_view_860_SIDE.jpg'))
        product=c.parse_product(self.payload,'1MQPNWV001')
        self.assertTrue(any(url.endswith('_SIDE.jpg') for url in product['photos']['BK']))

    def test_foreign_or_expiring_image_urls_are_not_exported(self):
        for url in ('https://bucket.s3.amazonaws.com/file.jpg?X-Amz-Signature=secret','https://picweb.blackyak.com/file.jpg?signature=secret','https://user@picweb.blackyak.com/file.jpg'):
            self.assertEqual(c.public_image_url(url),'')
        self.assertEqual(c.public_image_url('http://picweb.blackyak.com/file.jpg'),'https://picweb.blackyak.com/file.jpg')

    def test_manifest_of_another_product_does_not_add_its_photos(self):
        self.payload['files'].append(dict(source_name='1MQPNWV002_BK_WDetail_view_860_D99.jpg'))
        product=c.parse_product(self.payload,'1MQPNWV001')
        self.assertEqual(len(product['photos']['BK']),7)

    def test_existing_workbook_tab_is_reused_and_other_tabs_are_untouched(self):
        other=Mock(url='https://example.com');target=Mock(url=c.product_url('1MQPNWV001'))
        self.assertIs(c.workbook_page(Mock(pages=[other,target])),target)
        with self.assertRaisesRegex(ValueError,'로그인한 탭 필요'):c.workbook_page(Mock(pages=[other]))
        other.goto.assert_not_called()

    def browser_context(self):
        page=Mock();page.url=c.product_url('1MQPNWV001');page.locator.return_value.evaluate.return_value=self.payload['html']
        context=Mock(pages=[page])
        context.request.post.side_effect=RuntimeError('unable to get local issuer certificate / cookie: SECRET')
        page.evaluate.return_value={'files':[dict(name='상품_BK_D1.jpg',source_name='1MQPNWV001_BK_WDetail_view_860_D1.jpg')]}
        return context,page

    def test_browser_reader_discards_signed_urls_and_form_values(self):
        context,page=self.browser_context();product=c.read_browser_product(context,'1MQPNWV001')
        self.assertEqual(product['files'][0]['source_name'],'1MQPNWV001_BK_WDetail_view_860_D1.jpg')
        serialized=json.dumps(product)
        self.assertNotIn('X-Amz',serialized);self.assertNotIn('SECRET',serialized);self.assertNotIn('ts_save',serialized)
        context.cookies.assert_not_called();page.goto.assert_not_called();page.click.assert_not_called()
        context.request.post.assert_not_called();page.evaluate.assert_called_once_with(c.PHOTO_MANIFEST_JS,'1MQPNWV001')

    def test_unselected_pictures_do_not_request_the_download_manifest(self):
        context,page=self.browser_context();product=c.read_browser_product(context,'1MQPNWV001',False)
        self.assertEqual(product['files'],[]);context.request.post.assert_not_called();page.evaluate.assert_not_called()

    def test_manifest_failures_do_not_expose_cookie_or_signed_response_details(self):
        page=Mock();page.evaluate.side_effect=RuntimeError('cookie: SECRET; X-Amz-Signature=SECRET')
        with self.assertRaisesRegex(ValueError,'Chrome 상품 탭') as error:c.read_photo_manifest(page,'1MQPNWV001')
        self.assertNotIn('SECRET',str(error.exception));self.assertIsNone(error.exception.__cause__)

    def test_browser_manifest_http_login_timeout_and_bad_json_have_clear_errors(self):
        for result,message in (({'error':'http','status':403},'HTTP 403'),({'error':'json'},'로그인 상태'),({'error':'timeout'},'30초'),({'error':'origin'},'품번 불일치'),({'error':'empty'},'상품 사진'),({'error':'network'},'HTTPS 접속'),({'files':[]},'상품 사진 없음')):
            with self.subTest(result=result):
                page=Mock();page.evaluate.return_value=result
                with self.assertRaisesRegex(ValueError,message):c.read_photo_manifest(page,'1MQPNWV001')

    def test_changed_source_invalidates_the_persistent_old_tls_broker(self):
        old={'ready':True,'version':'old-api-request-client'};new={'ready':True,'version':c.broker_version(),'started':10**12}
        with tempfile.TemporaryDirectory() as folder:
            def request(info,path,*args,**kwargs):return {'ok':True,'version':info['version']}
            with patch.object(c,'broker_folder',return_value=Path(folder)),patch.object(c,'broker_info',side_effect=[old,new]),patch.object(c,'broker_request',side_effect=request) as requests,patch.object(c.subprocess,'Popen') as launch:
                self.assertIs(c.ensure_broker(Mock()),new)
            self.assertTrue(any(call.args[1]=='/stop' for call in requests.call_args_list));launch.assert_called_once()

    def test_expired_login_has_a_clear_failure(self):
        context,page=self.browser_context();page.locator.return_value.wait_for.side_effect=RuntimeError('not present');page.locator.return_value.count.return_value=1
        with self.assertRaisesRegex(ValueError,'로그인 필요'):c.read_browser_product(context,'1MQPNWV001')

    def test_persistent_connection_is_reused_without_a_new_approval(self):
        with tempfile.TemporaryDirectory() as folder:
            info={'ready':True,'version':c.broker_version()}
            with patch.object(c,'broker_folder',return_value=Path(folder)),patch.object(c,'broker_info',return_value=info),patch.object(c,'broker_request',return_value={'ok':True,'version':c.broker_version()}),patch.object(c.subprocess,'Popen') as launch:
                self.assertIs(c.ensure_broker(Mock()),info)
            launch.assert_not_called()

    def test_unselected_fields_do_not_download_images_or_emit_prices(self):
        ctx=Mock();ctx.enabled.return_value=False
        with patch.object(c,'check_public_image') as images:c.collect_product(ctx,self.payload,'1MQPNWV001','NA')
        images.assert_not_called();ctx.emit_result.assert_called_once();row=ctx.emit_result.call_args.args[0]
        self.assertEqual(row['color_code'],'NA')
        for key in ('size','price','regular_price','detail_page','main_image','additional_images'):self.assertNotIn(key,row)

    def test_missing_requested_color_is_distinct_from_missing_product(self):
        with self.assertRaisesRegex(ValueError,'요청 색상 없음'):c.collect_product(Mock(),self.payload,'1MQPNWV001','XX')

    def test_public_original_failure_does_not_fall_back_to_signed_urls(self):
        ctx=Mock();ctx.enabled.return_value=True
        with patch.object(c,'check_public_image',return_value=dict(status='inaccessible',reasons=['HTTP 403'])):
            with self.assertRaisesRegex(ValueError,'공개 원본 사진 접근 실패'):c.collect_product(ctx,self.payload,'1MQPNWV001','NA')
        ctx.emit_result.assert_not_called()

    def test_sdk_four_color_results_have_shared_size_scope_and_no_sale_price_guess(self):
        from crawler_sdk import CrawlContext
        meta=json.loads((ROOT/'brands/mountia_workbook.json').read_text('utf-8'));events=[]
        buf=io.BytesIO();Image.new('RGB',(800,800),'#334455').save(buf,'JPEG')
        def image(url,**kwargs):return dict(status='accessible',data=buf.getvalue()+url.encode(),width=800,height=800,format='JPEG')
        with tempfile.TemporaryDirectory() as folder:
            ctx=CrawlContext('unused',Path(folder)/'out.xlsx',0,['size','price','regular_price','main_image','additional_images','detail_page'],meta['output_headers'],lambda:None,lambda kind,**d:events.append((kind,d)),input_item={'품번':'1MQPNWV001'},mapping_mode='automatic')
            with patch.object(c,'check_public_image',side_effect=image):c.collect_product(ctx,self.payload,'1MQPNWV001');ctx.finish()
        rows=[dict(zip(meta['output_headers'],r['row'])) for kind,r in events if kind=='row' and not r.get('header')]
        self.assertEqual(len(rows),4)
        for row in rows:
            self.assertIsNone(row['판매가']);self.assertEqual(row['정상가'],118000)
            self.assertIn('색상별 재고 조합 미제공',row['사이즈 확인 범위'])
            self.assertEqual(row['상세페이지 HTML'].count('<img'),7)
            self.assertEqual(len(row['추가이미지'].split(',')),6)
            self.assertIn('공식 제품 설명 예시',row['상세페이지 HTML'])
            self.assertNotIn('평가 의견',row['상세페이지 HTML'])

    def test_fixture_contains_no_credentials_or_signed_urls(self):
        serialized=FIXTURE.read_text('utf-8')
        for word in ('X-Amz-Signature','Cookie','password','score_1','ts_save.asp'):
            self.assertNotIn(word,serialized)

    def test_metadata_hash_and_catalog_price_scope(self):
        meta=json.loads((ROOT/'brands/mountia_workbook.json').read_text('utf-8'))
        self.assertEqual(meta['code_hash'],hashlib.sha256((ROOT/'brands/mountia_workbook.py').read_bytes()).hexdigest())
        self.assertFalse(meta['capabilities']['price']['supported']);self.assertTrue(meta['capabilities']['regular_price']['supported'])
        self.assertEqual(meta['mapping_mode'],'automatic')


if __name__=='__main__':unittest.main()
