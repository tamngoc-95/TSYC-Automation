# EN/DE draft queue for the 19 Fahasa pre-order VI drafts (prepared 2026-12-04, offline)

Status: **prepared and dry-run verified offline. Not executed.** The website was unreachable for the owner,
so nothing was read from or written to WooCommerce, WordPress or Polylang. Supabase was read (SELECT only)
and nothing was written to it. Live state is **not** assumed: every book still needs the remote recheck
below before its first write.

## 1. Tool

`scripts/prepare_multilingual_queue.py` (logic in `src/domain/multilingual_queue.py`, tests in
`tests/test_multilingual_queue.py`). It reuses the production pieces unchanged: `translation_book_input`
(loader), `create_woocommerce_draft.render_content` (renderer), `multilingual_adapter` (text payload and
attribute labels), `polylang_bridge_writer.CreateRequest` (request body), `translation_create_state`
(request IDs and checkpoint), `translation_rules` and `multilingual_consistency` (content gates).

```
.venv/Scripts/python.exe scripts/prepare_multilingual_queue.py build \
    --allowlist data/output/multilingual_queue/allowlist_19.txt --max-books 19 \
    --pilot TSYC-FAHASA-2026-006-CAN-0001
.venv/Scripts/python.exe scripts/prepare_multilingual_queue.py verify \
    --manifest data/output/multilingual_queue/<run>/queue_manifest.json [--remote]
```

- `build` needs an exact allowlist and `--max-books` (hard cap 25). It writes `queue_manifest.json`,
  `packages/<product_code>.json` (the exact bridge request bodies) and `report.md` under the gitignored
  `data/output/multilingual_queue/<run>/`.
- `verify` is the dry run. It re-reads the records, rebuilds every package, and reports drift against the
  manifest. It also checks the checkpoint state and the writer lock, and proves that the bridge writer
  still refuses the production host. It sends nothing. Exit codes: 0 consistent, 1 drift or remote finding,
  2 read failure, 3 bad arguments.
- `verify --remote` is for when the site is reachable again. It sends read-only GETs: each VI draft by ID
  with `context=edit`, and each SKU with status `any` and `trash`. Each draft is compared with its recorded
  baseline: draft, no price, pre-order shape, SKU, ownership meta, and `date_modified_gmt` unchanged.
- The authorization ID in each body is a placeholder. The bridge leaves it out of its request
  fingerprint (`tsyc_bridge_fingerprint`), so a body prepared now replays identically once it is stamped.
- Runner checkpoint for this queue: `data/processed/multilingual_queue/translation_checkpoint.json`
  (absent today, so no operation has ever started).

## 2. Result, run `20261204T054425Z`

19 books inspected, all 19 `READY_PENDING_REMOTE_RECHECK`. 0 held for identity, image, content, mapping
or recovery. 38 production writes queued (EN and DE per book), all gated.

Every book has all of the following:
- `IDENTITY_VERIFIED`, `SINGLE_BOOK` and a Fahasa pre-order candidate.
- Exactly one selected main image: `VALIDATED`, publish-eligible and `SUPPLIER_APPROVED`.
- VI/EN/DE `APPROVED` and final, with each translation approved after VI.
- The production loader reports `READY`. EN and DE translation gates pass, and cross-language consistency passes.
- No stored mapping row and no EN/DE Woo ID.
- No checkpoint operation.

The pilot's rebuilt EN/DE bodies are identical to the 2026-11-27 pilot pack (`expected_translations.json`),
with the same content IDs.

| Batch | Book (TSYC-FAHASA-2026-) | VI draft | Image rows | Catalog check | Warnings |
|---|---|---|---|---|---|
| PILOT | 006-CAN-0001 | #5416 | 2 | not stored | roles not recorded |
| BATCH_1 | 004-CAN-0001 | #5394 | 1 | not stored | status-sync read-back, roles not recorded |
| BATCH_1 | 004-CAN-0002 | #5396 | 2 | not stored | status-sync read-back |
| BATCH_1 | 004-CAN-0003 | #5398 | 2 | not stored | status-sync read-back, roles not recorded |
| BATCH_1 | 004-CAN-0004 | #5400 | 2 | not stored | status-sync read-back |
| BATCH_1 | 004-CAN-0005 | #5402 | 1 | not stored | status-sync read-back |
| BATCH_2 | 005-CAN-0002 | #5404 | 2 | not stored | status-sync read-back, roles not recorded |
| BATCH_2 | 005-CAN-0003 | #5406 | 2 | not stored | status-sync read-back, roles not recorded |
| BATCH_2 | 005-CAN-0004 | #5408 | 2 | not stored | status-sync read-back |
| BATCH_2 | 006-CAN-0002 | #5422 | 2 | stored | roles not recorded |
| BATCH_2 | 006-CAN-0003 | #5424 | 2 | stored | roles not recorded |
| BATCH_2 | 006-CAN-0004 | #5418 | 2 | not stored | - |
| BATCH_2 | 006-CAN-0005 | #5420 | 2 | not stored | - |
| BATCH_2 | 007-CAN-0001 | #5435 | 2 | stored | - |
| BATCH_2 | 007-CAN-0002 | #5439 | 2 | stored | - |
| BATCH_2 | 007-CAN-0004 | #5437 | 2 | stored | roles not recorded |
| BATCH_3 | 007-CAN-0005 | #5441 | 2 | stored | roles not recorded |
| BATCH_3 | 007-CAN-0006 | #5431 | 7 | not stored | - |
| BATCH_3 | 007-CAN-0007 | #5433 | 2 | not stored | - |

