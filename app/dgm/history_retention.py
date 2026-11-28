"""Small independent reports and opt-in, archive-before-retire retention.

Only immutable app snapshots are read. Never inspect the live captured paths.
Every report is checksummed and read back before a catalog can retire its source.
"""
from __future__ import annotations
from collections import defaultdict
from datetime import datetime,timedelta,timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import threading
import uuid
from zoneinfo import ZoneInfo

from .columnar_store import atomic_json,read_json,safe_path,sha256,utc_now,alive,HistoryQuotaError
from .snapshot_scope import capture_time
from .platform_ops import ProcessCancelled

DEFAULT_POLICY={'enabled':False,'recent':5,'days':30,'large_gb':10,'report_days':365,'report_mb':50}
REPORT_VERSION=1
TZ=ZoneInfo('Asia/Ho_Chi_Minh')


def policy(value=None):
    result={**DEFAULT_POLICY,**(value or {})}
    if not isinstance(result['enabled'],bool):raise ValueError('Bật chính sách phải là Có/Không')
    for key,maximum in (('recent',1000),('days',3650),('large_gb',100000),('report_days',36500),('report_mb',1024)):
        if type(result[key]) is not int or not 1<=result[key]<=maximum:raise ValueError('Chính sách không hợp lệ: '+key)
    return result


def scope_key(scan):
    scope=scan.get('scope') or {}
    norm=lambda key:sorted(str(x).replace('/','\\').rstrip('\\').casefold() for x in scope.get(key) or [])
    value=[norm('roots'),norm('excludes'),norm('implicit_excludes'),bool(scope.get('strict_browsers')),
           sorted((str(k).casefold(),str(v).casefold()) for k,v in (scan.get('volume_map') or {}).items())]
    return hashlib.sha256(json.dumps(value,ensure_ascii=False).encode()).hexdigest()


def scan_ref(scan):
    keys=('id','started','finished','profile','engine','app_version','scope','volume_map','mft','identity_kind','sha256','bytes',
          'summary','status','path_key_version','columnar_version','volume_snapshots','overview')
    value={k:scan[k] for k in keys if k in scan}
    coverage=scan.get('coverage') or {}
    value['coverage']={k:coverage[k] for k in ('source','version','covered_roots','unknown_roots') if k in coverage}
    return value


def windows_used(scan):
    from .disk_measurements import reconcile
    rows=reconcile(scan)
    # Whole-volume measurements must not be attributed to a folder-only scope.
    if not rows or not all(r.get('valid') and r.get('whole_volume') for r in rows):return None
    if len(rows)!=(len((scan.get('scope') or {}).get('roots') or [])):return None
    return sum(r['used'] for r in rows)


def report_directory(repo):
    path=safe_path(repo.root/'reports',beneath=repo.root);path.mkdir(exist_ok=True)
    return path


def report_index(repo):
    path=repo.root/'reports/index.json'
    rows=read_json(path,[]) if path.exists() else []
    if not isinstance(rows,list):raise ValueError('Danh mục báo cáo JSON không hợp lệ')
    return rows


def _report_path(repo,record):
    name=record.get('file','')
    if name!=f"scan-{int(record['newer'])}.json.gz":raise ValueError('Tên báo cáo không hợp lệ')
    return safe_path(report_directory(repo)/name,beneath=repo.root)


def read_report(repo,record):
    path=_report_path(repo,record)
    if path.stat().st_size!=record['bytes'] or sha256(path)!=record['sha256']:
        raise ValueError('Báo cáo JSON không khớp checksum; giữ snapshot đầy đủ')
    with gzip.open(path,'rb') as stream:raw=stream.read(4*1024*1024+1)
    if len(raw)>4*1024*1024:raise ValueError('Báo cáo JSON vượt kích thước an toàn')
    value=json.loads(raw)
    if value.get('format')!='dgm-report-1' or value['newer']['id']!=record['newer']:
        raise ValueError('Báo cáo JSON không đúng mốc')
    return value


