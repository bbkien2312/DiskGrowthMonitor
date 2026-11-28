"""All records/quotas are synthetic; never open real app history or live C: files."""
from datetime import datetime,timedelta,timezone
import json
import threading

import pytest
from typer.testing import CliRunner

from dgm.columnar_ingest import metadata_for,import_entries
from dgm.columnar_store import Repository,HistoryQuotaError,MemorySession
from dgm.history_retention import (policy,ensure_reports,retention_plan,apply_retention,listing,read_report,
                                   create_report,windows_used)
from dgm import config,schedule
from dgm.platform_ops import ScanBusyError
from test_columnar_core import entry

G=1024**3


def snapshot(repo,ago=0,used=30*G,files=None,when=None):
    when=when or datetime.now(timezone.utc)-timedelta(days=ago)
    meta=metadata_for(['C:\\'],started=when.isoformat(),engine='wiztree',profile='fixture',mft=True,
        volume_map={'c:':'volume-A'},volume_snapshots=[{'root':'C:\\','capacity':200*G,'used':used,'free':200*G-used}])
    meta['coverage']={'source':'filesystem','covered_roots':['C:\\'],'unknown_roots':[],'error_regions':[]}
    return import_entries(files or [entry('C:\\data\\a',100,100,identity='A')],meta,repository=repo)


def repo_at(tmp_path,**options):
    repo=Repository(tmp_path/'repo',**options);repo.history_policy=policy({'enabled':True})
    return repo


def test_five_latest_age_expiry_and_json_survive_retirement(tmp_path):
    repo=repo_at(tmp_path)
    for ago in (45,9,8,7,6,5,4):snapshot(repo,ago)
    ensure_reports(repo);plan=retention_plan(repo)
    assert len(plan['kept'])==5 and {x['id'] for x in plan['candidates']}=={1,2}
    retired=apply_retention(repo)
    assert retired['retired']==[1,2] and len(repo.list())==5
    rows=listing(repo);assert len(rows)==7 and not next(r for r in rows if r['newer']==1)['detail_available']
    old=read_report(repo,next(r for r in rows if r['newer']==2))
    assert old['older']['id']==1 and old['newer']['id']==2 and old['summary']['partition_valid']
    assert not list(repo.work.iterdir())


def test_large_daily_peak_does_not_cancel_out(tmp_path):
    repo=repo_at(tmp_path);day=datetime.now(timezone.utc)-timedelta(days=8)
    a=snapshot(repo,when=day,used=30*G)
    b=snapshot(repo,when=day+timedelta(minutes=10),used=43*G)
    c=snapshot(repo,when=day+timedelta(minutes=20),used=30*G)
    for ago in (5,4,3,2,1):snapshot(repo,ago)
    ensure_reports(repo);plan=retention_plan(repo);kept={r['id'] for r in plan['kept']}
    assert {a['id'],b['id'],c['id']}<=kept
    assert all(any('Biến động' in reason for reason in r['reasons']) for r in plan['kept'] if r['id'] in (a['id'],b['id'],c['id']))


def test_whole_volume_not_folder_usage_and_strict_threshold(tmp_path):
    repo=repo_at(tmp_path);a=snapshot(repo,ago=2,used=30*G);b=snapshot(repo,ago=1,used=40*G)
    assert windows_used(a)==30*G
    report=create_report(repo,b,a);assert report['windows_delta']==10*G
    folder=dict(a,scope={**a['scope'],'roots':['C:\\data']})
    assert windows_used(folder) is None
    repo.history_policy=policy({'enabled':True,'recent':1})
    ensure_reports(repo);assert a['id'] in {r['id'] for r in retention_plan(repo)['candidates']}


