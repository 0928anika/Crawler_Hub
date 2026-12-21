import copy
import hashlib
import json
import os
import re
import subprocess
import shutil
import sys
import threading
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path
from openpyxl import Workbook, load_workbook
from registry import ROOT,brand_root,brand_label,get_brand
from brand_catalog import script_path
from schema import preview, selection, export_indexes, output_headers, field_for, review_result
from storage import HOME, VERSION, atomic_json
from detail_store import excel_detail
import color_mapping
import local_images

ACTIVE=('running','pausing','paused','stopping','saving')
# Target codes that may still be changed while a job runs, is paused or has ended.
EDITABLE=('WAITING','FAILED','CANCELLED','SKIPPED')
MAX_ROWS=3000
def safe_cell(value):
    return "'"+value if isinstance(value,str) and value.startswith(('=','+','-','@')) else value


def timing_breakdown(spawned,timing,duration):
    """Split one row's time: worker start, waiting for site responses, the rest."""
    if not isinstance(timing,dict) or not isinstance(spawned,(int,float)):return None
    crawl_at=timing.get('crawl_at') or timing.get('ended_at')
    if not isinstance(crawl_at,(int,float)):return None
    startup=max(0.0,crawl_at-spawned);wait=max(0.0,float(timing.get('wait') or 0))
    ended=timing.get('ended_at') if isinstance(timing.get('ended_at'),(int,float)) else crawl_at
    work=max(0.0,ended-crawl_at-wait)
    return dict(startup=round(startup,1),requests=int(timing.get('requests') or 0),wait=round(wait,1),work=round(work,1))


def timing_text(t):
    return '시작 %s초 · 사이트 응답 대기 합계 %s초(요청 %d회) · 그 외 처리 %s초'%(t['startup'],t['wait'],t['requests'],t['work'])

