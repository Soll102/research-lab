"""Additive native conference/plot/export controls and their local controller."""
from __future__ import annotations

from datetime import datetime,timezone
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from PySide6.QtCore import Signal,Qt
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QComboBox,QPushButton,
    QLineEdit,QTextEdit,QCheckBox,QInputDialog,QFileDialog,QTreeWidget,QTreeWidgetItem,QScrollArea,QSizePolicy)

from .ui_design import action_row, configure_labs_tool_scroll


class ConferenceAuthoringPanel(QScrollArea):
    exportRequested=Signal()
    publicRequested=Signal()
    approvalRequested=Signal()
    runtimeRequested=Signal()
    cancelRequested=Signal()
    profileChanged=Signal(str)
    grantAssetsRequested=Signal()

    def __init__(self, on_plot, on_compile, parent=None):
        super().__init__(parent)
        self.record = {}
        self.approval = None
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(10, 12, 10, 12)
        layout.setSpacing(8)

        def heading(text):
            label = QLabel(text)
            label.setObjectName("sectionhead")
            layout.addWidget(label)

        def note(text):
            label = QLabel(text)
            label.setTextFormat(Qt.PlainText)
            label.setObjectName("hint")
            label.setWordWrap(True)
            layout.addWidget(label)
            return label

        def field(text, widget):
            label = QLabel(text)
            label.setBuddy(widget)
            layout.addWidget(label)
            layout.addWidget(widget)

        heading("Export and formatting")
        note("Compile a local draft, manage consent or record a human decision. These are separate steps.")
        self.venue = QComboBox()
        self.venue.setObjectName("labsVenueProfile")
        self.venue.addItems(["generic", "cvpr-2027-review", "iclr-2026-review"])
        self.venue.currentTextChanged.connect(self._profile_changed)
        field("Conference profile", self.venue)
        self.rules = note("Venue rules unverified.")

        layout.addSpacing(6)
        heading("Figures from approved results")
        self.plot_kind = QComboBox()
        self.plot_kind.addItems(["bar", "line"])
        field("Plot type", self.plot_kind)
        self.comparison = QCheckBox("Matched-condition comparison")
        self.comparison.setToolTip("Unknown or mismatched conditions block a matched comparison.")
        layout.addWidget(self.comparison)
        self.plot_btn = QPushButton("Render local plot")
        self.plot_btn.setObjectName("labsRenderPlot")
        self.plot_btn.clicked.connect(on_plot)
        layout.addWidget(self.plot_btn, 0, Qt.AlignLeft)

        layout.addSpacing(6)
        heading("Isolated draft compilation")
        self.runtime_backend = QComboBox()
        self.runtime_backend.addItem("Local Docker", "docker")
        self.runtime_backend.addItem("WSL Docker (Ubuntu)", "wsl-docker")
        self.runtime_backend.setToolTip(
            "WSL uses the Ubuntu root client for the local Docker socket. "
            "The compiler runs unprivileged with networking disabled.")
        field("Container runtime", self.runtime_backend)
        self.image = QLineEdit()
        self.image.setPlaceholderText("sha256:...")
        field("Prepared local image digest", self.image)
        self.prepare_btn = QPushButton("Runtime setup instructions")
        self.prepare_btn.clicked.connect(self.runtimeRequested.emit)
        self.compile_btn = QPushButton("Compile isolated draft")
        self.compile_btn.setObjectName("labsCompileDraft")
        self.compile_btn.clicked.connect(on_compile)
        self.cancel_btn = QPushButton("Cancel compile")
        self.cancel_btn.clicked.connect(self.cancelRequested.emit)
        self.cancel_btn.setEnabled(False)
        action_row(layout, (self.prepare_btn, "Runtime setup"),
                   (self.compile_btn, "Compile draft"), (self.cancel_btn, "Cancel"))

        layout.addSpacing(6)
        heading("Export and human approval")
        self.draft_note = note("Open an original draft and choose CVPR or ICLR to export sources.")
        self.export_btn = QPushButton("Export source project")
        self.export_btn.setObjectName("labsExportManuscript")
        self.export_btn.clicked.connect(self.exportRequested.emit)
        self.public_btn = QPushButton("Export public ZIP")
        self.public_btn.setObjectName("labsExportPublicZip")
        self.public_btn.clicked.connect(self.publicRequested.emit)
        self.approve_btn = QPushButton("Record human submission approval")
        self.approve_btn.setObjectName("labsApproveSubmission")
        self.approve_btn.clicked.connect(self.approvalRequested.emit)
        action_row(layout, (self.export_btn, "Export source"), (self.public_btn, "Public ZIP"),
                   (self.approve_btn, "Record approval"))
        self.assets = QTreeWidget()
        self.assets.setAccessibleName("Generated assets for explicit consent")
        self.assets.setHeaderLabels(["Generated asset", "Hash"])
        self.assets.setColumnWidth(0, 220)
        self.assets.setMinimumHeight(110)
        self.assets.setMaximumHeight(166)
        layout.addWidget(self.assets)
        self.grant_scope = QComboBox()
        self.grant_scope.addItems(["public_export", "human_review"])
        field("Consent scope", self.grant_scope)
        self.recipient = QLineEdit("public")
        field("Recipient", self.recipient)
        self.reviewer = QLineEdit()
        self.reviewer.setPlaceholderText("Human reviewer name")
        field("Reviewer", self.reviewer)
        self.grant_btn = QPushButton("Grant checked generated assets")
        self.grant_btn.clicked.connect(self.grantAssetsRequested.emit)
        layout.addWidget(self.grant_btn, 0, Qt.AlignLeft)

        layout.addSpacing(6)
        heading("Authoring status")
        self.status = QTextEdit()
        self.status.setAccessibleName("Authoring status details")
        self.status.setReadOnly(True)
        self.status.setLineWrapMode(QTextEdit.WidgetWidth)
        self.status.setMinimumHeight(122)
        layout.addWidget(self.status)
        layout.addStretch(1)

        for widget in (self.venue, self.plot_kind, self.comparison, self.plot_btn, self.runtime_backend, self.image,
                       self.prepare_btn, self.compile_btn, self.cancel_btn, self.export_btn, self.public_btn,
                       self.approve_btn, self.grant_scope, self.recipient, self.reviewer, self.grant_btn):
            widget.setMinimumHeight(36)
            widget.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        configure_labs_tool_scroll(self, body, "Export and formatting controls")
        self.set_status({"status": "not_requested", "rules_status": "rules_unverified"})
        self._busy = self._eligible = self._compiled = False
        self.set_busy(False)

    def _profile_changed(self,value):
        self.approval=None
        self.record={**self.record,'status':'profile_changed','publication_ready':False,
                     'message':'Venue change invalidates manuscript/export review; existing measurement receipts remain intact.'}
        self.status.setPlainText(json.dumps(self.record,ensure_ascii=False,indent=2));self.profileChanged.emit(value)

    def set_status(self,record:dict)->None:
        identity=lambda r:(r.get('profile_sha256'),r.get('source_files'),r.get('pdf_sha256'),r.get('asset_hashes'))
        if self.record and identity(self.record)!=identity(record):self.approval=None
        self.record=dict(record)
        self.status.setPlainText(json.dumps(record,ensure_ascii=False,indent=2))
        self.rules.setText(str(record.get('rules_status','rules_unverified'))+' — compilation is separate from scientific validity and human approval.')

    def set_export_state(self, eligible, compiled, message):
        self._eligible, self._compiled = eligible, compiled
        self.draft_note.setText(message)
        self._update_exports()

    def _update_exports(self):
        enabled = self._eligible and not self._busy
        self.export_btn.setEnabled(enabled)
        self.compile_btn.setEnabled(enabled)
        self.public_btn.setEnabled(enabled and self._compiled)
        self.approve_btn.setEnabled(enabled and self._compiled)

    def set_busy(self,busy):
        self._busy = busy
        for widget in (self.venue,self.plot_kind,self.plot_btn,self.comparison,self.runtime_backend,self.image,self.prepare_btn,
                       self.assets,self.grant_scope,
                       self.recipient,self.reviewer,self.grant_btn):widget.setEnabled(not busy)
        self.cancel_btn.setEnabled(busy)
        self._update_exports()


