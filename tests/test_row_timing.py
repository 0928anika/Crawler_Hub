"""2026-12-21 '갑자기 느려짐' 진단: 품번별로 시작/사이트 응답 대기/그 외 처리 시간을 로그에 남긴다."""
import json,subprocess,sys,threading,time,unittest,tempfile
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'app')]
import tasks
class Slow(BaseHTTPRequestHandler):
    def do_GET(self):
        threading.Event().wait(0.3);self.send_response(200);self.end_headers();self.wfile.write(b'ok')
    def log_message(self,*a):pass
CRAWLER='''PORTAL_API_VERSION=1
import urllib.request,time
def crawl(ctx):
    for _ in range(2):urllib.request.urlopen(URL,timeout=5).read()
    time.sleep(0.2)
    ctx.fail_item('테스트 종료')
'''
class RowTimingTests(unittest.TestCase):
    def test_worker_reports_requests_and_wait(self):
        server=ThreadingHTTPServer(('127.0.0.1',0),Slow);threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as d:
                d=Path(d);(d/'c.py').write_text(CRAWLER.replace('URL',repr('http://127.0.0.1:%d/'%server.server_port)),encoding='utf-8');(d/'control.txt').write_text('run')
                opts=json.dumps(dict(interface='portal_v1',index=0,selected=['product_name'],headers=['상품명'],input_headers=['품번'],input_row=['A1']))
                spawned=time.time()
                out=subprocess.run([sys.executable,'-B',str(ROOT/'app/worker.py'),str(d/'c.py'),'in.xlsx',str(d/'out.xlsx'),str(d/'control.txt'),opts],capture_output=True,text=True,cwd=d,timeout=60).stdout
        finally:server.shutdown()
        events=[json.loads(l[len('@@PORTAL@@'):]) for l in out.splitlines() if l.startswith('@@PORTAL@@')]
        timing=[e for e in events if e['kind']=='timing']
        self.assertEqual(len(timing),1);self.assertEqual(timing[0]['requests'],2);self.assertGreaterEqual(timing[0]['wait'],0.55)
        t=tasks.timing_breakdown(spawned,timing[0],None)
        self.assertEqual(t['requests'],2);self.assertGreaterEqual(t['work'],0.15);self.assertLess(t['startup'],5)
        self.assertIn('요청 2회',tasks.timing_text(t))
    def test_missing_timing_is_silent(self):
        self.assertIsNone(tasks.timing_breakdown(None,None,3.0));self.assertIsNone(tasks.timing_breakdown(time.time(),{'wait':1},3.0))
if __name__=='__main__':unittest.main()
