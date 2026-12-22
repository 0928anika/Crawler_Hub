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
import bestibelli_official as c
FIXTURE=ROOT/'tests/fixtures/bestibelli_naver'
CODE='BPDJX7626'
NUMBER='13763163321'


class Context:
    product_code=CODE
    def __init__(self,fields=('main_image','detail_page')):self.fields=fields;self.logs=[];self.errors=[];self.rows=[]
    def checkpoint(self):pass
    def stage(self,*args):pass
    def enabled(self,key):return key in self.fields
    def log(self,message,level='INFO'):self.logs.append((message,level))
    def fail_item(self,message):self.errors.append(message)
    def emit_unmapped(self,*args,**kwargs):self.rows.append((args,kwargs))


class BestibelliTests(unittest.TestCase):
    def setUp(self):
        self.product=json.loads((FIXTURE/'product-controlled.json').read_text('utf-8'))
        self.source=(FIXTURE/'body-controlled.html').read_text('utf-8')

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
        page=self.search_page(text="'BPDJX7626'에 대한 검색 결과가 없습니다.",entries=[dict(href=c.SITE+'/'+c.STORE+'/products/123456789',text='BPDJX7623')])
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
            command=spawn.call_args.args[0];self.assertEqual(Path(command[2]).name,'bestibelli_official.py');self.assertEqual(command[-1],'--existing-chrome-broker')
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

    def test_colors_stockout_sizes_and_independent_price_rules_preserved(self):
        colors,position,labels=c.color_rows(self.product)
        self.assertEqual(colors,[dict(color_code='GY',color_name='그레이'),dict(color_code='BK',color_name='블랙')])
        self.assertEqual(c.common_sizes(Context(),self.product,position,labels),'055,066')
        self.assertEqual(c.common_price(Context(),self.product),159200)
        self.product['optionCombinations'][0]['price']=1000
        self.assertIsNone(c.common_price(Context(),self.product))

    def test_original_body_only_preserves_requested_model_folder(self):
        with patch.object(c,'public_image',return_value=dict(status='accessible')) as image:
            markup=c.detail(Context(),self.product,{'renderContent':self.source},CODE,{})
        self.assertEqual(markup.count('<img '),2);self.assertNotIn('styleid_public',markup);self.assertEqual(image.call_count,2)
        with patch.object(c,'public_image') as image:
            self.assertEqual(c.detail(Context(),self.product,{'renderContent':self.source},'OTHER',{}),'')
        image.assert_not_called()

    def test_empty_body_fails_without_sending_only_table_or_empty_detail(self):
        ctx=Context()
        with patch.object(c,'broker_collect',return_value=[dict(product=self.product,source='')]):
            with self.assertRaisesRegex(RuntimeError,'상세 본문 미수집'):c.crawl(ctx)
        self.assertEqual(ctx.rows,[])

    def test_registration_hash_and_sdk_output_with_real_image_validation(self):
        from crawler_sdk import CrawlContext
        from openpyxl import load_workbook
        meta=json.loads((ROOT/'brands/bestibelli_official.json').read_text('utf-8'))
        self.assertEqual(meta['code_hash'],hashlib.sha256((ROOT/'brands/bestibelli_official.py').read_bytes()).hexdigest())
        events=[]
        def image(ctx,url,cache,detail=False):
            picture=Image.new('RGB',(1000,1300),'white');draw=ImageDraw.Draw(picture)
            draw.rectangle((150,100,850,1200),fill='navy' if 'main' in url else 'gray');stream=io.BytesIO();picture.save(stream,format='JPEG')
            return dict(status='accessible',data=stream.getvalue())
        with tempfile.TemporaryDirectory() as folder:
            ctx=CrawlContext('unused',Path(folder)/'result.xlsx',0,['main_image','additional_images','detail_page','size','price'],meta['output_headers'],lambda:None,lambda kind,**data:events.append((kind,data)),input_item={'품번':CODE},mapping_mode='manual')
            with patch.object(c,'broker_collect',return_value=[dict(product=copy.deepcopy(self.product),source=self.source)]),patch.object(c,'public_image',side_effect=image):
                c.crawl(ctx);ctx.finish()
            book=load_workbook(Path(folder)/'result.xlsx',read_only=True,data_only=True);rows=list(book.active.values);book.close()
        self.assertEqual(len(rows),3)
        emitted=[data for kind,data in events if kind=='row' and not data.get('header')]
        self.assertTrue(all(len(row['unmapped']['colors'])==2 for row in emitted))
        records=[dict(zip(rows[0],row)) for row in rows[1:]]
        for row in records:
            self.assertEqual(row['품번'],CODE);self.assertEqual(row['사이즈'],'055,066');self.assertEqual(row['판매가'],159200)
            self.assertEqual(row['상세페이지 HTML'].count('<img '),2);self.assertNotIn('shipping.jpg',row['상세페이지 HTML'])


if __name__=='__main__':unittest.main()
