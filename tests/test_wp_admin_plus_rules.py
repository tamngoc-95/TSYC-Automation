"""Offline tests for src/domain/wp_admin_plus_rules.py.

Fixtures replay what the 2026-12-05 #5416 pilot observed on the live store
(docs/WP_ADMIN_PLUS_WORKFLOW.md). No network, no browser, no Supabase.
"""
from __future__ import annotations

import copy

from src.domain import wp_admin_plus_rules as rules

SKU = "TSYC-FAHASA-2026-006-CAN-0001"
VI, EN, DE, OTHER = 5416, 5446, 5447, 204


def catalog_row(pid: int, sku: str = SKU, modified: str = "2026-11-26T07:21:40") -> dict:
    return {"id": pid, "sku": sku, "status": "draft", "regular_price": "", "sale_price": "", "price": "",
            "manage_stock": True, "stock_quantity": 0, "backorders": "yes", "date_modified_gmt": modified}


def new_product(pid: int, sku: str = SKU, **overrides) -> dict:
    product = {**catalog_row(pid, sku), "name": "Đèn Lồng (Fantasy-Erzählung auf Vietnamesisch)",
               "description": "<p>Tief unter dem Fluss.</p>\n<p>Zweiter Absatz.</p>",
               "short_description": "<p>Kurz.</p>"}
    product.update(overrides)
    return product


EXPECTED = {"name": "Đèn Lồng (Fantasy-Erzählung auf Vietnamesisch)",
            "description": "<p>Tief unter dem Fluss.</p><p>Zweiter Absatz.</p>",
            "short_description": "<p>Kurz.</p>"}


def editor(**overrides) -> dict:
    page = {"new_lang": "de", "from_post": "5416", "post_lang_choice": "de",
            "post_tr_lang": {"vi": VI, "en": EN}, "sku": SKU, "regular_price": "", "sale_price": ""}
    page.update(overrides)
    return page


GROUP_VI_EN = {"vi": VI, "en": EN, "de": None}


# --- editor pre-fill: never clear the copied SKU -----------------------------------------

def test_prefilled_canonical_sku_is_safe():
    assert rules.check_editor_prefill(editor(), source_id=VI, lang="de", canonical_sku=SKU, group=GROUP_VI_EN) == []


def test_editor_without_canonical_sku_is_refused():
    """The incident: an empty SKU in the editor would be synced onto VI."""
    for shown in ("", "TSYC-OTHER-0001"):
        refusals = rules.check_editor_prefill(editor(sku=shown), source_id=VI, lang="de",
                                              canonical_sku=SKU, group=GROUP_VI_EN)
        assert rules.SKU_PREFILL_NOT_CANONICAL in refusals


def test_sku_is_never_an_editable_field():
    assert "sku" in rules.FORBIDDEN_FIELDS
    assert rules.check_planned_edits(["title", "content", "sku", "regular_price"]) == [
        "FORBIDDEN_EDIT:regular_price", "FORBIDDEN_EDIT:sku"]
    assert rules.check_planned_edits(sorted(rules.EDITABLE_FIELDS)) == []


def test_wrong_language_source_or_group_is_refused():
    assert rules.LANG_MISMATCH in rules.check_editor_prefill(
        editor(post_lang_choice="en"), source_id=VI, lang="de", canonical_sku=SKU, group=GROUP_VI_EN)
    assert rules.SOURCE_MISMATCH in rules.check_editor_prefill(
        editor(from_post="5446"), source_id=VI, lang="de", canonical_sku=SKU, group=GROUP_VI_EN)
    assert rules.GROUP_MISMATCH in rules.check_editor_prefill(
        editor(post_tr_lang={"vi": VI, "en": 0}), source_id=VI, lang="de", canonical_sku=SKU, group=GROUP_VI_EN)


