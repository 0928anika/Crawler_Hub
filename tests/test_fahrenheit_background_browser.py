"""Opt-in regression using an isolated Chrome and fixture responses, without user tabs.

FAHRENHEIT_BROWSER_TEST=1 python -m unittest discover -s tests -p test_fahrenheit_background_browser.py -v
"""
import importlib.util
import inspect
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
spec=importlib.util.spec_from_file_location('fahrenheit_background_tests',ROOT/'brands/fahrenheit_naver_official.py')
c=importlib.util.module_from_spec(spec);spec.loader.exec_module(c)
FIXTURE=ROOT/'tests/fixtures/fahrenheit'


class Control:
    def __init__(self):self.logs=[]
    def checkpoint(self):pass
    def stage(self,message):pass
    def enabled(self,key):return key=='detail_page'
    def log(self,message,level='INFO'):self.logs.append((message,level))


@unittest.skipUnless(os.environ.get('FAHRENHEIT_BROWSER_TEST')=='1','isolated Chrome test is opt-in')
class BackgroundBrowserTests(unittest.TestCase):
    def test_background_search_detail_and_cleanup_without_switching_tabs(self):
        from playwright.sync_api import sync_playwright
        chrome=os.environ.get('FAHRENHEIT_TEST_CHROME') or shutil.which('google-chrome') or shutil.which('chromium')
        if not chrome:
            candidate=Path(os.environ.get('PROGRAMFILES',''))/'Google/Chrome/Application/chrome.exe'
            if candidate.is_file():chrome=str(candidate)
        if not chrome:self.skipTest('Chrome executable not found')
        product=json.loads((FIXTURE/'product.json').read_text('utf-8'))
        contents=json.loads((FIXTURE/'contents.json').read_text('utf-8'))
        channel={'brandUrl':c.STORE,'channelUid':product['channel']['channelUid']}
        api='/n/v2/channels/'+channel['channelUid']+'/products/'+str(product['id'])
        model=product['naverShoppingSearchInfo']['modelName']
        queries=[]
        def route(request_route):
            url=urlsplit(request_route.request.url)
            if url.hostname!='brand.naver.com':return request_route.abort()
            state={'channel':channel}
            if url.path==api:return request_route.fulfill(json=product)
            if url.path==api+'/contents/1/PC':return request_route.fulfill(json=contents)
            if url.path.endswith('/search'):
                query=parse_qs(url.query)['q'][0]
                queries.append(query)
                rows=[{'id':product['id'],'naverShoppingSearchInfo':{'modelName':model}}] if query==model else []
                state['keywordSearch']=dict(keyword=query,totalCount=len(rows),simpleProducts=rows)
                script=''
            elif '/products/' in url.path:
                # Both requests need a running animation frame, as on a lazy page.
                script="""requestAnimationFrame(async ()=>{
                    await fetch('API');
                    requestAnimationFrame(()=>fetch('API/contents/1/PC'));
                });""".replace('API',api)
            else:
                script='window.framesRun=0;function tick(){framesRun++;requestAnimationFrame(tick)}requestAnimationFrame(tick)'
            markup='<script>window.__PRELOADED_STATE__='+json.dumps(state)+';'+script+'</script>'
            request_route.fulfill(status=200,content_type='text/html;charset=utf-8',body=markup)

        with tempfile.TemporaryDirectory(prefix='fahrenheit-background-') as scratch:
            root=Path(scratch)
            env=dict(os.environ,CRAWLER_HUB_HOME=str(root/'hub'),LOCALAPPDATA=scratch,HOME=scratch)
            with patch.dict(os.environ,env):
                folder=str(c.existing_chrome_profile())
                self.assertTrue(Path(folder).is_relative_to(root))
                connection=c.broker_folder()/'connection.json'
            Path(folder).mkdir(parents=True)
            args=[chrome,'--headless=new','--remote-debugging-address=127.0.0.1','--remote-debugging-port=0',
                  '--user-data-dir='+folder,'--no-first-run','--no-default-browser-check','about:blank']
            process=subprocess.Popen(args,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            try:
                port_file=Path(folder)/'DevToolsActivePort';deadline=time.monotonic()+15
                while not port_file.exists() and time.monotonic()<deadline:
                    if process.poll() is not None:self.fail('Isolated Chrome exited before CDP startup')
                    time.sleep(.05)
                port,path=port_file.read_text('utf-8').splitlines()[:2]
                with sync_playwright() as runtime:
                    if 'no_defaults' not in inspect.signature(runtime.chromium.connect_over_cdp).parameters:
                        self.skipTest('no_defaults CDP support is required to reproduce the issue')
                    browser=runtime.chromium.connect_over_cdp('ws://127.0.0.1:'+port+path,no_defaults=True)
                    try:
                        context=browser.contexts[0];context.route('**/*',route)
                        store=context.pages[0];store.goto(c.SITE+'/'+c.STORE)
                        other=context.new_page();other.goto('about:blank');other.bring_to_front()
                        store.wait_for_timeout(100)
                        self.assertEqual(store.evaluate('document.visibilityState'),'hidden')
                        before=store.evaluate('framesRun');store.wait_for_timeout(300)
                        self.assertEqual(store.evaluate('framesRun'),before,'Original background tab must reproduce paused rAF')
                        context.new_cdp_session(store).send('Page.setWebLifecycleState',{'state':'frozen'})
                        window=context.new_cdp_session(other)
                        window_id=window.send('Browser.getWindowForTarget')['windowId']
                        previous=None
                        try:
                            for code in (model,model+'0'):
                                if previous:
                                    window.send('Browser.setWindowBounds',{'windowId':window_id,'bounds':{'windowState':'minimized'}})
                                # As in the hub, the next SKU starts in a fresh process.
                                worker=subprocess.Popen([sys.executable,'-B',__file__,'--test-worker',code,folder],
                                    env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,encoding='utf-8',
                                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                                try:
                                    deadline=time.monotonic()+45
                                    while worker.poll() is None and time.monotonic()<deadline:
                                        other.wait_for_timeout(50)
                                    stdout,stderr=worker.communicate(timeout=2)
                                finally:
                                    if worker.poll() is None:worker.kill();worker.wait()
                                self.assertEqual(worker.returncode,0,stderr)
                                result=json.loads(stdout)
                                self.assertEqual(result['id'],product['id'])
                                self.assertEqual(result['model'],model)
                                self.assertTrue(result['detail'])
                                self.assertEqual(result['connected'],previous is None)
                                current=json.loads(connection.read_bytes())
                                if previous:
                                    self.assertEqual(previous,current)
                                    state=window.send('Browser.getWindowBounds',{'windowId':window_id})['bounds']['windowState']
                                    self.assertEqual(state,'minimized')
                                    window.send('Browser.setWindowBounds',{'windowId':window_id,'bounds':{'windowState':'normal'}})
                                    other.wait_for_timeout(100)
                                previous=current
                                self.assertEqual(store.evaluate('document.visibilityState'),'hidden')
                                self.assertEqual(other.url,'about:blank')
                                self.assertTrue(other.evaluate('document.hasFocus()'))
                                self.assertEqual(other.evaluate('document.visibilityState'),'visible')
                                self.assertEqual(len(context.pages),2)
                            self.assertEqual(queries,[model,model+'0',model])
                        finally:
                            if connection.exists():
                                c.broker_request(json.loads(connection.read_bytes()),'stop')
                                deadline=time.monotonic()+5
                                while connection.exists() and time.monotonic()<deadline:other.wait_for_timeout(50)
                        self.assertTrue(browser.is_connected())
                        self.assertFalse(connection.exists())
                    finally:
                        browser.new_browser_cdp_session().send('Browser.close')
            finally:
                if process.poll() is None:
                    try:process.wait(timeout=5)
                    except subprocess.TimeoutExpired:process.terminate();process.wait(timeout=5)


if __name__=='__main__':
    if sys.argv[1:2]==['--test-worker']:
        if str(c.existing_chrome_profile())!=sys.argv[3]:raise RuntimeError('Expected isolated Chrome profile')
        ctx=Control()
        item,=c.broker_collect(ctx,sys.argv[2])
        print(json.dumps(dict(id=item['product']['id'],model=item['model_code'],
                              detail='/FPFAH4203/' in item['contents']['renderContent'],
                              connected=any('기존 Chrome에 연결했습니다' in msg for msg,_ in ctx.logs))))
    else:unittest.main()
