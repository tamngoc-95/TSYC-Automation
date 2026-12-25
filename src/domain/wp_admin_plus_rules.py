"""Rules for creating EN/DE drafts through the native wp-admin Polylang "+" editor.

Pure functions, no network. They encode what the 2026-12-05 #5416 pilot proved on
the live store (docs/WP_ADMIN_PLUS_WORKFLOW.md):

* A Polylang language group shares one ``_sku``. A save of any member writes its
  SKU onto every sibling. Clearing the copied SKU in the "+" editor therefore
  wipes the canonical VI SKU (the #5416 incident). Keeping the pre-filled SKU
  makes the whole group carry the canonical SKU. WooCommerce shows "Invalid or
  duplicated SKU" on that save, but the stored result is the shared SKU, the same
  as the owner's own 2026-09 "+" trios.
* A "+" save bumps ``date_modified_gmt`` on every existing sibling. That is the
  only accepted change on a product that was not just created.

Fail closed: any unknown or unexpected state is a refusal, never a guess.
"""
from __future__ import annotations

import html
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from src.domain import woo_translation_group as wtg

SOURCE_LANGUAGE = wtg.SOURCE_LANGUAGE
TRANSLATION_LANGUAGES = wtg.TRANSLATION_LANGUAGES

SKU_RULE = "SHARED_GROUP_SKU"

# Fields the automation may set in a "+" editor. Anything else is left as copied.
EDITABLE_FIELDS = frozenset({"title", "content", "excerpt", "manage_stock", "stock", "backorders"})
# Never touched in the editor: the SKU is group-synchronised, prices and status are owner-only.
FORBIDDEN_FIELDS = frozenset({"sku", "regular_price", "sale_price", "status", "post_lang_choice", "post_tr_lang"})

# The only field a sibling may change when another member is saved.
SIBLING_BOOKKEEPING_FIELDS = frozenset({"date_modified_gmt"})

PREORDER_INVENTORY = {"manage_stock": True, "stock_quantity": 0, "backorders": "yes"}

# Editor refusals
LANG_MISMATCH = "LANG_MISMATCH"
SOURCE_MISMATCH = "SOURCE_MISMATCH"
GROUP_MISMATCH = "GROUP_MISMATCH"
SKU_PREFILL_NOT_CANONICAL = "SKU_PREFILL_NOT_CANONICAL"
PRICE_PRESENT = "PRICE_PRESENT"
FORBIDDEN_EDIT = "FORBIDDEN_EDIT"
LANGUAGE_ALREADY_LINKED = "LANGUAGE_ALREADY_LINKED"

# Read-back findings
SKU_LOST = "SKU_LOST"
SKU_NOT_SHARED = "SKU_NOT_SHARED"
UNEXPECTED_FIELD_CHANGE = "UNEXPECTED_FIELD_CHANGE"
OUTSIDE_PRODUCT_CHANGED = "OUTSIDE_PRODUCT_CHANGED"
PRODUCT_GONE = "PRODUCT_GONE"
UNEXPECTED_NEW_PRODUCT = "UNEXPECTED_NEW_PRODUCT"
NEW_PRODUCT_MISSING = "NEW_PRODUCT_MISSING"
NOT_DRAFT = "NOT_DRAFT"
PRICE_WRITTEN = "PRICE_WRITTEN"
INVENTORY_NOT_PREORDER = "INVENTORY_NOT_PREORDER"
CONTENT_MISMATCH = "CONTENT_MISMATCH"

# Book (complete-group) findings
GROUP_SOURCE_MISSING = "GROUP_SOURCE_MISSING"
GROUP_INCOMPLETE = "GROUP_INCOMPLETE"
GROUP_IDS_NOT_DISTINCT = "GROUP_IDS_NOT_DISTINCT"
LINK_NOT_READ = "LINK_NOT_READ"
LINK_MISMATCH = "LINK_MISMATCH"
BOOK_PASS = "BOOK_PASS"
BOOK_PARTIAL = "BOOK_PARTIAL"
BOOK_FAIL = "BOOK_FAIL"

