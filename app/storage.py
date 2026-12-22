import base64
import io
import json
import os
import re
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path
from zipfile import ZipFile
from openpyxl import load_workbook, Workbook
from registry import ROOT
from schema import selection, DEFAULT_SELECTION, output_headers

VERSION='0.11.1'
SETTINGS_LOCK=threading.RLock()

from local_paths import validate_local

from local_paths import user_home
HOME=user_home()
HOME.mkdir(parents=True,exist_ok=True)

def atomic_json(path,data):
    # Keep the previous mapping intact while Windows briefly holds the file.
    f=tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,
                                  prefix=path.name+'.',suffix='.tmp',delete=False)
    temp=Path(f.name)
    try:
        with f:
            json.dump(data,f,ensure_ascii=False,default=str)
            f.flush();os.fsync(f.fileno())
        for attempt in range(5):
            try:
                os.replace(temp,path)
                return
            except PermissionError as error:
                if getattr(error,'winerror',None) not in (5,32,33) or attempt==4:raise
                time.sleep(0.03*2**attempt)
    finally:
        temp.unlink(missing_ok=True)

def settings():
    path=HOME/'settings.json'
    try:return json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError):return dict(selected=DEFAULT_SELECTION,recent_brands=[])

def save_settings(data):
    with SETTINGS_LOCK:
        return _save_settings(data)

def _save_settings(data):
    current=settings()
    current['selected']=selection(data.get('selected',current.get('selected')))
    if data.get('last_brand'):
        current['recent_brands']=list(dict.fromkeys([data['last_brand']]+current.get('recent_brands',[])))[:5]
    atomic_json(HOME/'settings.json',current)
    return current

def parse_input(data,brand):
    if data.get('file'):
        raw=base64.b64decode(data['file'],validate=True)
        if len(raw)>10*1024*1024:raise ValueError('엑셀 파일은 10MB 이하로 올려주세요.')
        with ZipFile(io.BytesIO(raw)) as archive:
            if sum(x.file_size for x in archive.infolist())>50*1024*1024:raise ValueError('압축 해제 용량이 너무 큽니다.')
        wb=load_workbook(io.BytesIO(raw),read_only=True,data_only=True)
        try:
            iterator=wb.active.iter_rows(values_only=True)
            headers=[str(v or '').strip() for v in next(iterator,[])]
            rows=[]
            for n,r in enumerate(iterator):
                if n>=5000:raise ValueError('엑셀은 최대 5,000행까지 검사할 수 있습니다.')
                if any(v not in ('',None) for v in r):rows.append(list(r))
        finally:wb.close()
    else:
        headers=['품번']
        rows=[[s.strip()] for s in str(data.get('codes','')).splitlines() if s.strip()]
    if not rows or len(rows)>3000:raise ValueError('품번을 1~3,000개 입력해주세요.')
    # Legacy header alias is accepted as the default crawler CLI still reads 품번.
    if '품번' not in headers and '품번+색상' in headers:headers[headers.index('품번+색상')]='품번'
    if '품번' not in headers:raise ValueError('첫 행에 품번 열이 필요합니다.')
    idx=headers.index('품번')
    headers=[headers[idx]]+headers[:idx]+headers[idx+1:]
    clean=[]
    for r in rows:
        r=list(r)+[None]*max(0,len(headers)-len(r))
        code=str(r[idx] or '').strip()
        clean.append([code]+r[:idx]+r[idx+1:])
    if brand.get('store_input'):
        store=str(data.get('store_url') or '').strip()
        if not store:raise ValueError('스토어 주소를 입력하세요.')
        from urllib.parse import urlsplit
        parsed=urlsplit(store)
        if parsed.scheme!='https' or parsed.hostname!='smartstore.naver.com' or parsed.username or parsed.password or not re.fullmatch(r'/[A-Za-z0-9_-]{2,60}/?',parsed.path):
            raise ValueError('스토어 주소는 https://smartstore.naver.com/스토어ID 형식으로 입력하세요.')
        store='https://smartstore.naver.com/'+parsed.path.strip('/').lower()
        if '스토어 주소' in headers:
            index=headers.index('스토어 주소')
            for row in clean:row[index]=store
        else:
            headers.append('스토어 주소')
            for row in clean:row.append(store)
    if brand.get('eland_vendor_input'):
        vendor=str(data.get('eland_vendor_no') or '').strip().upper()
        vendor=re.sub(r'^(?:LOWER)?VENDNO\s*=\s*','',vendor)
        if vendor and not re.fullmatch(r'[A-Z0-9]{1,32}',vendor):
            raise ValueError('이랜드몰 판매자번호 한 개를 영문과 숫자로 입력하세요. 예) LV19015810')
        # Only the job form can opt in. An old spreadsheet must never enable an exception.
        header='이랜드몰 예외 판매자번호'
        if header in headers:
            for index,name in enumerate(headers):
                if name==header:
                    for row in clean:row[index]=vendor
        elif vendor:
            headers.append(header)
            for row in clean:row.append(vendor)
    for field in brand.get('input_schema',{}).get('fields',[]):
        if field['key']=='store_url' and brand.get('store_input'):
            continue
        value=str(data.get(field['key']) or '').strip()
        if not value and field.get('required'):
            raise ValueError(field['label']+' 값을 입력하세요.')
        if field.get('multiple') and value:
            parts = [part for part in re.split(r'[\s,;，、]+', value) if part]
            if field.get('uppercase'):
                parts = [part.upper() for part in parts]
            if not parts or (field.get('pattern') and any(not re.fullmatch(field['pattern'], part) for part in parts)):
                raise ValueError(field.get('error') or field['label']+' 형식을 확인하세요.')
            value = ','.join(dict.fromkeys(parts))
            if len(value) > 12000:
                raise ValueError(field['label']+' 입력 목록이 너무 깁니다. 나누어 실행하세요.')
        elif value and field.get('pattern') and not re.fullmatch(field['pattern'],value):
            raise ValueError(field.get('error') or field['label']+' 형식을 확인하세요.')
        column=field['column']
        if headers.count(column)>1:
            raise ValueError('입력 엑셀에 중복된 열이 있습니다: '+column)
        if column not in headers:
            headers.append(column)
            for row in clean:row.append(value)
        else:
            index=headers.index(column)
            for row in clean:row[index]=value
    return headers,clean

