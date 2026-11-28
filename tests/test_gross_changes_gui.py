from PySide6.QtCore import Qt

from dgm import production_core as core
from dgm.browser_ui import DetailModel
from dgm.columnar_ingest import import_entries
from test_columnar_core import entry,meta
from test_milestone_startup_ui import gui_factory,settle


def data(repo):
    roots=[entry('C:\\data',0,0,kind='folder')]+[entry(f'C:\\data\\sub{i:02}',0,0,kind='folder') for i in range(25)]
    a=roots+[e for i in range(25) for e in (entry(f'C:\\data\\sub{i:02}\\up',1,1),entry(f'C:\\data\\sub{i:02}\\down',31-i,31-i))]
    b=roots+[e for i in range(25) for e in (entry(f'C:\\data\\sub{i:02}\\up',i+2,i+2),entry(f'C:\\data\\sub{i:02}\\down',1,1))]
    old=import_entries(a,meta(started='2026-11-27T00:00:00Z'),repository=repo)
    new=import_entries(b,meta(started='2026-11-28T00:00:00Z'),repository=repo)
    return old,new


def test_both_views_expose_split_totals_and_server_side_sorts(gui_factory):
    app,open_window,errors=gui_factory
    old,new=data(core.repository());w=open_window();u=w.browser
    u.newer.setCurrentIndex(u.newer.findData(new['id']));u.older.setCurrentIndex(u.older.findData(old['id']))
    w.threshold.setValue(0);u.compare();settle(app,lambda:not w.workers)
    assert u.tree.columnCount()==5 and u.model.columnCount()==11
    assert u.table.horizontalHeader().visualIndex(9)==4 and u.table.horizontalHeader().visualIndex(10)==5
    assert 'Tăng' in u.metrics[2].note.text() and 'Giảm' in u.metrics[2].note.text()
    root=u.tree.topLevelItem(0);saved=root.data(0,Qt.ItemDataRole.UserRole)['row']
    assert saved['allocated_increase']==sum(range(1,26)) and saved['allocated_decrease']==sum(range(6,31))
    assert root.text(3) and root.text(4) and 'không phải' in root.toolTip(3).casefold()
    root.setExpanded(True);settle(app,lambda:not w.workers)
    u.sort_tree_clicked(3);settle(app,lambda:not w.workers)
    root=u.tree.topLevelItem(0)
    assert root.isExpanded() and root.childCount()==21  # 20 rows plus more, sorted before paging
    assert root.child(0).data(0,Qt.ItemDataRole.UserRole)['row']['allocated_increase']==25
    assert root.child(19).data(0,Qt.ItemDataRole.UserRole)['row']['allocated_increase']==6
    u.clicked(root.child(20),0);settle(app,lambda:not w.workers)
    assert root.childCount()==25
    assert root.child(24).data(0,Qt.ItemDataRole.UserRole)['row']['allocated_increase']==1
    u.sort_tree_clicked(4);settle(app,lambda:not w.workers)
    root=u.tree.topLevelItem(0)
    assert root.child(0).data(0,Qt.ItemDataRole.UserRole)['row']['allocated_decrease']==30
    u.kind.setCurrentIndex(u.kind.findData('file'));u.select_scope('C:\\data\\sub24');settle(app,lambda:not w.workers)
    u.sort_clicked(9);settle(app,lambda:not w.workers)
    assert u.model.total==2 and u.model.row_at(0)['path'].endswith('up')
    assert u.query_options['sort']=='increase' and u.model.row_at(0)['allocated_increase']==25
    assert 'Tăng' in u.page_label.text()
    u.sort_clicked(10);settle(app,lambda:not w.workers)
    assert u.model.row_at(0)['path'].endswith('down') and u.model.row_at(0)['allocated_decrease']==6
    assert u.tree_ids==(old['id'],new['id']) and not errors


