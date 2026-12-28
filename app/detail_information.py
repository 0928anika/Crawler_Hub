"""Rebuild size/notice sections from collected evidence, never invented values."""
import base64
import hashlib
import html
import io
import json
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import quote,urljoin,urlsplit,unquote
from bs4 import BeautifulSoup
from PIL import Image
from crawler_rules import check_public_image
from storage import atomic_json
from schema import field_for

MAX_URL=200
CROP_TEMPLATE='https://wsrv.nl/?url={url}&cx={x}&cy={y}&cw={width}&ch={height}&output=jpg'
SIZE=re.compile(r'사이즈(?:표|정보|가이드|조견|측정)?|실측|size[ _-]?(?:chart|guide|table)|measurement|realsize|diagram|(?:^|[/_-]|\d)size(?=[._/-]|\d|$)',re.I)
NOTICE=re.compile(r'상품정보(?:제공)?고시|제품(?:정보|소재)|상품고시|혼용률|제조국|제조자|수입자|품질보증|소재|notice|specification|gosi|(?:^|[/_-]|\d)info(?=[._/-]|\d|$)',re.I)
BANNER=re.compile(r'배송|교환|반품|쿠폰|공지|저작권|shipping|delivery|refund|coupon|banner',re.I)
EMPTY=re.compile(r'^(?:상세(?:페이지|설명|이미지|정보)?|상품(?:상세|설명|페이지|정보)?|제품(?:상세|설명|정보)?|이미지|별도표기|별도표시|위내용)(?:내|에서|에|란|을|를)?(?:참조|참고|확인|기재|표시|표기|동일|와동일|에따름)*(?:해주세요|바랍니다|함|됨|되어있음)?$|^(?:[-ㅡ_]+|없음|해당없음|n/?a|null|none)$',re.I)

def kind(text):
    if re.search(r'diagram|측정.?그림|/goods/realsize/|/real_size/(?:w|m|k)/',text,re.I) and not re.search(r'chart|table|사이즈표',text,re.I):return 'diagram'
    if SIZE.search(text):return 'size'
    if NOTICE.search(text):return 'notice'
    return None

def meaningful(text):
    value=re.sub(r'[\s.!·:：*※()\[\]]+','',str(text or ''))
    generic=re.fullmatch(r'(?:상세|상품|제품|페이지|설명|이미지|정보|본문|참조|참고|확인|별도|표기|표시|기재|상기|위|내용|동일|란|내|에|에서|와|을|를|되어있음|되어있습니다|해주세요|바랍니다|함|됨|따름|자세한|하세요)+',value)
    return bool(value) and not generic and not EMPTY.fullmatch(value)

def table_markup(table):
    rows=[];has_data=False
    for row in table.select('tr'):
        cells=row.find_all(['td','th'],recursive=False)
        if not cells:continue
        values=[c.get_text(' ',strip=True) for c in cells]
        if BANNER.search(values[0]) and not NOTICE.search(values[0]):continue
        if not any(meaningful(v) for v in (values[1:] if len(values)>1 else values)):continue
        if any(c.name=='td' and meaningful(v) for c,v in zip(cells[1:] if len(cells)>1 else cells,values[1:] if len(values)>1 else values)) or len(re.findall(r'\d+', ' '.join(values)))>=2:has_data=True
        rows.append('<tr>'+''.join('<'+c.name+' style="border:1px solid #ddd;padding:8px"'+''.join(' '+a+'="'+str(c[a])+'"' for a in ('colspan','rowspan') if str(c.get(a,'')).isdigit() and 0<int(c[a])<=100)+'>'+html.escape(v)+'</'+c.name+'>' for c,v in zip(cells,values))+'</tr>')
    return '<table style="border-collapse:collapse;width:100%">'+''.join(rows)+'</table>' if rows and has_data else ''

