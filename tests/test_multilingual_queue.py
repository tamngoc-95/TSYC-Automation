"""Offline tests of the EN/DE draft queue (src/domain/multilingual_queue.py).

No Supabase, WooCommerce or WordPress: synthetic records only. The content
gates are stubbed except where a test is about them; their own rules are
covered by the translation and consistency test files.
"""
from __future__ import annotations

import copy
from types import SimpleNamespace
from typing import Any

import pytest

from src.domain import language_product_mapping as lpm
from src.domain import multilingual_adapter as ma
from src.domain import multilingual_queue as mq
from src.domain import translation_create_state as tcs

CODE = "TSYC-FAHASA-2026-099-CAN-0001"
IPID = "00000000-0000-4000-8000-000000000099"
WOO = 9001
CREATED = "2026-11-26T07:21:40"


def render(content: Any) -> tuple[str, str]:
    return f"<p>{content['long_description']}</p>", f"<p>{content['short_description']}</p>"


def woo_product(**overrides: Any) -> dict[str, Any]:
    product = {"id": WOO, "sku": CODE, "status": "draft", "regular_price": "", "sale_price": "", "price": "",
               "manage_stock": True, "stock_quantity": 0, "backorders": "yes",
               "date_created_gmt": CREATED, "date_modified_gmt": CREATED, "images": [{"id": 9000}],
               "attributes": [{"name": "Tác giả", "options": ["A"]}], "name": "Sách", "description": "d",
               "short_description": "s", "meta_data": [{"key": "_tsyc_internal_product_id", "value": IPID}]}
    product.update(overrides)
    return product


def content(lang: str, approved_at: str) -> dict[str, Any]:
    return {"product_content_id": f"c-{lang}", "internal_product_id": IPID, "content_language": lang,
            "content_status": "APPROVED", "review_required": False, "approved_at": approved_at,
            "product_name": f"Sách ({lang})", "short_description": f"short {lang}",
            "long_description": f"long {lang}", "author_summary": None, "product_details": None}


def records(**overrides: Any) -> mq.BookRecords:
    sync = {"sync_id": "s-1", "internal_product_id": IPID, "woocommerce_product_id": WOO,
            "woocommerce_status": "DRAFT_CREATED", "product_sku": CODE, "error_code": None,
            "request_payload": {"status": "draft", "sku": CODE,
                                "meta_data": [{"key": "_tsyc_internal_product_id", "value": IPID},
                                              {"key": "_tsyc_creator_version", "value": "1.6.0"}]},
            "response_payload": {"woocommerce_product": woo_product(),
                                 "post_create_verification": {"status": "VERIFIED", "failed": []}}}
    base = dict(
        product_code=CODE,
        internal_product={"internal_product_id": IPID, "product_code": CODE, "title": "Sách", "author": "A",
                          "product_metadata": {"catalog_identity_check": {"classification": "NEW_CONFIRMED",
                                                                          "product_code": CODE}}},
        candidate={"candidate_code": "FAHASA-2026-099-CAN-0001", "identity_status": "IDENTITY_VERIFIED",
                   "candidate_type": "SINGLE_BOOK", "conflict_fields": None,
                   "source_evidence": {"origin": "FAHASA_DISCOVERY",
                                       "supply_status": "PREORDER_PENDING_SUPPLY_CONFIRMATION"}},
        sync=sync,
        contents=[content("vi", "2026-11-26T07:16:00+00:00"), content("en", "2026-11-26T07:16:38+00:00"),
                  content("de", "2026-11-26T07:16:39+00:00")],
        images=[{"image_id": "i1", "is_selected_main_image": True, "image_status": "VALIDATED",
                 "is_publish_eligible": True, "usage_rights_status": "SUPPLIER_APPROVED"}],
        stored_mappings=[],
    )
    base.update(overrides)
    return mq.BookRecords(**base)


