"""Small Explorer results window. Disk and clipboard work stays off the Tk thread."""

from __future__ import annotations

import argparse
import os
import tkinter as tk
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from tkinter import filedialog, ttk
from tkinter.scrolledtext import ScrolledText

from . import core, windows
from .cli import count_text, file_detail, mb, parse_mb


def launch(files: Sequence[Path]) -> int:
    root = tk.Tk()
    root.title("FitSend")
    if not files:
        root.withdraw()
        selected = filedialog.askopenfilenames(
            parent=root,
            title="Prepare attachments with FitSend",
            filetypes=[("Photos and PDFs", "*.jpg *.jpeg *.png *.webp *.pdf")],
        )
        if not selected:
            root.destroy()
            return 0
        files = [Path(path) for path in selected]
        root.deiconify()
    window = ResultsWindow(root, files, Path.home() / "FitSend")
    root.after_idle(window.prepare)
    root.mainloop()
    return 0


class ResultsWindow:
    def __init__(self, root: tk.Tk, files: Sequence[Path], destination: Path):
        self.root = root
        self.files = files
        self.destination = destination
        self.batch: core.Batch | None = None
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.busy = False
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.minsize(580, 350)
        self.limit = tk.StringVar(root, "25")
        self.split = tk.BooleanVar(root, True)
        self.status = tk.StringVar(root)
        self.summary = tk.StringVar(root, f"{count_text(len(files), 'file')} selected")

        frame = ttk.Frame(root, padding=22)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="FitSend", font=("Segoe UI", 19, "bold")).pack(anchor="w")
        ttk.Label(frame, textvariable=self.summary).pack(anchor="w", pady=(2, 14))

        options = ttk.Frame(frame)
        options.pack(fill="x")
        ttk.Label(options, text="Limit per group (MB)").pack(side="left")
        self.budget = ttk.Combobox(
            options, values=(5, 10, 20, 25, 50), textvariable=self.limit, width=8
        )
        self.budget.pack(side="left", padx=8)
        self.split_box = ttk.Checkbutton(options, text="Allow multiple groups", variable=self.split)
        self.split_box.pack(side="left", padx=(0, 12))
        self.again = ttk.Button(options, text="Prepare again", command=self.prepare)
        self.again.pack(side="right")

        table = ttk.Frame(frame)
        table.pack(fill="both", expand=True, pady=(16, 8))
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            table,
            columns=("part", "files", "changed", "size"),
            show="headings",
            selectmode="browse",
            height=5,
        )
        for key, title, size in (
            ("part", "Group", 112),
            ("files", "Files", 65),
            ("changed", "Converted to JPEG", 147),
            ("size", "Attachments", 143),
        ):
            anchor = "w" if key == "part" else "e"
            self.tree.heading(key, text=title, anchor=anchor)
            self.tree.column(key, width=size, minwidth=55, anchor=anchor)
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.bind("<Double-1>", lambda _: self.open_folder())
        self.tree.bind("<<TreeviewSelect>>", lambda _: self.controls())

        bar = ttk.Frame(frame)
        bar.pack(fill="x", pady=(0, 10))
        self.open = ttk.Button(bar, text="Open group folder", command=self.open_folder)
        self.open.pack(side="left")
        self.details = ttk.Button(bar, text="File details", command=self.show_details)
        self.details.pack(side="left", padx=(8, 0))
        self.copy = ttk.Button(bar, text="Copy files to clipboard", command=self.copy_files)
        self.copy.pack(side="left", padx=8)
        self.progress = ttk.Progressbar(bar, mode="indeterminate", length=95)
        self.progress.pack(side="right")
        self.note = ttk.Label(frame, textvariable=self.status, wraplength=520, justify="left")
        self.note.pack(anchor="w", fill="x", pady=(2, 6))
        self.note.bind("<Configure>", lambda event: self.note.configure(wraplength=event.width))
        ttk.Label(
            frame, text="Attach one group per email. Originals stay intact. Nothing is sent."
        ).pack(anchor="w")
        self.controls()

    def close(self) -> None:
        if self.busy:
            self.status.set("Please wait for the current operation to finish before closing.")
            return
        self.pool.shutdown(wait=False)
        self.root.destroy()

    def selected(self) -> core.Group | None:
        selected = self.tree.selection()
        if self.batch is None or not selected:
            return None
        return self.batch.groups[int(selected[0])]

    def controls(self) -> None:
        for widget in (self.budget, self.again, self.split_box):
            widget.state(["disabled"] if self.busy else ["!disabled"])
        can_use_group = not self.busy and self.selected() is not None
        for button in (self.open, self.details, self.copy):
            button.state(["!disabled"] if can_use_group else ["disabled"])

    def run(self, action: Callable, success: Callable, message: str) -> None:
        if self.busy:
            return
        self.busy = True
        self.status.set(message)
        self.progress.start(15)
        self.controls()
        future = self.pool.submit(action)
        self.root.after(70, self.finish, future, success)

    def finish(self, future: Future, success: Callable) -> None:
        if not future.done():
            self.root.after(70, self.finish, future, success)
            return
        self.progress.stop()
        self.busy = False
        failure = future.exception()
        if failure is None:
            success(future.result())
        elif isinstance(failure, (core.FitSendError, windows.ShellError, OSError)):
            self.status.set(str(failure))
        else:
            # pythonw has no console. Show a recovery action for unexpected errors.
            self.status.set(
                "Could not finish. Retry with fewer files or run fitsend in a terminal."
            )
        self.controls()

    def prepare(self) -> None:
        if self.busy:
            return
        try:
            limit = parse_mb(self.limit.get())
        except argparse.ArgumentTypeError as exc:
            self.status.set(str(exc))
            self.budget.focus_set()
            return
        allow_split = self.split.get()
        self.batch = None
        self.tree.delete(*self.tree.get_children())
        self.summary.set(f"{count_text(len(self.files), 'file')} selected")
        self.run(
            lambda: core.prepare(
                self.files, self.destination, limit_bytes=limit, allow_split=allow_split
            ),
            self.ready,
            "Preparing local copies…",
        )

    def ready(self, batch: core.Batch) -> None:
        self.batch = batch
        self.summary.set(
            f"{mb(batch.original_bytes)} in · {mb(batch.total_bytes)} out · "
            f"{mb(batch.limit_bytes)} limit per group"
        )
        for i, group in enumerate(batch.groups):
            converted = sum(item.quality is not None for item in group.files)
            self.tree.insert(
                "",
                "end",
                iid=str(i),
                values=(group.folder.name, len(group.files), converted, mb(group.total_bytes)),
            )
        self.tree.selection_set("0")
        self.tree.focus("0")
        self.status.set(f"Saved in {batch.folder}. Preparing again creates a new folder.")

    def open_folder(self) -> None:
        group = self.selected()
        if group is not None and not self.busy:
            try:
                if not group.folder.is_dir() or group.folder.is_symlink():
                    raise OSError
                os.startfile(str(group.folder.absolute()), "explore")
            except OSError:
                self.status.set(f"Could not open {group.folder}. Check the saved location.")

    def show_details(self) -> None:
        group = self.selected()
        if group is None or self.busy:
            return
        dialog = tk.Toplevel(self.root)
        dialog.title(f"FitSend | {group.folder.name}")
        dialog.transient(self.root)
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        text = ScrolledText(dialog, wrap="word", width=70, height=14, font=("Segoe UI", 10))
        text.pack(fill="both", expand=True, padx=14, pady=14)
        for item in group.files:
            text.insert("end", file_detail(item) + "\n\n")
        text.insert("end", "Unchanged copies retain metadata, including any embedded locations.")
        text.configure(state="disabled")
        ttk.Button(dialog, text="Close", command=dialog.destroy).pack(pady=(0, 14))

    def copy_files(self) -> None:
        group = self.selected()
        if group is not None and not self.busy:
            self.run(
                lambda: windows.copy_files([item.path for item in group.files]),
                lambda _: self.status.set(
                    f"Copied {group.folder.name}. Paste into a file-aware app or attach manually."
                ),
                "Copying the selected group to the clipboard…",
            )
