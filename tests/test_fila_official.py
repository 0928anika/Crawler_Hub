import copy
import hashlib
import io
import json
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock,patch
from urllib.parse import parse_qs,urlsplit

from bs4 import BeautifulSoup
from openpyxl import load_workbook
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import fila_official as c
import fila_images
from crawler_sdk import CrawlContext

FIXTURE=ROOT/'tests/fixtures/fila'
BASE='FS264DJ01U003'


class Context:
    def __init__(self,fields=()):self.fields=fields;self.logs=[]
    def enabled(self,key):return key in self.fields
    def checkpoint(self):pass
    def log(self,message,level='INFO'):self.logs.append((message,level))


class FilaTests(unittest.TestCase):
    def setUp(self):
        self.html={code:(FIXTURE/(code+'.html')).read_text('utf-8') for code in ('041','091','586')}
        self.search=(FIXTURE/'search.html').read_text('utf-8')
        self.meta=json.loads((ROOT/'brands/fila_official.json').read_text('utf-8'))

    def data(self,code='041'):return c.parse_product(self.html[code],'1100'+BASE.lower()+code,BASE)

    def test_base_full_handle_and_official_url_inputs(self):
        self.assertEqual(c.input_code(BASE),(BASE,None))
        self.assertEqual(c.input_code(BASE+'041'),(BASE,BASE+'041'))
        self.assertEqual(c.input_code('1100'+BASE+'041'),(BASE,BASE+'041'))
        self.assertEqual(c.input_code(c.SITE+'/products/1100'+BASE.lower()+'041?variant=123'),(BASE,BASE+'041'))
        for invalid in ('FS264DJ01U0030',BASE+'0410','https://evil.test/products/1100'+BASE+'041','https://user@www.fila.co.kr/products/1100'+BASE+'041','https://www.fila.co.kr/collections/all'):
            with self.subTest(invalid=invalid):
                with self.assertRaises(c.CrawlError):c.input_code(invalid)

    # 2026-12-30 공홈에서 받은 상품 페이지(필요한 부분만): 주소 → 기본 품번, 색상코드, 색상명, 첫·끝 사이즈, 판매가
    LINES={'1170fi254wb13f001001':('FI254WB13F001','001','BLACK','85(XS)','100(L)',19900),
           '1170fi263dr07f006-31639':('FI263DR07F006','639','RED/WINE','90(S)','100(L)',14000),
           '1170fi4bah1447flbe':('FI4BAH1447F','LBE','LIGHT BEIGE','75A','85C',24000),
           '1200fk271jk07x001260':('FK271JK07X001','260','BEIGE','120','155',159000),
           '1200fk271bc07g001541':('FK271BC07G001','541','PURPLE','000(Free)','000(Free)',49900),
           '1260fv4drh1201fchk':('FV4DRH1201F','CHK','CHALK','090','105',9200),
           '11001xm02348h063':('1XM02348H','063','Grey / White / White','220','290',109000),
           '1100fs263ru04x003461':('FS263RU04X003','461','BLUE,BLACK,BLACK','230','290',179000)}

    def test_underwear_kids_and_older_codes_seen_on_the_live_shop(self):
        for handle,(base,code,color,first,last,price) in self.LINES.items():
            with self.subTest(handle=handle):
                full=handle[4:].upper()
                self.assertEqual(c.split_handle(handle),(full,base,code))
                for value in (full,handle,c.SITE+'/products/'+handle+'?variant=1'):
                    self.assertEqual(c.input_code(value),(base,full));self.assertEqual(c.direct_handle(value,full),handle)
                self.assertEqual(c.input_code(base),(base,None))
                data=c.parse_product((FIXTURE/(handle+'.html')).read_text('utf-8'),handle,base)
                row=c.record_for(Context(('size','price')),data,dict(url='url'),{});sizes=row['size'].split(',')
                self.assertEqual((row['product_code'],row['color_code'],row['color_name'],sizes[0],sizes[-1],row['price']),(base,code,color,first,last,price))
                self.assertGreaterEqual(len(data['gallery']),5)
                self.assertTrue(all(c.split_handle(other)[1]==base for other in data['siblings']))

    def test_short_underwear_style_finds_its_colors_but_normal_styles_stay_exact(self):
        self.assertEqual(c.input_code('fi4bah1447'),('FI4BAH1447',None))
        page='<script>{"handle":"1170fi4bah1447fpgr"},{"handle":"1170fi4bah1447flbe"},{"handle":"1170fi4drh1447flbe"}</script>'
        self.assertEqual(c.search_handles(page,'FI4BAH1447'),['1170fi4bah1447flbe','1170fi4bah1447fpgr'])
        self.assertFalse(c.same_style('FS264DJ01U003A','FS264DJ01U003'))

    def test_unknown_line_number_is_found_by_the_official_search(self):
        handle='1290'+BASE.lower()+'041';page=self.html['041'].replace('1100'+BASE,'1290'+BASE).replace('1100'+BASE.lower(),'1290'+BASE.lower())
        read=[]
        class Client:
            def read(self,url,detail=False):
                read.append(urlsplit(url).path)
                if '/search' in url:return dict(html='<script>{"handle":"'+handle+'"},{"handle":"'+handle[:-3]+'091"}</script>',url=url,sizes='')
                if not url.endswith(handle):raise c.CrawlError('[공식 상품 페이지 없음] HTTP 404')
                return dict(html=page,url=url,sizes='')
        @contextmanager
        def browser(ctx):yield Client()
        ctx=Mock(product_code=BASE+'041');ctx.enabled.side_effect=('price',).__contains__
        with patch.object(c,'browser_client',browser):c.crawl(ctx)
        self.assertEqual(read,['/products/1100'+BASE.lower()+'041','/search','/products/'+handle])
        ctx.fail_item.assert_not_called();self.assertEqual(ctx.emit_result.call_args.args[0]['color_code'],'041')

    def test_pages_are_spaced_after_the_first_one(self):
        page=Mock(url='https://www.fila.co.kr/search');page.goto.return_value.status=200;page.content.return_value='<html></html>'
        client=c.BrowserClient(Context(),page);waits=[]
        with patch.object(c.time,'sleep',waits.append):
            client.read(c.SITE+'/search?q=a');self.assertEqual(waits,[])
            client.read(c.SITE+'/search?q=b')
        self.assertAlmostEqual(sum(waits),c.PAGE_GAP)

    def test_declared_search_handles_find_three_colors_even_when_only_one_card_is_rendered(self):
        self.assertEqual(c.search_handles(self.search,BASE),['1100'+BASE.lower()+code for code in ('041','091','586')])
        raw=self.search+'<script>{"handle":"1100'+BASE+'0410"}</script><a href="https://evil.test/products/1100'+BASE+'999">wrong</a>'
        self.assertEqual(c.search_handles(raw,BASE),c.search_handles(self.search,BASE))

    def test_zero_search_ignores_recommendations_and_similar_models(self):
        raw='<title>검색: 품번의 검색 결과 0개</title>'+self.search
        self.assertEqual(c.search_handles(raw,BASE),[])
        self.assertEqual(c.search_handles(self.search,'FS264DJ01U004'),[])

    def test_official_color_and_product_identity_match_all_three_observed_pages(self):
        for code,name in [('041','GRAY/DARK GRAY'),('091','GRAY/SILVER'),('586','PURPLE/LAVENDER')]:
            data=self.data(code);self.assertEqual((data['code'],data['color_code'],data['color']),(BASE,code,name))
            self.assertEqual(len(data['siblings']),3);self.assertEqual(len(data['gallery']),12);self.assertEqual(len(data['models']),6)

    def test_foreign_product_color_and_option_skus_fail_before_emitting_rows(self):
        for before,after in [('data-crema-product-code="1100'+BASE+'041"','data-crema-product-code="1100'+BASE+'091"'),('색상 : 041','색상 : 091'),('1100'+BASE+'0412XL','1100'+BASE+'0912XL')]:
            with self.subTest(before=before):
                with self.assertRaises(c.CrawlError):c.parse_product(self.html['041'].replace(before,after),'1100'+BASE.lower()+'041',BASE)

    def test_thumbnail_crop_removed_version_and_original_path_preserved(self):
        raw='//www.fila.co.kr/cdn/shop/files/a%20b.jpg?crop=center&height=1100&v=123&width=1100'
        url=c.image_url(raw);self.assertEqual(parse_qs(urlsplit(url).query),{'v':['123']});self.assertIn('a%20b.jpg',url)
        for raw in ('https://evil.test/cdn/shop/files/a.jpg',c.SITE+'/cdn/shop/t/4/assets/banner.jpg',c.SITE+'/cdn/shop/files/gift.jpg','data:image/jpeg;base64,xxx'):
            self.assertEqual(c.image_url(raw),'')

    def test_image_url_200_boundary_is_checked_after_canonicalization(self):
        prefix=c.SITE+'/cdn/shop/files/';source=prefix+'a'*(200-len(prefix)-4)+'.jpg'
        self.assertEqual(len(c.image_url(source)),200);ctx=Context()
        self.assertEqual(c.image_url(source+'a',ctx),'');self.assertTrue(ctx.logs)

    def test_only_current_color_model_files_enter_details(self):
        data=self.data();self.assertTrue(all(('1100'+BASE+'041_') in url for url in data['models']))
        self.assertFalse(any('fl32173' in url or BASE+'091' in url or BASE+'586' in url for url in data['models']))

    def test_sizes_keep_leading_zeros_and_stockout_options(self):
        data=self.data();data['offers'][0]['availability']='https://schema.org/OutOfStock'
        row=c.record_for(Context(('size',)),data,dict(url=c.SITE+'/products/1100'+BASE.lower()+'041'),{})
        self.assertEqual(row['size'],'M(095),L(100),XL(105),2XL(110),WS(W85),WM(W90)')

    def test_public_and_independent_regular_prices_ignore_coupons(self):
        data=self.data();ctx=Context(('price','regular_price','category'))
        row=c.record_for(ctx,data,dict(url='url'),{})
        self.assertEqual((row['price'],row['regular_price']),(259000,259000));self.assertIn('아우터',row['category'])
        data['variant'].pop('compare_at_price');self.assertIsNone(c.record_for(ctx,data,dict(url='url'),{})['regular_price'])
        data['offers'][0]['price']=258000;self.assertIsNone(c.record_for(ctx,data,dict(url='url'),{})['price'])

    def test_notices_include_concrete_product_fields_but_no_marketing_sections(self):
        data=self.data();rows=dict(c.notice_rows(data['doc']))
        self.assertEqual(len(rows),8);self.assertIn('나일론 100%',rows['제품소재']);self.assertEqual(rows['제조국'],'베트남')
        self.assertIn('1577-3472',rows['A/S']);self.assertEqual(c.fit_rows(data['main']),[])

    def test_size_table_sanitization_preserves_cells_and_spans(self):
        raw='<script>bad()</script><table class="js-global-size-table"><tr><th rowspan="2">사이즈</th><th>가슴</th></tr><tr><td onclick="bad()">M(095)</td><td>58</td></tr></table>'
        clean=c.clean_size_tables(raw);self.assertIn('rowspan="2"',clean);self.assertIn('M(095)',clean);self.assertNotIn('onclick',clean);self.assertNotIn('script',clean)
        self.assertEqual(c.clean_size_tables('<div>loading</div>'),'')
        self.assertEqual(c.clean_size_tables('<table class="fila-table"><tr><th>여성 사이즈</th></tr><tr><td>일반 안내</td></tr></table>'),'')

    def test_actual_product_measurements_exclude_generic_children_and_underwear_charts(self):
        cleaned=c.clean_size_tables((FIXTURE/'size-frame.html').read_text('utf-8'))
        doc=BeautifulSoup(cleaned,'html.parser');self.assertEqual(len(doc.select('table')),1)
        self.assertIn('총기장',doc.get_text());self.assertIn('M(095)',doc.get_text());self.assertIn('60.5',doc.get_text())
        self.assertNotIn('키즈',doc.get_text());self.assertEqual(len(doc.select('tr')),7)

    def test_image_connection_reset_recovers_with_bounded_retry(self):
        stream=io.BytesIO();Image.new('RGB',(1000,1000),'black').save(stream,format='JPEG')
        good=dict(status='accessible',data=stream.getvalue());unknown=dict(status='unknown',reasons=['WinError 10054'])
        cache={};ctx=Context();url=c.SITE+'/cdn/shop/files/test.jpg'
        with patch.object(fila_images,'check_public_image',side_effect=[copy.deepcopy(unknown),copy.deepcopy(unknown),good]) as check,patch.object(fila_images.time,'sleep'):
            c.checked_images(ctx,[url],cache)
        self.assertEqual(check.call_count,3);self.assertEqual(cache[url]['status'],'accessible');self.assertEqual(cache[url]['attempts'],3)
        self.assertTrue(all(call.kwargs['timeout']==6 and call.kwargs['retries']==0 and call.kwargs['tls_compatibility'] for call in check.call_args_list))

    def test_missing_image_is_not_retried_as_a_transient_failure(self):
        with patch.object(fila_images,'check_public_image',return_value=dict(status='inaccessible',reasons=['404'])) as check:
            cache={};c.checked_images(Context(),[c.SITE+'/cdn/shop/files/missing.jpg'],cache)
        self.assertEqual(check.call_count,1)

    def fake_assets(self,ctx,urls,cache):
        for url in urls:
            if url in cache:continue
            stream=io.BytesIO();color=tuple(hashlib.sha256(url.encode()).digest()[:3]);Image.new('RGB',(1000,1200),color).save(stream,format='JPEG')
            data=stream.getvalue();cache[url]=dict(status='accessible',data=data,digest=hashlib.sha256(data).hexdigest())

    def run_sdk(self,code=BASE,selected=None,read_error=None,assets=None):
        events=[];requests=[];selected=selected if selected is not None else ['size','price','regular_price','category','main_image','additional_images','detail_page']
        case=self
        class Client:
            def read(self,url,detail=False):
                requests.append((url,detail))
                if urlsplit(url).path=='/search':return dict(html=case.search,url=url,sizes='')
                if read_error:raise c.CrawlError(read_error)
                color=url[-3:];return dict(html=case.html[color],url=url,sizes='')
        @contextmanager
        def browser(ctx):yield Client()
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'result.xlsx';ctx=CrawlContext('unused',path,0,selected,self.meta['output_headers'],lambda:None,lambda kind,**data:events.append((kind,data)),input_item={'품번':code},mapping_mode='automatic')
            with patch.object(c,'browser_client',side_effect=browser),patch.object(c,'checked_images',side_effect=assets or self.fake_assets):
                c.crawl(ctx);ctx.finish()
            book=load_workbook(path,read_only=True,data_only=True);sheet=list(book.active.values);book.close()
        return [dict(zip(sheet[0],values)) for values in sheet[1:]],requests,events

    def test_sdk_base_three_colors_five_extras_clean_details_and_excel(self):
        rows,requests,events=self.run_sdk();self.assertEqual(len(rows),3);self.assertEqual(len(requests),4)
        self.assertTrue(all(not data.get('unmapped') for kind,data in events if kind=='row' and not data.get('header')))
        for row in rows:
            self.assertEqual(row['품번'],BASE);self.assertEqual(len(row['추가이미지'].split(',')),5)
            self.assertEqual((row['판매가'],row['정상가']),(259000,259000))
            self.assertLessEqual(len(row['대표이미지']),200);self.assertNotIn('crop=',row['대표이미지'])
            doc=BeautifulSoup(row['상세페이지 HTML'],'html.parser');images=[node['src'] for node in doc.select('img')]
            self.assertEqual(len(images),18);self.assertIn(row['대표이미지'],images)
            self.assertEqual(len(doc.select('table')),1);self.assertIn('베트남',doc.get_text())
            for token in ('사은품','배송','프로모션','fl32173'):
                self.assertNotIn(token,row['상세페이지 HTML'])

    def test_full_code_and_url_collect_only_the_requested_color(self):
        for code in (BASE+'091',c.SITE+'/products/1100'+BASE.lower()+'586'):
            with self.subTest(code=code):
                rows,requests,_=self.run_sdk(code,selected=['size'])
                self.assertEqual(len(rows),1);self.assertEqual(len(requests),1);self.assertNotIn('/search',requests[0][0])
                self.assertFalse(requests[0][1])

    def test_unselected_images_do_not_download_or_open_measurement_modal(self):
        def no_images(*args):self.fail('Unselected image network request')
        rows,requests,_=self.run_sdk(selected=['price','regular_price'],assets=no_images)
        self.assertEqual(len(rows),3);self.assertTrue(all(not detail for _,detail in requests));self.assertTrue(all(not row.get('대표이미지') for row in rows))

    def test_one_valid_gallery_image_fills_all_five_extra_slots(self):
        def assets(ctx,urls,cache):
            self.fake_assets(ctx,urls,cache);first=next(iter(urls))
            for url in urls:
                if url!=first:cache[url]=dict(status='inaccessible',reasons=['404'])
        rows,_,_=self.run_sdk(BASE+'041',assets=assets)
        self.assertEqual(rows[0]['추가이미지'].split(','),[rows[0]['대표이미지']]*5)
        self.assertEqual(rows[0]['상세페이지 HTML'].count('<img '),1)

    def test_access_restriction_stops_without_trying_other_colors(self):
        with self.assertRaisesRegex(c.CrawlError,'공식몰 접근 제한'):
            self.run_sdk(read_error='[공식몰 접근 제한] HTTP 429 · 60초 후 재시도')

    def test_browser_reports_retry_after_without_immediate_retry(self):
        page=Mock();page.goto.return_value.status=429;page.goto.return_value.headers={'retry-after':'60'}
        with self.assertRaisesRegex(c.CrawlError,'60초 후 재시도'):c.BrowserClient(Context(),page).read(c.SITE+'/products/1100'+BASE.lower()+'041')
        self.assertEqual(page.goto.call_count,1)

    def test_missing_product_is_distinct_from_access_restriction(self):
        page=Mock();page.goto.return_value.status=404;page.goto.return_value.headers={}
        with self.assertRaisesRegex(c.CrawlError,'공식 상품 페이지 없음'):c.BrowserClient(Context(),page).read(c.SITE+'/products/1100'+BASE.lower()+'041')

    def test_missing_gallery_cannot_export_only_a_notice_table(self):
        data=self.data();data['gallery']=[];data['models']=[]
        with patch.object(c,'checked_images'):
            with self.assertRaisesRegex(c.CrawlError,'갤러리 사진'):c.record_for(Context(('main_image','detail_page')),data,dict(url='url'),{})

    def test_registration_hash_and_automatic_mapping(self):
        self.assertEqual(self.meta['id'],'fila_official');self.assertEqual(self.meta['mapping_mode'],'automatic');self.assertEqual(self.meta['additional_image_count'],5)
        self.assertEqual(self.meta['code_hash'],hashlib.sha256((ROOT/'brands/fila_official.py').read_bytes()).hexdigest())


if __name__=='__main__':unittest.main()
