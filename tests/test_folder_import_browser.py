"""Exercise the actual folder picker, text selection, loopback upload and ZIP."""
import os
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
import local_images
import tasks
import folder_import
import server


@unittest.skipUnless(os.environ.get('FOLDER_BROWSER_TEST')=='1','isolated Chrome test is opt-in')
class FolderBrowser(unittest.TestCase):
    def test_drag_import_and_export(self):
        from playwright.sync_api import sync_playwright
        with tempfile.TemporaryDirectory(dir=local_images.fs_path(tempfile.gettempdir())) as tmp:
            home=Path(tmp.removeprefix('\\\\?\\'))
            source=home/'상품사진'
            source.mkdir()
            for name,tint in [('AB12345_BK_01','red'),('AB12345_BK_02','blue'),('AB12345_WH_01','yellow'),('CD12_WH_01','green')]:
                Image.new('RGB',(200,260),tint).save(source/(name+'.jpg'))
            release=threading.Event()
            export=folder_import.export
            def hold_export(job):
                release.wait(45)
                export(job)
            with (patch.object(tasks,'HOME',home),patch.object(server,'HOME',home),
                  patch.object(folder_import,'export',hold_export),
                  patch.object(server,'JOBS',{}),server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler) as httpd):
                thread=threading.Thread(target=httpd.serve_forever,daemon=True)
                thread.start()
                try:
                    with sync_playwright() as pw:
                        browser=pw.chromium.launch(channel='chrome',headless=True)
                        try:
                            page=browser.new_page(viewport={'width':1370,'height':930})
                            errors=[]
                            page.on('pageerror',lambda exc:errors.append(str(exc)))
                            page.on('dialog',lambda dialog:dialog.accept('테스트 브랜드'))
                            page.set_default_timeout(15000)
                            page.goto('http://127.0.0.1:'+str(httpd.server_port)+'/#folder')
                            page.locator('#fi-choose').wait_for()
                            page.locator('#fi-files').set_input_files(str(source))
                            sample=page.locator('#fi-sample')
                            sample.wait_for()
                            self.assertEqual(sample.inner_text(),'AB12345_BK_01')
                            def drag(start,end):
                                box=sample.evaluate("""(el,[start,end])=>{
                                    const walker=document.createTreeWalker(el,NodeFilter.SHOW_TEXT);
                                    let i=0,node,x,y;
                                    while (node=walker.nextNode()) {
                                        if (i<=start && start<i+node.length) {
                                            const r=new Range();r.setStart(node,start-i);r.setEnd(node,end-i);
                                            const b=r.getBoundingClientRect();return [b.left+1,b.right-1,b.top+b.height/2]
                                        }
                                        i+=node.length;
                                    }
                                }""",[start,end])
                                x1,x2,y=box
                                page.mouse.move(x1,y);page.mouse.down()
                                page.mouse.move(x2,y,steps=15);page.mouse.up()
                            drag(0,7)
                            self.assertEqual(page.locator('#fi-rows tr:last-child td:nth-child(3) input').input_value(),'CD12')
                            drag(8,10)
                            self.assertEqual(page.locator('#fi-rows tr:last-child td:nth-child(4) input').input_value(),'WH')
                            page.locator('#fi-save').click()
                            page.locator('#fi-reset').click()
                            page.locator('#fi-presets').select_option(label='테스트 브랜드')
                            self.assertTrue(page.locator('#fi-start').is_enabled())
                            if os.environ.get('FOLDER_SCREENSHOT'):
                                page.screenshot(path=os.environ['FOLDER_SCREENSHOT'])
                            page.locator('#fi-start').click()
                            try:
                                page.locator('#fi-result button').first.click()
                                page.wait_for_function("()=>S.job?.state==='saving' && S.job?.folder_editable")
                                for selector in ['#monitorPhotos','#monitorMapping']:
                                    self.assertTrue(page.locator(selector).is_visible())
                                    self.assertTrue(page.locator(selector).is_enabled())
                                page.locator('#monitorMapping').click()
                                page.wait_for_function("()=>S.page==='mapping' && S.mapping?.groups.length===2")
                                page.locator('#navigation button[data-page="review"]').click()
                                page.wait_for_function("()=>S.page==='review' && S.item?.code==='AB12345'")
                                page.locator('#detailTab').click()
                                page.wait_for_function("()=>document.querySelector('.folder-detail-stack img')?.naturalWidth===1000")
                                self.assertNotIn('상세 HTML이 없습니다',page.locator('#reviewContent').inner_text())
                            finally:release.set()
                            page.wait_for_function("()=>S.job.state==='completed' && document.querySelector('.folder-detail-stack img')?.naturalWidth===780")
                            self.assertIn('AB12345_detail.jpg',page.locator('#reviewContent').inner_text())
                            self.assertEqual(page.locator('.folder-detail-stack img').count(),1)
                            page.locator('#navigation button[data-page="folder"]').click()
                            link=page.locator('#fi-result a')
                            link.wait_for()
                            with page.expect_download() as download:link.click()
                            with zipfile.ZipFile(download.value.path()) as bundle:
                                self.assertIn('images/대표이미지/AB12345_BK.jpg',bundle.namelist())
                                self.assertIn('images/대표이미지/AB12345_WH.jpg',bundle.namelist())
                                self.assertIn('images/상세이미지/AB12345_detail.jpg',bundle.namelist())
                                self.assertIn('images/상세이미지/CD12_detail.jpg',bundle.namelist())
                                self.assertIn('result.xlsx',bundle.namelist())
                                self.assertEqual(len(bundle.namelist()),21)
                            page.locator('#fi-result button').last.click()
                            page.wait_for_function("()=>S.page==='mapping' && S.mapping?.groups.length===2")
                            self.assertIn('결과 다시 저장',page.locator('#mappingFinish').inner_text())
                            revision=page.evaluate('S.mapping.revision')
                            page.locator('#mappingFinish').click()
                            page.wait_for_function("rev=>S.page==='review' && S.job.mapping_revision>rev && S.item?.code==='AB12345'",arg=revision)
                            page.locator('#detailTab').click()
                            page.wait_for_function("()=>document.querySelector('.folder-detail-stack img')?.naturalHeight===3042")
                            self.assertIn('AB12345_detail.jpg',page.locator('#reviewContent').inner_text())
                            self.assertFalse(errors,errors)
                        finally:browser.close()
                finally:
                    httpd.shutdown();thread.join(5)


if __name__=='__main__':unittest.main()
