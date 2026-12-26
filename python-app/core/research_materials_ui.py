"""Minimal native project validation, human approval and independent consent UI."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFormLayout, QFrame, QHeaderView,
    QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea, QSizePolicy,
    QTabWidget, QTableWidget, QTableWidgetItem, QTextEdit, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from . import research_import as RI, research_project as P, research_results as R, research_sharing as S, crew_research as CR, sharing_store as SS, workspace as WS, material_review as MR


class ResearchMaterialsPanel(QWidget):
    projectChanged=Signal(object)
    approvalChanged=Signal(object)

    def __init__(self,base:Path|None,parent=None):
        super().__init__(parent)
        self.base=Path(base) if base else None
        self.relative=''; self.project=None; self.inventory=None; self.registry=None; self.preview=None
        self.confirm_send_preview=None
        self.review_restore_reason=''
        self.project_state={'sharing':S.empty_store(),'sharing_stamp':(0,None),'approval':None}
        root=QVBoxLayout(self)
        root.setContentsMargins(16,14,16,14); root.setSpacing(10)


        self.feedback=QLabel(); self.feedback.setObjectName('researchFeedback')
        self.feedback.setTextFormat(Qt.PlainText)
        self.feedback.setWordWrap(True); self.feedback.setVisible(False); root.addWidget(self.feedback)
        self.steps=QTabWidget(); self.steps.setObjectName('researchSteps')
        self.steps.setDocumentMode(True); self.steps.tabBar().setDrawBase(False)
        self.steps.tabBar().setUsesScrollButtons(True); self.steps.tabBar().setExpanding(False)
        root.addWidget(self.steps,1)

        def add_step(name):
            scroll=QScrollArea(); scroll.setObjectName('researchStepScroll')
            scroll.setFrameShape(QFrame.NoFrame); scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            body=QWidget(); body.setObjectName('researchStepBody')
            layout=QVBoxLayout(body); layout.setContentsMargins(2,10,8,14); layout.setSpacing(12)
            self.steps.addTab(scroll,name); scroll.setWidget(body)
            return layout

        def add_card(layout,title_text,description=''):
            card=QFrame(); card.setObjectName('researchCard')
            card_layout=QVBoxLayout(card); card_layout.setContentsMargins(16,14,16,16); card_layout.setSpacing(10)
            heading=QLabel(title_text); heading.setObjectName('researchSectionTitle'); card_layout.addWidget(heading)
            if description:
                note=QLabel(description); note.setObjectName('researchDescription')
                note.setWordWrap(True); card_layout.addWidget(note)
            layout.addWidget(card)
            return card_layout

        project_layout=add_step('Project')
        project_form=add_card(project_layout,'Project setup',
            'Load a saved project or edit its metadata. Validation runs locally and does not send materials.')
        self.use_project=QCheckBox('Use this project for the next run')
        self.use_project.setChecked(False); self.use_project.setAccessibleName('Use this research project for the next run')
        project_form.addWidget(self.use_project)
        path_row=QHBoxLayout(); path_row.setSpacing(8)
        self.project_path=QLineEdit('research_project.json')
        self.project_path.setMinimumHeight(38); self.project_path.setAccessibleName('Research project file')
        self.load_btn=QPushButton('Load project'); self.load_btn.setMinimumHeight(38)
        self.load_btn.clicked.connect(lambda:self._action(lambda:self.load_project(self.project_path.text())))
        path_row.addWidget(self.project_path,1); path_row.addWidget(self.load_btn)
        project_form.addLayout(path_row)
        project_fields=QFormLayout(); project_fields.setHorizontalSpacing(12); project_fields.setVerticalSpacing(10)
        project_fields.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        project_fields.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.project_id=QLineEdit(); self.project_id.setPlaceholderText('project-id'); self.project_id.setMinimumHeight(38)
        self.mode=QComboBox(); self.mode.setMinimumHeight(38)
        names = {"literature_synthesis": "Research a topic", "paper_from_existing_results": "Write from results",
                 "new_experiment": "Experiment notes"}
        for mode in P.MODES:
            self.mode.addItem(names[mode], mode)
        project_fields.addRow('Project ID',self.project_id); project_fields.addRow('Research mode',self.mode)
        self.question=QLineEdit(); self.question.setPlaceholderText('Saved project research question'); self.question.setMinimumHeight(40)
        project_fields.addRow('Research question',self.question); project_form.addLayout(project_fields)
        self.save_btn=QPushButton('Save project'); self.save_btn.setObjectName('primary')
        self.save_btn.setMinimumHeight(42); self.save_btn.clicked.connect(lambda:self._action(self.save_project))
        save_row=QHBoxLayout(); save_row.addStretch(1); save_row.addWidget(self.save_btn); project_form.addLayout(save_row)
        project_layout.addStretch(1)

        materials_layout=add_step('Materials')
        materials_card=add_card(materials_layout,'Project materials',
            'Paths stay inside the workspace. CSV measurements require a column mapping (auto-detected on import or via Auto-detect CSV columns).')
        self.materials=QTableWidget(0,5)
        self.materials.setObjectName('researchMaterialsTable')
        self.materials.setHorizontalHeaderLabels(['ID','Role','Relative path','Format','CSV mapping JSON'])
        self.materials.setToolTip('Supported roles: '+', '.join(P.ROLES)+'. Paths stay inside the workspace. CSV mappings use column or literal only.')
        self.materials.setMinimumHeight(136); self.materials.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)
        self.materials.setAlternatingRowColors(True); self.materials.setShowGrid(False)
        self.materials.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.materials.setSelectionMode(QAbstractItemView.SingleSelection)
        self.materials.setWordWrap(False); self.materials.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.materials.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.materials.verticalHeader().setVisible(False); self.materials.verticalHeader().setDefaultSectionSize(42)
        self.materials.horizontalHeader().setHighlightSections(False)
        self.materials.horizontalHeader().setMinimumSectionSize(64)
        self.materials.horizontalHeader().setSectionResizeMode(0,QHeaderView.Fixed)
        self.materials.horizontalHeader().setSectionResizeMode(1,QHeaderView.Fixed)
        self.materials.horizontalHeader().setSectionResizeMode(2,QHeaderView.Stretch)
        self.materials.horizontalHeader().setSectionResizeMode(3,QHeaderView.Fixed)
        self.materials.horizontalHeader().setSectionResizeMode(4,QHeaderView.Stretch)
        self.materials.setColumnWidth(0,108); self.materials.setColumnWidth(1,128); self.materials.setColumnWidth(3,88)
        self.materials.setColumnHidden(4,True)
        materials_card.addWidget(self.materials,1)
        mapping_label=self.mapping_label=QLabel('CSV mapping · selected row (required for CSV measurements)'); mapping_label.setObjectName('researchFieldLabel')
        materials_card.addWidget(mapping_label)
        mapping_row = QHBoxLayout(); mapping_row.setSpacing(8)
        self.mapping_editor=QLineEdit(); self.mapping_editor.setObjectName('researchMapping')
        self.mapping_editor.setPlaceholderText('Auto-detected on CSV import · e.g. {"value": {"column": "value"}}')
        self.mapping_editor.setToolTip('JSON mapping from observation fields to {"column": "<csv_header>"} or {"literal": "<value>"}. Click Auto-detect to infer from CSV headers.')
        self.mapping_editor.setEnabled(False); self.mapping_editor.setMinimumHeight(38)
        self.mapping_editor.textEdited.connect(self._store_mapping_editor)
        self.autodetect_mapping_btn = QPushButton('Auto-detect CSV columns')
        self.autodetect_mapping_btn.setMinimumHeight(38)
        self.autodetect_mapping_btn.clicked.connect(lambda: self._action(self.autodetect_csv_mapping))
        mapping_row.addWidget(self.mapping_editor, 1)
        mapping_row.addWidget(self.autodetect_mapping_btn)
        materials_card.addLayout(mapping_row)
        self.materials.currentCellChanged.connect(self._load_mapping_editor)
        self.materials.cellChanged.connect(self._mapping_visibility)
        self._mapping_visibility()
        row=QHBoxLayout(); row.setSpacing(8)
        self.import_role = QComboBox()
        self.import_role.setAccessibleName("Imported material role")
        self.import_role.addItem("Measurements", "measurements")
        self.import_role.addItem("Reference", "reference")
        self.import_role.addItem("Experiment log", "experiment_log")
        self.import_role.addItem("Idea", "idea")
        self.import_btn = QPushButton("Choose file…")
        self.import_btn.clicked.connect(lambda: self._action(self._choose_file))
        row.addWidget(self.import_role)
        row.addWidget(self.import_btn)
        self.doi_btn = QPushButton("Add DOI")
        self.doi_btn.clicked.connect(lambda: self._action(self._choose_doi))
        row.addWidget(self.doi_btn)
        self.add_btn=QPushButton('Add row'); self.add_btn.setMinimumHeight(38); self.add_btn.clicked.connect(self._add_material)
        self.remove_btn=QPushButton('Remove selected'); self.remove_btn.setEnabled(False); self.remove_btn.setMinimumHeight(38); self.remove_btn.clicked.connect(self._remove_material)
        row.addWidget(self.add_btn); row.addWidget(self.remove_btn); row.addStretch(1); materials_card.insertLayout(2, row)
        self.validate_btn=QPushButton('Validate / freeze inputs'); self.validate_btn.setObjectName('primary')
        self.validate_btn.setMinimumHeight(42); self.validate_btn.clicked.connect(lambda:self._action(self.validate_inputs))
        validate_row=QHBoxLayout()
        self.save_materials = QPushButton("Save materials")
        self.save_materials.clicked.connect(lambda: self._action(self.save_project))
        validate_row.addStretch(1)
        validate_row.addWidget(self.save_materials)
        validate_row.addWidget(self.validate_btn)
        materials_card.addLayout(validate_row); materials_layout.addStretch(1)

        review_layout=add_step('Review')
        findings_card=add_card(review_layout,'Validation findings','Local checks and input snapshots are shown here.')
        self.findings=QTextEdit(); self.findings.setObjectName('researchFindings')
        self.findings.setReadOnly(True); self.findings.setMinimumHeight(116); self.findings.setMaximumHeight(190)
        findings_card.addWidget(self.findings)
        observations_card=add_card(review_layout,'Observations','Select only the observations that the named reviewer approves.')
        self.observations=QTreeWidget(); self.observations.setObjectName('researchObservations')
        self.observations.setHeaderLabels(['Observation','Value / unit','Status'])
        self._configure_tree(self.observations,(160,-1,105)); self.observations.setMinimumHeight(190)
        observations_card.addWidget(self.observations)
        self.reviewer=QLineEdit(); self.reviewer.setPlaceholderText('Human reviewer name (required)')
        self.reviewer.setAccessibleName('Human reviewer name'); self.reviewer.setMinimumHeight(38)
        self.approve_btn=QPushButton('Approve checked observations'); self.approve_btn.setObjectName('primary')
        self.approve_btn.setMinimumHeight(40); self.approve_btn.clicked.connect(lambda:self._action(self.approve_selected))
        approve_form=QFormLayout(); approve_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        approve_form.setRowWrapPolicy(QFormLayout.WrapLongRows); approve_form.addRow('Reviewer',self.reviewer)
        observations_card.addLayout(approve_form); observations_card.addWidget(self.approve_btn)
        review_layout.addStretch(1)

        sharing_layout=add_step('Sharing')
        artifacts_card=add_card(sharing_layout,'Artifacts','Choose the exact artifacts to share. Raw materials remain separate from derived results.')
        self.artifacts=QTreeWidget(); self.artifacts.setObjectName('researchArtifacts')
        self.artifacts.setHeaderLabels(['Share selected artifacts','Hash'])
        self.artifacts.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self._configure_tree(self.artifacts,(-1,150)); self.artifacts.setMinimumHeight(190)
        artifacts_card.addWidget(self.artifacts)
        sharing_form=QFormLayout(); sharing_form.setHorizontalSpacing(12); sharing_form.setVerticalSpacing(10)
        sharing_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        sharing_form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.scope=QComboBox(); self.scope.addItems(S.SCOPES); self.scope.setMinimumHeight(38)
        from . import providers
        try: recipient = providers.current_config().recipient
        except ValueError: recipient = ''
        self.recipient=QLineEdit(recipient); self.recipient.setPlaceholderText('Exact recipient'); self.recipient.setMinimumHeight(38)
        self.sharing_reviewer = QLineEdit()
        self.sharing_reviewer.setPlaceholderText('Human reviewer name (required to grant sharing)')
        self.sharing_reviewer.setAccessibleName('Sharing reviewer name')
        self.sharing_reviewer.setMinimumHeight(38)
        self.reviewer.textChanged.connect(lambda t: self.sharing_reviewer.setText(t) if self.sharing_reviewer.text() != t else None)
        self.sharing_reviewer.textChanged.connect(lambda t: self.reviewer.setText(t) if self.reviewer.text() != t else None)
        sharing_form.addRow('Grant scope',self.scope); sharing_form.addRow('Recipient',self.recipient)
        sharing_form.addRow('Reviewer', self.sharing_reviewer)
        artifacts_card.addLayout(sharing_form)
        self.derivations=QCheckBox('Allow derived context from authorized ancestors')
        self.derivations.setToolTip('Also permit future generated context from authorized ancestors in this run.')
        self.derivations.setChecked(False); artifacts_card.addWidget(self.derivations)
        self.grant_btn=QPushButton('Grant selected'); self.grant_btn.setObjectName('primary')
        self.grant_btn.setMinimumHeight(42); self.grant_btn.clicked.connect(lambda:self._action(self.grant_selected))
        grant_row=QHBoxLayout(); grant_row.addStretch(1); grant_row.addWidget(self.grant_btn); artifacts_card.addLayout(grant_row)
        grants_card=add_card(sharing_layout,'Existing grants','Revoking a grant stops future sends and exports; it cannot recall data already transmitted.')
        self.grants=QTreeWidget(); self.grants.setObjectName('researchGrants')
        self.grants.setHeaderLabels(['Artifact','Scope / recipient','State'])
        self._configure_tree(self.grants,(-1,-1,120)); self.grants.setMinimumHeight(160)
        grants_card.addWidget(self.grants)
        self.revoke_btn=QPushButton('Revoke selected grant'); self.revoke_btn.setMinimumHeight(40)
        self.revoke_btn.clicked.connect(lambda:self._action(self.revoke_selected)); grants_card.addWidget(self.revoke_btn)
        self.notice=QLabel('Revocation prevents later sends/exports; previously transmitted data cannot be recalled. Raw materials and derived observations have separate grants.')
        self.notice.setWordWrap(True); self.notice.setObjectName('hint'); grants_card.addWidget(self.notice)
        from .budget import FREE_MODELS
        self.capability=QLabel('Validated free models available; model/vision policy is rechecked at send.' if FREE_MODELS else
                               'No validated free model available. Offline validation still works.')
        self.capability.setWordWrap(True); self.capability.setObjectName('researchDescription')
        self.capability.setTextFormat(Qt.PlainText); project_form.addWidget(self.capability)
        self.set_busy(False)

    @staticmethod
    def _configure_tree(tree, widths):
        tree.setAlternatingRowColors(True); tree.setRootIsDecorated(False)
        tree.setUniformRowHeights(True); tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        tree.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        tree.setTextElideMode(Qt.ElideMiddle)
        header=tree.header(); header.setHighlightSections(False); header.setMinimumSectionSize(72)
        for column,width in enumerate(widths):
            header.setSectionResizeMode(column,QHeaderView.Stretch if width<0 else QHeaderView.Fixed)
            if width>0: tree.setColumnWidth(column,width)

    def _set_feedback(self,text,state='info'):
        self.feedback.setText(text)
        self.feedback.setProperty('state',state)
        self.feedback.setVisible(bool(text))
        self.feedback.style().unpolish(self.feedback); self.feedback.style().polish(self.feedback)

    def _choose_doi(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Add a reference")
        dialog.setMinimumWidth(430)
        form = QFormLayout(dialog)
        doi, title = QLineEdit(), QLineEdit()
        doi.setPlaceholderText("10.1234/example")
        title.setPlaceholderText("Optional · required for the bibliography")
        form.addRow("DOI", doi)
        form.addRow("Title", title)
        info = QLabel("Stores metadata locally. No online lookup or sharing.")
        info.setWordWrap(True)
        form.addRow(info)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() == QDialog.Accepted:
            self.import_doi(doi.text(), title.text())
        dialog.deleteLater()

    def import_doi(self, doi, title=""):
        from .research_documents import doi_metadata
        data = doi_metadata(doi, title)
        self._attach_material(Path("doi.json"), "reference", "json", data)

    def _choose_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose research material", str(self._base()),
            "Data and references (*.json *.jsonl *.csv *.md *.txt *.log *.bib *.ris *.pdf)")
        if not path:
            return
        source = Path(path)
        pdf = source.suffix.lower() == ".pdf"
        if pdf or not source.is_relative_to(self._base()):
            message = ("Store page-separated text in notes/imports? Images and reading order are not verified."
                       if pdf else "Store a local copy under notes/imports?")
            answer = QMessageBox.question(self, "Copy into this workspace?",
                message + " Sharing requires a separate decision.",
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
            if answer != QMessageBox.Yes:
                return
        self.import_file(source, self.import_role.currentData())

    def import_file(self, source, role):
        base = self._base()
        source = Path(source).absolute()
        if source.suffix.lower() == ".pdf":
            from .research_documents import local_pdf_text
            if role != "reference":
                raise ValueError("Choose Reference for a PDF paper.")
            text, digest = local_pdf_text(source)
            self._attach_material(Path(f"{digest[:16]}.pdf.txt"), "reference", "text", text.encode())
            return
        fmt = P.TEXT_FORMATS.get(source.suffix.lower())
        if not fmt or role not in P.ROLES:
            raise ValueError("Choose a supported text or data file. A project can have up to eight materials.")
        if role == "measurements" and fmt not in ("json", "jsonl", "csv"):
            raise ValueError("Measurements require JSON, JSONL or CSV. Choose Reference for a paper.")
        local = source.is_relative_to(base)
        relative = source.relative_to(base).as_posix() if local else ""
        data = P.read_bytes(P.unlinked(base, relative) if local else P.unlinked(source.parent, source.name))
        self._attach_material(source, role, fmt, data, relative)

    def _attach_material(self, source, role, fmt, data, relative=""):
        base = self._base()
        data.decode("utf-8-sig")
        digest = P.sha(data)
        existing_ids = set()
        for row in range(self.materials.rowCount()):
            id_cell = self.materials.item(row, 0)
            if id_cell:
                existing_ids.add(id_cell.text())
            cell = self.materials.item(row, 2)
            if not cell or not cell.text():
                continue
            try:
                if P.sha(P.read_bytes(P.unlinked(base, cell.text()))) == digest:
                    self.materials.setCurrentCell(row, 0)
                    self._set_feedback("This content is already attached. The matching row is selected.")
                    return
            except (OSError, ValueError):
                continue
        if self.materials.rowCount() >= 8:
            raise ValueError("A project can have up to eight materials.")
        source_id = f"input-{digest[:10]}"
        while source_id in existing_ids:
            source_id += "-2"
        if not relative:
            relative = f"notes/imports/{digest[:16]}-{source.name}"
            with WS.metadata_update(base):
                path = P.unlinked(base, relative)
                if not path.exists():
                    WS.atomic_write(path, data, base=base)
                elif P.read_bytes(path) != data:
                    raise ValueError("A different local copy exists. Choose another name.")
        mapping_text = ""
        if fmt == "csv" and role == "measurements":
            try:
                inferred = RI.infer_csv_mapping(data, dataset=source.stem)
                mapping_text = json.dumps(inferred, sort_keys=True)
            except ValueError:
                mapping_text = ""
        row = self.materials.rowCount()
        self.materials.insertRow(row)
        for col, value in enumerate((source_id, role, relative, fmt, mapping_text)):
            self.materials.setItem(row, col, QTableWidgetItem(value))
        self.materials.setCurrentCell(row, 0)
        self._load_mapping_editor(row)
        if mapping_text:
            self._set_feedback("CSV columns auto-detected. Save materials, then validate the inputs locally.", "success")
        else:
            self._set_feedback("Review this row, save materials, then validate the inputs locally.")

    def autodetect_csv_mapping(self):
        row = self.materials.currentRow()
        if row < 0:
            raise ValueError("Select a CSV material row first.")
        path_item = self.materials.item(row, 2)
        rel = path_item.text().strip() if path_item else ""
        if not rel or not rel.lower().endswith(".csv"):
            raise ValueError("Auto-detect applies to CSV material rows.")
        target = P.unlinked(self._base(), rel)
        data = P.read_bytes(target)
        inferred = RI.infer_csv_mapping(data, dataset=Path(rel).stem)
        encoded = json.dumps(inferred, sort_keys=True)
        self._store_mapping_editor(encoded)
        self._load_mapping_editor(row)
        self._set_feedback("CSV columns auto-detected. Save materials, then validate the inputs locally.", "success")

    def _add_material(self):
        row=self.materials.rowCount(); self.materials.insertRow(row)
        for column in range(self.materials.columnCount()):
            self.materials.setItem(row,column,QTableWidgetItem(''))
        self.materials.setCurrentCell(row,0); self.materials.editItem(self.materials.item(row,0))

    def _remove_material(self):
        row=self.materials.currentRow()
        if row<0:
            self._set_feedback('Select a material row to remove it.','error'); return
        self.materials.removeRow(row); self._load_mapping_editor(-1)

    def _mapping_visibility(self, *_):
        row = self.materials.currentRow()
        path = self.materials.item(row, 2) if row >= 0 else None
        visible = bool(path and path.text().strip().lower().endswith(".csv"))
        self.mapping_label.setVisible(visible)
        self.mapping_editor.setVisible(visible)
        if hasattr(self, "autodetect_mapping_btn"):
            self.autodetect_mapping_btn.setVisible(visible)
            self.autodetect_mapping_btn.setEnabled(visible and row >= 0)
        if hasattr(self, "remove_btn"):
            self.remove_btn.setEnabled(row >= 0)

    def _load_mapping_editor(self,row,*_):
        self._mapping_visibility()
        item=self.materials.item(row,4) if row>=0 else None
        self.mapping_editor.blockSignals(True); self.mapping_editor.setText(item.text() if item else '')
        self.mapping_editor.setEnabled(row>=0); self.mapping_editor.blockSignals(False)

    def _store_mapping_editor(self,text):
        row=self.materials.currentRow()
        if row>=0:
            item=self.materials.item(row,4)
            if item is None:
                item=QTableWidgetItem(); self.materials.setItem(row,4,item)
            item.setText(text)

    def _action(self,fn):
        try:fn()
        except (ValueError,PermissionError,OSError,KeyError) as exc:
            self.findings.setPlainText(str(exc))
            self._set_feedback(str(exc),'error')

    def _reset_review(self):
        self.inventory = self.registry = self.preview = None
        self.review_restore_reason = ''
        self.observations.clear()
        self.artifacts.clear()
        self.reviewer.clear()
        self.derivations.setChecked(False)
        self.scope.setCurrentIndex(0)
        self.findings.clear()

    def set_base(self,base):
        base=Path(base) if base else None
        if self.base==base:return
        self.base = base
        with QSignalBlocker(self.use_project):
            self.use_project.setChecked(False)
        self.relative = ''
        self.project = None
        self.project_path.setText('research_project.json')
        self._reset_review()
        self.project_state={'sharing':S.empty_store(),'sharing_stamp':(0,None),'approval':None}
        self.grants.clear(); self.materials.setRowCount(0)
        self.project_id.clear(); self.question.clear()
        self._load_mapping_editor(-1); self.steps.setCurrentIndex(0); self._set_feedback('')

    def _base(self):
        if self.base is None or not self.base.is_dir():raise ValueError('Choose an available workspace first')
        return self.base

    def load_project(self,relative:str)->None:
        p=P.load_project(self._base(),relative)
        if p is None:raise ValueError('Project file is missing; enter project fields and save a new project')
        store, stamp = SS.read_store(self._base())
        state = {'sharing': store, 'sharing_stamp': stamp,
                 'approval': P.load_approval(self.base, relative, p)}
        self._reset_review()
        self.relative=relative; self.project_path.setText(relative); self.project=p
        self.project_id.setText(p['project_id']); self.question.setText(p['question']); self.mode.setCurrentIndex(self.mode.findData(p['mode']))
        self.materials.setRowCount(len(p['materials']))
        for row,m in enumerate(p['materials']):
            for col,key in enumerate(('id','role','path','format','mapping')):
                self.materials.setItem(row,col,QTableWidgetItem(json.dumps(m[key]) if key=='mapping' and key in m else str(m.get(key,''))))
        if self.materials.rowCount():self.materials.setCurrentCell(0,0)
        else:self._load_mapping_editor(-1)
        self.project_state = state
        self._show_grants()
        try:
            restored = MR.load_review(self.base, relative, p)
            if restored is not None:
                self.preview, self.inventory, self.registry = restored
                self.project_state["approval"] = P.load_approval(self.base, relative, p, self.inventory)
                self._render_review()
                feedback = 'Restored verified local validation. Approval and sharing remain separate.'
            else:
                self.review_restore_reason = 'No verified saved validation. Validate / freeze inputs to inspect observations.'
                feedback = self.review_restore_reason
        except (ValueError, OSError, KeyError, TypeError):
            self._reset_review()
            self.review_restore_reason = 'Saved validation could not be verified. Validate / freeze inputs again before use.'
            feedback = self.review_restore_reason
        with QSignalBlocker(self.use_project):
            self.use_project.setChecked(True)
        self.projectChanged.emit({'project_file':relative,'mode':p['mode'],'question':p['question'],
                                  'venue_profile':p.get('venue_profile','generic')})
        self.steps.setCurrentIndex(1)
        self._set_feedback(f'Loaded {relative}. {feedback}', 'success' if self.registry is not None else 'info')

    def _editor_project(self):
        materials=[]
        for row in range(self.materials.rowCount()):
            cells=[self.materials.item(row,c).text().strip() if self.materials.item(row,c) else '' for c in range(5)]
            entry=dict(zip(('id','role','path'),cells[:3]))
            if cells[3]:entry['format']=cells[3]
            if cells[4]:entry['mapping']=json.loads(cells[4])
            materials.append(entry)
        p={k:v for k,v in (self.project or {}).items() if k in ('cutoff','venue_profile','study_intent')}
        p.update(schema=1,project_id=self.project_id.text(),question=self.question.text(),mode=self.mode.currentData(),materials=materials)
        return P.validate_project(p)

    def save_project(self):
        p=self._editor_project(); path=P.unlinked(self._base(),self.project_path.text())
        # Existing approvals/grants remain in history; hashes make them stale.
        WS.atomic_write(path,P.canonical(p)); self.load_project(self.project_path.text())
        if self.registry is None:
            self.findings.setPlainText('Project saved. Validate inputs and record fresh approval/consent after any hash change.')
            self._set_feedback('Project saved. Revalidate inputs and refresh approval or consent after changes.','success')
        else:
            self._set_feedback('Project saved. Existing local validation still matches the unchanged inputs.','success')

    def validate_inputs(self)->dict:
        p=self._editor_project()
        saved=P.load_project(self._base(),self.project_path.text())
        if p!=saved:raise ValueError('Save the explicit project/mode/mapping changes before validation')
        self.project=p; self.relative=self.project_path.text()
        preview=self.base/'runs'/('material-review-'+uuid4().hex)
        try:
            inventory, registry = CR.prepare_bundle(p,self.base,preview)
        except (ValueError, OSError, KeyError, TypeError):
            self._reset_review()
            self.review_restore_reason = 'Validation did not complete. Review the materials and validate again.'
            raise
        self.preview, self.inventory, self.registry = preview, inventory, registry
        self.project_state["approval"] = P.load_approval(self.base, self.relative, p, inventory)
        self.review_restore_reason = ''
        self._render_review()
        self.steps.setCurrentIndex(2)
        feedback = 'Validation finished. Review the findings and select observations for approval.'
        try:
            MR.save_review(self.base, self.relative, p, preview, inventory, registry)
        except (ValueError, OSError, KeyError, TypeError):
            # Current explicit validation is usable; do not silently claim it
            # will restore on restart if saving its content binding failed.
            feedback += ' Could not save the validation receipt. Validate again after reopening.'
            self._set_feedback(feedback,'info')
        else:
            self._set_feedback(feedback,'success')
        return {'project':p,'inventory':self.inventory,'registry':self.registry}

    def _render_review(self):
        self.observations.clear()
        for row in self.registry['observations']:
            item=QTreeWidgetItem([row['id'],str(row['value'])+' '+str(row.get('unit')),row['trial_status']])
            item.setData(0,Qt.UserRole,row['id']); item.setCheckState(0,Qt.Unchecked); self.observations.addTopLevelItem(item)
        findings = self.registry["issues"]
        def _finding_line(row):
            code = row.get("code", "")
            msg = row.get("message") or code.replace("_", " ")
            if code == "missing_conditions":
                msg = "missing conditions (optional metadata like hardware/seed not in CSV; observations can still be approved)"
            return (f"{row.get('severity', 'info').capitalize()}  ·  {row.get('observation_id') or row.get('material_id') or 'Project'}"
                    f"  ·  {msg}")
        self.findings.setPlainText("\n".join(_finding_line(row) for row in findings)
                                   or "No findings. Inspect the observations below before approval.")
        self._show_artifacts()

    def _persist(self,name,value):
        WS.atomic_write(P.unlinked(self._base(),name+'.json'),P.canonical(value))

    def approve_selected(self):
        if self.registry is None:raise ValueError('Validate the input snapshots first')
        ids=[self.observations.topLevelItem(i).data(0,Qt.UserRole) for i in range(self.observations.topLevelItemCount())
             if self.observations.topLevelItem(i).checkState(0)==Qt.Checked]
        a=R.approve_registry(self.registry,ids,reviewer=self.reviewer.text(),approved_at=datetime.now(timezone.utc).isoformat(),
                             inventory_sha256=self.inventory['sha256'])
        with WS.metadata_update(self.base):
            if P.load_project(self.base, self.relative) != self.project:
                raise ValueError("Saved project changed. Validate it again before approval.")
            live = CR.restore_bundle(self.project, self.base, self.preview)
            if live != (self.inventory, self.registry):
                raise ValueError("Inputs changed. Validate the new sources before approval.")
            if self.project_state["approval"] != P.load_approval(self.base, self.relative, self.project, self.inventory):
                raise ValueError("Approval changed. Reopen the project before replacing a decision.")
            WS.atomic_write(P.approval_path(self.base, self.relative, self.project), P.canonical(a), base=self.base)
        self.project_state["approval"] = a
        self._show_artifacts(); self.approvalChanged.emit(a)
        self.findings.setPlainText(R.render_observations(self.registry,ids)+'\n\n'+json.dumps(a['trial_context'],ensure_ascii=False,indent=2))
        self._set_feedback(f'Approval saved for {len(ids)} observation(s). Sharing still requires separate consent.','success')

    def _show_artifacts(self):
        self.artifacts.clear()
        if not self.project or not self.inventory:return
        bank=[('Project question / mode',S.artifact('project',self.project['project_id'],self.project))]
        local_only=set()
        for material in self.inventory['materials']:
            label='Raw '+material['id']+' ('+material['role']+')'
            if self.preview is not None and material.get('format') in {'json','jsonl'}:
                frozen=P.unlinked(self.preview,material['snapshot'])
                content=P.read_bytes(frozen).decode('utf-8-sig',errors='replace')
                if S.contains_local_fixed_csv(content):
                    local_only.add(material['sha256'])
                    label='Local only: '+material['id']+' (includes the full source CSV)'
            bank.append((label,{'kind':'raw','id':material['id'],'sha256':material['sha256']}))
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
            item=QTreeWidgetItem([label,artifact['sha256'][:16]+'…'])
            item.setData(0,Qt.UserRole,artifact)
            if artifact['kind']=='raw' and artifact['sha256'] in local_only:
                item.setData(0,Qt.UserRole+1,True)
                item.setFlags(item.flags() & ~Qt.ItemIsSelectable)
                item.setToolTip(0,'This bundle includes the entire CSV. Share the approved Observation rows and required trial context instead.')
            self.artifacts.addTopLevelItem(item)

    def grant_selected(self):
        items=self.artifacts.selectedItems()
        if not items:raise ValueError('Select the exact artifacts to share')
        if any(item.data(0,Qt.UserRole+1) is True for item in items):
            raise PermissionError('Fixed-regression bundles include the full CSV and stay local. Select approved observations and required trial context instead.')
        selected=[item.data(0,Qt.UserRole) for item in items]
        scope=self.scope.currentText(); recipient=self.recipient.text()
        reviewer=self.reviewer.text(); derivations=self.derivations.isChecked()
        if not reviewer.strip():
            self.sharing_reviewer.setFocus()
            raise ValueError("A named human reviewer is required. Enter your name in the Reviewer field above, then click Grant selected.")
        if self.confirm_send_preview is not None:
            from . import send_preview as SP
            stamp=SS.store_stamp(self._base())
            prospective=SS.require_stamp(self._base(),stamp) if stamp[1] else S.empty_store()
            for art in selected:
                prospective=S.grant(prospective,art,scope,recipient,reviewer=reviewer,
                                    granted_at=datetime.now(timezone.utc).isoformat(),
                                    allow_run_derivations=derivations)
            summary=SP.build_send_preview(project=self.project,inventory=self.inventory,
                                          registry=self.registry,approval=self.project_state.get('approval'),
                                          base=self._base(),recipient=recipient,grants=prospective,
                                          sharing_stamp=stamp,scope=scope,
                                          external_search=(scope == "provider" and
                                                           self.project["mode"] == "literature_synthesis"))
            if not self.confirm_send_preview(summary,title='Confirm grant data selection'):
                return
        def mutate(store):
            for art in selected:
                store=S.grant(store,art,scope,recipient,reviewer=reviewer,
                    granted_at=datetime.now(timezone.utc).isoformat(),allow_run_derivations=derivations)
            return store
        store,stamp=SS.update_store(self._base(),mutate,expected=self.project_state['sharing_stamp'])
        self.project_state['sharing']=store; self.project_state['sharing_stamp']=stamp
        self.artifacts.clearSelection(); self._show_grants()
        self._set_feedback('Sharing grant saved for the selected artifacts.','success')

    def _show_grants(self):
        self.grants.clear(); store=self.project_state['sharing']
        for g in store['grants']:
            item=QTreeWidgetItem([g['artifact']['kind']+': '+g['artifact']['id'],g['scope']+' / '+g['recipient'],
                                  'active' if S._active(store,g) else 'revoked/inactive'])
            item.setData(0,Qt.UserRole,g['id']); self.grants.addTopLevelItem(item)

    def revoke_selected(self):
        item=self.grants.currentItem()
        if item is None:raise ValueError('Select the grant to revoke')
        grant_id=item.data(0,Qt.UserRole)
        store,stamp=SS.update_store(
            self._base(),
            lambda current: S.revoke(current,grant_id,revoked_at=datetime.now(timezone.utc).isoformat()),
            expected=self.project_state['sharing_stamp'])
        self.project_state['sharing']=store; self.project_state['sharing_stamp']=stamp; self._show_grants()
        self._set_feedback('Grant revoked. Previously transmitted data cannot be recalled.','info')

    def start_options(self):
        if not self.use_project.isChecked():return {}
        if not self.relative:raise ValueError('Load or save a project before using project mode')
        if (self.project_path.text() != self.relative or self._editor_project() != self.project
                or P.load_project(self._base(), self.relative) != self.project):
            raise ValueError('Save project edits or reload the saved project first')
        if (self.registry is None or self.preview is None
                or not P.unlinked(self.preview, 'research/inventory.json').is_file()):
            raise ValueError('Validate research materials before starting')
        try:
            inventory,registry=CR.restore_bundle(self.project,self.base,self.preview)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            raise ValueError('Validate changed research materials before starting') from exc
        if self.inventory != inventory or self.registry != registry:
            raise ValueError('Validate changed research materials before starting')
        approval=P.load_approval(self.base, self.relative, self.project, inventory)
        sharing=CR._optional(self.base,'research_sharing.json',S.empty_store())
        from .providers import current_config
        recipient = current_config().recipient
        S.provider_projection(self.project,inventory,registry,approval,sharing,recipient=recipient)
        if self.project['mode'] == 'paper_from_existing_results':
            S.require_derivation_grant(sharing, recipient)
        return {'project_file':self.relative,'research_mode':self.project['mode'],'question':self.project['question']}

    def set_busy(self,busy:bool)->None:
        for widget in (self.steps,self.mapping_editor,self.use_project,self.project_path,self.load_btn,self.project_id,self.mode,self.question,self.materials,
             self.add_btn,self.remove_btn,self.doi_btn,self.import_btn,self.save_btn,self.validate_btn,self.observations,self.reviewer,
             self.approve_btn,self.artifacts,self.scope,self.recipient,self.derivations,self.grant_btn,self.grants,self.revoke_btn):
            widget.setEnabled(not busy)
