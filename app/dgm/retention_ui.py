"""Explicit retention policy, archive preview, and independent report viewer."""
from PySide6.QtCore import Qt,QTimer
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QCheckBox,QSpinBox,QLabel,QTableWidget,
    QTableWidgetItem,QMessageBox)
from .config import load,save
from .history_retention import policy,listing,read_report,ensure_reports,retention_plan,apply_retention
from .panel_widgets import setup_table,text_label
from .presentation import size,local_time
from .disk_measurements import display_delta


def report_dialog(parent,report):
    from .details_ui import ReportDialog,key_section
    a,b=report.get('older'),report['newer'];s=report['summary']
    facts={'Mốc cũ':f'#{a["id"]} · {local_time(a["started"])}' if a else 'Mốc đầu kỳ',
           'Mốc mới':f'#{b["id"]} · {local_time(b["started"])}','Profile':b['profile'],
           'Phiên bản app':b.get('app_version'),'± Windows đã dùng':display_delta(report.get('windows_delta')),
           '± File ghi nhận':display_delta(s.get('observed_delta')),
           '± Cấp phát ghi nhận':display_delta(s.get('observed_disk_delta')),
           'Tăng + giảm xác minh (khử hardlink/đổi tên)':size(report.get('activity_bytes')),
           'Khoảng cách hai mốc':str(round((report.get('interval_seconds') or 0)/3600))+' giờ',
           'Đánh giá':{'known':'Đủ số đo đánh giá','partial':'Thiếu số đo tăng + giảm','unknown':'Chưa đủ bằng chứng',
                       'baseline':'Mốc đầu kỳ'}.get(report.get('assessment'),report.get('assessment')),'Lưu ý':report['note']}
    for dimension,title in (('logical','kích thước file'),('allocated','cấp phát file')):
        gross=s.get('gross_changes',{}).get(dimension)
        if gross:
            facts['Tăng '+title+' ghi nhận']=size(gross.get('increase'))
            facts['Giảm '+title+' ghi nhận']=size(gross.get('decrease'))
    from .report import STATES
    counts=[({'file':'File','folder':'Thư mục','link':'Liên kết'}.get(r['kind'],r['kind']),
             STATES.get(r['change'],r['change']),{'both':'Cả hai','old':'Chỉ cũ','new':'Chỉ mới'}.get(r['presence'],r['presence']),r['count']) for r in s.get('counts',[])]
    sections=[key_section('Tổng quan',facts),('Trạng thái',('Loại','Trạng thái','Phía','Số mục'),counts)]
    names={'grown':'Top tăng','shrunk':'Top giảm','new':'Top thêm','missing':'Top mất'}
    for key,rows in report.get('highlights',{}).items():
        sections.append((names.get(key,key),('Đường dẫn','Cũ','Mới','±','Bằng chứng'),[
            (r['path'],size(r.get('before')),size(r.get('after')),display_delta(r.get('delta')),
             r.get('reason_text') or r.get('change')) for r in rows]))
    note=report['note']
    if (report.get('interval_seconds') or 0)>86400:
        note+=' Hai mốc cách nhau hơn một ngày; không khẳng định mọi biến động xảy ra trong một ngày.'
    return ReportDialog(parent,'Báo cáo JSON — không quét lại ổ',sections,description=note)


