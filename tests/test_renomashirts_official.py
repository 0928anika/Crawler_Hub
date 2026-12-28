"""Offline regressions for Renoma Shirts' Imweb listing, options and photo review."""
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'app'), str(ROOT/'brands')]
import automatic_photo_review as review
import photo_exclusion
import renomashirts_official as shirts
from crawler_sdk import CrawlContext
from registry import get_brand
from storage import validate_input


SEARCH = '''
<div class="sw2-filter"><span class="sw2-check-label">슬림핏</span></div>
<div class="sw2-result">
 <a class="sw2-card-name" href="/24/?idx=233">RPFSL1-120-WH</a>
 <a class="sw2-card-name" href="/24/?idx=234">RPFSL1-120-GY</a>
 <a class="sw2-card-name" href="/24/?idx=234">RPFSL1-120-GY</a>
</div>
<a href="/shop_view/?idx=99">RPFSL1-120-BK</a>'''
CDN = 'https://cdn.imweb.me/upload/store/'


def product(idx='233', color='WH'):
    name = 'RPFSL1-120-' + color
    product_data = json.dumps(dict(name=name, idx=int(idx), original_price=178000, price=169000))
    schema = json.dumps({'@type':'Product', 'name':name, 'offers':{'url':'/shop_view/?idx='+idx}})
    crumbs = json.dumps({'@type':'BreadcrumbList','itemListElement':[
        {'item':'/shirts','name':'남성 셔츠'}, {'item':'/24','name':'드레스'}, {'name':name}]})
    return f'''
     <div id="prod_goods_form"><h1 class="view_tit">{name}</h1><span class="real_price">169,000원</span></div>
     <script>const productData = {product_data};</script>
     <script type="application/ld+json">{schema}</script>
     <script type="application/ld+json">{crumbs}</script>
     <div id="prod_image_list"><img src="https://cdn-optimized.imweb.me/upload/store/{idx}.jpg?w=750"></div>
     <template id="prodDetailPC">
       <img src="{CDN}{idx}.jpg"><img src="{CDN}back.jpg"><img src="{CDN}copy.jpg">
       <img src="{CDN}care.jpg"><img src="{CDN}banner.jpg">
       <img src="https://other.example/upload/other.jpg">
     </template><img src="{CDN}footer.jpg">'''


def image_result(url, **kwargs):
    with Image.new('RGB', (700,700), 'white' if url.endswith('233.jpg') else 'gray') as image:
        if url.endswith('care.jpg'):
            draw = ImageDraw.Draw(image)
            draw.rectangle((200,0,500,699),fill='white')
            for x in range(216,490,5):
                for y in range(60,400,12):
                    draw.rectangle((x,y,x+1,y+6),fill='black')
                draw.line((x,490,x,560),fill='black',width=2)
        buf = io.BytesIO()
        image.save(buf, 'PNG')
        return dict(status='accessible', format='PNG', width=700, height=700, data=buf.getvalue())


def ctx_for(code, *fields):
    ctx = Mock(product_code=code)
    ctx.enabled.side_effect = fields.__contains__
    return ctx