def test_activity_counts_real_changes_but_not_rename_or_hardlink(tmp_path):
    repo=repo_at(tmp_path)
    a=snapshot(repo,ago=3,files=[entry('C:\\data\\a',8*G,8*G,identity='A')])
    b=snapshot(repo,ago=2,files=[entry('C:\\data\\b',7*G,7*G,identity='B')])
    assert create_report(repo,b,a)['activity_bytes']==15*G
    c=snapshot(repo,ago=1,files=[entry('C:\\renamed\\b',7*G,7*G,identity='B'),entry('C:\\alias\\b',7*G,7*G,identity='B')])
    assert create_report(repo,c,b)['activity_bytes']==0


def test_recycled_identity_is_not_a_rename_and_unknown_churn_is_protected(tmp_path):
    repo=repo_at(tmp_path)
    a=snapshot(repo,ago=8,files=[entry('C:\\data\\a',8*G,8*G,identity='A')])
    replacement=entry('C:\\data\\b',8*G,8*G,identity='A');replacement['created']+=100
    b=snapshot(repo,ago=7,files=[replacement])
    assert create_report(repo,b,a)['activity_bytes']==16*G
    c=snapshot(repo,ago=6,files=[entry('C:\\data\\c',8*G,8*G,identity='')])
    assert create_report(repo,c,b)['assessment']=='partial'
    for ago in (5,4,3,2,1):snapshot(repo,ago=ago)
    ensure_reports(repo)
    assert c['id'] in {r['id'] for r in retention_plan(repo)['kept']}


def test_archive_corruption_never_deletes_full_snapshot(tmp_path):
    repo=repo_at(tmp_path);snapshot(repo,ago=40);ensure_reports(repo)
    record=listing(repo)[0];(repo.root/'reports'/record['file']).write_bytes(b'bad')
    with pytest.raises(ValueError,match='checksum'):apply_retention(repo)
    assert len(repo.list())==1 and repo.path(repo.list()[0]).exists()


def test_active_comparison_lease_protects_expired_snapshot(tmp_path):
    repo=repo_at(tmp_path);old=snapshot(repo,ago=40);ensure_reports(repo)
    with MemorySession(repo) as session:
        session.pin([old]);plan=retention_plan(repo)
        assert plan['candidates']==[] and 'Đang được đọc' in plan['kept'][0]['reasons'][0]
    assert apply_retention(repo)['retired']==[old['id']]


def test_policy_opt_in_and_quota_fail_before_export(tmp_path,monkeypatch,isolated):
    from dgm.columnar_jobs import Jobs
    repo=repo_at(tmp_path);repo.history_policy=policy()
    snapshot(repo,ago=45);assert apply_retention(repo)['disabled'] and len(repo.list())==1
    repo.limits['history_mb']=1
    cat=repo.catalog();cat['scans'][0]['bytes']=1024**2-1
    from dgm.columnar_store import atomic_json
    atomic_json(repo.catalog_path,cat)
    jobs=Jobs(repo);exe=tmp_path/'fixture.exe';exe.touch()
    job=jobs.create('scan',{'name':'fixture','profile':{'roots':['C:\\data'],'engine':'wiztree','mft':False},'engines':{'wiztree':str(exe)}})
    monkeypatch.setattr('dgm.columnar_jobs.run',lambda *a,**k:pytest.fail('Must reject quota before tool'))
    with pytest.raises(HistoryQuotaError,match='Chưa mở'):jobs.execute(job['id'])
    assert len(repo.list())==1


@pytest.mark.parametrize('error', [HistoryQuotaError('quota'),RuntimeError('tool failure')])
def test_scheduler_permanent_failure_advances_due_time(isolated,monkeypatch,error):
    from dgm.store import Store
    cfg=config.load();spec=schedule.add({'profile':'daily','times':['09:00']})
    cfg=config.load();cfg['schedules'][0]['next_run']='2020-01-01T00:00:00+00:00';config.save(cfg)
    monkeypatch.setattr(schedule,'scan',lambda *a,**k:(_ for _ in ()).throw(error))
    schedule.tick();store=Store(readonly=True)
    row=store.db.execute('SELECT * FROM jobs').fetchone();store.close()
    assert datetime.fromisoformat(row['next_run'])>datetime.now(timezone.utc)
    assert json.loads(row['result'])['status']=='failed'
    # The next 5-minute poll must not attempt the failed scan again.
    monkeypatch.setattr(schedule,'scan',lambda *a,**k:pytest.fail('Unexpected retry'))
    assert schedule.tick()==[]


