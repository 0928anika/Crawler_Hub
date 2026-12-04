import copy,importlib.util,io,json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'app'))
spec=importlib.util.spec_from_file_location('venus_test',ROOT/'brands/venus_official.py');c=importlib.util.module_from_spec(spec);spec.loader.exec_module(c)
FIX=ROOT/'tests/fixtures/venus'
def product():return json.loads((FIX/'VBR1823.json').read_text(encoding='utf-8'))
def page(p,notice=True):return '<script>'+json.dumps({'__PRELOADED_STATE__':{'__reactQuery':{'queries':[{'state':{'data':p}}]}}})+'</script>'+((FIX/'notice.html').read_text(encoding='utf-8') if notice else '')
class Context:
 def __init__(self,selected=(),code='VBR1823'):self.product_code=code;self.selected=set(selected);self.rows=[];self.logs=[];self.failures=[]
 def enabled(self,f):return f in self.selected
 def checkpoint(self):pass
 def stage(self,m):pass
 def log(self,m,level='INFO'):self.logs.append((m,level))
 def fail_item(self,m):self.failures.append(m)
 def emit_unmapped(self,record,colors,url,shared_detail_html=''):self.rows.append((record,colors,url,shared_detail_html))
def image_check():
 buf=io.BytesIO();Image.new('RGB',(600,800),'#887766').save(buf,'JPEG');return dict(status='accessible',data=buf.getvalue(),width=600,height=800,format='JPEG',reasons=[])
