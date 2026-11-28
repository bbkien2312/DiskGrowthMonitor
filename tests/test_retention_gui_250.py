from datetime import datetime,timedelta,timezone

from PySide6.QtWidgets import QDialog,QTableWidget,QMessageBox

from dgm import config,production_core as core
from dgm.history_retention import apply_retention,listing,read_report
from dgm.retention_ui import report_dialog
from test_retention_250 import snapshot
from test_milestone_startup_ui import gui_factory,settle


def test_report_ui_survives_deleted_full_snapshot(gui_factory,monkeypatch):
    app,open_window,errors=gui_factory
    repo=core.repository();repo.history_policy={'enabled':True}
    old=snapshot(repo,ago=40);snapshot(repo,ago=1)
    apply_retention(repo)
    window=open_window();panel=window.history_panel.retention_panel
    window.history_panel.tabs.setCurrentWidget(panel)
    panel.refresh();settle(app,lambda:not window.workers)
    assert len(panel.rows)==2 and panel.enabled.isChecked() is False
    row=next(r for r in panel.rows if r['newer']==old['id'])
    assert row['detail_available'] is False
    dialog=report_dialog(window,read_report(repo,row))
    assert dialog.findChildren(QTableWidget) and not errors
    dialog.close()


def test_policy_preview_never_deletes_until_apply(gui_factory,monkeypatch):
    app,open_window,errors=gui_factory
    repo=core.repository()
    for ago in (8,7,6,5,4,3,2):snapshot(repo,ago=ago)
    window=open_window();panel=window.history_panel.retention_panel
    monkeypatch.setattr(QDialog,'exec',lambda *a:QDialog.DialogCode.Rejected)
    panel.preview();settle(app,lambda:not window.workers)
    assert len(window.repo.list())==7 and len(panel.last_plan['candidates'])==2
    assert 'Chưa xóa Parquet' in panel.note.text() and not errors


def test_manual_gui_apply_uses_exact_reviewed_plan(gui_factory,monkeypatch):
    from dgm.history_retention import policy
    app,open_window,errors=gui_factory
    repo=core.repository()
    for ago in (8,7,6,5,4,3,2):snapshot(repo,ago=ago)
    window=open_window();window.repo.history_policy=policy({'enabled':True})
    panel=window.history_panel.retention_panel
    monkeypatch.setattr(QDialog,'exec',lambda *a:QDialog.DialogCode.Rejected)
    monkeypatch.setattr(QMessageBox,'warning',lambda *a:QMessageBox.StandardButton.Yes)
    panel.preview();settle(app,lambda:not window.workers)
    assert len(window.repo.list())==7 and panel.last_plan is not None
    panel.apply();settle(app,lambda:not window.workers)
    assert len(window.repo.list())==5 and len(listing(window.repo))==7
    assert panel.last_plan is None and not errors


def test_report_tab_auto_loads_after_history_refresh_worker(gui_factory):
    app,open_window,errors=gui_factory
    repo=core.repository();snapshot(repo,ago=1)
    from dgm.history_retention import ensure_reports
    ensure_reports(repo)
    window=open_window();panel=window.history_panel.retention_panel
    for i in range(window.tabs.count()):
        if 'Lịch sử' in window.tabs.tabText(i):window.tabs.setCurrentIndex(i);break
    window.history_panel.tabs.setCurrentWidget(panel)
    settle(app,lambda:panel.loaded and not window.workers)
    assert len(panel.rows)==1 and panel.table.rowCount()==1 and not errors