# Resume plan
CREATE = "CREATE"
DONE = "DONE"
HOLD = "HOLD"


def check_editor_prefill(
    editor: Mapping[str, Any],
    *,
    source_id: int,
    lang: str,
    canonical_sku: str,
    group: Mapping[str, int | None],
) -> list[str]:
    """Refusal codes for a freshly opened "+" editor; empty means safe to fill.

    ``editor`` holds what the page shows: new_lang, from_post, post_lang_choice,
    post_tr_lang ({lang: id or 0}), sku, regular_price, sale_price.
    ``group`` is the group read from wp-admin just before opening the editor.
    """
    refusals: list[str] = []
    if lang not in TRANSLATION_LANGUAGES or editor.get("new_lang") != lang or editor.get("post_lang_choice") != lang:
        refusals.append(LANG_MISMATCH)
    if str(editor.get("from_post")) != str(source_id) or group.get(SOURCE_LANGUAGE) != source_id:
        refusals.append(SOURCE_MISMATCH)
    if group.get(lang):
        refusals.append(LANGUAGE_ALREADY_LINKED)
    expected = {code: int(group.get(code) or 0) for code in wtg.SUPPORTED_LANGUAGES if code != lang}
    shown = {code: int(value or 0) for code, value in (editor.get("post_tr_lang") or {}).items()}
    if any(shown.get(code, 0) != member for code, member in expected.items()):
        refusals.append(GROUP_MISMATCH)
    if not canonical_sku or editor.get("sku") != canonical_sku:
        refusals.append(SKU_PREFILL_NOT_CANONICAL)
    if editor.get("regular_price") or editor.get("sale_price"):
        refusals.append(PRICE_PRESENT)
    return refusals


def check_planned_edits(fields: Iterable[str]) -> list[str]:
    """FORBIDDEN_EDIT for any planned editor field outside EDITABLE_FIELDS."""
    return [f"{FORBIDDEN_EDIT}:{name}" for name in sorted(set(fields)) if name not in EDITABLE_FIELDS]


@dataclass
class ReadbackResult:
    new_id: int | None
    findings: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.findings


def _text(value: Any) -> str:
    """Visible text only: the classic editor rewraps paragraphs on save."""
    stripped = re.sub(r"<[^>]+>", " ", html.unescape(str(value or ""))).replace("’", "'")
    return " ".join(stripped.split())


CONCURRENT_WINDOW_SECONDS = 5


def _seconds(stamp: Any) -> float | None:
    try:
        return datetime.fromisoformat(str(stamp)).timestamp()
    except ValueError:
        return None


def concurrent_activity(
    before: Mapping[int, Mapping[str, Any]],
    after: Mapping[int, Mapping[str, Any]],
    *,
    group_ids: Iterable[int],
    new_id: int | None,
    save_time_gmt: str,
    window_seconds: int = CONCURRENT_WINDOW_SECONDS,
) -> list[int]:
    """Products outside the group that changed or appeared, but whose
    ``date_modified_gmt`` is clearly away from the "+" save. The owner edits the
    shop while a batch runs (observed 2026-12-05), so such changes are someone
    else's work and are reported, not attributed to the save.

    A change at (or near) the save second, or without a readable timestamp, is
    never excused: a save's sibling writes carry the save second.
    """
    save = _seconds(save_time_gmt)
    group = set(group_ids) | ({new_id} if new_id is not None else set())
    if save is None:
        return []
    excused: list[int] = []
    for pid, now in after.items():
        if pid in group or before.get(pid) == now:
            continue
        stamp = _seconds(now.get("date_modified_gmt"))
        if stamp is not None and abs(stamp - save) > window_seconds:
            excused.append(pid)
    return sorted(excused)


