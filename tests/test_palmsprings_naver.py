import copy
import hashlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit, urljoin

from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
spec=importlib.util.spec_from_file_location('palmsprings_tests',ROOT/'brands/palmsprings_naver_official.py')
c=importlib.util.module_from_spec(spec);spec.loader.exec_module(c)
FIXTURE=ROOT/'tests/fixtures/palmsprings_naver'


class SearchFixturePage:
    """Use the real server-rendered search cards and correction notice as browser DOM."""
    def __init__(self,sources):
        self.sources=list(sources);self.calls=[];self.url=c.SITE+'/'+c.STORE+'/search';self.source=''
    def goto(self,url,**kwargs):
        self.calls.append(url);self.url=url
        self.source=self.sources.pop(0) if len(self.sources)>1 else self.sources[0]
        return Mock(status=200)
    def content(self):return self.source
    def wait_for_timeout(self,value):pass
    def locator(self,selector):
        from bs4 import BeautifulSoup
        doc=BeautifulSoup(self.source,'html.parser');result=Mock()
        result.inner_text.return_value=doc.get_text(' ',strip=True)
        def evaluate(script):
            if 'text:' not in script:return [urljoin(self.url,a['href']) for a in doc.select('a[href]')]
            return [dict(href=urljoin(self.url,a['href']),text=' '.join([
                a.get_text(' ',strip=True),a.get('aria-label',''),a.get('title',''),
                ' '.join(im.get('alt','') for im in a.select('img')),
                a.find_parent('li').get_text(' ',strip=True) if a.find_parent('li') else ''])) for a in doc.select('a[href]')]
        result.evaluate_all.side_effect=evaluate
        return result