class Job:
    def __init__(self,brand,headers,rows,demo,selected=None,name=None,photo_review=True):
        self.id=uuid.uuid4().hex
        # 사진 제외하기(쓰레기통) 단계 사용 여부. 새 크롤링 화면에서 고름. 끄면 사진 검수 없이 기존 매핑·결과 흐름.
        self.photo_review=bool(photo_review)
        self.brand,self.headers,self.rows,self.demo=brand,headers,rows,demo
        self.selected=selection(selected)
        self.name=str(name or (brand_label(brand)+' 수집'))[:150]
        self.dir=HOME/'jobs'/self.id
        self.dir.mkdir(parents=True)
        self.control=self.dir/'control.txt';self.control.write_text('run',encoding='utf-8')
        self.state='running';self.done=self.failed=0;self.current='';self.stage='작업 준비'
        self.sheets={};self.items=[];self.row_events=[];self.revision=0;self.logs=[];self.process=None;self.item_error=False
        self.stop=threading.Event();self.data_lock=threading.RLock();self.save_lock=threading.RLock()
        self.started=time.time();self.ended=None;self.created_at=datetime.now().astimezone().isoformat()
        self.saved_at=None;self.save_error='';self.last_export=0;self.last_saved_rows=0
        self.current_task=None;self.item_failures=[];self.task_warnings=[]
        self.queue=[dict(id=str(i),code=str(r[0] or ''),source_row=i+2,status='WAITING',duration=0,error='',result_ids=[]) for i,r in enumerate(rows)]
        path=brand_root()/brand['script']
        self.crawler_hash=hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ''
        self.engine_root=None;self.engine_script=None;self.engine_manifest={}
        self.write_input()
        if not demo:self.freeze_engine()
        self.log('샘플 실행 · 실제 사이트에 접속하지 않습니다.' if demo else ('Level 1 · 선택 항목을 실제 수집에 적용합니다.' if brand.get('interface')=='portal_v1' else '기존 샘플 CLI · 새 Level 1 코드로 교체할 수 있습니다.'))
        self.checkpoint()
    def log(self,text,level='INFO'):
        with self.data_lock:
            entry=dict(time=datetime.now().astimezone().isoformat(timespec='seconds'),text=str(text)[:4000],level=level,task_id=self.current_task)
            self.logs.append(entry)
            with (self.dir/'logs.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps(entry,ensure_ascii=False)+'\n')
    def summary(self):
        with self.data_lock:
            elapsed=(self.ended or time.time())-self.started
            success=sum(x['status']=='SUCCESS' for x in self.queue)
            waiting=sum(x['status']=='WAITING' for x in self.queue)
            skipped=sum(x['status']=='SKIPPED' for x in self.queue)
            mapping=color_mapping.snapshot(self) if color_mapping.uses_mapping_results(self) else None
            mapped_count=len(color_mapping.visible_items(self)) if mapping and mapping['finalized'] else len(self.items)
            return dict(id=self.id,name=self.name,brand=brand_label(self.brand),brand_name=self.brand['name'],crawl_source=self.brand.get('crawl_source',''),brand_id=self.brand['id'],state=self.state,
                total=len(self.rows)-skipped,skipped=skipped,done=self.done,failed=self.failed,success=success,waiting=waiting,editable_targets=bool(self.headers) and self.state not in ('stopping','saving'),
                current=self.current,stage=self.stage,directory=str(self.dir),demo=self.demo,selected=self.selected,
                created_at=self.created_at,elapsed=round(elapsed,1),average=round(elapsed/self.done,1) if self.done else None,
                eta=round(elapsed/self.done*waiting) if self.done>=3 and self.state in ACTIVE else None,
                pending=sum(q['status'] in ('WAITING','RUNNING','CANCELLED') for q in self.queue),can_retry=any(q['status']=='FAILED' for q in self.queue),can_continue=any(q['status'] in ('WAITING','RUNNING','CANCELLED') for q in self.queue) and bool(self.headers),count=mapped_count,raw_count=len(self.items),saved_at=self.saved_at,save_error=self.save_error,version=VERSION,
                photo_review=getattr(self,'photo_review',True),photo_exclusion=color_mapping.photo_exclusion.enabled(self),mapping_revision=mapping['revision'] if mapping else 0,
                color_mapping_required=color_mapping.needs_color_mapping(self,mapping),mapping_mode='manual' if color_mapping.is_manual(self) else 'automatic',image_mode=self.brand.get('image_mode','url'),mapping_finalized=bool(mapping and mapping['finalized']),
                detail_image_ready=bool(mapping and mapping['finalized'] and any(f.startswith('상세이미지/') for f in color_mapping.read_state(self).get('file_export',{}).get('files',[]))),
                crawler_hash=self.crawler_hash,revision=self.revision,queue_revision=self.revision+sum(x['status']!='WAITING' for x in self.queue)+self.done)
    def snapshot(self):
        return dict(self.summary(),items=copy.deepcopy(self.items),logs=copy.deepcopy(self.logs[-150:]))
    def snapshot_queue(self):
        with self.data_lock:return copy.deepcopy(self.queue)
    def write_input(self):
        book=Workbook();book.active.title='입력';book.active.append(self.headers)
        for row in self.rows:book.active.append([safe_cell(v) for v in row])
        temp=self.dir/('input-'+uuid.uuid4().hex+'.xlsx')
        book.save(temp)
        try:os.replace(temp,self.dir/'input.xlsx')
        except OSError:
            temp.unlink(missing_ok=True)
            if not (self.dir/'input.xlsx').exists():raise
    def freeze_engine(self,*,brand=None,refresh=False):
        brand=copy.deepcopy(self.brand if brand is None else brand)
        source=script_path(brand_root(),brand)
        if not source.is_file():raise ValueError('기존 작업의 크롤러 파일이 없습니다.')
        digest=hashlib.sha256(source.read_bytes()).hexdigest()
        expected=brand.get('code_hash') or (self.crawler_hash if not refresh else None)
        if expected and digest!=expected:raise ValueError('업데이트된 크롤러 파일과 등록 해시가 일치하지 않습니다. 업데이트 완료 후 다시 시도하세요.')
        # Build a complete snapshot before switching references. Older engines
        # and every successful result remain untouched, including on failure.
        with tempfile.TemporaryDirectory(prefix='.engine-',dir=self.dir) as temporary:
            staged=Path(temporary);folder=staged/'brands';folder.mkdir()
            for path in source.parent.rglob('*.py'):
                destination=folder/path.relative_to(source.parent);destination.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,destination)
            # New shared helpers are included automatically for every crawler.
            for path in ROOT.rglob('*.py'):
                destination=staged/path.relative_to(ROOT);destination.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,destination)
            script='brands/'+source.name
            manifest={p.relative_to(staged).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in staged.rglob('*.py')}
            if manifest.get(script)!=digest or hashlib.sha256(source.read_bytes()).hexdigest()!=digest:
                raise ValueError('실행 사본 준비 중 크롤러가 변경되었습니다. 업데이트 완료 후 다시 시도하세요.')
            unchanged=False
            if refresh and self.engine_root and manifest==self.engine_manifest:
                try:self.verify_engine();unchanged=True
                except (ValueError,OSError):pass
            if unchanged:target=self.engine_root
            else:
                target=self.dir/'engine-versions'/uuid.uuid4().hex if refresh else self.dir/'engine'
                if self.dir.resolve() not in target.resolve().parents:raise ValueError('작업 실행 사본 경로가 작업 폴더 밖입니다.')
                target.parent.mkdir(parents=True,exist_ok=True)
                atomic_json(staged/'execution.json',dict(brand_metadata=brand,crawler_hash=digest,engine_manifest=manifest,created_at=datetime.now().astimezone().isoformat()))
                # Only the just-created staging folder is moved. The final
                # path is a new directory within this exact job directory.
                staged.rename(target)
        self.brand=brand;self.crawler_hash=digest
        self.engine_root=target;self.engine_script=script;self.engine_manifest=manifest
    def verify_engine(self):
        if self.demo:return
        if not self.engine_root:self.freeze_engine()
        root=self.engine_root.resolve();versions=(self.dir/'engine-versions').resolve()
        if self.dir.resolve() not in root.parents or (root!=(self.dir/'engine').resolve() and not (root.parent==versions and re.fullmatch('[a-f0-9]{32}',root.name))):
            raise ValueError('작업 실행 사본 경로가 올바르지 않습니다.')
        for name,digest in self.engine_manifest.items():
            p=(self.engine_root/name).resolve()
            if self.engine_root.resolve() not in p.parents or not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=digest:
                raise ValueError('작업의 크롤러 실행 사본이 변경되거나 손상되었습니다: '+name)
    def recount(self):
        self.done=sum(q['status'] in ('SUCCESS','FAILED') for q in self.queue)
        self.failed=sum(q['status']=='FAILED' for q in self.queue)
    def rebuild(self):
        self.sheets={};self.items=[]
        for q in self.queue:q['result_ids']=[]
        heads={}
        for event in self.row_events:self.apply_row(event,heads,True)
    def reset_task(self,tid):
        with self.data_lock:
            self.append_event(dict(kind='task_reset',task_id=tid))
            if any(e.get('task_id')==tid for e in self.row_events):
                self.row_events=[e for e in self.row_events if e.get('task_id')!=tid]
                self.rebuild()
            self.revision+=1
    def prepare_rerun(self,mode,*,brand=None):
        with self.save_lock,self.data_lock:return self._prepare_rerun(mode,brand=brand)
    def _prepare_rerun(self,mode,*,brand=None):
        if self.state in ACTIVE:raise ValueError('진행 중인 작업은 재실행할 수 없습니다.')
        if mode not in ('retry-failed','continue'):raise ValueError('지원하지 않는 재실행 방식입니다.')
        statuses={'FAILED'} if mode=='retry-failed' else {'WAITING','RUNNING','CANCELLED'}
        targets=[q for q in self.queue if q['status'] in statuses]
        if not targets:raise ValueError('재실행할 품번이 없습니다.')
        if not self.headers or not all(str(self.rows[int(q['id'])][0] or '').strip() for q in targets):
            raise ValueError('이전 버전 작업에 입력 데이터가 없어 이어 실행할 수 없습니다. 입력 엑셀로 새 작업을 만드세요.')
        keys=('brand','crawler_hash','engine_root','engine_script','engine_manifest','queue','state','started','ended','save_error','current_task','done','failed','revision')
        previous={key:copy.deepcopy(getattr(self,key)) for key in keys};stopped=self.stop.is_set();control=self.control.read_text('utf-8') if self.control.is_file() else 'run'
        try:
            if not self.demo:
                current=copy.deepcopy(brand) if brand is not None else get_brand(self.brand['id'])
                if current.get('id')!=self.brand['id']:raise ValueError('기존 작업과 재실행 크롤러 ID가 다릅니다.')
                if current.get('available') is False:raise ValueError('최신 크롤러 등록 또는 코드 파일이 올바르지 않습니다. 업데이트 완료 후 다시 시도하세요.')
                self.freeze_engine(brand=current,refresh=True);self.verify_engine()
            self.write_input()
            for q in targets:q.update(status='WAITING',error='')
            self.stop.clear();self.control.write_text('run',encoding='utf-8')
            self.current_task=None
            self.state='running';self.started=time.time();self.ended=None;self.save_error=''
            self.recount();self.revision+=1;self.checkpoint()
        except Exception:
            for key,value in previous.items():setattr(self,key,value)
            self.stop.set() if stopped else self.stop.clear()
            try:self.control.write_text(control,encoding='utf-8')
            except OSError:pass
            raise
        if not self.demo:
            self.log('최신 크롤러 코드로 재실행 준비 완료 · '+self.brand['id']+' · '+self.crawler_hash[:12]+' · 기존 성공 결과 유지')
        self.log(('실패 품번 재실행' if mode=='retry-failed' else '남은 품번 이어하기')+f' · {len(targets)}개 · 완료 품번은 제외')
    def target_rows(self):
        with self.data_lock:
            return [dict(id=q['id'],code=q['code'],source_row=q.get('source_row'),status=q['status'],error=q.get('error',''),
                results=len(q.get('result_ids',[])),added=bool(q.get('added')),editable=q['status'] in EDITABLE) for q in self.queue]
    def edit_targets(self,data):
        """Change the codes still to be crawled: edit, exclude, restore and add rows.
        The running row and finished rows are never touched; their results stay as they are."""
        if not self.headers:raise ValueError('이전 버전 작업이라 대상 품번을 수정할 수 없습니다. 새 작업을 만드세요.')
        if self.state in ('stopping','saving'):raise ValueError('중지·저장 중에는 수정할 수 없습니다. 잠시 후 다시 시도하세요.')
        guide=self.brand.get('guide') or {}
        pattern=guide.get('pattern')
        width=len(self.headers)
        with self.data_lock:
            by_id={q['id']:q for q in self.queue}
            def target(tid,allowed=EDITABLE):
                q=by_id.get(str(tid))
                if q is None:raise ValueError('입력 행을 찾을 수 없습니다. 목록을 새로고침하세요.')
                if q['status'] not in allowed:
                    reason='지금 수집 중인' if q['status']=='RUNNING' else '이미 완료된' if q['status']=='SUCCESS' else '현재 상태의'
                    raise ValueError(f"{q['code']}: {reason} 품번은 수정할 수 없습니다.")
                return q
            edits=[]
            for change in data.get('edit') or []:
                q=target(change.get('id'));code=re.sub(r'\s+','',str(change.get('code') or ''))
                if not code:raise ValueError(f"{q['code']}: 수정할 품번이 비어 있습니다.")
                if code!=q['code']:edits.append((q,code))
            skips=[target(t) for t in data.get('skip') or []]
            restores=[target(t,('SKIPPED',)) for t in data.get('restore') or []]
            live={q['code'].upper() for q in self.queue if q['status']!='SKIPPED'}
            for q,code in edits:
                if code.upper() in live and code.upper()!=q['code'].upper():raise ValueError(f'{code}: 이미 대상 목록에 있는 품번입니다.')
            added,duplicates=[],[]
            for line in str(data.get('add') or '').splitlines():
                if not line.strip():continue
                values=[v.strip() for v in line.split('\t')] if width>1 and '\t' in line else [line.strip()]
                values=[v or None for v in (values+[None]*width)[:width]]
                code=re.sub(r'\s+','',str(values[0] or ''))
                if not code:continue
                if code.upper() in live:duplicates.append(code);continue
                for col in guide.get('required_columns',[]):
                    match=next((h for h in guide.get('aliases',{}).get(col,[col]) if h in self.headers),None)
                    if match and values[self.headers.index(match)] in ('',None):
                        raise ValueError(f'{code}: {col} 값이 비어 있습니다. 입력 엑셀의 열 순서({", ".join(self.headers)})대로 탭으로 구분해 붙여 넣으세요.')
                values[0]=code;live.add(code.upper());added.append(values)
            if len(self.rows)+len(added)>MAX_ROWS:raise ValueError(f'한 작업의 품번은 최대 {MAX_ROWS:,}개입니다.')
            if not (edits or skips or restores or added):
                raise ValueError('바뀐 내용이 없습니다.'+(f' 이미 목록에 있는 품번 {len(duplicates)}개는 건너뛰었습니다.' if duplicates else ''))
            warnings=[]
            def check(code):
                if pattern and not re.fullmatch(pattern,code.upper()):warnings.append(code+': 크롤러 안내의 입력 형식과 다를 수 있습니다.')
            changes=[]
            for q,code in edits:
                i=int(q['id']);row=list(self.rows[i]);old=q['code'];row[0]=code;self.rows[i]=row
                if any(e.get('task_id')==q['id'] for e in self.row_events):self.reset_task(q['id'])
                q.update(code=code,status='WAITING',error='',duration=0,warnings=[]);check(code);changes.append(f'{old}→{code}')
            for q in skips:
                if any(e.get('task_id')==q['id'] for e in self.row_events):self.reset_task(q['id'])
                q.update(status='SKIPPED',error='사용자가 대상에서 제외했습니다.',duration=0,warnings=[])
            for q in restores:q.update(status='WAITING',error='')
            for values in added:
                i=len(self.rows);self.rows.append(values);check(values[0])
                self.queue.append(dict(id=str(i),code=values[0],source_row=i+2,status='WAITING',duration=0,error='',result_ids=[],added=True))
            self.recount();self.revision+=1
            self.log('대상 품번 수정 · '+' / '.join(filter(None,[
                f'추가 {len(added)}개' if added else '',f'수정 {len(edits)}개('+', '.join(changes[:10])+(' …' if len(changes)>10 else '')+')' if edits else '',
                f'제외 {len(skips)}개' if skips else '',f'복원 {len(restores)}개' if restores else '',
                f'중복 건너뜀 {len(duplicates)}개' if duplicates else ''])))
            for warning in warnings[:20]:self.log(warning,'WARNING')
            self.checkpoint()
        try:self.write_input()
        except OSError as e:self.log('입력 엑셀 사본 갱신 실패(수집에는 영향 없음): '+str(e),'WARNING')
        return dict(added=len(added),edited=len(edits),skipped=len(skips),restored=len(restores),duplicates=duplicates[:50],warnings=warnings[:50],state=self.state,
                    waiting=sum(q['status']=='WAITING' for q in self.queue))
    def checkpoint(self):
        with self.data_lock:
            data=dict(self.summary(),headers=self.headers,rows=self.rows,queue=self.queue,brand_metadata=self.brand,
                started=self.started,ended=self.ended,engine_root=str(self.engine_root) if self.engine_root else None,engine_script=self.engine_script,engine_manifest=self.engine_manifest,
                engine_revision=self.engine_root.name if self.engine_root and self.engine_root.parent.resolve()==(self.dir/'engine-versions').resolve() else None)
            atomic_json(self.dir/'progress.json',data)
    def append_event(self,event):
        path=self.dir/'results.jsonl'
        if path.exists() and path.stat().st_size:
            with path.open('rb') as f:f.seek(-1,2);last=f.read(1)
            if last!=b'\n':
                with path.open('ab') as f:f.write(b'\n')
        with (self.dir/'results.jsonl').open('a',encoding='utf-8') as f:
            f.write(json.dumps(event,ensure_ascii=False,default=str)+'\n');f.flush();os.fsync(f.fileno())
    def save(self):
        with self.save_lock:
            manual=color_mapping.uses_mapping_results(self)
            with self.data_lock:
                # Manual exports are built from mapped rows, not raw event sheets.
                sheets={} if manual else copy.deepcopy(self.sheets)
                events=[] if manual else copy.deepcopy(self.row_events)
                count=len(self.items)
                mapped_detail=manual and color_mapping.snapshot(self)['finalized']
            if events:
                sheets={}
                sheet_headers={};sheet_records={}
                for e in sorted(enumerate(events),key=lambda pair:(int(pair[1]['task_id']) if pair[1].get('task_id') is not None else 10**9,pair[0])):
                    event=e[1];title=event['sheet']
                    heads=event['row'] if event['header'] else event.get('headers',[])
                    union=sheet_headers.setdefault(title,[])
                    for header in heads:
                        if header not in union:union.append(header)
                    if not event['header']:sheet_records.setdefault(title,[]).append(dict(zip(heads,event['row'])))
                for title,heads in sheet_headers.items():
                    sheets[title]=[heads]+[[record.get(h) for h in heads] for record in sheet_records.get(title,[])]
            if manual:sheets={'결과':color_mapping.export_sheet(self)}
            try:
                for original in (False,):
                    book=Workbook();book.remove(book.active)
                    for title,rows in sheets.items():
                        if not rows:continue
                        is_log=any(x in title for x in ('로그','중복'))
                        ws=book.create_sheet(title[:31])
                        if original or is_log or manual:
                            output=rows
                        else:
                            indexes=export_indexes(rows[0],self.selected)
                            heads=output_headers(rows[0],self.selected)
                            output=[heads]+[[dict(zip(rows[0],r)).get(h) for h in heads] for r in rows[1:]]
                        for index,row in enumerate(output):
                            row=color_mapping.photo_exclusion.limit_row(self,output[0],row) if index and not is_log else row
                            ws.append([safe_cell(excel_detail(v)[0] if not mapped_detail and index and i<len(output[0]) and field_for(output[0][i])=='detail_page' else v) for i,v in enumerate(row)])
                    if '작업처리로그' not in book.sheetnames:
                        ws=book.create_sheet('작업처리로그');ws.append(['입력 행','품번','상태','처리 시간(초)','오류/주의'])
                        manual_state=('완료' if color_mapping.snapshot(self)['finalized'] else '대기') if manual else None
                        for q in self.queue:
                            notices=[('매핑 결과 제외 · 수집 실패/미완료' if q['status']!='SUCCESS' else '수동 색상 매핑 '+manual_state)] if manual else list(dict.fromkeys(message for item in self.items if item.get('task_id')==q['id'] for message in review_result(item,self.selected)[1]))
                            ws.append([q.get('source_row'),safe_cell(q['code']),q['status'],q.get('duration'),safe_cell(' / '.join(filter(None,[q.get('error','')]+notices)))])
                    if len(book.sheetnames)==1 and book.sheetnames[0]=='작업처리로그':book.create_sheet('결과',0).append(output_headers(self.brand.get('output_headers',[]),self.selected))
                    for ws in book.worksheets:
                        ws.freeze_panes='A2';ws.auto_filter.ref=ws.dimensions
                    target=self.dir/('original.xlsx' if original else 'result.xlsx')
                    temp=self.dir/('export-'+uuid.uuid4().hex+'.xlsx')
                    book.save(temp);os.replace(temp,target)
                with self.data_lock:
                    self.saved_at=datetime.now().astimezone().isoformat(timespec='seconds');self.save_error=''
                    self.last_export=time.time();self.last_saved_rows=count
                    self.checkpoint()
                return self.dir/'result.xlsx'
            except Exception as e:
                self.save_error='결과 엑셀 저장 실패: '+str(e)
                self.log(self.save_error,'ERROR');self.checkpoint();raise
    def gate(self):
        while self.control.read_text(encoding='utf-8')=='pause' and not self.stop.is_set():
            self.state='paused';time.sleep(.1)
        if not self.stop.is_set():self.state='running'
        return not self.stop.is_set()
    def apply_row(self,event,local_headers,replay=False):
        title,row=event['sheet'],event['row']
        if event['header']:
            local_headers[title]=row;self.sheets.setdefault(title,[row]);return
        heads=local_headers.get(title,event.get('headers',[]))
        self.sheets.setdefault(title,[heads]).append(row)
        is_log=any(x in title for x in ('로그','중복'))
        if not is_log:
            item=preview(heads,row,self.selected,allow_empty_product_name=bool(self.brand.get('allow_empty_product_name',False)))
            item.update(index=len(self.items),id=str(len(self.items)),task_id=event.get('task_id',self.current_task))
            item['raw']=dict(zip(heads,row))
            if event.get('unmapped'):item['unmapped']=event['unmapped']
            if event.get('unmapped',{}).get('asset_path'):local_images.decorate_candidate(self,item,event['unmapped'])
            item['detail_files']=event.get('detail_files',[])
            item['review_status'],item['warnings']=review_result(item,self.selected)
            self.items.append(item)
            tid=item['task_id']
            if tid is not None and int(tid)<len(self.queue):
                ids=self.queue[int(tid)]['result_ids']
                if item['id'] not in ids:ids.append(item['id'])
            self.stage='수집 결과 수신'
        status_idx=next((i for i,h in enumerate(heads) if h=='상태'),None)
        bad=('실패' in str(row[status_idx])) if status_idx is not None and status_idx<len(row) else '실패' in title
        if bad:
            self.item_error=True
            if not replay:self.log(' / '.join(str(v or '') for v in row),'WARNING')
    def accept(self,event,local_headers):
        with self.data_lock:
            if event['kind']=='row':
                event=dict(event,task_id=self.current_task,headers=local_headers.get(event['sheet'],[]))
                if not event['header'] and not any(x in event['sheet'] for x in ('로그','중복')):
                    event['detail_files']=[]
                    for column,header in enumerate(event['headers']):
                        if field_for(header)=='detail_page' and column<len(event['row']) and event['row'][column]:
                            _,overflow=excel_detail(event['row'][column])
                            if overflow:
                                message='상세 HTML 정리 후에도 Excel 셀 한도 초과 · 등록용 상세 생성 실패'
                                self.log(message,'ERROR');self.item_failures.append(message)
                    event['warnings']=list(dict.fromkeys(self.task_warnings))
                    if self.current_task is not None:self.queue[int(self.current_task)]['warnings']=event['warnings']
                if not event['header'] and any(x in event['sheet'] for x in ('로그','중복')) and self.current_task is not None:
                    event['row']=list(event['row'])
                    for i,h in enumerate(event['headers']):
                        if str(h).replace(' ','')=='입력행' and i<len(event['row']):event['row'][i]=int(self.current_task)+2
                self.append_event(event)
                self.row_events.append(event);self.revision+=1
                self.apply_row(event,local_headers)
            elif event['kind']=='item_failure':
                self.item_failures.append(str(event['message']))
            elif event['kind']=='log':
                self.log(event['message'],event.get('level','INFO'))
                if event.get('level')=='WARNING':
                    self.task_warnings.append(str(event['message']))
                    if self.current_task is not None:self.queue[int(self.current_task)]['warnings']=list(dict.fromkeys(self.task_warnings))
            elif event['kind']=='paused':self.state='paused';self.checkpoint()
            elif event['kind']=='resumed':self.state='running'
            elif event['kind']=='stage':self.stage=event['message']
            elif event['kind']=='timing':self.task_timing=event
        # Journal is durable for every row; Excel generation is batched.
        if event['kind']=='row' and (len(self.items)-self.last_saved_rows>=25 or time.time()-self.last_export>=10):self.save()
    def run(self):
        terminal_state='error'
        try:
            while True:
                # Pick the first waiting row each time so codes edited, restored or added
                # while paused (or running) are crawled in input order.
                if not self.gate():break
                with self.data_lock:
                    i=next((int(x['id']) for x in self.queue if x['status']=='WAITING'),None)
                    if i is None:break
                    q=self.queue[i];row=list(self.rows[i])
                    q['status']='RUNNING';self.current_task=str(i);self.current=str(row[0] or '')
                self.reset_task(str(i))
                start=time.time();self.item_error=False;self.item_failures=[];self.task_warnings=[];q['warnings']=[];self.task_lag=0.0;self.task_timing=None;self.task_spawned=None
                self.stage='품번 검색 및 상품 확인';self.checkpoint()
                self.log(f'[{i+1}/{len(self.rows)}] {self.current}')
                before=len(self.items)
                try:
                    code=0
                    if self.demo:self.run_demo(i,row)
                    else:code=self.run_real(i,row)
                    if self.stop.is_set():q['status']='CANCELLED';q['error']='사용자가 중지했습니다.'
                    elif code or self.item_failures or not any(any(v not in ('',None) for k,v in item['raw'].items() if field_for(k) not in (None,'product_code') or k in ('SKU','GTIN')) for item in self.items[before:]):
                        q['status']='FAILED';q['error']=' / '.join(self.item_failures) or ('결과 없음' if not code else f'크롤러 종료 코드 {code}')
                    elif self.item_error:
                        q['status']='SUCCESS';q['error']='일부 후보·색상에서 오류가 발생했습니다. 로그를 확인하세요.'
                    else:q['status']='SUCCESS'
                except Exception as e:
                    q['status']='FAILED';q['error']=str(e);self.log(str(e),'ERROR');self.kill()
                q['duration']=round(time.time()-start,1);q['hub_lag']=round(self.task_lag,1)
                breakdown=timing_breakdown(getattr(self,'task_spawned',None),getattr(self,'task_timing',None),q['duration'])
                if breakdown:q['timing']=breakdown
                self.append_event(dict(kind='task_commit',task_id=str(i),status=q['status'],error=q['error'],duration=q['duration'],warnings=q.get('warnings',[])))
                if q['status']=='FAILED':self.log(q['error'],'ERROR')
                elif q['status']=='SUCCESS':self.log(self.current+' 처리 완료 · '+str(q['duration'])+'초'+(' · '+timing_text(q['timing']) if q.get('timing') else '')+(' · 허브 수신 지연 최대 '+str(q['hub_lag'])+'초(허브가 바빠 크롤러가 대기)' if q['hub_lag']>=1 else ''),'SUCCESS')
                if q['status']=='FAILED' and q.get('timing'):self.log(self.current+' 실패까지 '+str(q['duration'])+'초 · '+timing_text(q['timing']),'INFO')
                self.recount()
                self.checkpoint()
            terminal_state='stopped' if self.stop.is_set() else 'completed'
            self.stage='중지됨 · 수신 완료분 보존' if self.stop.is_set() else '처리 완료'
        except Exception as e:
            self.state='error';self.log(str(e),'ERROR')
        finally:
            self.ended=time.time()
            for q in self.queue:
                if q['status'] in ('WAITING','RUNNING'):q['status']='CANCELLED';q['error']='작업 종료로 처리되지 않았습니다.'
            self.state='saving'
            try:
                self.save()
                self.state=terminal_state
                self.checkpoint()
            except Exception:
                self.state='error'
                self.checkpoint()
            if self.state=='completed' and not self.demo:self.auto_ai_mapping()
    def auto_ai_mapping(self):
        """수집이 끝나면(API 키 저장 + 자동 실행 켬) AI 색상 매핑을 바로 시작."""
        try:
            if not color_mapping.is_manual(self):return
            import ai_mapping
            if not ai_mapping.enabled_for_auto():return
            if not any(item.get('unmapped') for item in color_mapping.successful_items(self)):return
            self.log('수집 완료 → AI 색상 자동 매핑 시작','INFO');ai_mapping.start(self,origin='auto')
        except Exception as e:
            self.log('AI 색상 자동 매핑을 시작하지 못했습니다: '+str(e),'WARNING')
    def run_demo(self,i,row):
        if color_mapping.is_manual(self) and self.brand.get('mapping_mode')=='manual':return self.run_manual_demo(i,row)
        heads=self.brand.get('output_headers',['품번','상품명','색상','대표이미지','추가이미지','상세페이지 HTML'])
        self.accept(dict(kind='row',sheet='결과',row=heads,header=True),{})
        for stage in ('상품 확인 중','이미지 슬롯 수집 중','상세페이지 확인 중'):
            for _ in range(5):
                if not self.gate():return
                self.stage=stage;time.sleep(.1)
        from schema import field_for
        main=f'/sample/{i%3}/0'
        extra=[f'/sample/{i%3}/{n}' for n in (1,2,3,3,3)]
        markup=f'<h2>{self.brand["name"]} 샘플 상세페이지</h2><p>UI 확인용 가상 상품 · 실사이트 수집 아님</p><img src="/sample/{i%3}/9">'
        values=dict(product_code=row[0],product_name=self.brand['name']+' 샘플 상품',color=['BLACK','IVORY','BLUE'][i%3],size='M',price=59000,category='샘플 카테고리',main_image=main,additional_images='\n'.join(extra),detail_page=markup)
        result=[values.get(field_for(h),{'SKU':'SAMPLE_M','GTIN':'0000000000000'}.get(h,'')) for h in heads]
        self.accept(dict(kind='row',sheet='결과',header=False,row=result),{'결과':heads})
    def run_manual_demo(self,i,row):
        from color_palette import normalize_palette
        colors=normalize_palette([dict(color_name='IVORY',color_code='39'),dict(color_name='BLACK',color_code='19')] if i%2==0 else [dict(color_name='IVORY',color_code='39')])
        heads=self.brand['output_headers'];self.accept(dict(kind='row',sheet='결과',row=heads,header=True),{})
        shared='<h3>상품정보고시</h3><table><tr><th>구분</th><td>매핑 UI 검증용 가상 상품</td></tr></table>'
        for slot in range(6):
            if not self.gate():return
            url=f'/sample/{1 if slot%2==0 else 0}/{slot}'
            values=dict(product_code=row[0],product_name='색상 매핑 샘플 상품',color=','.join(c['label'] for c in colors),price=59900,category='샘플',main_image=url,additional_images=url if 'main_image' not in self.selected else None,detail_page=shared)
            result=[values.get(field_for(h)) if field_for(h) in ('product_code','product_name','color') or field_for(h) in self.selected else None for h in heads]
            self.accept(dict(kind='row',sheet='결과',header=False,row=result,unmapped=dict(colors=colors,image_url=url,shared_detail_html=shared if 'detail_page' in self.selected else '')),{'결과':heads})
    def run_real(self,i,row):
        output_dir=self.dir/'.work'/'outputs';output_dir.mkdir(parents=True,exist_ok=True)
        inp,out=self.dir/'input.xlsx',output_dir/f'raw-{i}.xlsx'
        engine=self.engine_root or ROOT
        script=engine/self.engine_script if self.engine_script else brand_root()/self.brand['script']
        options=dict(index=i,selected=self.selected,headers=self.brand.get('output_headers',[]),level=self.brand.get('execution_level',1),interface=self.brand.get('interface','legacy_cli'),input_headers=self.headers,input_row=row,mapping_mode=self.brand.get('mapping_mode','automatic'),image_mode=self.brand.get('image_mode','url'),asset_dir=str(self.dir/'images'/'original'))
        env=dict(os.environ,PYTHONIOENCODING='utf-8',PYTHONUNBUFFERED='1',PYTHONDONTWRITEBYTECODE='1')
        flags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0
        self.task_spawned=time.time()
        p=subprocess.Popen([sys.executable,'-B',str(engine/'worker.py'),str(script),str(inp),str(out),str(self.control),json.dumps(options,ensure_ascii=False,default=str)],
            cwd=self.dir,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,encoding='utf-8',errors='replace',creationflags=flags)
        self.process=p
        if self.stop.is_set():self.kill()
        # Includes stalled network/browser operations; user can stop sooner at any point.
        watch_stop=threading.Event()
        def watchdog():
            elapsed=0
            while not watch_stop.wait(1):
                if p.poll() is not None:return
                if self.state not in ('paused','pausing'):elapsed+=1
                if elapsed>=600:
                    self.log('입력 행의 실제 실행 시간이 10분을 초과했습니다.','ERROR')
                    self.kill();return
        threading.Thread(target=watchdog,daemon=True).start()
        local={}
        try:
            for line in p.stdout:
                if line.startswith('@@PORTAL@@'):
                    event=json.loads(line[len('@@PORTAL@@'):])
                    sent=event.pop('sent_at',None)
                    if isinstance(sent,(int,float)):self.task_lag=max(getattr(self,'task_lag',0.0),time.time()-sent)
                    self.accept(event,local)
                elif line.strip():self.log(line.strip())
            return p.wait()
        finally:
            watch_stop.set();p.stdout.close()
            if p.poll() is None:self.kill();p.wait(timeout=10)
            self.process=None
    def kill(self):
        p=self.process
        if p and p.poll() is None:
            if os.name=='nt':subprocess.run(['taskkill','/PID',str(p.pid),'/T','/F'],capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW)
            else:p.terminate()
    @classmethod
    def load(cls,path):
        data=json.loads((path/'progress.json').read_text(encoding='utf-8'))
        self=cls.__new__(cls)
        self.id=path.name;self.dir=path;self.control=path/'control.txt'
        self.brand=data.get('brand_metadata') or dict(id=data.get('brand_id','legacy'),name=data.get('brand','이전 작업'),script='')
        self.headers=data.get('headers',[]);self.rows=data.get('rows',[[None]]*data.get('total',0));self.demo=data.get('demo',False)
        self.selected=data.get('selected',selection());self.name=data.get('name',self.brand['name']+' 수집')
        self.photo_review=bool(data.get('photo_review',True))  # 옵션 생기기 전 작업은 켜진 것으로
        self.state=data.get('state','completed');self.done=data.get('done',0);self.failed=data.get('failed',0)
        self.current=data.get('current','');self.stage=data.get('stage','이전 결과')
        self.started=data.get('started',path.stat().st_mtime);self.ended=data.get('ended') or path.stat().st_mtime
        self.created_at=data.get('created_at',datetime.fromtimestamp(self.started).astimezone().isoformat())
        self.saved_at=data.get('saved_at');self.save_error=data.get('save_error','');self.crawler_hash=data.get('crawler_hash','')
        self.sheets={};self.items=[];self.row_events=[];self.revision=0;self.logs=[];self.process=None;self.item_error=False;self.current_task=None;self.item_failures=[];self.task_warnings=[]
        self.stop=threading.Event();self.data_lock=threading.RLock();self.save_lock=threading.RLock();self.last_export=0;self.last_saved_rows=0
        saved_engine=Path(data['engine_root']) if data.get('engine_root') else None
        # Keep the selected revision after reopening; legacy jobs still use engine/.
        revision=data.get('engine_revision') or (saved_engine.name if saved_engine and saved_engine.parent.name=='engine-versions' else '')
        self.engine_root=path/'engine-versions'/revision if isinstance(revision,str) and re.fullmatch('[a-f0-9]{32}',revision) else (path/'engine') if (path/'engine').is_dir() else saved_engine
        self.engine_script=data.get('engine_script');self.engine_manifest=data.get('engine_manifest',{})
        self.queue=data.get('queue',[dict(id=str(i),code=str(r[0] or ''),status='CANCELLED',duration=0,error='이전 버전 작업',result_ids=[]) for i,r in enumerate(self.rows)])
        skipped={q['id'] for q in self.queue if q.get('status')=='SKIPPED'}
        journal=path/'results.jsonl'
        if journal.is_file():
            commits={}
            for line in journal.read_text(encoding='utf-8').splitlines():
                try:
                    event=json.loads(line)
                    kind=event.get('kind','row');tid=event.get('task_id')
                    if kind=='task_reset':
                        self.row_events=[e for e in self.row_events if e.get('task_id')!=tid]
                        commits.pop(tid,None)
                        if tid is not None:self.queue[int(tid)]['status']='CANCELLED'
                    elif kind=='task_commit':commits[tid]=event
                    elif kind=='row':self.row_events.append(event)
                    self.revision+=1
                except (ValueError,KeyError,TypeError,IndexError):continue
            self.rebuild()
            for tid,event in commits.items():
                if tid is not None and int(tid)<len(self.queue):
                    self.queue[int(tid)].update({k:event[k] for k in ('status','error','duration')})
                    self.queue[int(tid)]['warnings']=event.get('warnings',[])
            for q in self.queue:
                if q['id'] in skipped:q['status']='SKIPPED'
            self.recount()
        else:
            file=path/'original.xlsx' if (path/'original.xlsx').is_file() else path/'result.xlsx'
            if file.is_file():
                wb=load_workbook(file,read_only=True,data_only=True)
                for ws in wb:
                    rows=list(ws.values)
                    if not rows:continue
                    local={ws.title:list(rows[0])};self.sheets[ws.title]=[list(rows[0])]
                    for row in rows[1:]:self.apply_row(dict(sheet=ws.title,row=list(row),header=False),local,True)
                wb.close()
        logpath=path/'logs.jsonl'
        if logpath.exists():
            for line in logpath.read_text(encoding='utf-8').splitlines():
                try:self.logs.append(json.loads(line))
                except ValueError:pass
        else:self.logs=data.get('logs',[])
        if self.state in ACTIVE:
            self.state='interrupted';self.stage='프로그램 종료로 중단됨 · 완료분 복구'
            for q in self.queue:
                if q['status'] in ('RUNNING','WAITING'):q['status']='CANCELLED';q['error']='이전 실행이 종료되었습니다.'
        return self

