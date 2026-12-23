"""Workspace file browser/editor embedded beside the Labs results."""
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QSplitter,
    QTextEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget, QInputDialog,
)

from . import workspace as WS


class WorkspacePanel(QWidget):
    inputsChanged = Signal(list)
    baseChanging = Signal()
    baseChanged = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.current_path = ""
        self.original = ""
        self.inputs = []
        self.allow_inputs = True
        self.busy = False
        from .research_materials_ui import ResearchMaterialsPanel
        try:
            self.base = WS.active_base()
        except (OSError, ValueError):
            self.base = None
        self.research_panel = ResearchMaterialsPanel(self.base)
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 8, 6, 6)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter files…")
        self.filter.textChanged.connect(self._filter)
        v.addWidget(self.filter)
        self.splitter = QSplitter(Qt.Vertical)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Workspace files", "Size"])
        self.tree.setColumnWidth(0, 220)
        self.tree.currentItemChanged.connect(self._select)
        self.splitter.addWidget(self.tree)
        editor_body = QWidget()
        ev = QVBoxLayout(editor_body)
        ev.setContentsMargins(0, 0, 0, 0)
        self.path_label = QLabel("Select a text file to read or edit.")
        self.path_label.setWordWrap(True)
        self.path_label.setTextFormat(Qt.PlainText)
        self.path_label.setObjectName("hint")
        ev.addWidget(self.path_label)
        self.editor = QTextEdit()
        self.editor.setAcceptRichText(False)
        self.editor.setReadOnly(True)
        self.editor.setPlaceholderText("Text preview / editor")
        ev.addWidget(self.editor, 1)
        row = QHBoxLayout()
        self.save_btn = QPushButton("Save")
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(self.save)
        row.addWidget(self.save_btn)
        self.use_btn = QPushButton("Use in run")
        self.use_btn.setToolTip("Attach this file. Its text will be sent to the model; a snapshot feeds the experiment.")
        self.use_btn.setEnabled(False)
        self.use_btn.clicked.connect(self.attach)
        row.addWidget(self.use_btn)
        self.external_btn = QPushButton("Open")
        self.external_btn.clicked.connect(self.open_external)
        row.addWidget(self.external_btn)
        ev.addLayout(row)
        self.splitter.addWidget(editor_body)
        self.splitter.setSizes([300, 300])
        v.addWidget(self.splitter, 1)
        tools = QHBoxLayout()
        self.new_btn = QPushButton("New file")
        self.new_btn.clicked.connect(self.new_file)
        tools.addWidget(self.new_btn)
        self.reload_btn = QPushButton("Reload")
        self.reload_btn.clicked.connect(self.reload)
        tools.addWidget(self.reload_btn)
        self.clear_btn = QPushButton("Clear inputs")
        self.clear_btn.clicked.connect(self.clear_inputs)
        tools.addWidget(self.clear_btn)
        v.addLayout(tools)
        self.input_label = QLabel("No local inputs. Use in run sends the selected file text to the model.")
        self.input_label.setObjectName("hint")
        self.input_label.setWordWrap(True)
        self.input_label.setTextFormat(Qt.PlainText)
        v.addWidget(self.input_label)

    def discard_changes(self) -> bool:
        if self.editor.isReadOnly() or self.editor.toPlainText() == self.original:
            return True
        answer = QMessageBox.question(self, "Unsaved changes", "Discard the unsaved file edits?",
                                      QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return answer == QMessageBox.Yes

    def _switch_base(self, base):
        if self.base == base:
            return
        self.baseChanging.emit()
        self.current_path = ""
        self.base = base
        self.clear_inputs()
        self.research_panel.set_base(base)
        self.baseChanged.emit(base)

    def reload(self, *, discard=False):
        if not discard and not self.discard_changes():
            return
        base = None
        try:
            base = WS.active_base()
            files = WS.list_files(base=base)
        except Exception as e:
            self._switch_base(base)
            self.path_label.setText(str(e))
            self.tree.clear()
            self.editor.clear()
            self.editor.setReadOnly(True)
            self.save_btn.setEnabled(False)
            self.use_btn.setEnabled(False)
            self.new_btn.setEnabled(False)
            self.current_path = ""
            return
        self._switch_base(base)
        selected = self.current_path
        self.tree.blockSignals(True)
        self.tree.clear()
        folders = {}
        selected_item = None
        for f in files:
            path = Path(f["path"])
            parent = None
            for i in range(1, len(path.parts)):
                key = "/".join(path.parts[:i])
                if key not in folders:
                    item = QTreeWidgetItem([path.parts[i - 1], ""])
                    (parent.addChild(item) if parent else self.tree.addTopLevelItem(item))
                    folders[key] = item
                parent = folders[key]
            item = QTreeWidgetItem([path.name, f"{f['size'] / 1024:.1f} KB"])
            item.setData(0, Qt.UserRole, f["path"])
            item.setToolTip(0, f["path"])
            (parent.addChild(item) if parent else self.tree.addTopLevelItem(item))
            if f["path"] == selected:
                selected_item = item
        self.tree.blockSignals(False)
        self.new_btn.setEnabled(not self.busy)
        self.current_path = ""
        self.original = ""
        self.editor.clear()
        self.editor.setReadOnly(True)
        self.save_btn.setEnabled(False)
        self.use_btn.setEnabled(False)
        if selected_item:
            self.tree.setCurrentItem(selected_item)
        self._filter(self.filter.text())

    def _filter(self, text):
        needle = text.lower()

        def visit(item):
            path = item.data(0, Qt.UserRole)
            match = bool(path and needle in path.lower())
            for i in range(item.childCount()):
                match = visit(item.child(i)) or match
            item.setHidden(not match)
            if needle and match and item.childCount():
                item.setExpanded(True)
            return match

        for i in range(self.tree.topLevelItemCount()):
            visit(self.tree.topLevelItem(i))

    def _select(self, item, previous):
        if not self.discard_changes():
            self.tree.blockSignals(True)
            self.tree.setCurrentItem(previous)
            self.tree.blockSignals(False)
            return
        self.current_path = item.data(0, Qt.UserRole) if item else ""
        self.current_path = self.current_path or ""
        self.editor.clear()
        self.original = ""
        self.editor.setReadOnly(True)
        self.save_btn.setEnabled(False)
        self.use_btn.setEnabled(False)
        self.path_label.setText(self.current_path or "Select a text file to read or edit.")
        if not self.current_path:
            return
        try:
            self.original = WS.read_text(self.current_path, base=self.base)
            self.editor.setPlainText(self.original)
            self.editor.setReadOnly(self.busy)
            self.save_btn.setEnabled(not self.busy)
            self.use_btn.setEnabled(self.allow_inputs and not self.busy)
        except Exception as e:
            self.editor.setPlainText(str(e))

    def save(self) -> bool:
        if not self.current_path or self.busy:
            return False
        try:
            if WS.read_text(self.current_path, base=self.base) != self.original:
                raise RuntimeError("The file changed on disk. Reload before saving to avoid overwriting it.")
            WS.write_text(self.current_path, self.editor.toPlainText(), base=self.base)
            self.original = self.editor.toPlainText()
            return True
        except Exception as e:
            QMessageBox.warning(self, "Save file", str(e))
            return False

    def new_file(self):
        if self.busy or not self.discard_changes():
            return
        name, ok = QInputDialog.getText(self, "New workspace file", "Relative path (e.g. notes/idea.md):")
        if not ok or not name.strip():
            return
        try:
            WS.write_text(name.strip(), "", base=self.base, overwrite=False)
            self.current_path = name.strip().replace("\\", "/")
            self.reload(discard=True)
        except Exception as e:
            QMessageBox.warning(self, "New file", str(e))

    def attach(self):
        if not self.allow_inputs or not self.current_path or self.busy:
            return
        if self.editor.toPlainText() != self.original and not self.save():
            return
        if self.current_path not in self.inputs:
            if len(self.inputs) >= 8:
                QMessageBox.information(self, "Run inputs", "Attach at most 8 text files per run.")
                return
            self.inputs.append(self.current_path)
            self._inputs_changed()

    def clear_inputs(self):
        self.set_inputs([])

    def set_inputs(self, files):
        self.inputs = list(files) if self.allow_inputs else []
        self._inputs_changed()

    def set_inputs_allowed(self, allowed):
        self.allow_inputs = allowed
        self.clear_btn.setEnabled(allowed and not self.busy)
        self.use_btn.setEnabled(allowed and not self.busy and bool(self.current_path)
                                and not self.editor.isReadOnly())

    def _inputs_changed(self):
        if not self.allow_inputs:
            self.input_label.setText("Manage project inputs and sharing in Materials.")
        elif self.inputs:
            self.input_label.setText("Sent to model on next run: " + ", ".join(self.inputs))
        else:
            self.input_label.setText("No local inputs. Use in run sends the selected file text to the model.")
        self.inputsChanged.emit(list(self.inputs))

    def open_external(self):
        if self.current_path:
            try:
                path = WS._jail(self.current_path, base=self.base)
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
            except Exception as e:
                QMessageBox.warning(self, "Open file", str(e))

    def set_busy(self, busy):
        self.research_panel.set_busy(busy)
        self.busy = busy
        self.new_btn.setEnabled(not busy)
        self.clear_btn.setEnabled(self.allow_inputs and not busy)
        self.reload_btn.setEnabled(not busy)
        self.save_btn.setEnabled(not busy and bool(self.current_path) and not self.editor.isReadOnly())
        self.use_btn.setEnabled(self.allow_inputs and not busy and bool(self.current_path)
                                and not self.editor.isReadOnly())
        if busy:
            self.editor.setReadOnly(True)
        elif self.current_path:
            self._select(self.tree.currentItem(), None)
