from __future__ import annotations

import csv
import html
import json
import os
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, asdict
from pathlib import Path
import tkinter as tk
from tkinter import BooleanVar, END, StringVar, Tk, filedialog, messagebox, ttk

import requests

ROOT = Path(__file__).resolve().parent
CFG = ROOT / "sweeper_config.json"
PROVIDERS = ROOT / "providers.json"
OUTDIR = ROOT / "sweeper_results"
OUTDIR.mkdir(exist_ok=True)

ENCODINGS = [
    ("binary", "Binary", "01"),
    ("octal", "Octal", "0-7"),
    ("decimal", "Decimal", "0-9"),
    ("hex", "Hex", "0-9A-Fa-f"),
    ("base32", "Base32", "A-Z2-7"),
    ("base36", "Base36", "0-9a-z"),
    ("base58", "Base58", "1-9A-HJ-NP-Za-km-z"),
    ("base64", "Base64", "A-Za-z0-9+/"),
    ("base85", "Base85", "!-u"),
]

DEFAULT_CFG = {
    "enabled": True,
    "poll_seconds": 300,
    "max_results_per_cycle": 2500,
    "output_folder": str(OUTDIR),
    "queries": [],
    "search_modes": {
        "literal_substring": True,
        "exact_word": False,
        "exact_phrase": False,
        "regular_expression": False,
        "length_constrained_regex": False,
        "prefix_match": False,
        "suffix_match": False,
        "wildcard_search": False,
        "case_insensitive": True,
        "allow_multiline_dotall": False,
        "whole_field_only": False,
    },
    "encoding_filters": {
        "binary": False,
        "octal": False,
        "decimal": False,
        "hex": False,
        "base32": False,
        "base36": False,
        "base58": False,
        "base64": False,
        "base85": False,
    },
    "exact_length": 32,
    "min_length": 32,
    "max_length": 32,
    "allow_spaces": False,
    "allow_punctuation": True,
    "allow_newlines": True,
    "case_insensitive": True,
    "whole_field_only": True,
    "regex_patterns": [],
    "source_urls": [],
}

DEFAULT_PROVIDERS = [
    {"name": "GoogleMain", "type": "Google CSE", "base_url": "https://www.googleapis.com/customsearch/v1", "api_key": "", "engine_id": "", "enabled": True, "query_param": "q", "key_param": "key", "engine_param": "cx", "results_param": "num", "results_limit": 10},
    {"name": "SerpApiMain", "type": "SerpApi", "base_url": "https://serpapi.com/search.json", "api_key": "", "engine_id": "google", "enabled": False, "query_param": "q", "key_param": "api_key", "engine_param": "engine", "results_param": "num", "results_limit": 10},
    {"name": "BraveMain", "type": "Brave Search", "base_url": "https://api.search.brave.com/res/v1/web/search", "api_key": "", "engine_id": "", "enabled": False, "query_param": "q", "key_param": "api_key", "engine_param": "", "results_param": "count", "results_limit": 10},
]

@dataclass
class Provider:
    name: str
    type: str
    base_url: str
    api_key: str = ""
    engine_id: str = ""
    enabled: bool = True
    query_param: str = "q"
    key_param: str = "key"
    engine_param: str = "cx"
    results_param: str = "num"
    results_limit: int = 10

def load_json(path: Path, default):
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    path.write_text(json.dumps(default, indent=2), encoding="utf-8")
    return default

def save_json(path: Path, data):
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")

def load_cfg():
    data = load_json(CFG, DEFAULT_CFG)
    merged = dict(DEFAULT_CFG)
    merged.update(data)
    merged["search_modes"] = {**DEFAULT_CFG["search_modes"], **data.get("search_modes", {})}
    merged["encoding_filters"] = {**DEFAULT_CFG["encoding_filters"], **data.get("encoding_filters", {})}
    return merged

def save_cfg(cfg):
    save_json(CFG, cfg)

def load_providers():
    data = load_json(PROVIDERS, DEFAULT_PROVIDERS)
    return [Provider(**x) for x in data]

def save_providers(providers):
    save_json(PROVIDERS, [asdict(p) for p in providers])

def build_regex(cfg):
    selected = cfg["encoding_filters"]
    mn = max(1, int(cfg["min_length"]))
    mx = max(mn, int(cfg["max_length"]))
    parts = []
    for key, _, charset in ENCODINGS:
        if not selected.get(key):
            continue
        if key == "base64":
            core = f"[{charset}]{{{mn},{mx}}}={{{0,2}}}".replace("={{{0,2}}}", "={0,2}")
        else:
            core = f"[{charset}]{{{mn},{mx}}}"
        parts.append(core)
    if not parts:
        return ""
    pat = "|".join(parts)
    if cfg.get("whole_field_only", False):
        pat = f"^(?:{pat})$"
    if cfg.get("case_insensitive", False):
        pat = "(?i)" + pat
    if cfg.get("allow_multiline_dotall", False):
        pat = "(?s)" + pat
    return pat