class AuthoringController:
    def __init__(self,window,panel):
        self.window=window;self.panel=panel;self.worker=None;self.stop_flag={'stop':False}
        self.project=None;self.validation=None;self.package=None;self.context_run=None;self.close_when_done=False
        panel.exportRequested.connect(self.export);panel.approvalRequested.connect(self.approve)
        panel.publicRequested.connect(lambda: self._action(self._export_public))
        panel.runtimeRequested.connect(self.runtime_help);panel.cancelRequested.connect(self.cancel)
        panel.profileChanged.connect(self.change_profile)
        panel.grantAssetsRequested.connect(lambda:self._action(self.grant_assets))
        self.refresh_draft()

    def _invalidate(self):
        self.project = self.validation = self.package = self.panel.approval = None
        self.panel.assets.clear()

    def refresh_draft(self):
        raw = getattr(self.window, "_crew_run_dir", "")
        run = Path(raw).absolute() if raw else None
        if run != self.context_run:
            self.context_run = run
            self._invalidate()
            self.panel.set_status({"status": "not_requested", "publication_ready": False})
        reason = ""
        if run and getattr(self.window, "_crew_run_read_only", False):
            reason = "Open read-only: restore this run before exporting conference files."
        elif not run or not getattr(self.window, "_crew_report", "").strip():
            reason = "Open a saved draft first."
        elif getattr(self.window, "_report_version_key", "") != "original":
            reason = "Conference files require the original draft. Select Original draft in Review."
        elif self.panel.venue.currentText() == "generic":
            reason = "Choose CVPR or ICLR for conference files."
        compiled = (self.validation or {}).get("status") == "compiled"
        hint = ("Public ZIP and approval require current public export grants." if compiled else
                "Compile the original draft before exporting a public ZIP or recording approval.")
        self.panel.set_export_state(not reason, compiled, reason or "Original draft. " + hint)
        return reason

    def _action(self,fn):
        try:return fn()
        except (ValueError,PermissionError,OSError,KeyError) as exc:
            self.panel.set_status({'status':'needs_attention','error':str(exc),'rules_status':'rules_unverified','publication_ready':False})

    def _run(self):
        from .research_project import unlinked
        raw=getattr(self.window,'_crew_run_dir','')
        if not raw:raise ValueError('Open a saved research run first')
        if getattr(self.window,'_crew_run_read_only',False):
            raise PermissionError('Open read-only: use “Restore as new run” before authoring or granting assets')
        run=Path(raw).absolute();unlinked(run.parent,run.name)
        from .workspace_branch import writable_checkpoint
        writable_checkpoint(run)
        self.refresh_draft()
        return run

    def change_profile(self,value):
        self._invalidate()
        self.refresh_draft()
        if getattr(self.window,'_crew_run_read_only',False):return
        materials=self.window.workspace_panel.research_panel
        if materials.project is not None and not self.window._workspace_busy():
            materials.project['venue_profile']=value
            materials.findings.setPlainText('Venue changed. Save the project before a new manuscript run; observation receipts are preserved.')

    def runtime_help(self):
        self.panel.set_status({'status':'runtime_not_prepared','rules_status':'rules_unverified',
            'message':'Build setup is explicit. tools/research_worker/build_runtime.py requires a reviewed prepared lock, '
                      'an already-local digest-pinned Python/TeX image and exact tool version identities. '
                      'Run it with --lock <reviewed-lock.json> --output <new-runtime.json>, then paste the returned image digest. '
                      'Choose the Docker engine that holds the image. WSL requires a local Windows drive and Ubuntu. '
                      'No pull, installation, image build or host compiler is triggered by this panel.'})

    def _start(self,worker,done):
        if self.worker is not None and self.worker.isRunning():raise ValueError('An authoring job is active')
        self.worker=worker;self.window._set_workspace_busy(True)
        worker.done.connect(lambda result:self._action(lambda:done(result)))
        def finished():
            self.worker=None;self.window._set_workspace_busy(False)
            if self.close_when_done:self.window.close()
        worker.finished.connect(finished);worker.start()

    def cancel(self):self.stop_flag['stop']=True

    def can_close(self):
        if self.worker is None or not self.worker.isRunning():return True
        self.close_when_done=True;self.cancel();return False

    def plot(self):return self._action(self._plot)

    def _plot(self):
        from .research_project import unlinked,read_record
        from .research_results import verify_approval
        from . import research_figures as FIG
        from .workers import Worker
        run=self._run()
        registry=json.loads(read_record(unlinked(run,'research/registry.json')))
        approval=json.loads(read_record(unlinked(run,'research/approval.json')))
        verify_approval(registry,approval,approval['inventory_sha256'])
        text,ok=QInputDialog.getText(self.panel,'Explicit plot selection','Comma-separated approved observation IDs:',text=','.join(approval['selected_ids']))
        if not ok:return
        ids=[sid.strip() for sid in text.split(',') if sid.strip()]
        bank={row['id']:row for row in registry['observations']}
        if not ids or set(ids)-set(approval['selected_ids']):raise ValueError('Select approved observation IDs')
        first=bank[ids[0]];kind=self.panel.plot_kind.currentText()
        recipe={'kind':kind,'observation_ids':ids,'x_label':'Supplied observation' if kind=='bar' else 'Supplied seed',
                'x_unit':'category' if kind=='bar' else 'seed','y_label':first['metric'],'y_unit':first['unit'],
                'comparison':self.panel.comparison.isChecked()}
        if kind=='line':recipe['x_field']='seed'
        path=run/('figure-'+uuid4().hex[:12]+'.png')
        worker=Worker(FIG.render_plot,registry,approval,recipe,path)
        worker.failed.connect(lambda error:self.panel.set_status({'status':'plot_failed','error':error}))
        def complete(record):
            from .research_project import canonical,unlinked
            from .crew_research import _optional
            from .workspace import atomic_write
            figures=_optional(run,'research/figures.json',{})
            figures[path.stem]=record
            atomic_write(unlinked(run,'research/figures.json'),canonical(figures))
            contract=_optional(run,'research/manuscript_contract.json')
            if contract is not None:
                from .research_project import sha
                old=contract['sha256']
                atomic_write(unlinked(run,'research/contract-history/'+old+'.json'),canonical(contract))
                contract['figures'][path.stem]=record
                for section in contract['sections']:
                    if 'result' in section['title'].lower():section['figure_ids'].append(path.stem)
                contract['sha256']=sha({k:v for k,v in contract.items() if k!='sha256'})
                atomic_write(unlinked(run,'research/manuscript_contract.json'),canonical(contract))
            self.panel.set_status({'status':'plot_rendered','figure':record,
                'message':'Local-only plot saved. Using it in a manuscript requires a figure contract and separate export consent.'})
            self.package=None;self.validation=None;self.panel.approval=None
        self._start(worker,complete)

    def _source_project(self, *, existing=False):
        from .research_project import unlinked,read_record
        from . import crew_latex as LATEX,crew_report_contract as C
        from .venue_profiles import resolve_profile
        reason = self.refresh_draft()
        if reason:
            raise ValueError(reason)
        run=self._run();profile=resolve_profile(self.panel.venue.currentText())
        if profile['template'] is None:raise ValueError('Choose CVPR/ICLR for conference source export; ordinary Markdown export remains available')
        report=read_record(unlinked(run,'08_report.md')).decode('utf8')
        if report.replace("\r\n", "\n").replace("\r", "\n") != self.window._crew_report:
            self._invalidate()
            self.refresh_draft()
            raise ValueError("Original draft changed. Reopen the saved run.")
        if self.project is not None:
            from .research_export import _sources
            from .research_project import sha
            manifest,_,_=_sources(self.project,profile)
            changed=manifest.get('source_report_sha256')!=sha(report.encode('utf8'))
            changed=changed or any(sha(read_record(unlinked(run,rel)))!=h for rel,h in manifest.get('source_figure_hashes',{}).items())
            if not changed:return self.project,profile
            self._invalidate()
            self.refresh_draft()
        if existing:
            raise ValueError("Export the current source project first.")
        papers=json.loads(read_record(unlinked(run,'01_papers.json'))) if (run/'01_papers.json').is_file() else []
        local_inputs=json.loads(read_record(unlinked(run,'00_workspace_inputs.json'))) if (run/'00_workspace_inputs.json').is_file() else []
        proxy=SimpleNamespace(dir=run,papers=papers,local_inputs=local_inputs)
        papers=C.registry(proxy)
        output=unlinked(run,'conference/draft-'+uuid4().hex)
        LATEX.export_project(report,papers,output,profile['template'],figure_base=run)
        contract_path=unlinked(run,'research/manuscript_contract.json')
        if contract_path.is_file():
            from .research_export import bind_scientific_export
            from .research_figures import validate_figure
            contract=json.loads(read_record(contract_path))
            registry=json.loads(read_record(unlinked(run,'research/registry.json')))
            approval=json.loads(read_record(unlinked(run,'research/approval.json')))
            for figure in contract.get('figures',{}).values():
                validate_figure(figure,registry,run)
            bind_scientific_export(output,report,registry,approval,contract)
        self.project=output;return output,profile

    def show_assets(self):
        from .research_project import sha
        self.panel.assets.clear()
        if self.project is None:return
        from .research_export import _sources
        from .venue_profiles import resolve_profile
        _,_,files=_sources(self.project,resolve_profile(self.panel.venue.currentText()))
        hashes={name:sha(data) for name,data in files.items()}
        if self.validation and self.validation.get('status')=='compiled':hashes['main.pdf']=self.validation['pdf_sha256']
        for name,h in hashes.items():
            item=QTreeWidgetItem([name,h[:16]+'…']);item.setCheckState(0,Qt.Unchecked)
            item.setData(0,Qt.UserRole,{'id':name,'kind':'manuscript_asset','sha256':h});self.panel.assets.addTopLevelItem(item)

    def grant_assets(self):
        self._source_project(existing=True)
        from . import research_sharing as S
        from .research_project import canonical,unlinked,read_record
        run=self._run();base=Path(json.loads(read_record(unlinked(run,'context/checkpoint.json')))['workspace_root'])
        selected=[self.panel.assets.topLevelItem(i) for i in range(self.panel.assets.topLevelItemCount())
                  if self.panel.assets.topLevelItem(i).checkState(0)==Qt.Checked]
        if not selected:raise ValueError('Check the exact generated assets to share')
        from . import sharing_store as SS
        chosen=[item.data(0,Qt.UserRole) for item in selected]
        scope=self.panel.grant_scope.currentText(); recipient=self.panel.recipient.text()
        reviewer=self.panel.reviewer.text()
        def mutate(store):
            for art in chosen:
                store=S.grant(store,art,scope,recipient,reviewer=reviewer,
                              granted_at=datetime.now(timezone.utc).isoformat())
            return store
        # Authoring has no cached panel stamp; the lock serializes the read/modify/write
        # and the monotonic rev still detects later stale checks.
        SS.update_store(base,mutate)
        for item in selected:item.setCheckState(0,Qt.Unchecked)
        self.panel.status.append('Explicit generated-asset grants saved. Provider consent was not inherited.')

    def compile(self):return self._action(self._compile)

    def _compile(self):
        from .workers import ResearchExportWorker
        project,profile=self._source_project();self.stop_flag={'stop':False}
        worker=ResearchExportWorker(project,profile,self.panel.image.text().strip(),self.stop_flag,
                                    runtime_backend=self.panel.runtime_backend.currentData())
        worker.progress.connect(self.panel.set_status)
        def complete(result):
            if self.project != project:
                return
            self.validation=result;self.package=None;self.panel.approval=None;self.panel.set_status(result);self.show_assets()
            self.refresh_draft()
        self._start(worker,complete)

    def _grants(self):
        from .crew_research import _optional
        from .research_sharing import empty_store
        from .research_project import unlinked,read_record
        run=self._run();checkpoint=unlinked(run,'context/checkpoint.json')
        if not checkpoint.is_file():raise ValueError('Publication needs a run-bound workspace and explicit artifact export grants')
        base=Path(json.loads(read_record(checkpoint))['workspace_root'])
        return _optional(base,'research_sharing.json',empty_store())

    def export(self):return self._action(self._export)

    def _export(self):
        project,profile=self._source_project()
        self.show_assets()
        self.panel.set_status({'status':'sources_exported','project':str(project),'rules_status':profile['rules_status'],
                               'message':'Source project exported from the original draft.'})

    def _compiled_project(self):
        project, _ = self._source_project(existing=True)
        if (self.validation or {}).get("status") != "compiled":
            raise ValueError("Compile a fresh manuscript package first.")
        return project, self.validation

    def _export_public(self):
        from .research_export import write_public_package
        project, validation = self._compiled_project()
        destination,_=QFileDialog.getSaveFileName(self.panel,'New public manuscript package',str(project.parent/'manuscript.zip'),'ZIP (*.zip)')
        if not destination:return
        if self._compiled_project() != (project, validation):
            raise ValueError("The selected manuscript changed. Choose the destination again.")
        # Public grants are intentionally not inferred from earlier provider consent.
        result=write_public_package(project,validation,grants=self._grants(),recipient='public',
                    destination=Path(destination),current_grants=self._grants)
        self.package=result['manifest'];self.panel.set_status({'status':'public_package_exported','path':result['path'],
            'package_sha256':self.package['sha256'],'rules_status':self.package['rules_status'],'publication_ready':False})

    def approve(self):return self._action(self._approve)

    def _approve(self):
        from .research_export import publication_manifest,approve_submission
        project, validation = self._compiled_project()
        package=publication_manifest(project,validation,grants=self._grants(),recipient='public')
        reviewer,ok=QInputDialog.getText(self.panel,'Named human submission decision','Reviewer name for this exact package:')
        if not ok:return
        if (self._compiled_project() != (project, validation) or
                publication_manifest(project, validation, grants=self._grants(), recipient='public') != package):
            raise ValueError("The manuscript changed during approval. Review it again.")
        approval=approve_submission(package,reviewer=reviewer,approved_at=datetime.now(timezone.utc).isoformat())
        from .research_project import canonical
        from .workspace import atomic_write
        target=self.project/('submission-approval-'+uuid4().hex+'.json')
        atomic_write(target,canonical(approval))
        self.panel.set_status({'status':'human_approval_recorded','approval':approval,'rules_status':package['rules_status'],
                               'message':'No conference submission was performed. Artifact changes invalidate this decision.'})
        self.panel.approval=approval
