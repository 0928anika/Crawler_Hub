"""Offline photo-review smoke test using the deployed UI and intercepted requests."""
import os
import unittest
from pathlib import Path
from urllib.parse import urlsplit

STATIC = Path(__file__).resolve().parents[1] / 'app' / 'static'


class GalleryBrowserTest(unittest.TestCase):
    def test_saved_urls_without_a_thumbnail_barrier(self):
        from playwright.sync_api import sync_playwright

        job_id = 'a' * 32
        review = f'/api/jobs/{job_id}/photo-review'
        photos = [dict(id=str(i), code=f'CODE{i}', name='Item', colors='Red',
                       url=f'https://images.example.test/photos/{i}.jpg?keep=1',
                       thumbnail_url=f'/api/jobs/{job_id}/photo-thumbnail?image={i}')
                  for i in range(500)]
        visited, delayed, errors = [], [], []
        image = '<svg xmlns="http://www.w3.org/2000/svg" width="140" height="140"><circle r="80"/></svg>'

        def serve(route):
            url = route.request.url
            path = urlsplit(url).path
            visited.append(url)
            if path == review:
                return route.fulfill(json=dict(photos=photos, products=len(photos), revision=0))
            if path == '/api/brands':
                return route.fulfill(json=dict(brands=[], fields={}, required=[], optional=[]))
            if url.endswith(photos[1]['thumbnail_url']):
                return route.fulfill(status=403, json={'error': '수집 방식: HTTP 403 · 브라우저 방식: connection reset'})
            if url.endswith(photos[3]['thumbnail_url']):
                return route.fulfill(content_type='image/svg+xml', body=image)
            if path.startswith('/api/'):
                return route.fulfill(json={})
            if path.startswith('/photos/'):
                if url == photos[0]['url']:
                    delayed.append(route)
                    return
                if url == photos[3]['url']:
                    return route.fulfill(status=403)
                if url == photos[1]['url'] and visited.count(url) == 1:
                    return route.fulfill(status=404)
                return route.fulfill(content_type='image/svg+xml', body=image)
            file = STATIC / (Path(path).name or 'index.html')
            if file.is_file():
                return route.fulfill(path=file)
            route.abort()

        with sync_playwright() as pw:
            chrome = Path(os.environ.get('PROGRAMFILES', '')) / 'Google/Chrome/Application/chrome.exe'
            executable = chrome if chrome.is_file() else Path(pw.chromium.executable_path)
            if not executable.is_file():
                self.skipTest('Local Chromium or Chrome required')
            browser = pw.chromium.launch(executable_path=str(executable), headless=True)
            try:
                page = browser.new_page()
                page.set_default_timeout(5000)
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.route('**/*', serve)
                page.goto('http://127.0.0.1:8765/')
                page.evaluate("""id => {
                    S.jobId=id; S.job={id,brand_id:'test',selected:['main_image']};
                    return navigate('photos');
                }""", job_id)
                page.wait_for_selector('.photo-thumbnail-error')
                page.wait_for_function("()=>document.querySelector('[data-photo-id=\"3\"] img').naturalWidth>0")
                failed = page.locator('[data-photo-id="1"] .photo-thumbnail-error')
                self.assertIn('HTTP 403', failed.get_attribute('title'))
                self.assertIn('connection reset', page.locator('#photoPreviewLabel').inner_text())
                self.assertTrue(page.locator('[data-photo-id="3"] img').get_attribute('src').startswith('blob:'))
                self.assertEqual(visited.count(photos[3]['url']), 1)
                page.wait_for_function("()=>document.querySelector('[data-photo-id=\"2\"] img').naturalWidth>0")
                self.assertEqual(page.locator('#photoKeepCount').inner_text(), '500')
                self.assertEqual(len(delayed), 1)
                self.assertNotIn(photos[-1]['url'], visited)
                self.assertTrue(page.locator('#photoReviewSave').is_enabled())
                page.locator('[data-photo-id="2"]').click()
                page.locator('#photoTrashMove').click()
                self.assertEqual(page.locator('#photoTrashCount').inner_text(), '1')
                page.locator('#photoPreviewRetry').click()
                page.wait_for_function("()=>document.querySelector('[data-photo-id=\"1\"] img').naturalWidth>0")
                self.assertEqual(visited.count(photos[1]['url']), 2)
                for route in delayed:
                    route.fulfill(content_type='image/svg+xml', body=image)
                page.locator('#photoReviewSearch').fill('CODE499')
                page.wait_for_function("()=>document.querySelector('[data-photo-id=\"499\"] img')?.naturalWidth>0")
                self.assertIn(photos[-1]['url'], visited)
                fallback = [urlsplit(url).query for url in visited if '/photo-thumbnail?' in url]
                self.assertCountEqual(fallback, ['image=1', 'image=3'])
                self.assertTrue(page.locator('#photoPreviewLoading').is_hidden())
                page.locator('#photoReviewSearch').fill('CODE3')
                page.wait_for_function("()=>document.querySelector('[data-photo-id=\"3\"] img')?.naturalWidth>0")
                self.assertEqual(visited.count(photos[3]['url']), 1)
                self.assertEqual(sum(url.endswith(photos[3]['thumbnail_url']) for url in visited), 1)
                self.assertEqual(errors, [])
            finally:
                browser.close()
