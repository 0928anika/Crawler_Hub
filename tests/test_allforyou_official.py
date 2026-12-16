import sys,unittest
from pathlib import Path
from unittest.mock import patch
from bs4 import BeautifulSoup
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import allforyou_official as c
class C:
 def checkpoint(self):pass
 def log(self,*a):pass
class Tests(unittest.TestCase):
 def test_real_cdn_gallery_and_main_order(self):
  for color in ('925','190'):
   doc=BeautifulSoup((ROOT/'tests/fixtures/allforyou'/(color+'.html')).read_text('utf-8'),'html.parser');urls=c.gallery_urls(doc,c.SITE+'/product/detail.html?product_no=1')
   self.assertGreaterEqual(len(urls),7);self.assertIn('cafe24img.poxo.com',urls[0]);self.assertEqual(urls[0],doc.select_one('img.BigImage')['src']);self.assertFalse(any('/allforyou/' in u or '/web/upload/' in u for u in urls))
 def test_future_cdn_and_path_are_read_without_rewrites(self):
  doc=BeautifulSoup('<div class="imgArea"><img class="BigImage" src="//new-cdn.example.org/new-layout/2030/front.webp"><div class="xans-product-mobileimage"><img src="https://new-cdn.example.org/opaque/back.jpg"></div><div id="prdDetail"><img src="https://new-cdn.example.org/detail.jpg"></div><div class="relation"><img src="https://new-cdn.example.org/other-product.jpg"></div></div>','html.parser')
  self.assertEqual(c.gallery_urls(doc,c.SITE),['https://new-cdn.example.org/new-layout/2030/front.webp','https://new-cdn.example.org/opaque/back.jpg'])
 def test_lazy_original_and_srcset_largest_are_used(self):
  doc=BeautifulSoup('<div class="imgArea"><img class="BigImage" src="data:image/gif;base64,x" data-original="//cdn.example.org/front.jpg"><img src="/tiny.jpg" srcset="//cdn.example.org/small.jpg 300w, //cdn.example.org/original.jpg 1400w"></div>','html.parser');urls=c.gallery_urls(doc,c.SITE)
  self.assertEqual(urls[:2],['https://cdn.example.org/front.jpg','https://cdn.example.org/original.jpg'])
 def test_legacy_local_host_still_works_and_duplicate_is_removed(self):
  doc=BeautifulSoup('<div class="imgArea"><img class="BigImage" src="/web/product/big/old.jpg"><img src="/web/product/big/old.jpg"><img src="/web/product/extra/big/back.jpg"></div>','html.parser');self.assertEqual(len(c.gallery_urls(doc,c.SITE)),2)
 def test_no_images_is_explicit_failure_not_blank_success(self):
  with self.assertRaisesRegex(c.CrawlError,'갤러리 이미지 미수집'):c.gallery(C(),BeautifulSoup('<div class="imgArea"></div>','html.parser'),c.SITE,{})
 def test_checked_photos_keep_representative_and_five_extra_slots(self):
  doc=BeautifulSoup((ROOT/'tests/fixtures/allforyou/925.html').read_text('utf-8'),'html.parser')
  with patch.object(c,'image_info',side_effect=lambda ctx,url,cache:('JPEG',1000,1200,False,url,'')):main,extras=c.gallery(C(),doc,c.SITE,{})
  self.assertEqual(main,doc.select_one('img.BigImage')['src']);self.assertEqual(len(extras.split(',')),5);self.assertNotIn('/small/',extras)
if __name__=='__main__':unittest.main()
