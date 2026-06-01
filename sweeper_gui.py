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
RPC_PROVIDERS = ROOT / "rpc_providers.json"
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

# ---------------------------------------------------------------------------
# "Fetch" discovery: harvest up to N public endpoints, auto-mapped by encoding
# family. RPC endpoints (keyless, JSON-RPC) and public search APIs are kept in
# SEPARATE registries. hex -> EVM chains, base58 -> Solana, etc.
# ---------------------------------------------------------------------------
DEFAULT_MAX_FETCH = 10000
FETCH_HTTP_TIMEOUT = 250

# Which encoding families map to which RPC ecosystem.
ENCODING_RPC_MAP = {
    "hex": "evm",       # 0x... addresses / hashes are hex -> EVM JSON-RPC
    "base58": "solana", # Solana pubkeys are base58 -> Solana JSON-RPC
}

# Public registry of EVM chains + their RPC URLs (keyless).
CHAINLIST_URL = "https://chainlist.org/rpcs.json"

# Built-in keyless Solana RPC seed (used for base58/Solana family).
SOLANA_RPC_SEED = [
    ("Solana Mainnet (Labs)", "https://api.mainnet-beta.solana.com"),
    ("Solana Mainnet (PublicNode)", "https://solana-rpc.publicnode.com"),
    ("Solana Mainnet (dRPC)", "https://solana.drpc.org"),
    ("Solana Mainnet (Ankr)", "https://rpc.ankr.com/solana"),
    ("Solana Mainnet (Helius demo)", "https://mainnet.helius-rpc.com"),
    ("Solana Devnet (Labs)", "https://api.devnet.solana.com"),
    ("Solana Testnet (Labs)", "https://api.testnet.solana.com"),
]

# Encoding-aware catalog of public search APIs. Each entry is tagged with the
# encoding families it is most useful for; "*" means general-purpose (matches
# any encoding). Fetch returns the entries whose tags intersect the encoding
# families you have checked, so discovery is targeted to what you're hunting.
SEARCH_API_CATALOG = [
    # ---- general-purpose web / code / text search (match any encoding) ----
    {"encodings": ["*"], "name": "DuckDuckGo IA", "type": "DuckDuckGo", "base_url": "https://api.duckduckgo.com/", "query_param": "q", "results_param": "", "results_limit": 0},
    {"encodings": ["*"], "name": "Wikipedia OpenSearch", "type": "Wikipedia", "base_url": "https://en.wikipedia.org/w/api.php", "query_param": "search", "results_param": "limit", "results_limit": 20},
    {"encodings": ["*"], "name": "GitHub Code Search", "type": "GitHub", "base_url": "https://api.github.com/search/code", "query_param": "q", "results_param": "per_page", "results_limit": 30},
    {"encodings": ["*"], "name": "GitHub Repo Search", "type": "GitHub", "base_url": "https://api.github.com/search/repositories", "query_param": "q", "results_param": "per_page", "results_limit": 30},
    {"encodings": ["*"], "name": "Stack Exchange", "type": "StackExchange", "base_url": "https://api.stackexchange.com/2.3/search/advanced", "query_param": "q", "results_param": "pagesize", "results_limit": 30},
    {"encodings": ["*"], "name": "Internet Archive", "type": "ArchiveOrg", "base_url": "https://archive.org/advancedsearch.php", "query_param": "q", "results_param": "rows", "results_limit": 20},
    {"encodings": ["*"], "name": "npm Registry Search", "type": "npm", "base_url": "https://registry.npmjs.org/-/v1/search", "query_param": "text", "results_param": "size", "results_limit": 20},
    # ---- hex: function selectors / addresses / hashes ----
    {"encodings": ["hex"], "name": "4byte Signatures", "type": "4byte", "base_url": "https://www.4byte.directory/api/v1/signatures/", "query_param": "hex_signature", "results_param": "", "results_limit": 0},
    {"encodings": ["hex"], "name": "4byte Event Sigs", "type": "4byte", "base_url": "https://www.4byte.directory/api/v1/event-signatures/", "query_param": "hex_signature", "results_param": "", "results_limit": 0},
    {"encodings": ["hex", "base58"], "name": "Blockchair Search", "type": "Blockchair", "base_url": "https://api.blockchair.com/ethereum/dashboards/address/", "query_param": "", "results_param": "", "results_limit": 0},
    # ---- base58: bitcoin / solana style addresses ----
    {"encodings": ["base58"], "name": "Mempool.space Address", "type": "Mempool", "base_url": "https://mempool.space/api/address/", "query_param": "", "results_param": "", "results_limit": 0},
    # ---- text encodings (base32/base64/base85): docs / code corpora ----
    {"encodings": ["base32", "base64", "base85", "base36"], "name": "PyPI Search", "type": "PyPI", "base_url": "https://pypi.org/search/", "query_param": "q", "results_param": "", "results_limit": 0},
    {"encodings": ["base32", "base64", "base85"], "name": "CrossRef Works", "type": "CrossRef", "base_url": "https://api.crossref.org/works", "query_param": "query", "results_param": "rows", "results_limit": 20},
    {"encodings": ["base32", "base64", "base85", "base36"], "name": "OpenLibrary Search", "type": "OpenLibrary", "base_url": "https://openlibrary.org/search.json", "query_param": "q", "results_param": "limit", "results_limit": 20},
    # ---- numeric encodings (binary/octal/decimal) ----
    {"encodings": ["decimal", "binary", "octal"], "name": "Numbers API", "type": "Numbers", "base_url": "http://numbersapi.com/", "query_param": "", "results_param": "", "results_limit": 0},
]