def text_sections(markup):
    doc=BeautifulSoup(markup,'html.parser');result={'size':[],'notice':[]};seen=set()
    for table in doc.select('table'):
        if table.find_parent('table'):continue
        label=table.get_text(' ',strip=True)
        heading=table.find_previous(['h2','h3','h4','caption'])
        # A notice cell such as '사이즈표 참고' does not turn the notice into a chart.
        title=kind(heading.get_text()) if heading else None
        role=kind(str(table.get('id',''))+' '+str(table.get('class',''))) or title or kind(label)
        if not role:continue
        if role=='diagram':role='size'
        cleaned=table_markup(table)
        if cleaned and cleaned not in seen:result[role].append(cleaned);seen.add(cleaned)
    for dl in doc.select('dl'):
        rows=[];role=kind(dl.get_text(' ',strip=True))
        if not role:continue
        if role=='diagram':role='size'
        for dt in dl.select('dt'):
            dd=dt.find_next_sibling('dd')
            if dd and meaningful(dd.get_text()):rows.append((dt.get_text(' ',strip=True),dd.get_text(' ',strip=True)))
        if rows:
            table=BeautifulSoup('<table>'+''.join('<tr><th>'+html.escape(k)+'</th><td>'+html.escape(v)+'</td></tr>' for k,v in rows)+'</table>','html.parser').table
            cleaned=table_markup(table)
            if cleaned and cleaned not in seen:result[role].append(cleaned);seen.add(cleaned)
    # Some shops expose factual notice values as paragraph text rather than a table.
    for p in doc.select('p,li'):
        if p.find_parent(['table','dl']):continue
        text=p.get_text(' ',strip=True)
        match=re.fullmatch(r'(소재|혼용률|제조국|제조자|수입자|품질보증기준|세탁방법)\s*[:：]\s*(.{1,1500})',text)
        if match and meaningful(match[2]):
            cleaned=table_markup(BeautifulSoup('<table><tr><th>'+html.escape(match[1])+'</th><td>'+html.escape(match[2])+'</td></tr></table>','html.parser').table)
            if cleaned not in seen:result['notice'].append(cleaned);seen.add(cleaned)
    unit=re.search(r'단위\s*[:：]?\s*(?:cm|mm|inch|인치)',doc.get_text(' ',strip=True),re.I)
    if result['size'] and unit:result['size'].append('<p>'+html.escape(unit.group())+'</p>')
    return result

OCR_SCRIPT=r'''
$ProgressPreference='SilentlyContinue';$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null=[Windows.Storage.Streams.IRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$asTask=([System.WindowsRuntimeSystemExtensions].GetMethods()|Where-Object {$_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1})[0]
function Await($Op,$Type){$task=$asTask.MakeGenericMethod($Type).Invoke($null,@($Op));$task.Wait();$task.Result}
$file=Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImagePath)) ([Windows.Storage.StorageFile])
$stream=Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder=Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap=Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if($null -eq $engine){throw 'Windows OCR language unavailable'}
$result=Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$rows=@(foreach($line in $result.Lines){$minY=1000000;$maxY=0;foreach($word in $line.Words){$rect=$word.BoundingRect;$minY=[Math]::Min($minY,$rect.Y);$maxY=[Math]::Max($maxY,$rect.Y+$rect.Height)};@{text=$line.Text;top=$minY;bottom=$maxY}})
[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)
ConvertTo-Json -InputObject $rows -Depth 4 -Compress
$bitmap.Dispose();$stream.Dispose()
'''

def ocr_lines(image):
    width=min(image.width,1200);scale=width/image.width
    image=image.convert('RGB').resize((width,max(1,round(image.height*scale))));lines=[]
    with tempfile.TemporaryDirectory(prefix='crawler-information-') as folder:
        for offset in range(0,image.height,2300):
            tile=image.crop((0,offset,width,min(offset+2500,image.height)))
            path=Path(folder)/'tile.png';tile.save(path)
            command="$ImagePath='"+str(path).replace("'","''")+"'\n"+OCR_SCRIPT
            run=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-EncodedCommand',base64.b64encode(command.encode('utf-16le')).decode()],capture_output=True,text=True,encoding='utf-8',timeout=20,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            if run.returncode:raise ValueError('사이즈·고시 OCR 검사 실패')
            rows=json.loads(run.stdout or '[]');rows=rows if isinstance(rows,list) else [rows]
            lines.extend(dict(text=r['text'],top=round((r['top']+offset)/scale),bottom=round((r['bottom']+offset)/scale)) for r in rows if isinstance(r,dict) and r.get('text'))
    return sorted({(r['text'],r['top'],r['bottom']):r for r in lines}.values(),key=lambda r:r['top'])

