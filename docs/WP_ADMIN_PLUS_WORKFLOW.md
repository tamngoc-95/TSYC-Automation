# EN/DE drafts through the native wp-admin Polylang "+" editor

Owner authorization 2026-12-05: create the missing EN/DE **draft** translations of the 19 TSYC
Fahasa pre-order VI drafts through the native wp-admin "+" button, driven by Claude in Chrome.
No publishing, no prices, no change to existing products' business fields.
Rules in code: `src/domain/wp_admin_plus_rules.py`. Tests: `tests/test_wp_admin_plus_rules.py`.

## 1. Verified site behaviour (live, 2026-12-05)

| Observation | Evidence |
|---|---|
| "+" opens `post-new.php?from_post=<VI>&new_lang=<xx>` with `post_lang_choice=<xx>` and `post_tr_lang[*]` already holding the group | editor read, #5446 and #5447 |
| The editor pre-fills the VI **SKU**, the VI text, the thumbnail and the translated category. It sets manage stock off and stock 1, and copies no attributes and no `_tsyc_*` meta | editor read before fill |
| **A language group shares one `_sku`.** Saving a member writes its SKU onto every sibling | EN save with the SKU cleared emptied VI #5416's SKU in the same second |
| A REST `{"sku"}` update on VI propagates to linked siblings (raw meta copy, sibling `date_modified_gmt` unchanged) | restore on #5416 set #5446's SKU too |
| Keeping the pre-filled SKU gives the whole group the canonical SKU. WooCommerce shows "Invalid or duplicated SKU", but the stored result is the shared SKU | DE save #5447; the same pattern as the owner's 8 "+" trios of 2026-09-13/23 |
| A "+" save bumps `date_modified_gmt` on every existing sibling, and nothing else | before/after catalog snapshots |
| REST cannot show a draft's language or link. The authoritative link is the wp-admin product list's language columns (`pll_column_flag`, `pll_icon_edit` with `post=<id>`, `pll_icon_add`) | list read from each member |

Canonical identity rule (case A): **the VI product's SKU is the group SKU**. EN/DE carry it through
Polylang/theme sync, never by a TSYC write. TSYC records keep the VI Woo ID and VI SKU as canonical.
`audit_woo_translation_groups.py` reads such a trio as one group, and `audit_woo_remote_status.py`
stays CONSISTENT. `create_woocommerce_draft.py` still refuses a SKU held by several products, so no VI
draft can be re-created over a group.

## 2. Per-language steps

1. Read the group from the wp-admin drafts list. `plan_book`: DONE languages are skipped, and an unlinked
   look-alike copy means HOLD (reconcile first, never a second copy).
2. Whole-catalog snapshot (REST, read-only) immediately before the save:
   `scripts/plus_readback.py snapshot <batch>/snap_<suffix>_<lang>_before.json`.
3. Click the language's "+" on the VI row.
4. `check_editor_prefill` must return nothing: language, source, group, **SKU equal to the canonical
   VI SKU**, no price. Otherwise close the editor without saving.
5. Set only `EDITABLE_FIELDS`: title, description, short description (approved content, verbatim), and
   manage stock, stock 0, backorders yes. **Never touch the SKU**, prices or status.
6. Click Save Draft (never Publish).
7. Read back: `scripts/plus_readback.py readback ... --take-after` runs `evaluate_readback` over the
   before/after snapshots plus the new product and appends the line to `<batch>/checkpoints.jsonl`.
   After DE, read the language columns in the wp-admin list from every member and run
   `scripts/plus_readback.py book-pass` (`evaluate_book_group`: three distinct IDs, every member shows the
   same group, all draft, empty prices, shared canonical SKU, approved EN/DE text). The tool sends only GET requests; exit 2
   means the remote state is unknown.
8. Any finding stops the run. An uncertain save is never repeated: first look for the copy in wp-admin
   and REST.

## 3. Pilot #5416 (TSYC-FAHASA-2026-006-CAN-0001)

- 05:52 UTC: EN #5446 created with the SKU **cleared**. VI #5416 lost its SKU. Stopped (checkpoint
  `data/output/multilingual_pilot/20261205_plus_5416/CHECKPOINT.json`).
- 06:01: SKU restored on #5416 only, by one `PUT {"sku"}` after confirming no product (any status or
  trash) held it. #5446 received it through sync. No other field or product changed.
- 06:06: DE #5447 created with the SKU kept. **PASS**: three drafts with an empty price, stock 0,
  backorders yes, and approved EN/DE text. The link VI 5416 ↔ EN 5446 ↔ DE 5447 is shown from all three
  members. VI/EN changed only `date_modified_gmt`. Catalog 1988 → 1989, nothing else changed.

## 4. Not covered here

- EN/DE rows in `woocommerce_language_products`: there is no approved EN/DE writer yet. The VI row uses
  `backfill_language_product_mapping.py`.
- Attributes are not copied by "+". The existing EN/DE copies on the site have none either.
- Stock and price are not synchronised across the group (unchanged site architecture).

## 5. First batch closed (2026-12-08)

The owner published and priced all 19 VI books of the first batch on 2026-12-07, and also published
the four complete trios. Owner decision 2026-12-08: no missing translation is created for an
owner-published product. Those books are `OWNER_MANAGED_PUBLISHED`:

- `audit_woo_remote_status.py --apply` moved `internal_products.woocommerce_status` to `PUBLISHED` (local only).
- `multilingual_queue` holds any book whose status is `PUBLISHED`/`READY_TO_PUBLISH` as
  `OWNER_MANAGED_PUBLISHED`: no package, no operation, never re-queued.

Final groups: complete 5416/5446/5447, 5394/5496/5498, 5396/5500/5501, 5398/5502/5503. 004-0004
#5400 + owner EN #5521 (Vietnamese text, `OWNER_CONTENT_REPAIR_REQUIRED`), no DE. 14 VI-only.
Closure record: `data/output/multilingual_pilot/20261205_batch18/BATCH_CLOSURE.json`.

New books follow the same "+" steps right after their VI draft is created, before the owner prices it.
A "+" on a VI product that is published or priced is refused (`check_editor_prefill` PRICE_PRESENT,
and the owner-work rule).
