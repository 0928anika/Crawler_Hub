"""미리보기 원본 받기(2026-12-18): 수집 때 성공한 방식(check_public_image)을 먼저, 실패하면 브라우저형 요청, 둘 다 실패하면 사유 표시."""
import io,sys,unittest
from pathlib import Path
from unittest.mock import patch,MagicMock
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'app')]
from PIL import Image
import photo_thumbnails as thumbs
import crawler_rules

def jpeg():
    out=io.BytesIO();Image.new('RGB',(600,800),'blue').save(out,'JPEG');return out.getvalue()

class Download(unittest.TestCase):
    def test_uses_same_method_as_collection_first(self):
        ok=dict(status='accessible',data=jpeg(),reasons=[])
        with patch.object(crawler_rules,'check_public_image',return_value=ok) as check,patch.object(thumbs,'build_opener') as browser:
            self.assertEqual(thumbs.download('https://bangbangmall.com/web/product/big/a.jpg'),ok['data'])
        check.assert_called_once();browser.assert_not_called()
        self.assertEqual(check.call_args.kwargs['max_bytes'],thumbs.MAX_BYTES)

    def test_falls_back_to_browser_request(self):
        rejected=dict(status='inaccessible',data=None,reasons=['공개 GET 거부: HTTP 403'])
        response=MagicMock();response.headers.get.return_value='image/jpeg';response.read.return_value=jpeg()
        response.__enter__.return_value=response
        opener=MagicMock();opener.open.return_value=response
        with patch.object(crawler_rules,'check_public_image',return_value=rejected),patch.object(thumbs,'build_opener',return_value=opener):
            self.assertEqual(thumbs.download('https://x.example/a.jpg'),response.read.return_value)
        self.assertIn('Mozilla/5.0',opener.open.call_args.args[0].get_header('User-agent'))

    def test_both_failures_are_reported(self):
        rejected=dict(status='inaccessible',data=None,reasons=['공개 GET 거부: HTTP 403'])
        opener=MagicMock();opener.open.side_effect=OSError('connection reset')
        with patch.object(crawler_rules,'check_public_image',return_value=rejected),patch.object(thumbs,'build_opener',return_value=opener):
            with self.assertRaises(ValueError) as error:thumbs.download('https://x.example/a.jpg')
        message=str(error.exception)
        self.assertIn('수집 방식: 공개 GET 거부: HTTP 403',message);self.assertIn('브라우저 방식: connection reset',message)

    def test_tls_failure_does_not_retry_with_browser(self):
        tls=dict(status='inaccessible',data=None,error_type='tls',reasons=['HTTPS 인증서 검증 실패: x'])
        with patch.object(crawler_rules,'check_public_image',return_value=tls),patch.object(thumbs,'build_opener') as browser:
            with self.assertRaisesRegex(ValueError,'인증서'):thumbs.download('https://x.example/a.jpg')
        browser.assert_not_called()

    def test_rejects_non_public_url(self):
        with self.assertRaises(ValueError):thumbs.download('file:///etc/passwd')

if __name__=='__main__':unittest.main()
