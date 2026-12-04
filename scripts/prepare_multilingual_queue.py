"""
Prepare and dry-run the EN/DE draft queue of TSYC's Fahasa pre-order VI drafts
(src/domain/multilingual_queue.py, docs/MULTILINGUAL_DRAFT_QUEUE.md).

Supabase SELECT only. Writes local files only, under the gitignored
data/output/multilingual_queue/. Never writes Supabase, WooCommerce, WordPress
or Polylang, and sends no bridge request: the bridge writer refuses the
production host, and this script never constructs one against it except to
prove that refusal.

  build    exact allowlist -> queue_manifest.json, one package per book,
           report.md. Requires --product-code (repeatable) or --allowlist,
           and --max-books.
  verify   dry run of a built manifest: re-reads the records, rebuilds every
           package and reports drift, the checkpoint state, the writer lock
           and the refusal of production writes. With --remote, also a
           read-only GET recheck of each VI draft and its SKU (only once the
           website is reachable).

Exit codes: 0 consistent, 1 drift or a remote finding, 2 a read failed
(never a clean result), 3 bad arguments.

Usage:
  .venv/Scripts/python.exe scripts/prepare_multilingual_queue.py build \
      --allowlist data/output/multilingual_queue/allowlist_19.txt --max-books 19 \
      --pilot TSYC-FAHASA-2026-006-CAN-0001
  .venv/Scripts/python.exe scripts/prepare_multilingual_queue.py verify \
      --manifest data/output/multilingual_queue/<run>/queue_manifest.json [--remote]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

from src.cli_bootstrap import configure_utf8_console  # noqa: E402
from src.domain import language_product_mapping as lpm  # noqa: E402
from src.domain import multilingual_queue as mq  # noqa: E402
from src.domain import translation_book_input as tbi  # noqa: E402
from src.domain import translation_create_state as tcs  # noqa: E402
from src.domain import woo_translation_group as wtg  # noqa: E402

SCRIPT_NAME = "prepare_multilingual_queue"
OUTPUT_ROOT = PROJECT_ROOT / "data" / "output" / "multilingual_queue"
# Where the runner's per-language checkpoint lives for this queue. Read here,
# written only by an authorized run.
DEFAULT_CHECKPOINT = PROJECT_ROOT / "data" / "processed" / "multilingual_queue" / "translation_checkpoint.json"
PRODUCTION_URL = "https://tiemsachyeucon.com"
REMOTE_FIELDS = ("id,status,sku,regular_price,sale_price,price,manage_stock,stock_quantity,backorders,"
                 "date_modified_gmt,meta_data")
HARD_MAX_BOOKS = 25


def utc_stamp() -> str:
    return f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"


def load_allowlist(args: argparse.Namespace) -> list[str]:
    codes = list(args.product_code or [])
    if args.allowlist:
        codes += [line.strip() for line in args.allowlist.read_text(encoding="utf-8").splitlines()
                  if line.strip() and not line.startswith("#")]
    unique = sorted(set(codes))
    if len(unique) != len(codes):
        raise ValueError("The allowlist repeats a product code.")
    return unique


# ---------------------------------------------------------------- reads


def _rows(query: Any) -> list[dict[str, Any]]:
    return query.execute().data or []


def read_records(repository: Any, codes: Sequence[str], store: tcs.CheckpointStore) -> tuple[list[mq.BookRecords], list[str]]:
    """Exact codes only. A code that does not resolve is reported, never skipped silently."""
    client = repository.client
    products = {p["product_code"]: p for p in _rows(client.table("internal_products").select("*").in_("product_code", list(codes)))}
    missing = [code for code in codes if code not in products]
    ids = [p["internal_product_id"] for p in products.values()]
    candidate_ids = [p["candidate_id"] for p in products.values()]
    candidates = {c["candidate_id"]: c for c in _rows(client.table("product_candidates").select("*").in_("candidate_id", candidate_ids))}
    syncs: dict[str, list[dict[str, Any]]] = {}
    for sync in _rows(client.table("woocommerce_product_syncs").select("*").in_("internal_product_id", ids)):
        syncs.setdefault(str(sync["internal_product_id"]), []).append(sync)
    contents: dict[str, list[dict[str, Any]]] = {}
    for row in _rows(client.table("product_contents").select(", ".join(tbi.CONTENT_COLUMNS)).in_("internal_product_id", ids)):
        contents.setdefault(str(row["internal_product_id"]), []).append(row)
    images: dict[str, list[dict[str, Any]]] = {}
    for row in _rows(client.table("product_images").select("*").in_("candidate_id", candidate_ids)):
        images.setdefault(str(row["candidate_id"]), []).append(row)
    mappings: dict[str, list[lpm.LanguageProduct]] = {}
    for row in _rows(client.table(lpm.TABLE).select("*").in_("internal_product_id", ids)):
        code = next(c for c, p in products.items() if str(p["internal_product_id"]) == str(row["internal_product_id"]))
        mappings.setdefault(str(row["internal_product_id"]), []).append(lpm.LanguageProduct.from_row(row, code))

    records = []
    for code in codes:
        product = products.get(code)
        if product is None:
            continue
        ipid = str(product["internal_product_id"])
        book_syncs = syncs.get(ipid, [])
        if len(book_syncs) > 1:
            missing.append(f"{code}: {len(book_syncs)} sync rows")
            continue
        records.append(mq.BookRecords(
            product_code=code, internal_product=product, candidate=candidates.get(product["candidate_id"]) or {},
            sync=book_syncs[0] if book_syncs else None, contents=contents.get(ipid, []),
            images=images.get(str(product["candidate_id"]), []), stored_mappings=mappings.get(ipid, []),
            operations={lang: op for lang in wtg.TRANSLATION_LANGUAGES if (op := store.get(ipid, lang)) is not None}))
    return records, missing


def evaluate(repository: Any, codes: Sequence[str], checkpoint: Path, pilot: str | None) -> tuple[list[mq.BookEntry], list[str]]:
    import create_woocommerce_draft as cwd  # renderer only: the VI create path's own

    store = tcs.CheckpointStore(checkpoint)  # CheckpointError (unreadable) propagates: never "nothing done"
    records, missing = read_records(repository, codes, store)
    entries = [mq.evaluate_book(record, cwd.render_content) for record in records]
    mq.assign_batches(entries, pilot=pilot)
    return entries, missing


# ---------------------------------------------------------------- outputs


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def render_report(manifest: Mapping[str, Any]) -> str:
    s = manifest["summary"]
    lines = [
        f"# Multilingual draft queue {manifest['run_id']}",
        "",
        f"Built {manifest['built_at']} by {manifest['builder']}. Local only: nothing was sent to WooCommerce, "
        "WordPress, Polylang or Supabase. Live state was NOT read; every book still needs the remote recheck.",
        "",
        f"- Books inspected: {s['books_inspected']}",
        f"- EN/DE packages ready (pending remote recheck): {s['packages_ready']}",
        f"- Classification: {', '.join(f'{k} {v}' for k, v in s['by_classification'].items() if v)}",
        f"- Production writes queued (bridge creates, gated): {s['production_writes_queued']}",
        f"- Pre-write items: {s['pre_write_items']}",
        f"- Mapping conflicts: {s['mapping_conflicts'] or 'none'}",
        f"- Needing remote reconciliation: {s['remote_reconciliation'] or 'none'}",
        "",
        "| Batch | Product code | VI Woo ID | Class | EN | DE | Gates | Holds / warnings |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for e in manifest["books"]:
        langs = e.get("languages") or {}
        gates = "/".join(str(e["checks"].get(k, "-")) for k in ("translation_gate_en", "translation_gate_de",
                                                                 "cross_language_consistency"))
        notes = "; ".join(e["reasons"] + e["warnings"]) or "-"
        lines.append(f"| {e['batch']} | {e['product_code']} | #{e['vi_woo_id']} | {e['classification']} | "
                     f"{(langs.get('en') or {}).get('state', '-')} | {(langs.get('de') or {}).get('state', '-')} | "
                     f"{gates} | {notes} |")
    lines += ["", "## Pending operations (same for every queued book)", ""]
    first = next((e for e in manifest["books"] if e["operations"]), None)
    for op in (first or {}).get("operations", []):
        lines.append(f"1. `{op['step']}` ({op['kind']}): {op['detail']}"
                     + (f" Gates: {', '.join(op['gates'])}." if op.get("gates") else ""))
    lines += ["", "Exact request IDs per book and language are in `packages/<product_code>.json`.", ""]
    return "\n".join(lines)


def cmd_build(args: argparse.Namespace, repository: Any) -> int:
    codes = load_allowlist(args)
    if not codes:
        print("An explicit allowlist is required (--product-code or --allowlist).", file=sys.stderr)
        return 3
    if args.max_books is None or len(codes) > args.max_books or args.max_books > HARD_MAX_BOOKS:
        print(f"{len(codes)} codes; --max-books must be given, >= the allowlist and <= {HARD_MAX_BOOKS}.", file=sys.stderr)
        return 3
    entries, missing = evaluate(repository, codes, args.checkpoint, args.pilot)
    run_id = utc_stamp()
    run_dir = (args.out_dir or OUTPUT_ROOT) / run_id
    manifest = {
        "queue_version": mq.QUEUE_VERSION, "run_id": run_id, "built_at": datetime.now(timezone.utc).isoformat(),
        "builder": f"{SCRIPT_NAME}/{mq.QUEUE_VERSION}", "allowlist": codes, "unresolved": missing,
        "pilot": args.pilot, "checkpoint": str(args.checkpoint), "remote_state_read": False,
        "summary": mq.summarize(entries), "books": [],
    }
    for entry in entries:
        book = entry.as_dict()
        write_json(run_dir / "packages" / f"{entry.product_code}.json", book)
        # The manifest keeps fingerprints, not bodies: the bodies are in the packages.
        book = {**book, "languages": {lang: {k: v for k, v in info.items() if k != "request_body"}
                                      for lang, info in book["languages"].items()}}
        manifest["books"].append(book)
    write_json(run_dir / "queue_manifest.json", manifest)
    (run_dir / "report.md").write_text(render_report(manifest), encoding="utf-8")
    print(json.dumps({k: manifest["summary"][k] for k in ("books_inspected", "by_classification", "packages_ready",
                                                          "pre_write_items", "production_writes_queued", "batches")},
                     ensure_ascii=False, indent=1))
    if missing:
        print(f"Unresolved codes: {missing}")
    print(f"Manifest: {run_dir / 'queue_manifest.json'}")
    print("Nothing was sent or written outside the output folder.")
    return 1 if missing else 0


# ---------------------------------------------------------------- dry run


def production_write_refused() -> str:
    """Construct the bridge writer against production the way a run would,
    and require the refusal. Sends nothing in either case."""
    from src.services import polylang_bridge_writer as pbw
    from src.services import polylang_link_reader as plr

    try:
        pbw.BridgeDraftWriter(store_url=PRODUCTION_URL, production_url=PRODUCTION_URL, auth=None, write_token="x" * 40)
    except plr.StagingTargetError as error:
        return f"REFUSED ({error})"
    return "NOT_REFUSED"


def writer_lock_state() -> str:
    from src.services import writer_lock

    try:
        state = writer_lock.inspect_lock()
    except Exception as error:  # noqa: BLE001 - report, never assume free
        return f"UNKNOWN ({type(error).__name__})"
    return state.state


def remote_recheck(entries: Sequence[mq.BookEntry]) -> dict[str, list[str]]:
    """Read-only GETs. Any failure raises: an unread product is never 'fine'."""
    import audit_woo_remote_status as wrs_cli

    reader = wrs_cli.build_reader(os.environ)
    ids = sorted(int(e.vi_woo_id) for e in entries if e.vi_woo_id)
    products, _ = reader.list_page({"include": ",".join(map(str, ids)), "status": "any", "per_page": 100,
                                    "context": "edit", "_fields": REMOTE_FIELDS})
    by_id = {int(p["id"]): p for p in products}
    findings: dict[str, list[str]] = {}
    for entry in entries:
        matches: list[dict[str, Any]] = []
        for status in ("any", "trash"):
            page, _ = reader.list_page({"sku": entry.product_code, "status": status, "per_page": 100, "_fields": "id,sku,status"})
            matches += page
        problems = mq.remote_vi_findings(entry, by_id.get(int(entry.vi_woo_id or 0)), matches)
        if problems:
            findings[entry.product_code] = problems
    return findings


def cmd_verify(args: argparse.Namespace, repository: Any) -> int:
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    codes = manifest["allowlist"]
    entries, missing = evaluate(repository, codes, Path(manifest["checkpoint"]), manifest.get("pilot"))
    stored = {b["product_code"]: b for b in manifest["books"]}
    drift = {e.product_code: d for e in entries if (d := mq.compare_entries(stored.get(e.product_code, {}), e))}
    batch_moves = {e.product_code: f"{stored.get(e.product_code, {}).get('batch')} -> {e.batch}"
                   for e in entries if stored.get(e.product_code, {}).get("batch") != e.batch}
    result: dict[str, Any] = {
        "verified_at": datetime.now(timezone.utc).isoformat(), "manifest": str(args.manifest),
        "mode": "DRY_RUN", "books": len(entries), "unresolved": missing,
        "drift": drift, "batch_moves": batch_moves,
        "checkpoint_operations": tcs.CheckpointStore(Path(manifest["checkpoint"])).summary(),
        "production_write_route": production_write_refused(),
        "writer_lock": writer_lock_state(),
        "deployment_plan": {
            name: [{"product_code": e.product_code, "vi_woo_id": e.vi_woo_id,
                    "writes": [{"step": op["step"], "request_id": op.get("request_id")}
                               for op in e.operations if op["kind"] == "PRODUCTION_WRITE"]}
                   for e in entries if e.batch == name]
            for name in [b for b, _ in mq.BATCH_SIZES] + [mq.BATCH_REST]},
        "held": {e.product_code: e.reasons for e in entries if not e.queued},
        "remote": "NOT_READ",
    }
    if args.remote:
        try:
            result["remote"] = remote_recheck([e for e in entries if e.queued]) or "ALL_MATCH_BASELINE"
        except Exception as error:  # noqa: BLE001 - an unread site is a failed check, never a pass
            result["remote"] = f"READ_FAILED: {type(error).__name__}: {error}"
    out = args.manifest.parent / f"dry_run_{utc_stamp()}.json"
    write_json(out, result)
    print(json.dumps({k: result[k] for k in ("mode", "books", "unresolved", "drift", "batch_moves",
                                              "checkpoint_operations", "production_write_route", "writer_lock",
                                              "remote")}, ensure_ascii=False, indent=1, default=str))
    for name, books in result["deployment_plan"].items():
        print(f"{name}: " + ", ".join(f"{b['product_code']} #{b['vi_woo_id']} ({len(b['writes'])} writes)" for b in books))
    print(f"Dry-run report: {out}")
    print("Nothing was sent. No request left this machine except Supabase SELECTs"
          + (" and WooCommerce GETs." if args.remote else "."))
    if str(result["remote"]).startswith("READ_FAILED"):
        return 2
    refused = str(result["production_write_route"]).startswith("REFUSED")
    if missing or drift or not refused or isinstance(result["remote"], dict):
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    configure_utf8_console()
    parser = argparse.ArgumentParser(description="Prepare and dry-run the EN/DE draft queue (local only).")
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build")
    build.add_argument("--product-code", action="append")
    build.add_argument("--allowlist", type=Path)
    build.add_argument("--max-books", type=int)
    build.add_argument("--pilot", help="Product code placed first, alone, in the pilot batch.")
    build.add_argument("--checkpoint", type=Path, default=DEFAULT_CHECKPOINT)
    build.add_argument("--out-dir", type=Path)
    verify = sub.add_parser("verify")
    verify.add_argument("--manifest", type=Path, required=True)
    verify.add_argument("--remote", action="store_true", help="Also GET each VI draft and SKU (read-only).")
    args = parser.parse_args(argv)

    load_dotenv(PROJECT_ROOT / ".env")
    from src.repositories.supabase_repository import SupabaseRepository

    try:
        repository = SupabaseRepository()
        return cmd_build(args, repository) if args.command == "build" else cmd_verify(args, repository)
    except tcs.CheckpointError as error:
        print(f"Checkpoint unreadable, stopping: {error}", file=sys.stderr)
        return 2
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 3
    except Exception as error:  # noqa: BLE001 - a failed read is never a clean result
        print(f"Read failed: {type(error).__name__}: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
