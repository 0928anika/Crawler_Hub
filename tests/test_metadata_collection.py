import sys,tempfile,unittest,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'app'))
from crawler_sdk import CrawlContext
class MetadataCollectionTests(unittest.TestCase):
 def context(self,folder,selected):
  return CrawlContext('unused',Path(folder)/'result.xlsx',0,selected,['품번','상품명','색상','색상명','색상코드','상품 링크','판매가','대표이미지','추가이미지'],lambda:None,lambda *a,**k:None,input_item={'품번':'STYLE'},mapping_mode='manual')
 def test_palette_emits_only_requested_metadata_and_deduplicates_photo_rows(self):
  with tempfile.TemporaryDirectory(dir=ROOT/'tests') as folder:
   ctx=self.context(folder,['price']);record=dict(product_code='STYLE',product_name='Jacket',product_url='https://shop.test/p/1',price=9000)
   colors=[dict(color_code='BK',color_name='Black'),dict(color_code='WH',color_name='White')]
   ctx.emit_unmapped(record,colors,'https://img.test/front.jpg');ctx.emit_unmapped(record,colors,'https://img.test/back.jpg');ctx.finish()
   self.assertEqual(ctx._sheet.max_row,3);self.assertEqual(ctx._unmapped_count,0);self.assertFalse(ctx.enabled('main_image'))
   for row in ctx._sheet.iter_rows(min_row=2,values_only=True):self.assertEqual(row[-2:],(None,None));self.assertEqual(row[6],9000)
 def test_input_validation_does_not_restore_forced_image_fields(self):
  from registry import get_brand
  from storage import validate_input
  brand=get_brand('cindykids_eland_studio');brand=dict(brand,required_optional_fields=['main_image','additional_images'])
  result,_,_=validate_input(dict(codes='CITM26T12',selected=['price']),brand)
  self.assertTrue(result['valid']);self.assertEqual(result['selected'],['price'])
 def test_legacy_studio_guard_is_internal_not_a_selected_output(self):
  with tempfile.TemporaryDirectory(dir=ROOT/'tests') as folder:
   script=Path(folder)/'brand.py';script.write_text("def crawl(ctx):\n if not (ctx.enabled('main_image') or ctx.enabled('additional_images')):\n  raise ValueError('photos required')\n",encoding='utf-8')
   ctx=self.context(folder,['price']);ctx.configure_collection(script);self.assertTrue(ctx.enabled('main_image'));self.assertNotIn('main_image',ctx.selected)
   ctx.emit_result(dict(product_name='Jacket',product_url='https://shop.test/p/1',color='Black',price=9000,main_image='https://img.test/internal.jpg'));ctx.finish();self.assertEqual(ctx._sheet.cell(2,8).value,None)
if __name__=='__main__':unittest.main()