def validate_input(data,brand):
    headers,rows=parse_input(data,brand)
    guide=brand['guide']
    missing=[]
    for col in guide.get('required_columns',['품번']):
        aliases=guide.get('aliases',{}).get(col,[col])
        if not any(x in headers for x in aliases):missing.append(col)
    errors=[];warnings=[]
    code_schema=brand.get('input_schema',{})
    for i,row in enumerate(rows):
        code=row[0]
        if not code:errors.append(dict(row=i+2,code=code,message='품번이 비어 있습니다.'));continue
        norm=code.upper()
        if not data.get('demo',False) and guide.get('pattern') and not re.fullmatch(guide['pattern'],norm):
            warnings.append(dict(row=i+2,code=code,message='기존 크롤러의 입력 형식과 다를 수 있습니다.'))
        if not data.get('demo',False) and code_schema.get('code_pattern') and not re.fullmatch(code_schema['code_pattern'],code):
            errors.append(dict(row=i+2,code=code,message=code_schema.get('code_error','입력 형식을 확인하세요.')))
        if not data.get('demo',False):
            for col in guide.get('required_columns',[]):
                match=next((h for h in guide.get('aliases',{}).get(col,[col]) if h in headers),None)
                if match and row[headers.index(match)] in ('',None):errors.append(dict(row=i+2,code=code,message=col+' 값이 비어 있습니다.'))
    if data.get('demo',False):missing=[]
    selected=selection(data.get('selected'))
    selected=list(dict.fromkeys(selected+[f for f in brand.get('required_optional_fields',[]) if f not in ('main_image','additional_images','detail_page')]))
    unsupported=[k for k in selected if not brand['fields'][k]['supported']]
    selected=[k for k in selected if brand['fields'][k]['supported']]
    for key,dependencies in brand.get('field_dependencies',{}).items():
        if key in selected:
            selected=list(dict.fromkeys(selected+[dep for dep in dependencies if brand['fields'].get(dep,{}).get('supported')]))
    counts=Counter(r[0] for r in rows)
    result=dict(total=len(rows),duplicates=sum(v-1 for v in counts.values()),missing_columns=missing,
        errors=errors[:100],warnings=warnings[:100],invalid_count=len(errors),warning_count=len(warnings),
        rows=[dict(id=str(i),code=r[0],source_row=i+2) for i,r in enumerate(rows)],
        selected=selected,unsupported=unsupported,output_headers=output_headers(brand['output_headers'],selected),
        directory=str(HOME/'jobs'),valid=not missing and not errors,notice=guide['validation_note'])
    return result,headers,rows


def deduplicate_input(data,brand):
    headers,rows=parse_input(data,brand)
    seen=set();unique=[]
    for row in rows:
        # Keep empty codes for validation and preserve the first row of each code.
        if row[0] and row[0] in seen:continue
        seen.add(row[0]);unique.append(row)
    wb=Workbook();ws=wb.active;ws.append(headers)
    for row in unique:
        ws.append(row)
        for cell in ws[ws.max_row]:
            if isinstance(cell.value,str):cell.data_type="s"
    output=io.BytesIO()
    try:wb.save(output)
    finally:wb.close()
    return dict(file=base64.b64encode(output.getvalue()).decode('ascii'),removed=len(rows)-len(unique))
