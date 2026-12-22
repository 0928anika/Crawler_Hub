"""Reversible bulk review before or after color mapping. Never edit raw results."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import shutil
import color_mapping as mapping
from storage import atomic_json
from photo_thumbnails import preview_url
import automatic_photo_review
from schema import field_for,urls,slots


def enabled(job):
    selected=getattr(job,'selected',())
    return isinstance(selected,(list,tuple,set,frozenset)) and any(field in selected for field in ('main_image','additional_images','detail_page'))


def requires_five_extras(job):
    return enabled(job) or bool(job.brand.get('photo_exclusion'))


def five_slots(values,fallback=''):
    values=[str(value).strip() for value in (values if isinstance(values,(list,tuple)) else str(values or '').split(',')) if str(value).strip()][:5]
    if not values and fallback:values=[str(fallback)]
    while values and len(values)<5:values.append(values[-1])
    return values


def limit_row(job,headers,row):
    """Final export guard, including old automatic rows before a review save."""
    output=list(row)
    if not requires_five_extras(job) or 'additional_images' not in job.selected:return output
    main_index=next((n for n,h in enumerate(headers[:len(row)]) if field_for(h)=='main_image'),None)
    main=row[main_index] if main_index is not None else ''
    for index,header in enumerate(headers[:len(row)]):
        if field_for(header)!='additional_images':continue
        values=[v.strip() for v in str(row[index] or '').replace('\n',',').split(',') if v.strip()]
        if not main and main_index is not None and 'main_image' in job.selected and values:
            main=output[main_index]=values.pop(0)
        output[index]=','.join(five_slots(values,main))
    return output


def limit_sheet(job,sheet):
    if not requires_five_extras(job) or not sheet:return sheet
    return [list(sheet[0])]+[limit_row(job,sheet[0],row) for row in sheet[1:]]


def limit_items(job,items):
    """Keep previews and raw export values aligned without mutating originals.

    Cached rows can have been built under the former nine-slot policy. Update
    their image metadata directly; do not format full detail HTML a second time.
    """
    if not requires_five_extras(job) or 'additional_images' not in job.selected:return items
    result=[]
    for item in items:
        if item.get('unmapped'):
            result.append(item);continue
        raw=item.get('raw',{});headers=list(raw)
        updated=dict(zip(headers,limit_row(job,headers,[raw[header] for header in headers])))
        labels=[header for header in headers if field_for(header)=='additional_images']
        if not labels:
            result.append(item);continue
        record=dict(item,raw=updated,normalized=dict(item.get('normalized',{})),fields=dict(item.get('fields',{})))
        if not item.get('main_images') and 'main_image' in job.selected and job.brand.get('image_mode')!='local':
            for label,value in updated.items():
                if field_for(label)=='main_image' and value:
                    record['fields'][label]=record['normalized']['main_image']=value
                    record['main_images']=urls(value)
        text=updated[labels[0]]
        for label in labels:record['fields'][label]=updated[label]
        if text:record['normalized']['additional_images']=text
        else:record['normalized'].pop('additional_images',None)
        names=five_slots(text)
        if job.brand.get('image_mode','url')=='local':
            previews=five_slots(item.get('additional_images',[]),next(iter(item.get('main_images',[])),''))
        else:previews=urls(text)
        record.update(additional_images=previews,additional_slots=slots(previews),images=list(record.get('main_images',[]))+previews,
                      unique_additional=len(set(names)),duplicate_count=len(names)-len(set(names)))
        if any('filename' in slot for slot in item.get('additional_slots',[])):
            for slot,name in zip(record['additional_slots'],names):slot['filename']=name
        result.append(record)
    return result


def photo_key(group,image):
    return group['id']+':'+image['id']


def base_view(job,state=None):
    state=deepcopy(mapping.read_state(job) if state is None else state)
    state.pop('photo_review_confirmed',None)
    state.pop('photo_excluded',None)
    state['photo_catalog']=True
    return mapping.snapshot(job,groups=mapping.source_groups(job),state=state)


def gallery(job):
    if not enabled(job):raise ValueError('사진 제외를 지원하지 않는 작업입니다.')
    if automatic_photo_review.enabled(job) and ('detail_page' in job.selected or job.brand.get('id')=='fila_official'):automatic_photo_review.prepare_detail_photos(job,mapping.successful_items(job))
    state=mapping.read_state(job);view=base_view(job,state)
    draft=state.get('photo_review_draft')
    explicit=set(draft.get('excluded_ids',[]) if isinstance(draft,dict) else state.get('photo_excluded',[]));photos=[];previews={}
    for group in view['groups']:
        colors={c['id']:c for c in group['colors']}
        for image in group['images']:
            original=[cid for cid in image.get('preassigned_color_ids',[image.get('preassigned_color_id')]) if cid in colors]
            assigned=image.get('assigned_colors',[])
            ids=assigned or original
            pid=photo_key(group,image)
            unselected=not assigned and bool(original) and not state.get('photo_review_confirmed') and not isinstance(draft,dict)
            if automatic_photo_review.enabled(job) and image.get('source_detail'):unselected=False
            excluded=pid in explicit or unselected
            thumbnail=previews.setdefault(image['url'],preview_url(job,pid))
            photos.append(dict(id=pid,url=image['url'],thumbnail_url=thumbnail,code=group['code'],name=group['name'],colors=' · '.join(colors[c]['label'] for c in ids),excluded=excluded,mapped=bool(ids)))
    return dict(revision=state.get('revision',0),photos=photos,products=len(view['groups']),finalized=bool(state.get('photo_review_confirmed') and not isinstance(draft,dict)),draft=isinstance(draft,dict),excluded_tasks=len(view['excluded_tasks']))


@contextmanager
def _save_session(job):
    # 다른 창의 저장이나 조회가 끝나지 않아도 선택 화면을 계속 잠그지 않는다.
    if not job.save_lock.acquire(timeout=10):
        raise ValueError('다른 저장 작업이 진행 중입니다. 완료 후 다시 저장하세요.')
    def report(message):
        job._photo_save_progress=message
    try:
        report('작업 데이터 사용 대기 중')
        if not job.data_lock.acquire(timeout=10):
            raise ValueError('다른 작업이 데이터를 사용 중입니다. 잠시 후 다시 저장하세요.')
        try:
            report('제외할 사진 확인 중')
            yield report
        finally:
            job.data_lock.release()
    finally:
        job._photo_save_progress=None
        job.save_lock.release()


def save(job,data):
    if not enabled(job):raise ValueError('사진 제외를 지원하지 않는 작업입니다.')
    if job.state in ('running','pausing','paused','stopping','saving'):raise ValueError('수집 완료 후 사진을 제외하세요.')
    excluded=data.get('excluded_ids')
    if not isinstance(excluded,list) or not all(isinstance(i,str) for i in excluded):raise ValueError('제외 사진 목록이 올바르지 않습니다.')
    with _save_session(job) as report:
        previous=mapping.read_state(job)
        if data.get('expected_revision')!=previous.get('revision',0):raise ValueError('다른 창에서 변경되었습니다. 사진 제외 화면을 다시 열어주세요.')
        view=base_view(job,previous)
        excluded_set=set(excluded)
        valid={photo_key(g,i) for g in view['groups'] for i in g['images']}
        if set(excluded)-valid:raise ValueError('현재 수집 결과에 없는 사진입니다. 화면을 다시 열어주세요.')
        if not valid:raise ValueError('검수할 수집 사진이 없습니다.')
        state=deepcopy(previous)
        if data.get('draft'):
            state.update(photo_review_draft=dict(excluded_ids=sorted(excluded_set)),revision=previous.get('revision',0)+1)
            backup=job.dir/'photo-review-backups'/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
            backup.mkdir(parents=True,exist_ok=False)
            source=job.dir/'color_mapping.json'
            if source.is_file():shutil.copy2(source,backup/source.name)
            atomic_json(job.dir/'color_mapping.json',state)
            try:job.checkpoint()
            except Exception:
                atomic_json(job.dir/'color_mapping.json',previous);raise
            return dict(revision=state['revision'],draft=True,kept=len(valid)-len(excluded_set),excluded=len(excluded_set))
        state.pop('photo_review_draft',None)
        # '저장 후 색상 매핑'은 제외 목록만 확정한다. 최종 엑셀은 매핑 완료 시 만든다.
        map_next=data.get('map_next') is True and mapping.needs_color_mapping(job,view)
        report('색상별 사진 정리 중')
        state.update(photo_excluded=sorted(excluded_set),photo_review_confirmed=True,revision=previous.get('revision',0)+1,finalized=not map_next,fingerprint=view['fingerprint'])
        new_view=mapping.snapshot(job,groups=mapping.source_groups(job),state=state)
        # Applying a filter is not a color confirmation. Keep the working
        # palette and all saved per-color selections untouched, even on restore.
        # Older saves did not record which action completed the mapping.
        state['color_finalized']=previous.get('color_finalized',bool(previous.get('finalized') and not previous.get('photo_review_confirmed')))
        for source,group in zip(view['groups'],new_view['groups']):
            if group['photo_only']:continue
            if not group['images'] and not source['complete']:
                raise ValueError(group['code']+'의 사진을 한 장 이상 남겨주세요.')
            if state['color_finalized'] and previous.get('finalized'):
                for color in source['colors']:
                    cid=color['id']
                    if mapping.local_images.ordered_images(source,cid) and not mapping.local_images.ordered_images(group,cid):
                        raise ValueError(group['code']+' '+color['label']+'에 연결된 사진을 한 장 이상 남겨주세요.')
                if source.get('detail',{}).get('confirmed') and not group.get('detail',{}).get('confirmed'):
                    raise ValueError(group['code']+'의 상세페이지 사진을 한 장 이상 남겨주세요.')
        state['finalized']=new_view['finalized']
        rows=None
        if new_view['finalized']:
            def building(index,code):
                report(f'상세페이지 구성 중 · {index}/{len(new_view["groups"])} · {code}')
            rows=mapping.final_items(job,new_view,on_group=building,rebuilding=True)
            if mapping.local_images.enabled(job):
                state['file_export']=mapping.local_images.prepare_export(job,new_view,state['revision'])
        backup=job.dir/'photo-review-backups'/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        backup.mkdir(parents=True,exist_ok=False)
        report('사진 제외 목록 저장 중')
        for name in (('color_mapping.json',) if map_next else ('color_mapping.json','result.xlsx')):
            source=job.dir/name
            if source.is_file():shutil.copy2(source,backup/name)
        atomic_json(job.dir/'color_mapping.json',state)
        # The validated output belongs to this exact durable mapping revision.
        # Reuse it for workbook export, summary and review instead of rebuilding.
        stamp=mapping.view_stamp(job)
        if stamp is not None:
            job._mapping_view_cache=(stamp,new_view)
            if rows is not None and not mapping.local_images.enabled(job):job._mapping_result_cache=(stamp,rows)
        try:
            if not map_next:
                report('결과 엑셀 저장 중')
                job.save()
            report('작업 기록 저장 중')
            job.checkpoint()
        except Exception:
            atomic_json(job.dir/'color_mapping.json',previous)
            original=backup/'result.xlsx'
            if original.is_file():shutil.copy2(original,job.dir/'result.xlsx')
            raise
        return dict(revision=state['revision'],finalized=state['finalized'],kept=len(valid)-len(set(excluded)),excluded=len(set(excluded)),rows=len(rows or []),backup=str(backup))


def rebuild_detail(job,group,color,images,items,*,lookups=None):
    """Reconstruct all three image roles from one saved exclusion decision."""
    import html
    import detail_information
    if group.get('detail'):
        by_id={i['id']:i for i in group['images']}
        images=[by_id[i] for i in group['detail']['selected'] if i in by_id]
    chosen=list(dict.fromkeys(image['url'] for image in images))
    blocked=set(group.get('excluded_urls',()))|{image['url'] for image in group['images'] if image['url'] not in chosen}
    relevant=[]
    for item in items:
        info=item.get('unmapped') or {}
        palette=info.get('colors') or ([automatic_photo_review.palette(item)] if not info else [])
        if any(c and mapping.same_color(c,color) for c in palette):relevant.append(item)
    if not relevant:relevant=items
    if job.brand.get('photo_review_detail_mode') == 'linked_images':
        # Each product photo has the same URL in the gallery and original HTML.
        # Filter a fresh copy so restoration also restores the exact section order.
        from bs4 import BeautifulSoup
        original = automatic_photo_review.original_detail(relevant[0])
        if not blocked:
            return original
        doc = BeautifulSoup(original, 'html.parser')
        for node in doc.select('img[src]'):
            if node['src'] in blocked:
                node.decompose()
        return str(doc)
    tail=detail_information.sections(job,relevant,blocked,chosen,lookups=lookups)
    return '<div style="width:100%;max-width:860px;margin:0 auto;text-align:center">'+''.join('<img src="'+html.escape(url,quote=True)+'" alt="상품 사진" style="display:block;width:100%;height:auto;margin:0 auto">' for url in chosen)+tail+'</div>'


def local_detail_entry(job,group,color,images,items):
    import detail_information
    return detail_information.local_composite(job,group,color,images,rebuild_detail(job,group,color,images,items))