@pytest.fixture(autouse=True)
def passing_gates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mq.translation_rules, "evaluate_translation",
                        lambda **_: SimpleNamespace(is_auto_pass=True, reason="ok"))
    monkeypatch.setattr(mq.mlc, "evaluate_multilingual_consistency",
                        lambda **_: SimpleNamespace(status=mq.mlc.PASS, failures=()))


def with_sync(**payload_changes: Any) -> mq.BookRecords:
    rec = records()
    sync = copy.deepcopy(dict(rec.sync))
    sync["response_payload"].update(payload_changes)
    return records(sync=sync)


def operation(lang: str, state: str, code: str | None = None) -> tcs.LanguageOperation:
    op = tcs.LanguageOperation(request_id=f"r-{lang}", internal_product_id=IPID, product_code=CODE, lang=lang,
                               source_id=WOO, product_content_id=f"c-{lang}")
    op.move(state, code=code)
    return op


# ------------------------------------------------------------ classification


def test_a_clean_book_is_ready_but_only_pending_the_remote_recheck() -> None:
    entry = mq.evaluate_book(records(), render)
    assert entry.classification == mq.READY_PENDING_REMOTE_RECHECK
    assert mq.VI_MAPPING_NOT_STORED in entry.pre_write
    assert [op["step"] for op in entry.operations][:3] == ["REMOTE_RECHECK_VI", "REMOTE_RECHECK_SKU",
                                                           "REMOTE_RECHECK_GROUP"]
    writes = [op for op in entry.operations if op["kind"] == "PRODUCTION_WRITE"]
    assert [op["step"] for op in writes] == ["CREATE_LINK_EN", "CREATE_LINK_DE"]
    assert all("OWNER_AUTHORIZATION_B" in op["gates"] for op in writes)


def test_request_bodies_are_draft_text_only_and_carry_no_authorization_yet() -> None:
    entry = mq.evaluate_book(records(), render)
    for lang in ("en", "de"):
        body = entry.languages[lang]["request_body"]
        assert body["authorization_id"] == mq.AUTHORIZATION_PLACEHOLDER
        assert body["source_id"] == WOO and body["expected_source_modified_gmt"] == CREATED
        assert body["request_id"] == tcs.make_request_id(IPID, lang, f"c-{lang}")
        assert not ma.FORBIDDEN_PAYLOAD_FIELDS & (set(body) | set(body["content"]))
        assert {"sku", "status", "regular_price", "sale_price", "stock_quantity"}.isdisjoint(body)


def test_the_fingerprint_ignores_the_authorization_like_the_bridge() -> None:
    body = mq.evaluate_book(records(), render).languages["en"]["request_body"]
    stamped = {**body, "authorization_id": "owner-auth-B", "expected_source_modified_gmt": "later"}
    assert mq.fingerprint_parts(body) == mq.fingerprint_parts(stamped)
    changed = {**body, "content": {**body["content"], "name": "other"}}
    assert mq.fingerprint_parts(body) != mq.fingerprint_parts(changed)


@pytest.mark.parametrize("state", [tcs.REQUEST_SENT, tcs.UNCERTAIN])
def test_an_unreconciled_operation_holds_the_book_for_remote_recovery(state: str) -> None:
    entry = mq.evaluate_book(records(operations={"en": operation("en", state)}), render)
    assert entry.classification == mq.REMOTE_RECOVERY_REQUIRED
    assert entry.operations == []


def test_a_side_effect_stop_holds_the_book() -> None:
    op = operation("de", tcs.REFUSED, code="tsyc_sibling_side_effect")
    entry = mq.evaluate_book(records(operations={"de": op}), render)
    assert entry.classification == mq.REMOTE_RECOVERY_REQUIRED


def test_a_confirmed_language_is_verified_never_recreated() -> None:
    entry = mq.evaluate_book(records(operations={"en": operation("en", tcs.CONFIRMED)}), render)
    steps = [op["step"] for op in entry.operations]
    assert "VERIFY_EN" in steps and "CREATE_LINK_EN" not in steps and "CREATE_LINK_DE" in steps