class RetentionPanel(QWidget):
    def __init__(self,owner):
        super().__init__();self.owner=owner;self.rows=[];self.busy=False;self.last_plan=None
        layout=QVBoxLayout(self)
        layout.addWidget(text_label('Parquet để xem đầy đủ; JSON để giữ báo cáo lâu dài. Bản nâng cấp không tự bật xóa mốc.','safeBanner'))
        cfg=load();settings=policy(cfg.get('history_policy'))
        self.enabled=QCheckBox('Bật thu gọn mốc tự động sau khi lưu báo cáo đã kiểm chứng');self.enabled.setChecked(settings['enabled']);layout.addWidget(self.enabled)
        row=QHBoxLayout();self.fields={}
        for key,label,maximum in (('recent','Giữ mốc mới',1000),('days','Tối đa ngày',3650),('large_gb','Biến động > GB',100000),
                                  ('report_days','Giữ báo cáo ngày',36500),('report_mb','Báo cáo tối đa MB',1024)):
            field=QSpinBox();field.setRange(1,maximum);field.setValue(settings[key]);self.fields[key]=field
            row.addWidget(QLabel(label));row.addWidget(field)
        layout.addLayout(row)
        layout.addWidget(text_label('Mặc định: 5 mốc mới + mốc tiêu biểu của ngày >10 GB, tất cả trong 30 ngày. '
            'Tính cả đỉnh/đáy và tăng + giảm có bằng chứng. Thiếu bằng chứng sẽ giữ để bạn kiểm tra. '
            'Báo cáo không thay thế toàn bộ danh sách file; xóa Parquet không thể hoàn tác.','subTitle'))
        controls=QHBoxLayout();self.buttons=[]
        for label,fn in [('Lưu chính sách',self.save_policy),('Xem trước thu gọn',self.preview),
                         ('Áp dụng kế hoạch',self.apply),('Làm mới báo cáo',self.refresh),('Mở báo cáo',self.open_report),
                         ('Xóa báo cáo đã chọn',self.remove_reports)]:
            button=owner.button(label,fn,controls);self.buttons.append(button)
        layout.addLayout(controls)
        self.note=text_label('Chưa tạo kế hoạch. Xem trước chỉ lưu báo cáo, chưa bỏ Parquet.','subTitle');layout.addWidget(self.note)
        self.table=QTableWidget(0,6);self.table.setHorizontalHeaderLabels(['Mốc cũ → mới','Thời điểm mới','Profile','Chi tiết','± Windows','Báo cáo'])
        setup_table(self.table);layout.addWidget(self.table,1)
        self.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        owner.columns(self.table,'history-reports-v250',[145,190,120,180,150,115])
        self.table.doubleClicked.connect(self.open_report)
        self.loaded=False

    def showEvent(self,event):
        super().showEvent(event)
        if not self.loaded:QTimer.singleShot(0,self.ensure_loaded)

    def ensure_loaded(self):
        if self.loaded or not self.isVisible():return
        if self.busy or self.owner.workers:
            QTimer.singleShot(100,self.ensure_loaded);return
        self.refresh()

    def idle(self):
        if self.busy or self.owner.workers:
            self.note.setText('Chờ tác vụ quét/so sánh kết thúc trước khi thao tác lịch sử.');return False
        return True

    def run(self,fn,done):
        if not self.idle():return
        self.busy=True
        for button in self.buttons:button.setEnabled(False)
        worker=self.owner.job(fn,done)
        def finish():
            self.busy=False
            for button in self.buttons:button.setEnabled(True)
        worker.finished.connect(finish)

    def save_policy(self):
        if not self.idle():return
        values=policy({'enabled':self.enabled.isChecked(),**{k:f.value() for k,f in self.fields.items()}})
        if values['enabled'] and QMessageBox.warning(self,'Bật chính sách thu gọn',
            'App sẽ lưu/kiểm chứng JSON rồi bỏ các mốc Parquet ngoài chính sách. Báo cáo vẫn xem được nhưng không tải thêm file của mốc đã bỏ. '
            'Mốc đang đọc và checkpoint được bảo vệ. Đồng ý bật cho những lượt chạy sau?',
            QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.Cancel,QMessageBox.StandardButton.Cancel)!=QMessageBox.StandardButton.Yes:return
        cfg=load();cfg['history_policy']=values;save(cfg);self.owner.repo.history_policy=values
        self.last_plan=None;self.note.setText('Đã lưu chính sách. Chưa xóa mốc; có thể xem trước ngay hoặc áp dụng khi quét tiếp.')

    def refresh(self):
        self.run(lambda _:listing(self.owner.repo),self.render)

    def render(self,rows):
        self.loaded=True;self.rows=rows;self.table.setRowCount(len(rows))
        if self.note.text().startswith(('Chưa tạo kế hoạch.','Chờ tác vụ')):
            self.note.setText(f'{len(rows)} báo cáo đã lưu. Xem trước thu gọn để biết các mốc sẽ giữ hoặc bỏ; chưa xóa Parquet.')
        for i,row in enumerate(rows):
            values=(f"#{row['older']} → #{row['newer']}" if row['older'] else f"Đầu kỳ → #{row['newer']}",
                    local_time(row['started']),row.get('profile'),
                    'Có thể so sánh đầy đủ' if row['detail_available'] else 'Chỉ còn báo cáo JSON',
                    display_delta(row.get('windows_delta')),size(row['bytes']))
            for j,v in enumerate(values):self.table.setItem(i,j,QTableWidgetItem(str(v)))

    def preview(self):
        if not self.idle():return
        self.owner.clear_comparison()
        self.note.setText('Đang lưu/kiểm chứng báo cáo; chưa bỏ mốc Parquet…')
        def work(worker):
            ensure_reports(self.owner.repo,stop=worker.stop,notify=worker.event.emit)
            return retention_plan(self.owner.repo)
        def done(plan):
            self.last_plan=plan
            self.note.setText(f"Có thể thu gọn {len(plan['candidates'])} mốc · {size(plan['reclaim_bytes'])}; "
                f"giữ {len(plan['kept'])} mốc. Báo cáo {plan['report_count']} mục · {size(plan['report_bytes'])}. Chưa xóa Parquet.")
            from .details_ui import ReportDialog,key_section
            ReportDialog(self,'Xem trước chính sách lưu',[
                key_section('Tổng quan',{'Mốc có thể bỏ':len(plan['candidates']),'Thu hồi dự kiến':size(plan['reclaim_bytes']),
                    'Mốc giữ':len(plan['kept']),'Chính sách đã bật':plan['policy']['enabled']}),
                ('Mốc có thể bỏ',('Mốc','Thời điểm','Dung lượng','Lý do'),[
                    (r['id'],local_time(r['started']),size(r['bytes']),r['reason']) for r in plan['candidates']]),
                ('Mốc giữ',('Mốc','Lý do'),[(r['id'],' · '.join(r['reasons'])) for r in plan['kept']])],description=plan['warning']).exec()
            self.render(listing(self.owner.repo))
        self.run(work,done)

    def apply(self):
        if not self.idle():return
        if not getattr(self.owner.repo,'history_policy',{}).get('enabled'):
            self.note.setText('Bật và Lưu chính sách trước. Xem trước vẫn dùng được khi chưa bật.');return
        if not self.last_plan:self.note.setText('Xem trước kế hoạch trước khi áp dụng.');return
        if retention_plan(self.owner.repo)['catalog_signature']!=self.last_plan['catalog_signature']:
            self.note.setText('Lịch sử đã đổi; xem trước lại để duyệt đúng các mốc.');self.last_plan=None;return
        if QMessageBox.warning(self,'Duyệt thu gọn lịch sử',
            f"Bỏ {len(self.last_plan['candidates'])} mốc đầy đủ sau khi kiểm chứng JSON? Mất khả năng tải thêm chi tiết các mốc đó. Không xóa file thật trên ổ.",
            QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.Cancel,QMessageBox.StandardButton.Cancel)!=QMessageBox.StandardButton.Yes:return
        self.owner.clear_comparison()
        reviewed=self.last_plan
        def done(result):
            self.last_plan=None;self.note.setText(f"Đã thu gọn {len(result['retired'])} mốc · {size(result['removed_bytes'])}. Báo cáo JSON được giữ.")
            self.owner.refresh_history();self.owner.history_panel.invalidate();self.render(listing(self.owner.repo))
        self.run(lambda w:apply_retention(self.owner.repo,stop=w.stop,notify=w.event.emit,expected=reviewed),done)

    def open_report(self,*_):
        index=self.table.currentRow()
        if not 0<=index<len(self.rows):return
        record=self.rows[index]
        self.run(lambda _:read_report(self.owner.repo,record),lambda report:report_dialog(self,report).exec())

    def remove_reports(self):
        if not self.idle():return
        selected=[self.rows[i.row()]['newer'] for i in self.table.selectionModel().selectedRows()]
        if not selected:return
        if QMessageBox.warning(self,'Xóa báo cáo JSON',f'Xóa {len(selected)} báo cáo đã chọn? Nếu Parquet đã bỏ thì không thể tạo lại chi tiết báo cáo đó. Không xóa Parquet đang giữ.',
            QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.Cancel,QMessageBox.StandardButton.Cancel)!=QMessageBox.StandardButton.Yes:return
        from .history_retention import delete_reports
        self.run(lambda _:delete_reports(self.owner.repo,selected),lambda result:(self.note.setText('Đã xóa báo cáo đã chọn; không xóa mốc Parquet.'),self.render(listing(self.owner.repo))))
