"""Transient connection errors must not discard already verified product photos."""
import hashlib
import io
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import tandy_naver_official as c


class Context:
    def __init__(self):self.logs=[]
    def checkpoint(self):pass
    def stage(self,*args):pass
    def log(self,message,level='INFO'):self.logs.append((message,level))


class ImageAccessTests(unittest.TestCase):
    source='https://tandy3500.speedgabia.com/product/tandy/9925022/img_01.jpg'

    def asset(self,url='fixture'):
        image=Image.new('RGB',(1000,1000),tuple(hashlib.sha256(url.encode()).digest()[:3]));stream=io.BytesIO();image.save(stream,format='JPEG')
        return dict(status='accessible',data=stream.getvalue(),image=image,format='JPEG')

    def test_connection_reset_retries_with_backoff_then_caches_success(self):
        unknown=dict(status='unknown',reasons=['WinError 10054 connection reset'])
        cache={};ctx=Context();url=c.transform_url(self.source,(173,2866,1025,3673))
        with patch.object(c,'check_public_image',side_effect=[unknown,unknown,self.asset()]) as check,patch.object(c,'image_retry_wait') as wait:
            first=c.load_asset(ctx,url,cache);self.assertIs(c.load_asset(ctx,url,cache),first)
        self.assertEqual(check.call_count,3);self.assertEqual([call.args[1] for call in wait.call_args_list],[.5,1.5])
        self.assertTrue(all(call.kwargs['timeout']==8 and call.kwargs['retries']==0 for call in check.call_args_list))
        self.assertEqual(len(ctx.logs),2)

    def test_exhausted_reset_is_bounded_and_not_cached_as_valid(self):
        cache={};ctx=Context()
        with patch.object(c,'check_public_image',return_value=dict(status='unknown',reasons=['reset'])) as check,patch.object(c,'image_retry_wait'):
            with self.assertRaisesRegex(c.ImageAccessError,'3회 시도'):c.load_asset(ctx,self.source,cache)
        self.assertEqual(check.call_count,3);self.assertEqual(cache,{})
        self.assertTrue(all(call.kwargs['timeout']==15 for call in check.call_args_list))

    def test_permanent_rejection_does_not_waste_time_retrying(self):
        with patch.object(c,'check_public_image',return_value=dict(status='inaccessible',reasons=['HTTP 404'])) as check,patch.object(c,'image_retry_wait') as wait:
            with self.assertRaisesRegex(c.ImageAccessError,'HTTP 404'):c.load_asset(Context(),self.source,{})
        self.assertEqual(check.call_count,1);wait.assert_not_called()

    def test_cancel_during_retry_is_not_converted_to_a_skipped_photo(self):
        ctx=Context()
        with patch.object(c,'check_public_image',return_value=dict(status='unknown',reasons=['reset'])),patch.object(ctx,'checkpoint',side_effect=RuntimeError('cancelled')):
            with self.assertRaisesRegex(RuntimeError,'cancelled'):c.load_asset(ctx,self.source,{})

    def test_four_requests_run_together_and_keep_order_even_with_one_error(self):
        gate=threading.Barrier(4,timeout=3);caller=threading.get_ident();ctx=Context()
        def operation(control,number):
            self.assertNotEqual(threading.get_ident(),caller);gate.wait();control.log('image '+str(number))
            if number==1:raise c.ImageAccessError('reset')
            return number
        with patch.object(ctx,'log',wraps=ctx.log) as log:
            result=list(c.image_batch(ctx,range(4),operation))
        self.assertEqual([result[0],result[2],result[3]],[0,2,3]);self.assertIsInstance(result[1],c.ImageAccessError)
        self.assertEqual([call.args[0] for call in log.call_args_list],['image 0','image 1','image 2','image 3'])

    def test_failed_crop_does_not_discard_other_product_photos(self):
        boxes=[(0,0,800,400),(0,500,800,900),(0,1000,800,1400)];ctx=Context()
        def square(control,source,box,cache):
            if box==boxes[1]:raise c.ImageAccessError('reset after retry')
            return c.transform_url(source,box)
        with patch.object(c,'load_asset',side_effect=lambda control,url,cache:self.asset(url)),patch.object(c,'ocr_many',side_effect=[['DETAIL VIEW'],['','','']]),patch.object(c,'photo_boxes',return_value=boxes),patch.object(c,'square_photo',side_effect=square):
            rows=c.collect_photos(ctx,{},'<img src="'+self.source+'">',{})
        self.assertEqual([row['url'] for row in rows],[c.transform_url(self.source,boxes[0]),c.transform_url(self.source,boxes[2])])
        self.assertTrue(any('접근 실패로 제외 1건' in message for message,_ in ctx.logs))

    def test_one_source_unavailable_does_not_discard_another_detail_source(self):
        other=self.source.replace('img_01','img_02');ctx=Context()
        def asset(control,url,cache):
            if url==self.source:raise c.ImageAccessError('source reset')
            return self.asset(url)
        with patch.object(c,'load_asset',side_effect=asset),patch.object(c,'ocr_many',side_effect=[['DETAIL VIEW'],['']]),patch.object(c,'photo_boxes',return_value=[(0,0,800,400)]),patch.object(c,'square_photo',return_value=c.transform_url(other,(0,0,800,400))):
            rows=c.collect_photos(ctx,{},'<img src="'+self.source+'"><img src="'+other+'">',{})
        self.assertEqual(len(rows),1);self.assertEqual(rows[0]['origin'],other)

    def test_all_images_unavailable_has_explicit_access_failure_reason(self):
        ctx=Context();product=dict(productImages=[dict(imageType='REPRESENTATIVE',url=self.source)])
        with patch.object(c,'square_photo',side_effect=c.ImageAccessError('reset')):
            with self.assertRaisesRegex(ValueError,'접근 실패 1건'):c.collect_photos(ctx,product,'',{})

    def test_invalid_transform_is_still_a_failure_without_uncropped_fallback(self):
        product=dict(productImages=[dict(imageType='REPRESENTATIVE',url=self.source)])
        with patch.object(c,'square_photo',side_effect=ValueError('변환 내용 불일치')):
            with self.assertRaisesRegex(ValueError,'변환 내용 불일치'):c.collect_photos(Context(),product,'',{})


if __name__=='__main__':unittest.main()
