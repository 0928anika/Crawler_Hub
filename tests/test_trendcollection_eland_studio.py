import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

from PIL import Image,ImageDraw

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import trendcollection_eland_studio as c

FIXTURE=ROOT/'tests/fixtures/trendcollection_eland'
CODE='TRTJ26TB1'
OFFICIAL=c.SITE+'/i/item?itemNo=2608539220&lowerVendNo=CN003558'
FALLBACK=c.SITE+'/i/item?itemNo=2610624608&lowerVendNo=LV20019235'


class Context:
    product_code=CODE
    def __init__(self,fields=('main_image','detail_page')):self.fields=fields;self.rows=[];self.errors=[];self.logs=[]
    def enabled(self,key):return key in self.fields
    def checkpoint(self):pass
    def stage(self,*args):pass
    def log(self,message,*args):self.logs.append(message)
    def fail_item(self,message):self.errors.append(message)
    def emit_unmapped(self,record,colors,url,shared_detail_html=''):self.rows.append((record,colors,url,shared_detail_html))


class TrendCollectionTests(unittest.TestCase):
    def setUp(self):
        self.data=json.loads((FIXTURE/'2608539220.json').read_text('utf-8'))
        self.other=json.loads((FIXTURE/'2610624608.json').read_text('utf-8'))

    def markup(self,data,url=OFFICIAL):
        return c.BeautifulSoup('<script>const itemDetailJson = '+json.dumps({'itemDetail':data})+';</script>','html.parser'),url

    def test_official_identity_brand_and_exact_model(self):
        self.assertEqual((c.VENDOR,c.BRAND_NO),('CN003558','1690000314'))
        with patch.object(c,'page',return_value=self.markup(self.data)):
            self.assertIsNotNone(c.product(Context(),OFFICIAL,CODE))
            self.assertIsNone(c.product(Context(),OFFICIAL,CODE[:-1]))
        for key,value in [('brandNo','1690000362'),('modelNo','TRTJ26TB10'),('lowerVendNo','OTHER')]:
            changed=copy.deepcopy(self.data);changed['itemMain'][key]=value
            with patch.object(c,'page',return_value=self.markup(changed)):
                self.assertIsNone(c.product(Context(),OFFICIAL,CODE))
        changed=copy.deepcopy(self.data);changed['itemMain']['itemNo']='1234567890'
        with patch.object(c,'page',return_value=self.markup(changed)):
            with self.assertRaisesRegex(c.CrawlError,'상품 ID 불일치'):c.product(Context(),OFFICIAL,CODE)

    def test_missing_inline_json_retries_without_becoming_no_product(self):
        blank=c.BeautifulSoup('<html></html>','html.parser'),OFFICIAL
        with patch.object(c,'page',side_effect=[blank,self.markup(self.data)]) as page:
            self.assertIsNotNone(c.product(Context(),OFFICIAL,CODE));self.assertEqual(page.call_count,2)

    def test_exact_official_product_prevents_opening_other_seller_products(self):
        with patch.object(c,'product',return_value=(self.data,OFFICIAL)) as product:
            selected,errors=c.select_products(Context(),[FALLBACK,OFFICIAL],CODE)
        self.assertEqual(selected,[(self.data,OFFICIAL)]);self.assertEqual(errors,[])
        self.assertEqual([call.args[1] for call in product.call_args_list],[OFFICIAL])

    def test_no_official_uses_every_matching_seller(self):
        other_url=FALLBACK.replace('LV20019235','LV26024123')
        with patch.object(c,'product',side_effect=lambda ctx,url,code:(self.other,url)) as product:
            selected,errors=c.select_products(Context(),[FALLBACK,other_url],CODE)
        self.assertEqual(len(selected),2);self.assertFalse(errors);self.assertEqual(product.call_count,2)

    def test_unrelated_official_search_hit_does_not_hide_exact_other_seller(self):
        with patch.object(c,'product',side_effect=[None,(self.other,FALLBACK)]):
            selected,errors=c.select_products(Context(),[OFFICIAL,FALLBACK],CODE)
        self.assertEqual(selected,[(self.other,FALLBACK)]);self.assertFalse(errors)

    def test_official_request_failure_never_becomes_other_seller_fallback(self):
        with patch.object(c,'product',side_effect=c.CrawlError('공식 상품 JSON 없음')) as product:
            with self.assertRaisesRegex(c.CrawlError,'공식 상품 조회 실패'):c.select_products(Context(),[OFFICIAL,FALLBACK],CODE)
        self.assertEqual(product.call_count,1)

    def test_search_reads_all_pages_before_seller_selection(self):
        def markup(link):return c.BeautifulSoup('<span data-searchresult-total>2</span><a class="ui-item__link" href="'+link+'">item</a>','html.parser'),c.SITE+'/s/srch'
        with patch.object(c,'page',side_effect=[markup(FALLBACK),markup(OFFICIAL)]) as page:
            self.assertEqual(c.search(Context(),CODE),[FALLBACK,OFFICIAL]);self.assertEqual(page.call_count,2)

    def test_public_connection_prefers_dns_ipv4_but_retains_ipv6_fallback(self):
        ipv6=(c.socket.AF_INET6,c.socket.SOCK_STREAM,6,'',('2001:db8::1',443,0,0))
        ipv4=(c.socket.AF_INET,c.socket.SOCK_STREAM,6,'',('192.0.2.1',443))
        with patch.object(c.socket,'getaddrinfo',return_value=[ipv6,ipv4]),patch.object(c.socket,'socket',return_value=Mock()) as create:
            result=c.public_connection(Context(),c.time.monotonic()+20,('item.elandrs.com',443))
        self.assertEqual(create.call_args.args[0],c.socket.AF_INET);self.assertIs(result,create.return_value)
        failed=Mock();failed.connect.side_effect=OSError('unreachable');success=Mock()
        with patch.object(c.socket,'getaddrinfo',return_value=[ipv6,ipv4]),patch.object(c.socket,'socket',side_effect=[failed,success]) as create:
            self.assertIs(c.public_connection(Context(),c.time.monotonic()+20,('item.elandrs.com',443)),success)
        self.assertEqual([call.args[0] for call in create.call_args_list],[c.socket.AF_INET,c.socket.AF_INET6]);failed.close.assert_called_once()

    def test_actual_option_names_codes_and_display_only_option(self):
        rows=json.loads((FIXTURE/'2608539220-options.json').read_text('utf-8'))
        self.assertEqual(c.color_rows(rows),[dict(color_name='GREY',color_code='03'),dict(color_name='BLUE',color_code='60')])
        with self.assertRaisesRegex(c.CrawlError,'실제 색상 옵션 없음'):c.color_rows([rows[-1]])

    def test_option_api_uses_the_actual_seller_and_checks_response_identity(self):
        main=self.other['itemMain'];payload=dict(resultCode='200',data=dict(itemOption=[dict(itemNo=main['itemNo'],lowerVendNo=main['lowerVendNo'],itemOptionTcode='10',itemOptionName='09 BLACK')]))
        with patch.object(c,'fetch',return_value=(json.dumps(payload).encode(),c.SITE+'/v1/item/option/api','application/json')) as fetch:
            c.options(Context(),main)
        self.assertEqual(c.parse_qs(c.urlsplit(fetch.call_args.args[1]).query)['lowerVendNo'],[main['lowerVendNo']])
        payload['data']['itemOption'][0]['lowerVendNo']='OTHER'
        with patch.object(c,'fetch',return_value=(json.dumps(payload).encode(),c.SITE+'/v1/item/option/api','application/json')):
            with self.assertRaisesRegex(c.CrawlError,'옵션 판매자/상품 ID 불일치'):c.options(Context(),main)

    def test_product_name_keeps_qualifiers_and_removes_brand_campaign_and_store(self):
        cases=[('[이랜드위크] 일자 와이드 인생 데님 (기본기장) TRTJ26TB1','일자 와이드 인생 데님 (기본기장)'),
               ('트렌드컬렉션 리본 패딩 베스트 TRVP26T01_쇼핑점','리본 패딩 베스트'),
               ('트렌드컬렉션 에센셜 니트 TRKA26151_NC중앙로역점','에센셜 니트')]
        for name,expected in cases:
            code=CODE if 'TRTJ' in name else 'TRVP26T01' if 'TRVP' in name else 'TRKA26151'
            self.assertEqual(c.clean_name(name,code),expected)

    def test_fallback_studio_gate_and_individual_gallery_checks(self):
        main=copy.deepcopy(self.other['itemMain']);main['itemImage']=[dict(imageDcode='010',imagePath='front.jpg'),dict(imageDcode='030',imagePath='store.jpg')]
        def info(ctx,url,cache):return ('JPEG',1000,1300,False,url,'','front' in url)
        with patch.object(c,'image_info',side_effect=info):
            self.assertTrue(c.studio_product(Context(),main,{}));self.assertEqual([url for url,_ in c.gallery(Context(),main,{})],['https://item.elandrs.com/front.jpg'])
        with patch.object(c,'image_info',return_value=('JPEG',1000,1300,False,'hash','',False)):
            self.assertFalse(c.studio_product(Context(),main,{}));main['lowerVendNo']=c.VENDOR;self.assertEqual(len(c.gallery(Context(),main,{})),2)

    def test_studio_background_accepts_packshot_and_rejects_patterned_wall(self):
        clean=Image.new('RGB',(800,1000),'white');ImageDraw.Draw(clean).rectangle((180,130,620,900),fill='navy')
        self.assertTrue(c.studio_background(clean)[0])
        wall=clean.copy();draw=ImageDraw.Draw(wall)
        for y in range(0,1000,20):draw.line((0,y,800,y),fill='gray',width=2)
        self.assertFalse(c.studio_background(wall)[0])

    def test_official_uuid_body_is_preserved_with_shared_size_without_model_on_each_cut(self):
        with patch.object(c,'detail_image',return_value=Image.new('RGB',(800,1200),'white')),patch.object(c,'ocr_many',side_effect=lambda ctx,images:['GREY FREE']*len(images)):
            parts=c.detail(Context(),self.data,CODE,{})
        self.assertEqual(len(parts),6);self.assertEqual(parts[-1][0],'size');self.assertIn('WO-SIZE.jpg',parts[-1][1])
        self.assertTrue(all(role=='photo' for role,_ in parts[:-1]))

    def test_seller_banners_announced_images_and_external_host_are_excluded(self):
        data=copy.deepcopy(self.other);root='https://shop-phinf.pstatic.net/2026/'
        data['itemDesc']['itemDescdocumentCon']=''.join('<img src="'+url+'">' for url in [root+'product.jpg',root+'uuid-notice.jpg',root+'footer.jpg',root+'announced.jpg','https://evil.test/photo.jpg'])
        data['itemDesc']['itemAnnounceList']=[dict(itemAnnounceCon='<img src="'+root+'announced.jpg">')]
        with patch.object(c,'detail_image',return_value=Image.new('RGB',(800,1200),'white')),patch.object(c,'ocr_many',return_value=['상품 사진','교환 반품 배송 안내']):
            parts=c.detail(Context(),data,'TRVP26T01',{})
        self.assertEqual(parts,[('photo','<img src="'+root+'product.jpg">')])
        for host in ('shop-phinf.pstatic.net.evil.test','127.0.0.1',None):self.assertFalse(c.detail_image_host(host))

    def test_fallback_collects_all_photos_but_one_detail_and_deduplicates_by_bytes(self):
        ctx=Context();data=copy.deepcopy(self.data);data['itemMain']['lowerVendNo']='OTHER'
        with patch.object(c,'search',return_value=[FALLBACK,FALLBACK+'1']),patch.object(c,'select_products',return_value=([(data,FALLBACK),(data,FALLBACK+'1')],[])),patch.object(c,'studio_product',return_value=True),patch.object(c,'options',return_value=[dict(itemOptionTcode='10',itemOptionName='03 GREY')]),patch.object(c,'gallery',side_effect=[[('https://item.elandrs.com/a.jpg','same')],[('https://item.elandrs.com/a2.jpg','same'),('https://item.elandrs.com/b.jpg','different')]]),patch.object(c,'detail',return_value=[('photo','<img src="https://item.elandrs.com/one-body.jpg">')]) as detail:
            c.crawl(ctx)
        self.assertEqual(len(ctx.rows),2);self.assertEqual(detail.call_count,1)
        self.assertTrue(all(row[0]['detail_page']=='<img src="https://item.elandrs.com/one-body.jpg">' for row in ctx.rows))

    def test_empty_search_wrong_identity_and_no_studio_have_distinct_failures(self):
        with patch.object(c,'search',return_value=[]):
            with self.assertRaisesRegex(c.CrawlError,'품번 검색 결과 없음'):c.crawl(Context())
        with patch.object(c,'search',return_value=[FALLBACK]),patch.object(c,'select_products',return_value=([],[])):
            with self.assertRaisesRegex(c.CrawlError,'정확한 품번 일치 상품 없음'):c.crawl(Context())
        with patch.object(c,'search',return_value=[FALLBACK]),patch.object(c,'select_products',return_value=([(self.other,FALLBACK)],[])),patch.object(c,'studio_product',return_value=False):
            with self.assertRaisesRegex(c.CrawlError,'스튜디오컷 없음'):c.crawl(Context())

    def test_size_chart_only_is_not_successful_product_detail(self):
        ctx=Context()
        with patch.object(c,'search',return_value=[OFFICIAL]),patch.object(c,'select_products',return_value=([(self.data,OFFICIAL)],[])),patch.object(c,'options',return_value=[dict(itemOptionTcode='10',itemOptionName='03 GREY')]),patch.object(c,'gallery',return_value=[('https://item.elandrs.com/a.jpg','hash')]),patch.object(c,'detail',return_value=[('size','<img src="https://img-studio.elandmall.com/Winstudio/WO-SIZE.jpg">')]):
            with self.assertRaisesRegex(c.CrawlError,'상세페이지 수집 실패'):c.crawl(ctx)

    def test_registration_hash_and_real_sdk_output(self):
        from registry import get_brand
        from crawler_sdk import CrawlContext
        from openpyxl import load_workbook
        meta=get_brand('trendcollection_eland_studio');self.assertTrue(meta['available']);self.assertEqual(meta['mapping_mode'],'manual')
        self.assertEqual(meta['code_hash'],hashlib.sha256((ROOT/'brands/trendcollection_eland_studio.py').read_bytes()).hexdigest())
        with tempfile.TemporaryDirectory() as folder:
            ctx=CrawlContext('unused',Path(folder)/'result.xlsx',0,['main_image','detail_page'],meta['output_headers'],lambda:None,lambda *args,**kwargs:None,input_item={'품번':CODE},mapping_mode='manual')
            with patch.object(c,'search',return_value=[OFFICIAL]),patch.object(c,'select_products',return_value=([(self.data,OFFICIAL)],[])),patch.object(c,'options',return_value=json.loads((FIXTURE/'2608539220-options.json').read_text('utf-8'))),patch.object(c,'gallery',return_value=[('https://item.elandrs.com/a.jpg','hash')]),patch.object(c,'detail',return_value=[('photo','<img src="https://item.elandrs.com/body.jpg">')]):
                c.crawl(ctx);ctx.finish()
            book=load_workbook(Path(folder)/'result.xlsx',read_only=True,data_only=True);rows=list(book.active.values);book.close()
            self.assertEqual(len(rows),2);self.assertEqual(rows[1][0],CODE);self.assertEqual(rows[1][1],'일자 와이드 인생 데님 (기본기장)')


if __name__=='__main__':unittest.main()
