# TSYC end-to-end process audit (2026-12-25)

Scope: final read-only review of the Fahasa pre-order VI → EN/DE draft process before it becomes the
standard operating process. No product, Polylang link or Supabase row was written during this audit.
Branch `feat/multilingual-content-input` (clean, up to date with origin at 74f59ca).

## 1. Executive summary

The process works end to end and has produced verified three-language draft groups in two batches:
008 (5 books, since published by the owner) and 009 (4 books so far). The core safety logic is in the repo
and covered by tests: §6.3 authorization, catalog duplicate check, post-create verifier, "+" prefill and
read-back rules, and owner-published exclusion. The remaining gaps don't block draft creation:

- The snapshot / read-back runner for the "+" route exists only as a session scratch helper, not in Git.
- EN/DE copies carry no product attributes (author, translator, publisher).
- Supabase `woocommerce_language_products` has no EN/DE rows, and the batch 008/009 VI rows are missing too.

**Decision: READY_WITH_NONBLOCKING_WARNINGS.**

## 2. Verified production state (2026-12-25, read-only)

| Check | Result | Class |
|---|---|---|
| `preflight_pipeline.py` 1.1.0 | READY_FOR_BATCH (Woo remote state: 1 known OWNER_MODIFIED) | CONFIRMED_LIVE |
| `audit_pipeline_state.py` | PASS_WITH_WARNINGS (accepted warning classes only) | CONFIRMED_LOCAL |
| `audit_woo_remote_status.py --plan` | 211 records: 210 CONSISTENT, 1 OWNER_MODIFIED (FB-HIST-AUTOIMPORT-CAN-0010 #3772, open owner decision), 0 inconclusive, 0 recovery | CONFIRMED_LIVE |
| `audit_woo_translation_groups.py` | 2146 products (vi 896 / en 624 / de 626), 117 TSYC SKUs, 22 multi-row groups, 0 errors | CONFIRMED_LIVE |
| wp-admin Polylang columns (Browser 1, logged in) | 009-CAN-0001..0004: each member shows the other two, so 4 complete groups | CONFIRMED_LIVE |
| REST read of the 12 batch-009 drafts | all `draft`, regular/sale price empty, manage_stock true, qty 0, backorders yes, 1 image; VI 4 attributes, EN/DE 0 | CONFIRMED_LIVE |
| 009-CAN-0005 | SKU absent (any + trash); local NOT_CREATED, IMAGE_VALIDATED, VI/EN/DE APPROVED; dry run: next = readiness, no blocker | CONFIRMED_LIVE + LOCAL |
| Supabase `woocommerce_language_products` | 180 vi rows, 0 en/de; 0 rows for any 008/009 product | CONFIRMED_LOCAL |
| `latest_execution_report.json` | last written 2026-12-08 (batch 008 prep); does not describe 009 | STALE_EVIDENCE |
| batch 009 `checkpoints.jsonl` | CAN-0004 EN/DE `PASS` but no `BOOK_PASS` line; the links are now confirmed live (row above) | resolved by this audit |

Multilingual groups by SKU:

- **Complete drafts (4):** 009-0001 5637/5638/5639, 0002 5641/5642/5643, 0003 5645/5668/5669, 0004 5671/5672/5673.
- **Complete, owner-published (16):** 006-0001, 004-0001..0003, 008-0001..0005, and 7 historical FB trios. One of these, FB-HIST-AUTOIMPORT-CAN-0022, has a backorders drift on VI (`notify` vs `yes`), which belongs to the owner.
- **Partial (2, both owner-published, no action):** 004-0004 (VI #5400 + owner EN #5521, `OWNER_CONTENT_REPAIR_REQUIRED`) and FB-HIST-AUTOIMPORT-CAN-0002 (VI + EN).
- **Uncertain writes:** none.
- **Duplicate SKUs or identity conflicts:** none outside the intended shared group SKU.

## 3. Component audit

| Component | Status | Automated | Manual / gap |
|---|---|---|---|
| A. Discovery & eligibility | PASS | `discover_fahasa_new_books.py` 1.1.0 (72 h page cache), import, `run_batch` derivation, catalog check across all statuses + trash, REMOTE_REMOVED terminal, HOLD isolation per candidate | Default children listing is near exhaustion, so picking a new category is the owner's call. Series-only text stays a HOLD (correct). |
| B. Images & metadata | PASS | §14.8 Fahasa image gates, cover review, `record_contributor_roles.py` (incl. COMPILER) | Hi-res cover needed to read credits (known) |
| C. VI content | PASS | `run_content_editorial.py` (draft → ≤3 edits → gates), content guide, storefront gates | none blocking |
| C. EN/DE content | PASS | TRANSLATE `package-file` + `multilingual_consistency` + mixed-language gate; package SHA check before fill | none blocking |
| D. VI draft creation | PASS | §6.3 auto-dispatch, preorder inventory, post-create GET verifier | none |
| D. EN/DE "+" creation | WARNING | rules + read-back evaluator in `src/domain/wp_admin_plus_rules.py` (tested) | Driven by Claude in Chrome, so it needs the owner's `/chrome`. Snapshot/read-back runner is untracked (P1-1). |
| D. Polylang linking | PASS | native "+" creates the link; verified from all members in wp-admin | REST cannot read draft links (wp-admin only) |
| D. Product attributes | WARNING | VI attributes from roles | EN/DE get none from "+" (P1-2); the author appears only as an attribute by policy, so EN/DE pages show no author |
| D. Canonical SKU | PASS | shared group SKU, `SKU_LOST` / `SKU_NOT_SHARED` checks | WooCommerce "duplicated SKU" notice is cosmetic |
| D. Price/stock/owner edits | PASS | no price fields, refusal on priced/published VI, `concurrent_activity`, catalog diff | none |
| Supabase mappings | WARNING | VI writer exists (`backfill_language_product_mapping.py`) | No EN/DE writer; VI rows not run after 008/009 (P1-3). Not authoritative for links. |
| E. Reliability | PASS w/ warnings | writer lock, preflight, per-save checkpoint lines, no-blind-retry reconciliation (proved on 2026-12-21 resume) | Checkpoint lines written by the session helper; `BOOK_PASS` can be missed on interruption (template now says how to resume) |

Focused tests (26 files: "+" rules, queue, groups, mappings, payload, post-create, reconciliation,
catalog, §6.3, inventory, orchestrator, checkpoint, preflight, readiness, content/translation, remote
status/removal, image contract, discovery): **746 passed**.

## 4. Improvements

**P0 (before standard adoption).** None open. The template corrections below were the only P0 items, and they are applied in v1.1:

- Add the missing `prepare_multilingual_queue.py build` package step.
- Treat the batch folder `checkpoints.jsonl` as authoritative, and mark `latest_execution_report.json` stale when older.
- Give the exact per-book `run_batch` command.
- Add the missing `BOOK_PASS` step.
- Explain that `owner_modified_after_sync` after a "+" save is expected.
- Remove the misleading "attempt another safe attribute route" instruction.

**P1 (useful, not blocking draft creation)**

1. **Commit the "+" snapshot/read-back runner.** The minimum fix is to promote the scratch helper into `scripts/plus_readback.py`, with three subcommands:
   - `snapshot`: REST GET of the whole catalog.
   - `readback`: before/after snapshots plus a GET of the new product, then `evaluate_readback`, then a line appended to `<batch>/checkpoints.jsonl`.
   - `book-pass`: writes the BOOK_PASS line from the IDs read in wp-admin.

   The runner must stay GET-only and take the batch dir and product code as arguments (no hard-coded `FAHASA-2026-` prefix). Regression test: a fake reader proves that no non-GET call is made, and that a PASS/finding line is appended exactly once.
2. **EN/DE attributes.** Design a separately authorized, tested REST `{"attributes"}` update, limited to new EN/DE drafts in a verified group. First prove in a lab or on one owner-approved draft that the update does not change the sibling SKU or stock. Until then, report `ATTRIBUTES_MISSING_EN_DE` per book.
3. **Supabase language mapping.** Add an idempotent EN/DE writer, fed only from wp-admin-verified `BOOK_PASS` lines. Run the existing VI backfill for batches 008/009. Both are Supabase writes through repository scripts; the EN/DE writer needs code review first.
4. **Refresh `latest_execution_report.json`** automatically at batch end, or retire it in favour of the batch folder.

**P2 (optional)**

- Shorter Fahasa `networkidle` wait, after a parser-parity test.
- Mark `product_candidates.workflow_status` (stays `CONTENT_PENDING` on finished books) as unused, or derive it.
- Owner decision for #3772 and the 004-0004 / FB-HIST-0022 owner-side cleanups.

## 5. Standard workflow (per run)

1. Preflight (`READY_FOR_BATCH`), Git clean, newest batch folder + `checkpoints.jsonl` read.
2. Remote reconciliation (`audit_woo_remote_status.py --plan`, `audit_woo_translation_groups.py`).
3. Chrome: Browser 1 connected and logged in to wp-admin, otherwise stop with `WAITING_FOR_BROWSER_AUTH`.
4. Queue: unfinished books of the newest batch first, then prepared candidates, then bounded discovery (≤ 5 books, allowlist fixed).
5. Per book, serially:
   1. `run_batch --candidate-code X --max-candidates 1 --non-interactive` (VI draft under §6.3, post-create verified).
   2. `prepare_multilingual_queue.py build`.
   3. EN "+", then DE "+": snapshot, prefill check, SHA-checked fill, Save Draft, read-back, checkpoint line.
   4. wp-admin link check from all members, then `BOOK_PASS`.
6. Pipeline audit, `BATCH_CHECKPOINT.json`, refresh of `latest_execution_report.json`, final report.

## 6. Owner responsibilities

The owner keeps these steps:

- Supplier and availability confirmation.
- Selling prices.
- Stock when books arrive.
- Publishing.
- Category scope for new discovery.
- Running `/chrome` before a run.
- Decisions on #3772 and on owner-side repairs (004-0004 EN text, FB-HIST-0022 backorders).

## 7. Safety gates (unchanged)

The following gates stay exactly as they are:

- Draft only, never publish.
- No price fields.
- No inventory change on existing products.
- "+" refused on a priced or published VI product.
- Shared group SKU never cleared.
- Exact catalog check (all statuses and trash) before every create.
- REMOTE_REMOVED is never recreated.
- One writer.
- An uncertain save is reconciled, never retried.
- Any read-back finding stops the batch.
- An audit ERROR stops the batch.

## 8. Resume / recovery

1. Re-read the batch `checkpoints.jsonl`.
2. For the last attempted save without a `PASS` line, look up the SKU (any status and trash) and the catalog max ID against the last snapshot:
   - Copy found: read it back and checkpoint it.
   - Copy absent: redo only that language.
3. For a `PASS` without `BOOK_PASS`, re-read the links in wp-admin.
4. If the owner published or priced the VI product in the meantime, mark the book `OWNER_MANAGED_PUBLISHED` and leave it alone.

## 9. Next-batch command

The current resume point is 009-CAN-0005 (VI create, then EN/DE). After it, 4 slots are free for new discovery.

> Read `prompts/TSYC_NEXT_BATCH.md`, obey `CLAUDE.md` and standing authorization, reconcile the latest live state and the newest batch folder's `checkpoints.jsonl` (finish its unfinished books first), then run the next bounded batch of up to 5 new eligible books, completing and verifying VI/EN/DE native Polylang Drafts for each. Skip owner-published/removed/duplicate books. Never publish or write prices, never blindly retry, and provide the required final report.