def _activity(query):
    """Group stable identities, so hardlink aliases and renames do not inflate churn."""
    a,b=query.old,query.new
    if not a:return None
    s=query.summary()
    if not s.get('scope_compatible') or query.volume_assumptions:return None
    if a.get('identity_kind')!=b.get('identity_kind'):return None
    for scan in (a,b):
        if scan['summary'].get('allocated') is None:return None
    if any(s.get('unknown_'+g+'_disk_files',0) for g in ('common','private')):return None
    db=query.session.db
    if db.execute("SELECT COUNT(*) FROM (SELECT identity,created FROM old_source WHERE kind='file' UNION ALL SELECT identity,created FROM new_source WHERE kind='file') WHERE identity IS NULL OR identity='' OR created IS NULL ").fetchone()[0]:return None
    # File numbers can be recycled after deletion. Creation time distinguishes
    # a replacement from a true rename/hardlink to the same captured file.
    key="split_part(path_key,'|',1)||'|'||identity||'|'||created::VARCHAR"
    return int(db.execute(f'''WITH a AS (SELECT {key} k,SUM(allocated)::HUGEINT n FROM old_source WHERE kind='file' GROUP BY 1),
        b AS (SELECT {key} k,SUM(allocated)::HUGEINT n FROM new_source WHERE kind='file' GROUP BY 1)
        SELECT coalesce(SUM(abs(coalesce(b.n,0)-coalesce(a.n,0))),0) FROM a FULL JOIN b USING(k)''').fetchone()[0])


def create_report(repo,new,old=None,*,stop=None):
    from .columnar_compare import Comparison
    stop=stop or threading.Event()
    if stop.is_set():raise ProcessCancelled('Đã dừng lưu báo cáo; chưa thu gọn mốc')
    with Comparison(new['id'],old['id'] if old else None,repository=repo,stop=stop) as query:
        summary=dict(query.summary());summary['older']=scan_ref(old) if old else None;summary['newer']=scan_ref(new)
        highlights=query.folder_highlights(measure='auto',stop=stop)
        activity=_activity(query)
    before=windows_used(old) if old else None;after=windows_used(new)
    same=bool(old and scope_key(old)==scope_key(new))
    delta=after-before if same and before is not None and after is not None else None
    return {'format':'dgm-report-1','report_version':REPORT_VERSION,'created':utc_now(),
            'older':scan_ref(old) if old else None,'newer':scan_ref(new),'summary':summary,'highlights':highlights,
            'scope_key':scope_key(new),'windows_used':after,'windows_delta':delta,'activity_bytes':activity,
            'assessment':'baseline' if not old else 'known' if activity is not None else 'partial' if delta is not None else 'unknown',
            'interval_seconds':(capture_time(new)-capture_time(old)).total_seconds() if old else None,
            'note':'Báo cáo cố định của hai mốc. Không chứa nội dung file; không thể tải thêm chi tiết sau khi bỏ Parquet.'}


