import copy
import hashlib
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import superior_naver_official as c

class Context:
    product_code='IW0FOJO40587'
    def __init__(self,fields=()):self.fields=fields;self.rows=[];self.errors=[];self.logs=[]
    def enabled(self,k):return k in self.fields
    def checkpoint(self):pass
    def stage(self,*a):pass
    def log(self,*a):self.logs.append(a)
    def fail_item(self,e):self.errors.append(e)
    def emit_result(self,row):self.rows.append(row)
    def emit_unmapped(self,row,colors,url,shared_detail_html=''):self.rows.append((row,colors,url,shared_detail_html))

def product():
    return dict(id=12679161534,name='[슈페리어] 여성 중량 롱 다운점퍼 보르도 (IW0FOJO40587)',
                channel=dict(brandUrl='superior',channelUid=c.CHANNEL_UID),
                naverShoppingSearchInfo=dict(modelName='IW0FOJO40587'),
                options=[dict(groupName='색상'),dict(groupName='사이즈')],
                optionCombinations=[dict(optionName1='87 보르도',optionName2=s,price=0,stockQuantity=0) for s in ('090','095','100')],
                salePrice=599000,discountedSalePrice=139000)

class Tests(unittest.TestCase):
    def test_inputs_and_other_store_rejection(self):
        for value in ('iw0fojo40587','IW0FOJO40587'):
            self.assertEqual(c.input_identifier(value),'IW0FOJO40587')
        self.assertEqual(c.input_identifier('https://brand.naver.com/superior/products/12679161534?x=1'),'12679161534')
        for value in ('https://brand.naver.com/crocs/products/12679161534','https://evil.example/superior/products/12679161534','https://user@brand.naver.com/superior/products/12679161534'):
            with self.assertRaises(ValueError):c.input_identifier(value)
        with self.assertRaises(ValueError):c.store_slug('polham')
    def test_exact_full_sku_and_clean_name(self):
        p=product()
        self.assertTrue(c.exact_model(p,'IW0FOJO40587'))
        for other in ('IW0FOJO405','IW0FOJO40588','0FOJO40587'):
            self.assertFalse(c.exact_model(p,other))
        self.assertEqual(c.clean_product_name(p),'여성 중량 롱 다운점퍼 보르도')
        p['naverShoppingSearchInfo']={}
        self.assertEqual(c.product_model(p),'IW0FOJO40587')
    def test_product_identity_and_store(self):
        p=product();c.verify_product(p,'12679161534')
        with self.assertRaises(ValueError):c.verify_product(p,'12679161535')
        p['channel']['brandUrl']='other'
        with self.assertRaises(ValueError):c.verify_product(p,'12679161534')
    def test_state_nested_product_and_wrong_channel(self):
        p=product();state=dict(channel=dict(brandUrl='superior'),product={'key':p})
        markup='<script>window.__PRELOADED_STATE__='+json.dumps(state)+';</script>'
        self.assertEqual(c.state_from(markup)['product']['id'],p['id'])
        with self.assertRaises(ValueError):c.state_from(markup.replace('superior','other'))
    def test_soldout_sizes_and_leading_zero_preserved(self):
        colors,deltas=c.option_palette(product())
        self.assertEqual(colors[0]['color_code'],'87')
        self.assertEqual(colors[0]['size'],'090,095,100')
        self.assertEqual(deltas,[0,0,0])
    def test_fields_disabled_do_not_download_images_or_detail(self):
        ctx=Context(('size','price','regular_price'))
        with patch.object(c,'prefetch_images') as prefetch,patch.object(c,'public_image') as image,patch.object(c,'detail_markup') as detail:
            c.collect_one(ctx,'12679161534',(product(),'',c.SITE+'/superior/products/12679161534'))
        image.assert_not_called();detail.assert_not_called()
        self.assertEqual(ctx.rows[0]['product_code'],'IW0FOJO40587')
        self.assertEqual(ctx.rows[0]['size'],'090,095,100')
        self.assertEqual(ctx.rows[0]['price'],139000)
        self.assertEqual(ctx.rows[0]['regular_price'],599000)
    def test_color_mapping_uses_validated_photos_and_sizes(self):
        ctx=Context(('main_image','additional_images','size'))
        with patch.object(c,'prefetch_images'),patch.object(c,'photo_candidates',return_value=['https://shop-phinf.pstatic.net/a.jpg']):
            c.collect_one(ctx,'12679161534',(product(),'',c.SITE+'/superior/products/12679161534'))
        self.assertEqual(ctx.rows[0][1][0]['size'],'090,095,100')
        self.assertEqual(ctx.rows[0][1][0]['color_code'],'87')
    def test_detail_omits_shipping_and_keeps_original_information(self):
        p=product();p['productInfoProvidedNoticeView']={'basic':{'제품소재':'폴리에스터 100%','색상':'보르도','배송안내':'택배 배송','A/S 책임자':'고객센터'}}
        ctx=Context(('detail_page',))
        markup=c.detail_markup(ctx,'<div class="se-main-container"><p>여성 롱 다운</p><p>배송 및 반품 안내</p></div>',p,{})
        self.assertIn('폴리에스터 100%',markup)
        self.assertIn('여성 롱 다운',markup)
        self.assertNotIn('배송',markup)
        self.assertNotIn('고객센터',markup)
    def search(self,rows,total=None,keyword='IW0FOJO40587',status=200):
        page=Mock();page.url=c.SITE+'/superior/search';page.goto.return_value.status=status
        state=dict(channel=dict(brandUrl='superior'),keywordSearch=dict(keyword=keyword,totalCount=len(rows) if total is None else total,simpleProducts=rows))
        page.content.return_value='<script>window.__PRELOADED_STATE__='+json.dumps(state)+';</script>'
        browser=Mock()
        return page,browser
    def test_search_exact_sku_and_recommendations_filtered(self):
        wrong=product();wrong['id']=11111111111;wrong['naverShoppingSearchInfo']['modelName']='IW0FOJO40588';wrong['name']='다른 품번 IW0FOJO40588'
        page,browser=self.search([product(),wrong])
        with patch.object(c,'existing_product_tab',return_value=page):self.assertEqual(c.resolve_numbers(Context(),browser,'IW0FOJO40587'),['12679161534'])
    def test_search_429_is_not_zero_results(self):
        page,browser=self.search([],status=429)
        with patch.object(c,'existing_product_tab',return_value=page),self.assertRaisesRegex(ValueError,'접근 제한'):c.resolve_numbers(Context(),browser,'IW0FOJO40587')
    def test_search_zero_explains_color_suffix(self):
        page,browser=self.search([])
        with patch.object(c,'existing_product_tab',return_value=page),self.assertRaisesRegex(ValueError,'색상코드'):c.resolve_numbers(Context(),browser,'IW0FOJO40587')
    def test_search_repeated_page_fails_instead_of_partial_success(self):
        page,browser=self.search([product()],total=10)
        with patch.object(c,'existing_product_tab',return_value=page),self.assertRaisesRegex(ValueError,'반복'):c.resolve_numbers(Context(),browser,'IW0FOJO40587')
    def test_direct_product_number_skips_search(self):
        self.assertEqual(c.resolve_numbers(Context(),Mock(),'12679161534'),['12679161534'])
    def test_crawl_is_pinned_to_superior_and_rejects_mismatched_sku(self):
        ctx=Context()
        with patch.object(c,'broker_collect',return_value=[{'product':product()}]),patch.object(c,'collect_one') as collect:c.crawl(ctx)
        self.assertEqual(c.STORE,'superior');collect.assert_called_once()
        ctx.product_code='IW0FOJO40588'
        with patch.object(c,'broker_collect',return_value=[{'product':product()}]),self.assertRaisesRegex(ValueError,'품번'):c.crawl(ctx)
    def test_registration_hash_and_no_dynamic_store_input(self):
        data=json.loads((ROOT/'brands/superior_naver_official.json').read_text(encoding='utf-8'))
        self.assertFalse(data['store_input'])
        self.assertEqual(data['code_hash'],hashlib.sha256((ROOT/'brands/superior_naver_official.py').read_bytes()).hexdigest())
    def test_actual_product_notice_sizes_and_prices(self):
        p=json.loads((ROOT/'tests/fixtures/superior_naver/12679161534.json').read_text(encoding='utf-8'))
        c.verify_product(p,'12679161534')
        colors,deltas=c.option_palette(p)
        self.assertEqual(colors,[dict(color_name='보르도',color_code='87',size='090,095,100,105')])
        self.assertEqual(c.selected_price(Context(),p,deltas),196000)
        self.assertEqual(c.selected_regular_price(p),1118000)
        self.assertEqual(c.product_model(p),'IW0FOJO40587')
        p['channel']['channelUid']='other-store'
        with self.assertRaises(ValueError):c.verify_product(p,'12679161534')
    def test_rendered_search_with_empty_initial_state(self):
        markup='<h3>전체 상품(총 1개)</h3><a href="/superior/products/12679161534"><img alt="[슈페리어] 여성 다운 (IW0FOJO40587)"></a><a href="/superior/products/12679161534">상품 상세보기</a>'
        result=c.rendered_search(markup,'IW0FOJO40587')
        self.assertEqual(result['totalCount'],1)
        self.assertEqual(len(result['simpleProducts']),1)
        self.assertTrue(c.exact_model(result['simpleProducts'][0],'IW0FOJO40587'))
        self.assertEqual(c.rendered_search('<p>검색어와 일치하는 상품이 없습니다.</p>','test')['totalCount'],0)
        self.assertIsNone(c.rendered_search('<p>접근이 제한되었습니다.</p>','test'))

if __name__=='__main__':unittest.main()
