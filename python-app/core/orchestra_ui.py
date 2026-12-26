"""Optional engine controls. Selection never installs, executes or sends prompts."""
from __future__ import annotations
import json
from pathlib import Path
from PySide6.QtCore import Signal,QObject,QUrl,Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QComboBox,QPushButton,QLabel,QCheckBox,QLineEdit,QFileDialog,QMessageBox,QScrollArea

from .ui_design import action_row, configure_labs_tool_scroll

class OrchestraControls(QScrollArea):
    engineSelected=Signal(str);setupRequested=Signal();cancelRequested=Signal();diagnosticRequested=Signal();artifactRequested=Signal()
    def __init__(self,parent=None):
        super().__init__(parent);self.record={};body=QWidget();v=QVBoxLayout(body)
        v.setAlignment(Qt.AlignTop)
        self.engine=QComboBox();self.engine.setObjectName('labsEngine');self.engine.setAccessibleName('Research writing engine')
        self.engine.addItem('Labs (default)','labs');self.engine.addItem('PaperOrchestra — adapted, isolated','paper_orchestra_adapted');v.addWidget(self.engine)
        self._busy=False
        self.engine.currentIndexChanged.connect(self._selection_changed)
        self.runtime_help=QLabel('PaperOrchestra options (not required by Labs)')
        self.runtime_help.setWordWrap(True);v.addWidget(self.runtime_help)
        v.addWidget(QLabel('Prepared runtime manifest (JSON)'))
        self.manifest=QLineEdit();self.manifest.setPlaceholderText('Prepared runtime manifest JSON path');self.manifest.setAccessibleName('Prepared engine runtime manifest');v.addWidget(self.manifest)
        from .budget import FREE_MODELS
        self.writer=QComboBox();self.reflection=QComboBox()
        self.writer.setAccessibleName('Adapted writer free model');self.reflection.setAccessibleName('Adapted reflection free vision model')
        for name,model in FREE_MODELS.items():
            if model.vision:self.writer.addItem(name);self.reflection.addItem(name)
        preferred='nvidia/nemotron-3.5-super-vl:free'
        for label,combo in (('Adapted writer model',self.writer),('Adapted reflection model',self.reflection)):
            heading=QLabel(label);heading.setBuddy(combo);v.addWidget(heading)
            combo.setPlaceholderText('No compatible free vision model in My pool')
            combo.setToolTip('Select an enabled, compatible free vision model in Settings > Free model catalog.')
            combo.setCurrentText(preferred);v.addWidget(combo)
        self.execution=QCheckBox('Allow TeX and refinement to run');self.execution.setToolTip('Allow the adapted worker to execute TeX/refinement with the explicitly shared inputs.');self.execution.setAccessibleName('External engine execution consent');v.addWidget(self.execution)
        self.setup=QPushButton('Prepare optional runtime…');self.setup.setObjectName('labsOrchestraSetup');self.setup.clicked.connect(self.setupRequested)
        self.check=QPushButton('Check selected runtime');self.check.clicked.connect(self.diagnosticRequested)
        self.stop=QPushButton('Stop engine');self.stop.setObjectName('labsOrchestraStop');self.stop.clicked.connect(self.cancelRequested);self.stop.setEnabled(False)
        self.open_artifact=QPushButton('Open engine artifact');self.open_artifact.setObjectName('labsOpenEngineArtifact');self.open_artifact.clicked.connect(self.artifactRequested);self.open_artifact.setEnabled(False)
        self.run = QPushButton("Run experimental engine")
        self.run.setMinimumHeight(34)
        action_row(v, (self.setup, "Prepare…"), (self.check, "Check runtime"),
                   (self.stop, "Stop"), (self.open_artifact, "Open artifact"), (self.run, "Run engine"))
        self.status=QLabel('Labs is the default. Optional worker not prepared; no setup or provider request has run.');self.status.setWordWrap(True);v.addWidget(self.status)
        for control in (self.engine,self.manifest,self.writer,self.reflection,self.execution,
                        self.setup,self.check,self.stop,self.open_artifact):
            control.setMinimumHeight(34)
        for combo in (self.engine, self.writer, self.reflection):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(12)
        configure_labs_tool_scroll(self, body, "Experimental engine controls")
        self._update_engine_controls()
    def _update_engine_controls(self):
        adapted=self.engine.currentData()=='paper_orchestra_adapted'
        for w in (self.manifest,self.writer,self.reflection,self.execution,self.setup):
            w.setEnabled(adapted and not self._busy)
        self.engine.setEnabled(not self._busy)
        self.check.setEnabled(not self._busy)
        self.stop.setEnabled(self._busy)
    def _selection_changed(self,_index):
        self.execution.setChecked(False)
        self._update_engine_controls()
        if self.engine.currentData()=='labs':
            self.set_labs_diagnostic()
        else:
            self.status.setText('PaperOrchestra selected. Prepare or select a reviewed runtime manifest, '
                                'and check the selected runtime before starting. No engine job has started.')
        self.engineSelected.emit(self.engine.currentData())
    def set_labs_diagnostic(self):
        self.status.setText('Labs is the built-in research engine. No optional runtime manifest is required. '
                            'Model readiness, quota and permissions are checked separately when starting an AI run. '
                            'No provider request or engine job was started.')
    def set_diagnostic(self,record):
        status=str(record.get('status','unknown'))
        detail=record.get('error') or ('Prepared adapted runtime is available.' if record.get('available')
                                      else 'Adapted runtime availability has not been verified.')
        self.status.setText('PaperOrchestra runtime: '+status+'. '+str(detail))
    def set_job(self,record):
        self.record=record;self.open_artifact.setEnabled(bool(record.get('document')))
        detail='Manuscript needs independent review.' if record.get('document') else 'No manuscript is available.'
        self.status.setText('Adapted engine: '+str(record.get('execution_status','unknown'))+'. '+detail+' '+str(record.get('error') or ''))
    def set_busy(self,busy):
        self._busy=bool(busy);self._update_engine_controls()