def test_already_linked_language_is_refused():
    group = {"vi": VI, "en": EN, "de": DE}
    assert rules.LANGUAGE_ALREADY_LINKED in rules.check_editor_prefill(
        editor(), source_id=VI, lang="de", canonical_sku=SKU, group=group)


def test_price_in_editor_is_refused():
    assert rules.PRICE_PRESENT in rules.check_editor_prefill(
        editor(regular_price="99000"), source_id=VI, lang="de", canonical_sku=SKU, group=GROUP_VI_EN)


# --- read-back after a save ---------------------------------------------------------------

def snapshot(*rows: dict) -> dict[int, dict]:
    return {row["id"]: row for row in rows}


def test_observed_de_save_passes():
    """DE save with the kept SKU: siblings change only date_modified_gmt."""
    before = snapshot(catalog_row(VI), catalog_row(EN), catalog_row(OTHER, sku=""))
    after = copy.deepcopy(before)
    after[VI]["date_modified_gmt"] = after[EN]["date_modified_gmt"] = "2026-12-05T06:06:22"
    after[DE] = catalog_row(DE, modified="2026-12-05T06:06:22")
    result = rules.evaluate_readback(before, after, group_ids=[VI, EN], canonical_sku=SKU,
                                     new_product=new_product(DE), expected_content=EXPECTED)
    assert result.passed, result.findings
    assert result.new_id == DE


def test_observed_incident_cleared_sku_fails():
    """EN save with a cleared SKU wiped the VI SKU (2026-12-05 05:52:55)."""
    before = snapshot(catalog_row(VI))
    after = snapshot(catalog_row(VI, sku="", modified="2026-12-05T05:52:55"),
                     catalog_row(EN, sku="", modified="2026-12-05T05:52:55"))
    result = rules.evaluate_readback(before, after, group_ids=[VI], canonical_sku=SKU,
                                     new_product=new_product(EN, sku=""), expected_content=None)
    assert f"{rules.SKU_LOST}:{VI}" in result.findings
    assert f"{rules.UNEXPECTED_FIELD_CHANGE}:{VI}:sku" in result.findings  # the date bump alone is bookkeeping
    assert not result.passed


def test_sibling_business_field_change_fails():
    before = snapshot(catalog_row(VI), catalog_row(EN))
    after = copy.deepcopy(before)
    after[EN]["stock_quantity"] = 1
    after[DE] = catalog_row(DE)
    result = rules.evaluate_readback(before, after, group_ids=[VI, EN], canonical_sku=SKU,
                                     new_product=new_product(DE), expected_content=EXPECTED)
    assert f"{rules.UNEXPECTED_FIELD_CHANGE}:{EN}:stock_quantity" in result.findings


def test_change_outside_the_group_fails():
    before = snapshot(catalog_row(VI), catalog_row(OTHER, sku=""))
    after = copy.deepcopy(before)
    after[OTHER]["date_modified_gmt"] = "2026-12-05T06:06:22"
    after[EN] = catalog_row(EN)
    result = rules.evaluate_readback(before, after, group_ids=[VI], canonical_sku=SKU,
                                     new_product=new_product(EN), expected_content=None)
    assert f"{rules.OUTSIDE_PRODUCT_CHANGED}:{OTHER}" in result.findings


def test_new_product_must_be_unpriced_preorder_draft_with_approved_text():
    before = snapshot(catalog_row(VI))
    after = {**before, DE: catalog_row(DE)}
    bad = new_product(DE, status="publish", regular_price="99000", backorders="no",
                      description="<p>Vietnamese text copied by +</p>")
    result = rules.evaluate_readback(before, after, group_ids=[VI], canonical_sku=SKU,
                                     new_product=bad, expected_content=EXPECTED)
    for code in (rules.NOT_DRAFT, rules.PRICE_WRITTEN, rules.INVENTORY_NOT_PREORDER,
                 f"{rules.CONTENT_MISMATCH}:description"):
        assert code in result.findings