def test_both_languages_confirmed_is_complete() -> None:
    ops = {lang: operation(lang, tcs.CONFIRMED) for lang in ("en", "de")}
    assert mq.evaluate_book(records(operations=ops), render).classification == mq.ALREADY_COMPLETE


def test_a_published_or_priced_vi_is_never_queued() -> None:
    for change in ({"status": "publish"}, {"regular_price": "120000"}):
        rec = with_sync(woocommerce_product=woo_product(**change))
        assert mq.evaluate_book(rec, render).classification == mq.REMOTE_RECOVERY_REQUIRED


@pytest.mark.parametrize("status", ["PUBLISHED", "READY_TO_PUBLISH"])
def test_an_owner_managed_published_book_is_excluded_and_never_queued(status: str) -> None:
    rec = records(internal_product={**records().internal_product, "woocommerce_status": status})
    entry = mq.evaluate_book(rec, render)
    assert entry.classification == mq.OWNER_MANAGED_PUBLISHED and not entry.queued
    assert entry.languages == {} and entry.operations == []
    mq.assign_batches([entry], pilot=CODE)
    assert entry.batch == mq.HELD
    assert mq.summarize([entry])["owner_managed_published"] == [CODE]


def test_an_owner_removed_book_is_a_mapping_conflict() -> None:
    entry = mq.evaluate_book(with_sync(remote_removal={"state": "REMOTE_TRASHED"}), render)
    assert entry.classification == mq.MAPPING_CONFLICT


def test_a_stored_removed_mapping_row_is_a_conflict() -> None:
    row = lpm.LanguageProduct(internal_product_id=IPID, product_code=CODE, language_code="vi",
                              woocommerce_product_id=WOO, origin=lpm.ORIGIN_TSYC_CREATED,
                              mapping_status=lpm.REMOTE_REMOVED, sync_id="s-1")
    assert mq.evaluate_book(records(stored_mappings=[row]), render).classification == mq.MAPPING_CONFLICT


def test_identity_and_image_holds() -> None:
    candidate = {**records().candidate, "identity_status": "IDENTITY_PENDING"}
    assert mq.evaluate_book(records(candidate=candidate), render).classification == mq.IDENTITY_HOLD
    two = records().images[0]
    assert mq.evaluate_book(records(images=[two, {**two, "image_id": "i2"}]), render).classification == mq.IMAGE_HOLD
    rights = [{**two, "usage_rights_status": "REFERENCE_ONLY"}]
    assert mq.evaluate_book(records(images=rights), render).classification == mq.IMAGE_HOLD


def test_a_blocking_catalog_marker_is_an_identity_hold_and_a_missing_one_a_pre_write_item() -> None:
    blocked = {**records().internal_product, "product_metadata": {
        "catalog_identity_check": {"classification": "POSSIBLE_DUPLICATE", "product_code": CODE}}}
    assert mq.evaluate_book(records(internal_product=blocked), render).classification == mq.IDENTITY_HOLD
    missing = {**records().internal_product, "product_metadata": {}}
    entry = mq.evaluate_book(records(internal_product=missing), render)
    assert entry.queued and mq.CATALOG_CHECK_NOT_PERSISTED in entry.pre_write
    assert "CATALOG_CHECK_EVIDENCE" in [op["step"] for op in entry.operations]


def test_content_gates_failing_is_a_content_hold(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mq.mlc, "evaluate_multilingual_consistency",
                        lambda **_: SimpleNamespace(status=mq.mlc.FAIL, failures=("en TRANSLATION_ADDED_FACT",)))
    assert mq.evaluate_book(records(), render).classification == mq.CONTENT_HOLD


def test_a_translation_approved_before_vi_is_a_content_hold() -> None:
    rows = [content("vi", "2026-11-27T00:00:00+00:00"), content("en", "2026-11-26T00:00:00+00:00"),
            content("de", "2026-11-28T00:00:00+00:00")]
    entry = mq.evaluate_book(records(contents=rows), render)
    assert entry.classification == mq.CONTENT_HOLD
    assert "TRANSLATION_PREDATES_VI_APPROVAL" in entry.reasons[0]


