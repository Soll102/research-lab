"""Native News view for link-only X and Reddit shortcuts."""
from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLineEdit, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from . import news_social as social, storage
from .discovery_ui import text_label


class NewsSocialPanel(QScrollArea):
    def __init__(self):
        super().__init__()
        self.setObjectName("newsSocialPanel")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.sources = social.local_sources(storage.get_setting(social.SETTINGS_KEY, {}))
        self.platform = None
        host = QWidget()
        root = QVBoxLayout(host)
        root.setContentsMargins(2, 0, 8, 8)
        root.setSpacing(10)
        self.heading = text_label("", "discoveryHeading")
        self.notice = text_label("", "discoveryLead")
        root.addWidget(self.heading)
        root.addWidget(self.notice)
        controls = QHBoxLayout()
        self.field = QLineEdit()
        self.field.setObjectName("newsSocialSourceName")
        self.field.setMaxLength(160)
        self.field.setClearButtonEnabled(True)
        self.field.returnPressed.connect(self._add)
        controls.addWidget(self.field, 1)
        self.add_button = QPushButton("Add source")
        self.add_button.clicked.connect(self._add)
        controls.addWidget(self.add_button)
        root.addLayout(controls)
        self.feedback = text_label("", "discoveryState")
        self.feedback.hide()
        root.addWidget(self.feedback)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(6)
        root.addLayout(self.rows)
        self.policy_button = QPushButton("Why links only?")
        self.policy_button.clicked.connect(self._open_policy)
        root.addWidget(self.policy_button)
        root.addStretch(1)
        self.setWidget(host)
        self.open_buttons = {}
        self.remove_buttons = {}

    def configure(self, platform):
        if platform == self.platform:
            return
        if platform not in social.PLATFORMS:
            return
        self.platform = platform
        self.heading.setText("X profiles" if platform == "X" else "Reddit communities")
        self.notice.setText(social.PLATFORM_NOTICES[platform])
        self.field.clear()
        self.field.setPlaceholderText("@handle or X profile URL" if platform == "X"
                                      else "r/community or Reddit community URL")
        self.field.setAccessibleName("X handle" if platform == "X" else "Reddit community")
        self._status("")
        self._render_links()

    def _status(self, message):
        self.feedback.setText(message)
        self.feedback.setVisible(bool(message))

    def _open(self, url):
        if not QDesktopServices.openUrl(QUrl(url)):
            self._status("Could not open the browser: " + url)

    def _open_policy(self):
        if self.platform:
            self._open(social.PLATFORM_DOCS[self.platform])

    def _write(self, names):
        updated = dict(self.sources, **{self.platform: list(names)})
        try:
            storage.set_setting(social.SETTINGS_KEY, updated)
        except (OSError, ValueError, TypeError):
            self._status("Could not save your local source list. No changes made.")
            return False
        self.sources = updated
        self._render_links()
        return True

    def _add(self):
        if not self.platform:
            return
        try:
            source = social.source_link(self.platform, self.field.text())
        except ValueError as error:
            self._status(str(error))
            return
        names = self.sources[self.platform]
        if source.name.casefold() in {value.casefold() for value in names}:
            self._status(source.label + " is already in your local source list.")
        elif len(names) >= social.MAX_SOURCES:
            self._status("Remove one source before adding another (max 12 per platform).")
        elif self._write([*names, source.name]):
            self.field.clear()
            self._status("Added " + source.label + ". No account was connected.")

    def _remove(self, name):
        platform = self.platform
        if platform and self._write([value for value in self.sources[platform] if value != name]):
            self._status("Removed from your local source list.")

    def _render_links(self):
        while self.rows.count():
            row = self.rows.takeAt(0).widget()
            if row is not None:
                row.hide()
                row.deleteLater()
        self.open_buttons, self.remove_buttons = {}, {}
        for name in self.sources[self.platform]:
            source = social.source_link(self.platform, name)
            row = QFrame()
            row.setObjectName("discoveryRow")
            line = QHBoxLayout(row)
            line.addWidget(text_label(source.label, "discoveryRowTitle"), 1)
            open_button = QPushButton("Open")
            open_button.setAccessibleName(f"Open {source.label} in browser")
            open_button.clicked.connect(lambda _=False, url=source.url: self._open(url))
            line.addWidget(open_button)
            remove_button = QPushButton("Remove")
            remove_button.setAccessibleName(f"Remove {source.label} from local sources")
            remove_button.clicked.connect(lambda _=False, value=name: self._remove(value))
            line.addWidget(remove_button)
            self.open_buttons[name] = open_button
            self.remove_buttons[name] = remove_button
            self.rows.addWidget(row)
        if not self.open_buttons:
            self.rows.addWidget(text_label("No sources saved. Add a profile or community above.", "discoveryState"))
