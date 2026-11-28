"""Frozen release QA with disposable metadata fixtures only; no UAC/install/live C: scan."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from PyInstaller.archive.readers import CArchiveReader
import win32api
from dgm import __version__


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('installer',type=Path)
    parser.add_argument('--bundle',type=Path)
    args=parser.parse_args()
    project=Path(__file__).resolve().parents[1]
    bundle=(args.bundle or project/'dist/DiskGrowthMonitor').resolve()
    installer=args.installer.resolve();cli=bundle/'dgm.exe';gui=bundle/'DiskGrowthMonitor.exe'
    numbers=tuple(map(int,__version__.split('.')))+(0,)
    for path in (installer,cli,gui):
        info=win32api.GetFileVersionInfo(str(path),'\\')
        actual=(info['FileVersionMS']>>16,info['FileVersionMS']&65535,info['FileVersionLS']>>16,info['FileVersionLS']&65535)
        assert actual==numbers,(path,actual)
    module=win32api.LoadLibraryEx(str(gui),0,2)
    try:assert b'requireAdministrator' in win32api.LoadResource(module,24,1)
    finally:win32api.FreeLibrary(module)
    archive=CArchiveReader(str(gui));pyz=archive.open_embedded_archive(next(x for x in archive.toc if x.endswith('.pyz')))
    assert {'dgm.history_retention','dgm.retention_ui','dgm.details_ui','dgm.columnar_jobs'}<=set(pyz.toc)
    def code_names(code):
        yield code.co_name
        for constant in code.co_consts:
            if hasattr(constant,'co_consts'):yield from code_names(constant)
    assert 'ensure_loaded' in set(code_names(pyz.extract('dgm.retention_ui')))
    assert '_gross_parts' in set(code_names(pyz.extract('dgm.columnar_compare')))
    assert 'sort_tree_clicked' in set(code_names(pyz.extract('dgm.main_ui')))
    assert 'activity_hint' in set(code_names(pyz.extract('dgm.browser_ui')))
    assert (bundle/'.venv/licenses/duckdb').is_dir()
    assert not (bundle/'data').exists() and not (bundle/'logs').exists()
    with installer.open('rb') as stream:sha=hashlib.file_digest(stream,'sha256').hexdigest()
    assert (installer.parent/'SHA256SUMS.txt').read_text(encoding='ascii').split()==[sha,'installer.exe']
    with TemporaryDirectory(prefix='frozen-policy-',dir=installer.parent) as tmp:
        root=Path(tmp);home=root/'app-home';fixture=root/'synthetic-files';fixture.mkdir()
        (root/'local').mkdir();(root/'roaming').mkdir()
        env={k:v for k,v in os.environ.items() if k.upper() not in {'DGM_SOURCE','PYTHONPATH','PYTHONHOME','VIRTUAL_ENV'}}
        windows=Path(os.environ['SystemRoot'])
        env.update(DGM_HOME=str(home),LOCALAPPDATA=str(root/'local'),APPDATA=str(root/'roaming'),
                   TEMP=str(root),TMP=str(root),PYTHONUTF8='1',PYTHONNOUSERSITE='1',QT_QPA_PLATFORM='offscreen',
                   PATH=os.pathsep.join(map(str,(windows/'System32',windows))))
        def call(*args):
            result=subprocess.run([str(cli),'--home',str(home),*map(str,args)],cwd=root,env=env,capture_output=True,
                                  encoding='utf-8',errors='replace',timeout=90,creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode:raise RuntimeError(str(args)+': '+result.stderr[-2000:]+'\n'+result.stdout[-2000:])
            return json.loads(result.stdout)
        doctor=call('doctor');assert doctor['app_version']==__version__ and doctor['frozen']
        assert all(v!='missing' for v in doctor['packages'].values())
        settings=call('storage','retention-policy');assert settings['policy']['enabled'] is False and settings['history_mb']==2048
        call('storage','retention-policy','--enable','--recent','5','--days','30','--large-gb','10')
        file=fixture/'sample.bin';file.write_bytes(b'x'*11000001)
        other=fixture/'other.bin';other.write_bytes(b'y'*22000001)
        ids=[]
        for i in range(8):
            if i==1:
                file.write_bytes(b'x'*13000001);other.write_bytes(b'y'*19000001)
            row=call('scan','--root',fixture,'--engine','native','--no-mft','--strict-browsers')
            assert row['status']=='complete';ids.append(row['scan_id'])
            if i==0:
                baseline=call('compare',ids[0],'--baseline','--kind','file','--minimum-mb','0','--measure','logical')
                assert all(r['increase'] is None and r['decrease'] is None and r['baseline'] for r in baseline['rows'])
            if i==1:
                changed=call('compare',ids[1],'--older',ids[0],'--kind','file','--minimum-mb','0','--measure','logical','--sort','increase')
                assert changed['rows'][0]['path'].endswith('sample.bin') and changed['rows'][0]['increase']==2000000
                shrunk=call('compare',ids[1],'--older',ids[0],'--kind','file','--minimum-mb','0','--measure','logical','--sort','decrease')
                assert shrunk['rows'][0]['path'].endswith('other.bin') and shrunk['rows'][0]['decrease']==3000000
                tree=call('tree','--newer',ids[1],'--older',ids[0],'--measure','logical','--sort','decrease')['rows'][0]
                assert (tree['increase'],tree['decrease'],tree['delta'])==(2000000,3000000,-1000000)
                assert tree['logical_activity_balance_valid'] is True
        rows=call('history');assert len(rows)==5 and {r['id'] for r in rows}==set(ids[-5:])
        reports=call('storage','reports');assert len(reports)==8
        old=call('storage','report-show',ids[1]);assert old['older']['id']==ids[0] and old['summary']['observed_delta']==-1000000
        gross=old['summary']['gross_changes']['logical']
        assert (gross['increase'],gross['decrease'],gross['valid'])==(2000000,3000000,True)
        assert any(r['newer']==ids[1] and not r['detail_available'] for r in reports)
        assert old['summary']['partition_valid'] and old['newer']['sha256']
        current=call('compare',ids[-1],'--older',ids[-2],'--kind','file','--minimum-mb','0')
        assert current['summary']['accounting_valid']
        assert all(r['delta']==0 for r in current['rows'])
        call('storage','report-delete',ids[0],'--yes')
        assert len(call('storage','reports'))==7 and len(call('history'))==5
        assert not any((home/'data/columnar/work').iterdir())
    result={'version':__version__,'installer_sha256':sha,'fixture_only':True,'fixture_removed_after_success':True,
            'elevated_install_tested':False,'checks':[
                'Version resources and GUI admin manifest; split-activity model and tree sorting packaged',
                'Private frozen runtime; no user data bundled',
                'Upgrade-safe disabled retention default and 2048 MB production history budget',
                'Eight native synthetic scans with opt-in five-snapshot retention',
                'Frozen CLI baseline has no invented increase/decrease',
                'Frozen compare/tree split +2000000 and -3000000 bytes; net -1000000 bytes and numeric sorts correct',
                'Independent archived report preserves split activity after both full snapshots retired',
                'Remaining full snapshots compare correctly; explicit report deletion preserves Parquet',
                'DuckDB work released and synthetic fixtures removed']}
    (installer.parent/'frozen.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