TRASH_DAYS=30


def trash_job(job_dir):
    """작업 이력 삭제: 작업 폴더(결과 엑셀·이미지·로그)를 jobs-trash로 옮긴다(30일 보관 후 정리).
    바로 지우지 않아 실수로 지운 작업은 폴더를 jobs로 다시 옮기면 복구된다."""
    jobs=(HOME/'jobs').resolve();source=Path(job_dir).resolve()
    if source.parent!=jobs or not (source/'progress.json').is_file():raise ValueError('작업 이력 폴더가 아닙니다.')
    trash=HOME/'jobs-trash';trash.mkdir(parents=True,exist_ok=True)
    stamp=datetime.now().strftime('%Y%m%d%H%M%S');target=trash/(source.name+'-'+stamp)
    shutil.move(str(local_images.fs_path(source)),str(local_images.fs_path(target)))
    cutoff=time.time()-TRASH_DAYS*86400
    for old in trash.iterdir():
        found=re.fullmatch(r'[a-f0-9]{32}-(\d{14})',old.name)
        if not found:continue
        try:
            if datetime.strptime(found[1],'%Y%m%d%H%M%S').timestamp()<cutoff:shutil.rmtree(local_images.fs_path(old),ignore_errors=True)
        except ValueError:continue
    return target