def evaluate_readback(
    before: Mapping[int, Mapping[str, Any]],
    after: Mapping[int, Mapping[str, Any]],
    *,
    group_ids: Iterable[int],
    canonical_sku: str,
    new_product: Mapping[str, Any] | None,
    expected_content: Mapping[str, str] | None,
    concurrent_ids: Iterable[int] = (),
) -> ReadbackResult:
    """Classify one "+" save from whole-catalog snapshots taken right before and after it.

    ``before``/``after`` map product id to the catalog fields (id, sku, status,
    prices, stock, backorders, date_modified_gmt, ...). ``group_ids`` are the
    members that existed before the save. ``new_product`` is the context=edit read
    of the one product the save should have created (None if none was found).
    """
    group = set(group_ids)
    findings: list[str] = []
    excused = set(concurrent_ids) - group
    before = {pid: row for pid, row in before.items() if pid not in excused}
    after = {pid: row for pid, row in after.items() if pid not in excused}
    new_ids = sorted(set(after) - set(before))
    gone = sorted(set(before) - set(after))
    findings += [f"{PRODUCT_GONE}:{pid}" for pid in gone]

    new_id = int(new_product["id"]) if new_product else None
    if new_id is None:
        findings.append(NEW_PRODUCT_MISSING)
    findings += [f"{UNEXPECTED_NEW_PRODUCT}:{pid}" for pid in new_ids if pid != new_id]

    for pid, now in after.items():
        if pid not in before:
            continue
        changed = {key for key in set(now) | set(before[pid]) if now.get(key) != before[pid].get(key)}
        if not changed:
            continue
        if pid not in group:
            findings.append(f"{OUTSIDE_PRODUCT_CHANGED}:{pid}")
            continue
        if now.get("sku") != before[pid].get("sku") and not now.get("sku"):
            findings.append(f"{SKU_LOST}:{pid}")
        extra = changed - SIBLING_BOOKKEEPING_FIELDS
        if extra:
            findings.append(f"{UNEXPECTED_FIELD_CHANGE}:{pid}:{','.join(sorted(extra))}")

    members = [after[pid] for pid in group if pid in after]
    if new_product:
        members.append(new_product)
        if new_product.get("status") != "draft":
            findings.append(NOT_DRAFT)
        if any(new_product.get(key) for key in ("regular_price", "sale_price", "price")):
            findings.append(PRICE_WRITTEN)
        if any(new_product.get(key) != value for key, value in PREORDER_INVENTORY.items()):
            findings.append(INVENTORY_NOT_PREORDER)
        if expected_content is not None:
            for key, product_key in (("name", "name"), ("description", "description"),
                                     ("short_description", "short_description")):
                if _text(new_product.get(product_key)) != _text(expected_content.get(key)):
                    findings.append(f"{CONTENT_MISMATCH}:{key}")
    if any(member.get("sku") != canonical_sku for member in members):
        if not any(code.startswith(SKU_LOST) for code in findings):
            findings.append(SKU_NOT_SHARED)
    return ReadbackResult(new_id=new_id, findings=findings)


def resolve_links(member_id: int, row: Mapping[str, Any]) -> dict[str, int | None]:
    """One wp-admin list row's language columns as {lang: id}. ``SELF`` (the flag
    column of the row's own language) resolves to the row's id; ``ADD``/empty is None."""
    links: dict[str, int | None] = {}
    for lang in wtg.SUPPORTED_LANGUAGES:
        value = row.get(lang)
        if value == "SELF":
            links[lang] = member_id
        else:
            try:
                links[lang] = int(value) if value not in (None, "", "ADD", "-") else None
            except (TypeError, ValueError):
                links[lang] = None
    return links


