"""Native research quality/review workbench, separate from model rankings."""
from __future__ import annotations
from datetime import datetime,timezone
import json
from pathlib import Path
from PySide6.QtCore import Qt,Signal,Slot,QObject
from PySide6.QtGui import QStandardItemModel,QStandardItem,QShortcut,QKeySequence,QTextCursor
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLineEdit,QLabel,QPushButton,QTableView,QHeaderView,QComboBox,
    QPlainTextEdit,QFileDialog,QInputDialog,QDialog,QListWidget,QListWidgetItem,QDialogButtonBox,QSplitter,QScrollArea)

from .ui_design import action_row, configure_labs_tool_scroll


class ClaimReviewDialog(QDialog):
    """Inspect one bound draft at a time, with unreviewed claims first."""

    def __init__(self, record, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Claim evidence")
        self.resize(820, 590)
        layout = QVBoxLayout(self)
        summary = QLabel(record["summary"])
        summary.setWordWrap(True)
        layout.addWidget(summary)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by claim or status…")
        self.status_filter = QComboBox()
        self.status_filter.setAccessibleName("Evidence status")
        self.status_filter.addItem("All statuses")
        self.status_filter.addItems(sorted({row["status"] for row in record["rows"]}))
        filters = QHBoxLayout()
        filters.addWidget(self.search, 1)
        filters.addWidget(self.status_filter)
        layout.addLayout(filters)
        panes = QSplitter(Qt.Vertical)
        self.claims = QListWidget()
        self.context = QPlainTextEdit()
        self.context.setReadOnly(True)
        self.context.setAccessibleName("Selected statement in draft context")
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setAccessibleName("Evidence and assessment")
        panes.addWidget(self.claims)
        panes.addWidget(self.context)
        panes.addWidget(self.details)
        panes.setSizes([180, 100, 210])
        layout.addWidget(panes, 1)
        self.rows = sorted(record["rows"], key=lambda row: row["status"] == "Supported")
        self.claims.currentRowChanged.connect(self._show_claim)
        self.search.textChanged.connect(self._filter)
        self.status_filter.currentIndexChanged.connect(lambda: self._filter(self.search.text()))
        self._filter("")
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _filter(self, text):
        self.claims.clear()
        self.context.clear()
        self.details.clear()
        status = self.status_filter.currentText() if self.status_filter.currentIndex() else None
        self.visible_rows = [row for row in self.rows if (not status or row["status"] == status)
                             and text.casefold() in (row["status"] + " " + row["claim"]).casefold()]
        for row in self.visible_rows:
            self.claims.addItem(f"{row['status']} · Line {row['line']} · {row['claim'][:140]}")
        self.claims.setCurrentRow(0)

    def _show_claim(self, index):
        if index < 0:
            return
        row = self.visible_rows[index]
        context, offsets = row.get("context", ("Draft location unavailable.", None))
        self.context.setPlainText(context)
        if offsets:
            cursor = self.context.textCursor()
            cursor.setPosition(offsets[0])
            cursor.setPosition(offsets[1], QTextCursor.KeepAnchor)
            self.context.setTextCursor(cursor)
            self.context.centerCursor()
        parts = [f"{row['status']} · Line {row['line']}", row["claim"], row["reason"]]
        parts.extend(row["quotes"] or ["No verified quotation available."])
        self.details.setPlainText("\n\n".join(filter(None, parts)))


class ResearchQualityPanel(QScrollArea):
    runSelected=Signal(str);findingSelected=Signal(object);compareRequested=Signal();reviewRequested=Signal();cancelRequested=Signal();exportRequested=Signal();shareRequested=Signal();packetRequested=Signal();noteRequested=Signal()
    def __init__(self,parent=None):
        super().__init__(parent);self.setObjectName('labsResearchQuality');self.record={}
        body=QWidget();v=QVBoxLayout(body);title=QLabel('Research run quality');title.setObjectName('sectiontitle');v.addWidget(title)
        row=QHBoxLayout();self.path=QLineEdit();self.path.setPlaceholderText('Saved research run directory');self.path.setAccessibleName('Research run folder')
        self.load=QPushButton('Load / refresh');self.load.clicked.connect(lambda:self.runSelected.emit(self.path.text().strip()));row.addWidget(self.path,1);row.addWidget(self.load);v.addLayout(row)
        self.states=QLabel('Materials: unknown · Measurements: unknown · Manuscript: needs_review · Venue: rules_unverified · Human: not_reviewed');self.states.setWordWrap(True);v.addWidget(self.states)
        self.judge_label=QLabel('Not independently assessed');self.judge_label.setAccessibleName('Independent manuscript assessment');self.judge_label.setWordWrap(True);v.addWidget(self.judge_label)
        self.coverage=QLabel('Coverage and actual usage unknown; money unreported.');self.coverage.setWordWrap(True);v.addWidget(self.coverage)
        self.comparison_label=QLabel('No paired comparison selected.');self.comparison_label.setWordWrap(True);v.addWidget(self.comparison_label)
        self.compare=QPushButton('Compare saved runs…');self.compare.setObjectName('labsQualityCompare');self.compare.clicked.connect(self.compareRequested)
        self.review=QPushButton('Record human A/tie/B…');self.review.setObjectName('labsHumanReview');self.review.clicked.connect(self.reviewRequested)
        self.share=QPushButton('Grant checked review assets…');self.share.clicked.connect(self.shareRequested)
        self.export=QPushButton('Export blinded review…');self.export.clicked.connect(self.exportRequested)
        self.open_packet=QPushButton('Open paired review folder…');self.open_packet.clicked.connect(self.packetRequested)
        self.note=QPushButton('Unscored draft note…');self.note.clicked.connect(self.noteRequested)
        self.stop=QPushButton('Stop');self.stop.setObjectName('labsQualityStop');self.stop.clicked.connect(self.cancelRequested);self.stop.setEnabled(False)
        action_row(v, (self.compare, "Compare…"), (self.review, "A/tie/B…"),
                   (self.share, "Grant…"), (self.export, "Export…"), (self.open_packet, "Folder…"),
                   (self.note, "Note…"), (self.stop, "Stop"))
        split=QSplitter(Qt.Vertical);split.setMinimumHeight(185);v.addWidget(split,1)
        self.findings=QTableView();self.findings.setObjectName('labsQualityFindings');self.findings.setAccessibleName('Research quality findings')
        self.model=QStandardItemModel(0,4,self);self.model.setHorizontalHeaderLabels(['Severity','Finding','Message / scope','Anchor'])
        self.findings.setModel(self.model);self.findings.setSelectionBehavior(QTableView.SelectRows);self.findings.setEditTriggers(QTableView.NoEditTriggers)
        self.findings.horizontalHeader().setSectionResizeMode(2,QHeaderView.Stretch);self.findings.horizontalHeader().setMinimumSectionSize(65)
        self.findings.activated.connect(self.activate);split.addWidget(self.findings)
        self._enter=QShortcut(QKeySequence(Qt.Key_Return),self.findings);self._enter.activated.connect(lambda:self.activate(self.findings.currentIndex()))
        self.location=QLabel('Select a finding for an exact current source/observation location.');self.location.setWordWrap(True);v.addWidget(self.location)
        self.viewer=QPlainTextEdit();self.viewer.setReadOnly(True);self.viewer.setAccessibleName('Bound finding source excerpt');split.addWidget(self.viewer)
        split.setStretchFactor(0,2);split.setStretchFactor(1,1)
        self.status=QLabel('Empty / unjudged. Internal checks do not establish scientific validity.');self.status.setWordWrap(True);v.addWidget(self.status)
        for control in (self.path,self.load,self.compare,self.review,self.share,self.export,self.open_packet,self.note,self.stop):
            control.setMinimumHeight(34)
        configure_labs_tool_scroll(self, body, "Writing evaluation controls")
    def activate(self,index):
        if index.isValid():
            finding=self.model.item(index.row(),0).data(Qt.UserRole)
            if isinstance(finding,dict):self.findingSelected.emit(finding)
    def clear_run(self, message='No saved run loaded.'):
        """Discard every view bound to the previously loaded run."""
        self.record={}
        self.model.removeRows(0,self.model.rowCount())
        self.states.setText('Execution: unknown · Manuscript: unknown · Materials: unknown · Measurements: unknown · Venue: unknown · Human: unknown')
        self.judge_label.setText('Not independently assessed')
        self.coverage.setText('Coverage and actual usage unknown; money unreported.')
        self.comparison_label.setText('No paired comparison selected.')
        self.location.setText('Select a finding for an exact current source/observation location.')
        self.viewer.clear()
        self.status.setText(message)
    def set_run(self,record):
        self.record=record;quality=record.get('quality',{})
        execution = record.get('execution_status', 'unknown')
        manuscript = quality.get('manuscript', 'unknown')
        execution_label = {'complete': 'Đã chạy xong', 'interrupted': 'Đã bị ngắt', 'stopped': 'Đã dừng',
                           'failed': 'Chạy thất bại', 'error': 'Chạy lỗi', 'unknown': 'Chưa biết'}.get(execution, execution)
        draft_label = {'needs_review': 'Bản thảo cần duyệt', 'reviewed_draft': 'Bản thảo đã rà soát nội bộ',
                       'stale': 'Bản thảo đã thay đổi'}.get(manuscript, manuscript)
        states = [f'Execution: {execution}', f'Manuscript: {manuscript}']
        states.extend(f'{key.title()}: {quality.get(key, "unknown")}'
                      for key in ('materials', 'measurements', 'venue', 'human'))
        self.states.setText(f'{execution_label} · {draft_label}\n' + ' · '.join(states))
        coverage=record.get('coverage',{});judgment=coverage.get('independent_quality')
        self.judge_label.setText('Not independently assessed' if judgment is None else 'Model assessment (estimate): '+str(judgment.get('total','unknown'))+' / 100; blinded human review remains separate')
        def known(v):return 'unknown' if v is None else str(v)
        usage=record.get('usage',{})
        confirmed = usage.get('confirmed_http_attempts', usage.get('requests'))
        tokens = usage.get('actual_tokens') if usage.get('usage_complete') is True else None
        counts = ' / '.join(known(coverage.get(k)) for k in ('findings_detected','findings_checked','findings_unresolved'))
        self.coverage.setText(
            f'Logical calls: {known(usage.get("logical_calls"))} · Confirmed HTTP attempts: {known(confirmed)} · '
            f'Reserved requests: {known(usage.get("reserved_requests"))} · Actual production tokens: {known(tokens)} · '
            f'Money: {known(usage.get("cost"))}\nFindings detected / checked / unresolved: {counts}. '
            f'Independently judged drafts: {known(coverage.get("judged"))}.')
        self.model.removeRows(0,self.model.rowCount())
        for finding in record.get('findings',[])[:2000]:
            if not isinstance(finding,dict):continue
            row=[QStandardItem(str(finding.get(k,''))) for k in ('severity','code','message')]+[QStandardItem(str(finding.get('observation_id') or finding.get('source_id') or 'unresolved'))]
            row[0].setData(finding,Qt.UserRole);self.model.appendRow(row)
        messages = [*record.get('errors', []), *record.get('warnings', [])]
        messages.append('Scoped checks only. Human/venue/scientific review remains separate; publication readiness is not inferred.')
        self.status.setText(' · '.join(messages))
    def set_comparison(self,record):
        verified=not record.get('mismatch_codes')
        label='Matched engine study' if verified and record.get('matched_engine_study_verified') else 'Controlled Labs ablation' if verified and record.get('controlled_ablation_verified') else 'Descriptive comparison'
        token_match=record.get('actual_token_matched')
        token_label='unknown' if token_match is None else str(token_match)
        self.comparison_label.setText(label+'. Actual-token matched: '+token_label+'. Mismatches: '+(', '.join(record.get('mismatch_codes',[])) or 'none declared')+'. Visual/scientific coverage remains limited.')
    def set_busy(self,busy):
        for w in (self.path,self.load,self.compare,self.review,self.share,self.export,self.open_packet,self.note):w.setEnabled(not busy)
        self.stop.setEnabled(busy)

class ResearchQualityController(QObject):
    def __init__(self, window, panel, *, benchmark_tools=None):
        super().__init__(window);self.window=window;self.panel=panel;self.worker=None;self.run=None;self.packet=None;self.cancelled=False;self.close_when_done=False;self.result=None;self.error=None;self.callback=None
        from . import research_quality_data
        self.quality_reader = research_quality_data
        self.comparisons = {'Descriptive saved source review': self._compare_source_runs}
        if benchmark_tools is not None:
            self.quality_reader = benchmark_tools.quality_reader
            self.comparisons['Controlled Labs benchmark ablation'] = benchmark_tools.compare
        self.comparisons['Matched engine PDF study'] = self._compare_engine_runs
        panel.runSelected.connect(self.load_run);panel.findingSelected.connect(self.navigate);panel.compareRequested.connect(lambda:self.action(self.compare))
        panel.reviewRequested.connect(lambda:self.action(self.review));panel.shareRequested.connect(lambda:self.action(self.share));panel.exportRequested.connect(lambda:self.action(self.export));panel.cancelRequested.connect(self.cancel)
        panel.packetRequested.connect(lambda:self.action(self.open_packet));panel.noteRequested.connect(lambda:self.action(self.note))
    def action(self,fn):
        try:return fn()
        except (ValueError,PermissionError,OSError,KeyError,TypeError) as exc:
            self.panel.status.setText('Needs attention: '+str(exc))
            if self.run is None:
                self.panel.clear_run('No saved run loaded. '+str(exc))
    def offer_run(self,path):
        if path:
            selected=Path(path).absolute()
            if self.run != selected:
                self.run=None
                self.panel.clear_run('Saved run selected. Load / refresh to inspect current bounded records.')
            self.panel.path.setText(str(selected))
    def begin(self,fn,args,callback):
        from .workers import Worker
        if self.worker is not None or self.window._workspace_busy():raise ValueError('Wait for the active workspace operation')
        self.cancelled=False;self.result=None;self.error=None;self.callback=callback
        self.worker=Worker(fn,*args);self.worker.done.connect(self._done);self.worker.failed.connect(self._failed);self.worker.finished.connect(self._finished)
        self.window._set_workspace_busy(True);self.worker.start()
    @Slot(object)
    def _done(self,result):self.result=result
    @Slot(str)
    def _failed(self,error):self.error=error
    @Slot()
    def _finished(self):
        result,callback,error=self.result,self.callback,self.error;self.worker=None;self.window._set_workspace_busy(False)
        if self.close_when_done:self.window.close();return
        if self.cancelled:self.panel.status.setText('Stopped review/comparison operation; saved partial artifacts remain inspectable.');return
        if error:self.panel.status.setText('Needs attention: '+error);return
        if callback:self.action(lambda:callback(result))
    @Slot(str)
    def load_run(self,path):
        def execute():
            selected=path or QFileDialog.getExistingDirectory(self.panel,'Choose saved research run')
            if not selected:return
            selected_path=Path(selected).absolute()
            self.run=None
            self.panel.clear_run('Loading bounded records for '+str(selected_path))
            self.panel.path.setText(str(selected_path))
            def read():
                return self.quality_reader.read_quality(selected_path,should_stop=lambda:self.cancelled)
            def bind(record):
                self.run=selected_path
                self.panel.path.setText(str(selected_path))
                self.panel.set_run(record)
            self.begin(read,[],bind)
        self.action(execute)
    def _native_run(self, path):
        resolver=getattr(self.quality_reader,'resolve_run',None)
        return Path(resolver(path) if resolver else path).absolute()

    def _compare_source_runs(self, left, right, output, *, should_stop=None):
        from .research_documents import compare_source_runs
        return compare_source_runs(self._native_run(left),self._native_run(right),output,should_stop=should_stop)

    def _compare_engine_runs(self, left, right, output, *, should_stop=None):
        from .research_documents import compare_engine_runs
        return compare_engine_runs(self._native_run(left),self._native_run(right),output,should_stop=should_stop)
    @Slot(object)
    def navigate(self,finding):
        def execute():
            if self.run is None:raise ValueError('Load a saved run first')
            def read():
                from .research_project import read_bytes,unlinked
                target=self.quality_reader.finding_target(self.run,finding)
                if target['status']=='resolved':target['text']=read_bytes(unlinked(self.run,Path(target['path']).relative_to(self.run).as_posix())).decode('utf-8-sig')
                return target
            def show(target):
                if target['status']!='resolved':self.panel.location.setText(target['reason']);return
                self.panel.location.setText(target['path']+' · '+json.dumps(target['location'],ensure_ascii=False));self.panel.viewer.setPlainText(target['text'])
                line=target['location'].get('line') or target['location'].get('row')
                if line:
                    from PySide6.QtGui import QTextCursor
                    cursor=self.panel.viewer.textCursor();cursor.movePosition(QTextCursor.Start);cursor.movePosition(QTextCursor.Down,QTextCursor.MoveAnchor,max(0,int(line)-1));self.panel.viewer.setTextCursor(cursor);self.panel.viewer.centerCursor()
            self.begin(read,[],show)
        self.action(execute)
    def compare(self):
        left=self.panel.path.text().strip()
        if not left:raise ValueError('Select the left saved run first')
        right=QFileDialog.getExistingDirectory(self.panel,'Choose right saved run')
        if not right:return
        profile,ok=QInputDialog.getItem(self.panel,'Comparison profile','Required evidence:', list(self.comparisons),0,False)
        if not ok:return
        parent=QFileDialog.getExistingDirectory(self.panel,'Choose parent for a fresh comparison folder')
        if not parent:return
        from uuid import uuid4
        output=Path(parent)/('comparison-'+uuid4().hex)
        stop=lambda:self.cancelled
        compare = self.comparisons[profile]
        def fn():
            return compare(Path(left), Path(right), output, should_stop=stop)
        def done(record):self.packet=output;self.panel.set_comparison(record);self.panel.status.setText('Saved paired review: '+str(output))
        self.begin(fn,[],done)
    def choose_packet(self):
        if self.packet is not None:return self.packet
        path=QFileDialog.getExistingDirectory(self.panel,'Choose paired review packet')
        if path:self.packet=Path(path)
        return self.packet
    def review(self):
        from .research_reviews import freeze_packet
        packet=self.choose_packet()
        if packet:self.begin(lambda:freeze_packet(packet,should_stop=lambda:self.cancelled),[],self.ask_decision)
    def open_packet(self):
        from .research_reviews import read_packet
        packet=self.choose_packet()
        if not packet:return
        def done(_):
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(packet/'review')))
        self.begin(lambda:read_packet(packet,should_stop=lambda:self.cancelled),[],done)
    def note(self):
        from .research_reviews import append_partial_note
        if self.run is None:raise ValueError('Load a current saved draft first')
        case,ok=QInputDialog.getText(self.panel,'Unscored draft note','Local draft ID (lowercase kebab-case):')
        if not ok:return
        reviewer,ok=QInputDialog.getText(self.panel,'Attributable draft note','Reviewer name:')
        if not ok:return
        notes,ok=QInputDialog.getMultiLineText(self.panel,'Unscored draft note','Notes (no A/B preference or score will be inferred):')
        if not ok:return
        from .workspace import active_base
        store=active_base()/'review-journal'
        run=self._native_run(self.run)
        self.begin(lambda:append_partial_note(store,run,case,reviewer=reviewer,notes=notes,decided_at=datetime.now(timezone.utc).isoformat()),[],
                   lambda event:self.panel.status.setText('Saved unscored note bound to draft '+event['document_sha256'][:16]+'.'))
    def ask_decision(self,record):
        from .research_reviews import append_decision
        case,ok=QInputDialog.getItem(self.panel,'Exact paired documents','Pair ID:',[p['id'] for p in record['pairs']],0,False)
        if not ok:return
        choice,ok=QInputDialog.getItem(self.panel,'Human preference','Choose after reviewing both bound documents:', ['A','tie','B'],0,False)
        if not ok:return
        reviewer,ok=QInputDialog.getText(self.panel,'Attributable human decision','Reviewer name:')
        if not ok:return
        notes,ok=QInputDialog.getMultiLineText(self.panel,'Review scope','Notes and limitations:')
        if not ok:return
        from .workspace import active_base
        store=active_base()/'review-journal'
        self.begin(lambda:append_decision(store,self.packet,case,choice,reviewer=reviewer,notes=notes,decided_at=datetime.now(timezone.utc).isoformat()),[],
                   lambda event:self.panel.status.setText('Saved human decision '+event['decision']+' for exact packet '+event['packet_sha256'][:16]+'; previous decisions retained.'))
    def sharing(self):
        from .workspace import active_base
        from . import sharing_store as SS
        base=active_base();store,stamp=SS.read_store(base);return base,store,stamp
    def share(self):
        from .research_reviews import freeze_packet
        packet=self.choose_packet()
        if packet:self.begin(lambda:freeze_packet(packet,should_stop=lambda:self.cancelled),[],self.ask_grants)
    def ask_grants(self,record):
        if getattr(self.window,'_crew_run_read_only',False):
            raise PermissionError('Open read-only: use “Restore as new run” before granting review assets')
        from . import research_sharing as S,workspace as WS
        from .research_project import canonical
        dialog=QDialog(self.panel);dialog.setWindowTitle('Explicit human-review asset grants');v=QVBoxLayout(dialog);listing=QListWidget();v.addWidget(listing)
        for name,h in record['files'].items():
            item=QListWidgetItem(name+' · '+h[:16]);item.setData(Qt.UserRole,(name,h));item.setFlags(item.flags()|Qt.ItemIsUserCheckable);item.setCheckState(Qt.Unchecked);listing.addItem(item)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel);buttons.accepted.connect(dialog.accept);buttons.rejected.connect(dialog.reject);v.addWidget(buttons)
        if dialog.exec()!=QDialog.Accepted:return
        chosen=[listing.item(i).data(Qt.UserRole) for i in range(listing.count()) if listing.item(i).checkState()==Qt.Checked]
        if not chosen:raise ValueError('No review assets were explicitly checked')
        recipient,ok=QInputDialog.getText(self.panel,'Exact review recipient','Recipient identifier:')
        if not ok:return
        reviewer,ok=QInputDialog.getText(self.panel,'Named sharing decision','Granting researcher name:')
        if not ok:return
        from . import sharing_store as SS
        base,store,stamp=self.sharing()
        def mutate(current):
            for name,h in chosen:
                current=S.grant(current,{'id':name,'kind':'review_asset','sha256':h},'human_review',recipient,
                                reviewer=reviewer,granted_at=datetime.now(timezone.utc).isoformat())
            return current
        SS.update_store(base,mutate,expected=stamp)
        self.panel.status.setText('Recorded only the checked exact human-review asset grants.')
    def export(self):
        from .research_reviews import export_review
        packet=self.choose_packet()
        if not packet:return
        recipient,ok=QInputDialog.getText(self.panel,'Blinded review export','Exact grant recipient:')
        if not ok:return
        parent=QFileDialog.getExistingDirectory(self.panel,'Choose parent for new blinded review folder')
        if not parent:return
        from uuid import uuid4
        output=Path(parent)/('blinded-review-'+uuid4().hex)
        self.begin(lambda:export_review(packet,output,grants=self.sharing()[1],recipient=recipient,current_grants=lambda:self.sharing()[1],should_stop=lambda:self.cancelled),[],
                   lambda record:self.panel.status.setText('Exported consented blinded files to '+record['path']+'. Private mappings and human identities excluded.'))
    def cancel(self):self.cancelled=True
    def can_close(self):
        if self.worker is None:return True
        self.close_when_done=True;self.cancel();return False
