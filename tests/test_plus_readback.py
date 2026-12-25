"""Offline tests for scripts/plus_readback.py and the group rules it uses.

No network: every WooCommerce read goes through a fake GET. The scenarios mirror
the verified batch 009 shape (VI draft + EN/DE "+" copies sharing the VI SKU).
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import plus_readback as pr  # noqa: E402
from src.domain import wp_admin_plus_rules as rules  # noqa: E402

SKU = "TSYC-FAHASA-2026-099-CAN-0001"
CODE = SKU
VI, EN, DE, OTHER = 9001, 9002, 9003, 7000
SAVE = "2026-12-21T12:45:24"
EARLIER = "2026-12-21T12:42:36"
FIXED_NOW = datetime(2026, 12, 25, 4, 0, tzinfo=timezone.utc)
CONTENT = {
    "en": {"name": "The Little Book", "description": "<p>A gentle story.</p>", "short_description": "<p>Short.</p>"},
    "de": {"name": "Das kleine Buch", "description": "<p>Eine Geschichte.</p>", "short_description": "<p>Kurz.</p>"},
}
LEGACY_READBACK_KEYS = ["at_gmt", "product_code", "lang", "group_before", "new_id", "save_time_gmt",
                        "concurrent_excused", "catalog_count", "findings", "result"]


def row(pid, *, sku=SKU, status="draft", modified=EARLIER, price=""):
    return {"id": pid, "sku": sku, "status": status, "type": "simple", "date_modified_gmt": modified,
            "regular_price": price, "sale_price": "", "price": price, "manage_stock": True,
            "stock_quantity": 0, "backorders": "yes", "parent_id": 0, "stock_status": "onbackorder"}


def new_copy(pid, lang, **overrides):
    product = {**row(pid, modified=SAVE), **{k: CONTENT[lang][k] for k in CONTENT[lang]}}
    product.update(overrides)
    return product


def package():
    return {"evidence": {"vi_create_snapshot": {"sku": SKU}},
            "languages": {lang: {"request_body": {"content": CONTENT[lang]}} for lang in CONTENT}}


class FakeResponse:
    def __init__(self, status, body, pages=1):
        self.status_code = status
        self._body = body
        self.headers = {"X-WP-TotalPages": str(pages)}

    def json(self):
        return self._body


class FakeGet:
    """Records every call. Routes: products (list), products/<id> (one)."""

    def __init__(self, products=None, catalog=None, fail=False):
        self.products = products or {}
        self.catalog = catalog or {"any": [], "trash": []}
        self.fail = fail
        self.calls = []

    def __call__(self, url, **kwargs):
        self.calls.append((url, kwargs.get("params")))
        if self.fail:
            raise ConnectionError("down")
        path = url.split("/wc/v3/", 1)[1]
        if path == "products":
            params = kwargs["params"]
            if "search" in params:
                return FakeResponse(200, [])
            pages = self.catalog[params["status"]]
            page = int(params["page"])
            return FakeResponse(200, pages[page - 1] if page <= len(pages) else [], pages=len(pages))
        pid = int(path.split("/")[1])
        if pid in self.products:
            return FakeResponse(200, self.products[pid])
        return FakeResponse(404, {"code": "woocommerce_rest_product_invalid_id"})


ENV = {"WOOCOMMERCE_URL": "https://shop.test", "WOOCOMMERCE_CONSUMER_KEY": "ck_test",
       "WOOCOMMERCE_CONSUMER_SECRET": "cs_test"}


def reader(fake):
    return pr.build_reader(ENV, http_get=fake)


def links_trio():
    return {VI: {"vi": "SELF", "en": str(EN), "de": str(DE)},
            EN: {"vi": str(VI), "en": "SELF", "de": str(DE)},
            DE: {"vi": str(VI), "en": str(EN), "de": "SELF"}}


def catalog_trio(**overrides):
    rows = {VI: {**row(VI), "name": "Cuốn sách nhỏ"}, EN: {**row(EN), **CONTENT["en"]}, DE: {**row(DE), **CONTENT["de"]}}
    for pid, changes in overrides.items():
        rows[int(pid)].update(changes)
    return rows


# --------------------------------------------------------------------------- group / links (book-pass)

def test_complete_trio_passes_with_three_distinct_ids():
    group, findings = rules.evaluate_book_group(links_trio(), catalog_trio(), vi_id=VI, canonical_sku=SKU)
    assert group == {"vi": VI, "en": EN, "de": DE}
    assert findings == []
    assert rules.book_result(findings) == rules.BOOK_PASS


def test_link_mismatch_when_a_member_points_to_another_translation():
    links = links_trio()
    links[EN] = {"vi": str(VI), "en": "SELF", "de": "9999"}
    _, findings = rules.evaluate_book_group(links, catalog_trio(), vi_id=VI, canonical_sku=SKU)
    assert f"{rules.LINK_MISMATCH}:{EN}" in findings
    assert rules.book_result(findings) == rules.BOOK_FAIL


def test_member_whose_row_was_not_read_is_not_assumed_linked():
    links = links_trio()
    del links[DE]
    _, findings = rules.evaluate_book_group(links, catalog_trio(), vi_id=VI, canonical_sku=SKU)
    assert findings == [f"{rules.LINK_NOT_READ}:{DE}"]
    assert rules.book_result(findings) == rules.BOOK_FAIL


def test_missing_vi_row_fails_closed():
    links = links_trio()
    del links[VI]
    _, findings = rules.evaluate_book_group(links, catalog_trio(), vi_id=VI, canonical_sku=SKU)
    assert findings == [f"{rules.GROUP_SOURCE_MISSING}:{VI}"]


def test_partial_group_is_reported_partial_not_pass():
    links = {VI: {"vi": "SELF", "en": str(EN), "de": "ADD"}, EN: {"vi": str(VI), "en": "SELF", "de": "ADD"}}
    group, findings = rules.evaluate_book_group(links, catalog_trio(), vi_id=VI, canonical_sku=SKU)
    assert group == {"vi": VI, "en": EN, "de": None}
    assert findings == [f"{rules.GROUP_INCOMPLETE}:de"]
    assert rules.book_result(findings) == rules.BOOK_PARTIAL


def test_vi_only_group_lists_both_missing_languages():
    _, findings = rules.evaluate_book_group({VI: {"vi": "SELF", "en": "ADD", "de": "ADD"}}, catalog_trio(),
                                            vi_id=VI, canonical_sku=SKU)
    assert findings == [f"{rules.GROUP_INCOMPLETE}:en", f"{rules.GROUP_INCOMPLETE}:de"]
    assert rules.book_result(findings) == rules.BOOK_PARTIAL


def test_same_id_in_two_languages_is_rejected():
    links = {VI: {"vi": "SELF", "en": str(EN), "de": str(EN)}, EN: {"vi": str(VI), "en": "SELF", "de": str(EN)}}
    _, findings = rules.evaluate_book_group(links, catalog_trio(), vi_id=VI, canonical_sku=SKU)
    assert rules.GROUP_IDS_NOT_DISTINCT in findings


@pytest.mark.parametrize("changes, expected", [
    ({"status": "publish"}, rules.NOT_DRAFT),
    ({"regular_price": "120000"}, rules.PRICE_WRITTEN),
    ({"sale_price": "99000"}, rules.PRICE_WRITTEN),
    ({"sku": ""}, rules.SKU_LOST),
    ({"sku": "TSYC-OTHER"}, rules.SKU_NOT_SHARED),
])
def test_group_member_state_is_checked(changes, expected):
    _, findings = rules.evaluate_book_group(links_trio(), catalog_trio(**{str(DE): changes}),
                                            vi_id=VI, canonical_sku=SKU)
    assert findings == [f"{expected}:{DE}"]


def test_approved_content_of_finished_group_passes_despite_editor_rewrapping():
    catalog = catalog_trio(**{str(EN): {"description": "<p>A gentle\n story.</p>\n"}})
    _, findings = rules.evaluate_book_group(links_trio(), catalog, vi_id=VI, canonical_sku=SKU,
                                            expected_content=CONTENT)
    assert findings == []


@pytest.mark.parametrize("lang, pid, field", [
    ("en", EN, "name"), ("de", DE, "description"), ("de", DE, "short_description"),
])
def test_finished_group_with_unapproved_text_fails(lang, pid, field):
    catalog = catalog_trio(**{str(pid): {field: "Vietnamese text left from the + prefill"}})
    _, findings = rules.evaluate_book_group(links_trio(), catalog, vi_id=VI, canonical_sku=SKU,
                                            expected_content=CONTENT)
    assert findings == [f"{rules.CONTENT_MISMATCH}:{lang}:{field}"]
    assert rules.book_result(findings) == rules.BOOK_FAIL


def test_content_of_missing_language_is_not_double_reported():
    links = {VI: {"vi": "SELF", "en": str(EN), "de": "ADD"}, EN: {"vi": str(VI), "en": "SELF", "de": "ADD"}}
    _, findings = rules.evaluate_book_group(links, catalog_trio(), vi_id=VI, canonical_sku=SKU,
                                            expected_content=CONTENT)
    assert findings == [f"{rules.GROUP_INCOMPLETE}:de"]


def test_group_member_gone_from_rest():
    catalog = catalog_trio()
    del catalog[EN]
    _, findings = rules.evaluate_book_group(links_trio(), catalog, vi_id=VI, canonical_sku=SKU)
    assert findings == [f"{rules.PRODUCT_GONE}:{EN}"]


# --------------------------------------------------------------------------- one "+" save (readback)

def snapshots(after_overrides=None, extra_after=None):
    before = {VI: row(VI), OTHER: row(OTHER, sku="TSYC-OTHER", status="publish", price="50000")}
    after = {VI: row(VI, modified=SAVE), OTHER: dict(before[OTHER]), EN: row(EN, modified=SAVE)}
    for pid, changes in (after_overrides or {}).items():
        after[pid].update(changes)
    after.update(extra_after or {})
    return before, after


def run_readback(before, after, new_product, *, new_id=EN, lang="en", group=(VI,)):
    fake = FakeGet(products={new_id: new_product} if new_product else {})
    line = pr.readback_line(reader(fake), before=before, after=after, product_code=CODE, lang=lang,
                            new_id=new_id, group_ids=list(group), package=package(), now=lambda: FIXED_NOW)
    return line, fake


def test_clean_save_passes_and_keeps_the_legacy_line_format():
    before, after = snapshots()
    line, _ = run_readback(before, after, new_copy(EN, "en"))
    assert line["result"] == "PASS", line["findings"]
    assert list(line) == LEGACY_READBACK_KEYS
    assert line["new_id"] == EN and line["group_before"] == [VI]
    assert line["save_time_gmt"] == SAVE  # taken from the new product, as step.py did
    assert line["catalog_count"] == 3


def test_de_save_with_two_existing_members():
    before = {VI: row(VI), EN: row(EN)}
    after = {VI: row(VI, modified=SAVE), EN: row(EN, modified=SAVE), DE: row(DE, modified=SAVE)}
    line, _ = run_readback(before, after, new_copy(DE, "de"), new_id=DE, lang="de", group=(VI, EN))
    assert line["result"] == "PASS", line["findings"]


def test_unexpected_existing_product_change_is_detected():
    before, after = snapshots({OTHER: {"regular_price": "1", "date_modified_gmt": SAVE}})
    line, _ = run_readback(before, after, new_copy(EN, "en"))
    assert f"{rules.OUTSIDE_PRODUCT_CHANGED}:{OTHER}" in line["findings"]
    assert line["result"] == "FAIL"


def test_owner_edit_far_from_the_save_is_excused_and_reported():
    before, after = snapshots({OTHER: {"regular_price": "1", "date_modified_gmt": "2026-12-21T09:00:00"}})
    line, _ = run_readback(before, after, new_copy(EN, "en"))
    assert line["result"] == "PASS"
    assert line["concurrent_excused"] == [OTHER]


def test_sibling_field_change_other_than_modified_date_fails():
    before, after = snapshots({VI: {"stock_quantity": 5}})
    line, _ = run_readback(before, after, new_copy(EN, "en"))
    assert f"{rules.UNEXPECTED_FIELD_CHANGE}:{VI}:stock_quantity" in line["findings"]


def test_canonical_sku_lost_on_vi_is_detected():
    # The 2026-12-05 #5416 incident: an EN save with a cleared SKU emptied VI's SKU.
    before, after = snapshots({VI: {"sku": ""}, EN: {"sku": ""}})
    line, _ = run_readback(before, after, new_copy(EN, "en", sku=""))
    assert f"{rules.SKU_LOST}:{VI}" in line["findings"]


def test_new_copy_with_a_different_sku_is_not_shared():
    before, after = snapshots({EN: {"sku": "TSYC-NEW"}})
    line, _ = run_readback(before, after, new_copy(EN, "en", sku="TSYC-NEW"))
    assert rules.SKU_NOT_SHARED in line["findings"]


@pytest.mark.parametrize("overrides, expected", [
    ({"status": "publish"}, rules.NOT_DRAFT),
    ({"regular_price": "120000"}, rules.PRICE_WRITTEN),
    ({"stock_quantity": 1}, rules.INVENTORY_NOT_PREORDER),
    ({"name": "Wrong title"}, f"{rules.CONTENT_MISMATCH}:name"),
])
def test_new_copy_state_is_checked(overrides, expected):
    before, after = snapshots()
    line, _ = run_readback(before, after, new_copy(EN, "en", **overrides))
    assert expected in line["findings"]


def test_new_copy_not_found_is_missing_not_a_crash():
    before, after = snapshots()
    line, _ = run_readback(before, after, None)
    assert rules.NEW_PRODUCT_MISSING in line["findings"]
    assert f"{rules.UNEXPECTED_NEW_PRODUCT}:{EN}" in line["findings"]


def test_second_new_product_is_flagged():
    before, after = snapshots(extra_after={9050: row(9050, modified=SAVE)})
    line, _ = run_readback(before, after, new_copy(EN, "en"))
    assert f"{rules.UNEXPECTED_NEW_PRODUCT}:9050" in line["findings"]


def test_vanished_product_is_flagged():
    before, after = snapshots()
    del after[OTHER]
    line, _ = run_readback(before, after, new_copy(EN, "en"))
    assert f"{rules.PRODUCT_GONE}:{OTHER}" in line["findings"]


# --------------------------------------------------------------------------- snapshots and read-only

def test_snapshot_reads_any_and_trash_pages_and_dedupes():
    fake = FakeGet(catalog={"any": [[row(1), row(2)], [row(3)]], "trash": [[row(4), row(2)]]})
    snap = pr.take_snapshot(reader(fake), now=lambda: FIXED_NOW)
    assert sorted(p["id"] for p in snap["products"]) == [1, 2, 3, 4]
    assert snap["taken_at_gmt"] == FIXED_NOW.isoformat()
    statuses = [c[1]["status"] for c in fake.calls]
    assert statuses == ["any", "any", "trash"]


def test_snapshot_read_failure_raises_unknown_state():
    with pytest.raises(pr.RemoteReadError):
        pr.take_snapshot(reader(FakeGet(fail=True)))


def test_tool_only_sends_get_requests():
    source = (ROOT / "scripts" / "plus_readback.py").read_text(encoding="utf-8")
    assert not re.search(r"requests\.(post|put|patch|delete|request)\b", source)
    assert not re.search(r"\.(post|put|patch|delete)\(", source)
    assert "http_get: Callable[..., Any] = requests.get" in source


def test_missing_configuration_is_refused_without_printing_values():
    with pytest.raises(SystemExit) as error:
        pr.build_reader({"WOOCOMMERCE_URL": "https://shop.test"})
    assert "ck_" not in str(error.value)


def test_code_suffix_matches_batch_snapshot_naming():
    assert pr.code_suffix("TSYC-FAHASA-2026-009-CAN-0004") == "009-CAN-0004"
    assert pr.code_suffix("TSYC-FB-HIST-2026-002-CAN-0006") == "002-CAN-0006"


def test_diff_lists_changed_new_and_gone():
    before = {1: row(1), 2: row(2)}
    after = {1: row(1, modified=SAVE), 3: row(3)}
    changes = {c["id"]: c["change"] for c in pr.diff_snapshots(before, after)}
    assert changes == {1: ["date_modified_gmt"], 2: "GONE", 3: "NEW"}


# --------------------------------------------------------------------------- CLI end to end (tmp batch dir)

def write_batch(tmp_path, before, after_rows=None):
    batch = tmp_path / "batch"
    batch.mkdir()
    pkg_dir = tmp_path / "packages"
    pkg_dir.mkdir()
    (pkg_dir / f"{CODE}.json").write_text(json.dumps(package()), encoding="utf-8")
    pr.write_snapshot(batch / "snap_099-CAN-0001_en_before.json",
                      {"taken_at_gmt": "t", "products": list(before.values())})
    if after_rows is not None:
        pr.write_snapshot(batch / "snap_099-CAN-0001_en_after.json",
                          {"taken_at_gmt": "t", "products": list(after_rows.values())})
    return batch, pkg_dir


def checkpoint_lines(batch):
    path = batch / "checkpoints.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def test_cli_readback_takes_after_snapshot_appends_one_line_and_next_snapshot(tmp_path):
    before, after = snapshots()
    batch, pkg_dir = write_batch(tmp_path, before)
    fake = FakeGet(products={EN: new_copy(EN, "en")}, catalog={"any": [list(after.values())], "trash": [[]]})
    code = pr.run(["readback", "--batch-dir", str(batch), "--product-code", CODE, "--lang", "en",
                   "--new-id", str(EN), "--group", str(VI), "--package-dir", str(pkg_dir), "--take-after",
                   "--next-snapshot", "snap_099-CAN-0001_de_before.json"], env=ENV, http_get=fake)
    assert code == pr.EXIT_PASS
    lines = checkpoint_lines(batch)
    assert len(lines) == 1 and lines[0]["result"] == "PASS"
    assert (batch / "snap_099-CAN-0001_en_after.json").exists()
    assert (batch / "snap_099-CAN-0001_de_before.json").exists()


def test_cli_readback_with_findings_exits_1_and_skips_next_snapshot(tmp_path):
    before, after = snapshots({OTHER: {"regular_price": "1", "date_modified_gmt": SAVE}})
    batch, pkg_dir = write_batch(tmp_path, before, after)
    fake = FakeGet(products={EN: new_copy(EN, "en")})
    code = pr.run(["readback", "--batch-dir", str(batch), "--product-code", CODE, "--lang", "en",
                   "--new-id", str(EN), "--group", str(VI), "--package-dir", str(pkg_dir),
                   "--next-snapshot", "snap_099-CAN-0001_de_before.json"], env=ENV, http_get=fake)
    assert code == pr.EXIT_FINDINGS
    assert checkpoint_lines(batch)[0]["result"] == "FAIL"
    assert not (batch / "snap_099-CAN-0001_de_before.json").exists()


def test_cli_read_failure_exits_2_and_writes_no_checkpoint(tmp_path):
    before, after = snapshots()
    batch, pkg_dir = write_batch(tmp_path, before, after)
    code = pr.run(["readback", "--batch-dir", str(batch), "--product-code", CODE, "--lang", "en",
                   "--new-id", str(EN), "--group", str(VI), "--package-dir", str(pkg_dir)],
                  env=ENV, http_get=FakeGet(fail=True))
    assert code == pr.EXIT_READ_FAILED
    assert checkpoint_lines(batch) == []


def test_cli_book_pass_appends_legacy_book_line(tmp_path):
    batch, pkg_dir = write_batch(tmp_path, {VI: row(VI)})
    links = {str(k): v for k, v in links_trio().items()}
    fake = FakeGet(products=catalog_trio())
    code = pr.run(["book-pass", "--batch-dir", str(batch), "--product-code", CODE, "--vi-id", str(VI),
                   "--links-json", json.dumps(links), "--package-dir", str(pkg_dir)], env=ENV, http_get=fake)
    assert code == pr.EXIT_PASS
    line = checkpoint_lines(batch)[0]
    assert line["result"] == rules.BOOK_PASS
    assert line["group"] == {"vi": VI, "en": EN, "de": DE}
    assert line["links"] == pr.LINKS_NOTE
    assert {"book", "group", "links", "result"} <= set(line)


def test_cli_book_pass_checks_approved_package_content(tmp_path):
    batch, pkg_dir = write_batch(tmp_path, {VI: row(VI)})
    links = {str(k): v for k, v in links_trio().items()}
    fake = FakeGet(products=catalog_trio(**{str(DE): {"name": "Cuốn sách nhỏ"}}))
    code = pr.run(["book-pass", "--batch-dir", str(batch), "--product-code", CODE, "--vi-id", str(VI),
                   "--links-json", json.dumps(links), "--package-dir", str(pkg_dir)], env=ENV, http_get=fake)
    assert code == pr.EXIT_FINDINGS
    line = checkpoint_lines(batch)[0]
    assert line["result"] == rules.BOOK_FAIL
    assert line["findings"] == [f"{rules.CONTENT_MISMATCH}:de:name"]


def test_tool_has_no_hardcoded_runtime_values():
    source = (ROOT / "scripts" / "plus_readback.py").read_text(encoding="utf-8")
    for needle in ("Browser 1", "TAM-VO", "scratchpad", "C:/Users", "20261214_batch", "multilingual_queue/2026"):
        assert needle not in source


def test_cli_book_pass_partial_group_exits_1(tmp_path):
    batch, pkg_dir = write_batch(tmp_path, {VI: row(VI)})
    links = {str(VI): {"vi": "SELF", "en": str(EN), "de": "ADD"}, str(EN): {"vi": str(VI), "en": "SELF", "de": "ADD"}}
    code = pr.run(["book-pass", "--batch-dir", str(batch), "--product-code", CODE, "--vi-id", str(VI),
                   "--links-json", json.dumps(links), "--package-dir", str(pkg_dir)],
                  env=ENV, http_get=FakeGet(products=catalog_trio()))
    assert code == pr.EXIT_FINDINGS
    assert checkpoint_lines(batch)[0]["result"] == rules.BOOK_PARTIAL