class PalmspringsTests(unittest.TestCase):
    def setUp(self):
        self.product=json.loads((FIXTURE/'product.json').read_text('utf-8'))
        self.source=(FIXTURE/'body.html').read_text('utf-8')
        self.ocr=json.loads((FIXTURE/'ocr.json').read_text('utf-8'))
        self.palette,_=c.option_palette(self.product)

    def test_official_identity_and_foreign_store_rejected(self):
        c.verify_product(self.product,'13881889941')
        for changed in (dict(self.product,id='123456789'),dict(self.product,channel={'channelUid':'other'})):
            with self.assertRaises(ValueError):c.verify_product(changed,'13881889941')
        for value in ('https://brand.naver.com/other/products/13881889941','https://evil.test/palmsprings_/products/13881889941','https://user@brand.naver.com/palmsprings_/products/13881889941'):
            with self.assertRaises(ValueError):c.input_identifier(value)
        self.assertEqual(c.input_identifier(c.SITE+'/'+c.STORE+'/products/13881889941'),'13881889941')

    def test_actual_colors_size_zeros_and_soldout_preserved(self):
        self.product['optionCombinations'][0]['stockQuantity']=0
        palette,_=c.option_palette(self.product)
        self.assertEqual([p['color_code'] for p in palette],['LG','NA'])
        self.assertEqual([p['color_name'] for p in palette],['LIGHT GREY','NAVY'])
        self.assertTrue(all(p['size']=='095,100,105,110' for p in palette))

    def test_prices_are_independent(self):
        self.assertEqual(c.selected_price(Mock(),self.product,[0]),175200)
        self.assertEqual(c.selected_regular_price(self.product),438000)
        self.assertIsNone(c.selected_regular_price({'salePrice':175200,'discountedSalePrice':175200}))

    def test_search_cards_ignore_other_models_stores_and_recommendations(self):
        base='https://brand.naver.com/palmsprings_/products/'
        entries=[dict(href=base+'13881889941',text='남성 집업 니트_SKZM264353'),
                 dict(href=base+'13881889942',text='SKZM2643530'),
                 dict(href=base+'13881889943',text='SKZM264354'),
                 dict(href='https://brand.naver.com/other/products/13881889941',text='SKZM264353')]
        self.assertEqual(c.matching_search_cards(entries,'SKZM264353'),['13881889941'])
        wrong=dict(self.product,naverShoppingSearchInfo={'modelName':'SKZM264354'})
        self.assertFalse(c.exact_model(wrong,'SKZM264353'))

    def test_csr_explicit_zero_stops_without_opening_other_products(self):
        page=Mock();page.url=c.SITE+'/'+c.STORE+'/search?q=SKZM264353'
        page.goto.return_value.status=200;page.content.return_value='<html></html>'
        page.locator.return_value.inner_text.return_value="'SKZM264353'에 대한 검색 결과가 없습니다."
        state={'channel':{'channelUid':c.CHANNEL_UID}}
        with patch.object(c,'existing_product_tab',return_value=page),patch.object(c,'state_from',return_value=state):
            with self.assertRaisesRegex(ValueError,'검색 결과 0건'):c.resolve_numbers(Mock(),Mock(),'SKZM264353')
        self.assertEqual(page.goto.call_count,1)

    def test_csr_actual_model_card_is_used_when_inline_state_is_empty(self):
        page=Mock();page.url=c.SITE+'/'+c.STORE+'/search?q=SKZM264353'
        page.goto.return_value.status=200;page.content.return_value='<html></html>'
        page.locator.return_value.inner_text.return_value='SKZM264353 검색 결과'
        page.locator.return_value.evaluate_all.side_effect=[
            [dict(href=c.SITE+'/'+c.STORE+'/products/13881889941',text='니트_SKZM264353')],[]]
        with patch.object(c,'existing_product_tab',return_value=page),patch.object(c,'state_from',return_value={'channel':{'channelUid':c.CHANNEL_UID}}):
            self.assertEqual(c.resolve_numbers(Mock(),Mock(),'SKZM264353'),['13881889941'])

    def test_background_collection_pins_one_tab_for_search_and_all_products(self):
        browser=Mock();page=Mock();browser.pages=[page];page.url=c.SITE+'/'+c.STORE
        active=[];session=browser.new_cdp_session.return_value
        session.send.side_effect=lambda method,params:active.append((method,params))
        product=dict(self.product,privateData='not returned')
        def resolve(*args,**kwargs):
            self.assertIs(kwargs['page'],page)
            self.assertIn(('Emulation.setFocusEmulationEnabled',{'enabled':True}),active)
            return ['13881889941','13881889942']
        def read(ctx,context,number,**kwargs):
            self.assertIs(kwargs['page'],page)
            self.assertNotIn(('Emulation.setFocusEmulationEnabled',{'enabled':False}),active)
            return product,self.source,c.SITE+'/'+c.STORE+'/products/'+number
        with patch.object(c,'resolve_numbers',side_effect=resolve),patch.object(c,'read_product_page',side_effect=read):
            items=c.collect_browser_items(Mock(),browser,'SKZM264353')
        self.assertEqual(len(items),2)
        self.assertTrue(all(item['source']==self.source and 'privateData' not in item['product'] for item in items))
        self.assertEqual(active[-1],('Emulation.setFocusEmulationEnabled',{'enabled':False}))
        session.detach.assert_called_once();page.bring_to_front.assert_not_called();browser.new_page.assert_not_called()

    def test_collection_errors_keep_their_reason_and_release_background_emulation(self):
        for method,message in [('resolve_numbers','[검색 결과 0건] SKZM264353'),('read_product_page','[상세 본문 미로딩]')]:
            browser=Mock();page=Mock();browser.pages=[page];page.url=c.SITE+'/'+c.STORE
            with patch.object(c,'resolve_numbers',return_value=['13881889941']),patch.object(c,method,side_effect=ValueError(message)):
                with self.assertRaises(ValueError) as error:c.collect_browser_items(Mock(),browser,'SKZM264353')
            self.assertEqual(str(error.exception),message)
            session=browser.new_cdp_session.return_value
            self.assertEqual(session.send.call_args.args,('Emulation.setFocusEmulationEnabled',{'enabled':False}))
            session.detach.assert_called_once()

    def test_background_setup_and_closed_tab_cleanup_do_not_hide_original_error(self):
        browser=Mock();page=Mock();browser.pages=[page];page.url=c.SITE+'/'+c.STORE
        session=browser.new_cdp_session.return_value
        session.send.side_effect=[{},RuntimeError('target unavailable'),RuntimeError('target closed')]
        session.detach.side_effect=RuntimeError('target closed')
        with patch.object(c,'resolve_numbers') as resolve:
            with self.assertRaisesRegex(ValueError,'백그라운드 수집 설정 실패.*target unavailable'):
                c.collect_browser_items(Mock(),browser,'SKZM264353')
        resolve.assert_not_called();session.detach.assert_called_once()

    def test_background_collection_never_uses_an_unrelated_tab(self):
        # 스토어 탭이 없으면 사용자가 쓰던 다른 사이트 탭은 그대로 두고, 수집용 새 탭을 열어 스토어로 이동
        browser=Mock();page=Mock();page.url='https://example.com/work';browser.pages=[page]
        fresh=browser.new_page.return_value
        with patch.object(c,'TAB_WAIT',0),patch.object(c,'resolve_numbers',return_value=['13881889941']) as resolve,patch.object(c,'read_product_page',side_effect=ValueError('stop')):
            with self.assertRaisesRegex(ValueError,'stop'):c.collect_browser_items(Mock(),browser,'13881889941')
        page.goto.assert_not_called();browser.new_page.assert_called_once()
        fresh.goto.assert_called_once();self.assertEqual(fresh.goto.call_args.args[0],c.SITE+'/'+c.STORE)
        self.assertIs(resolve.call_args.kwargs['page'],fresh)

    def test_new_tab_failure_still_reports_seen_tabs(self):
        browser=Mock();page=Mock();page.url='https://example.com/work';browser.pages=[page]
        browser.new_page.side_effect=RuntimeError('target closed')
        with patch.object(c,'TAB_WAIT',0),self.assertRaisesRegex(ValueError,'상품 탭 필요.*example.com/work.*새 탭 열기 실패'):
            c.collect_browser_items(Mock(),browser,'13881889941')
        page.goto.assert_not_called()

    def test_search_disables_keyboard_query_conversion_from_the_first_request(self):
        for page_number in (1,2):
            query=parse_qs(urlsplit(c.search_url('SKZM264353',page_number)).query)
            self.assertEqual(query,{'q':['SKZM264353'],'page':[str(page_number)],'ignoreExp':['1']})

    def test_actual_korean_conversion_notice_is_retried_as_original_english_model(self):
        corrected=(FIXTURE/'search-correction.html').read_text('utf-8')
        original=(FIXTURE/'search-original.html').read_text('utf-8')
        page=SearchFixturePage([corrected,original])
        with patch.object(c,'existing_product_tab',return_value=page):
            self.assertEqual(c.resolve_numbers(Mock(),Mock(),'SKZM264353'),['13881889941'])
        self.assertEqual(len(page.calls),2)
        self.assertTrue(all(parse_qs(urlsplit(url).query).get('ignoreExp')==['1'] for url in page.calls))

    def test_no_result_notice_must_belong_to_the_requested_query(self):
        from bs4 import BeautifulSoup
        text=BeautifulSoup((FIXTURE/'search-correction.html').read_text('utf-8'),'html.parser').get_text(' ',strip=True)
        self.assertIn('SKZM264353',text)
        self.assertEqual(c.empty_search_query(text),'나크264353')
        self.assertEqual(c.empty_search_query("' SKZM264353 '에 대한 검색 결과가 없습니다."),'SKZM264353')

    def test_persistent_query_conversion_is_not_reported_as_zero_products(self):
        page=SearchFixturePage([(FIXTURE/'search-correction.html').read_text('utf-8')])
        with patch.object(c,'existing_product_tab',return_value=page):
            with self.assertRaisesRegex(ValueError,'검색어 원문 확인 실패') as error:
                c.resolve_numbers(Mock(),Mock(),'SKZM264353')
        self.assertNotIn('검색 결과 0건',str(error.exception));self.assertEqual(len(page.calls),2)

    def test_pagination_keeps_original_query_flag_even_when_link_omits_it(self):
        page=Mock();page.url=c.search_url('SKZM264353');page.goto.return_value.status=200
        state={'channel':{'channelUid':c.CHANNEL_UID},'keywordSearch':{'keyword':'SKZM264353','totalCount':2}}
        states=[dict(state,keywordSearch=dict(state['keywordSearch'],simpleProducts=[dict(id=n,naverShoppingSearchInfo={'modelName':'SKZM264353'})])) for n in ('13881889941','13881889942')]
        page.locator.return_value.evaluate_all.return_value=[c.SITE+'/'+c.STORE+'/search?q=SKZM264353&page=2']
        with patch.object(c,'existing_product_tab',return_value=page),patch.object(c,'state_from',side_effect=states):
            self.assertEqual(c.resolve_numbers(Mock(),Mock(),'SKZM264353'),['13881889941','13881889942'])
        self.assertEqual(len(page.goto.call_args_list),2)
        self.assertTrue(all(parse_qs(urlsplit(call.args[0]).query).get('ignoreExp')==['1'] for call in page.goto.call_args_list))

    def test_declared_body_only_keeps_product_info_and_size(self):
        assets=c.body_assets(self.source,'SKZM264353')
        self.assertEqual([role for _,role in assets],['header']+['photo']*7+['info','size'])
        self.assertTrue(all('notice.jpg' not in url and '/footer/' not in url for url,_ in assets))
        self.assertFalse(any('pstatic.net' in url for url,_ in assets))
        with self.assertRaisesRegex(ValueError,'본문 상품컷 없음'):c.body_assets(self.source,'SKZM999999')

    def test_body_rejects_foreign_hosts_and_disguised_paths(self):
        for prefix in ('https://evil.test','https://images.sejungglobal.com.evil.test','https://user@images.sejungglobal.com','https://images.sejungglobal.com:444'):
            with self.assertRaises(ValueError):c.body_assets(self.source.replace('https://images.sejungglobal.com',prefix),'SKZM264353')

    def test_url_crop_encodes_source_and_has_no_csv_commas(self):
        url=c.crop_url('https://images.sejungglobal.com/sejung/PALMSPRINGS/M/M_51.jpg',(0,64,1000,1073))
        query=parse_qs(urlsplit(url).query)
        self.assertEqual((query['cy'],query['cw'],query['ch']),(['64'],['1000'],['1009']))
        self.assertNotIn(',',url)
        for source,box in [('https://evil.test/image.jpg',(0,0,1000,1000)),('https://images.sejungglobal.com/sejung/../x.jpg',(0,0,1000,1000)),('https://images.sejungglobal.com/sejung/x.jpg',(0,0,0,1000))]:
            with self.assertRaises(ValueError):c.crop_url(source,box)

    def test_actual_gift_panel_is_removed_without_losing_other_header_parts(self):
        with Image.open(FIXTURE/'header-preview.jpg') as preview:
            image=preview.convert('RGB')
        ocr=copy.deepcopy(self.ocr[0])
        for line in ocr['lines']:line['box']=[v/2 for v in line['box']]
        kept=c.detail_bands(image,ocr)
        self.assertEqual(len(kept),2)
        self.assertEqual(kept[0][0],0);self.assertEqual(kept[-1][1],image.height)
        self.assertLess(kept[0][1],250);self.assertGreater(kept[1][0],460)
        for line in ocr['lines']:
            if c.GIFT_TEXT.search(line['text'].replace(' ','')):
                center=(line['box'][1]+line['box'][3])/2
                self.assertFalse(any(a<=center<b for a,b in kept))

    def test_unsafe_gift_boundary_fails_without_original_fallback(self):
        with self.assertRaisesRegex(ValueError,'안전한 경계'):
            c.detail_bands(Image.new('RGB',(1000,1000),'white'),{'text':'사은품 증정','lines':[dict(text='사은품 증정',box=[0,500,300,550])]})

    def test_size_buying_reference_is_not_a_gift(self):
        image=Image.new('RGB',(1000,571),'white')
        self.assertEqual(c.detail_bands(image,self.ocr[-1]),[(0,571)])

    def test_photo_crop_removes_only_top_color_label(self):
        image=Image.new('RGB',(1000,1073),'white')
        self.assertEqual(c.photo_box(image,self.ocr[1],self.palette),(0,64,1000,1073))
        self.assertEqual(c.photo_box(image,self.ocr[2],self.palette),(0,63,1000,1073))
        self.assertIsNone(c.photo_box(image,{'text':'사은품 증정','lines':[]},self.palette))
        self.assertIsNone(c.photo_box(Image.new('RGB',(400,400)),{'text':'','lines':[]},self.palette))

    def test_remote_crop_ignored_or_wrong_pixels_is_failure(self):
        original=Image.new('RGB',(1000,1073),'white');url='https://images.sejungglobal.com/sejung/a.jpg'
        for actual in (original,Image.new('RGB',(1000,1009),'black')):
            with patch.object(c,'load_asset',side_effect=[{'image':original},{'image':actual,'data':b'ok'}]):
                with self.assertRaisesRegex(ValueError,'응답 .*불일치'):c.verified_crop(Mock(),url,(0,64,1000,1073),{})

    def test_real_fixture_manual_mapping_has_seven_clean_candidates_and_full_body(self):
        from crawler_sdk import CrawlContext
        meta=json.loads((ROOT/'brands/palmsprings_naver_official.json').read_text('utf-8'))
        events=[]
        def asset(ctx,url,cache):
            if url not in cache:
                if '/header/' in url:
                    with Image.open(FIXTURE/'header-preview.jpg') as image:im=image.resize((1000,2387)).convert('RGB')
                else:im=Image.new('RGB',(1000,1073 if url.endswith(('_51.jpg','_61.jpg')) else 1000),'white')
                cache[url]={'image':im,'data':url.encode()}
            return cache[url]
        with tempfile.TemporaryDirectory() as folder:
            ctx=CrawlContext('unused',Path(folder)/'out.xlsx',0,['size','price','regular_price','main_image','additional_images','detail_page'],meta['output_headers'],lambda:None,lambda kind,**d:events.append((kind,d)),input_item={'품번':'SKZM264353'},mapping_mode='manual')
            with patch.object(c,'load_asset',side_effect=asset),patch.object(c,'recognize',return_value=self.ocr),patch.object(c,'verified_crop',side_effect=lambda ctx,url,box,cache,**kw:c.crop_url(url,box,**kw)):
                c.collect_one(ctx,'13881889941',(self.product,self.source,c.SITE+'/'+c.STORE+'/products/13881889941'));ctx.finish()
        rows=[dict(zip(meta['output_headers'],r['row'])) for kind,r in events if kind=='row' and not r.get('header')]
        self.assertEqual(len(rows),7)
        for row in rows:
            self.assertEqual(row['상품명'],'남성 로고디자인 집업 니트')
            self.assertEqual((row['판매가'],row['정상가']),(175200,438000))
            self.assertTrue(row['대표이미지'].startswith(c.CROP_ENDPOINT))
            query=parse_qs(urlsplit(row['대표이미지']).query)
            self.assertEqual((query['w'],query['h'],query['fit'],query['cbg']),(['1000'],['1000'],['contain'],['fff']))
            self.assertLessEqual(len(row['대표이미지']),200)
            self.assertNotIn('pstatic.net',row['대표이미지'])
            self.assertIn('/info/SKZM264353_INFO.jpg',row['상세페이지 HTML'])
            self.assertIn('/size/SKZM264353_S.jpg',row['상세페이지 HTML'])
            self.assertEqual(row['상세페이지 HTML'].count('<img '),11)
            self.assertNotIn('<table',row['상세페이지 HTML'])
            self.assertNotIn('DELIVERY',row['상세페이지 HTML'])

    def test_unselected_images_never_trigger_network_or_ocr(self):
        ctx=Mock();ctx.enabled.return_value=False
        with patch.object(c,'collect_assets') as collect:
            c.collect_one(ctx,'13881889941',(self.product,'',c.SITE+'/'+c.STORE+'/products/13881889941'))
        collect.assert_not_called();self.assertEqual(ctx.emit_result.call_count,2)

    def test_failed_transform_emits_no_unsafe_results(self):
        ctx=Mock();ctx.enabled.return_value=True
        with patch.object(c,'collect_assets',side_effect=ValueError('URL 크롭 응답 크기 불일치')):
            with self.assertRaises(ValueError):c.collect_one(ctx,'13881889941',(self.product,self.source,'https://brand.naver.com/palmsprings_/products/13881889941'))
        ctx.emit_unmapped.assert_not_called();ctx.emit_result.assert_not_called()

    def test_metadata_hash_and_input_forms(self):
        meta=json.loads((ROOT/'brands/palmsprings_naver_official.json').read_text('utf-8'))
        self.assertEqual(meta['code_hash'],hashlib.sha256((ROOT/'brands/palmsprings_naver_official.py').read_bytes()).hexdigest())
        self.assertEqual(meta['mapping_mode'],'manual');self.assertEqual(meta['image_mode'],'url')
        for code in ('SKZM264353','13881889941',c.SITE+'/'+c.STORE+'/products/13881889941'):
            self.assertRegex(code,meta['guide']['pattern'])
        self.assertIn('validation_note',meta['guide'])


if __name__=='__main__':unittest.main()