def evaluate_book_group(
    member_links: Mapping[int, Mapping[str, Any]],
    catalog: Mapping[int, Mapping[str, Any]],
    *,
    vi_id: int,
    canonical_sku: str,
    expected_content: Mapping[str, Mapping[str, str]] | None = None,
) -> tuple[dict[str, int | None], list[str]]:
    """Complete-group verdict for one book after its "+" saves.

    ``expected_content`` maps a translation language to its APPROVED package content
    (name, description, short_description); a linked member whose visible text
    differs gets ``CONTENT_MISMATCH:<lang>:<field>``.

    ``member_links`` is the wp-admin product list read (the authoritative Polylang
    link; REST cannot show a draft's link): member id -> {lang: id | "SELF" | "ADD"}.
    ``catalog`` is a fresh REST read of the products (id -> fields).

    Returns the group read from the VI row and the findings. Only
    ``GROUP_INCOMPLETE`` findings mean a partial group (resume with the missing
    language); anything else is a failure to reconcile, never to recreate.
    """
    findings: list[str] = []
    if vi_id not in member_links:
        return {lang: None for lang in wtg.SUPPORTED_LANGUAGES}, [f"{GROUP_SOURCE_MISSING}:{vi_id}"]
    group = resolve_links(vi_id, member_links[vi_id])
    if group.get(SOURCE_LANGUAGE) != vi_id:
        findings.append(f"{GROUP_SOURCE_MISSING}:{vi_id}")
    findings += [f"{GROUP_INCOMPLETE}:{lang}" for lang in TRANSLATION_LANGUAGES if not group.get(lang)]
    ids = [pid for pid in group.values() if pid]
    if len(ids) != len(set(ids)):
        findings.append(GROUP_IDS_NOT_DISTINCT)
    for pid in sorted(set(ids)):
        if pid not in member_links:
            findings.append(f"{LINK_NOT_READ}:{pid}")
        elif resolve_links(pid, member_links[pid]) != group:
            findings.append(f"{LINK_MISMATCH}:{pid}")
        row = catalog.get(pid)
        if row is None:
            findings.append(f"{PRODUCT_GONE}:{pid}")
            continue
        if row.get("status") != "draft":
            findings.append(f"{NOT_DRAFT}:{pid}")
        if any(row.get(key) for key in ("regular_price", "sale_price", "price")):
            findings.append(f"{PRICE_WRITTEN}:{pid}")
        if not row.get("sku"):
            findings.append(f"{SKU_LOST}:{pid}")
        elif row.get("sku") != canonical_sku:
            findings.append(f"{SKU_NOT_SHARED}:{pid}")
    for lang, content in (expected_content or {}).items():
        row = catalog.get(group.get(lang) or -1)
        if row is None:
            continue  # missing member already reported (GROUP_INCOMPLETE / PRODUCT_GONE)
        for key in ("name", "description", "short_description"):
            if _text(row.get(key)) != _text(content.get(key)):
                findings.append(f"{CONTENT_MISMATCH}:{lang}:{key}")
    return group, findings


def book_result(findings: Iterable[str]) -> str:
    """BOOK_PASS without findings, BOOK_PARTIAL when only languages are missing, else BOOK_FAIL."""
    codes = list(findings)
    if not codes:
        return BOOK_PASS
    if all(code.startswith(f"{GROUP_INCOMPLETE}:") for code in codes):
        return BOOK_PARTIAL
    return BOOK_FAIL


def plan_book(
    group: Mapping[str, int | None],
    *,
    vi_id: int,
    unlinked_candidates: Mapping[str, Iterable[int]] | None = None,
) -> dict[str, str]:
    """Per-language plan for one book, safe after an interrupted run.

    ``group`` is the authoritative wp-admin Polylang group of the VI draft.
    ``unlinked_candidates`` lists products that look like a translation of this
    book (same name or SKU) but are not in the group, for example the leftover of
    a save that was cut off. Any of them means HOLD for that language: reconcile
    first, never create a second copy.
    """
    if group.get(SOURCE_LANGUAGE) != vi_id:
        return {lang: HOLD for lang in TRANSLATION_LANGUAGES}
    unlinked = unlinked_candidates or {}
    plan: dict[str, str] = {}
    for lang in TRANSLATION_LANGUAGES:
        if group.get(lang):
            plan[lang] = DONE
        elif list(unlinked.get(lang, ())):
            plan[lang] = HOLD
        else:
            plan[lang] = CREATE
    return plan
