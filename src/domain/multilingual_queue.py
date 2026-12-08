"""The EN/DE draft queue for TSYC's own Fahasa pre-order VI drafts (no I/O).

Prepares, offline, everything a later authorized run needs to add the EN and
DE drafts to an existing VI draft through the Polylang bridge: one entry per
logical book with its classification, the exact bridge request bodies it
would send, its pending operations and its batch. It never sends anything.

The write path is unchanged and stays where it is: the runner
(src/services/translation_draft_runner.py), the writer (which refuses the
production host) and the bridge (whose write routes are off on production).
This module only decides what those would be asked to do, from TSYC's own
records, and refuses to call a book ready on an old report alone.

Classification, first match wins:

  OWNER_MANAGED_PUBLISHED       the owner has taken the VI product over
                                (internal_products.woocommerce_status is
                                PUBLISHED after remote reconciliation): never
                                queued again, its missing EN/DE are reported only
  REMOTE_RECOVERY_REQUIRED      a translation operation is unreconciled or
                                stopped on a side effect, or the VI sync row is
                                not a clean, verified DRAFT_CREATED
  MAPPING_CONFLICT              a stored mapping row is invalid, differs from
                                TSYC's own record, or names a removed product
  IDENTITY_HOLD                 identity is not verified or the sellable unit
                                is unclear, or a catalog check blocked the book
  IMAGE_HOLD                    the selected main image is not exactly one
                                validated, publishable image, or the VI draft
                                carries no image
  CONTENT_HOLD                  the approved VI/EN/DE content does not load,
                                render or pass the translation gates
  ALREADY_COMPLETE              EN and DE are both CONFIRMED in the checkpoint
  READY_PENDING_REMOTE_RECHECK  the records are clean. Still nothing may be
                                sent before the live recheck, Gate A on a site
                                copy and the owner's authorization

"Ready" never authorizes a write.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from src.domain import language_product_mapping as lpm
from src.domain import multilingual_adapter as ma
from src.domain import translation_book_input as tbi
from src.domain import translation_create_state as tcs
from src.domain import woo_translation_group as wtg
from src.domain.identity_status import IdentityStatus
from src.domain.image_status import ImageStatus
from src.domain.rights_status import PUBLISHABLE_RIGHTS_STATUSES
from src.domain.rules import contributor_roles
from src.domain.rules import multilingual_consistency as mlc
from src.domain.rules import preorder_inventory_rules as pir
from src.domain.rules import translation_rules

QUEUE_VERSION = "1.0.0"

OWNER_MANAGED_PUBLISHED = "OWNER_MANAGED_PUBLISHED"
REMOTE_RECOVERY_REQUIRED = "REMOTE_RECOVERY_REQUIRED"
MAPPING_CONFLICT = "MAPPING_CONFLICT"
IDENTITY_HOLD = "IDENTITY_HOLD"
IMAGE_HOLD = "IMAGE_HOLD"
CONTENT_HOLD = "CONTENT_HOLD"
ALREADY_COMPLETE = "ALREADY_COMPLETE"
READY_PENDING_REMOTE_RECHECK = "READY_PENDING_REMOTE_RECHECK"
CLASSIFICATIONS = (
    OWNER_MANAGED_PUBLISHED, REMOTE_RECOVERY_REQUIRED, MAPPING_CONFLICT, IDENTITY_HOLD, IMAGE_HOLD, CONTENT_HOLD,
    ALREADY_COMPLETE, READY_PENDING_REMOTE_RECHECK,
)

# internal_products.woocommerce_status values meaning the owner manages the product.
OWNER_MANAGED_WOO_STATUSES = frozenset({"PUBLISHED", "READY_TO_PUBLISH"})

# Not a hold, but must be settled before the first write of the book.
CATALOG_CHECK_NOT_PERSISTED = "CATALOG_CHECK_NOT_PERSISTED"
VI_MAPPING_NOT_STORED = "VI_MAPPING_NOT_STORED"
CONTRIBUTOR_ROLES_NOT_RECORDED = "CONTRIBUTOR_ROLES_NOT_RECORDED"
POST_CREATE_VERIFIED_BY_STATUS_SYNC = "POST_CREATE_VERIFIED_BY_STATUS_SYNC"

# The authorization is stamped at execution time. The bridge leaves it out of
# its request fingerprint, so a body prepared now replays identically.
AUTHORIZATION_PLACEHOLDER = "PENDING_OWNER_AUTHORIZATION"

BATCH_PILOT = "PILOT"
BATCH_SIZES = (("PILOT", 1), ("BATCH_1", 5), ("BATCH_2", 10))
BATCH_REST = "BATCH_3"
HELD = "HELD"

Renderer = Callable[[Mapping[str, Any]], tuple[str, str]]


@dataclass(frozen=True)
class BookRecords:
    """Everything TSYC itself knows about one book, as read."""

    product_code: str
    internal_product: Mapping[str, Any]
    candidate: Mapping[str, Any]
    sync: Mapping[str, Any] | None
    contents: Sequence[Mapping[str, Any]]
    images: Sequence[Mapping[str, Any]]
    stored_mappings: Sequence[lpm.LanguageProduct]
    operations: Mapping[str, tcs.LanguageOperation] = field(default_factory=dict)


@dataclass
class BookEntry:
    product_code: str
    candidate_code: str
    internal_product_id: str
    title: str | None
    vi_woo_id: int | None
    classification: str = READY_PENDING_REMOTE_RECHECK
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    pre_write: list[str] = field(default_factory=list)
    checks: dict[str, Any] = field(default_factory=dict)
    evidence: dict[str, Any] = field(default_factory=dict)
    languages: dict[str, dict[str, Any]] = field(default_factory=dict)
    operations: list[dict[str, Any]] = field(default_factory=list)
    batch: str | None = None

    @property
    def queued(self) -> bool:
        return self.classification == READY_PENDING_REMOTE_RECHECK

    def hold(self, classification: str, reason: str) -> None:
        """Keep the most severe classification; collect every reason."""
        self.reasons.append(f"{classification}: {reason}")
        if CLASSIFICATIONS.index(classification) < CLASSIFICATIONS.index(self.classification):
            self.classification = classification

    def as_dict(self) -> dict[str, Any]:
        return {
            "product_code": self.product_code, "candidate_code": self.candidate_code,
            "internal_product_id": self.internal_product_id, "title": self.title, "vi_woo_id": self.vi_woo_id,
            "classification": self.classification, "batch": self.batch, "reasons": self.reasons,
            "warnings": self.warnings, "pre_write": self.pre_write, "checks": self.checks,
            "evidence": self.evidence, "languages": self.languages, "operations": self.operations,
        }


# ---------------------------------------------------------------- helpers


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                          .encode("utf-8")).hexdigest()


def fingerprint_parts(body: Mapping[str, Any]) -> list[Any]:
    """The fields the bridge's own fingerprint covers (tsyc_bridge_fingerprint):
    everything except authorization_id and the expected timestamp."""
    parts: list[Any] = [int(body["source_id"]), body["lang"], body["internal_product_id"], body["product_code"],
                        body["inventory_profile"], body["content"]["name"], body["content"]["description"],
                        body["content"]["short_description"]]
    for name in ("attribute_labels", "attribute_vocabulary"):
        if body.get(name):
            parts.append([name, body[name]])
    return parts


def _vi_product(sync: Mapping[str, Any] | None) -> Mapping[str, Any]:
    payload = (sync or {}).get("response_payload")
    product = payload.get("woocommerce_product") if isinstance(payload, Mapping) else None
    return product if isinstance(product, Mapping) else {}


def _meta(product: Mapping[str, Any], key: str) -> str | None:
    for item in product.get("meta_data") or []:
        if isinstance(item, Mapping) and item.get("key") == key:
            return str(item.get("value"))
    return None


def vi_snapshot(sync: Mapping[str, Any] | None) -> dict[str, Any]:
    """The VI draft as TSYC's create response recorded it: the baseline every
    later read must still match (no owner edit, no price, pre-order shape)."""
    product = _vi_product(sync)
    request = (sync or {}).get("request_payload") or {}
    return {
        "id": product.get("id"), "status": product.get("status"), "sku": product.get("sku"),
        "regular_price": product.get("regular_price"), "sale_price": product.get("sale_price"),
        "price": product.get("price"), "manage_stock": product.get("manage_stock"),
        "stock_quantity": product.get("stock_quantity"), "backorders": product.get("backorders"),
        "date_created_gmt": product.get("date_created_gmt"), "date_modified_gmt": product.get("date_modified_gmt"),
        "image_ids": [image.get("id") for image in product.get("images") or [] if isinstance(image, Mapping)],
        "attributes": [{"name": a.get("name"), "options": list(a.get("options") or [])}
                       for a in product.get("attributes") or [] if isinstance(a, Mapping)],
        "owner_meta": _meta(product, wtg.TSYC_OWNER_META_KEY),
        "creator_version": _meta(request, "_tsyc_creator_version") if isinstance(request, Mapping) else None,
    }


def status_sync_readback(payload: Mapping[str, Any], snapshot: Mapping[str, Any], sku: str) -> str | None:
    """None when the stored status-sync GET shows the same unpriced,
    unmodified pre-order draft as the create response; else why not."""
    check = payload.get("latest_status_check")
    product = check.get("woocommerce_product") if isinstance(check, Mapping) else None
    if not isinstance(product, Mapping):
        return "is missing"
    if product.get("id") != snapshot.get("id") or product.get("sku") != sku:
        return "names another product"
    if product.get("status") != "draft" or any(str(product.get(k) or "").strip()
                                               for k in ("regular_price", "sale_price", "price")):
        return "is not an unpriced draft"
    if not pir.inventory_matches_policy(product):
        return "is not in the pre-order shape"
    if product.get("date_modified_gmt") != snapshot.get("date_modified_gmt"):
        return "shows a later modification"
    return None


# ---------------------------------------------------------------- checks


def _check_sync(entry: BookEntry, records: BookRecords) -> None:
    sync = records.sync
    if sync is None:
        entry.hold(REMOTE_RECOVERY_REQUIRED, "No WooCommerce sync row: the VI draft is not on record.")
        return
    payload = sync.get("response_payload") if isinstance(sync.get("response_payload"), Mapping) else {}
    verification = payload.get("post_create_verification") or {}
    snapshot = vi_snapshot(sync)
    entry.evidence["vi_create_snapshot"] = snapshot
    entry.evidence["post_create_verification"] = {k: verification.get(k) for k in ("status", "verified_at", "failed")}
    entry.checks["sync_status"] = sync.get("woocommerce_status")
    if sync.get("woocommerce_status") != "DRAFT_CREATED":
        entry.hold(REMOTE_RECOVERY_REQUIRED, f"Sync row is {sync.get('woocommerce_status')}, not DRAFT_CREATED.")
    if payload.get("remote_removal"):
        entry.hold(MAPPING_CONFLICT, "The sync row carries an owner-removal marker: never recreated or extended.")
    if payload.get("recovery_required"):
        entry.hold(REMOTE_RECOVERY_REQUIRED, "The sync row carries recovery_required.")
    if sync.get("error_code"):
        entry.hold(REMOTE_RECOVERY_REQUIRED, f"Sync row error {sync.get('error_code')}.")
    if verification.get("status") != "VERIFIED":
        reread = status_sync_readback(payload, snapshot, records.product_code)
        if verification or reread is not None:
            entry.hold(REMOTE_RECOVERY_REQUIRED, f"Post-create verification is {verification.get('status') or 'missing'}"
                                                 + (f" and the stored status read-back {reread}." if reread else "."))
        else:
            # Drafts made before the post-create verifier (creator < 1.6.0)
            # were re-read by the status sync instead; that GET is the evidence.
            entry.warnings.append(POST_CREATE_VERIFIED_BY_STATUS_SYNC)
            entry.evidence["post_create_verification"]["status_sync_checked_at"] = \
                (payload.get("latest_status_check") or {}).get("checked_at")
    if snapshot["id"] != sync.get("woocommerce_product_id") or snapshot["sku"] != records.product_code:
        entry.hold(REMOTE_RECOVERY_REQUIRED, "The create response does not name this product ID and SKU.")
    if snapshot["status"] != "draft" or any(str(snapshot[k] or "").strip()
                                            for k in ("regular_price", "sale_price", "price")):
        entry.hold(REMOTE_RECOVERY_REQUIRED, "The recorded VI draft is not an unpriced draft.")
    if not pir.inventory_matches_policy(snapshot):
        entry.hold(REMOTE_RECOVERY_REQUIRED, "The recorded VI draft is not in the pre-order shape.")
    if snapshot["owner_meta"] != str(records.internal_product.get("internal_product_id")):
        entry.hold(MAPPING_CONFLICT, "The VI draft's ownership meta does not name this internal product.")
    if not snapshot["date_modified_gmt"] or snapshot["date_modified_gmt"] != snapshot["date_created_gmt"]:
        entry.warnings.append("The create response's modified time differs from its created time.")


def _check_identity(entry: BookEntry, records: BookRecords) -> None:
    candidate, product = records.candidate, records.internal_product
    entry.checks["identity_status"] = candidate.get("identity_status")
    entry.checks["candidate_type"] = candidate.get("candidate_type")
    entry.checks["fahasa_preorder"] = pir.is_fahasa_preorder_candidate(candidate)
    if candidate.get("identity_status") != IdentityStatus.IDENTITY_VERIFIED:
        entry.hold(IDENTITY_HOLD, f"Identity is {candidate.get('identity_status')}.")
    if not candidate.get("candidate_type") or candidate.get("conflict_fields"):
        entry.hold(IDENTITY_HOLD, f"Sellable unit unclear or conflicted: {candidate.get('candidate_type')}, "
                                  f"conflicts {candidate.get('conflict_fields')}.")
    if not entry.checks["fahasa_preorder"]:
        entry.hold(IDENTITY_HOLD, "Not a Fahasa discovery still pending supply: not the pre-order workflow.")
    metadata = product.get("product_metadata") if isinstance(product.get("product_metadata"), Mapping) else {}
    marker = metadata.get("catalog_identity_check")
    if isinstance(marker, Mapping):
        entry.evidence["catalog_identity_check"] = {k: marker.get(k) for k in ("classification", "product_code",
                                                                               "checked_at", "checked_by")}
    if isinstance(marker, Mapping) and (marker.get("classification") != "NEW_CONFIRMED"
                                        or marker.get("product_code") != records.product_code):
        entry.hold(IDENTITY_HOLD, f"Catalog identity check recorded {marker.get('classification')}.")
    elif not isinstance(marker, Mapping):
        entry.pre_write.append(CATALOG_CHECK_NOT_PERSISTED)
        entry.evidence["catalog_identity_check"] = (
            "Not persisted. The VI creator only stores a blocking result; it creates nothing unless the check "
            f"returns NEW_CONFIRMED (creator {vi_snapshot(records.sync)['creator_version']}).")
    entry.evidence["identity"] = {k: product.get(k) for k in ("title", "author", "publisher", "isbn", "page_count")}
    roles = contributor_roles.verified_contributors(metadata)
    entry.evidence["contributor_roles"] = [list(pair) for pair in roles] if roles is not None else None
    if roles is None and product.get("author"):
        entry.warnings.append(CONTRIBUTOR_ROLES_NOT_RECORDED)


def _check_images(entry: BookEntry, records: BookRecords) -> None:
    selected = [i for i in records.images if i.get("is_selected_main_image")]
    entry.checks["selected_main_images"] = len(selected)
    entry.evidence["images"] = [
        {k: i.get(k) for k in ("image_id", "image_role", "image_status", "usage_rights_status", "is_publish_eligible",
                               "is_selected_main_image", "source_type", "source_url")}
        for i in records.images]
    if len(selected) != 1:
        entry.hold(IMAGE_HOLD, f"{len(selected)} selected main images.")
    else:
        main = selected[0]
        if (main.get("image_status") != ImageStatus.VALIDATED or main.get("is_publish_eligible") is not True
                or main.get("usage_rights_status") not in PUBLISHABLE_RIGHTS_STATUSES):
            entry.hold(IMAGE_HOLD, f"Main image {main.get('image_id')} is {main.get('image_status')}, "
                                   f"eligible {main.get('is_publish_eligible')}, {main.get('usage_rights_status')}.")
    if not vi_snapshot(records.sync)["image_ids"]:
        entry.hold(IMAGE_HOLD, "The VI draft was created without an image; the copies would have none.")


def _check_mapping(entry: BookEntry, records: BookRecords) -> lpm.LanguageProduct | None:
    """The VI row the runner starts from: the stored one, or the row the
    backfill would insert (derived from the same sync record)."""
    derived, findings = lpm.derive_vi_mapping(dict(records.sync or {}), {
        "internal_product_id": records.internal_product.get("internal_product_id"),
        "product_code": records.product_code})
    stored = list(records.stored_mappings)
    findings = list(findings) + lpm.validate_mappings(stored)
    if derived is not None:
        findings += lpm.compare_stored_vi(stored, [derived])
    stored_vi = [r for r in stored if r.language_code == wtg.SOURCE_LANGUAGE]
    entry.evidence["mapping"] = {
        "stored": [{"lang": r.language_code, "woo_id": r.woocommerce_product_id, "status": r.mapping_status}
                   for r in stored],
        "findings": [f.as_dict() for f in findings if f.severity != lpm.INFO]}
    for finding in findings:
        if finding.severity == lpm.ERROR and finding.code != lpm.STORED_MISSING:
            entry.hold(MAPPING_CONFLICT, f"{finding.code}: {finding.detail}")
    for row in stored:
        if row.mapping_status in (lpm.REMOTE_REMOVED, lpm.CONFLICT):
            entry.hold(MAPPING_CONFLICT, f"{row.language_code} row #{row.woocommerce_product_id} is {row.mapping_status}.")
        if row.language_code != wtg.SOURCE_LANGUAGE and row.mapping_status == lpm.PENDING_CREATE:
            entry.hold(REMOTE_RECOVERY_REQUIRED, f"{row.language_code} row is PENDING_CREATE: reconcile first.")
    if stored_vi:
        return stored_vi[0]
    if derived is None:
        entry.hold(MAPPING_CONFLICT, "No VI mapping row can be derived from the sync record.")
        return None
    entry.pre_write.append(VI_MAPPING_NOT_STORED)
    return derived


def _check_content(entry: BookEntry, records: BookRecords, vi_row: lpm.LanguageProduct | None,
                   render: Renderer) -> tbi.BookInputResult | None:
    if vi_row is None:
        return None
    prepared = tbi.build_book_input(vi_row, records.contents, render)
    entry.checks["book_input"] = prepared.refusal or "READY"
    if not prepared.ready:
        entry.hold(CONTENT_HOLD, f"{prepared.refusal}: {prepared.detail}")
        return None
    vi = next(r for r in records.contents if r.get("content_language") == "vi"
              and r.get("content_status") == "APPROVED" and r.get("review_required") is False)
    entry.evidence["vi_content_id"] = str(vi.get("product_content_id"))
    for lang in wtg.TRANSLATION_LANGUAGES:
        gate = translation_rules.evaluate_translation(
            language=lang, translation=prepared.contents[lang], vi_content=vi,
            product=records.internal_product, candidate_type=records.candidate.get("candidate_type"))
        entry.checks[f"translation_gate_{lang}"] = "PASS" if gate.is_auto_pass else "FAIL"
        if not gate.is_auto_pass:
            entry.hold(CONTENT_HOLD, f"{lang} translation gate: {gate.reason}")
    consistency = mlc.evaluate_multilingual_consistency(
        vi=vi, translations={lang: prepared.contents[lang] for lang in wtg.TRANSLATION_LANGUAGES},
        verified_facts=translation_rules.verified_fact_values(records.internal_product))
    entry.checks["cross_language_consistency"] = consistency.status
    if consistency.status != mlc.PASS:
        entry.hold(CONTENT_HOLD, f"Cross-language consistency: {list(consistency.failures)}")
    return prepared


# ---------------------------------------------------------------- package


def build_request_body(prepared: tbi.BookInputResult, lang: str, render: Renderer) -> dict[str, Any]:
    """Exactly the body the runner would send for this language (runner._send),
    with the authorization left as a placeholder."""
    content = prepared.contents[lang]
    vi_row = prepared.vi_row
    from src.services import polylang_bridge_writer as pbw  # local: the request type only, no network

    request = pbw.CreateRequest(
        source_id=int(vi_row.woocommerce_product_id or 0), lang=lang,
        request_id=tcs.make_request_id(prepared.internal_product_id, lang, str(content["product_content_id"])),
        authorization_id=AUTHORIZATION_PLACEHOLDER, internal_product_id=prepared.internal_product_id,
        product_code=prepared.product_code, expected_source_modified_gmt=str(vi_row.baseline_modified_gmt or ""),
        content=ma.build_text_payload(content, lang, render),
        attribute_labels=ma.build_attribute_labels(content, lang),
        attribute_vocabulary=ma.build_attribute_vocabulary(lang))
    return request.as_body()


def _language_state(records: BookRecords, lang: str) -> str:
    operation = records.operations.get(lang)
    return operation.state if operation is not None else "NOT_STARTED"


def _check_operations(entry: BookEntry, records: BookRecords) -> None:
    for lang, operation in records.operations.items():
        if operation.state in tcs.NEEDS_RECONCILE:
            entry.hold(REMOTE_RECOVERY_REQUIRED, f"{lang} request {operation.request_id} is {operation.state}: "
                                                 "reconcile by request ID before anything else.")
        if operation.reason_code == "tsyc_sibling_side_effect":
            entry.hold(REMOTE_RECOVERY_REQUIRED, f"{lang} stopped on a sibling side effect: a person decides.")
        if operation.state in (tcs.REFUSED, tcs.ROLLED_BACK):
            entry.hold(REMOTE_RECOVERY_REQUIRED, f"{lang} is {operation.state} ({operation.reason_code}).")


def pending_operations(entry: BookEntry) -> list[dict[str, Any]]:
    """The exact ordered steps left for one book. Every write step names the
    gate that must be open before it may run."""
    vi = entry.vi_woo_id
    ops: list[dict[str, Any]] = [
        {"step": "REMOTE_RECHECK_VI", "kind": "READ",
         "detail": f"GET #{vi} context=edit: draft, empty prices, manage_stock, stock 0, backorders yes, "
                   f"SKU {entry.product_code}, owner meta, date_modified_gmt equal to the recorded baseline."},
        {"step": "REMOTE_RECHECK_SKU", "kind": "READ",
         "detail": f"SKU {entry.product_code} with status any and trash: exactly #{vi}, no copy."},
        {"step": "REMOTE_RECHECK_GROUP", "kind": "READ",
         "detail": f"tsyc/v1/translations/{vi}: vi only, consistent (needs the bridge's read route)."},
        {"step": "CATALOG_FINGERPRINT", "kind": "READ",
         "detail": "Whole-catalog snapshot immediately before the first write of the batch (A11)."},
    ]
    if CATALOG_CHECK_NOT_PERSISTED in entry.pre_write:
        ops.append({"step": "CATALOG_CHECK_EVIDENCE", "kind": "DECISION",
                    "detail": "Accept the creator's enforced NEW_CONFIRMED at VI create time as the A14 evidence, "
                              "or record it first; product_workflow.classify reports CATALOG_CHECK_MISSING until then."})
    if VI_MAPPING_NOT_STORED in entry.pre_write:
        ops.append({"step": "VI_MAPPING_BACKFILL", "kind": "SUPABASE_WRITE",
                    "detail": "backfill_language_product_mapping.py --group recorded: 1 VI row, after the remote recheck."})
    for lang in wtg.TRANSLATION_LANGUAGES:
        state = entry.languages.get(lang, {}).get("state")
        if state == tcs.CONFIRMED:
            ops.append({"step": f"VERIFY_{lang.upper()}", "kind": "READ",
                        "detail": f"{lang} is CONFIRMED: re-read the group, never recreate."})
            continue
        ops.append({"step": f"CREATE_LINK_{lang.upper()}", "kind": "PRODUCTION_WRITE",
                    "request_id": entry.languages.get(lang, {}).get("request_id"),
                    "detail": f"POST tsyc/v1/translations ({lang}) from #{vi}; one language at a time; "
                              "an uncertain answer stops the book for reconciliation, no retry.",
                    "gates": ["GATE_A_SITE_COPY_PASS", "BRIDGE_PRODUCTION_PILOT_MODE", "OWNER_AUTHORIZATION_B"]})
    ops += [
        {"step": "READ_BACK_TRIO", "kind": "READ",
         "detail": "preorder_trio_verification.verify_trio + the VI before/after comparison (A05-A10, A15)."},
        {"step": "CATALOG_COMPARE", "kind": "READ", "detail": "Whole-catalog before/after comparison (A11)."},
        {"step": "RECORD_EN_DE_MAPPING", "kind": "SUPABASE_WRITE",
         "detail": "The runner's proposed EN/DE rows, by a separately authorized writer."},
    ]
    return ops


def evaluate_book(records: BookRecords, render: Renderer) -> BookEntry:
    product = records.internal_product
    sync = records.sync or {}
    entry = BookEntry(
        product_code=records.product_code, candidate_code=str(records.candidate.get("candidate_code") or ""),
        internal_product_id=str(product.get("internal_product_id") or ""), title=product.get("title"),
        vi_woo_id=sync.get("woocommerce_product_id"))
    if product.get("woocommerce_status") in OWNER_MANAGED_WOO_STATUSES:
        # Owner territory: no package, no operation, never re-queued (owner decision 2026-12-08).
        entry.hold(OWNER_MANAGED_PUBLISHED, f"internal_products.woocommerce_status is {product.get('woocommerce_status')}: "
                                            "the owner manages this product; missing EN/DE are reported, never created.")
        return entry
    _check_operations(entry, records)
    _check_sync(entry, records)
    _check_identity(entry, records)
    _check_images(entry, records)
    vi_row = _check_mapping(entry, records)
    prepared = _check_content(entry, records, vi_row, render)
    if prepared is not None:
        for lang in wtg.TRANSLATION_LANGUAGES:
            body = build_request_body(prepared, lang, render)
            entry.languages[lang] = {
                "state": _language_state(records, lang),
                "product_content_id": str(prepared.contents[lang]["product_content_id"]),
                "approved_at": str(prepared.contents[lang].get("approved_at")),
                "request_id": body["request_id"],
                "package_fingerprint": canonical_sha256(fingerprint_parts(body)),
                "request_body": body,
            }
    if entry.classification == READY_PENDING_REMOTE_RECHECK and entry.languages and all(
            entry.languages[lang]["state"] == tcs.CONFIRMED for lang in wtg.TRANSLATION_LANGUAGES):
        entry.classification = ALREADY_COMPLETE
    entry.operations = pending_operations(entry) if entry.queued else []
    return entry


# ---------------------------------------------------------------- queue


def assign_batches(entries: Sequence[BookEntry], *, pilot: str | None) -> None:
    """Pilot 1, batch 1 of 5, batch 2 of 10, the rest after. Ready books only,
    in product-code order; the named pilot first when it is ready."""
    ready = sorted((e for e in entries if e.queued), key=lambda e: e.product_code)
    if pilot:
        ready.sort(key=lambda e: e.product_code != pilot)
    position = 0
    for name, size in BATCH_SIZES:
        for entry in ready[position:position + size]:
            entry.batch = name
        position += size
    for entry in ready[position:]:
        entry.batch = BATCH_REST
    for entry in entries:
        if not entry.queued:
            entry.batch = HELD


def summarize(entries: Sequence[BookEntry]) -> dict[str, Any]:
    by_class = {name: 0 for name in CLASSIFICATIONS}
    batches: dict[str, list[str]] = {}
    for entry in entries:
        by_class[entry.classification] += 1
        batches.setdefault(entry.batch or HELD, []).append(entry.product_code)
    queued = [e for e in entries if e.queued]
    return {
        "books_inspected": len(entries),
        "by_classification": by_class,
        "packages_ready": len(queued),
        "known_vi_woo_ids": {e.product_code: e.vi_woo_id for e in entries},
        "missing_en_woo_ids": [e.product_code for e in entries if e.languages.get("en", {}).get("state") != tcs.CONFIRMED],
        "missing_de_woo_ids": [e.product_code for e in entries if e.languages.get("de", {}).get("state") != tcs.CONFIRMED],
        "owner_managed_published": [e.product_code for e in entries if e.classification == OWNER_MANAGED_PUBLISHED],
        "mapping_conflicts": [e.product_code for e in entries if e.classification == MAPPING_CONFLICT],
        "remote_reconciliation": [e.product_code for e in entries if e.classification == REMOTE_RECOVERY_REQUIRED],
        "pre_write_items": {code: sum(1 for e in queued if code in e.pre_write)
                            for code in (CATALOG_CHECK_NOT_PERSISTED, VI_MAPPING_NOT_STORED)},
        "production_writes_queued": sum(1 for e in queued for op in e.operations if op["kind"] == "PRODUCTION_WRITE"),
        "batches": batches,
    }


# ---------------------------------------------------------------- dry run


def compare_entries(manifest: Mapping[str, Any], fresh: BookEntry) -> list[str]:
    """What changed for one book since the manifest was built. Any difference
    means the plan is stale and must be rebuilt before a write."""
    drift: list[str] = []
    if manifest.get("classification") != fresh.classification:
        drift.append(f"classification {manifest.get('classification')} -> {fresh.classification}")
    if manifest.get("vi_woo_id") != fresh.vi_woo_id:
        drift.append(f"VI Woo ID {manifest.get('vi_woo_id')} -> {fresh.vi_woo_id}")
    for lang in wtg.TRANSLATION_LANGUAGES:
        old, new = (manifest.get("languages") or {}).get(lang) or {}, fresh.languages.get(lang) or {}
        for key in ("state", "request_id", "package_fingerprint", "product_content_id"):
            if old.get(key) != new.get(key):
                drift.append(f"{lang} {key} changed")
    if manifest.get("evidence", {}).get("vi_create_snapshot") != fresh.evidence.get("vi_create_snapshot"):
        drift.append("VI create baseline changed")
    return drift


def remote_vi_findings(entry: BookEntry, product: Mapping[str, Any] | None,
                       sku_matches: Sequence[Mapping[str, Any]]) -> list[str]:
    """Live VI draft against the recorded baseline (read-only recheck)."""
    if product is None:
        return [f"#{entry.vi_woo_id} not returned by the live read (trash or deleted): never recreate."]
    baseline = entry.evidence.get("vi_create_snapshot") or {}
    problems = []
    if product.get("status") != "draft":
        problems.append(f"status {product.get('status')}: owner territory, nothing may be written")
    if any(str(product.get(k) or "").strip() for k in ("regular_price", "sale_price", "price")):
        problems.append("a price is set: owner-maintained")
    if not pir.inventory_matches_policy(product):
        problems.append("not in the pre-order inventory shape")
    if product.get("sku") != entry.product_code:
        problems.append(f"SKU {product.get('sku')!r}")
    if _meta(product, wtg.TSYC_OWNER_META_KEY) != entry.internal_product_id:
        problems.append("ownership meta missing or different")
    if product.get("date_modified_gmt") != baseline.get("date_modified_gmt"):
        problems.append(f"modified {product.get('date_modified_gmt')} since the baseline "
                        f"{baseline.get('date_modified_gmt')}: owner edit, skip")
    others = sorted(int(p.get("id")) for p in sku_matches if int(p.get("id") or 0) != entry.vi_woo_id)
    if others:
        problems.append(f"other products carry the SKU: {others}")
    return problems