def test_scheduler_only_busy_is_deferred(isolated,monkeypatch):
    from dgm.store import Store
    schedule.add({'profile':'daily','times':['09:00']});cfg=config.load();cfg['schedules'][0]['next_run']='2020-01-01T00:00:00+00:00';config.save(cfg)
    monkeypatch.setattr(schedule,'scan',lambda *a,**k:(_ for _ in ()).throw(ScanBusyError('busy')))
    schedule.tick();s=Store(readonly=True);row=s.db.execute('SELECT * FROM jobs').fetchone();s.close()
    assert json.loads(row['result'])['status']=='deferred' and row['next_run'].startswith('2020')


def test_retention_cli_and_disabled_default(isolated):
    from dgm.cli import app
    runner=CliRunner();result=runner.invoke(app,['storage','retention-policy'])
    assert result.exit_code==0 and '"enabled": false' in result.output
    result=runner.invoke(app,['storage','retention-policy','--enable','--recent','5','--days','30','--history-mb','2048'])
    assert result.exit_code==0 and config.load()['history_policy']['enabled']
    assert runner.invoke(app,['storage','reports']).exit_code==0
    from dgm import production_core
    repo=production_core.repository();row=snapshot(repo);ensure_reports(repo)
    shown=runner.invoke(app,['storage','report-show',str(row['id'])])
    assert shown.exit_code==0 and 'dgm-report-1' in shown.output
    assert runner.invoke(app,['storage','report']).exit_code==0  # Existing footprint command is retained.
    from dgm.cli import storage_app
    names=[c.name for c in storage_app.registered_commands]
    assert len(names)==len(set(names))


def test_publication_failure_before_retirement_preserves_all_parquet(tmp_path,monkeypatch):
    import dgm.history_retention as module
    repo=repo_at(tmp_path);old=snapshot(repo,ago=40);ensure_reports(repo)
    original=module.atomic_json
    def fail_catalog(path,value):
        if path==repo.catalog_path:raise OSError('fixture crash before commit')
        return original(path,value)
    monkeypatch.setattr(module,'atomic_json',fail_catalog)
    with pytest.raises(OSError):apply_retention(repo)
    assert repo.verify(old).exists() and repo.get(old['id'])['sha256']==old['sha256']


def test_pending_retirement_retries_exact_verified_file(tmp_path,monkeypatch):
    from pathlib import Path
    repo=repo_at(tmp_path);old=snapshot(repo,ago=40);ensure_reports(repo)
    path=repo.path(old);original=Path.unlink
    def locked(p,*args,**kwargs):
        if p==path:raise PermissionError('fixture locked file')
        return original(p,*args,**kwargs)
    monkeypatch.setattr(Path,'unlink',locked)
    result=apply_retention(repo)
    assert result['pending']==[old['id']] and repo.catalog()['retired_snapshots'][0]['id']==old['id']
    assert read_report(repo,listing(repo)[0])['newer']['id']==old['id']
    monkeypatch.setattr(Path,'unlink',original)
    apply_retention(repo)
    assert not path.exists() and repo.catalog()['retired_snapshots']==[]


def test_old_json_expiry_and_explicit_report_delete_preserve_full_history(tmp_path):
    from dgm.history_retention import delete_reports
    repo=repo_at(tmp_path);snapshot(repo,ago=400);fresh=snapshot(repo,ago=1)
    apply_retention(repo)
    assert [r['newer'] for r in listing(repo)]==[fresh['id']]
    delete_reports(repo,[fresh['id']]);assert listing(repo)==[] and repo.verify(fresh).exists()