def save_report(repo,value,settings):
    directory=report_directory(repo);ident=int(value['newer']['id']);target=directory/f'scan-{ident}.json.gz'
    raw=json.dumps(value,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf-8')
    if len(raw)>4*1024*1024:raise ValueError('Báo cáo quá lớn; giữ nguyên snapshot')
    packed=gzip.compress(raw,compresslevel=6,mtime=0)
    temporary=safe_path(target.with_name(target.name+'.'+uuid.uuid4().hex+'.part'),beneath=repo.root)
    record={'newer':ident,'older':value['older']['id'] if value['older'] else None,
            'started':value['newer']['started'],'profile':value['newer']['profile'],
            'scope_key':value['scope_key'],'windows_used':value['windows_used'],'windows_delta':value['windows_delta'],
            'activity_bytes':value['activity_bytes'],'assessment':value['assessment'],
            'interval_seconds':value['interval_seconds'],
            'file':target.name,'bytes':len(packed),'sha256':hashlib.sha256(packed).hexdigest()}
    try:
        with temporary.open('xb') as stream:stream.write(packed);stream.flush();os.fsync(stream.fileno())
        if gzip.decompress(temporary.read_bytes())!=raw:raise ValueError('Kiểm chứng báo cáo thất bại')
        with repo.locked():
            rows=report_index(repo)
            existing=next((r for r in rows if r['newer']==ident),None)
            if existing:
                read_report(repo,existing);return existing
            # Account for the index too; exceeding the report quota never removes history.
            next_rows=[*rows,record]
            actual=sum(safe_path(p,beneath=directory).stat().st_size for p in directory.glob('scan-*.json.gz'))
            total=actual+record['bytes']+len(json.dumps(next_rows).encode())
            if total>settings['report_mb']*1024**2:raise HistoryQuotaError('Báo cáo JSON đạt hạn mức; xem và dọn báo cáo cũ trước. Chưa bỏ Parquet.')
            temporary.replace(target)
            try:
                read_report(repo,record)
                atomic_json(directory/'index.json',next_rows)
            except BaseException:target.unlink(missing_ok=True);raise
    finally:temporary.unlink(missing_ok=True)
    return record


def ensure_reports(repo,*,stop=None,notify=None):
    settings=policy(getattr(repo,'history_policy',None));stop=stop or threading.Event();notify=notify or (lambda *a:None)
    # Expired independent reports cannot prevent creation of a new bounded report.
    expire_reports(repo,settings=settings)
    scans=sorted(repo.list(),key=lambda s:(capture_time(s),s['id']));known={r['newer']:r for r in report_index(repo)}
    previous={};created=0
    for i,scan in enumerate(scans):
        if stop.is_set():raise ProcessCancelled('Đã dừng lưu báo cáo; chưa thu gọn mốc')
        key=scope_key(scan)
        if scan['id'] not in known:
            notify('info',{'message':f'Lưu báo cáo JSON {i+1}/{len(scans)} · mốc #{scan["id"]}; chưa xóa Parquet'})
            value=create_report(repo,scan,previous.get(key),stop=stop)
            known[scan['id']]=save_report(repo,value,settings);created+=1
        else:read_report(repo,known[scan['id']])
        previous[key]=scan
    return created


def retention_plan(repo,*,now=None):
    settings=policy(getattr(repo,'history_policy',None));now=now or datetime.now(timezone.utc)
    cutoff=now-timedelta(days=settings['days']);scans=repo.list();live={s['id']:s for s in scans}
    reports=report_index(repo);lookup={r['newer']:r for r in reports};reasons=defaultdict(set)
    eligible=sorted((s for s in scans if capture_time(s)>=cutoff),key=lambda s:(capture_time(s),s['id']),reverse=True)
    for scan in eligible[:settings['recent']]:reasons[scan['id']].add('5 mốc gần nhất' if settings['recent']==5 else 'Mốc gần nhất')
    days=defaultdict(list)
    for r in reports:
        moment=capture_time(r)
        days[(r['scope_key'],moment.astimezone(TZ).date())].append(r)
    threshold=settings['large_gb']*1024**3
    for (_,day),rows in days.items():
        rows.sort(key=lambda r:(capture_time(r),r['newer']))
        values=[r for r in rows if r.get('windows_used') is not None]
        baseline=lookup.get(rows[0].get('older'))
        measured=([baseline] if baseline and baseline.get('windows_used') is not None else [])+values
        peak=max((r['windows_used'] for r in measured),default=0)-min((r['windows_used'] for r in measured),default=0)
        activity=sum(r.get('activity_bytes') or 0 for r in rows)
        important=peak>threshold or activity>threshold or any(abs(r.get('windows_delta') or 0)>threshold for r in rows)
        if not important:continue
        keep={rows[0].get('older'),rows[-1]['newer']}
        if measured:
            keep.update((max(measured,key=lambda r:r['windows_used'])['newer'],min(measured,key=lambda r:r['windows_used'])['newer']))
        for ident in keep:
            if ident in live and capture_time(live[ident])>=cutoff:reasons[ident].add(f'Biến động > {settings["large_gb"]} GB · {day}')
    for scan in eligible:
        r=lookup.get(scan['id'])
        if not r or r.get('assessment') in ('unknown','partial'):reasons[scan['id']].add('Chưa đủ bằng chứng tăng + giảm; giữ trong hạn ngày')
    # Active readers are a temporary exception to age expiry; never break an open comparison.
    for lease in repo.work.glob('session-*/owner.json'):
        value=read_json(lease,{})
        if alive(value.get('owner',{})):
            for ident in value.get('scans',[]):reasons[ident].add('Đang được đọc; chưa thu gọn')
    candidates=[{'id':s['id'],'started':s['started'],'bytes':s['bytes'],
                 'reason':'Quá 30 ngày' if capture_time(s)<cutoff else 'Ngoài nhóm giữ gần nhất / biến động lớn'}
                for s in scans if not reasons[s['id']]]
    return {'policy':settings,'catalog_signature':hashlib.sha256(json.dumps(sorted((s['id'],s['sha256']) for s in scans)).encode()).hexdigest(),
            'candidates':candidates,'reclaim_bytes':sum(s['bytes'] for s in candidates),
            'kept':[{'id':s['id'],'reasons':sorted(reasons[s['id']])} for s in scans if reasons[s['id']]],
            'history_bytes':sum(s['bytes'] for s in scans),'report_count':len(reports),
            'report_bytes':sum(r['bytes'] for r in reports),'warning':'JSON chỉ giữ báo cáo; bỏ Parquet sẽ mất khả năng tải thêm file của mốc đó.'}


def apply_retention(repo,*,stop=None,notify=None,expected=None):
    settings=policy(getattr(repo,'history_policy',None))
    if not settings['enabled']:return {'disabled':True,'retired':[],'removed_bytes':0}
    ensure_reports(repo,stop=stop,notify=notify)
    plan=retention_plan(repo)
    if stop is not None and stop.is_set():raise ProcessCancelled('Đã dừng; chưa bỏ Parquet')
    removed=0;pending=[];reports={r['newer']:r for r in report_index(repo)}
    with repo.locked():
        current=repo.catalog();signature=hashlib.sha256(json.dumps(sorted((s['id'],s['sha256']) for s in current['scans'])).encode()).hexdigest()
        if signature!=plan['catalog_signature']:raise RuntimeError('Lịch sử vừa đổi; xem lại kế hoạch thu gọn')
        # Recompute live leases under the publication lock.
        final=retention_plan(repo);wanted={r['id'] for r in final['candidates']}
        if expected is not None and (expected.get('catalog_signature')!=signature or expected.get('policy')!=settings or
                {r['id'] for r in expected.get('candidates',[])}!=wanted):
            raise ValueError('Kế hoạch/thời hạn/phiên đang đọc đã đổi; xem trước và duyệt lại. Chưa bỏ Parquet.')
        retired=[s for s in current['scans'] if s['id'] in wanted]
        for s in retired:
            if s['id'] not in reports:raise ValueError('Thiếu báo cáo, giữ Parquet')
            verified=read_report(repo,reports[s['id']])
            if verified['newer'].get('sha256')!=s['sha256']:
                raise ValueError('Báo cáo không thuộc đúng snapshot; giữ Parquet')
        current['scans']=[s for s in current['scans'] if s['id'] not in wanted]
        # Retired references are journaled atomically before file removal, so crashes are recoverable.
        current['retired_snapshots']=current.get('retired_snapshots',[])+[
            {k:s[k] for k in ('id','file','sha256','bytes')} for s in retired]
        atomic_json(repo.catalog_path,current)
        for row in list(current.get('retired_snapshots',[])):
            record=reports.get(row['id'])
            if not record:continue
            read_report(repo,record)
            path=repo.path(row)
            try:
                if path.exists():
                    if path.stat().st_size!=row['bytes'] or sha256(path)!=row['sha256']:
                        pending.append(row['id']);continue
                    path.unlink();removed+=row['bytes']
                current['retired_snapshots'].remove(row)
            except OSError:pending.append(row['id'])
        atomic_json(repo.catalog_path,current)
    expire_reports(repo,settings=settings)
    return {'retired':sorted(wanted),'removed_bytes':removed,'pending':pending,'plan':plan}


def listing(repo):
    live={r['id'] for r in repo.list()}
    return [dict(r,detail_available=r['newer'] in live and (r['older'] is None or r['older'] in live))
            for r in sorted(report_index(repo),key=lambda r:capture_time(r),reverse=True)]


def expire_reports(repo,*,settings=None,now=None):
    settings=settings or policy(getattr(repo,'history_policy',None))
    cutoff=(now or datetime.now(timezone.utc))-timedelta(days=settings['report_days'])
    with repo.locked():
        cat=repo.catalog();protected={s['id'] for s in cat['scans']+cat.get('retired_snapshots',[])}
        rows=report_index(repo);expired=[r for r in rows if capture_time(r)<cutoff and r['newer'] not in protected]
        kept=[r for r in rows if r not in expired]
        atomic_json(report_directory(repo)/'index.json',kept)
        for r in expired:
            try:_report_path(repo,r).unlink(missing_ok=True)
            except OSError:pass
    return len(expired)


def delete_reports(repo,identifiers):
    wanted={int(x) for x in identifiers}
    with repo.locked():
        rows=report_index(repo);selected=[r for r in rows if r['newer'] in wanted]
        if {r['newer'] for r in selected}!=wanted:raise ValueError('Có báo cáo không tồn tại; chưa xóa gì')
        pending={r['id'] for r in repo.catalog().get('retired_snapshots',[])}
        if pending&wanted:raise ValueError('Báo cáo đang bảo vệ thu gọn chưa hoàn tất; chưa xóa')
        atomic_json(report_directory(repo)/'index.json',[r for r in rows if r['newer'] not in wanted])
        removed=0;failed=[]
        for r in selected:
            try:
                p=_report_path(repo,r);amount=p.stat().st_size;p.unlink();removed+=amount
            except OSError:failed.append(r['newer'])
    return {'deleted':sorted(wanted),'removed_bytes':removed,'pending_files':failed,'snapshots_preserved':True}