def test_activity_cells_colors_unknown_baseline_and_measure_switch(gui_factory):
    app,open_window,errors=gui_factory
    w=open_window();model=DetailModel(activity=True)
    row={'path':'C:\\data\\f','kind':'file','change':'grown','delta':20,'allocated_delta':10,'before':100,'after':120,
         'allocated_before':80,'allocated_after':90,'logical_increase':20,'logical_decrease':0,
         'allocated_increase':10,'allocated_decrease':0}
    model.accept(0,{'rows':[row],'total':1,'cursor':None})
    assert '10' in model.data(model.index(0,9))
    assert model.data(model.index(0,9),Qt.ItemDataRole.ForegroundRole).name()=='#1976c9'
    assert 'byte' in model.data(model.index(0,9),Qt.ItemDataRole.ToolTipRole)
    model.measurement='logical';assert '20' in model.data(model.index(0,9))
    row['logical_decrease']=5
    assert model.data(model.index(0,10),Qt.ItemDataRole.ForegroundRole).name()=='#bf3a3a'
    row['logical_increase']=None;row['logical_activity_unknown_files']=1
    assert model.data(model.index(0,9))=='?' and 'thiếu' in model.data(model.index(0,9),Qt.ItemDataRole.ToolTipRole)
    row['baseline']=True
    assert model.data(model.index(0,9))==model.data(model.index(0,10))=='—'
    row['baseline']=False;row['logical_increase']=20;row['logical_activity_balance_valid']=False
    row['logical_activity_unassigned_delta']=95
    assert model.data(model.index(0,9)).startswith('≈ ')
    assert '95 byte' in model.data(model.index(0,9),Qt.ItemDataRole.ToolTipRole)
    assert not errors


def test_new_columns_do_not_change_legacy_model_contract():
    assert DetailModel().columnCount()==9


def test_gross_columns_example_screenshot(gui_factory):
    import os
    from pathlib import Path
    app,open_window,errors=gui_factory
    repo=core.repository();gb=1024**3
    roots=[entry('C:\\data',0,0,kind='folder')]+[entry('C:\\data\\'+name,0,0,kind='folder') for name in ('Build cache','Logs','Models')]
    def files(new):
        return [entry('C:\\data\\Build cache\\up',(13 if new else 1)*gb,(13 if new else 1)*gb),
                entry('C:\\data\\Build cache\\down',(1 if new else 11)*gb,(1 if new else 11)*gb),
                entry('C:\\data\\Logs\\up',(2 if new else 1)*gb,(2 if new else 1)*gb),
                entry('C:\\data\\Logs\\down',(1 if new else 6)*gb,(1 if new else 6)*gb),
                entry('C:\\data\\Models\\same',10*gb,10*gb)]
    old=import_entries(roots+files(False),meta(started='2026-11-27T00:00:00Z'),repository=repo)
    new=import_entries(roots+files(True),meta(started='2026-11-28T00:00:00Z'),repository=repo)
    w=open_window();w.resize(1540,1020);u=w.browser
    u.newer.setCurrentIndex(u.newer.findData(new['id']));u.older.setCurrentIndex(u.older.findData(old['id']))
    w.threshold.setValue(0);u.compare();settle(app,lambda:not w.workers)
    root=u.tree.topLevelItem(0);root.setExpanded(True);settle(app,lambda:not w.workers)
    u.recursive.setChecked(False);u.select_scope('C:\\data');u.sort_clicked(9);settle(app,lambda:not w.workers)
    assert u.model.total==3 and u.current_summary['gross_changes']['allocated']['increase']==13*gb
    assert u.current_summary['gross_changes']['allocated']['decrease']==15*gb
    u.tree.setColumnWidth(0,230);u.tree.setColumnWidth(1,82);u.tree.setColumnWidth(2,90)
    u.tree.setColumnWidth(3,80);u.tree.setColumnWidth(4,80)
    u.tree.fit_columns()
    u.table.setColumnWidth(1,270)
    from PySide6.QtTest import QTest
    QTest.qWait(600);settle(app,lambda:not w.workers)
    assert sum(u.tree.columnWidth(i) for i in range(5))<=u.tree.viewport().width()
    if folder:=os.environ.get('DGM_QA_IMAGES'):
        path=Path(folder);path.mkdir(parents=True,exist_ok=True)
        assert w.grab().save(str(path/'gross-changes.png'))
    assert not errors