def normalize_results(provider, payload, query):
    items = []
    if isinstance(payload, dict):
        if "items" in payload:
            items = payload["items"]
        elif "organic_results" in payload:
            items = payload["organic_results"]
        elif isinstance(payload.get("web"), dict):
            items = payload["web"].get("results", [])
    elif isinstance(payload, list):
        items = payload
    rows = []
    for item in items:
        rows.append({
            "query": query,
            "source": provider.name,
            "title": item.get("title") or item.get("name") or "",
            "url": item.get("link") or item.get("url") or item.get("href") or "",
            "snippet": item.get("snippet") or item.get("description") or item.get("body") or "",
        })
    return rows

def query_provider(provider, query):
    params = {provider.query_param: query}
    if provider.api_key and provider.key_param:
        params[provider.key_param] = provider.api_key
    if provider.engine_id and provider.engine_param:
        params[provider.engine_param] = provider.engine_id
    if provider.results_limit and provider.results_param:
        params[provider.results_param] = provider.results_limit
    headers = {}
    if provider.type.lower().startswith("brave") and provider.api_key:
        headers["X-Subscription-Token"] = provider.api_key
    r = requests.get(provider.base_url, params=params, headers=headers, timeout=30)
    r.raise_for_status()
    return normalize_results(provider, r.json(), query)

def export_results(rows, outdir):
    outdir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    csv_path = outdir / f"results_{stamp}.csv"
    json_path = outdir / f"results_{stamp}.json"
    html_path = outdir / f"results_{stamp}.html"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["query", "source", "title", "url", "snippet"])
        w.writeheader()
        w.writerows(rows)
    json_path.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    body = "\n".join(
        f"<tr><td>{html.escape(r['query'])}</td><td>{html.escape(r['source'])}</td><td>{html.escape(r['title'])}</td><td><a href='{html.escape(r['url'])}'>{html.escape(r['url'])}</a></td><td>{html.escape(r['snippet'])}</td></tr>"
        for r in rows
    )
    html_path.write_text(f"<html><body><table border='1'><tr><th>query</th><th>source</th><th>title</th><th>url</th><th>snippet</th></tr>{body}</table></body></html>", encoding="utf-8")
    return csv_path, json_path, html_path

