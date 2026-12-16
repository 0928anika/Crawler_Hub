"""Square product crops, native detail strips and final WING URL boundaries."""
import importlib
import io
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from urllib.parse import parse_qs,urlsplit

from bs4 import BeautifulSoup
from PIL import Image,ImageDraw,ImageOps

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
from local_images import crop_url,wing_image_url_allowed
import palmsprings_naver_official as palm
import tandy_naver_official as tandy


def query(url):return parse_qs(urlsplit(url).query,keep_blank_values=True)


class SquareCropTests(unittest.TestCase):
    def test_portrait_and_landscape_preserve_native_crop_before_white_square(self):
        source='https://cdn.example.com/photo.jpg?style=09&key=a+b%2F,c'
        for box in ((0,50,600,950),(20,0,920,600)):
            with self.subTest(box=box):
                url=crop_url(source,box,square=1000,source_format='JPEG');params=query(url)
                self.assertEqual(params['url'],[source]);self.assertNotIn(',',url)
                self.assertEqual([int(params.get(key,['0'])[0]) for key in ('cx','cy')],list(box[:2]))
                self.assertEqual([int(params[key][0]) for key in ('cw','ch')],[box[2]-box[0],box[3]-box[1]])
                self.assertEqual((params['w'],params['h'],params['fit'],params['cbg']),(['1000'],['1000'],['contain'],['fff']))
                self.assertIn('precrop',params);self.assertNotIn('we',params)

    def test_native_detail_has_no_resize_and_original_gallery_uses_no_rectangle(self):
        native=query(crop_url('https://cdn.example.com/strip.jpg',(0,1000,800,4000),source_format='JPEG'))
        self.assertEqual([native[key][0] for key in ('cx','cy','cw','ch')],['0','1000','800','3000'])
        for key in ('w','h','fit','cbg','precrop'):self.assertNotIn(key,native)
        gallery=query(crop_url('https://cdn.example.com/gallery.png',square=1000,source_format='PNG'))
        for key in ('cx','cy','cw','ch','precrop'):self.assertNotIn(key,gallery)
        self.assertEqual((gallery['output'],gallery['bg'],gallery['cbg']),(['jpg'],['fff'],['fff']))

    def test_invalid_crop_and_canvas_are_rejected(self):
        for box in ((0,0,0,900),(-1,0,600,900),(0,0,600.0,900),(True,0,600,900)):
            with self.assertRaises(ValueError):crop_url('https://cdn.example.com/a.jpg',box,square=1000)
        for square in (0,-1,True,1000.0):
            with self.assertRaises(ValueError):crop_url('https://cdn.example.com/a.jpg',square=square)

    def test_both_redface_crawlers_square_gallery_and_body_cuts(self):
        image=Image.new('RGB',(800,1300),'white');image.info['source_format']='JPEG'
        ImageDraw.Draw(image).rectangle((100,100,700,1200),fill='black')
        for name in ('redface_official_crop','redface_official_ocr'):
            module=importlib.import_module(name)
            for box in (None,(0,0,800,1200)):
                with self.subTest(name=name,box=box):
                    url=module.cut_url(Mock(),'https://cdn.example.com/a.jpg',image,box,set());params=query(url)
                    self.assertEqual((params['w'],params['h'],params['fit'],params['cbg']),(['1000'],['1000'],['contain'],['fff']))
                    self.assertLessEqual(len(url),200)

    def test_redface_200_allowed_201_excluded_without_dedup_poisoning(self):
        image=Image.new('RGB',(600,900),'black');image.info['source_format']='JPEG'
        prefix='https://cdn.example.com/'
        source=prefix+'a'*(200-len(crop_url(prefix,square=1000,source_format='JPEG')))
        for name in ('redface_official_crop','redface_official_ocr'):
            module=importlib.import_module(name);seen=set();ctx=Mock()
            with self.subTest(name=name):
                self.assertIsNone(module.cut_url(ctx,source+'a',image,None,seen));self.assertFalse(seen)
                accepted=module.cut_url(ctx,source,image,None,seen);self.assertEqual(len(accepted),200)
                ctx.log.assert_called();self.assertTrue(seen)

    def padded(self,original,box):
        contained=ImageOps.contain(original.crop(box),(1000,1000),Image.Resampling.LANCZOS)
        image=Image.new('RGB',(1000,1000),'white');image.paste(contained,((1000-contained.width)//2,(1000-contained.height)//2));return image

    def test_palm_validates_white_square_and_preserves_native_detail(self):
        original=Image.new('RGB',(1200,1600),'white');ImageDraw.Draw(original).rectangle((120,80,1100,1500),fill='brown')
        for box in ((0,0,600,1200),(0,100,1200,700)):
            actual=self.padded(original,box)
            with patch.object(palm,'load_asset',side_effect=[dict(image=original),dict(image=actual,data=b'jpg')]):
                url=palm.verified_crop(Mock(),'https://images.sejungglobal.com/sejung/a.jpg',box,{})
            params=query(url);self.assertEqual((params['w'],params['h'],params['fit'],params['cbg']),(['1000'],['1000'],['contain'],['fff']))
            self.assertEqual(actual.getpixel((0,0)),(255,255,255));self.assertLessEqual(len(url),200)
        box=(0,0,1200,1600)
        with patch.object(palm,'load_asset',side_effect=[dict(image=original),dict(image=original.copy(),data=b'jpg')]):
            url=palm.verified_crop(Mock(),'https://images.sejungglobal.com/sejung/a.jpg',box,{},square=False)
        self.assertNotIn('w',query(url));self.assertEqual(query(url)['ch'],['1600'])

    def test_palm_200_allowed_201_excluded_before_transform_request(self):
        original=Image.new('RGB',(1000,1000),'black');prefix='https://images.sejungglobal.com/sejung/'
        box=(0,0,1000,1000);source=prefix+'a'*(200-len(palm.crop_url(prefix,box,square=True)))
        with patch.object(palm,'load_asset',side_effect=[dict(image=original),dict(image=original,data=b'jpg')]):
            self.assertEqual(len(palm.verified_crop(Mock(),source,box,{})),200)
        with patch.object(palm,'load_asset',return_value=dict(image=original)) as asset:
            self.assertIsNone(palm.verified_crop(Mock(),source+'a',box,{}));self.assertEqual(asset.call_count,1)

    def test_palm_omits_long_photo_and_detail_without_breaking_request_indexes(self):
        source='https://images.sejungglobal.com/sejung/a.jpg';long=source+'?key='+'x'*200
        image=Image.new('RGB',(1000,1000),'black');ctx=Mock()
        assets=[(source,'photo'),(long,'photo')];texts=[dict(text='',lines=[])]*2
        def verified(ctx,url,box,cache,**kwargs):return None if url==long else palm.crop_url(url,box,**kwargs)
        def asset(ctx,url,cache):
            cache[url]=dict(image=image,data=url.encode());return cache[url]
        with patch.object(palm,'body_assets',return_value=assets),patch.object(palm,'load_asset',side_effect=asset),patch.object(palm,'recognize',return_value=texts),patch.object(palm,'verified_crop',side_effect=verified):
            photos,markup=palm.collect_assets(ctx,'','MODEL',[],True,True)
        self.assertEqual(len(photos),1);self.assertLessEqual(len(photos[0]),200)
        self.assertEqual([img['src'] for img in BeautifulSoup(markup,'html.parser').select('img')],[source])
        self.assertNotIn(long,markup);ctx.log.assert_called()

    def test_palm_all_overlength_photos_cannot_fall_back_to_gift_cover(self):
        source='https://images.sejungglobal.com/sejung/a.jpg';image=Image.new('RGB',(1000,1000),'black')
        def asset(ctx,url,cache):
            cache[url]=dict(image=image,data=b'jpg');return cache[url]
        with patch.object(palm,'body_assets',return_value=[(source,'photo')]),patch.object(palm,'load_asset',side_effect=asset),patch.object(palm,'recognize',return_value=[dict(text='',lines=[])]),patch.object(palm,'verified_crop',return_value=None):
            with self.assertRaisesRegex(ValueError,'상품컷 없음'):palm.collect_assets(Mock(),'','MODEL',[],True,False)

    def test_tandy_existing_square_and_limit_are_kept(self):
        prefix='https://shop-phinf.pstatic.net/';box=(0,0,600,900)
        source=prefix+'a'*(200-len(tandy.transform_url(prefix,box)))
        url=tandy.transform_url(source,box);self.assertEqual(len(url),200);self.assertIsNone(tandy.transform_url(source+'a',box))
        params=query(url);self.assertEqual((params['w'],params['h'],params['fit'],params['cbg']),(['1000'],['1000'],['contain'],['fff']))
        self.assertTrue(wing_image_url_allowed(url));self.assertFalse(wing_image_url_allowed(url+'a'))


if __name__=='__main__':unittest.main()
