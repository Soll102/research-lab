"""Minimal native project validation, human approval and independent consent UI."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QLineEdit,QPushButton,
    QComboBox,QTableWidget,QTableWidgetItem,QTextEdit,QTreeWidget,QTreeWidgetItem,QCheckBox,
    QAbstractItemView,QMessageBox)

from . import research_project as P, research_results as R, research_sharing as S, crew_research as CR, workspace as WS


class ResearchMaterialsPanel(QWidget):
    projectChanged=Signal(object)
    approvalChanged=Signal(object)

    def __init__(self,base:Path|None,parent=None):
        super().__init__(parent)
        self.base=Path(base) if base else None
        self.relative=''; self.project=None; self.inventory=None; self.registry=None; self.preview=None
        self.project_state={'sharing':S.empty_store(),'approval':None}
        v=QVBoxLayout(self)
        v.addWidget(QLabel('Research project — validation is offline. Approval and sharing are separate.'))
        self.use_project=QCheckBox('Use this typed research project for the next run')
        self.use_project.setChecked(False); v.addWidget(self.use_project)
        row=QHBoxLayout(); self.project_path=QLineEdit('research_project.json')
        self.load_btn=QPushButton('Load project'); self.load_btn.clicked.connect(lambda:self._action(lambda:self.load_project(self.project_path.text())))
        row.addWidget(self.project_path); row.addWidget(self.load_btn); v.addLayout(row)
        row=QHBoxLayout(); self.project_id=QLineEdit(); self.project_id.setPlaceholderText('project-id')
        self.mode=QComboBox(); self.mode.addItems(P.MODES)
        row.addWidget(self.project_id); row.addWidget(self.mode); v.addLayout(row)
        self.question=QLineEdit(); self.question.setPlaceholderText('Saved project research question'); v.addWidget(self.question)
        self.materials=QTableWidget(0,5); self.materials.setHorizontalHeaderLabels(['ID','Role','Relative path','Format','CSV mapping JSON'])
        self.materials.setToolTip('Supported roles: '+', '.join(P.ROLES)+'. Paths stay inside the workspace. CSV mappings use column or literal only.')
        self.materials.setMinimumHeight(115); v.addWidget(self.materials)
        row=QHBoxLayout()
        self.add_btn=QPushButton('Add material'); self.add_btn.clicked.connect(lambda:self.materials.insertRow(self.materials.rowCount()))
        self.remove_btn=QPushButton('Remove row'); self.remove_btn.clicked.connect(lambda:self.materials.removeRow(self.materials.currentRow()))
        self.save_btn=QPushButton('Save project'); self.save_btn.clicked.connect(lambda:self._action(self.save_project))
        self.validate_btn=QPushButton('Validate / freeze'); self.validate_btn.clicked.connect(lambda:self._action(self.validate_inputs))
        for b in (self.add_btn,self.remove_btn,self.save_btn,self.validate_btn):row.addWidget(b)
        v.addLayout(row)
        self.findings=QTextEdit(); self.findings.setReadOnly(True); self.findings.setMaximumHeight(100); v.addWidget(self.findings)
        self.observations=QTreeWidget(); self.observations.setHeaderLabels(['Approve observation','Value / unit','Status']); v.addWidget(self.observations)
        row=QHBoxLayout(); self.reviewer=QLineEdit(); self.reviewer.setPlaceholderText('Human reviewer name (required)')
        self.approve_btn=QPushButton('Approve checked observations'); self.approve_btn.clicked.connect(lambda:self._action(self.approve_selected))
        row.addWidget(self.reviewer); row.addWidget(self.approve_btn); v.addLayout(row)
        self.artifacts=QTreeWidget(); self.artifacts.setHeaderLabels(['Share selected artifacts','Hash']); self.artifacts.setSelectionMode(QAbstractItemView.ExtendedSelection)
        v.addWidget(self.artifacts)
        row=QHBoxLayout(); self.scope=QComboBox(); self.scope.addItems(S.SCOPES)
        from . import providers
        try: recipient = providers.current_config().recipient
        except ValueError: recipient = ''
        self.recipient=QLineEdit(recipient); self.recipient.setPlaceholderText('Exact recipient')
        self.grant_btn=QPushButton('Grant selected'); self.grant_btn.clicked.connect(lambda:self._action(self.grant_selected))
        row.addWidget(self.scope); row.addWidget(self.recipient); row.addWidget(self.grant_btn); v.addLayout(row)
        self.derivations=QCheckBox('Also permit future generated context from authorized ancestors in this run')
        self.derivations.setChecked(False); v.addWidget(self.derivations)
        self.grants=QTreeWidget(); self.grants.setHeaderLabels(['Existing grant','Scope / recipient','State']); self.grants.setMaximumHeight(110); v.addWidget(self.grants)
        self.revoke_btn=QPushButton('Revoke selected grant'); self.revoke_btn.clicked.connect(lambda:self._action(self.revoke_selected)); v.addWidget(self.revoke_btn)
        self.notice=QLabel('Revocation prevents later sends/exports; previously transmitted data cannot be recalled. Raw materials and derived observations have separate grants.')
        self.notice.setWordWrap(True); self.notice.setObjectName('hint'); v.addWidget(self.notice)
        from .budget import FREE_MODELS
        self.capability=QLabel('Validated free models available; model/vision policy is rechecked at send.' if FREE_MODELS else
                              'No validated free model available. Offline validation still works.')
        self.capability.setWordWrap(True); v.addWidget(self.capability)
        self.set_busy(False)

    def _action(self,fn):
        try:fn()
        except (ValueError,PermissionError,OSError,KeyError) as exc:
            self.findings.setPlainText(str(exc))

    def set_base(self,base):
        base=Path(base) if base else None
        if self.base==base:return
        self.base=base; self.use_project.setChecked(False); self.relative=''; self.project=None; self.inventory=None; self.registry=None
        self.project_state={'sharing':S.empty_store(),'approval':None}
        self.observations.clear(); self.artifacts.clear(); self.grants.clear(); self.materials.setRowCount(0)
        self.project_id.clear(); self.question.clear(); self.findings.clear()

    def _base(self):
        if self.base is None or not self.base.is_dir():raise ValueError('Choose an available workspace first')
        return self.base

    def load_project(self,relative:str)->None:
        p=P.load_project(self._base(),relative)
        if p is None:raise ValueError('Project file is missing; enter project fields and save a new project')
        self.relative=relative; self.project_path.setText(relative); self.project=p
        self.project_id.setText(p['project_id']); self.question.setText(p['question']); self.mode.setCurrentText(p['mode'])
        self.materials.setRowCount(len(p['materials']))
        for row,m in enumerate(p['materials']):
            for col,key in enumerate(('id','role','path','format','mapping')):
                self.materials.setItem(row,col,QTableWidgetItem(json.dumps(m[key]) if key=='mapping' and key in m else str(m.get(key,''))))
        self.project_state={'sharing':CR._optional(self.base,'research_sharing.json',S.empty_store()),
                            'approval':CR._optional(self.base,'research_approval.json')}
        S.validate_store(self.project_state['sharing']); self._show_grants()
        self.inventory=None; self.registry=None; self.observations.clear(); self.artifacts.clear()
        self.projectChanged.emit({'project_file':relative,'mode':p['mode'],'question':p['question'],
                                  'venue_profile':p.get('venue_profile','generic')})
        self.use_project.setChecked(True)

    def _editor_project(self):
        materials=[]
        for row in range(self.materials.rowCount()):
            cells=[self.materials.item(row,c).text().strip() if self.materials.item(row,c) else '' for c in range(5)]
            entry=dict(zip(('id','role','path'),cells[:3]))
            if cells[3]:entry['format']=cells[3]
            if cells[4]:entry['mapping']=json.loads(cells[4])
            materials.append(entry)
        p={k:v for k,v in (self.project or {}).items() if k in ('cutoff','venue_profile')}
        p.update(schema=1,project_id=self.project_id.text(),question=self.question.text(),mode=self.mode.currentText(),materials=materials)
        return P.validate_project(p)

    def save_project(self):
        p=self._editor_project(); path=P.unlinked(self._base(),self.project_path.text())
        # Existing approvals/grants remain in history; hashes make them stale.
        WS.atomic_write(path,P.canonical(p)); self.load_project(self.project_path.text())
        self.findings.setPlainText('Project saved. Validate inputs and record fresh approval/consent after any hash change.')

    def validate_inputs(self)->dict:
        p=self._editor_project()
        saved=P.load_project(self._base(),self.project_path.text())
        if p!=saved:raise ValueError('Save the explicit project/mode/mapping changes before validation')
        self.project=p; self.relative=self.project_path.text()
        self.preview=self.base/'runs'/('material-review-'+uuid4().hex)
        self.inventory,self.registry=CR.prepare_bundle(p,self.base,self.preview)
        self.observations.clear()
        for row in self.registry['observations']:
            item=QTreeWidgetItem([row['id'],str(row['value'])+' '+str(row.get('unit')),row['trial_status']])
            item.setData(0,Qt.UserRole,row['id']); item.setCheckState(0,Qt.Unchecked); self.observations.addTopLevelItem(item)
        self.findings.setPlainText(json.dumps(self.registry['issues'],ensure_ascii=False,indent=2) or 'No findings')
        self._show_artifacts()
        return {'project':p,'inventory':self.inventory,'registry':self.registry}

    def _persist(self,name,value):
        WS.atomic_write(P.unlinked(self._base(),name+'.json'),P.canonical(value))

    def approve_selected(self):
        if self.registry is None:raise ValueError('Validate the input snapshots first')
        ids=[self.observations.topLevelItem(i).data(0,Qt.UserRole) for i in range(self.observations.topLevelItemCount())
             if self.observations.topLevelItem(i).checkState(0)==Qt.Checked]
        a=R.approve_registry(self.registry,ids,reviewer=self.reviewer.text(),approved_at=datetime.now(timezone.utc).isoformat(),
                             inventory_sha256=self.inventory['sha256'])
        self._persist('research_approval',a); self.project_state['approval']=a
        self._show_artifacts(); self.approvalChanged.emit(a)
        self.findings.setPlainText(R.render_observations(self.registry,ids)+'\n\n'+json.dumps(a['trial_context'],ensure_ascii=False,indent=2))

    def _show_artifacts(self):
        self.artifacts.clear()
        if not self.project or not self.inventory:return
        bank=[('Project question / mode',S.artifact('project',self.project['project_id'],self.project))]
        bank += [('Raw '+m['id']+' ('+m['role']+')',{'kind':'raw','id':m['id'],'sha256':m['sha256']}) for m in self.inventory['materials']]
        a=self.project_state['approval']
        if a:
            try:R.verify_approval(self.registry,a,self.inventory['sha256'])
            except ValueError:a=None
        if a:
            bank += [('Observation '+row['id'],S.artifact('observation',row['id'],row))
                     for row in R.selected_rows(self.registry,a['selected_ids'])]
            bank += [('Required trial context '+str(i+1),S.artifact('trial_context',f'trial-{i+1}',ctx))
                     for i,ctx in enumerate(a['trial_context'])]
        for label,artifact in bank:
            item=QTreeWidgetItem([label,artifact['sha256'][:16]+'…']); item.setData(0,Qt.UserRole,artifact); self.artifacts.addTopLevelItem(item)

    def grant_selected(self):
        items=self.artifacts.selectedItems()
        if not items:raise ValueError('Select the exact artifacts to share')
        store=self.project_state['sharing']
        for item in items:
            store=S.grant(store,item.data(0,Qt.UserRole),self.scope.currentText(),self.recipient.text(),
                reviewer=self.reviewer.text(),granted_at=datetime.now(timezone.utc).isoformat(),
                allow_run_derivations=self.derivations.isChecked())
        self._persist('research_sharing',store); self.project_state['sharing']=store
        self.artifacts.clearSelection(); self._show_grants()

    def _show_grants(self):
        self.grants.clear(); store=self.project_state['sharing']
        for g in store['grants']:
            item=QTreeWidgetItem([g['artifact']['kind']+': '+g['artifact']['id'],g['scope']+' / '+g['recipient'],
                                  'active' if S._active(store,g) else 'revoked/inactive'])
            item.setData(0,Qt.UserRole,g['id']); self.grants.addTopLevelItem(item)

    def revoke_selected(self):
        item=self.grants.currentItem()
        if item is None:raise ValueError('Select the grant to revoke')
        store=S.revoke(self.project_state['sharing'],item.data(0,Qt.UserRole),revoked_at=datetime.now(timezone.utc).isoformat())
        self._persist('research_sharing',store); self.project_state['sharing']=store; self._show_grants()

    def start_options(self):
        if not self.use_project.isChecked():return {}
        if not self.relative:raise ValueError('Load or save a project before using project mode')
        if self._editor_project()!=P.load_project(self._base(),self.relative):raise ValueError('Save project edits first')
        if self.registry is None:raise ValueError('Validate research materials before starting')
        inventory,registry=CR.prepare_bundle(self.project,self.base,self.preview)
        approval=CR._optional(self.base,'research_approval.json')
        sharing=CR._optional(self.base,'research_sharing.json',S.empty_store())
        from .providers import current_config
        S.provider_projection(self.project,inventory,registry,approval,sharing,recipient=current_config().recipient)
        return {'project_file':self.relative,'research_mode':self.project['mode'],'question':self.project['question']}

    def set_busy(self,busy:bool)->None:
        for widget in (self.use_project,self.project_path,self.load_btn,self.project_id,self.mode,self.question,self.materials,
             self.add_btn,self.remove_btn,self.save_btn,self.validate_btn,self.observations,self.reviewer,
             self.approve_btn,self.artifacts,self.scope,self.recipient,self.derivations,self.grant_btn,self.grants,self.revoke_btn):
            widget.setEnabled(not busy)
