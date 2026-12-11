import copy
import hashlib
import importlib.util
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from email.message import Message
from unittest.mock import Mock,patch
from urllib.parse import parse_qs,urlsplit
from urllib.request import BaseHandler,build_opener
from urllib.response import addinfourl
from PIL import Image

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'app'))
spec=importlib.util.spec_from_file_location('mountia_identity_tests',ROOT/'brands/mountia_official.py');c=importlib.util.module_from_spec(spec);spec.loader.exec_module(c)
FIXTURE=ROOT/'tests/fixtures/mountia'


class MountiaTests(unittest.TestCase):
    def setUp(self):
        self.doc=c.parse((FIXTURE/'1MQPNWV001-NA.html').read_text('utf-8'))
        self.source=(FIXTURE/'1MQPNWV001-NA.html').read_text('utf-8')
        c._INDEX.update(ts=0,items={},pending={},errors=[])

    def test_category_requests_keep_public_brand_and_session_cookies(self):
        calls=[]
        class OfficialServer(BaseHandler):
            handler_order=100
            def https_open(self,request):
                calls.append((request.full_url,request.get_header('Cookie'),request.get_header('Referer')))
                headers=Message();headers['Content-Type']='text/html; charset=utf-8'
                if request.full_url==c.SITE+'/mountia/':
                    headers.add_header('Set-Cookie','hta_brand=mountia; Path=/')
                    headers.add_header('Set-Cookie','PHPSESSID=test-session; Path=/')
                else:
                    if 'hta_brand=mountia' not in (request.get_header('Cookie') or ''):
                        raise AssertionError('카테고리에 공개 브랜드 선택 쿠키가 전달되지 않음')
                response=addinfourl(io.BytesIO(b'<html></html>'),headers,request.full_url,200);response.msg='OK'
                return response
        def opener(*handlers):return build_opener(*handlers,OfficialServer())
        with patch.object(c,'_OPENER',None),patch.object(c,'_SESSION_READY',False),patch.object(c,'build_opener',side_effect=opener) as factory:
            for number in ('1584','1697'):
                c.fetch(Mock(),c.SITE+'/shop/big_section.php?cno1='+number)
            self.assertEqual(factory.call_count,1)
        self.assertEqual(len(calls),3)
        self.assertEqual(calls[0][0],c.SITE+'/mountia/')
        for _,cookie,referer in calls[1:]:
            self.assertIn('PHPSESSID=test-session',cookie)
            self.assertEqual(referer,c.SITE+'/mountia/')

    def test_verified_index_pages_are_reused_by_a_new_product_worker(self):
        pno='DF7211092F85527B4C7F5852C8508DE0'
        source='<a href="/mountia/shop/detail.php?pno='+pno+'"><img src="https://picweb.blackyak.com/workbook/2026_MQ/1MQTSWV003_BL/1MQTSWV003_BL_WMain_list_275_FRONT.jpg"></a>'
        with tempfile.TemporaryDirectory() as folder:
            ctx=Mock(output_dir=Path(folder))
            with patch.object(c,'INDEX_CATEGORIES',{'남성':'1584'}),patch.object(c,'INDEX_WAIT',0),patch.object(c,'fetch',side_effect=lambda ctx,url:(source if parse_qs(urlsplit(url).query)['page']==['1'] else '<html></html>',url)):
                c.from_index(ctx,'1MQTSWV003')
            spec=importlib.util.spec_from_file_location('mountia_next_worker',ROOT/'brands/mountia_official.py');next_worker=importlib.util.module_from_spec(spec);spec.loader.exec_module(next_worker)
            with patch.object(next_worker,'fetch',side_effect=AssertionError('완료한 목록을 새 프로세스에서 다시 조회함')):
                links=next_worker.from_index(ctx,'1MQTSWV003')
            self.assertEqual([parse_qs(urlsplit(url).query)['pno'][0] for url in links],[pno])
            cached=(Path(folder)/'mountia-public-index.json').read_text('utf-8')
            self.assertNotIn('Cookie',cached)
            self.assertNotIn('PHPSESSID',cached)

    def test_expired_wrong_revision_or_invalid_index_is_not_reused(self):
        original=dict(version=c.REVISION,site=c.SITE,ts=time.time(),pending={},items={'1MQTSWV003BL':['DF7211092F85527B4C7F5852C8508DE0']})
        cases=[dict(original,ts=time.time()-c.INDEX_TTL-1),dict(original,version='old'),dict(original,site='https://example.com'),dict(original,pending={'evil':'bad-page'}),dict(original,items={'1MQTSWV003BL':['../../not-a-product']})]
        with tempfile.TemporaryDirectory() as folder:
            ctx=Mock(output_dir=Path(folder));path=Path(folder)/'mountia-public-index.json'
            for data in cases:
                with self.subTest(data=data):
                    path.write_text(json.dumps(data),'utf-8')
                    self.assertFalse(c.load_index(ctx))

    def test_partial_category_failure_preserves_verified_pages_and_resumes_the_failed_page(self):
        source=(FIXTURE/'men-page2.html').read_text('utf-8')
        def fetch(ctx,url):
            if parse_qs(urlsplit(url).query)['page']==['1']:return source,url
            raise RuntimeError('HTTP 403')
        with tempfile.TemporaryDirectory() as folder:
            ctx=Mock(output_dir=Path(folder))
            with patch.object(c,'INDEX_CATEGORIES',{'남성':'1584'}),patch.object(c,'INDEX_WAIT',0),patch.object(c,'fetch',side_effect=fetch):
                self.assertTrue(c.from_index(ctx,'1MQPNWV001'))
                with self.assertRaisesRegex(ValueError,'품번 조회 미완료'):c.from_index(ctx,'1MQPNWV999')
            data=json.loads((Path(folder)/'mountia-public-index.json').read_text('utf-8'))
            self.assertEqual(data['pending'],{'1584':2})
            c._INDEX.update(ts=0,items={},pending={},errors=[])
            calls=[]
            def recovered(ctx,url):calls.append(parse_qs(urlsplit(url).query)['page'][0]);return '<html></html>',url
            with patch.object(c,'INDEX_CATEGORIES',{'남성':'1584'}),patch.object(c,'fetch',side_effect=recovered):
                self.assertEqual(c.from_index(ctx,'1MQPNWV999'),[])
            self.assertEqual(calls,['2'])

    def test_total_category_failure_has_a_connection_error(self):
        with patch.object(c,'INDEX_CATEGORIES',{'남성':'1584'}),patch.object(c,'fetch',side_effect=RuntimeError('HTTP 403')):
            with self.assertRaisesRegex(ValueError,'공식 목록 조회 실패'):c.from_index(Mock(),'1MQTSWV003')

    def test_duplicate_page_does_not_hide_a_published_later_page(self):
        pno='DF7211092F85527B4C7F5852C8508DE0';source=(FIXTURE/'men-page2.html').read_text('utf-8');calls=[]
        def fetch(ctx,url):
            page=int(parse_qs(urlsplit(url).query)['page'][0]);calls.append(page)
            if page==1:return source,url
            if page==2:return source+'<div id="paging_box"><a href="?page=3&cno1=1584">3</a></div>',url
            if page==3:return '<a href="/mountia/shop/detail.php?pno='+pno+'"><img src="https://picweb.blackyak.com/workbook/2026_MQ/1MQTSWV003_BL/1MQTSWV003_BL_WMain_list_275_FRONT.jpg"></a>',url
            return '<html></html>',url
        with patch.object(c,'INDEX_CATEGORIES',{'남성':'1584'}),patch.object(c,'INDEX_WAIT',0),patch.object(c,'fetch',side_effect=fetch):
            self.assertEqual(len(c.from_index(Mock(),'1MQTSWV003')),1)
        self.assertEqual(calls,[1,2,3])

    def test_actual_base_only_code_resolves_active_color_and_name(self):
        self.assertEqual(self.doc.select_one('.prd-desc__code-value').get_text(strip=True),'1MQPNWV001')
        record=c.identity(self.doc,'1MQPNWV001')
        self.assertEqual((record['product_code'],record['color_code'],record['color_name']),('1MQPNWV001','NA','NAVY'))
        self.assertEqual(record['product_name'],'누클리본딩팬츠#7')
        self.assertEqual(record['공식 전체 품번'],'1MQPNWV001NA')
        self.assertIsNone(c.identity(self.doc,'1MQPNWV002'))

    def test_actual_category_images_find_four_colors_without_product_name(self):
        items=c.list_items(c.parse((FIXTURE/'men-page2.html').read_text('utf-8')))
        hits=[r for r in items if r[1]=='1MQPNWV001']
        self.assertEqual(len(hits),4);self.assertEqual({r[2] for r in hits},{'NA','DN','CH','BK'})
        index={style+color:[pno] for pno,style,color in hits}
        c._INDEX.update(ts=time.time(),items=index)
        search_source=(FIXTURE/'1MQPNWV001-search.html').read_text('utf-8');calls=[]
        def fetch(ctx,url):calls.append(url);return search_source,url
        with patch.object(c,'fetch',side_effect=fetch):links=c.find_products(Mock(),'1MQPNWV001')
        self.assertEqual(len(links),4)
        self.assertTrue(all(parse_qs(urlsplit(url).query).get('search_str')==['1MQPNWV001'] for url in calls))

    def test_missing_active_chip_is_not_guessed_from_first_gallery_photo(self):
        self.doc.select_one('.prd-info__color-chip--active').decompose()
        with self.assertRaisesRegex(ValueError,'활성 색상칩'):c.identity(self.doc,'1MQPNWV001')

    def test_active_chip_and_current_gallery_must_agree(self):
        image=self.doc.select_one('.prd-thumb__item img')
        attribute='data-src' if image.get('data-src') else 'src'
        image[attribute]=image[attribute].replace('1MQPNWV001_NA','1MQPNWV001_BK')
        with self.assertRaisesRegex(ValueError,'일치하지 않습니다'):c.identity(self.doc,'1MQPNWV001')

    def test_chip_of_another_model_is_not_used(self):
        image=self.doc.select_one('.prd-info__color-chip--active img')
        image['src']=image['src'].replace('1MQPNWV001','1MQPNWV002')
        with self.assertRaisesRegex(ValueError,'활성 색상칩'):c.identity(self.doc,'1MQPNWV001')

    def test_original_full_sku_format_is_still_supported(self):
        self.doc.select_one('.prd-desc__code-value').string='1MQPNWV001NA'
        self.doc.select_one('.prd-info__color-chip--active').decompose()
        self.assertEqual(c.identity(self.doc,'1MQPNWV001')['color_code'],'NA')

    def test_real_soldout_sizes_and_prices_are_preserved(self):
        self.assertEqual(c.sizes(self.doc),'076,081,084,086,091,096,101')
        self.assertEqual(c.price(Mock(),self.doc),59000)
        self.assertEqual(c.price(Mock(),self.doc,True),118000)

    def test_sdk_collects_requested_color_by_code_only_after_empty_site_search(self):
        from crawler_sdk import CrawlContext
        meta=json.loads((ROOT/'brands/mountia_official.json').read_text('utf-8'));events=[]
        items=c.list_items(c.parse((FIXTURE/'men-page2.html').read_text('utf-8')))
        c._INDEX.update(ts=time.time(),items={style+color:[pno] for pno,style,color in items})
        buf=io.BytesIO();Image.new('RGB',(800,800),'#334455').save(buf,'JPEG')
        def fetch(ctx,url):
            return ((FIXTURE/'1MQPNWV001-search.html').read_text('utf-8') if 'search_result.php' in url else self.source),url
        def image(url,**kwargs):return dict(status='accessible',data=buf.getvalue()+url.encode(),width=800,height=800,format='JPEG',reasons=[])
        with tempfile.TemporaryDirectory() as folder:
            ctx=CrawlContext('unused',Path(folder)/'out.xlsx',0,['size','price','regular_price','main_image','additional_images','detail_page'],meta['output_headers'],lambda:None,lambda kind,**d:events.append((kind,d)),input_item={'품번':'1MQPNWV001_NA'},mapping_mode='automatic')
            with patch.object(c,'fetch',side_effect=fetch),patch.object(c,'check_public_image',side_effect=image):
                c.crawl(ctx);ctx.finish()
        rows=[dict(zip(meta['output_headers'],r['row'])) for kind,r in events if kind=='row' and not r.get('header')]
        self.assertEqual(len(rows),1);row=rows[0]
        self.assertEqual(row['색상코드'],'NA');self.assertEqual(row['상품명'],'누클리본딩팬츠#7')
        self.assertIn('1MQPNWV001_NA',row['대표이미지']);self.assertIn('<img',row['상세페이지 HTML'])
        self.assertEqual(row['사이즈'],'076,081,084,086,091,096,101')

    def test_metadata_script_hash_matches(self):
        meta=json.loads((ROOT/'brands/mountia_official.json').read_text('utf-8'))
        self.assertEqual(meta['code_hash'],hashlib.sha256((ROOT/'brands/mountia_official.py').read_bytes()).hexdigest())


if __name__=='__main__':unittest.main()