class EditDialog(tk.Toplevel):
    def __init__(self, master, provider=None):
        super().__init__(master)
        self.title("Provider")
        self.resizable(False, False)
        provider = provider or Provider("GoogleMain", "Google CSE", "https://www.googleapis.com/customsearch/v1")
        self.vars = {}
        fields = ["name", "type", "base_url", "api_key", "engine_id", "query_param", "key_param", "engine_param", "results_param"]
        for i, field in enumerate(fields):
            ttk.Label(self, text=field).grid(row=i, column=0, sticky="w", padx=8, pady=3)
            sv = StringVar(value=getattr(provider, field))
            ttk.Entry(self, textvariable=sv, width=52).grid(row=i, column=1, padx=8, pady=3)
            self.vars[field] = sv
        self.enabled = BooleanVar(value=provider.enabled)
        ttk.Checkbutton(self, text="enabled", variable=self.enabled).grid(row=len(fields), column=1, sticky="w", padx=8, pady=4)
        ttk.Button(self, text="OK", command=self._ok).grid(row=len(fields)+1, column=1, sticky="e", padx=8, pady=8)
        self.result = None
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _ok(self):
        self.result = Provider(
            name=self.vars["name"].get().strip(),
            type=self.vars["type"].get().strip(),
            base_url=self.vars["base_url"].get().strip(),
            api_key=self.vars["api_key"].get().strip(),
            engine_id=self.vars["engine_id"].get().strip(),
            enabled=self.enabled.get(),
            query_param=self.vars["query_param"].get().strip() or "q",
            key_param=self.vars["key_param"].get().strip() or "key",
            engine_param=self.vars["engine_param"].get().strip() or "cx",
            results_param=self.vars["results_param"].get().strip() or "num",
        )
        self.destroy()

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("MANY_SEARCH Sweeper")
        self.geometry("1180x860")
        self.cfg = load_cfg()
        self.providers = load_providers()
        self.queue = queue.Queue()
        self.stop_evt = threading.Event()
        self.running = False
        self.enc_vars = {}
        self._build()
        self._load_into_ui()
        self.after(150, self._drain_queue)

    def _build(self):
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True)
        p1 = ttk.Frame(nb)
        p2 = ttk.Frame(nb)
        p3 = ttk.Frame(nb)
        p4 = ttk.Frame(nb)
        p5 = ttk.Frame(nb)
        nb.add(p1, text="Search")
        nb.add(p2, text="Encoding Filters")
        nb.add(p3, text="Regex Preview")
        nb.add(p4, text="Providers")
        nb.add(p5, text="Output")

        self.enabled_var = BooleanVar()
        self.poll_var = StringVar()
        self.maxres_var = StringVar()
        self.out_folder_var = StringVar()
        self.exact_length_var = StringVar()
        self.min_length_var = StringVar()
        self.max_length_var = StringVar()
        self.allow_spaces_var = BooleanVar()
        self.allow_punct_var = BooleanVar()
        self.allow_newlines_var = BooleanVar()
        self.case_insensitive_var = BooleanVar()
        self.whole_field_var = BooleanVar()

        p1.columnconfigure(1, weight=1)
        ttk.Checkbutton(p1, text="Enable sweeper", variable=self.enabled_var).grid(row=0, column=0, sticky="w", padx=8, pady=8)
        ttk.Label(p1, text="Poll seconds").grid(row=1, column=0, sticky="w", padx=8)
        ttk.Entry(p1, textvariable=self.poll_var).grid(row=1, column=1, sticky="ew", padx=8)
        ttk.Label(p1, text="Max results / cycle").grid(row=2, column=0, sticky="w", padx=8)
        ttk.Entry(p1, textvariable=self.maxres_var).grid(row=2, column=1, sticky="ew", padx=8)
        ttk.Label(p1, text="Queries, one per line").grid(row=3, column=0, sticky="nw", padx=8, pady=(8, 0))
        self.queries = tk.Text(p1, height=14)
        self.queries.grid(row=3, column=1, sticky="nsew", padx=8, pady=8)
        p1.rowconfigure(3, weight=1)
        ttk.Button(p1, text="Run One Cycle", command=self.run_cycle).grid(row=4, column=1, sticky="w", padx=8, pady=4)
        ttk.Button(p1, text="Start Perpetual", command=self.start_loop).grid(row=4, column=1, sticky="w", padx=140, pady=4)
        ttk.Button(p1, text="Stop", command=self.stop_loop).grid(row=4, column=1, sticky="w", padx=270, pady=4)

        p2.columnconfigure(1, weight=1)
        row = 0
        ttk.Label(p2, text="Pick one or more encoding families to search in parallel.").grid(row=row, column=0, columnspan=3, sticky="w", padx=8, pady=8)
        row += 1
        for key, label, charset in ENCODINGS:
            var = BooleanVar()
            self.enc_vars[key] = var
            ttk.Checkbutton(p2, text=label, variable=var, command=self.refresh_preview).grid(row=row, column=0, sticky="w", padx=8, pady=4)
            ttk.Label(p2, text=charset).grid(row=row, column=1, sticky="w", padx=8)
            row += 1
        ttk.Separator(p2, orient="horizontal").grid(row=row, column=0, columnspan=3, sticky="ew", padx=8, pady=8)
        row += 1
        ttk.Label(p2, text="Exact length").grid(row=row, column=0, sticky="w", padx=8)
        ttk.Entry(p2, textvariable=self.exact_length_var, width=12).grid(row=row, column=1, sticky="w", padx=8)
        row += 1
        ttk.Label(p2, text="Min length").grid(row=row, column=0, sticky="w", padx=8)
        ttk.Entry(p2, textvariable=self.min_length_var, width=12).grid(row=row, column=1, sticky="w", padx=8)
        row += 1
        ttk.Label(p2, text="Max length").grid(row=row, column=0, sticky="w", padx=8)
        ttk.Entry(p2, textvariable=self.max_length_var, width=12).grid(row=row, column=1, sticky="w", padx=8)
        row += 1
        ttk.Checkbutton(p2, text="Allow spaces", variable=self.allow_spaces_var, command=self.refresh_preview).grid(row=row, column=0, sticky="w", padx=8, pady=4)
        row += 1
        ttk.Checkbutton(p2, text="Allow punctuation", variable=self.allow_punct_var, command=self.refresh_preview).grid(row=row, column=0, sticky="w", padx=8, pady=4)
        row += 1
        ttk.Checkbutton(p2, text="Allow newlines", variable=self.allow_newlines_var, command=self.refresh_preview).grid(row=row, column=0, sticky="w", padx=8, pady=4)
        row += 1
        ttk.Checkbutton(p2, text="Case-insensitive", variable=self.case_insensitive_var, command=self.refresh_preview).grid(row=row, column=0, sticky="w", padx=8, pady=4)
        row += 1
        ttk.Checkbutton(p2, text="Whole field only", variable=self.whole_field_var, command=self.refresh_preview).grid(row=row, column=0, sticky="w", padx=8, pady=4)

        p3.columnconfigure(0, weight=1)
        p3.rowconfigure(1, weight=1)
        ttk.Label(p3, text="Generated regex preview").grid(row=0, column=0, sticky="w", padx=8, pady=8)
        self.preview = tk.Text(p3, height=18)
        self.preview.grid(row=1, column=0, sticky="nsew", padx=8, pady=8)
        ttk.Button(p3, text="Refresh Preview", command=self.refresh_preview).grid(row=2, column=0, sticky="w", padx=8, pady=8)

        p4.columnconfigure(0, weight=1)
        self.provider_list = ttk.Treeview(p4, columns=("name", "type", "enabled", "base_url", "engine_id"), show="headings", height=12)
        for col, width in [("name", 160), ("type", 140), ("enabled", 90), ("base_url", 420), ("engine_id", 140)]:
            self.provider_list.heading(col, text=col)
            self.provider_list.column(col, width=width)
        self.provider_list.grid(row=0, column=0, columnspan=4, sticky="nsew", padx=8, pady=8)
        ttk.Button(p4, text="Add", command=self.add_provider).grid(row=1, column=0, padx=8, pady=4, sticky="w")
        ttk.Button(p4, text="Edit", command=self.edit_provider).grid(row=1, column=1, padx=8, pady=4, sticky="w")
        ttk.Button(p4, text="Delete", command=self.del_provider).grid(row=1, column=2, padx=8, pady=4, sticky="w")
        ttk.Button(p4, text="Save Providers", command=self.save_providers_file).grid(row=1, column=3, padx=8, pady=4, sticky="w")
        p4.rowconfigure(0, weight=1)
        p4.columnconfigure(0, weight=1)

        p5.columnconfigure(1, weight=1)
        ttk.Label(p5, text="Output folder").grid(row=0, column=0, sticky="w", padx=8, pady=8)
        ttk.Entry(p5, textvariable=self.out_folder_var).grid(row=0, column=1, sticky="ew", padx=8)
        ttk.Button(p5, text="Browse", command=self.browse_folder).grid(row=0, column=2, padx=8)
        ttk.Button(p5, text="Save Config", command=self.save).grid(row=1, column=0, padx=8, pady=10)
        ttk.Button(p5, text="Open Output Folder", command=self.open_output).grid(row=1, column=1, padx=8, pady=10, sticky="w")
        self.log = tk.Text(p5, height=18)
        self.log.grid(row=2, column=0, columnspan=3, sticky="nsew", padx=8, pady=8)
        p5.rowconfigure(2, weight=1)

    def _load_into_ui(self):
        self.enabled_var.set(bool(self.cfg.get("enabled", True)))
        self.poll_var.set(str(self.cfg.get("poll_seconds", 300)))
        self.maxres_var.set(str(self.cfg.get("max_results_per_cycle", 25)))
        self.out_folder_var.set(self.cfg.get("output_folder", str(OUTDIR)))
        self.exact_length_var.set(str(self.cfg.get("exact_length", 32)))
        self.min_length_var.set(str(self.cfg.get("min_length", 32)))
        self.max_length_var.set(str(self.cfg.get("max_length", 32)))
        self.allow_spaces_var.set(bool(self.cfg.get("allow_spaces", False)))
        self.allow_punct_var.set(bool(self.cfg.get("allow_punctuation", True)))
        self.allow_newlines_var.set(bool(self.cfg.get("allow_newlines", True)))
        self.case_insensitive_var.set(bool(self.cfg.get("case_insensitive", True)))
        self.whole_field_var.set(bool(self.cfg.get("whole_field_only", True)))
        for k, v in self.cfg.get("encoding_filters", {}).items():
            if k in self.enc_vars:
                self.enc_vars[k].set(bool(v))
        self.queries.delete("1.0", "end")
        self.queries.insert("1.0", "\n".join(self.cfg.get("queries", [])))
        self.refresh_preview()
        self.refresh_provider_table()

    def collect(self):
        return {
            **self.cfg,
            "enabled": self.enabled_var.get(),
            "poll_seconds": int(self.poll_var.get() or 300),
            "max_results_per_cycle": int(self.maxres_var.get() or 25),
            "output_folder": self.out_folder_var.get().strip(),
            "queries": [x.strip() for x in self.queries.get("1.0", "end").splitlines() if x.strip()],
            "encoding_filters": {k: v.get() for k, v in self.enc_vars.items()},
            "exact_length": int(self.exact_length_var.get() or 32),
            "min_length": int(self.min_length_var.get() or 32),
            "max_length": int(self.max_length_var.get() or 32),
            "allow_spaces": self.allow_spaces_var.get(),
            "allow_punctuation": self.allow_punct_var.get(),
            "allow_newlines": self.allow_newlines_var.get(),
            "case_insensitive": self.case_insensitive_var.get(),
            "whole_field_only": self.whole_field_var.get(),
        }

    def refresh_preview(self):
        cfg = self.collect()
        pat = build_regex(cfg)
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", pat)

    def save(self):
        self.cfg = self.collect()
        Path(self.cfg["output_folder"]).mkdir(parents=True, exist_ok=True)
        save_cfg(self.cfg)
        self.log_write(f"Saved config to {CFG}")

    def browse_folder(self):
        d = filedialog.askdirectory(initialdir=self.out_folder_var.get() or str(OUTDIR))
        if d:
            self.out_folder_var.set(d)

    def open_output(self):
        p = Path(self.out_folder_var.get() or str(OUTDIR))
        p.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(str(p))

    def refresh_provider_table(self):
        for item in self.provider_list.get_children():
            self.provider_list.delete(item)
        for i, p in enumerate(self.providers):
            self.provider_list.insert("", END, iid=str(i), values=(p.name, p.type, "yes" if p.enabled else "no", p.base_url, p.engine_id))

    def save_providers_file(self):
        save_providers(self.providers)
        self.log_write(f"Saved providers to {PROVIDERS}")

    def add_provider(self):
        dlg = EditDialog(self)
        self.wait_window(dlg)
        if dlg.result:
            self.providers.append(dlg.result)
            self.refresh_provider_table()

    def edit_provider(self):
        sel = self.provider_list.selection()
        if not sel:
            return
        idx = int(sel[0])
        dlg = EditDialog(self, self.providers[idx])
        self.wait_window(dlg)
        if dlg.result:
            self.providers[idx] = dlg.result
            self.refresh_provider_table()

    def del_provider(self):
        sel = self.provider_list.selection()
        if not sel:
            return
        idx = int(sel[0])
        del self.providers[idx]
        self.refresh_provider_table()

    def run_cycle(self):
        self.save()
        queries = self.cfg.get("queries", [])
        enabled = [p for p in self.providers if p.enabled]
        all_rows = []
        with ThreadPoolExecutor(max_workers=max(1, len(enabled))) as ex:
            for query in queries:
                futs = {ex.submit(query_provider, p, query): p for p in enabled}
                for fut in as_completed(futs):
                    p = futs[fut]
                    try:
                        all_rows.extend(fut.result())
                    except Exception as e:
                        self.queue.put(f"{p.name} error: {e}")
        dedup = {}
        for row in all_rows:
            key = row.get("url") or row.get("title")
            if key:
                dedup[key] = row
        rows = list(dedup.values())[: int(self.cfg.get("max_results_per_cycle", 2500))]
        outdir = Path(self.cfg.get("output_folder", str(OUTDIR)))
        csv_path, json_path, html_path = export_results(rows, outdir)
        self.queue.put(f"Wrote {len(rows)} results")
        self.queue.put(str(csv_path))
        self.queue.put(str(json_path))
        self.queue.put(str(html_path))

    def start_loop(self):
        if self.running:
            return
        self.stop_evt.clear()
        self.running = True
        threading.Thread(target=self._loop_worker, daemon=True).start()

    def _loop_worker(self):
        while not self.stop_evt.is_set():
            try:
                self.run_cycle()
            except Exception as e:
                self.queue.put(f"loop error: {e}")
            time.sleep(max(1, int(self.poll_var.get() or 300)))
        self.running = False

    def stop_loop(self):
        self.stop_evt.set()
        self.running = False

    def _drain_queue(self):
        try:
            while True:
                self.log_write(self.queue.get_nowait())
        except queue.Empty:
            pass
        self.after(150, self._drain_queue)

    def log_write(self, text):
        self.log.insert("end", text + "\n")
        self.log.see("end")

if __name__ == "__main__":
    if not CFG.exists():
        save_cfg(DEFAULT_CFG)
    if not PROVIDERS.exists():
        save_providers([Provider(**x) for x in DEFAULT_PROVIDERS])
    App().mainloop()