def test_new_member_without_shared_sku_fails():
    before = snapshot(catalog_row(VI))
    after = {**before, DE: catalog_row(DE, sku="")}
    result = rules.evaluate_readback(before, after, group_ids=[VI], canonical_sku=SKU,
                                     new_product=new_product(DE, sku=""), expected_content=EXPECTED)
    assert rules.SKU_NOT_SHARED in result.findings


def test_missing_or_extra_new_products_fail():
    before = snapshot(catalog_row(VI))
    after = {**before, DE: catalog_row(DE), 9999: catalog_row(9999, sku="")}
    result = rules.evaluate_readback(before, after, group_ids=[VI], canonical_sku=SKU,
                                     new_product=new_product(DE), expected_content=EXPECTED)
    assert f"{rules.UNEXPECTED_NEW_PRODUCT}:9999" in result.findings
    missing = rules.evaluate_readback(before, dict(before), group_ids=[VI], canonical_sku=SKU,
                                      new_product=None, expected_content=EXPECTED)
    assert rules.NEW_PRODUCT_MISSING in missing.findings


# --- concurrent owner activity during a batch -------------------------------------------

def test_owner_work_away_from_the_save_is_excused_but_reported():
    """2026-12-05: the owner published products while the batch ran."""
    before = snapshot(catalog_row(VI), catalog_row(OTHER, sku=""))
    after = copy.deepcopy(before)
    after[OTHER]["date_modified_gmt"] = "2026-12-05T16:15:11"
    after[5497] = catalog_row(5497, sku="", modified="2026-12-05T16:18:35")
    after[EN] = catalog_row(EN, modified="2026-12-05T16:13:40")
    excused = rules.concurrent_activity(before, after, group_ids=[VI], new_id=EN,
                                        save_time_gmt="2026-12-05T16:13:40")
    assert excused == [OTHER, 5497]
    result = rules.evaluate_readback(before, after, group_ids=[VI], canonical_sku=SKU,
                                     new_product=new_product(EN), expected_content=None, concurrent_ids=excused)
    assert result.passed, result.findings


def test_change_at_the_save_second_is_never_excused():
    before = snapshot(catalog_row(VI), catalog_row(OTHER, sku=""))
    after = copy.deepcopy(before)
    after[OTHER]["date_modified_gmt"] = "2026-12-05T16:13:41"
    assert rules.concurrent_activity(before, after, group_ids=[VI], new_id=EN,
                                     save_time_gmt="2026-12-05T16:13:40") == []


def test_group_members_are_never_excused():
    before = snapshot(catalog_row(VI))
    after = copy.deepcopy(before)
    after[VI]["stock_quantity"] = 5
    after[VI]["date_modified_gmt"] = "2026-12-05T18:00:00"
    excused = rules.concurrent_activity(before, after, group_ids=[VI], new_id=EN,
                                        save_time_gmt="2026-12-05T16:13:40")
    assert excused == []


# --- interrupted creation -----------------------------------------------------------------

def test_interrupted_book_creates_only_the_missing_language():
    """The pilot stopped after EN: resume must create DE only."""
    assert rules.plan_book(GROUP_VI_EN, vi_id=VI) == {"en": rules.DONE, "de": rules.CREATE}


def test_complete_group_creates_nothing():
    assert rules.plan_book({"vi": VI, "en": EN, "de": DE}, vi_id=VI) == {"en": rules.DONE, "de": rules.DONE}


def test_unlinked_leftover_holds_that_language():
    """A copy saved but not linked (cut-off save) is reconciled, never duplicated."""
    plan = rules.plan_book({"vi": VI, "en": None, "de": None}, vi_id=VI, unlinked_candidates={"de": [5450]})
    assert plan == {"en": rules.CREATE, "de": rules.HOLD}


def test_group_not_anchored_on_the_vi_draft_holds_everything():
    assert rules.plan_book({"vi": None, "en": EN, "de": None}, vi_id=VI) == {"en": rules.HOLD, "de": rules.HOLD}
