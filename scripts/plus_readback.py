"""
READ-ONLY snapshot and read-back tool for EN/DE drafts made with the native
wp-admin Polylang "+" editor (docs/WP_ADMIN_PLUS_WORKFLOW.md).

Version-controlled successor of the session helpers plus_tool.py / step.py
that verified batches 008 and 009. The checks themselves live in
src/domain/wp_admin_plus_rules.py (evaluate_readback, concurrent_activity,
evaluate_book_group); this script only reads WooCommerce and writes local
files (snapshots and checkpoint lines in a gitignored batch folder).

It sends only HTTP GET. It never writes to WooCommerce, WordPress or Supabase
and never changes a price, stock or status. Credentials come from .env and are
never printed.

Commands:
  snapshot OUT                        whole catalog (status any + trash) -> OUT
  product ID [ID ...]                 context=edit read of products (summary)
  search TERM                         products whose name contains TERM (any + trash)
  diff BEFORE AFTER                   changed / new / gone products between snapshots
  readback --batch-dir D --product-code C --lang en|de --new-id N --group VI[,EN]
           --package-dir P [--save-gmt T] [--take-after] [--next-snapshot NAME]
                                      evaluate one "+" save; appends the result line
                                      to D/checkpoints.jsonl
  book-pass --batch-dir D --product-code C --vi-id N --links-json FILE_OR_JSON
           --package-dir P            complete-group check from the wp-admin language
                                      columns + a REST read; appends BOOK_PASS /
                                      BOOK_PARTIAL / BOOK_FAIL to D/checkpoints.jsonl

Snapshots in a readback are D/snap_<suffix>_<lang>_before.json / _after.json,
where <suffix> is the product code without its "TSYC-FAHASA-<year>-" prefix
(e.g. 009-CAN-0004), as in the batch 009 folder.

Exit codes: 0 PASS, 1 findings, 2 remote read failed (state unknown: reconcile,
never retry a save on it).

Usage:
  .venv/Scripts/python.exe scripts/plus_readback.py snapshot <batch>/snap_00_start.json
  .venv/Scripts/python.exe scripts/plus_readback.py readback --batch-dir <batch> \
      --product-code <PRODUCT_CODE> --lang en --new-id <EN_ID> --group <VI_ID> \
      --package-dir <batch>/queue_0005/<stamp>/packages --take-after \
      --next-snapshot snap_<suffix>_de_before.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

import requests
from dotenv import load_dotenv
from requests.auth import HTTPBasicAuth

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from src.cli_bootstrap import configure_utf8_console  # noqa: E402
from src.domain import wp_admin_plus_rules as rules  # noqa: E402

TOOL_NAME = "plus_readback"
TOOL_VERSION = "1.1.0"
USER_AGENT = f"tsyc-{TOOL_NAME}/{TOOL_VERSION}"
PAGE_SIZE = 100
MAX_PAGES = 200
SNAPSHOT_FIELDS = ("id,sku,status,type,date_modified_gmt,regular_price,sale_price,price,"
                   "manage_stock,stock_quantity,backorders,parent_id,stock_status")
LINKS_NOTE = "verified from all 3 members in wp-admin list"
EXIT_PASS, EXIT_FINDINGS, EXIT_READ_FAILED = 0, 1, 2


class RemoteReadError(RuntimeError):
    """A GET failed or returned something unreadable: the remote state is unknown."""


class PlusReader:
    """GET-only WooCommerce REST reader. It has no method that can send anything else."""

    def __init__(self, base_url: str, auth: Any, *, timeout: int = 60,
                 http_get: Callable[..., Any] = requests.get) -> None:
        self._base = base_url.rstrip("/")
        self._auth = auth
        self._timeout = timeout
        self._http_get = http_get

    def get(self, path: str, params: Mapping[str, Any]) -> Any:
        try:
            response = self._http_get(f"{self._base}/{path}", auth=self._auth, params=dict(params),
                                      headers={"Accept": "application/json", "User-Agent": USER_AGENT},
                                      timeout=self._timeout)
        except Exception as error:  # noqa: BLE001 - any transport failure means unknown state
            raise RemoteReadError(f"GET {path} failed: {type(error).__name__}") from error
        return response

    def get_json(self, path: str, params: Mapping[str, Any]) -> tuple[Any, Any]:
        response = self.get(path, params)
        if getattr(response, "status_code", None) != 200:
            raise RemoteReadError(f"GET {path}: HTTP {getattr(response, 'status_code', None)}")
        try:
            return response.json(), response
        except Exception as error:  # noqa: BLE001
            raise RemoteReadError(f"GET {path}: unreadable body") from error

    def product_edit(self, product_id: int) -> dict[str, Any] | None:
        """context=edit read of one product; None only on a definite 404."""
        response = self.get(f"products/{int(product_id)}", {"context": "edit"})
        status = getattr(response, "status_code", None)
        if status == 404:
            return None
        if status != 200:
            raise RemoteReadError(f"GET products/{product_id}: HTTP {status}")
        body = response.json()
        if not isinstance(body, dict):
            raise RemoteReadError(f"GET products/{product_id}: unexpected body")
        return body


def build_reader(env: Mapping[str, str], http_get: Callable[..., Any] = requests.get) -> PlusReader:
    url = (env.get("WOOCOMMERCE_URL") or "").strip()
    key = (env.get("WOOCOMMERCE_CONSUMER_KEY") or "").strip()
    secret = (env.get("WOOCOMMERCE_CONSUMER_SECRET") or "").strip()
    if not (url and key and secret):
        raise SystemExit("WooCommerce configuration is missing (WOOCOMMERCE_URL / consumer key / secret).")
    version = (env.get("WOOCOMMERCE_API_VERSION") or "wc/v3").strip()
    return PlusReader(f"{url.rstrip('/')}/wp-json/{version}", HTTPBasicAuth(key, secret),
                      timeout=int((env.get("WOOCOMMERCE_TIMEOUT_SECONDS") or "60").strip()), http_get=http_get)


# --------------------------------------------------------------------------- snapshots

def take_snapshot(reader: PlusReader, *, now: Callable[[], datetime] | None = None) -> dict[str, Any]:
    """Every product (status any, then trash), keyed by id, with the catalog fields."""
    by_id: dict[int, dict[str, Any]] = {}
    for status in ("any", "trash"):
        for page in range(1, MAX_PAGES + 1):
            body, response = reader.get_json("products", {
                "status": status, "per_page": PAGE_SIZE, "page": page, "_fields": SNAPSHOT_FIELDS,
                "orderby": "id", "order": "asc"})
            if not isinstance(body, list):
                raise RemoteReadError(f"products page {page} ({status}): unexpected body")
            for row in body:
                by_id[int(row["id"])] = row
            if page >= int(response.headers.get("X-WP-TotalPages") or 0):
                break
        else:
            raise RemoteReadError(f"catalog ({status}) exceeds {MAX_PAGES} pages")
    taken = (now or (lambda: datetime.now(timezone.utc)))().isoformat()
    return {"taken_at_gmt": taken, "products": list(by_id.values())}


def write_snapshot(path: Path, snapshot: Mapping[str, Any]) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    ids = [int(p["id"]) for p in snapshot["products"]]
    return {"taken_at_gmt": snapshot["taken_at_gmt"], "count": len(ids), "max_id": max(ids) if ids else None}


def load_snapshot(path: Path) -> dict[int, dict[str, Any]]:
    return {int(p["id"]): p for p in json.loads(Path(path).read_text(encoding="utf-8"))["products"]}


def diff_snapshots(before: Mapping[int, Mapping[str, Any]], after: Mapping[int, Mapping[str, Any]]) -> list[dict[str, Any]]:
    changes = []
    for pid in sorted(set(before) | set(after)):
        old, new = before.get(pid), after.get(pid)
        if old == new:
            continue
        if old is None:
            kind: Any = "NEW"
        elif new is None:
            kind = "GONE"
        else:
            kind = sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k))
        row = new or old or {}
        changes.append({"id": pid, "change": kind, "status": row.get("status"),
                        "date_modified_gmt": row.get("date_modified_gmt")})
    return changes


# --------------------------------------------------------------------------- packages

def load_package(package_dir: Path, product_code: str) -> dict[str, Any]:
    """The prepare_multilingual_queue package of one book."""
    path = Path(package_dir) / f"{product_code}.json"
    if not path.is_file():
        raise SystemExit(f"Package not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def package_sku(package: Mapping[str, Any]) -> str:
    sku = ((package.get("evidence") or {}).get("vi_create_snapshot") or {}).get("sku")
    if not sku:
        raise SystemExit("Package has no canonical VI SKU (evidence.vi_create_snapshot.sku).")
    return str(sku)


def package_content(package: Mapping[str, Any], lang: str) -> dict[str, str]:
    try:
        return dict(package["languages"][lang]["request_body"]["content"])
    except (KeyError, TypeError):
        raise SystemExit(f"Package has no approved {lang} content.") from None


def code_suffix(product_code: str) -> str:
    """TSYC-FAHASA-2026-009-CAN-0004 -> 009-CAN-0004 (the batch folder's snapshot naming)."""
    match = re.match(r"^TSYC-[A-Z]+(?:-[A-Z]+)*-\d{4}-(.+)$", product_code)
    return match.group(1) if match else product_code


def snapshot_paths(batch_dir: Path, product_code: str, lang: str) -> tuple[Path, Path]:
    suffix = code_suffix(product_code)
    return (Path(batch_dir) / f"snap_{suffix}_{lang}_before.json",
            Path(batch_dir) / f"snap_{suffix}_{lang}_after.json")


# --------------------------------------------------------------------------- read-back

def parse_group(text: str) -> list[int]:
    return [int(part) for part in str(text).split(",") if part.strip()]


def readback_line(
    reader: PlusReader,
    *,
    before: Mapping[int, Mapping[str, Any]],
    after: Mapping[int, Mapping[str, Any]],
    product_code: str,
    lang: str,
    new_id: int | None,
    group_ids: list[int],
    package: Mapping[str, Any],
    save_time_gmt: str | None = None,
    now: Callable[[], datetime] | None = None,
) -> dict[str, Any]:
    """The checkpoint line for one "+" save (same keys as the batch 008/009 lines)."""
    if lang not in rules.TRANSLATION_LANGUAGES:
        raise SystemExit(f"--lang must be one of {rules.TRANSLATION_LANGUAGES}")
    new_product = reader.product_edit(new_id) if new_id is not None else None
    if save_time_gmt is None:
        save_time_gmt = str((new_product or {}).get("date_modified_gmt") or "")
    excused = rules.concurrent_activity(before, after, group_ids=group_ids,
                                        new_id=new_id if new_product else None, save_time_gmt=save_time_gmt)
    result = rules.evaluate_readback(before, after, group_ids=group_ids, canonical_sku=package_sku(package),
                                     new_product=new_product, expected_content=package_content(package, lang),
                                     concurrent_ids=excused)
    return {
        "at_gmt": (now or (lambda: datetime.now(timezone.utc)))().isoformat(),
        "product_code": product_code, "lang": lang, "group_before": group_ids, "new_id": result.new_id,
        "save_time_gmt": save_time_gmt, "concurrent_excused": excused, "catalog_count": len(after),
        "findings": result.findings, "result": "PASS" if result.passed else "FAIL",
    }


def parse_links(value: str) -> dict[int, dict[str, Any]]:
    """--links-json: a file path or inline JSON {member_id: {vi|en|de: id|"SELF"|"ADD"}}."""
    path = Path(value)
    text = path.read_text(encoding="utf-8") if path.is_file() else value
    raw = json.loads(text)
    return {int(pid): dict(row) for pid, row in raw.items()}


def book_line(
    reader: PlusReader,
    *,
    product_code: str,
    vi_id: int,
    member_links: Mapping[int, Mapping[str, Any]],
    package: Mapping[str, Any],
    now: Callable[[], datetime] | None = None,
) -> dict[str, Any]:
    """The BOOK_* checkpoint line for one book (same keys as the batch 009 BOOK_PASS lines)."""
    ids = {int(vi_id)}
    for pid, row in member_links.items():
        ids.add(int(pid))
        ids.update(v for v in rules.resolve_links(int(pid), row).values() if v)
    catalog = {}
    for pid in sorted(ids):
        product = reader.product_edit(pid)
        if product is not None:
            catalog[pid] = product
    expected = {lang: package_content(package, lang) for lang in rules.TRANSLATION_LANGUAGES
                if lang in (package.get("languages") or {})}
    group, findings = rules.evaluate_book_group(member_links, catalog, vi_id=int(vi_id),
                                                canonical_sku=package_sku(package), expected_content=expected)
    result = rules.book_result(findings)
    return {
        "book": product_code, "group": group,
        "links": LINKS_NOTE if result == rules.BOOK_PASS else "see findings",
        "result": result, "findings": findings,
        "at": (now or (lambda: datetime.now(timezone.utc)))().strftime("%Y-%m-%dT%H:%MZ"),
    }


def append_checkpoint(batch_dir: Path, line: Mapping[str, Any]) -> Path:
    path = Path(batch_dir) / "checkpoints.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line, ensure_ascii=False) + "\n")
    return path


# --------------------------------------------------------------------------- CLI

def product_summary(product: Mapping[str, Any]) -> dict[str, Any]:
    keep = {k: product.get(k) for k in ("id", "name", "status", "sku", "regular_price", "sale_price", "price",
                                         "manage_stock", "stock_quantity", "backorders", "date_created_gmt",
                                         "date_modified_gmt", "short_description")}
    keep["description_len"] = len(product.get("description") or "")
    keep["description_head"] = (product.get("description") or "")[:160]
    keep["images"] = [image.get("id") for image in product.get("images") or []]
    keep["attributes"] = len(product.get("attributes") or [])
    keep["lang_meta"] = [m for m in product.get("meta_data") or [] if "lang" in str(m.get("key", "")).lower()]
    return keep


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Read-only snapshot / read-back for wp-admin '+' EN/DE drafts.")
    sub = parser.add_subparsers(dest="command", required=True)
    snap = sub.add_parser("snapshot")
    snap.add_argument("out", type=Path)
    prod = sub.add_parser("product")
    prod.add_argument("ids", type=int, nargs="+")
    search = sub.add_parser("search")
    search.add_argument("term", nargs="+")
    diff = sub.add_parser("diff")
    diff.add_argument("before", type=Path)
    diff.add_argument("after", type=Path)
    rb = sub.add_parser("readback")
    rb.add_argument("--batch-dir", type=Path, required=True)
    rb.add_argument("--product-code", required=True)
    rb.add_argument("--lang", required=True, choices=rules.TRANSLATION_LANGUAGES)
    rb.add_argument("--new-id", type=int, help="Woo ID of the new copy; omit if none was found.")
    rb.add_argument("--group", required=True, help="Group members before the save, comma separated (VI first).")
    rb.add_argument("--package-dir", type=Path, required=True)
    rb.add_argument("--save-gmt", help="Save time; default: the new product's date_modified_gmt.")
    rb.add_argument("--take-after", action="store_true", help="Take the after-snapshot first.")
    rb.add_argument("--next-snapshot", help="On PASS, take this before-snapshot (file name in the batch dir).")
    bp = sub.add_parser("book-pass")
    bp.add_argument("--batch-dir", type=Path, required=True)
    bp.add_argument("--product-code", required=True)
    bp.add_argument("--vi-id", type=int, required=True)
    bp.add_argument("--links-json", required=True)
    bp.add_argument("--package-dir", type=Path, required=True)
    return parser


def run(argv: list[str] | None = None, *, env: Mapping[str, str] | None = None,
        http_get: Callable[..., Any] = requests.get) -> int:
    args = build_parser().parse_args(argv)
    if env is None:
        load_dotenv(PROJECT_ROOT / ".env")
        env = os.environ
    try:
        if args.command == "diff":
            for change in diff_snapshots(load_snapshot(args.before), load_snapshot(args.after)):
                print(json.dumps(change, ensure_ascii=False))
            return EXIT_PASS
        reader = build_reader(env, http_get=http_get)
        if args.command == "snapshot":
            print(json.dumps(write_snapshot(args.out, take_snapshot(reader))))
            return EXIT_PASS
        if args.command == "product":
            for pid in args.ids:
                product = reader.product_edit(pid)
                print(json.dumps(product_summary(product) if product else {"id": pid, "status": "NOT_FOUND"},
                                 ensure_ascii=False))
            return EXIT_PASS
        if args.command == "search":
            term = " ".join(args.term)
            for status in ("any", "trash"):
                body, _ = reader.get_json("products", {
                    "search": term, "status": status, "per_page": 50,
                    "_fields": "id,name,status,sku,date_created_gmt,date_modified_gmt"})
                for row in body or []:
                    print(json.dumps(row, ensure_ascii=False))
            return EXIT_PASS
        package = load_package(args.package_dir, args.product_code)
        if args.command == "readback":
            before_path, after_path = snapshot_paths(args.batch_dir, args.product_code, args.lang)
            if args.take_after:
                write_snapshot(after_path, take_snapshot(reader))
            line = readback_line(reader, before=load_snapshot(before_path), after=load_snapshot(after_path),
                                 product_code=args.product_code, lang=args.lang, new_id=args.new_id,
                                 group_ids=parse_group(args.group), package=package, save_time_gmt=args.save_gmt)
            append_checkpoint(args.batch_dir, line)
            print(json.dumps(line, ensure_ascii=False))
            if line["result"] == "PASS" and args.next_snapshot:
                print(json.dumps(write_snapshot(Path(args.batch_dir) / args.next_snapshot, take_snapshot(reader))))
            return EXIT_PASS if line["result"] == "PASS" else EXIT_FINDINGS
        line = book_line(reader, product_code=args.product_code, vi_id=args.vi_id,
                         member_links=parse_links(args.links_json), package=package)
        append_checkpoint(args.batch_dir, line)
        print(json.dumps(line, ensure_ascii=False))
        return EXIT_PASS if line["result"] == rules.BOOK_PASS else EXIT_FINDINGS
    except RemoteReadError as error:
        print(json.dumps({"result": "READ_FAILED", "error": str(error),
                          "action": "remote state unknown: reconcile before any save"}))
        return EXIT_READ_FAILED


def main() -> int:
    configure_utf8_console()
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
