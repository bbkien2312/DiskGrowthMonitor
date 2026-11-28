"""Gross per-path increases/decreases conserve the existing signed byte delta."""
import pytest

from dgm.columnar_compare import Comparison
from dgm.columnar_ingest import import_entries
from dgm.columnar_store import Repository
from test_columnar_core import entry,meta
from test_columnar_compare import pair

GB=1024**3


def folders(*names):
    return [entry(name,0,0,kind='folder') for name in ('C:\\data',*names)]


def test_opposing_changes_split_before_recursive_rollup_without_folder_double_count(tmp_path):
    repo=Repository(tmp_path/'repo');roots=folders('C:\\data\\nested')
    a=roots+[entry('C:\\data\\nested\\up',GB,GB//2),entry('C:\\data\\nested\\down',11*GB,11*GB//2)]
    b=roots+[entry('C:\\data\\nested\\up',13*GB,13*GB//2),entry('C:\\data\\nested\\down',GB,GB//2)]
    with pair(repo,a,b) as q:
        for mode,multiplier in (('logical',1),('allocated',.5)):
            summary=q.summary()['gross_changes'][mode]
            assert summary['increase']==12*GB*multiplier and summary['decrease']==10*GB*multiplier
            assert summary['valid'] is True
            rows=q.page(kind='folder',measure=mode)['rows']
            assert len(rows)==2
            for row in rows:
                assert row['increase']==12*GB*multiplier and row['decrease']==10*GB*multiplier
                assert row['increase']-row['decrease']==row['delta']==2*GB*multiplier
            q.page(limit=1,root='C:\\data\\nested',changes='grown',search='up',measure=mode)
            assert q.summary()['gross_changes'][mode]==summary  # filters never alter totals
        q.repo.verify(q.new);q.repo.verify(q.old)


def test_global_branch_sort_then_20_plus_100_not_local_page_sort(tmp_path):
    repo=Repository(tmp_path/'repo');roots=folders(*(f'C:\\data\\sub{i:03}' for i in range(150)))
    a=roots+[e for i in range(150) for e in (entry(f'C:\\data\\sub{i:03}\\up',1,1),entry(f'C:\\data\\sub{i:03}\\down',301-i,301-i))]
    b=roots+[e for i in range(150) for e in (entry(f'C:\\data\\sub{i:03}\\up',i+2,i+2),entry(f'C:\\data\\sub{i:03}\\down',1,1))]
    with pair(repo,a,b) as q:
        args=dict(root='C:\\data',recursive=False,folders_only=True,measure='logical',sort='increase')
        first=q.page(limit=20,**args);second=q.page(limit=100,cursor=first['cursor'],**args)
        assert first['total']==150 and second['loaded']==120
        assert [r['increase'] for r in first['rows']+second['rows']]==list(range(150,30,-1))
        lower=q.page(**dict(args,sort='decrease',direction='desc'))
        assert lower['rows'][0]['decrease']==300 and lower['rows'][0]['path'].endswith('sub000')
        scoped=q.page(root='C:\\data\\sub149',sort='decrease',kind='file',measure='logical')
        assert scoped['total']==2 and scoped['rows'][0]['path'].endswith('down')
        with pytest.raises(ValueError,match='Con trỏ'):q.page(limit=20,cursor=first['cursor'],**dict(args,sort='decrease'))
        tree=q.tree('C:\\data',sort='decrease',direction='asc',limit=20,measure='logical')
        assert tree['rows'][0]['decrease']==151 and tree['cursor']


def test_unknown_presence_keeps_observed_debits_not_fake_proven_deletions(tmp_path):
    repo=Repository(tmp_path/'repo');roots=folders()
    # Default metadata is an unverified export, still with exact recorded bytes.
    a=import_entries(roots+[entry('C:\\data\\gone',10*GB,10*GB)],meta(started='2026-01-01T00:00:00Z'),repository=repo)
    b=import_entries(roots+[entry('C:\\data\\added',12*GB,12*GB)],meta(started='2026-01-02T00:00:00Z'),repository=repo)
    with Comparison(b['id'],a['id'],repository=repo) as q:
        assert q.summary()['gross_changes']['allocated']['increase']==12*GB
        assert q.summary()['gross_changes']['allocated']['decrease']==10*GB
        for row in q.page(kind='file')['rows']:
            assert row['change']=='unknown' and row['attribution_uncertain']
        assert q.tree()['rows'][0]['increase']-q.tree()['rows'][0]['decrease']==2*GB


def test_missing_measurement_is_not_zero_and_sorts_last(tmp_path):
    repo=Repository(tmp_path/'repo');roots=folders()
    a=roots+[entry('C:\\data\\known',10,10),entry('C:\\data\\unknown',10,None)]
    b=roots+[entry('C:\\data\\known',15,15),entry('C:\\data\\unknown',20,20)]
    with pair(repo,a,b) as q:
        gross=q.summary()['gross_changes']['allocated']
        assert gross['increase'] is None and gross['decrease'] is None and gross['unknown_files']==1
        assert gross['increase_known']==5 and gross['valid'] is None
        rows=q.page(kind='file',measure='allocated',sort='increase')['rows']
        assert rows[0]['increase']==5 and rows[-1]['increase'] is None and rows[-1]['decrease'] is None
        root=q.tree(measure='allocated')['rows'][0]
        assert root['allocated_activity_unknown_files']==1 and root['increase'] is None
        assert q.summary()['gross_changes']['logical']['increase']==15


@pytest.mark.parametrize('reverse',[False,True])
def test_file_folder_replacement_splits_file_credit_and_debit_once(tmp_path,reverse):
    repo=Repository(tmp_path/'repo');roots=folders()
    a=roots+[entry('C:\\data\\x',100,100)]
    b=roots+[entry('C:\\data\\x',0,0,kind='folder'),entry('C:\\data\\x\\child',20,20)]
    if reverse:a,b=b,a
    with pair(repo,a,b) as q:
        inc,dec=(100,20) if reverse else (20,100)
        gross=q.summary()['gross_changes']['allocated']
        assert (gross['increase'],gross['decrease'],gross['valid'])==(inc,dec,True)
        for row in q.page(folders_only=True)['rows']:
            assert (row['increase'],row['decrease'],row['delta'])==(inc,dec,inc-dec)


def test_hardlink_attribution_transfer_is_not_extra_physical_space(tmp_path):
    repo=Repository(tmp_path/'repo');roots=folders()
    a=roots+[entry('C:\\data\\a',100,4096,identity='same'),entry('C:\\data\\b',100,4096,identity='same')]
    b=roots+[entry('C:\\data\\b',100,4096,identity='same')]
    with pair(repo,a,b) as q:
        gross=q.summary()['gross_changes']['allocated']
        assert (gross['increase'],gross['decrease'],gross['valid'])==(4096,4096,True)
        assert q.summary()['observed_disk_delta']==0
        assert q.summary()['gross_changes']['logical']['decrease']==100


def test_baseline_empty_folders_and_zero_change_are_distinct(tmp_path):
    repo=Repository(tmp_path/'repo');a=import_entries(folders(),meta(started='2026-01-01T00:00:00Z'),repository=repo)
    with Comparison(a['id'],repository=repo) as q:
        assert q.summary()['gross_changes']['allocated']['increase'] is None
        assert q.tree()['rows'][0]['increase'] is None
    b=import_entries(folders(),meta(started='2026-01-02T00:00:00Z'),repository=repo)
    with Comparison(b['id'],a['id'],repository=repo) as q:
        assert q.summary()['gross_changes']['allocated']['increase']==0
        assert q.summary()['gross_changes']['allocated']['valid'] is True
        root=q.tree()['rows'][0];assert root['increase']==root['decrease']==root['delta']==0


def test_cross_engine_same_bytes_use_identical_gross_accounting(tmp_path):
    from test_columnar_compare import captured
    repo=Repository(tmp_path/'repo');roots=folders()
    with pair(repo,roots+[entry('C:\\data\\f',100,80)],roots+[entry('C:\\data\\f',150,90)],
              a=captured(when='2026-01-01T00:00:00Z',engine='wiztree'),b=captured(when='2026-01-02T00:00:00Z',engine='native')) as q:
        root=q.tree()['rows'][0]
        assert root['logical_increase']==50 and root['allocated_increase']==10
        assert root['logical_decrease']==root['allocated_decrease']==0


def test_cli_sorts_gross_values_with_shared_core(isolated,monkeypatch):
    import json
    from typer.testing import CliRunner
    from dgm.cli import app
    from dgm import production_core as core
    repo=Repository(isolated/'repo');roots=folders()
    old=import_entries(roots+[entry('C:\\data\\a',100,100),entry('C:\\data\\b',100,100)],meta(started='2026-01-01T00:00:00Z'),repository=repo)
    new=import_entries(roots+[entry('C:\\data\\a',150,150),entry('C:\\data\\b',20,20)],meta(started='2026-01-02T00:00:00Z'),repository=repo)
    monkeypatch.setattr(core,'enabled',lambda:True);monkeypatch.setattr(core,'repository',lambda:repo)
    result=CliRunner().invoke(app,['compare',str(new['id']),'--older',str(old['id']),'--sort','decrease','--kind','file','--minimum-mb','0','--measure','allocated'])
    assert result.exit_code==0,result.output
    value=json.loads(result.stdout)
    assert value['rows'][0]['decrease']==80 and value['summary']['gross_changes']['allocated']['increase']==50
    result=CliRunner().invoke(app,['tree','--newer',str(new['id']),'--older',str(old['id']),'--sort','increase','--measure','allocated'])
    assert result.exit_code==0,result.output
    value=json.loads(result.stdout)
    assert value['rows'][0]['increase']==50 and value['rows'][0]['decrease']==80


def test_archived_json_keeps_gross_totals_without_full_snapshots(tmp_path):
    from dgm.history_retention import create_report,save_report,policy,read_report
    repo=Repository(tmp_path/'repo');roots=folders()
    with pair(repo,roots+[entry('C:\\data\\a',10,10),entry('C:\\data\\b',10,10)],
              roots+[entry('C:\\data\\a',15,15),entry('C:\\data\\b',2,2)]) as q:
        old,new=q.old,q.new
    report=create_report(repo,new,old)
    record=save_report(repo,report,policy())
    repo.delete([old['id'],new['id']])
    assert read_report(repo,record)['summary']['gross_changes']['allocated']['increase']==5
    assert read_report(repo,record)['summary']['gross_changes']['allocated']['decrease']==8


def test_old_folder_totals_not_explained_by_saved_files_are_explicit_not_fabricated(tmp_path):
    repo=Repository(tmp_path/'repo')
    # Trusted old imports can preserve a larger folder total than their saved file list.
    old=import_entries([entry('C:\\data',100,100,kind='folder'),entry('C:\\data\\a',10,10)],
        meta(started='2026-01-01T00:00:00Z'),repository=repo,normalize=False)
    new=import_entries([entry('C:\\data',200,200,kind='folder'),entry('C:\\data\\a',15,15)],
        meta(started='2026-01-02T00:00:00Z'),repository=repo,normalize=False)
    with Comparison(new['id'],old['id'],repository=repo) as q:
        root=q.tree()['rows'][0]
        assert root['delta']==100 and root['increase']==5 and root['decrease']==0
        assert root['allocated_activity_balance_valid'] is False and root['allocated_activity_unassigned_delta']==95
        assert q.summary()['gross_changes']['allocated']['valid'] is True  # global FILE totals still conserve


@pytest.mark.parametrize('direction',['asc','desc'])
def test_inexact_folder_activity_ranks_after_exact_folders(tmp_path,direction):
    repo=Repository(tmp_path/'repo')
    rows=[]
    for step in (0,1):
        data=[entry('C:\\data',200+1000*step,200+1000*step,kind='folder'),
              entry('C:\\data\\inexact',100+1000*step,100+1000*step,kind='folder'),
              entry('C:\\data\\exact',100+5*step,100+5*step,kind='folder'),
              entry('C:\\data\\inexact\\file',10+50*step,10+50*step),
              entry('C:\\data\\exact\\file',100+5*step,100+5*step)]
        rows.append(import_entries(data,meta(started=f'2026-01-0{step+1}T00:00:00Z'),repository=repo,normalize=False))
    with Comparison(rows[1]['id'],rows[0]['id'],repository=repo) as q:
        found=q.tree('C:\\data',sort='increase',direction=direction)['rows']
        assert found[0]['path'].endswith('\\exact') and found[-1]['path'].endswith('\\inexact')
        assert found[-1]['increase']==50 and found[-1]['allocated_activity_balance_valid'] is False