class RenomaShirtsTests(unittest.TestCase):
    def test_registered_examples_and_input_aliases(self):
        brand = get_brand('renomashirts_official')
        self.assertTrue(brand['available'] and brand['photo_exclusion'])
        result, _, _ = validate_input({'codes':'\n'.join(brand['guide']['examples'])}, brand)
        self.assertTrue(result['valid'])
        self.assertFalse(result['warnings'])
        for sku in ['rpfsl1-120-wh','RPFSL1120_wh','RPFSL1120WH']:
            self.assertEqual(shirts.split_code(sku), ('RPFSL1-120','WH'))
        self.assertIsNone(shirts.split_code('RPFSL1-1200'))

    def test_base_collects_exact_colors_once_and_skips_unselected_requests(self):
        ctx = ctx_for('rpfsl1120','price','regular_price','category')
        with patch.object(shirts.renoma,'get_html',side_effect=[
                (SEARCH,shirts.SITE), (product(),shirts.SITE+'/24/?idx=233'),
                (product('234','GY'),shirts.SITE+'/24/?idx=234')]) as page, \
             patch.object(shirts.renoma,'get_json') as options, patch.object(shirts.renoma,'inspect') as inspect:
            shirts.crawl(ctx)
        self.assertEqual(page.call_count,3)
        self.assertIn('keyword=RPFSL1-120',page.call_args_list[0].args[1])
        options.assert_not_called()
        inspect.assert_not_called()
        rows = [call.args[0] for call in ctx.emit_result.call_args_list]
        self.assertEqual([r['color_code'] for r in rows],['WH','GY'])
        for row in rows:
            self.assertEqual(row['product_code'],'RPFSL1-120')
            self.assertEqual(row['product_name'],'남성 슬림핏 드레스 셔츠')
            self.assertEqual(row['category'],'남성 셔츠 > 드레스')
            self.assertEqual((row['price'],row['regular_price']),(169000,178000))
            self.assertEqual(row['color_name'], '')
            self.assertNotIn('size',row)

    def test_no_prefix_or_recommended_product_matches(self):
        with patch.object(shirts.renoma,'get_html',return_value=(SEARCH,shirts.SITE)):
            for code in ('RPFSL1-120-BK','RPFSL1-121'):
                ctx = ctx_for(code)
                with self.assertRaisesRegex(shirts.Error,'일치하는'):
                    shirts.crawl(ctx)
                ctx.emit_result.assert_not_called()
                ctx.fail_item.assert_called_once()

    def test_wrong_detail_id_or_shade_never_emits_partial_rows(self):
        for page in (product('234','WH'),product('235','GY')):
            ctx = ctx_for('RPFSL1-120')
            with patch.object(shirts.renoma,'get_html',side_effect=[
                    (SEARCH,shirts.SITE),(product(),shirts.SITE+'/24/?idx=233'),(page,shirts.SITE+'/24/?idx=234')]):
                with self.assertRaises(shirts.Error):
                    shirts.crawl(ctx)
            ctx.emit_result.assert_not_called()

    def test_direct_link_and_options_do_not_guess_from_size_guide(self):
        url = shirts.SITE+'/shirts/?idx=233'
        for markup, result in [('', ''), ('''<div class="dropdown-item"><span class="blocked">095</span></div>
                <div class="dropdown-item">100 (품절)</div><div class="dropdown-item">WH</div>''','095,100')]:
            ctx = ctx_for(url+'&tracking=discard','size')
            with patch.object(shirts.renoma,'get_html',return_value=(product(),url)) as page, \
                 patch.object(shirts.renoma,'get_json',return_value=dict(msg='SUCCESS',option_html=markup)):
                shirts.crawl(ctx)
            self.assertEqual(page.call_count,1)
            row = ctx.emit_result.call_args.args[0]
            self.assertEqual(row['product_url'],url)
            self.assertEqual(row['size'],result)
            self.assertNotIn('price',row)
        with patch.object(shirts.renoma,'get_html') as page:
            with self.assertRaises(shirts.Error):
                shirts.crawl(ctx_for('https://renomamall.co.kr.other.example/shirts/?idx=233'))
            page.assert_not_called()

    def test_sdk_originals_label_and_duplicate_handling(self):
        brand = get_brand('renomashirts_official')
        events = []
        with tempfile.TemporaryDirectory() as tmp:
            ctx = CrawlContext('unused',Path(tmp)/'output.xlsx',0,
                ['main_image','additional_images','detail_page'],brand['output_headers'],lambda:None,
                lambda kind,**data:events.append((kind,data)),input_item={'품번':'RPFSL1-120_WH'})
            with patch.object(shirts.renoma,'get_html',side_effect=[
                (SEARCH,shirts.SITE),(product(),shirts.SITE+'/24/?idx=233')]) as page, \
                 patch.object(shirts.renoma,'check_public_image',side_effect=image_result) as check:
                shirts.crawl(ctx)
                ctx.finish()
        self.assertEqual(page.call_count,2)
        self.assertEqual([call.args[0] for call in check.call_args_list],
                         [CDN+name+'.jpg' for name in ('233','back','copy','care')])
        row, = [dict(zip(brand['output_headers'],d['row'])) for k,d in events if k=='row' and not d['header']]
        self.assertEqual(row['대표이미지'],CDN+'233.jpg')
        self.assertEqual(row['추가이미지'].split(','),[CDN+'back.jpg']*5)
        self.assertIn('care.jpg',row['상세페이지 HTML'])
        self.assertNotIn('copy.jpg',row['상세페이지 HTML'])
        self.assertIn('alt="상품정보고시"',row['상세페이지 HTML'])
        self.assertEqual(list(review.detail_urls({'raw':row})),[CDN+'233.jpg',CDN+'back.jpg'])

    def test_code_only_photo_review_uses_the_code_once(self):
        group = dict(id='g',code='RPFSL1-120',name='셔츠',
                     colors=[dict(id='c',color_name='WH',color_code='WH',label='WH (WH)')],
                     images=[dict(id='i',url=CDN+'233.jpg',assigned_colors=['c'])])
        with tempfile.TemporaryDirectory() as folder:
            job = Mock(brand=get_brand('renomashirts_official'),selected=['main_image'],dir=Path(folder))
            with patch.object(photo_exclusion,'base_view',return_value=dict(groups=[group],excluded_tasks=[])):
                gallery = photo_exclusion.gallery(job,preview=True)
        self.assertEqual(gallery['photos'][0]['colors'],'WH')
        self.assertEqual(group['colors'][0]['label'],'WH (WH)')

    def test_no_usable_photos_fails_instead_of_empty_success(self):
        ctx = ctx_for('RPFSL1-120_WH','main_image')
        with patch.object(shirts.renoma,'get_html',side_effect=[
                (SEARCH,shirts.SITE),(product(),shirts.SITE+'/24/?idx=233')]), \
             patch.object(shirts.renoma,'check_public_image',return_value=dict(status='inaccessible',reasons=['404'])):
            with self.assertRaisesRegex(shirts.Error,'개별 사진'):
                shirts.crawl(ctx)
        ctx.emit_result.assert_not_called()


if __name__ == '__main__':
    unittest.main()
