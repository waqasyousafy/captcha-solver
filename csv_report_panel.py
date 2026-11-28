import csv
import logging
import queue
import re
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Dict, List, Optional, Tuple

from captcha_handlers import BrowserSession, dispatch


SUCCESS_STATUSES = {"success", "successful", "succeeded", "complete", "completed", "ok", "passed"}
FAILURE_STATUSES = {"fail", "failed", "failure", "error", "unsuccessful"}
URL_COLUMN_NAMES = {"url", "page", "link", "website", "target"}
CAPTCHA_COLUMN_NAMES = {"captcha", "captcha type", "captcha_type", "captchatype"}
PREVIEW_LIMIT = 500


def read_csv(path: Path) -> Tuple[List[str], List[Dict[str, Optional[str]]]]:
    with path.open("r", encoding="utf-8-sig", newline="") as csv_file:
        reader = csv.DictReader(csv_file)
        if not reader.fieldnames:
            raise ValueError("The CSV file is empty or has no header row.")
        return reader.fieldnames, list(reader)


def filter_contactus_rows(
    rows: List[Dict[str, Optional[str]]], url_column: str
) -> List[Dict[str, Optional[str]]]:
    return [
        row
        for row in rows
        if "contactus" in re.sub(r"[^a-z0-9]", "", (row.get(url_column) or "").casefold())
    ]


def classify_status(value: Optional[str]) -> str:
    status = (value or "").strip().casefold()
    if status in SUCCESS_STATUSES:
        return "success"
    if status in FAILURE_STATUSES:
        return "failed"
    return "other"


def summarize_rows(
    rows: List[Dict[str, Optional[str]]], url_column: str, status_column: str
) -> Tuple[List[Dict[str, Optional[str]]], int, int, int]:
    contactus_rows = filter_contactus_rows(rows, url_column)
    successful = sum(classify_status(row.get(status_column)) == "success" for row in contactus_rows)
    failed = sum(classify_status(row.get(status_column)) == "failed" for row in contactus_rows)
    return contactus_rows, successful, failed, len(contactus_rows) - successful - failed


def _guess_column(headers: List[str], candidates: set) -> str:
    for header in headers:
        if header.strip().casefold() in candidates:
            return header
    return headers[0] if headers else ""