def regions(lines,width,height):
    """Find complete chart blocks without treating footnotes as new headings."""
    starts=[]
    for line in lines:
        text=re.sub(r'\s+','',line['text']).strip('※*▶●■·:-：[]')
        title=re.sub(r'[(（]?(?:단위[:：]?)?(?:cm|mm|inch|인치)[)）]?$', '', text, flags=re.I)
        if re.fullmatch(r'(?:실측)?사이즈(?:표|정보|가이드|조견표|스펙)|실측사이즈|SIZE(?:CHART|GUIDE|TABLE|INFO(?:RMATION)?)|MEASUREMENTS?',title,re.I):
            role='size'
        elif re.fullmatch(r'상품정보(?:제공)?고시|상품고시|제품정보|제품소재|상품정보|PRODUCTINFO(?:RMATION)?',text,re.I):
            role='notice'
        elif BANNER.search(text) or re.search(r'모델(?:컷|정보|착용)|착용컷|MODEL(?:INFO|CUT|SIZE)|LOOKBOOK',text,re.I):
            role='stop'
        else:
            continue
        starts.append((max(0,line['top']-12),role))
    result=[];last={}
    for i,(top,role) in enumerate(starts):
        if role=='stop':continue
        bottom=next((y for y,_ in starts[i+1:] if y>top+30),height)
        # The measurement drawing between SIZE INFO and the first row has
        # little or no text. Allow it, but stop at large gaps after the grid.
        end=top;block=[];numbers=0
        for line in lines:
            if line['top']<top:continue
            gap=width if role=='size' and numbers<4 else max(100,width//4)
            if line['top']>=bottom or line['top']-end>gap:break
            end=max(end,line['bottom'])
            block.append(line['text'])
            if len(line['text'])<60 and not re.search('입니다|있습니다|참조|참고',line['text']):
                numbers+=len(re.findall(r'\d+(?:\.\d+)?',line['text']))
        bottom=min(bottom,end+max(12,width//16))
        evidence=numbers>=4 if role=='size' else len(set(re.findall(r'소재|혼용|제조|수입|보증|색상|치수',' '.join(block))))>=2
        if not evidence or bottom-top<40:continue
        if role in last and top<=last[role]+80:continue
        last[role]=top;result.append(dict(kind=role,rect=[0,top,width,bottom-top]))
    return result


def crop_url(source,rect,template=CROP_TEMPLATE):
    parsed=urlsplit(source)
    if parsed.scheme not in ('https','http') or not parsed.hostname or parsed.username or parsed.password:return ''
    values=dict(zip(('x','y','width','height'),rect));values['url']=quote(source,safe='')
    for key,value in values.items():template=template.replace('{'+key+'}',str(value))
    if '{' in template or len(template)>MAX_URL:return ''
    return template if urlsplit(template).scheme=='https' else ''

def public_url(raw,base):
    url=urljoin(base,raw);p=urlsplit(url)
    if p.scheme not in ('https','http') or not p.hostname or p.username or p.password:return ''
    return quote(p._replace(fragment='').geturl(),safe=':/?&=%+~,@;!-_')

def image_information(job,url,hint=''):
    """Cache evidence only; transient failures are retried on the next save."""
    path=job.dir/'information-images.json'
    try:data=json.loads(path.read_text('utf-8'))
    except (OSError,ValueError):data={}
    cache_key=hashlib.sha256(('chart-v2|'+url+'|'+hint).encode()).hexdigest()
    if cache_key in data:return data[cache_key]
    if not (kind(hint) and len(url)<=MAX_URL) and not crop_url(url,[0,0,1,1],job.brand.get('information_crop_template',CROP_TEMPLATE)):return []
    result=check_public_image(url,timeout=12,retries=0,max_bytes=64_000_000)
    if result.get('status')!='accessible':return []
    role=kind(hint);output=[];retry_later=False
    # A long composite may have a size label but also model shots. Preserve
    # dedicated, already bounded size crops and inspect other long images.
    if role and result.get('height',0)>2*result.get('width',0) and not re.search(r'[?&]ch=\d+',url):role=None
    if role and len(url)<=MAX_URL:
        output=[dict(kind=role,url=url,source=url)]
    else:
        try:
            with Image.open(io.BytesIO(result['data'])) as opened:
                if opened.width*opened.height>80_000_000 or getattr(opened,'is_animated',False):return []
                found=regions(ocr_lines(opened),opened.width,opened.height)
            for region in found:
                cropped=crop_url(url,region['rect'],job.brand.get('information_crop_template',CROP_TEMPLATE))
                if not cropped:continue
                checked=check_public_image(cropped,timeout=12,retries=1,max_bytes=10_000_000)
                if checked.get('status')=='unknown':retry_later=True
                # A server ignoring crop parameters would return the whole model sheet.
                if checked.get('status')=='accessible' and [checked['width'],checked['height']]==region['rect'][2:]:
                    output.append(dict(region,url=cropped,source=url))
        except (OSError,ValueError,subprocess.SubprocessError):return []
    if not retry_later:
        data[cache_key]=output;atomic_json(path,data)
    return output

def original_markup(item):
    markup=next((str(v or '') for h,v in item.get('raw',{}).items() if field_for(h)=='detail_page'),'')
    return markup or str((item.get('unmapped') or {}).get('shared_detail_html') or '')

def _phantom_sections(items,omit):
    """팬텀은 색상별 고시와 실측 자료를 수집 시 이미 검증해 HTML로 저장한다."""
    parts={'size':[],'notice':[]}
    # 같은 색상 사진마다 같은 HTML이 반복된다. 본문 사진은 갤러리에서만 가져온다.
    for markup in dict.fromkeys(original_markup(item) for item in items):
        if not markup:continue
        doc=BeautifulSoup(markup,'html.parser')
        heading=None
        for node in doc.find_all(['h2','h3','h4','table','img','p']):
            if node.find_parent('table'):continue
            if node.name in ('h2','h3','h4'):
                heading=kind(re.sub(r'\s+','',node.get_text()))
            elif node.name=='table':
                # 고시 안의 '사이즈정보 참고' 문구보다 크롤러가 붙인 제목을 우선한다.
                role=heading or kind(node.get_text(' ',strip=True))
                if role in parts:
                    table=table_markup(node)
                    if table:parts[role].append(table)
            elif heading=='size' and node.name=='img':
                url=public_url(node.get('src') or '','')
                if url and url not in omit and len(url)<=MAX_URL and '/size/' in urlsplit(url).path:
                    parts['size'].append('<img src="'+html.escape(url,quote=True)+'" alt="사이즈 측정 안내">')
            elif heading=='size' and node.name=='p' and node.get_text(strip=True)=='단위: cm':
                parts['size'].append('<p>단위: cm</p>')
    return ''.join('<section><h3>'+title+'</h3>'+''.join(dict.fromkeys(parts[role]))+'</section>'
                   for role,title in [('size','사이즈 정보'),('notice','상품정보고시')] if parts[role])

def sections(job,items,blocked=(),kept=(),*,lookups=None):
    roles={'size':'사이즈 정보','notice':'상품정보고시'}
    # Cache evidence only within this build. Never merge seller body markup.
    if lookups is None:lookups={}
    seen_sources=set()
    sources={}
    blocked=set(blocked)|{public_url(url,'') for url in blocked}
    kept=set(kept)|{public_url(url,'') for url in kept}
    if job.brand.get('id') in ('phantom_official','phantom_official_no_model'):
        return _phantom_sections(items,blocked|kept)
    texts={role:[] for role in roles}
    images={role:[] for role in (*roles,'diagram')}
    visited=set()
    def add_image(evidence):
        role=evidence['kind'];url=evidence['url']
        if role not in images or url in blocked or url in kept or url in images[role]:return
        if len(url)>MAX_URL and urlsplit(url).netloc:return
        if role=='diagram' and images[role]:return
        images[role].append(url)
    for item in items:
        if job.brand.get('image_mode')=='local':
            for evidence in local_information(job,item,blocked):
                add_image(evidence)
        base=next((str(v or '') for h,v in item.get('raw',{}).items() if field_for(h)=='product_url'),'')
        sources.setdefault((str(item.get('code') or '').strip().upper(),base),item)
        raw=original_markup(item)
        if not raw or (raw,base) in seen_sources:continue
        seen_sources.add((raw,base))
        doc=BeautifulSoup(raw,'html.parser');parsed=text_sections(raw)
        for role in texts:
            if role=='size' and texts[role]:continue
            for table in parsed[role]:
                if table not in texts[role]:texts[role].append(table)
        if all(images[role] for role in roles):continue
        for node in doc.select('img'):
            url=public_url(node.get('data-src') or node.get('src') or '',base)
            if not url or url in blocked or url in visited:continue
            visited.add(url)
            label=urlsplit(url).path+' '+str(node.get('alt') or '')+' '+str(node.get('title') or '')
            if url in kept or BANNER.search(label):continue
            # FILA provides measurements as tables. The original body URLs
            # are unpadded versions of the same photos, not chart candidates.
            if job.brand.get('id')=='fila_official':continue
            if job.brand.get('photo_review_detail_mode')=='linked_images' and not kind(label):continue
            key=('image',url,label)
            if key not in lookups:lookups[key]=image_information(job,url,label)
            for evidence in lookups[key]:add_image(evidence)
    missing=[role for role in texts if not images[role] and not texts[role]]
    if missing:
        for (code,base),item in sources.items():
            key=('product',code,base)
            if key not in lookups:lookups[key]=source_text_sections(job,item)
            native=lookups[key]
            for role in missing:
                for table in native.get(role,[]):
                    if table not in texts[role]:texts[role].append(table)
            if all(texts[role] for role in missing):break
    output=[]
    for role,title in roles.items():
        body=''.join('<img src="'+html.escape(url,quote=True)+'" alt="'+title+'" style="display:block;width:100%;height:auto;margin:0 auto">' for url in images[role]) or ''.join(texts[role])
        if role=='size':body=''.join('<img src="'+html.escape(url,quote=True)+'" alt="사이즈 측정 그림" style="display:block;width:100%;height:auto;margin:0 auto">' for url in images['diagram'])+body
        if body:output.append('<section><h3>'+title+'</h3>'+body+'</section>')
    return ''.join(output)

def local_composite(job,group,markup):
    """Export a single reviewed detail JPEG shared by every color of the SKU."""
    import local_images
    from PIL import ImageDraw,ImageFont
    digest=hashlib.sha256(markup.encode()).hexdigest()
    folder=job.dir/'images/review-details';folder.mkdir(parents=True,exist_ok=True)
    cache_file=folder/(digest+'.json')
    entry=dict(filename=local_images.token(group['code'])+'_detail.jpg')
    if cache_file.is_file():
        cached=json.loads(cache_file.read_text('utf-8'))
        if (job.dir/cached['asset_path']).is_file():return dict(entry,asset_path=cached['asset_path'])
    width=860;parts=[]
    for image in group['images']:
        source=image.get('asset_path')
        if not source:continue
        with Image.open(local_images.asset_path(job,source)) as opened:
            resized=opened.convert('RGB');resized=resized.resize((width,max(1,round(resized.height*width/resized.width))));parts.append(resized)
    doc=BeautifulSoup(markup,'html.parser')
    try:font=ImageFont.truetype('C:/Windows/Fonts/malgun.ttf',20)
    except OSError:font=ImageFont.load_default()
    for section in doc.select('section'):
        for image in section.select('img[src]'):
            from urllib.parse import parse_qs
            parsed=urlsplit(image['src'])
            if not parsed.netloc and parsed.path=='/api/jobs/'+job.id+'/image':
                data=local_images.asset_path(job,parse_qs(parsed.query).get('path',[''])[0]).read_bytes()
            else:
                result=check_public_image(image['src'],timeout=12,retries=0,max_bytes=20_000_000)
                if result.get('status')!='accessible':raise ValueError('사이즈/고시 원본 이미지 확인 실패: '+image['src'])
                data=result['data']
            with Image.open(io.BytesIO(data)) as opened:
                pic=opened.convert('RGB');parts.append(pic.resize((width,max(1,round(pic.height*width/pic.width)))))
        for table in section.select('table'):
            rows=[[cell.get_text(' ',strip=True) for cell in row.find_all(['th','td'],recursive=False)] for row in table.select('tr')]
            rows=[row for row in rows if row]
            if not rows:continue
            columns=max(len(row) for row in rows);cell_width=max(1,(width-40)//columns);draw=ImageDraw.Draw(Image.new('RGB',(1,1)));wrapped=[]
            for row in rows:
                cells=[]
                for text in row:
                    lines=['']
                    for char in text:
                        if draw.textlength(lines[-1]+char,font=font)>cell_width-20:lines.append(char)
                        else:lines[-1]+=char
                    cells.append(lines)
                wrapped.append((cells,max(len(lines) for lines in cells)*30+20))
            canvas=Image.new('RGB',(width,sum(height for _,height in wrapped)+40),'white');draw=ImageDraw.Draw(canvas);top=20
            for cells,height in wrapped:
                for index,lines in enumerate(cells):
                    left=20+index*cell_width;draw.rectangle((left,top,left+cell_width,top+height),outline='#b5b5b5')
                    draw.multiline_text((left+10,top+8),'\n'.join(lines),fill='#222222',font=font,spacing=8)
                top+=height
            parts.append(canvas)
    height=sum(part.height for part in parts)
    if not parts or height*width>60_000_000:raise ValueError('사진 제외 후 상세이미지 크기를 확인해주세요. 선택한 사진을 줄여주세요.')
    canvas=Image.new('RGB',(width,height),'white');top=0
    for part in parts:canvas.paste(part,(0,top));top+=part.height
    output=io.BytesIO();canvas.save(output,'JPEG',quality=90);data=output.getvalue()
    if len(data)>10_000_000:raise ValueError('재구성 상세이미지가 10MB를 초과합니다. 선택 사진을 줄여주세요.')
    relative='images/review-details/'+hashlib.sha256(data).hexdigest()+'.jpg';target=job.dir/relative
    if not target.is_file():target.write_bytes(data)
    atomic_json(cache_file,dict(asset_path=relative))
    return dict(entry,asset_path=relative)


def local_information(job,item,blocked=()):
    import local_images
    relative=(item.get('unmapped') or {}).get('detail_asset_path')
    if not relative:return []
    source=local_images.asset_path(job,relative);preview=local_images.preview_url(job,relative)
    if preview in blocked:return []
    index=job.dir/'images/review-information'/('chart-v2-'+source.stem+'.json')
    if index.is_file():return json.loads(index.read_text('utf-8'))
    output=[]
    try:
        with Image.open(source) as opened:
            # Local JPEGs keep only metadata supplied by the adapter. A bounded
            # size/notice section can be preserved without platform-specific OCR.
            hint=re.fullmatch(rb'hub:information-top=(\d{1,5})',opened.info.get('comment',b''))
            if hint and 0<int(hint[1])<opened.height-100:
                top=int(hint[1])
                found=[dict(kind='size',rect=(0,top,opened.width,opened.height-top))]
            else:
                found=regions(ocr_lines(opened),opened.width,opened.height)
            for region in found:
                x,y,w,h=region['rect'];cropped=opened.crop((x,y,x+w,y+h)).convert('RGB')
                buf=io.BytesIO();cropped.save(buf,'JPEG',quality=95);data=buf.getvalue()
                relative='images/review-information/'+hashlib.sha256(data).hexdigest()+'.jpg';target=job.dir/relative
                target.parent.mkdir(parents=True,exist_ok=True)
                if not target.is_file():target.write_bytes(data)
                output.append(dict(kind=region['kind'],url=local_images.preview_url(job,relative)))
    except (OSError,ValueError,subprocess.SubprocessError):return []
    atomic_json(index,output);return output


def source_text_sections(job,item):
    """Fetch only the already verified product URL, once per persisted job.

    This fallback reads factual information tables; it never refreshes prices,
    changes collected rows, or searches for a different product.
    """
    from urllib.request import Request,build_opener
    empty={'size':[],'notice':[]}
    if not re.fullmatch(r'[a-f0-9]{32}',str(getattr(job,'id',''))):return empty
    raw=item.get('raw',{});url=next((str(v or '') for h,v in raw.items() if field_for(h)=='product_url'),'')
    code=str(item.get('code') or next((v for h,v in raw.items() if field_for(h)=='product_code'),'')).strip().upper()
    parsed=urlsplit(url)
    if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password or not code:return empty
    key=hashlib.sha256((code+'|'+url).encode()).hexdigest();path=job.dir/'information-text.json'
    try:cache=json.loads(path.read_text('utf-8'))
    except (OSError,ValueError):cache={}
    if key in cache:return cache[key]
    try:
        request=Request(quote(url,safe=':/?&=%+~,@;!-_'),headers={'User-Agent':'Mozilla/5.0'})
        with build_opener().open(request,timeout=8) as response:
            final=urlsplit(response.geturl());body=response.read(6_000_001)
            if final.hostname!=parsed.hostname or len(body)>6_000_000:return empty
            if unquote(final.path).rstrip('/')!=unquote(parsed.path).rstrip('/'):return empty
            text=body.decode(response.headers.get_content_charset() or 'utf-8-sig',errors='replace')
        if not re.search(r'(?<![A-Z0-9])'+re.escape(code)+r'(?![A-Z0-9])',text.upper()):return empty
        result=text_sections(text)
        doc=BeautifulSoup(text,'html.parser')
        def visit(value,path_name=''):
            role='size' if re.search(r'(?:size.*(?:table|guide|lktb)|realsize)',path_name,re.I) else 'notice' if re.search(r'notice|ntfc|gosi|고시',path_name,re.I) else None
            if isinstance(value,str) and role and '<table' in value.lower():
                found=text_sections('<h3>'+('사이즈표' if role=='size' else '상품정보고시')+'</h3>'+value)
                for table in found[role]:
                    if table not in result[role]:result[role].append(table)
            elif isinstance(value,dict):
                if role:
                    label=next((value.get(k) for k in ('cdNm','label','title','name','noticeName') if isinstance(value.get(k),str)),None)
                    content=next((value.get(k) for k in ('ntfcCont','value','content','description','noticeValue') if isinstance(value.get(k),str)),None)
                    if label and content and meaningful(content):
                        markup='<table><tr><th>'+html.escape(label)+'</th><td>'+html.escape(BeautifulSoup(content,'html.parser').get_text(' ',strip=True))+'</td></tr></table>'
                        table=table_markup(BeautifulSoup(markup,'html.parser').table)
                        if table and table not in result[role]:result[role].append(table)
                for name,child in value.items():visit(child,path_name+'/'+name)
            elif isinstance(value,list):
                for child in value:visit(child,path_name)
        for script in doc.select('script[type="application/json"],script#__NEXT_DATA__'):
            try:visit(json.loads(script.get_text()))
            except (ValueError,TypeError):pass
        cache[key]=result;atomic_json(path,cache);return result
    except (OSError,ValueError):return empty
