"""사진 제외 저장 속도(2026-12-21): 상세 이미지 분석을 한 번에 동시 처리하고, 확인된 404는 다시 받지 않는다."""
import io
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
import detail_information as di  # noqa: E402

buf = io.BytesIO(); Image.new('RGB', (600, 900), 'white').save(buf, 'JPEG'); JPG = buf.getvalue()


def items(n=3):
    return [dict(code='P%d' % p, raw={'상품 링크': 'https://shop.example/p%d' % p, '상세페이지 HTML':
            ''.join('<img src="https://img.example/p%d/d%d.jpg">' % (p, i) for i in range(4)) + '<img src="https://img.example/gone.jpg">'})
            for p in range(n)]


class Prefetch(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.job = types.SimpleNamespace(dir=Path(folder.name), brand={}, id='a' * 32)
        self.calls, self.threads = [], set()

        def check(url, **kw):
            self.calls.append(url); self.threads.add(threading.get_ident())
            return dict(status='inaccessible' if 'gone' in url else 'accessible', data=JPG, reasons=[])
        for p in (patch.object(di, 'check_public_image', check), patch.object(di, 'ocr_lines', lambda im: []),
                  patch.object(di, 'source_text_sections', lambda job, item: {'size': [], 'notice': []})):
            p.start(); self.addCleanup(p.stop)

    def test_prefetch_matches_sequential_and_runs_each_image_once(self):
        rows = items()
        sequential = [di.sections(self.job, [it], (), (), lookups={}) for it in rows]
        self.calls.clear(); (self.job.dir / 'information-images.json').unlink()
        lookups = {}
        done = di.prefetch(self.job, [([it], set(), []) for it in rows] * 2, lookups)
        self.assertEqual(done, 13)  # 상품 3 × 4장 + 공통 404 1장, 색상 중복 요청은 한 번
        self.assertEqual(sorted(self.calls), sorted(set(self.calls)))
        self.calls.clear()
        self.assertEqual([di.sections(self.job, [it], (), (), lookups=lookups) for it in rows], sequential)
        self.assertEqual(self.calls, [])
        self.assertGreater(len(self.threads), 1)

    def test_confirmed_missing_image_is_not_downloaded_again(self):
        di.prefetch(self.job, [(items(1), set(), [])], {})
        self.calls.clear()
        di.prefetch(self.job, [(items(1), set(), [])], {})
        self.assertEqual(self.calls, [])

    def test_blocked_and_kept_photos_are_skipped(self):
        rows = items(1)
        keys = [url for _, url, _ in di.image_keys(self.job, rows, {'https://img.example/p0/d0.jpg'}, ['https://img.example/p0/d1.jpg'])]
        self.assertEqual(keys, ['https://img.example/p0/d2.jpg', 'https://img.example/p0/d3.jpg', 'https://img.example/gone.jpg'])


if __name__ == '__main__':
    unittest.main()
