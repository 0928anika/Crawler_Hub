import copy
import hashlib
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

from PIL import Image,ImageDraw

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import cindy_naver_official as c
FIXTURE=ROOT/'tests/fixtures/cindy_naver'
CODE='CDTA26W01'
NUMBER='13760142231'


class Context:
    product_code=CODE
    def __init__(self,fields=('main_image','detail_page')):self.fields=fields;self.logs=[];self.errors=[];self.rows=[]
    def checkpoint(self):pass
    def stage(self,*args):pass
    def enabled(self,key):return key in self.fields
    def log(self,message,level='INFO'):self.logs.append((message,level))
    def fail_item(self,message):self.errors.append(message)
    def emit_unmapped(self,*args,**kwargs):self.rows.append((args,kwargs))


class CindyTests(unittest.TestCase):
    def setUp(self):
        self.product=json.loads((FIXTURE/'13760142231-product.json').read_text('utf-8'))
        self.source=(FIXTURE/'13760142231-body.html').read_text('utf-8')

    def search_page(self,text='',entries=None):
        page=Mock();page.url=c.search_url(CODE);page.goto.return_value.status=200
        page.content.return_value=(FIXTURE/'csr-search.html').read_text('utf-8')
        page.locator.return_value.inner_text.return_value=text
        page.locator.return_value.evaluate_all.side_effect=[entries or [],[]]
        return page

    def test_observed_empty_csr_state_uses_exact_product_card(self):
        page=self.search_page(entries=[dict(href=c.SITE+'/'+c.STORE+'/products/'+NUMBER,text='후드 점퍼 '+CODE)])
        self.assertEqual(c.state_from(page.content())['keywordSearch'],{})
        self.assertEqual(c.resolve_numbers(Context(),Mock(),CODE,page=page),[NUMBER])
        query=c.parse_qs(c.urlsplit(page.goto.call_args.args[0]).query)
        self.assertEqual(query['ignoreExp'],['1']);self.assertEqual(query['q'],[CODE])

    def test_zero_results_do_not_open_recommendations_or_other_models(self):
        page=self.search_page(text="'CDTA26W01'에 대한 검색 결과가 없습니다.",entries=[dict(href=c.SITE+'/'+c.STORE+'/products/123456789',text='CDTA26W06')])
        with self.assertRaisesRegex(ValueError,'검색 결과 0건'):c.resolve_numbers(Context(),Mock(),CODE,page=page)
        self.assertEqual(page.goto.call_count,1);page.locator.return_value.evaluate_all.assert_not_called()

    def test_corrected_query_is_not_misreported_as_no_products(self):
        page=self.search_page();state=c.state_from(page.content());state['keywordSearchCondition']['keyword']='다른검색어'
        page.content.return_value='<script>window.__PRELOADED_STATE__='+json.dumps(state)+'</script>'
        with self.assertRaisesRegex(ValueError,'검색어 원문 확인 실패'):c.resolve_numbers(Context(),Mock(),CODE,page=page)
        self.assertEqual(page.goto.call_count,2)

    def test_search_card_model_boundary_and_store_identity(self):
        entries=[dict(href=c.SITE+'/'+c.STORE+'/products/'+NUMBER,text=CODE),
                 dict(href=c.SITE+'/'+c.STORE+'/products/123456789',text=CODE+'0'),
                 dict(href=c.SITE+'/other/products/987654321',text=CODE)]
        self.assertEqual(c.matching_search_cards(entries,CODE),[NUMBER])
        c.verify_product(self.product,NUMBER)
        for change in (dict(id=123456789),dict(channel={'channelUid':'other'})):
            with self.assertRaises(ValueError):c.verify_product(dict(self.product,**change),NUMBER)
        with self.assertRaises(ValueError):c.store_slug('palmsprings_')

    def test_missing_chrome_opt_in_has_clear_error_without_launching_a_browser(self):
        with patch.object(c,'chrome_endpoint',return_value=None),patch.object(c.subprocess,'Popen') as spawn:
            with self.assertRaisesRegex(RuntimeError,'기존 Chrome 연결 설정 필요'):
                with c.naver_browser_session(Context()):pass
        spawn.assert_not_called()

    def test_connection_discovery_rejects_invalid_port_and_non_browser_path(self):
        with tempfile.TemporaryDirectory() as folder:
            profile=Path(folder);port=profile/'DevToolsActivePort'
            for value in ('70000\n/devtools/browser/abc','9222\n/other/path','not-a-port\n/devtools/browser/abc'):
                port.write_text(value,encoding='utf-8');self.assertIsNone(c.chrome_endpoint_once(profile))

    def test_ready_broker_is_reused_without_another_approval_process(self):
        info=dict(port=12345,token='test-connection-token-for-unit-test',ready=True,version=c.broker_version())
        with tempfile.TemporaryDirectory() as folder,patch.object(c,'broker_folder',return_value=Path(folder)),patch.object(c,'broker_info',return_value=info),patch.object(c,'broker_request',return_value=dict(ok=True,version=c.broker_version())),patch.object(c.subprocess,'Popen') as spawn:
            self.assertIs(c.ensure_broker(Context()),info)
        spawn.assert_not_called()

    def test_new_helper_uses_own_script_and_cleans_start_lock(self):
        info=dict(port=12345,token='test-connection-token-for-unit-test',ready=True,version=c.broker_version(),started=time.time()+10)
        with tempfile.TemporaryDirectory() as folder,patch.object(c,'broker_folder',return_value=Path(folder)),patch.object(c,'broker_info',side_effect=[None,info]),patch.object(c,'broker_request',return_value=dict(ok=True)),patch.object(c.subprocess,'Popen') as spawn:
            self.assertIs(c.ensure_broker(Context()),info)
            command=spawn.call_args.args[0];self.assertEqual(Path(command[2]).name,'cindy_naver_official.py');self.assertEqual(command[-1],'--existing-chrome-broker')
            self.assertFalse((Path(folder)/'starting.lock').exists())
            self.assertEqual(spawn.call_args.kwargs['stdout'],c.subprocess.DEVNULL)

    def test_helper_start_error_is_reported_and_does_not_leave_start_lock(self):
        info=dict(version=c.broker_version(),started=time.time()+10,error='기존 Chrome 연결 설정 필요')
        with tempfile.TemporaryDirectory() as folder,patch.object(c,'broker_folder',return_value=Path(folder)),patch.object(c,'broker_info',side_effect=[None,info]),patch.object(c.subprocess,'Popen'):
            with self.assertRaisesRegex(ValueError,'기존 Chrome 연결 실패'):c.ensure_broker(Context())
            self.assertFalse((Path(folder)/'starting.lock').exists())

    def test_background_emulation_spans_search_and_detail_then_releases_on_failure(self):
        browser=Mock();page=Mock();page.url=c.SITE+'/'+c.STORE;browser.pages=[page]
        session=browser.new_cdp_session.return_value
        def resolve(*args,**kwargs):
            self.assertIs(kwargs['page'],page);self.assertEqual(session.send.call_args.args,('Page.setWebLifecycleState',{'state':'active'}));return [NUMBER]
        with patch.object(c,'resolve_numbers',side_effect=resolve),patch.object(c,'read_product_page',side_effect=ValueError('[상세 본문 미로딩]')) as read:
            with self.assertRaisesRegex(ValueError,'상세 본문 미로딩'):c.collect_browser_items(Context(),browser,CODE)
        self.assertIs(read.call_args.kwargs['page'],page);session.detach.assert_called_once()
        self.assertEqual(session.send.call_args.args,('Emulation.setFocusEmulationEnabled',{'enabled':False}))
        page.bring_to_front.assert_not_called();browser.new_page.assert_not_called()

    def test_unrelated_user_tabs_are_never_navigated(self):
        browser=Mock();page=Mock();page.url='https://example.com/work';browser.pages=[page]
        with self.assertRaisesRegex(ValueError,'상품 탭 필요'):c.collect_browser_items(Context(),browser,CODE)
        browser.new_cdp_session.assert_not_called();page.goto.assert_not_called()

    def test_normal_csr_loading_does_not_ask_for_manual_login_but_http_restriction_does(self):
        for status in (200,403):
            page=Mock();page.url=c.SITE+'/'+c.STORE+'/products/'+NUMBER;page.is_closed.return_value=False;page.content.return_value='<html></html>'
            captured={};page.wait_for_timeout.side_effect=lambda _:captured.update(product=self.product)
            ctx=Context();c.wait_access(ctx,page,NUMBER,status,captured,timeout=1)
            self.assertEqual(any(level=='WARNING' for _,level in ctx.logs),status==403)

    def test_colors_stockout_sizes_and_independent_price_rules_preserved(self):
        colors,position,labels=c.color_rows(self.product)
        self.assertEqual(colors,[dict(color_code='09',color_name='BLACK'),dict(color_code='28',color_name='BROWN')])
        self.assertEqual(c.common_sizes(Context(),self.product,position,labels),'00S,00M,00L')
        self.assertEqual(c.common_price(Context(),self.product),49900)
        self.product['optionCombinations'][0]['price']=1000
        self.assertIsNone(c.common_price(Context(),self.product))

    def image_result(self):
        stream=io.BytesIO();Image.new('RGB',(800,1200),'white').save(stream,format='JPEG')
        return dict(status='accessible',data=stream.getvalue())

    def test_declared_proxy_is_decoded_without_guessing_and_banner_is_never_requested(self):
        urls=[node.get('data-src') or node['src'] for node in c.BeautifulSoup(self.source,'html.parser').select('img')]
        original,fallback=c.detail_candidate(urls[1])
        self.assertEqual(original,'https://img-studio.elandmall.com/Winstudio/CDTA26W01.jpg');self.assertEqual(fallback,urls[1])
        with patch.object(c,'public_image',return_value=self.image_result()) as image,patch.object(c,'ocr_many') as ocr:
            body=c.detail(Context(),self.product,{'renderContent':self.source},CODE,{})
        self.assertEqual(body.count('<img '),2);self.assertIn(original,body);self.assertIn('WO-SIZE.jpg',body)
        self.assertNotIn('BANNER',body);self.assertNotIn('proxy-smartstore',body);self.assertNotIn('<table',body)
        self.assertEqual(image.call_count,2);ocr.assert_not_called()

    def test_proxy_host_credentials_traversal_and_nonmatching_product_are_rejected(self):
        import base64
        for origin in ('evil.test/body.jpg','img-studio.elandmall.com.evil.test/Winstudio/CDTA26W01.jpg','user:pass@img-studio.elandmall.com/Winstudio/CDTA26W01.jpg','img-studio.elandmall.com/Winstudio/../secret.jpg'):
            encoded=base64.b64encode(origin.encode()).decode()
            with self.assertRaises(ValueError):c.detail_candidate('https://proxy-smartstore.naver.net/img/'+encoded)
        with self.assertRaises(ValueError):c.detail_candidate('https://proxy-smartstore.naver.net/img/not-valid-base64!')
        self.assertEqual(c.detail_role('https://img-studio.elandmall.com/Winstudio/CDTA26W06.jpg',CODE),'')

    def test_only_declared_proxy_can_be_fallback_if_original_is_unavailable(self):
        node=c.BeautifulSoup(self.source,'html.parser').select('img')[1];proxy=node.get('data-src') or node['src'];original,_=c.detail_candidate(proxy)
        with patch.object(c,'public_image',side_effect=[None,self.image_result()]) as image:
            chosen,picture=c.load_detail(Context(),original,proxy,{})
        self.assertEqual(chosen,proxy);self.assertEqual(picture.size,(800,1200))
        self.assertEqual([call.args[1] for call in image.call_args_list],[original,proxy])

    def test_uuid_body_ocr_drops_only_banner_and_preserves_order_and_size(self):
        body=(FIXTURE/'13751433810-body.html').read_text('utf-8')
        with patch.object(c,'public_image',return_value=self.image_result()),patch.object(c,'ocr_many',return_value=['상품 설명','상품 사진','상품 사진','배송 교환 반품 안내']):
            result=c.detail(Context(),self.product,{'renderContent':body},'CDTA26W06',{})
        urls=[node['src'] for node in c.BeautifulSoup(result,'html.parser').select('img')]
        originals=[node.get('data-src') or node['src'] for node in c.BeautifulSoup(body,'html.parser').select('img')]
        self.assertEqual(urls[:3],originals[:3]);self.assertNotIn(originals[3],urls);self.assertTrue(urls[-1].endswith('/WO-SIZE.jpg'))

    def test_banner_and_size_alone_are_not_accepted_as_product_detail(self):
        doc=c.BeautifulSoup(self.source,'html.parser');doc.select('img')[1].decompose()
        with patch.object(c,'public_image',return_value=self.image_result()):
            self.assertEqual(c.detail(Context(),self.product,{'renderContent':str(doc)},CODE,{}),'')

    def test_empty_body_fails_without_sending_only_table_or_empty_detail(self):
        ctx=Context()
        with patch.object(c,'broker_collect',return_value=[dict(product=self.product,source='')]):
            with self.assertRaisesRegex(RuntimeError,'상세 본문 미수집'):c.crawl(ctx)
        self.assertEqual(ctx.rows,[])

    def test_registration_hash_and_sdk_output_with_real_image_validation(self):
        from crawler_sdk import CrawlContext
        from openpyxl import load_workbook
        meta=json.loads((ROOT/'brands/cindy_naver_official.json').read_text('utf-8'))
        self.assertEqual(meta['code_hash'],hashlib.sha256((ROOT/'brands/cindy_naver_official.py').read_bytes()).hexdigest())
        events=[]
        def image(ctx,url,cache,detail=False):
            picture=Image.new('RGB',(1000,1300),'white');draw=ImageDraw.Draw(picture)
            draw.rectangle((150,100,850,1200),fill=tuple(hashlib.sha256(url.encode()).digest()[:3]));stream=io.BytesIO();picture.save(stream,format='JPEG')
            return dict(status='accessible',data=stream.getvalue())
        with tempfile.TemporaryDirectory() as folder:
            ctx=CrawlContext('unused',Path(folder)/'result.xlsx',0,['main_image','additional_images','detail_page','size','price'],meta['output_headers'],lambda:None,lambda kind,**data:events.append((kind,data)),input_item={'품번':CODE},mapping_mode='manual')
            with patch.object(c,'broker_collect',return_value=[dict(product=copy.deepcopy(self.product),source=self.source)]),patch.object(c,'public_image',side_effect=image):
                c.crawl(ctx);ctx.finish()
            book=load_workbook(Path(folder)/'result.xlsx',read_only=True,data_only=True);rows=list(book.active.values);book.close()
        self.assertEqual(len(rows),7)
        emitted=[data for kind,data in events if kind=='row' and not data.get('header')]
        self.assertTrue(all(len(row['unmapped']['colors'])==2 for row in emitted))
        records=[dict(zip(rows[0],row)) for row in rows[1:]]
        for row in records:
            self.assertEqual(row['품번'],CODE);self.assertEqual(row['사이즈'],'00S,00M,00L');self.assertEqual(row['판매가'],49900)
            self.assertEqual(row['상세페이지 HTML'].count('<img '),2);self.assertNotIn('BANNER',row['상세페이지 HTML'])


if __name__=='__main__':unittest.main()
