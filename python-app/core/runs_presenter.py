"""ARC-01: Qt-free RunsPresenter managing Saved runs filtering, pagination and stale-callback guards.

Pure Python (no Qt, HTTP adapters, or benchmark imports).
Responsibilities:
- Own workspace-scoped Saved runs catalog rows, search query, status/project filters,
  and page index.
- Reset search/filters when switching workspaces, while preserving them on in-workspace refresh.
- Track monotonic `(catalog_epoch, selection_id)` tokens so late background callbacks for
  a previous workspace, refresh, or run selection are deterministically discarded.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .run_history import same_attempt


@dataclass(frozen=True)
class SelectionToken:
    workspace: str
    run_id: str
    attempt_id: str
    selection_id: int


class RunsPresenter:
    """Framework-agnostic state holder for the Saved runs catalog and run selection."""

    def __init__(self, *, page_size: int = 25):
        if type(page_size) is not int or page_size < 1:
            raise ValueError("page_size must be a positive integer")
        self._page_size = page_size
        self._workspace: str = ""
        self._rows: list[dict] = []
        self._query: str = ""
        self._status_filter: str = "all"
        self._project_filter: str = "all"
        self._page: int = 1
        self._catalog_epoch: int = 0
        self._selection_id: int = 0
        self._active_selection: SelectionToken | None = None

    @property
    def workspace(self) -> str:
        return self._workspace

    @property
    def page_size(self) -> int:
        return self._page_size

    @property
    def query(self) -> str:
        return self._query

    @property
    def status_filter(self) -> str:
        return self._status_filter

    @property
    def project_filter(self) -> str:
        return self._project_filter

    @property
    def page(self) -> int:
        return self._page

    @property
    def catalog_epoch(self) -> int:
        return self._catalog_epoch

    @property
    def active_selection(self) -> SelectionToken | None:
        return self._active_selection

    def set_workspace(self, workspace: str | Path | None) -> int:
        """Switch workspace: clear rows, filters, query and invalidate in-flight callbacks."""
        normalized = str(Path(workspace).expanduser().resolve()) if workspace else ""
        if normalized != self._workspace:
            self._workspace = normalized
            self._rows = []
            self._query = ""
            self._status_filter = "all"
            self._project_filter = "all"
            self._page = 1
            self._active_selection = None
            self._catalog_epoch += 1
        return self._catalog_epoch

    def begin_refresh(self) -> int:
        """Start an in-workspace refresh, preserving current filters and invalidating older loads."""
        self._catalog_epoch += 1
        return self._catalog_epoch

    def apply_catalog(self, epoch: int, rows: list[dict]) -> bool:
        """Accept background catalog rows only if `epoch` matches the active refresh."""
        if epoch != self._catalog_epoch:
            return False
        self._rows = [dict(r) for r in rows]
        self._clamp_page()
        return True

    def update_row_detail(self, epoch: int, run_dir: str, detail: dict) -> bool:
        """Apply lazy detail/question update only if epoch and attempt identity still match."""
        if epoch != self._catalog_epoch:
            return False
        for idx, row in enumerate(self._rows):
            if row.get("dir") == run_dir or row.get("path") == run_dir:
                if not same_attempt(row, detail):
                    return False
                self._rows[idx] = {**row, **detail}
                return True
        return False

    def set_filters(
        self,
        *,
        query: str | None = None,
        status: str | None = None,
        project_id: str | None = None,
    ) -> None:
        changed = False
        if query is not None and query != self._query:
            self._query = query
            changed = True
        if status is not None and status != self._status_filter:
            self._status_filter = status or "all"
            changed = True
        if project_id is not None and project_id != self._project_filter:
            self._project_filter = project_id or "all"
            changed = True
        if changed:
            self._page = 1

    def filtered_rows(self) -> list[dict]:
        needle = self._query.strip().lower()
        out: list[dict] = []
        for row in self._rows:
            if self._status_filter != "all":
                status = str(row.get("execution_status") or row.get("status") or "").lower()
                if status != self._status_filter.lower():
                    continue
            if self._project_filter != "all":
                if str(row.get("project_id") or "") != self._project_filter:
                    continue
            if needle:
                haystack = " ".join(
                    str(row.get(k) or "")
                    for k in ("run_id", "id", "question", "search_question", "project_id", "dir")
                ).lower()
                if needle not in haystack:
                    continue
            out.append(row)
        return out

    def total_pages(self) -> int:
        count = len(self.filtered_rows())
        return max(1, (count + self._page_size - 1) // self._page_size)

    def _clamp_page(self) -> None:
        self._page = max(1, min(self._page, self.total_pages()))

    def set_page(self, page: int) -> int:
        self._page = max(1, min(int(page), self.total_pages()))
        return self._page

    def page_rows(self) -> list[dict]:
        rows = self.filtered_rows()
        self._clamp_page()
        start = (self._page - 1) * self._page_size
        return rows[start : start + self._page_size]

    def select_run(self, run_id: str, attempt_id: str = "") -> SelectionToken:
        """Issue a fresh selection token; any prior artifact/detail callback becomes stale."""
        self._selection_id += 1
        token = SelectionToken(
            workspace=self._workspace,
            run_id=str(run_id),
            attempt_id=str(attempt_id or ""),
            selection_id=self._selection_id,
        )
        self._active_selection = token
        return token

    def is_selection_current(self, token: SelectionToken | None) -> bool:
        """Return True only when `token` matches the currently selected workspace, run and attempt."""
        if token is None or self._active_selection is None:
            return False
        return token == self._active_selection and token.workspace == self._workspace