class VenusTests(unittest.TestCase):
 def test_exact_id_without_brand_name_and_with_brand_name(self):
  for name in ['A~E컵 로맨스 핏 허그 와이어 브라','비너스 A~E컵 로맨스 핏 허그 와이어 브라 (VBR1823)']:
   p=product();p['name']=name;data,_=c.parse_product(page(p),'VBR1823');self.assertEqual(data['id'],'VBR1823');self.assertNotIn('비너스',c.clean_product_name(name,['비너스','VENUS'],['VBR1823']))
  with self.assertRaises(c.CrawlError):c.parse_product(page(product()),'VBR9999')
 def test_colors_and_input_scope(self):
  self.assertEqual(c.input_code('vbr1823_gy'),('VBR1823','GY'));self.assertEqual(c.input_code('VBR1823-SK'),('VBR1823','SK'))
  self.assertEqual([x['color_code'] for x in c.palette_for(product())],['GY','SK'])
  self.assertEqual(len(c.palette_for(product(),'SK')),1)
  with self.assertRaises(c.CrawlError):c.palette_for(product(),'XX')
  with self.assertRaises(c.CrawlError):c.input_code('VBR 1823')
 def test_sizes_are_real_combinations_and_include_soldout(self):
  p=product();self.assertIn('70C',c.sizes_for(p,'GY'));self.assertFalse(next(v for v in p['variants'] if v['productId']=='VBR1823_C_GY_70')['orderable'])
  for col in ['GY','SK']:
   self.assertEqual(set(c.sizes_for(p,col)),{v['variationValues']['size']+v['variationValues']['cup_size'] for v in p['variants'] if v['variationValues']['color']==col})
 def test_independent_prices_and_missing_regular_price(self):
  p=product();ctx=Context();cols=c.palette_for(p)
  self.assertIsNone(c.common_price(ctx,p,cols,'price'));self.assertIsNone(c.common_price(ctx,p,cols,'regular_price'))
  for v in p['variants']:v['price']=50000;v['tieredPrices']=[dict(price=83000,pricebook='List Price Book',quantity=1)]
  self.assertEqual(c.common_price(ctx,p,cols,'price'),50000);self.assertEqual(c.common_price(ctx,p,cols,'regular_price'),83000)
  p['variants'][0]['tieredPrices']=[];self.assertIsNone(c.common_price(ctx,p,cols,'regular_price'));self.assertEqual(c.common_price(ctx,p,cols,'price'),50000)
 def test_gallery_is_common_and_excludes_detail_swatches_and_banners(self):
  urls=c.gallery_urls(product());self.assertEqual(len(urls),7)
  self.assertTrue(all('/images/large/' in u and '?sw=1200&q=90' in u for u in urls));self.assertTrue(all('/detail/' not in u and '/swatch/' not in u for u in urls))
  self.assertFalse(c.image_url('https://evil.example/x.jpg'));self.assertFalse(c.image_url('https://sfccprd.venus-eshop.co.kr@evil.example/a'))
 def test_real_bytes_and_same_content_are_checked(self):
  ctx=Context();p=product();check=image_check()
  with patch.object(c,'native_size',return_value=(3000,4000)),patch.object(c,'check_public_image',return_value=check):self.assertEqual(len(c.gallery_candidates(ctx,p)),1)
  small=io.BytesIO();Image.new('RGB',(100,100),'white').save(small,'PNG');check=dict(check,data=small.getvalue())
  with patch.object(c,'native_size',return_value=(3000,4000)),patch.object(c,'check_public_image',return_value=check):self.assertEqual(c.gallery_candidates(ctx,p),[])
  with patch.object(c,'native_size',return_value=(3000,4000)),patch.object(c,'check_public_image',return_value=dict(check,data=b'<html>error</html>')):self.assertEqual(c.gallery_candidates(ctx,p),[])
 def test_cdn_does_not_upgrade_small_originals(self):
  with patch.object(c,'native_size',return_value=(200,300)),patch.object(c,'check_public_image',side_effect=AssertionError('small original must not be enlarged')):
   self.assertEqual(c.gallery_candidates(Context(),product()),[])
  with patch.object(c,'native_size',return_value=(600,800)),patch.object(c,'check_public_image',return_value=image_check()) as check:
   self.assertEqual(len(c.gallery_candidates(Context(),product())),1)
  self.assertTrue(all('sw=600' in call.args[0] for call in check.call_args_list))
 def test_detail_uses_only_product_body_notice_and_official_guide(self):
  p=product();doc=c.BeautifulSoup(page(p),'html.parser');calls=[]
  def check(url,**kwargs):calls.append(url);return image_check()
  with patch.object(c,'check_public_image',side_effect=check):markup=c.detail_html(Context(),doc,p,c.palette_for(p))
  out=c.BeautifulSoup(markup,'html.parser');self.assertEqual(len(out.select('img')),2);self.assertIn('상품정보고시',markup);self.assertIn('CHINA',markup);self.assertIn('202607',markup)
  self.assertTrue(any('/SizeGuide/' in u for u in calls));self.assertFalse(any('banner' in u or 'CardInfo' in u or 'footer' in u for u in calls))
 def test_missing_guide_does_not_invent_and_transient_detail_fails(self):
  p=product();p['c_jitem']='UNKNOWN';p['imageGroups']=[]
  with patch.object(c,'check_public_image',side_effect=AssertionError('no image request')):markup=c.detail_html(Context(),c.BeautifulSoup('','html.parser'),p,c.palette_for(p));self.assertIn('상품정보고시',markup)
  with patch.object(c,'check_public_image',return_value=dict(status='unknown',reasons=[])):
   with self.assertRaises(c.CrawlError):c.detail_html(Context(),c.BeautifulSoup('','html.parser'),product(),c.palette_for(product()))
 def test_optional_work_and_price_selections(self):
  for flags in [set(),{'price'},{'regular_price'},{'price','regular_price'}]:
   ctx=Context(flags|{'main_image'})
   with patch.object(c,'load_page',return_value=page(product())),patch.object(c,'gallery_candidates',return_value=['https://example.test/photo.jpg']),patch.object(c,'detail_html',side_effect=AssertionError('unselected detail')):
    c.crawl(ctx)
   self.assertEqual(len(ctx.rows),1);record,colors,_,detail=ctx.rows[0];self.assertEqual(len(colors),2);self.assertNotIn('size',record);self.assertNotIn('detail_page',record);self.assertEqual(detail,'')
   for key in ['price','regular_price']:self.assertEqual(key in record,key in flags)
  ctx=Context()
  with patch.object(c,'load_page',side_effect=AssertionError('no network')):
   with self.assertRaisesRegex(c.CrawlError,'대표 또는 추가이미지'):c.crawl(ctx)
 def test_sdk_emission_preserves_palette_sizes_and_detail(self):
  from crawler_sdk import CrawlContext
  with tempfile.TemporaryDirectory() as folder:
   headers=json.loads((ROOT/'brands/venus_official.json').read_text(encoding='utf-8'))['output_headers'];events=[]
   ctx=CrawlContext(Path(folder)/'unused.xlsx',Path(folder)/'result.xlsx',0,['main_image','additional_images','size','detail_page'],headers,lambda:None,lambda kind,**data:events.append((kind,data)),input_item={'품번':'VBR1823_SK'},mapping_mode='manual')
   with patch.object(c,'load_page',return_value=page(product())),patch.object(c,'gallery_candidates',return_value=['https://example.test/photo.jpg']),patch.object(c,'detail_html',return_value='<p>공식 상세</p>'):c.crawl(ctx);ctx.finish()
   row=next(data for kind,data in events if kind=='row' and not data.get('header'));self.assertEqual(row['unmapped']['colors'][0]['color_code'],'SK');self.assertIn('70C',row['unmapped']['colors'][0]['size']);self.assertEqual(row['unmapped']['shared_detail_html'],'<p>공식 상세</p>')
if __name__=='__main__':unittest.main()
