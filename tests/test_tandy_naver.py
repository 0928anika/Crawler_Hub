import copy
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from urllib.parse import parse_qs,urlsplit

from PIL import Image,ImageDraw,ImageOps

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import tandy_naver_official as c
FIXTURE=ROOT/'tests/fixtures/tandy_naver'
CODE='HA18001'
NUMBER='4856118807'


class Context:
    product_code=CODE
    def __init__(self,fields=('main_image','additional_images','detail_page')):self.fields=fields;self.logs=[];self.errors=[];self.rows=[]
    def checkpoint(self):pass
    def stage(self,*args):pass
    def enabled(self,key):return key in self.fields
    def log(self,message,level='INFO'):self.logs.append((message,level))
    def fail_item(self,message):self.errors.append(message)
    def emit_unmapped(self,*args,**kwargs):self.rows.append((args,kwargs))


class TandyTests(unittest.TestCase):
    def setUp(self):
        self.product=json.loads((FIXTURE/(NUMBER+'-product.json')).read_text('utf-8'))
        self.source=(FIXTURE/(NUMBER+'-body.html')).read_text('utf-8')

    def search_page(self,text='',entries=None):
        state=dict(channel=dict(channelUid=c.CHANNEL_UID,brandUrl=c.STORE,url='tandymall'),keywordSearch={})
        page=Mock();page.url=c.search_url(CODE);page.goto.return_value.status=200
        page.content.return_value='<script>window.__PRELOADED_STATE__='+json.dumps(state)+'</script>'
        page.locator.return_value.inner_text.return_value=text
        page.locator.return_value.evaluate_all.side_effect=[entries or [],[]]
        return page

    def test_csr_cards_use_exact_base_model_and_brand_url_over_smartstore_alias(self):
        page=self.search_page(entries=[dict(href=c.SITE+'/'+c.STORE+'/products/'+NUMBER,text='로퍼 '+CODE)])
        self.assertEqual(c.resolve_numbers(Context(),Mock(),CODE,page=page),[NUMBER])
        query=parse_qs(urlsplit(page.goto.call_args.args[0]).query)
        self.assertEqual(query['ignoreExp'],['1']);self.assertEqual(query['q'],[CODE])
        entries=[dict(href=c.SITE+'/'+c.STORE+'/products/'+NUMBER,text=CODE),dict(href=c.SITE+'/'+c.STORE+'/products/123456789',text=CODE+'0'),dict(href=c.SITE+'/other/products/123456789',text=CODE)]
        self.assertEqual(c.matching_search_cards(entries,CODE),[NUMBER])

    def test_zero_results_never_open_recommendations(self):
        page=self.search_page(text="'HA18001'에 대한 검색 결과가 없습니다.",entries=[dict(href=c.SITE+'/'+c.STORE+'/products/123456789',text='HA17002')])
        with self.assertRaisesRegex(ValueError,'검색 결과 0건'):c.resolve_numbers(Context(),Mock(),CODE,page=page)
        page.locator.return_value.evaluate_all.assert_not_called()

    def test_corrected_query_is_distinct_from_zero_results(self):
        page=self.search_page();state=c.state_from(page.content());state['keywordSearchCondition']=dict(keyword='다른검색어')
        page.content.return_value='<script>window.__PRELOADED_STATE__='+json.dumps(state)+'</script>'
        with self.assertRaisesRegex(ValueError,'검색어 원문 확인 실패'):c.resolve_numbers(Context(),Mock(),CODE,page=page)
        self.assertEqual(page.goto.call_count,2)

    def test_official_set_model_matches_base_but_mixed_model_promotion_does_not(self):
        c.verify_product(self.product,NUMBER);self.assertTrue(c.exact_model(self.product,CODE))
        self.assertFalse(c.exact_model(self.product,'HA1800'))
        promotion=json.loads((FIXTURE/'4856131075-product.json').read_text('utf-8'))
        self.assertFalse(c.exact_model(promotion,'HA8'))
        with self.assertRaisesRegex(ValueError,'여러 품번'):c.color_rows(promotion)
        for change in (dict(id='123456789'),dict(channel=dict(channelUid='other'))):
            with self.assertRaises(ValueError):c.verify_product(dict(self.product,**change),NUMBER)

    def test_color_labels_and_stockout_sizes_are_official_values(self):
        colors,position,labels=c.color_rows(self.product)
        self.assertEqual(colors,[dict(color_name='블랙',color_code='K_003'),dict(color_name='브라운',color_code='C_697')])
        self.assertEqual(c.common_sizes(Context(),self.product,position,labels),'250,255,260,265,270,275,280')
        self.assertTrue(any(row.get('stockQuantity')==0 for row in self.product['optionCombinations']))
        self.assertEqual(c.product_name(self.product['name'],CODE),'소가죽 남성 로퍼')

    def test_connection_opt_in_and_helper_reuse_do_not_launch_extra_chrome(self):
        with patch.object(c,'chrome_endpoint',return_value=None),patch.object(c.subprocess,'Popen') as spawn:
            with self.assertRaisesRegex(RuntimeError,'기존 Chrome 연결 설정 필요'):
                with c.naver_browser_session(Context()):pass
            spawn.assert_not_called()
        info=dict(port=12345,token='test-token',ready=True,version=c.broker_version())
        with tempfile.TemporaryDirectory() as folder,patch.object(c,'broker_folder',return_value=Path(folder)),patch.object(c,'broker_info',return_value=info),patch.object(c,'broker_request',return_value=dict(ok=True,version=c.broker_version())),patch.object(c.subprocess,'Popen') as spawn:
            self.assertIs(c.ensure_broker(Context()),info);spawn.assert_not_called()

    def test_background_lifecycle_is_restored_on_failure_without_stealing_focus(self):
        browser=Mock();page=Mock();page.url=c.SITE+'/'+c.STORE;browser.pages=[page];session=browser.new_cdp_session.return_value
        with patch.object(c,'resolve_numbers',return_value=[NUMBER]),patch.object(c,'read_product_page',side_effect=ValueError('fixture failure')):
            with self.assertRaisesRegex(ValueError,'fixture failure'):c.collect_browser_items(Context(),browser,CODE)
        self.assertIn(unittest.mock.call('Page.setWebLifecycleState',dict(state='active')),session.send.call_args_list)
        self.assertEqual(session.send.call_args.args,('Emulation.setFocusEmulationEnabled',{'enabled':False}));session.detach.assert_called_once()
        page.bring_to_front.assert_not_called();browser.new_page.assert_not_called()

    def test_information_merge_uses_concrete_values_and_excludes_shipping_and_placeholders(self):
        product=copy.deepcopy(self.product)
        product['productInfoProvidedNoticeView']['basic'].update({'제조국':'상세페이지 참조','A/S 책임자와 전화번호':'상세정보 확인','배송안내':'배송비 3000원'})
        product['productBasicInfo']={'원산지':'대한민국','제품 소재':'상세페이지 참조','제조사':'다른 중복 제조사','굽높이':'상세정보 확인','발길이':'상세페이지 참조','브랜드':'탠디','교환/반품':'7일','취급시 주의사항':'<b>중복</b>'}
        rows=dict(c.information_rows(product));tail=c.information_tail(product)
        self.assertEqual(rows['소재'],'소가죽');self.assertEqual(rows['제조자'],'㈜탠디');self.assertEqual(rows['제조국'],'대한민국');self.assertEqual(rows['굽높이'],'4cm')
        self.assertEqual(len(rows),len(set(rows)))
        for fragment in ('상세페이지','상세정보','***','A/S','배송','교환','반품','<img','다른 중복 제조사'):
            self.assertNotIn(fragment,tail)
        self.assertIn('<table>',tail)
        product['productBasicInfo']['A/S 책임자와 전화번호']='탠디 02-1234-5678'
        self.assertIn('02-1234-5678',c.information_tail(product))

    def test_real_product_information_deduplicates_both_sections(self):
        product=json.loads((FIXTURE/'4856128248-product.json').read_text('utf-8'))
        rows=dict(c.information_rows(product))
        self.assertEqual(rows['굽높이'],'3cm');self.assertEqual(rows['소재'],'소가죽');self.assertEqual(rows['제조연월'],'2026.08.01.')
        self.assertNotIn('제조사',rows);self.assertNotIn('원산지',rows);self.assertNotIn('주요소재신발',rows)

    def test_transform_preserves_source_query_native_crop_and_white_containment(self):
        source='https://shop-phinf.pstatic.net/a.jpg?type=w848&other=1'
        url=c.transform_url(source,(0,100,700,400));query=parse_qs(urlsplit(url).query,keep_blank_values=True)
        self.assertEqual(query['url'],[source]);self.assertEqual(query['precrop'],['']);self.assertEqual(query['cy'],['100']);self.assertNotIn('cx',query)
        self.assertEqual(query['fit'],['contain']);self.assertEqual(query['cbg'],['fff']);self.assertEqual(query['w'],['1000']);self.assertEqual(query['h'],['1000'])
        base='https://shop-phinf.pstatic.net/'+('a'*90)+'.jpg'
        overhead=len(c.transform_url('https://shop-phinf.pstatic.net/a.jpg'))-len('https://shop-phinf.pstatic.net/a.jpg')
        exact='https://shop-phinf.pstatic.net/'+('a'*(200-overhead-len('https://shop-phinf.pstatic.net/.jpg')))+'.jpg'
        self.assertEqual(len(c.transform_url(exact)),200);self.assertIsNone(c.transform_url(exact+'a'))
        for source in ('https://evil.test/a.jpg','https://user:pass@shop-phinf.pstatic.net/a.jpg','https://shop-phinf.pstatic.net/a/../b.jpg'):
            with self.assertRaises(ValueError):c.transform_url(source)
        for box in ((-1,0,20,20),(0,0,0,20),(0,0,20.0,20)):
            with self.assertRaises(ValueError):c.transform_url(base,box)

    def asset(self,image):
        stream=io.BytesIO();image.save(stream,format='PNG')
        return dict(image=image,format='PNG',data=stream.getvalue(),status='accessible')

    def test_original_square_gallery_is_kept_and_wide_photo_gets_white_padding(self):
        source='https://tandy3500.speedgabia.com/product/photo.jpg';ctx=Context()
        original=Image.new('RGB',(1000,1000),'black')
        with patch.object(c,'load_asset',return_value=self.asset(original)):
            self.assertEqual(c.square_photo(ctx,source,None,{}),source)
        original=Image.new('RGB',(800,1200),'white');ImageDraw.Draw(original).rectangle((80,400,700,580),fill='brown')
        box=(0,350,800,650);cut=ImageOps.contain(original.crop(box),(1000,1000));padded=Image.new('RGB',(1000,1000),'white');padded.paste(cut,(0,(1000-cut.height)//2))
        with patch.object(c,'load_asset',side_effect=[self.asset(original),self.asset(padded)]):
            url=c.square_photo(ctx,source,box,{})
        self.assertLessEqual(len(url),200);self.assertIn('fit=contain',url);self.assertEqual(padded.getpixel((0,0)),(255,255,255))

    def test_wrong_or_ignored_crop_and_overlength_are_never_emitted(self):
        source='https://tandy3500.speedgabia.com/product/photo.jpg';original=Image.new('RGB',(800,1200),'white');ImageDraw.Draw(original).rectangle((100,400,700,600),fill='black')
        for wrong in (Image.new('RGB',(1000,1000),'white'),Image.new('RGB',(500,500),'black')):
            with patch.object(c,'load_asset',side_effect=[self.asset(original),self.asset(wrong)]):
                with self.assertRaises(ValueError):c.square_photo(Context(),source,(0,350,800,650),{})
        with patch.object(c,'load_asset',return_value=self.asset(original)) as load:
            self.assertIsNone(c.square_photo(Context(),'https://tandy3500.speedgabia.com/'+('a'*200)+'.jpg',None,{}));self.assertEqual(load.call_count,1)

    def test_photo_segmentation_keeps_whole_product_and_skips_tall_montage(self):
        image=Image.new('RGB',(800,3600),'white');draw=ImageDraw.Draw(image)
        draw.rectangle((100,200,700,450),fill='black');draw.rectangle((200,700,600,1100),fill='brown');draw.rectangle((30,1500,770,3500),fill='gray')
        boxes=c.photo_boxes(image);self.assertEqual(len(boxes),2)
        for box,product in zip(boxes,[(100,200,701,451),(200,700,601,1101)]):
            self.assertLessEqual(box[0],product[0]);self.assertLessEqual(box[1],product[1]);self.assertGreaterEqual(box[2],product[2]);self.assertGreaterEqual(box[3],product[3])

    def test_body_common_banners_and_explicit_style_view_are_not_added(self):
        gallery='https://shop-phinf.pstatic.net/gallery.jpg';style='https://tandy3500.speedgabia.com/product/style.jpg'
        product=dict(productImages=[dict(imageType='REPRESENTATIVE',url=gallery)])
        source='<img src="https://tandy3500.speedgabia.com/common/delivery.jpg"><img src="'+style+'">'
        with patch.object(c,'square_photo',return_value=gallery) as square,patch.object(c,'load_asset',return_value=self.asset(Image.new('RGB',(720,1400),'gray'))) as load,patch.object(c,'ocr_many',return_value=['STYLE VIEW']),patch.object(c,'photo_boxes') as boxes:
            rows=c.collect_photos(Context(),product,source,{})
        self.assertEqual(rows,[dict(url=gallery,origin=gallery)]);boxes.assert_not_called();self.assertEqual(square.call_count,1)
        self.assertFalse(any('/common/' in call.args[1] for call in load.call_args_list))

    def test_long_mixed_body_is_not_wholesale_rejected_for_style_heading(self):
        source='https://tandy3500.speedgabia.com/product/mixed.jpg';image=Image.new('RGB',(800,3000),'gray');box=(0,0,800,500)
        with patch.object(c,'load_asset',return_value=self.asset(image)),patch.object(c,'ocr_many',side_effect=[['STYLE VIEW PRODUCT INFO'],['상품 사진']]),patch.object(c,'photo_boxes',return_value=[box]),patch.object(c,'square_photo',return_value=source+'?crop=1'):
            rows=c.collect_photos(Context(),{},'<img src="'+source+'">',{})
        self.assertEqual(len(rows),1)

    def test_multicolor_needs_manual_mapping_without_explicit_filename_evidence(self):
        colors,_,_=c.color_rows(self.product)
        self.assertIsNone(c.photo_color(dict(origin='https://tandy3500.speedgabia.com/product/HA18001/img_02.jpg'),colors))
        self.assertEqual(c.photo_color(dict(origin='https://tandy3500.speedgabia.com/product/HA18001/K_003-front.jpg'),colors),colors[0])
        self.assertEqual(c.photo_color(dict(origin='https://tandy3500.speedgabia.com/product/img.jpg'),colors[:1]),colors[0])

    def test_missing_photos_fail_instead_of_returning_only_info_table(self):
        with patch.object(c,'broker_collect',return_value=[dict(product=self.product,source='')]),patch.object(c,'collect_photos',side_effect=ValueError('상품 사진 없음')):
            ctx=Context()
            with self.assertRaisesRegex(RuntimeError,'상품 사진 없음'):c.crawl(ctx)
            self.assertEqual(ctx.rows,[]);self.assertTrue(ctx.errors)

    def test_registration_hash_and_kept_image_detail_contract(self):
        meta=json.loads((ROOT/'brands/tandy_naver_official.json').read_text('utf-8'))
        self.assertEqual(meta['code_hash'],hashlib.sha256((ROOT/'brands/tandy_naver_official.py').read_bytes()).hexdigest())
        for key,value in dict(mapping_mode='manual',photo_exclusion=True,mapping_detail_mode='selected_images_with_tail',mapping_tail_scope='color',mapping_image_order='source',additional_image_count=5).items():self.assertEqual(meta[key],value)


if __name__=='__main__':unittest.main()