What the warnings mean:

- **Status-sync read-back (8 books, 004/005).** These were created by creator 1.5.0, before the post-create
  verifier existed. The evidence is instead the status sync's stored GET from 2026-11-23: same ID and SKU,
  draft, no price, pre-order shape, and the modified time equal to the create response. The queue accepts
  that GET only when all of these match. Any difference holds the book as `REMOTE_RECOVERY_REQUIRED`.
- **Roles not recorded.** Only the plain author field is stored. The bridge copies the VI draft's
  attributes as they are and localizes only the labels. Nothing is invented.

## 3. Findings to settle before the first write

1. **The catalog identity check is not stored for 13 of 19 books.** `create_woocommerce_draft.py` refuses
   to create unless the check returns `NEW_CONFIRMED`, but it stores only a blocking result. The 6 books
   that went through `resolve_catalog_duplicate_review.py` carry a stored `NEW_CONFIRMED`.
   `product_workflow.classify` (A14) therefore reports `CATALOG_CHECK_MISSING` for the other 13. Re-running
   the check now cannot help, because the book's own VI draft makes it `EXISTING_PRODUCT`. Decision needed
   at authorization B: accept the creator's enforced check at VI create time (creator 1.5.0/1.6.0) as the
   A14 evidence. The alternative is to build a self-excluding re-check first. A forward fix, storing
   `NEW_CONFIRMED` at create time, is a small creator change that has not been made.
2. **No VI mapping row is stored for any of the 19.** The backfill (1 row per book) runs after the remote
   recheck: `backfill_language_product_mapping.py --group recorded`.

## 4. Exact operations per book (in order)

1. `REMOTE_RECHECK_VI` (read): GET with `context=edit`. Must show draft, empty prices, stock 0, backorders
   `yes`, the SKU, the ownership meta, and `date_modified_gmt` equal to the baseline.
2. `REMOTE_RECHECK_SKU` (read): SKU with status `any` and `trash`. Must return exactly the VI draft.
3. `REMOTE_RECHECK_GROUP` (read): `tsyc/v1/translations/{vi}` must be vi only and consistent. This needs the
   bridge's read route.
4. `CATALOG_FINGERPRINT` (read): a whole-catalog snapshot right before the batch's first write (A11).
5. `CATALOG_CHECK_EVIDENCE` (decision, 13 books): see section 3.
6. `VI_MAPPING_BACKFILL` (Supabase write): 1 row.
7. `CREATE_LINK_EN`, then `CREATE_LINK_DE` (production writes): one `POST tsyc/v1/translations` each, one
   language at a time, with the request IDs in the package. Gates: Gate A on a site copy, the bridge's
   production pilot mode, and owner authorization B. An uncertain answer stops the book for
   reconciliation by request ID. There is no retry.
8. `READ_BACK_TRIO` and `CATALOG_COMPARE` (reads): A05–A10, A15 and A11, as in
   `MULTILINGUAL_PRODUCTION_PILOT.md` section 5.
9. `RECORD_EN_DE_MAPPING` (Supabase write): the runner's proposed rows, through a separately authorized writer.

Never sent: any price, SKU, stock value or publish status on a copy, and any write to the VI draft or any
other product.

## 5. What already exists for safe execution, and what does not

The existing runner, writer and bridge already cover these execution properties:

| Need | Where it is handled |
|---|---|
| Resume from checkpoint | The runner, through the `translation_create_state` atomic checkpoint, written before the request |
| Remote recheck before write | The bridge revalidates the source and baseline at insert and again before the link; the queue's `--remote` recheck runs before the batch |
| Duplicate prevention | Stable request IDs, the bridge's lookup by request ID, the "already linked or claimed" refusal, and the SKU recheck |
| Single production writer | `writer_lock` (the dry run reports its state) |
| Candidate-level isolation | The runner isolates languages and books, except that a side effect stops the whole book |
| Exact language mapping | The bridge reads the link back from both sides; the runner proposes rows |
| Partial group recovery | `WAITING_FOR_UNRECONCILED_LANGUAGE` and reconcile by request ID (lab A13) |
| Idempotency | Repeating a run sends nothing (lab A12, T07) |

The batch driver is **not** built yet. Following `MULTILINGUAL_PRODUCTION_PILOT.md`, the bridge stage
goes into `run_batch.py` only after the pilot has proven it. The production route also stays disabled:
the bridge and the writer both refuse the production host, and this work did not change either.

## 6. Minimum once WordPress is available

1. Run `verify --remote` against the newest manifest. It should exit 0, with no owner edits, prices or copies.
2. The pilot path is unchanged: authorization A (All-in-One WP Migration export, then Gate A on a local
   copy for #5416). After that come the reviewed production pilot mode and authorization B. Authorization
   B should also settle section 3, item 1.
