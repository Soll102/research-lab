"""Additive native conference/plot/export controls and their local controller."""
from __future__ import annotations

from datetime import datetime,timezone
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from PySide6.QtCore import Signal,Qt
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QComboBox,QPushButton,
    QLineEdit,QTextEdit,QCheckBox,QInputDialog,QFileDialog,QMessageBox,QTreeWidget,QTreeWidgetItem)


class ConferenceAuthoringPanel(QWidget):
    exportRequested=Signal()
    approvalRequested=Signal()
    runtimeRequested=Signal()
    cancelRequested=Signal()
    profileChanged=Signal(str)
    grantAssetsRequested=Signal()

    def __init__(self,on_plot,on_compile,parent=None):
        super().__init__(parent);self.record={};self.approval=None
        v=QVBoxLayout(self)
        title=QLabel('Conference authoring — evidence, rendering and human decisions stay distinct.')
        title.setWordWrap(True);v.addWidget(title)
        self.venue=QComboBox();self.venue.setObjectName('labsVenueProfile')
        self.venue.addItems(['generic','cvpr-2027-review','iclr-2026-review']);v.addWidget(self.venue)
        self.venue.currentTextChanged.connect(self._profile_changed)
        self.rules=QLabel('rules_unverified — no submission page limit is inferred from a style name.')
        self.rules.setWordWrap(True);v.addWidget(self.rules)
        row=QHBoxLayout();self.plot_kind=QComboBox();self.plot_kind.addItems(['bar','line'])
        self.plot_btn=QPushButton('Render local plot');self.plot_btn.setObjectName('labsRenderPlot');self.plot_btn.clicked.connect(on_plot)
        row.addWidget(self.plot_kind);row.addWidget(self.plot_btn);v.addLayout(row)
        self.comparison=QCheckBox('Declare a matched-condition comparison (unknown/mismatched conditions will block it)')
        self.comparison.setChecked(False);v.addWidget(self.comparison)
        self.image=QLineEdit();self.image.setPlaceholderText('Prepared local image digest: sha256:…');v.addWidget(self.image)
        row=QHBoxLayout();self.prepare_btn=QPushButton('Runtime setup instructions');self.prepare_btn.clicked.connect(self.runtimeRequested.emit)
        self.compile_btn=QPushButton('Compile isolated draft');self.compile_btn.setObjectName('labsCompileDraft');self.compile_btn.clicked.connect(on_compile)
        self.cancel_btn=QPushButton('Cancel compile');self.cancel_btn.clicked.connect(self.cancelRequested.emit);self.cancel_btn.setEnabled(False)
        for b in (self.prepare_btn,self.compile_btn,self.cancel_btn):row.addWidget(b)
        v.addLayout(row)
        self.export_btn=QPushButton('Export manuscript / public package');self.export_btn.setObjectName('labsExportManuscript')
        self.export_btn.clicked.connect(self.exportRequested.emit);v.addWidget(self.export_btn)
        self.approve_btn=QPushButton('Record human submission approval');self.approve_btn.setObjectName('labsApproveSubmission')
        self.approve_btn.clicked.connect(self.approvalRequested.emit);v.addWidget(self.approve_btn)
        self.assets=QTreeWidget();self.assets.setHeaderLabels(['Explicit export/review consent','Hash']);self.assets.setMaximumHeight(130);v.addWidget(self.assets)
        row=QHBoxLayout();self.grant_scope=QComboBox();self.grant_scope.addItems(['public_export','human_review'])
        self.recipient=QLineEdit('public');self.reviewer=QLineEdit();self.reviewer.setPlaceholderText('Human reviewer name')
        row.addWidget(self.grant_scope);row.addWidget(self.recipient);row.addWidget(self.reviewer);v.addLayout(row)
        self.grant_btn=QPushButton('Grant checked generated assets');self.grant_btn.clicked.connect(self.grantAssetsRequested.emit);v.addWidget(self.grant_btn)
        self.status=QTextEdit();self.status.setReadOnly(True);v.addWidget(self.status)
        self.set_status({'status':'not_requested','rules_status':'rules_unverified'})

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

    def set_busy(self,busy):
        for widget in (self.venue,self.plot_kind,self.plot_btn,self.comparison,self.image,self.prepare_btn,
                       self.compile_btn,self.export_btn,self.approve_btn,self.assets,self.grant_scope,
                       self.recipient,self.reviewer,self.grant_btn):widget.setEnabled(not busy)
        self.cancel_btn.setEnabled(busy)