class OrchestraController(QObject):
    def __init__(self,window,panel):
        super().__init__(window);self.window=window;self.panel=panel;self.worker=None;self.stop_flag={'stop':False};self.close_when_done=False;self.root=None
        panel.setupRequested.connect(lambda:self.runtime_action(self.setup));panel.diagnosticRequested.connect(lambda:self.runtime_action(self.diagnostic))
        panel.cancelRequested.connect(self.cancel);panel.artifactRequested.connect(lambda:self.action(self.open_artifact))
        panel.engineSelected.connect(lambda _:panel.execution.setChecked(False))
    def action(self,fn):
        try:return fn()
        except (ValueError,PermissionError,OSError,KeyError,TypeError) as exc:self.panel.set_job({'execution_status':'failed','error':str(exc),'document':None})
    def runtime_action(self,fn):
        try:return fn()
        except (ValueError,PermissionError,OSError,KeyError,TypeError) as exc:
            self.panel.set_diagnostic({'status':'unavailable','available':False,'error':str(exc)})
    def launch(self,worker,done):
        if self.window._workspace_busy():raise ValueError('Wait for the active workspace job')
        self.worker=worker;self.window._set_workspace_busy(True)
        worker.done.connect(lambda record:self.action(lambda:done(record)))
        def finished():
            self.worker=None;self.window._set_workspace_busy(False)
            if self.close_when_done:self.window.close()
        worker.finished.connect(finished);worker.start()
    def setup(self):
        if self.panel.engine.currentData()!='paper_orchestra_adapted':
            self.panel.set_labs_diagnostic();return
        from .workers import Worker
        from tools.orchestra_worker.build_runtime import build
        lock,_=QFileDialog.getOpenFileName(self.panel,'Select explicitly reviewed prepared dependency lock','','JSON (*.json)')
        if not lock:return
        output,_=QFileDialog.getSaveFileName(self.panel,'Fresh runtime manifest destination','','JSON (*.json)')
        if not output:return
        consent=QMessageBox.question(self.panel,'Prepare optional adapted runtime','Build an isolated image from the already-local digest-pinned base in this lock? This runs Docker build and exact version checks, with no network, image pull or package installation. It does not permit experiments or provider sharing.')
        if consent!=QMessageBox.Yes:return
        worker=Worker(build,Path(lock),Path(output));worker.failed.connect(lambda _:self.panel.set_diagnostic({'status':'failed','error':'Explicit runtime preparation failed; inspect the selected lock and local Docker setup.'}))
        self.launch(worker,lambda record:(self.panel.manifest.setText(output),self.panel.set_diagnostic({'status':'prepared','available':True})))
    def runtime(self):
        from .research_project import read_record,unlinked
        raw=self.panel.manifest.text().strip()
        if not raw:raise ValueError('Select an explicitly prepared runtime manifest first')
        path=Path(raw).absolute();return json.loads(read_record(unlinked(path.parent,path.name)))
    def diagnostic(self):
        if self.panel.engine.currentData()=='labs':
            self.panel.set_labs_diagnostic();return
        from .workers import Worker
        from .orchestra_jobs import orchestra_runtime_diagnostic
        worker=Worker(orchestra_runtime_diagnostic,self.runtime())
        worker.failed.connect(lambda error:self.panel.set_diagnostic(
            {'status':'unavailable','available':False,'error':str(error)}))
        self.launch(worker,self.panel.set_diagnostic)
    def start(self):return self.action(self._start)
    def _start(self):
        if self.panel.engine.currentData()!='paper_orchestra_adapted':
            self.panel.set_labs_diagnostic();return
        from . import crew_research as C,research_project as P,research_sharing as S,storage
        from .orchestra_jobs import make_orchestra_request
        from .venue_profiles import resolve_profile
        from .workers import ResearchEngineWorker
        materials=self.window.workspace_panel.research_panel
        options=materials.start_options()
        if options.get('research_mode')!='paper_from_existing_results':raise ValueError('Adapted engine requires an approved existing-results project')
        if not self.panel.execution.isChecked():raise PermissionError('Explicit adapted execution consent is unchecked')
        project=P.load_project(materials.base,options['project_file']);approval=P.load_approval(materials.base,options['project_file'],project,materials.inventory);grants=C._optional(materials.base,'research_sharing.json',S.empty_store())
        inventory,registry=C.restore_bundle(project,materials.base,materials.preview)
        inventory={**inventory,'contents':{m['sha256']:P.read_bytes(P.unlinked(materials.preview,m['snapshot'])).decode('utf-8-sig') for m in inventory['materials'] if m['role']!='figure'}}
        sources=[]
        prior=getattr(self.window,'_crew_run_dir','')
        if prior and (Path(prior)/'01_papers.json').is_file():sources=json.loads(P.read_record(P.unlinked(Path(prior),'01_papers.json')))
        request=make_orchestra_request(project,inventory,registry,approval,sources,resolve_profile(project.get('venue_profile') or 'generic'),model=self.panel.writer.currentText(),reflection_model=self.panel.reflection.currentText(),limits={'tokens':100000,'requests':80,'step_seconds':90,'seconds':900},grants=grants)
        request.update(execution_consent=True,runtime_manifest=self.runtime(),project_file=options['project_file'])
        key=storage.get_api_key()
        if not key:raise ValueError('An OpenRouter key is required for an explicitly started engine job')
        self.stop_flag={'stop':False};self.root=materials.base/'runs'/request['job_id']
        worker=ResearchEngineWorker(request,key,self.stop_flag,workspace_base=materials.base,output=self.root)
        worker.progress.connect(lambda record:self.panel.status.setText('Adapted engine: '+str(record)))
        def done(record):
            self.window._crew_run_dir=str(self.root);self.panel.set_job(record)
            if hasattr(self.window,'_quality'):self.window._quality.offer_run(self.root)
        self.launch(worker,done)
    def cancel(self):self.stop_flag['stop']=True
    def can_close(self):
        if self.worker is None or not self.worker.isRunning():return True
        self.close_when_done=True;self.cancel();return False
    def open_artifact(self):
        from .research_project import unlinked,read_record,sha
        if self.root is None:raise ValueError('No engine-owned result is selected')
        document=self.panel.record.get('document') or {};path=unlinked(self.root,document.get('path','missing'))
        if sha(read_record(path))!=document.get('sha256'):raise ValueError('Engine artifact changed')
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
