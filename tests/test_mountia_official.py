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
from unittest.mock import Mock,patch
from urllib.parse import parse_qs,urlsplit
from PIL import Image

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'app'))
spec=importlib.util.spec_from_file_location('mountia_identity_tests',ROOT/'brands/mountia_official.py');c=importlib.util.module_from_spec(spec);spec.loader.exec_module(c)
FIXTURE=ROOT/'tests/fixtures/mountia'


class MountiaTests(unittest.TestCase):
    def setUp(self):
        self.doc=c.parse((FIXTURE/'1MQPNWV001-NA.html').read_text('utf-8'))
        self.source=(FIXTURE/'1MQPNWV001-NA.html').read_text('utf-8')
        c._INDEX.update(ts=0,items={})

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
