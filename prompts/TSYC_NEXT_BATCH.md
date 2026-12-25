# TSYC — Standard Autonomous Next-Batch Runner

- **Version:** 1.3 (2026-12-25: §2.1 permission preflight and minimal browser interactions, `--max-books 1`, backorders radio; 1.2: corrections from `docs/TSYC_PROCESS_AUDIT_20261225.md`; read-back tool `scripts/plus_readback.py`)
- **Purpose:** Reusable Claude Code instructions for the next bounded Tiệm Sách Yêu Con (TSYC) Fahasa / approved-source preorder product batch.
- **Batch target:** Up to 5 newly eligible books, each prepared as VI + EN + DE linked WooCommerce Drafts.
- **Owner retains:** Supplier/availability approval, pricing, stock management when books arrive, and publishing.

> **Authority:** This file is an execution template, **not** a new permission grant. `CLAUDE.md`, `CLAUDE_AUTOMATION.md`, documented source/image permissions, existing WooCommerce draft authorization, and applicable multilingual-production gates take precedence. Do not silently relax a mandatory gate.

## 0. Mandatory operating principles

- **Resume first; discover second.** Read the latest real execution report, checkpoint, Git state, and actual WooCommerce/Polylang state. Never assume a screenshot, local approval, or an earlier checkpoint proves a live write succeeded.
- **Single production writer.** Detect live writers or background processes before starting. Never launch competing WooCommerce writers or simultaneous wp-admin editing flows.
- **No repeat of finished work.** Skip completed books, owner-published/owner-maintained books, intentionally removed books, prior terminal candidates, and existing translations. Preserve the audit trail and skip reasons. Never recreate an owner-removed (`REMOTE_REMOVED`) product.
- **No automatic publishing or price writes.** All newly created products are Drafts with no selling prices. Preserve existing-product business fields (price, stock, SKU, categories, attributes, content, status) except for explicitly authorized, verified operations on the newly created translation drafts and unavoidable, verified platform bookkeeping. Do not redesign stock/backorder synchronization.
- **Evidence-first content.** Use verified identity, edition, sellable unit, source provenance and approved image rights. Read `docs/content_style/TSYC_CONTENT_GUIDE.md` and the relevant approved examples under `docs/content_style/examples/` before preparing, checking or approving VI/EN/DE content. Reuse existing approved packages. Never invent ISBNs, story details, contributor roles, dimensions or edition facts.
- **Candidate-level failures isolate; systemic integrity failures stop.** A held/duplicate/ineligible book should not block unrelated books. If a browser or Woo write is uncertain, reconcile the exact remote identity and operation before any retry. No blind retry or bypass of security/permissions.
- **No fake completion.** A book counts as `COMPLETE_3_LANGUAGE_DRAFTS` only if all three distinct Woo IDs, Draft statuses, correct localized content and authoritative native Polylang relationships were read back and confirmed.

### Authorization scope (summary of existing policy, not an extension)

- **VI draft:** automatic only for an eligible `FAHASA-` candidate under CLAUDE.md §6.3 (origin `FAHASA_DISCOVERY`, `PREORDER_PENDING_SUPPLY_CONFIRMATION`, `IDENTITY_VERIFIED`, full readiness pass → `READY_FOR_DRAFT_FAHASA`). `FB-HIST-` candidates follow CLAUDE.md §6.2. Any other live candidate stops at the `READY_FOR_DRAFT` human gate (CLAUDE.md §6/6.1) and is reported, not created.
- **EN/DE drafts:** only through the native wp-admin Polylang `+` route under the owner authorization and rules recorded in `docs/WP_ADMIN_PLUS_WORKFLOW.md` (code: `src/domain/wp_admin_plus_rules.py`), on a VI draft that is still unpublished and unpriced. CLAUDE.md §6.3 does not by itself activate EN/DE creation.

## 1. Read and reconcile before every run