class CsvReportPanel:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Contact-us CSV Report")
        self.root.geometry("900x600")
        self.headers: List[str] = []
        self.rows: List[Dict[str, Optional[str]]] = []
        self.contactus_rows: List[Dict[str, Optional[str]]] = []
        self.events: queue.Queue = queue.Queue()
        self.review_running = False
        self.review_started = 0.0
        self.reviewed_results: List[Dict[str, Optional[str]]] = []
        self.url_path: Optional[Path] = None

        container = ttk.Frame(root, padding=16)
        container.pack(fill="both", expand=True)

        ttk.Label(
            container,
            text="Imports contact-us URLs and checks them one at a time, using a handler chosen by the Captcha column. CAPTCHA pages are skipped; no challenges are solved and no forms are submitted.",
            wraplength=850,
        ).pack(anchor="w", pady=(0, 12))

        file_row = ttk.Frame(container)
        file_row.pack(fill="x", pady=(0, 12))
        self.choose_button = ttk.Button(file_row, text="Choose CSV…", command=self.choose_file)
        self.choose_button.pack(side="left")
        self.file_label = ttk.Label(file_row, text="No file selected", padding=(10, 5))
        self.file_label.pack(side="left", fill="x", expand=True)

        columns_row = ttk.Frame(container)
        columns_row.pack(fill="x", pady=(0, 12))
        ttk.Label(columns_row, text="Page / URL column:").pack(side="left")
        self.url_column = ttk.Combobox(columns_row, state="readonly", width=24)
        self.url_column.pack(side="left", padx=(6, 18))
        self.url_column.bind("<<ComboboxSelected>>", self._start_review)

        ttk.Label(columns_row, text="Captcha column:").pack(side="left")
        self.captcha_column = ttk.Combobox(columns_row, state="readonly", width=24)
        self.captcha_column.pack(side="left", padx=(6, 0))

        summary = ttk.Frame(container)
        summary.pack(fill="x", pady=(0, 12))
        self.total_label = self._summary_label(summary, "Contact-us URLs", "0")
        self.success_label = self._summary_label(summary, "Loaded", "0")
        self.skipped_label = self._summary_label(summary, "CAPTCHA skipped", "0")
        self.failed_label = self._summary_label(summary, "Failed", "0")
        self.current_label = ttk.Label(container, text="Current URL: —", wraplength=850)
        self.current_label.pack(anchor="w", pady=(0, 6))
        self.completion_label = ttk.Label(container, text="Completion time: —")
        self.completion_label.pack(anchor="w")
        self.duration_label = ttk.Label(container, text="Total run time: —")
        self.duration_label.pack(anchor="w", pady=(0, 10))

        table_frame = ttk.Frame(container)
        table_frame.pack(fill="both", expand=True)
        self.table = ttk.Treeview(
            table_frame, columns=("page", "captcha", "status", "duration"), show="headings"
        )
        self.table.heading("page", text="Page / URL")
        self.table.heading("captcha", text="Captcha type")
        self.table.heading("status", text="Review status")
        self.table.heading("duration", text="Time (s)")
        self.table.column("page", width=500, anchor="w")
        self.table.column("captcha", width=150, anchor="w")
        self.table.column("status", width=130, anchor="w")
        self.table.column("duration", width=80, anchor="e")
        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=scrollbar.set)
        self.table.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.preview_label = ttk.Label(container, text="")
        self.preview_label.pack(anchor="w", pady=(6, 0))
        self.root.after(100, self._process_events)

    @staticmethod
    def _summary_label(parent: ttk.Frame, title: str, value: str) -> ttk.Label:
        label = ttk.Label(parent, text=f"{title}: {value}", padding=(0, 0, 18, 0))
        label.pack(side="left")
        return label

    def _set_controls(self, enabled: bool) -> None:
        self.choose_button.configure(state="normal" if enabled else "disabled")
        combo_state = "readonly" if enabled else "disabled"
        self.url_column.configure(state=combo_state)
        self.captcha_column.configure(state=combo_state)

    def choose_file(self) -> None:
        filename = filedialog.askopenfilename(
            title="Choose a CSV file",
            filetypes=(("CSV files", "*.csv"), ("All files", "*.*")),
        )
        if not filename:
            return

        path = Path(filename)
        try:
            headers, rows = read_csv(path)
        except (OSError, UnicodeError, csv.Error, ValueError) as error:
            messagebox.showerror("Could not read CSV", str(error), parent=self.root)
            return

        self.headers = headers
        self.rows = rows
        self.url_path = path
        self.file_label.configure(text=str(path))
        self.url_column.configure(values=headers)
        self.url_column.set(_guess_column(headers, URL_COLUMN_NAMES))
        self.captcha_column.configure(values=headers)
        self.captcha_column.set(_guess_column(headers, CAPTCHA_COLUMN_NAMES))
        self._start_review()

    def _start_review(self, _event: Optional[tk.Event] = None) -> None:
        if self.review_running:
            return
        url_column = self.url_column.get()
        captcha_column = self.captcha_column.get()
        if not self.headers or url_column not in self.headers or self.url_path is None:
            return

        self.contactus_rows = filter_contactus_rows(self.rows, url_column)
        self.reviewed_results = []
        self.review_running = True
        self.review_started = time.perf_counter()
        self._set_controls(False)
        self.total_label.configure(text=f"Contact-us URLs: {len(self.contactus_rows)}")
        self.success_label.configure(text="Loaded: 0")
        self.skipped_label.configure(text="CAPTCHA skipped: 0")
        self.failed_label.configure(text="Failed: 0")
        self.current_label.configure(text="Current URL: Starting browser…")
        self.completion_label.configure(text="Completion time: —")
        self.duration_label.configure(text="Total run time: Running…")

        for item in self.table.get_children():
            self.table.delete(item)
        for row in self.contactus_rows[:PREVIEW_LIMIT]:
            self.table.insert(
                "",
                "end",
                values=(
                    row.get(url_column) or "",
                    (row.get(captcha_column) or "") if captcha_column in self.headers else "",
                    "Queued",
                    "—",
                ),
            )
        remaining = len(self.contactus_rows) - PREVIEW_LIMIT
        suffix = f" (showing the first {PREVIEW_LIMIT})" if remaining > 0 else ""
        self.preview_label.configure(text=f"Filtered URLs: {len(self.contactus_rows)}{suffix}")

        if not self.contactus_rows:
            self.review_running = False
            self._set_controls(True)
            self.current_label.configure(text="Current URL: —")
            self.completion_label.configure(
                text=f"Completed at: {datetime.now().astimezone().isoformat(timespec='seconds')}"
            )
            self.duration_label.configure(text="Total run time: 0.000 seconds")
            return

        worker = threading.Thread(
            target=self._review_worker, args=(url_column, captcha_column), daemon=True
        )
        worker.start()

    def _review_worker(self, url_column: str, captcha_column: str) -> None:
        session = BrowserSession()
        try:
            session.ensure()
            results: List[Dict[str, Optional[str]]] = []
            for index, row in enumerate(self.contactus_rows):
                url = (row.get(url_column) or "").strip()
                captcha_type = (row.get(captcha_column) or "").strip() if captcha_column else ""
                self.events.put(("current", (index, url)))
                # dispatch reopens the browser automatically if it was closed
                started = time.perf_counter()
                try:
                    outcome = dispatch(session, url, captcha_type)
                except Exception as error:  # keep the run going; record the error instead
                    outcome = ("failed", f"{type(error).__name__}: {error}", None)
                # Placeholder if nothing (None) or something malformed came back
                if not isinstance(outcome, (tuple, list)) or len(outcome) != 3:
                    outcome = ("no_result", "No result returned", None)
                status, detail, duration = outcome
                status = status or "no_result"
                detail = detail or "No details returned"
                if duration is None:
                    duration = time.perf_counter() - started
                result = dict(row)
                result["review_status"] = status
                result["review_detail"] = detail
                result["review_duration_seconds"] = f"{duration:.3f}"
                results.append(result)
                self.events.put(("result", (index, result, duration)))

            session.close()
            self._write_review_report(results)
            self.events.put(("finished", None))
        except Exception as error:
            self.events.put(("error", error))
        finally:
            session.close()

    def _write_review_report(self, results: List[Dict[str, Optional[str]]]) -> None:
        if self.url_path is None:
            return
        report_path = self.url_path.with_name(f"{self.url_path.stem}_reviewed.csv")
        report_headers = list(self.headers)
        for header in ("review_status", "review_detail", "review_duration_seconds"):
            if header not in report_headers:
                report_headers.append(header)

        with report_path.open("w", encoding="utf-8-sig", newline="") as output_file:
            writer = csv.DictWriter(output_file, fieldnames=report_headers, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(results)

    def _process_events(self) -> None:
        try:
            while True:
                event, payload = self.events.get_nowait()
                if event == "current":
                    index, url = payload
                    for item in self.table.get_children():
                        if self.table.index(item) == index:
                            self.table.set(item, "status", "Running")
                            break
                    self.current_label.configure(
                        text=f"Current URL ({index + 1}/{len(self.contactus_rows)}): {url or '(missing URL)'}"
                    )
                elif event == "result":
                    index, result, duration = payload
                    self.reviewed_results.append(result)
                    for item in self.table.get_children():
                        if self.table.index(item) == index:
                            self.table.set(item, "status", result["review_status"] or "")
                            self.table.set(item, "duration", f"{duration:.3f}")
                            break
                    self._update_counts()
                elif event == "finished":
                    elapsed = time.perf_counter() - self.review_started
                    self.review_running = False
                    self._set_controls(True)
                    self.current_label.configure(text="Current URL: —")
                    self.completion_label.configure(
                        text=f"Completed at: {datetime.now().astimezone().isoformat(timespec='seconds')}"
                    )
                    self.duration_label.configure(text=f"Total run time: {elapsed:.3f} seconds")
                    report_path = self.url_path.with_name(
                        f"{self.url_path.stem}_reviewed.csv"
                    ) if self.url_path else None
                    self.preview_label.configure(
                        text=f"Reviewed URLs: {len(self.reviewed_results)} | Report: {report_path}"
                    )
                elif event == "error":
                    self.review_running = False
                    self._set_controls(True)
                    self.current_label.configure(text="Review stopped because of an error.")
                    self.completion_label.configure(
                        text=f"Stopped at: {datetime.now().astimezone().isoformat(timespec='seconds')}"
                    )
                    elapsed = time.perf_counter() - self.review_started
                    self.duration_label.configure(text=f"Elapsed before error: {elapsed:.3f} seconds")
                    messagebox.showerror("URL review failed", str(payload), parent=self.root)
        except queue.Empty:
            pass
        self.root.after(100, self._process_events)

    def _update_counts(self) -> None:
        statuses = [row.get("review_status") for row in self.reviewed_results]
        self.success_label.configure(
            text=f"Loaded: {sum(status == 'success' for status in statuses)}"
        )
        self.skipped_label.configure(
            text=f"CAPTCHA skipped: {sum(status == 'captcha_skipped' for status in statuses)}"
        )
        self.failed_label.configure(
            text=f"Failed: {sum(status == 'failed' for status in statuses)}"
        )


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler("captcha_run.log", encoding="utf-8")],
    )
    root = tk.Tk()
    CsvReportPanel(root)
    root.mainloop()


if __name__ == "__main__":
    main()