DEFAULT_CFG = {
    "enabled": True,
    "poll_seconds": 300,
    "max_results_per_cycle": 2500,
    "max_fetch": DEFAULT_MAX_FETCH,
    "concurrent_providers": 20,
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
    # Unified provider model: a provider is either a web "search" API (GET with
    # a query param) or an "rpc" endpoint (JSON-RPC POST). Both are queried.
    kind: str = "search"          # "search" | "rpc"
    ecosystem: str = ""           # for rpc: "evm" | "solana"
    encoding: str = ""            # encoding family this endpoint maps to
    chain_id: object = None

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

PROVIDER_FIELDS = set(Provider.__dataclass_fields__)


def _looks_like_rpc(entry) -> bool:
    """RPC rows have url/ecosystem and no base_url; search providers have base_url."""
    return (
        isinstance(entry, dict)
        and "base_url" not in entry
        and ("url" in entry or "ecosystem" in entry or entry.get("type") == "json-rpc")
    )


def _rpc_row_to_provider(r: dict) -> "Provider":
    """Turn an rpc_providers.json row into a unified rpc-kind Provider."""
    return Provider(
        name=str(r.get("name") or r.get("url") or "rpc"),
        type=str(r.get("type") or "json-rpc"),
        base_url=str(r.get("url") or r.get("base_url") or ""),
        enabled=bool(r.get("enabled", True)),
        kind="rpc",
        ecosystem=str(r.get("ecosystem") or ""),
        encoding=str(r.get("encoding") or ""),
        chain_id=r.get("chain_id"),
    )


def load_providers():
    """Load ONLY search providers (providers.json). These are the providers the
    sweeper actually queries. RPC endpoints live separately in rpc_providers.json
    as a collection for another project and are NOT loaded here.

    Self-healing: any rpc-shaped rows that leaked into providers.json are moved
    out to rpc_providers.json so the app never crashes and the two stay split.
    """
    data = load_json(PROVIDERS, DEFAULT_PROVIDERS)
    providers, migrated, seen = [], [], set()
    for x in data if isinstance(data, list) else []:
        if not isinstance(x, dict):
            continue
        if _looks_like_rpc(x):
            migrated.append(x)
            continue
        clean = {k: v for k, v in x.items() if k in PROVIDER_FIELDS}
        try:
            p = Provider(**clean)
        except Exception:
            continue
        if p.base_url and p.base_url not in seen:
            providers.append(p)
            seen.add(p.base_url)
    if migrated:
        existing = load_rpc_providers()
        urls = {r.get("url") for r in existing if isinstance(r, dict)}
        for m in migrated:
            if m.get("url") and m["url"] not in urls:
                existing.append(m)
                urls.add(m["url"])
        save_rpc_providers(existing)
        if not providers:
            providers = [Provider(**x) for x in DEFAULT_PROVIDERS]
        save_providers(providers)  # rewrite providers.json clean (search only)
    return providers


def save_providers(providers):
    """Persist search providers only -> providers.json."""
    save_json(PROVIDERS, [asdict(p) for p in providers])

def load_rpc_providers():
    if RPC_PROVIDERS.exists():
        try:
            data = json.loads(RPC_PROVIDERS.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except Exception:
            pass
    return []

def save_rpc_providers(rows):
    save_json(RPC_PROVIDERS, rows)

# ---------------------------------------------------------------------------
# Discovery helpers. All are defensive: network failure falls back to seeds
# and never raises, so a "Fetch" cycle always returns something usable.
# ---------------------------------------------------------------------------
def _fetch_evm_rpcs(limit, log=lambda *_: None):
    """Harvest keyless EVM RPC URLs from the public Chainlist registry."""
    rows = []
    try:
        r = requests.get(CHAINLIST_URL, timeout=FETCH_HTTP_TIMEOUT, headers={"accept": "application/json"})
        r.raise_for_status()
        chains = r.json()
    except Exception as e:
        log(f"Chainlist fetch failed ({e}); skipping EVM.")
        return rows
    for chain in chains if isinstance(chains, list) else []:
        cname = chain.get("name") or f"chain-{chain.get('chainId')}"
        cid = chain.get("chainId")
        for rpc in chain.get("rpc", []) or []:
            url = rpc.get("url") if isinstance(rpc, dict) else rpc
            if not url or not str(url).startswith("http"):
                continue  # skip ws:// and templated {KEY} endpoints
            if "${" in str(url) or "{" in str(url):
                continue
            rows.append({
                "name": f"{cname} ({cid})",
                "url": url,
                "encoding": "hex",
                "ecosystem": "evm",
                "chain_id": cid,
                "type": "json-rpc",
                "source": "chainlist",
                "enabled": True,
            })
            if len(rows) >= limit:
                return rows
    return rows

def _fetch_solana_rpcs(limit, log=lambda *_: None):
    rows = []
    for name, url in SOLANA_RPC_SEED:
        rows.append({
            "name": name, "url": url, "encoding": "base58", "ecosystem": "solana",
            "chain_id": None, "type": "json-rpc", "source": "seed", "enabled": True,
        })
        if len(rows) >= limit:
            break
    return rows

RPC_FETCHERS = {"evm": _fetch_evm_rpcs, "solana": _fetch_solana_rpcs}

def discover_rpc_providers(selected_families, limit, log=lambda *_: None):
    """Auto-map checked encoding families to RPC ecosystems and harvest URLs."""
    ecosystems = []
    for fam in selected_families:
        eco = ENCODING_RPC_MAP.get(fam)
        if eco and eco not in ecosystems:
            ecosystems.append(eco)
    if not ecosystems:
        # Nothing checked maps to an RPC family; default to both known ones.
        ecosystems = ["evm", "solana"]
        log("No RPC-mapped encoding checked; defaulting to EVM + Solana.")
    out = []
    for eco in ecosystems:
        remaining = limit - len(out)
        if remaining <= 0:
            break
        got = RPC_FETCHERS[eco](remaining, log=log)
        log(f"  {eco}: {len(got)} endpoints")
        out.extend(got)
    return out

def discover_search_apis(selected_families, limit, log=lambda *_: None):
    """Find SEARCH-type APIs targeted to the checked encoding families.

    An entry matches if it is general-purpose ("*") or its tags intersect the
    selected encoding families. With nothing checked, returns the whole catalog.
    Each result is tagged with the encoding it serves and enabled so the sweeper
    actually uses it on the next run.
    """
    selected = set(selected_families or [])
    out = []
    for s in SEARCH_API_CATALOG:
        tags = set(s.get("encodings", ["*"]))
        match = ("*" in tags) or (not selected) or bool(tags & selected)
        if not match:
            continue
        served = sorted(tags & selected) or ([] if "*" in tags else sorted(tags))
        out.append({
            "name": s["name"], "type": s["type"], "base_url": s["base_url"],
            "api_key": "", "engine_id": "", "enabled": True,
            "query_param": s.get("query_param", "q"), "key_param": "key",
            "engine_param": "", "results_param": s.get("results_param", "num"),
            "results_limit": s.get("results_limit", 10),
            "kind": "search",
            "encoding": (served[0] if served else "general"),
        })
        if len(out) >= limit:
            break
    log(f"  search APIs matched for {sorted(selected) or 'all encodings'}: {len(out)}")
    return out

DUDS = ROOT / "duds.json"
DIRECTORY_URL = "https://api.apis.guru/v2/list.json"


def load_duds() -> dict:
    """Return {base_url: {reason, ts}} of providers banished for being dead."""
    try:
        d = json.loads(DUDS.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            return d
    except Exception:
        pass
    return {}


def save_duds(d: dict):
    save_json(DUDS, d)


def _spec_base_url(swagger_url, timeout=8):
    """Resolve an OpenAPI spec to its API base URL (servers[0] / host+basePath)."""
    try:
        s = requests.get(swagger_url, timeout=timeout).json()
    except Exception:
        return None
    if not isinstance(s, dict):
        return None
    if s.get("servers"):
        return (s["servers"][0] or {}).get("url")
    if s.get("host"):
        scheme = (s.get("schemes") or ["https"])[0]
        return f"{scheme}://{s['host']}{s.get('basePath', '')}"
    return None


def discover_from_directory(limit, dud_urls=(), log=lambda *_: None):
    """Harvest search-style API candidates from the public APIs.guru directory.

    Broad on purpose: many need keys and will be auto-pruned to duds.json on the
    next run. Skips anything already banished. query_param defaults to 'q'.
    """
    out = []
    try:
        j = requests.get(DIRECTORY_URL, timeout=FETCH_HTTP_TIMEOUT).json()
    except Exception as e:
        log(f"  directory fetch failed ({e}); skipping.")
        return out
    cand = []
    for nm, ent in (j.items() if isinstance(j, dict) else []):
        try:
            v = list(ent["versions"].values())[0]
        except Exception:
            continue
        inf = v.get("info", {})
        cats = inf.get("x-apisguru-categories") or []
        title = inf.get("title") or nm
        if "search" in str(title).lower() or any(c in ("search", "open_data", "text_analysis") for c in cats):
            if v.get("swaggerUrl"):
                cand.append((nm, title, v["swaggerUrl"]))
    log(f"  directory: {len(cand)} search-like APIs found; resolving base URLs...")
    dud = set(dud_urls)
    with ThreadPoolExecutor(max_workers=16) as ex:
        futs = {ex.submit(_spec_base_url, sw): title for nm, title, sw in cand}
        for fut in as_completed(futs):
            title = futs[fut]
            try:
                base = fut.result()
            except Exception:
                base = None
            if not base or not str(base).startswith("http") or base in dud:
                continue
            if "{" in str(base) or "}" in str(base):
                continue  # templated host (e.g. {region}); not directly callable
            out.append({
                "name": str(title)[:60], "type": "apis.guru", "base_url": base,
                "api_key": "", "engine_id": "", "enabled": True,
                "query_param": "q", "key_param": "key", "engine_param": "",
                "results_param": "", "results_limit": 0, "kind": "search",
                "encoding": "general",
            })
            if len(out) >= limit:
                break
    log(f"  directory: {len(out)} candidate search endpoints resolved")
    return out


def _is_hard_dud(exc) -> bool:
    """True if a provider failure means 'dead/unusable forever' (vs transient)."""
    resp = getattr(exc, "response", None)
    if resp is not None and getattr(resp, "status_code", None) in (400, 401, 403, 404, 405, 410, 451):
        return True
    if isinstance(exc, (requests.exceptions.ConnectionError, requests.exceptions.SSLError,
                        requests.exceptions.InvalidURL, requests.exceptions.MissingSchema,
                        requests.exceptions.InvalidSchema)):
        return True
    s = str(exc).lower()
    return ("nameresolution" in s or "failed to resolve" in s or "no address associated" in s)


def _dedupe_by(rows, key):
    seen, out = set(), []
    for r in rows:
        k = r.get(key)
        if k and k not in seen:
            seen.add(k)
            out.append(r)
    return out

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

# JSON-RPC probe method per ecosystem (used to "query" an RPC endpoint).
RPC_PROBE = {
    "evm": ("eth_blockNumber", []),
    "solana": ("getHealth", []),
}
RPC_TIMEOUT = 8


def query_rpc(provider, query):
    """Query a JSON-RPC endpoint. Returns a result row so RPC endpoints act as
    providers: it probes liveness/identity (block height / health) and records
    the endpoint + response as a row that the encoding filters can still scan.
    """
    method, params = RPC_PROBE.get((provider.ecosystem or "").lower(), ("eth_blockNumber", []))
    payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    r = requests.post(
        provider.base_url,
        json=payload,
        headers={"content-type": "application/json", "accept": "application/json"},
        timeout=RPC_TIMEOUT,
    )
    r.raise_for_status()
    data = r.json()
    result = data.get("result") if isinstance(data, dict) else data
    snippet = json.dumps(result) if not isinstance(result, str) else result
    return [{
        "query": query,
        "source": provider.name,
        "title": f"{provider.ecosystem or 'rpc'}:{method} = {result}",
        "url": provider.base_url,
        "snippet": snippet,
    }]


def query_provider(provider, query):
    # Unified dispatch: RPC endpoints are probed; search APIs are queried.
    if getattr(provider, "kind", "search") == "rpc":
        return query_rpc(provider, query)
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
        self.rpc_rows = load_rpc_providers()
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
        p6 = ttk.Frame(nb)
        nb.add(p1, text="Search")
        nb.add(p2, text="Encoding Filters")
        nb.add(p3, text="Regex Preview")
        nb.add(p4, text="Providers")
        nb.add(p6, text="RPC Endpoints")
        nb.add(p5, text="Output")

        self.enabled_var = BooleanVar()
        self.poll_var = StringVar()
        self.maxres_var = StringVar()
        self.maxfetch_var = StringVar()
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
        ttk.Button(p1, text="Fetch Endpoints Now", command=self.do_fetch).grid(row=4, column=1, sticky="w", padx=340, pady=4)
        ttk.Label(
            p1,
            text=("Tip: type  Fetch  (optionally 'Fetch 500') as a query line and Run — it auto-discovers up to "
                  "N public RPC + search endpoints, auto-mapped by the encoding families you checked, and saves them."),
            wraplength=900, foreground="#555",
        ).grid(row=5, column=1, sticky="w", padx=8, pady=(0, 8))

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

        # ---- p6: RPC Endpoints (harvested by "Fetch") ----
        p6.columnconfigure(0, weight=1)
        p6.rowconfigure(2, weight=1)
        top6 = ttk.Frame(p6)
        top6.grid(row=0, column=0, sticky="ew", padx=8, pady=8)
        ttk.Label(top6, text="Max to fetch").pack(side="left")
        ttk.Entry(top6, textvariable=self.maxfetch_var, width=8).pack(side="left", padx=(6, 16))
        ttk.Button(top6, text="Fetch Now", command=self.do_fetch).pack(side="left")
        ttk.Button(top6, text="Save RPC List", command=self.save_rpc_file).pack(side="left", padx=6)
        ttk.Button(top6, text="Clear", command=self.clear_rpc).pack(side="left", padx=6)
        ttk.Button(top6, text="Export CSV", command=self.export_rpc_csv).pack(side="left", padx=6)
        self.rpc_count_lbl = ttk.Label(top6, text="0 endpoints")
        self.rpc_count_lbl.pack(side="left", padx=12)
        ttk.Label(p6, text="Discovered keyless JSON-RPC endpoints, auto-mapped by encoding family (hex=EVM, base58=Solana).").grid(row=1, column=0, sticky="w", padx=8)
        self.rpc_list = ttk.Treeview(p6, columns=("name", "encoding", "ecosystem", "chain_id", "url", "source"), show="headings", height=16)
        for col, width in [("name", 220), ("encoding", 80), ("ecosystem", 90), ("chain_id", 80), ("url", 480), ("source", 100)]:
            self.rpc_list.heading(col, text=col)
            self.rpc_list.column(col, width=width)
        self.rpc_list.grid(row=2, column=0, sticky="nsew", padx=8, pady=8)

    def _load_into_ui(self):
        self.enabled_var.set(bool(self.cfg.get("enabled", True)))
        self.poll_var.set(str(self.cfg.get("poll_seconds", 300)))
        self.maxres_var.set(str(self.cfg.get("max_results_per_cycle", 25)))
        self.maxfetch_var.set(str(self.cfg.get("max_fetch", DEFAULT_MAX_FETCH)))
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
        self.refresh_rpc_table()

    def collect(self):
        return {
            **self.cfg,
            "enabled": self.enabled_var.get(),
            "poll_seconds": int(self.poll_var.get() or 300),
            "max_results_per_cycle": int(self.maxres_var.get() or 25),
            "max_fetch": int(self.maxfetch_var.get() or DEFAULT_MAX_FETCH),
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

    def refresh_rpc_table(self):
        for item in self.rpc_list.get_children():
            self.rpc_list.delete(item)
        for i, r in enumerate(self.rpc_rows):
            self.rpc_list.insert("", END, iid=str(i), values=(
                r.get("name", ""), r.get("encoding", ""), r.get("ecosystem", ""),
                r.get("chain_id", "") if r.get("chain_id") is not None else "",
                r.get("url", ""), r.get("source", ""),
            ))
        if hasattr(self, "rpc_count_lbl"):
            self.rpc_count_lbl.config(text=f"{len(self.rpc_rows)} endpoints")

    def save_rpc_file(self):
        save_rpc_providers(self.rpc_rows)
        self.log_write(f"Saved {len(self.rpc_rows)} RPC endpoints to {RPC_PROVIDERS}")

    def clear_rpc(self):
        self.rpc_rows = []
        save_rpc_providers(self.rpc_rows)
        self.refresh_rpc_table()
        self.log_write("Cleared RPC endpoint list.")

    def export_rpc_csv(self):
        outdir = Path(self.out_folder_var.get() or str(OUTDIR))
        outdir.mkdir(parents=True, exist_ok=True)
        path = outdir / f"rpc_endpoints_{time.strftime('%Y%m%d_%H%M%S')}.csv"
        with path.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["name", "encoding", "ecosystem", "chain_id", "url", "type", "source", "enabled"])
            w.writeheader()
            for r in self.rpc_rows:
                w.writerow({k: r.get(k, "") for k in w.fieldnames})
        self.log_write(f"Exported RPC CSV: {path}")

    def do_fetch(self):
        """Harvest public RPC + search endpoints in a background thread."""
        self.save()  # remember whatever is typed in search + settings first
        limit = int(self.maxfetch_var.get() or DEFAULT_MAX_FETCH)
        selected = [k for k, v in self.enc_vars.items() if v.get()]
        threading.Thread(target=self._fetch_worker, args=(selected, limit), daemon=True).start()

    def _fetch_worker(self, selected_families, limit):
        log = self.queue.put
        log(f"Fetch: discovering endpoints for families: {', '.join(selected_families) or 'all'}...")
        # 1) RPC endpoints -> rpc_providers.json ONLY. Collected for another
        #    project; NOT loaded as providers and never queried by this script.
        rpc_found = discover_rpc_providers(selected_families, limit, log=log)
        merged_rpc = _dedupe_by(self.rpc_rows + rpc_found, "url")[:max(limit, len(self.rpc_rows))]
        added_rpc = len(merged_rpc) - len(self.rpc_rows)
        self.rpc_rows = merged_rpc
        save_rpc_providers(self.rpc_rows)
        # 2) SEARCH APIs -> providers.json (the providers actually used):
        #    (a) encoding-targeted curated catalog, plus
        #    (b) broad candidates harvested from the public APIs.guru directory.
        #    Banished duds are never re-added.
        duds = set(load_duds().keys())
        api_found = discover_search_apis(selected_families, limit, log=log)
        dir_found = discover_from_directory(limit, dud_urls=duds, log=log)
        existing_urls = {p.base_url for p in self.providers}
        added_api = 0
        for a in api_found + dir_found:
            url = a["base_url"]
            if url and url not in existing_urls and url not in duds:
                self.providers.append(Provider(**{k: v for k, v in a.items()
                                                  if k in PROVIDER_FIELDS}))
                existing_urls.add(url)
                added_api += 1
        save_providers(self.providers)
        log(f"Fetch done: +{added_rpc} RPC endpoints collected (total {len(self.rpc_rows)}, "
            f"in rpc_providers.json, not searched). "
            f"+{added_api} search APIs added (now {len(self.providers)} search providers in use).")
        self.after(0, self.refresh_rpc_table)
        self.after(0, self.refresh_provider_table)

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

    def _extract_fetch_triggers(self, queries):
        """Return (real_queries, fetch_limit_or_None). A line like 'Fetch' or
        'Fetch 500' is treated as a discovery command, not a search query."""
        real, fetch_limit = [], None
        for q in queries:
            parts = q.strip().split()
            if parts and parts[0].lower() == "fetch":
                n = None
                if len(parts) > 1 and parts[1].isdigit():
                    n = int(parts[1])
                fetch_limit = n or int(self.maxfetch_var.get() or DEFAULT_MAX_FETCH)
            else:
                real.append(q)
        return real, fetch_limit

    def run_cycle(self):
        self.save()
        queries = self.cfg.get("queries", [])
        # "Fetch" typed in the query box triggers endpoint discovery first.
        queries, fetch_limit = self._extract_fetch_triggers(queries)
        if fetch_limit is not None:
            selected = [k for k, v in self.enc_vars.items() if v.get()]
            threading.Thread(target=self._fetch_worker, args=(selected, fetch_limit), daemon=True).start()
            if not queries:
                return  # only a Fetch command was queued; nothing else to search
        enabled = [p for p in self.providers if p.enabled]
        # Rotate ALL search providers through the pool 20-at-a-time simultaneously.
        batch = max(1, int(self.cfg.get("concurrent_providers", 20) or 20))
        self.queue.put(f"Querying {len(enabled)} search providers x {len(queries)} queries, "
                       f"{batch} at a time...")
        all_rows = []
        done = 0
        duds_found = {}
        with ThreadPoolExecutor(max_workers=batch) as ex:
            for query in queries:
                # Submit in waves of `batch` so exactly `batch` run simultaneously
                # and every provider gets rotated in.
                for start in range(0, len(enabled), batch):
                    wave = enabled[start:start + batch]
                    futs = {ex.submit(query_provider, p, query): p for p in wave}
                    for fut in as_completed(futs):
                        p = futs[fut]
                        done += 1
                        try:
                            all_rows.extend(fut.result())
                        except Exception as e:
                            self.queue.put(f"{p.name} error: {str(e)[:70]}")
                            # Dead/unusable -> banish to duds.json, never queried again.
                            if _is_hard_dud(e):
                                duds_found[p.base_url] = {
                                    "name": p.name, "reason": str(e)[:140], "ts": time.time(),
                                }
                    self.queue.put(f"...{done} provider-queries done, {len(all_rows)} rows so far")
        # Prune duds: remove from the live providers and remember them forever.
        if duds_found:
            self.providers = [p for p in self.providers if p.base_url not in duds_found]
            d = load_duds(); d.update(duds_found); save_duds(d)
            save_providers(self.providers)
            self.queue.put(f"Banished {len(duds_found)} dead providers to duds.json "
                           f"(now {len(self.providers)} live; duds never return).")
            self.after(0, self.refresh_provider_table)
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