def test_journal_pruning_keeps_checkpoints_and_unknown_artifacts(tmp_path):
    from dgm.columnar_jobs import Jobs
    repo=repo_at(tmp_path);jobs=Jobs(repo)
    for index in range(7):
        row=jobs.create('scan',{'name':'fixture'});row.update(state='failed',error='quota',updated='2020-01-01T00:00:00+00:00')
        if index==0:row['sources']=[{'file':'export-0.csv.gz'}]
        if index==1:(jobs.directory(row['id'])/'unknown.txt').write_text('keep')
        from dgm.columnar_store import atomic_json
        atomic_json(jobs.directory(row['id'])/'job.json',row)
    result=jobs.prune_journals()
    assert result['rolled_up']==5 and len(jobs.list())==2
    assert sum(r['count'] for r in json.loads((repo.root/'job-rollup.json').read_text()))==5


def test_report_budget_failure_leaves_original_history(tmp_path,monkeypatch):
    import os
    import dgm.history_retention as module
    repo=repo_at(tmp_path);repo.history_policy['report_mb']=1
    old=snapshot(repo,ago=40);real=module.create_report
    def oversized(*a,**k):
        value=real(*a,**k);value['note']=os.urandom(1000000).hex();return value
    monkeypatch.setattr(module,'create_report',oversized)
    with pytest.raises(HistoryQuotaError):apply_retention(repo)
    assert repo.verify(old).exists() and len(repo.list())==1


def test_orphan_report_bytes_count_toward_real_report_budget(tmp_path):
    repo=repo_at(tmp_path);repo.history_policy['report_mb']=1;old=snapshot(repo,ago=40)
    folder=repo.root/'reports';folder.mkdir()
    orphan=folder/'scan-9999.json.gz';orphan.write_bytes(b'x'*1024**2)
    with pytest.raises(HistoryQuotaError):apply_retention(repo)
    assert repo.verify(old).exists() and orphan.exists()


def test_old_report_failure_preserves_history_but_allows_new_capture_when_quota_fits(tmp_path,monkeypatch,isolated):
    import csv
    from subprocess import CompletedProcess
    from dgm.columnar_jobs import Jobs
    repo=repo_at(tmp_path);old=snapshot(repo,ago=40);ensure_reports(repo)
    record=listing(repo)[0];(repo.root/'reports'/record['file']).write_bytes(b'bad')
    jobs=Jobs(repo);exe=tmp_path/'fixture.exe';exe.touch()
    job=jobs.create('scan',{'name':'fixture','profile':{'roots':['C:\\data'],'engine':'wiztree','mft':False},'engines':{'wiztree':str(exe)}})
    def export(command,**kwargs):
        destination=next(s.split('=',1)[1] for s in command if str(s).startswith('/export='))
        with open(destination,'w',encoding='utf-8',newline='') as stream:
            writer=csv.writer(stream);writer.writerow(['File Name','Size','Allocated','Attributes','MFTRecNo'])
            writer.writerow(['C:\\data\\a',10,4096,0,1])
        return CompletedProcess(command,0,'','')
    monkeypatch.setattr('dgm.columnar_jobs.run',export)
    result=jobs.execute(job['id'])[0]
    assert result['id']!=old['id'] and repo.verify(old).exists() and jobs.get(job['id'])['state']=='complete'


def test_manual_plan_change_requires_reapproval(tmp_path):
    repo=repo_at(tmp_path)
    for ago in (9,8,7,6,5,4):snapshot(repo,ago=ago)
    ensure_reports(repo);reviewed=retention_plan(repo)
    snapshot(repo,ago=3)
    with pytest.raises(ValueError,match='duyệt lại'):apply_retention(repo,expected=reviewed)
    assert len(repo.list())==7