class AuthoringController:
    def __init__(self,window,panel):
        self.window=window;self.panel=panel;self.worker=None;self.stop_flag={'stop':False}
        self.project=None;self.validation=None;self.package=None;self.context_run=None;self.close_when_done=False
        panel.exportRequested.connect(self.export);panel.approvalRequested.connect(self.approve)
        panel.runtimeRequested.connect(self.runtime_help);panel.cancelRequested.connect(self.cancel)
        panel.profileChanged.connect(self.change_profile)
        panel.grantAssetsRequested.connect(lambda:self._action(self.grant_assets))

    def _action(self,fn):
        try:return fn()
        except (ValueError,PermissionError,OSError,KeyError) as exc:
            self.panel.set_status({'status':'needs_attention','error':str(exc),'rules_status':'rules_unverified','publication_ready':False})

    def _run(self):
        from .research_project import unlinked
        raw=getattr(self.window,'_crew_run_dir','')
        if not raw:raise ValueError('Open a saved research run first')
        run=Path(raw).absolute();unlinked(run.parent,run.name)
        if self.context_run!=run:
            self.context_run=run;self.project=None;self.validation=None;self.package=None;self.panel.approval=None
        return run

    def change_profile(self,value):
        self.project=None;self.validation=None;self.package=None
        materials=self.window.workspace_panel.research_panel
        if materials.project is not None and not self.window._workspace_busy():
            materials.project['venue_profile']=value
            materials.findings.setPlainText('Venue changed. Save the project before a new manuscript run; observation receipts are preserved.')

    def runtime_help(self):
        self.panel.set_status({'status':'runtime_not_prepared','rules_status':'rules_unverified',
            'message':'Build setup is explicit. tools/research_worker/build_runtime.py requires a reviewed prepared lock, '
                      'an already-local digest-pinned Python/TeX image and exact tool version identities. '
                      'Run it with --lock <reviewed-lock.json> --output <new-runtime.json>, then paste the returned image digest. '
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

    def _source_project(self):
        from .research_project import unlinked,read_record
        from . import crew_latex as LATEX,crew_report_contract as C
        from .venue_profiles import resolve_profile
        run=self._run();profile=resolve_profile(self.panel.venue.currentText())
        if profile['template'] is None:raise ValueError('Choose CVPR/ICLR for conference source export; ordinary Markdown export remains available')
        report=read_record(unlinked(run,'08_report.md')).decode('utf8')
        if self.project is not None:
            from .research_export import _sources
            from .research_project import sha
            manifest,_,_=_sources(self.project,profile)
            changed=manifest.get('source_report_sha256')!=sha(report.encode('utf8'))
            changed=changed or any(sha(read_record(unlinked(run,rel)))!=h for rel,h in manifest.get('source_figure_hashes',{}).items())
            if not changed:return self.project,profile
            self.project=None;self.validation=None;self.package=None;self.panel.approval=None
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
        from . import research_sharing as S
        from .research_project import canonical,unlinked,read_record
        run=self._run();base=Path(json.loads(read_record(unlinked(run,'context/checkpoint.json')))['workspace_root'])
        selected=[self.panel.assets.topLevelItem(i) for i in range(self.panel.assets.topLevelItemCount())
                  if self.panel.assets.topLevelItem(i).checkState(0)==Qt.Checked]
        if not selected:raise ValueError('Check the exact generated assets to share')
        store=self._grants()
        for item in selected:
            store=S.grant(store,item.data(0,Qt.UserRole),self.panel.grant_scope.currentText(),self.panel.recipient.text(),
                          reviewer=self.panel.reviewer.text(),granted_at=datetime.now(timezone.utc).isoformat())
        from .workspace import atomic_write
        atomic_write(unlinked(base,'research_sharing.json'),canonical(store))
        for item in selected:item.setCheckState(0,Qt.Unchecked)
        self.panel.status.append('Explicit generated-asset grants saved. Provider consent was not inherited.')

    def compile(self):return self._action(self._compile)

    def _compile(self):
        from .workers import ResearchExportWorker
        project,profile=self._source_project();self.stop_flag={'stop':False}
        worker=ResearchExportWorker(project,profile,self.panel.image.text().strip(),self.stop_flag)
        worker.progress.connect(self.panel.set_status)
        def complete(result):
            self.validation=result;self.package=None;self.panel.approval=None;self.panel.set_status(result);self.show_assets()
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
        from .research_export import write_public_package
        project,profile=self._source_project()
        if not self.validation or self.validation.get('status')!='compiled':
            self.show_assets()
            self.panel.set_status({'status':'sources_exported','project':str(project),'rules_status':profile['rules_status'],
                                   'message':'Source project exported. A public PDF package needs fresh isolated compilation and public_export grants.'})
            return
        destination,_=QFileDialog.getSaveFileName(self.panel,'New public manuscript package',str(project.parent/'manuscript.zip'),'ZIP (*.zip)')
        if not destination:return
        # Public grants are intentionally not inferred from earlier provider consent.
        result=write_public_package(project,self.validation,grants=self._grants(),recipient='public',
                    destination=Path(destination),current_grants=self._grants)
        self.package=result['manifest'];self.panel.set_status({'status':'public_package_exported','path':result['path'],
            'package_sha256':self.package['sha256'],'rules_status':self.package['rules_status'],'publication_ready':False})

    def approve(self):return self._action(self._approve)

    def _approve(self):
        from .research_export import publication_manifest,approve_submission
        if self.project is None or self.validation is None:raise ValueError('Compile a fresh manuscript package first')
        package=publication_manifest(self.project,self.validation,grants=self._grants(),recipient='public')
        reviewer,ok=QInputDialog.getText(self.panel,'Named human submission decision','Reviewer name for this exact package:')
        if not ok:return
        approval=approve_submission(package,reviewer=reviewer,approved_at=datetime.now(timezone.utc).isoformat())
        from .research_project import canonical
        from .workspace import atomic_write
        target=self.project/('submission-approval-'+uuid4().hex+'.json')
        atomic_write(target,canonical(approval))
        self.panel.set_status({'status':'human_approval_recorded','approval':approval,'rules_status':package['rules_status'],
                               'message':'No conference submission was performed. Artifact changes invalidate this decision.'})
        self.panel.approval=approval