1. Read and obey `CLAUDE.md`, `CLAUDE_AUTOMATION.md` and `docs/WP_ADMIN_PLUS_WORKFLOW.md` every run. Read `docs/content_style/TSYC_CONTENT_GUIDE.md` and the relevant examples before any content stage (skip if every queued book already has VI/EN/DE APPROVED). Consult `docs/TSYC_RUNBOOK.md` (7a–7c), `docs/MULTILINGUAL_DRAFT_QUEUE.md` and `docs/PREORDER_MULTILINGUAL_WORKFLOW.md` when a step needs them; `docs/POLYLANG_BRIDGE.md` describes the unused bridge route and is background only. If filenames have moved, locate their current equivalents rather than inventing content.
2. Locate the newest batch folder under `data/output/multilingual_pilot/` (`<date>_batch<nnn>/`). Its `checkpoints.jsonl` (one `PASS` line per verified save, one `BOOK_PASS` line per verified group) and any `RESUME_CHECKPOINT_*.json` are the authoritative local record. `data/processed/orchestration/latest_execution_report.json` is only current if its date is newer than the batch folder; otherwise treat it as `STALE_EVIDENCE`. A save with a `PASS` line but no `BOOK_PASS` means the group links were not yet confirmed: re-read them in wp-admin, do not recreate. Inspect Git branch/status; preserve in-progress user changes. Do not force-push, amend, reset or automatically merge.
3. Read-only reconcile all affected candidate codes, canonical VI SKUs, Woo IDs, translation relationships, draft/published/trash status, and uncertain creates (`scripts/audit_woo_remote_status.py --plan`, `scripts/audit_woo_translation_groups.py`). Include trash and owner-edited copies in duplicate checks. Treat an unproven Polylang/SKU relationship as a conflict, not a match. Note: `owner_modified_after_sync=true` on a VI draft whose classification is `CONSISTENT` is the expected effect of a "+" save (it bumps every sibling's `date_modified_gmt`). It is not owner work by itself; owner work means a changed status, price, stock, title or content.
4. Compare stored vs derived state, particularly owner-published VI products. Update local status only through an already approved reconciliation procedure; never overwrite owner-maintained Woo content.
5. Recover the latest candidate queue. First use fully prepared eligible candidates; then verify remaining candidate-specific evidence; only then perform bounded incremental discovery to fill capacity. Do not reprocess the previous batch.

## 2. Browser and remote preflight

Before any production write:

1. Run `.venv/Scripts/python.exe scripts/preflight_pipeline.py` (read-only). Continue only on `READY_FOR_BATCH`.
2. Verify the currently selected Claude-in-Chrome browser is connected, actually logged in to `https://tiemsachyeucon.com/wp-admin/`, and can read the Products screen and native Polylang language columns. Historical `Browser 1` worked (last verified 2026-12-25) and `TAM-VO` previously lacked login, but do not assume either is still authenticated. Select the verified session; never ask for or enter user passwords. Page-script results must return only IDs, SKUs and language codes: results that contain URLs or query strings are blocked by the extension.
3. Confirm no other production writer is active; confirm required write permissions and standing authorization for this precise operation are effective.
4. Perform read-only duplicate, removed-product, SKU, identity, translation, owner-edit and remote-state checks immediately before creating a product. Check recent activity in the target translation group, not just unrelated catalog modifications.
5. Save a fresh, minimal before-state snapshot of affected products and their translation group. Snapshot/store logs must remain private and gitignored. Avoid exporting customer/order data unless strictly necessary.
6. If Chrome is disconnected, unauthorized or unauthenticated, stop before writing, persist `WAITING_FOR_BROWSER_AUTH` and report the exact action required (e.g. `/chrome` and login in the selected tab). Do not loop indefinitely or launch a second session.

### 2.1 Permission preflight (before the first production write)

1. One read-only page script on the wp-admin Products list proves, in a single call, that the Chrome tools are permitted, the session is logged in (admin bar present) and the Polylang language columns render. If the call is refused by a permission prompt, stop before any write and report it; do not try a workaround.
2. Note which steps will prompt in this session: Claude-in-Chrome tools (`navigate`, `javascript_tool`) prompt on every call unless the owner has allowed them; `mcp__supabase-tsyc__execute_sql` and `Edit(./prompts/**)`, `Edit(./docs/**)`, `git add/commit/push` are configured to ask (`.claude/settings.json`) and must keep asking. Never change permission settings yourself; propose changes in the report.
3. A denied permission prompt is an interruption, not a failure: the denied call did not run. Record the step as `LAST_ATTEMPTED`, then prove remote state with `plus_readback.py snapshot` + `diff` against the step's before-snapshot (count, max ID, `NEW` rows) before resuming only the missing step.
4. Minimum browser interactions per language: (a) one list read that serves both the look-alike search and the group check, (b) open the `+` editor, (c) one prefill read, (d) one combined fill + guarded Save Draft call that clicks only when every hash and field check passes. Find the new product ID with `plus_readback.py snapshot` + `diff` (exactly one `NEW` row) instead of another page read. After the last book, one list search on the batch SKU prefix reads the links of every group at once.
5. Checkpoints: a whole-catalog before-snapshot immediately before every create, and a `checkpoints.jsonl` line immediately after every verified create (VI_CREATE, EN/DE read-back, BOOK_PASS).

## 3. Bounded candidate discovery and approval

1. Process up to **5 eligible new logical books**, not five arbitrary search hits. Use existing incremental discovery and project-approved Fahasa/Facebook/reference sources according to their respective policies. Fix the candidate allowlist before production writes; never expand it during execution.
2. Prefer newly discovered, unprocessed books; treat Fahasa as a reference source, not a supplier/purchase-price source.
3. Verify exact title, author/contributors, publisher, ISBN if genuinely documented (978/979 only; 893 codes are barcodes), physical edition/volume, sellable unit, series relationship, and cover/gallery image provenance and rights.
4. Check WooCommerce for matching identity, including owner-published, drafts and trash. Similar titles are not sufficient to declare duplicates without supporting edition-level evidence.
5. For approved new candidates, create/reuse canonical VI content and accurate, natural EN/DE translations through the existing content pipeline (`scripts/run_content_editorial.py`; `scripts/prepare_product_content.py` REVISE / APPROVE / TRANSLATE, e.g. `--translation-provider package-file`) and its cross-language quality gates. Preserve approved versions and avoid regeneration of unchanged content.
6. Classify each candidate `ELIGIBLE`, `SKIP_DUPLICATE`, `SKIP_OWNER_MANAGED` (including `OWNER_MANAGED_PUBLISHED`), `SKIP_OWNER_REMOVED`, `HOLD_IDENTITY`, `HOLD_CONTENT`, `HOLD_IMAGE`, `HOLD_TRANSLATION`, `HOLD_CONCURRENT_OWNER_WORK`, `HOLD_HUMAN_GATE` (not covered by standing authorization), or `REMOTE_RECOVERY_REQUIRED`, with concise evidence and next action.
7. For any HOLD/SKIP, move on to the next independent eligible candidate. Never disguise a missing reference as a verified fact.

## 4. Create and verify all three drafts per book

Sequence: complete one book (VI, EN, DE, verification, checkpoint) before starting the next. Do not create large VI-only backlogs if the existing approved multilingual workflow is operational.

### 4.1 VI draft

1. Recheck exact identity, canonical SKU and duplicate state (mandatory catalog identity check, `docs/TSYC_RUNBOOK.md` 7a); reserve/reconcile the operation in the existing writer-lock/sync-record flow.
2. Use the approved existing VI Woo draft creator, one book at a time: `.venv/Scripts/python.exe scripts/run_batch.py --candidate-code <CANDIDATE_CODE> --max-candidates 1 --non-interactive` (run it in the background with a log file in the batch folder; long runs exceed the 10-minute shell cap). An eligible `FAHASA-` candidate is created under §6.3 without `--allow-woo-draft`. Any other candidate stops at `READY_FOR_DRAFT`, and you report it. Never add `--allow-woo-draft` without the owner's bounded approval naming that candidate. Create only if not already present. Create a VI draft only after the browser preflight passed, so EN/DE can follow immediately; a VI-only draft risks the owner pricing or publishing it first, which closes the "+" route.
3. Ensure `status=draft`, price fields empty, and the documented preorder configuration (`manage_stock=true`, `stock_quantity=0`, `backorders=yes`); keep existing stock/business settings untouched.
4. Read back exact Woo ID, canonical SKU, images, approved VI content, metadata and Draft status. Save checkpoint. If uncertain, reconcile before further create attempts.

### 4.2 EN and DE drafts via native Polylang

1. Confirm the authorized authenticated browser workflow can use the site's native Polylang `+` functionality for the verified VI source (`docs/WP_ADMIN_PLUS_WORKFLOW.md`). Do not assume a generic Woo REST POST automatically creates the link. A `+` on a published or priced VI product is refused.
2. Build the EN/DE fill package from the APPROVED content (local files only): `.venv/Scripts/python.exe scripts/prepare_multilingual_queue.py build --product-code TSYC-<CANDIDATE_CODE> --max-books 1 --out-dir <batch folder>/queue_<nnnn>` (`--max-books` is required; without it the build exits 3). It refuses owner-published books (`OWNER_MANAGED_PUBLISHED`). Fill the editor only from this package, and only after the SHA-256 of the text placed in the page equals the package hash.
3. For each missing language in order EN → DE, inspect whether the translation already exists or a prior create is uncertain. Take the whole-catalog before-snapshot (REST, read-only), open the corresponding native `+`, confirm target language and source VI relationship (`check_editor_prefill` must report nothing), and use only the correct APPROVED localized title, long description and short description. No internal provenance notes or source-language text left in the translation.
4. Preserve canonical SKU behavior established by the actual pilot: the VI SKU is the shared group SKU. Never clear the prefilled SKU or assign arbitrary replacement SKUs; do not bypass WooCommerce uniqueness checks. Reconcile all group members immediately after saving.
5. Verify images against the approved metadata. The native `+` route copies no attributes, and no approved, tested way to add attributes to EN/DE exists yet. Do not improvise one: report `ATTRIBUTES_MISSING_EN_DE` for the book (VI keeps its attributes) and continue.
6. Preorder fields in the `+` editor: tick `#_manage_stock`, set `#_stock` to 0, and select the `yes` radio of the `_backorders` radio group (`[name="_backorders"][value="yes"]`; there is no `#_backorders` select). TinyMCE re-serializes entities, so compare the textarea's visible text (not raw HTML) with the package after `tinymce.save()`.
7. Save Draft only; do not Publish. Do not set or change prices. Do not change any existing product's inventory.
8. After each create, run the GET-only read-back tool, which takes the after-snapshot, evaluates the save with `wp_admin_plus_rules.evaluate_readback` (new Woo ID, Draft status, content, shared SKU, empty prices, preorder stock, no unexpected change to any existing product) and appends the result line to `<batch folder>/checkpoints.jsonl`:
   `.venv/Scripts/python.exe scripts/plus_readback.py readback --batch-dir <batch folder> --product-code TSYC-<CANDIDATE_CODE> --lang en|de --new-id <new ID> --group <VI>[,<EN>] --package-dir <queue>/<stamp>/packages --take-after [--next-snapshot snap_<suffix>_de_before.json]`
   Take before-snapshots with `scripts/plus_readback.py snapshot <batch folder>/snap_<suffix>_<lang>_before.json`. Exit 0 = PASS; 1 = findings (stop the batch); 2 = read failed (state unknown: reconcile, never re-save).
9. After DE, read the language columns in the wp-admin list from all three members (IDs only) and record the group verdict:
   `.venv/Scripts/python.exe scripts/plus_readback.py book-pass --batch-dir <batch folder> --product-code TSYC-<CANDIDATE_CODE> --vi-id <VI> --links-json '{"<VI>":{"vi":"SELF","en":"<EN>","de":"<DE>"}, ...}' --package-dir <...>/packages`
   It also checks the shared SKU, draft status, empty prices and the approved EN/DE text of every member. `BOOK_PASS` completes the book; `BOOK_PARTIAL` means a language is still missing (resume with that language only); `BOOK_FAIL` stops the batch for reconciliation.
10. If a partial group exists, resume by creating only the missing language after remote reconciliation. Never create a duplicate in response to a timeout.

### 4.3 Complete-group verification

A complete book must have:

- One logically correct book/edition, three distinct Woo product IDs in one verified native Polylang VI/EN/DE group.
- Correct approved localized content and image/edition; relevant attributes confirmed or a clearly reported remaining metadata defect.
- Newly created products remain Draft and unpriced; no unexpected SKU loss, price/stock changes, publication, owner edits, or unrelated product modifications.
- A durable candidate-level checkpoint containing each confirmed Woo ID, content version, verification timestamp, links, validation results and pending actions.

Do not treat a local Supabase language-mapping row as authoritative proof of the WordPress link. Existing EN/DE links may be live on WordPress even when mapping rows are missing. Record verified Woo IDs and links privately; do not write into `woocommerce_language_products` without an approved idempotent writer and permission. Missing DB mapping is a follow-up, not a reason to recreate translations. (As of 2026-12-25, `woocommerce_language_products` holds 180 VI rows and 0 EN/DE rows; the batch 008/009 VI rows are not backfilled either.)

## 5. Interruptions, usage limits and resume

- After every verified remote write, checkpoint immediately; also write a final per-book checkpoint and a batch summary at normal completion or safe interruption.
- If Claude usage limit is reached, browser detaches, API times out, terminal restarts, or Windows updates: stop starting new writes; persist current state, exact last verified action and uncertain operations. Do not promise unattended execution unless the actual platform supports it.
- On resume: discover whether an old writer/process is still active; select a verified logged-in Chrome session; re-read WooCommerce and Polylang; reconcile last in-flight operation and any existing translations; resume only incomplete steps. Treat `LAST_ATTEMPTED` differently from `LAST_VERIFIED`.
- Never keep retrying Chrome connection or a failing discovery URL indefinitely. Give one compact actionable blocker and retain the queue.
- If the owner publishes/edits a target book before its group is finished, mark `OWNER_MANAGED_PUBLISHED` or `HOLD_CONCURRENT_OWNER_WORK` as appropriate; leave existing content untouched and continue with unrelated eligible new books. Published books with missing translations are historical review items, not automatically reopened.

## 6. Time and work bounds

- Max new completed groups per run: **5**. One active Woo writer. Use small bounded network operations and practical timeouts; do not invent arbitrary hard-coded timing if project defaults exist.
- Reuse evidence, existing approved translations, cached images and prior validated code. Avoid unnecessary schema migrations, repeated full offline suites, unrelated code changes or prolonged discovery loops.
- Run focused tests for changed paths plus required pipeline, mapping and preflight checks. Run `scripts/audit_pipeline_state.py` after meaningful writes and at batch completion (PASS or PASS_WITH_WARNINGS; any ERROR stops the batch). Only run the full suite when changes justify it.
- Never let secondary tasks (health monitor, Supabase EN/DE writer, new stock system, unrelated refactor) block otherwise authorized draft work.
- If no candidates qualify after a bounded discovery pass, finish with `ZERO_ELIGIBLE`, recorded reasons and next source/category suggestion. Do not fabricate candidates or broaden permissions.

## 7. Repository changes and reports

- Runtime logs, private snapshots, approved content exports that contain store-private information, credentials, cookies and customer/order data must stay gitignored (`data/output/`, `data/processed/`). Never commit secrets, `.env`, browser profiles or `.wpress` exports.
- When code/template/docs changed: review diff, run relevant regression checks, then commit and push to the appropriate feature branch only where project policy permits. Do not force-push or merge automatically. No Git commit is needed when no tracked files changed.
- At batch end (or safe interruption), write `BATCH_CHECKPOINT.json` in the batch folder and refresh `data/processed/orchestration/latest_execution_report.json` so the next run does not start from stale evidence.
- Update a stable batch report and checkpoint with exact references and terminal status. Print concise, factual counts, not planned actions framed as success.

### Required final report

```text
BATCH: <id>   STATUS: COMPLETE | PARTIAL | BLOCKED | ZERO_ELIGIBLE
PREVIOUS WORK: <completed/owner-managed groups reconciled>
DISCOVERY: <reviewed> / <eligible> / <skipped> / <held>
NEW DRAFTS: VI=<n>, EN=<n>, DE=<n>
VERIFIED COMPLETE POLYLANG GROUPS: <n>
WOOCOMMERCE IDS: <candidate -> VI ID / EN ID / DE ID>
CONTENT / IMAGE / ATTRIBUTES: <pass and specific gaps>
SAFETY: duplicates=<n>, price writes=<n>, existing-stock changes=<n>, publish actions=<n>, owner-product overwrites=<n>
MAPPING: <native Polylang verified / Supabase recorded or pending>
TESTS / AUDITS / PREFLIGHT: <exact results>
CHECKPOINT: <exact path and last verified candidate>
GIT: <branch, status, commit/push if applicable>
NEXT: <first eligible candidate or one precise blocker>
```

## 8. Short invocation for future sessions

> Read `prompts/TSYC_NEXT_BATCH.md`, obey `CLAUDE.md` and standing authorization, reconcile the latest live state and the newest batch folder's `checkpoints.jsonl` (finish its unfinished books first), then run the **next bounded batch of up to 5 new eligible books**, completing and verifying VI/EN/DE native Polylang Drafts for each. Skip owner-published/removed/duplicate books. Never publish or write prices, never blindly retry, and provide the required final report.

**Final success:** Up to five new, fully verified, linked, unpublished and unpriced VI/EN/DE groups, ready for the shop owner to review. If fewer than five are eligible, accurately report the smaller result and why.
