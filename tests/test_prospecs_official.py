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

from bs4 import BeautifulSoup
from PIL import Image

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'app'))
spec=importlib.util.spec_from_file_location('prospecs_tests',ROOT/'brands/prospecs_official.py')
c=importlib.util.module_from_spec(spec);spec.loader.exec_module(c)
FIXTURE=ROOT/'tests/fixtures/prospecs'


class ProspecsTests(unittest.TestCase):
    def setUp(self):
        self.source=(FIXTURE/'PR3MD26W805.html').read_text('utf-8')
        self.doc,self.info=c.product_info(self.source,'PR3MD26W805')
        self.stock=json.loads((FIXTURE/'PR3MD26W805-stock.json').read_text('utf-8'))

    def test_input_full_prefix_and_official_product_links(self):
        self.assertEqual(c.input_code('pr3md26w805'),'PR3MD26W805')
        self.assertEqual(c.input_code('PR3MD26W80'),'PR3MD26W80')
        self.assertEqual(c.input_code(c.product_url('PR3MD26W805')),'PR3MD26W805')
        for value in ('프로스펙스','PR3','https://evil.test/product.do?cmd=getProductDetail&PROD_CD=PR3MD26W805','https://user@www.prospecs.com/product.do?cmd=getProductDetail&PROD_CD=PR3MD26W805'):
            with self.assertRaises(c.CrawlError):c.input_code(value)

    def test_full_sku_does_not_search_other_product_codes(self):
        with patch.object(c,'fetch_json') as fetch:
            self.assertEqual(c.discover(Mock(),'PR3MD26W805'),['PR3MD26W805'])
        fetch.assert_not_called()

    def test_actual_official_prefix_search_returns_five_color_skus(self):
        data=json.loads((FIXTURE/'search.json').read_text('utf-8'))
        with patch.object(c,'fetch_json',return_value=data):found=c.discover(Mock(),'PR3MD26W80')
        self.assertEqual(set(found),{'PR3MD26W801','PR3MD26W802','PR3MD26W803','PR3MD26W804','PR3MD26W805'})

    def test_search_reads_all_pages_and_ignores_other_models(self):
        pages=[{'TOT_CNT':'3','CURRENT_PAGE':1,'dataList':[{'PROD_CD':'PR3MD26W801'},{'PROD_CD':'PW3WN26W701'}]},
               {'TOT_CNT':'3','CURRENT_PAGE':2,'dataList':[{'PROD_CD':'PR3MD26W805'}]}]
        with patch.object(c,'fetch_json',side_effect=pages):self.assertEqual(c.discover(Mock(),'PR3MD26W80'),['PR3MD26W801','PR3MD26W805'])

    def test_zero_results_are_distinct_from_malformed_search_data(self):
        with patch.object(c,'fetch_json',return_value={'TOT_CNT':'0','CURRENT_PAGE':1,'dataList':[]}):
            with self.assertRaisesRegex(c.CrawlError,'검색 결과 0건'):c.discover(Mock(),'PZZZZZZZZZ')
        with patch.object(c,'fetch_json',return_value={'dataList':[]}):
            with self.assertRaisesRegex(c.CrawlError,'검색 구조 확인 실패'):c.discover(Mock(),'PZZZZZZZZZ')

    def test_search_does_not_silently_finish_when_next_page_is_empty(self):
        pages=[{'TOT_CNT':'2','CURRENT_PAGE':1,'dataList':[{'PROD_CD':'PR3MD26W801'}]},
               {'TOT_CNT':'2','CURRENT_PAGE':2,'dataList':[]}]
        with patch.object(c,'fetch_json',side_effect=pages):
            with self.assertRaisesRegex(c.CrawlError,'다음 페이지'):c.discover(Mock(),'PR3MD26W80')

    def test_real_identity_color_and_independent_prices(self):
        self.assertEqual(self.info['product_name'],'립스탑 경량 다운 자켓')
        self.assertEqual((self.info['color_name'],self.info['color_code']),('BLACK',''))
        self.assertEqual((self.info['price'],self.info['regular_price']),(132300,189000))
        shoe=(FIXTURE/'PR0UR26S113.html').read_text('utf-8')
        _,info=c.product_info(shoe,'PR0UR26S113')
        self.assertEqual(info['price'],149000);self.assertIsNone(info['regular_price'])

    def test_foreign_brand_and_mismatched_sku_are_rejected(self):
        with self.assertRaisesRegex(c.CrawlError,'브랜드 불일치'):c.product_info(self.source.replace('brandCdInfo = "P"','brandCdInfo = "OTHER"'),'PR3MD26W805')
        with self.assertRaisesRegex(c.CrawlError,'품번 불일치'):c.product_info(self.source,'PR3MD26W801')

    def test_soldout_sizes_keep_zeros_without_measurement_only_size_090(self):
        self.stock['dataList'][0]['STOCK_QTY']=0
        with patch.object(c,'fetch_json',return_value=self.stock):sizes=c.sizes(Mock(),self.doc,'PR3MD26W805')
        self.assertEqual(sizes,'095,100,105,110');self.assertNotIn('090',sizes)

    def test_stock_size_name_does_not_add_duplicate_internal_code(self):
        stock={'dataList':[dict(ITEM_CD='PR3MD26W805',SIZE_CD='000',SIZE_NM='FREE',STOCK_QTY=0)]}
        doc=BeautifulSoup('<div class="prd-detail-page"><div class="top-sec"><div class="size-btn-wrap"><button data-size="000" disabled>FREE</button></div></div></div>','html.parser')
        with patch.object(c,'fetch_json',return_value=stock):self.assertEqual(c.sizes(Mock(),doc,'PR3MD26W805'),'FREE')

    def test_other_product_stock_is_not_used(self):
        self.stock['dataList'][0]['ITEM_CD']='PR3MD26W801'
        with patch.object(c,'fetch_json',return_value=self.stock):
            with self.assertRaisesRegex(c.CrawlError,'옵션 품번 불일치'):c.sizes(Mock(),self.doc,'PR3MD26W805')

    def test_gallery_is_scoped_to_actual_sku_and_front_photo_is_first(self):
        urls=c.gallery_urls(self.doc,'PR3MD26W805')
        self.assertEqual(len(urls),12)
        self.assertIn('/PR3MD26W805_01.jpg/',urls[0])
        self.assertTrue(all('/PR3MD26W805/' in u for u in urls))
        self.assertFalse(any('/PR3MT26M411/' in u or '/model/' in u for u in urls))

    def test_modular_body_contains_real_photos_features_specs_and_original_tables(self):
        with patch.object(c,'checked',return_value={}):markup=c.detail(Mock(),self.doc,'PR3MD26W805',{})
        doc=BeautifulSoup(markup,'html.parser')
        self.assertEqual(len(doc.select('img')),16);self.assertEqual(len(doc.select('table')),2)
        self.assertIn('립스탑 구조',doc.get_text());self.assertIn('가슴 단면',doc.get_text());self.assertIn('제품소재',doc.get_text())
        for excluded in ('배송비 입금계좌','맞춤 제품 추천','<script','<button','<iframe','PR3MT26M411'):
            self.assertNotIn(excluded,markup)

    def test_image_strip_body_is_kept_without_duplicating_top_gallery(self):
        doc=copy.deepcopy(self.doc);area=doc.select_one('.info-img-sec')
        area.append(BeautifulSoup('<img src="https://image.prospecs.com/files/upload/detail-uuid.jpg"><p>공식 상세 본문</p>','html.parser'))
        with patch.object(c,'checked',return_value={}):markup=c.detail(Mock(),doc,'PR3MD26W805',{})
        self.assertIn('detail-uuid.jpg',markup);self.assertIn('공식 상세 본문',markup)
        self.assertNotIn('/PR3MD26W805_01.jpg/',markup);self.assertIn('제품소재',markup)

    def test_detail_never_finishes_with_tables_only(self):
        doc=copy.deepcopy(self.doc)
        for node in doc.select('img'):node.decompose()
        with self.assertRaisesRegex(c.CrawlError,'상세 이미지 미수집'):c.detail(Mock(),doc,'PR3MD26W805',{})

    def test_unselected_images_and_size_do_not_run_requests(self):
        ctx=Mock();ctx.product_code='PR3MD26W805';ctx.enabled.return_value=False
        with patch.object(c,'fetch',return_value=self.source),patch.object(c,'fetch_json') as api,patch.object(c,'checked') as image:
            c.crawl(ctx)
        api.assert_not_called();image.assert_not_called();ctx.emit_result.assert_called_once()
        row=ctx.emit_result.call_args.args[0]
        self.assertEqual(row['color_name'],'BLACK')
        for key in ('price','regular_price','size','category','main_image','detail_page'):self.assertNotIn(key,row)

    def test_sdk_automatic_result_has_selected_photos_size_and_nonempty_detail(self):
        from crawler_sdk import CrawlContext
        meta=json.loads((ROOT/'brands/prospecs_official.json').read_text('utf-8'));events=[]
        buf=io.BytesIO();Image.new('RGB',(800,800),'#e1e1e1').save(buf,'JPEG')
        def image_check(url,**kwargs):return dict(status='accessible',data=buf.getvalue()+url.encode(),format='JPEG',width=800,height=800)
        with tempfile.TemporaryDirectory() as folder:
            ctx=CrawlContext('unused',Path(folder)/'out.xlsx',0,['size','price','regular_price','main_image','additional_images','detail_page'],meta['output_headers'],lambda:None,lambda kind,**d:events.append((kind,d)),input_item={'품번':'PR3MD26W805'},mapping_mode='automatic')
            with patch.object(c,'fetch',return_value=self.source),patch.object(c,'fetch_json',return_value=self.stock),patch.object(c,'check_public_image',side_effect=image_check):
                c.crawl(ctx);ctx.finish()
        rows=[dict(zip(meta['output_headers'],r['row'])) for kind,r in events if kind=='row' and not r.get('header')]
        self.assertEqual(len(rows),1);row=rows[0]
        self.assertEqual(row['사이즈'],'095,100,105,110');self.assertEqual(row['색상명'],'BLACK');self.assertEqual(row['색상코드'],'')
        self.assertIn('_01.jpg/',row['대표이미지']);self.assertEqual(len(row['추가이미지'].split(',')),9)
        self.assertEqual(row['상세페이지 HTML'].count('<img'),16)

    def test_metadata_code_hash_and_input_examples(self):
        meta=json.loads((ROOT/'brands/prospecs_official.json').read_text('utf-8'))
        self.assertEqual(meta['code_hash'],hashlib.sha256((ROOT/'brands/prospecs_official.py').read_bytes()).hexdigest())
        self.assertFalse(meta['official_color_codes']);self.assertEqual(meta['mapping_mode'],'automatic')
        for example in meta['guide']['examples']:self.assertRegex(example,meta['guide']['pattern'])


if __name__=='__main__':unittest.main()