# ------------------------------------------------------------ pre-verifier drafts


def test_a_pre_verifier_draft_is_accepted_on_a_matching_status_sync_read() -> None:
    rec = with_sync(post_create_verification=None,
                    latest_status_check={"checked_at": "2026-11-23T06:14:28", "woocommerce_product": woo_product()})
    payload = dict(rec.sync["response_payload"])
    payload.pop("post_create_verification")
    rec = records(sync={**rec.sync, "response_payload": payload})
    entry = mq.evaluate_book(rec, render)
    assert entry.queued and mq.POST_CREATE_VERIFIED_BY_STATUS_SYNC in entry.warnings


@pytest.mark.parametrize("change", [{"date_modified_gmt": "2026-11-30T00:00:00"}, {"status": "publish"},
                                    {"regular_price": "1"}, {"backorders": "no"}, {"id": 1}])
def test_a_pre_verifier_draft_with_a_mismatching_status_read_is_held(change: dict[str, Any]) -> None:
    rec = records()
    payload = {k: v for k, v in rec.sync["response_payload"].items() if k != "post_create_verification"}
    payload["latest_status_check"] = {"woocommerce_product": woo_product(**change)}
    entry = mq.evaluate_book(records(sync={**rec.sync, "response_payload": payload}), render)
    assert entry.classification == mq.REMOTE_RECOVERY_REQUIRED


# ------------------------------------------------------------ batches and dry run


def entries(n: int) -> list[mq.BookEntry]:
    return [mq.BookEntry(f"TSYC-X-{i:04d}", "c", f"id-{i}", "t", 1000 + i) for i in range(n)]


def test_batches_are_pilot_five_ten_then_the_rest_and_held_books_get_none() -> None:
    books = entries(19)
    books[3].classification = mq.CONTENT_HOLD
    mq.assign_batches(books, pilot="TSYC-X-0010")
    assert books[10].batch == "PILOT"
    summary = mq.summarize(books)
    assert [len(summary["batches"][b]) for b in ("PILOT", "BATCH_1", "BATCH_2", "BATCH_3")] == [1, 5, 10, 2]
    assert summary["batches"]["HELD"] == ["TSYC-X-0003"]


def test_a_held_pilot_is_not_forced_into_the_pilot_slot() -> None:
    books = entries(3)
    books[2].classification = mq.IMAGE_HOLD
    mq.assign_batches(books, pilot="TSYC-X-0002")
    assert books[2].batch == mq.HELD and books[0].batch == "PILOT"


def test_the_dry_run_reports_drift_in_content_or_baseline() -> None:
    fresh = mq.evaluate_book(records(), render)
    stored = fresh.as_dict()
    assert mq.compare_entries(stored, fresh) == []
    newer = [content("vi", "2026-11-26T07:16:00+00:00"), {**content("en", "2026-11-26T08:00:00+00:00"),
                                                          "product_content_id": "c-en-2", "long_description": "edited"},
             content("de", "2026-11-26T07:16:39+00:00")]
    drift = mq.compare_entries(stored, mq.evaluate_book(records(contents=newer), render))
    assert "en request_id changed" in drift and "en package_fingerprint changed" in drift


def test_the_live_recheck_refuses_owner_edits_prices_and_sku_copies() -> None:
    entry = mq.evaluate_book(records(), render)
    assert mq.remote_vi_findings(entry, woo_product(), [{"id": WOO}]) == []
    assert mq.remote_vi_findings(entry, None, [])
    assert any("owner edit" in p for p in mq.remote_vi_findings(entry, woo_product(date_modified_gmt="2026-12-05T00:00:00"), []))
    assert any("price" in p for p in mq.remote_vi_findings(entry, woo_product(regular_price="99000"), []))
    assert any("other products" in p for p in mq.remote_vi_findings(entry, woo_product(), [{"id": WOO}, {"id": 77}]))