def history():
    records=[]
    for path in sorted((HOME/'jobs').glob('*/progress.json'),key=lambda x:x.stat().st_mtime,reverse=True):
        try:
            d=json.loads(path.read_text(encoding='utf-8'))
            if d.get('brand_metadata'):d['brand']=brand_label(d['brand_metadata'])
            if d.get('state') in ACTIVE:d['state']='interrupted'
            queue=d.get('queue',[])
            d['pending']=sum(q['status'] in ('WAITING','RUNNING','CANCELLED') for q in queue)
            d['can_continue']=bool(d['pending'] and d.get('headers'))
            d['can_retry']=any(q['status']=='FAILED' for q in queue)
            # Older progress files predate separate controls.
            selected=d.get('selected') or []
            media=any(f in selected for f in ('main_image','additional_images','detail_page'))
            if 'color_mapping_required' not in d:
                meta=d.get('brand_metadata') or {}
                d['color_mapping_required']=media and meta.get('mapping_mode',d.get('mapping_mode'))=='manual'
            d['photo_exclusion']=media and d.get('photo_review',True) is not False
            records.append({k:d.get(k) for k in ('id','name','brand','brand_id','state','total','done','failed','success','count','created_at','elapsed','selected','directory','demo','saved_at','save_error','pending','can_continue','can_retry','mapping_mode','image_mode','mapping_finalized','photo_exclusion','color_mapping_required')})
        except (OSError,ValueError):continue
    return records
