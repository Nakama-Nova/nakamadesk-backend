# Journal (backend and web page) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The owner and managers can write Journal posts at `/site/admin`; a manager's writing becomes public only after the owner approves it.

**Architecture:** One `journal_posts` row holds the public version (`live`) and the pending one (`draft`) as JSONB, guarded by a `version` number and a row lock. Staff routes under `/site/journal`, read-only public routes under `/public/journal`.

**Tech Stack:** FastAPI, SQLAlchemy, Alembic, Postgres, plain JavaScript in `app/static/site/admin.html`. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-04-journal-design.md`. This is the first of its three pull requests; the website and desktop screen get their own plans.

## Global Constraints

- Title 1 to 120 characters; summary up to 200 (required to submit or publish); body up to 20,000; up to 5 tags of up to 30 characters; up to 20 photos per post; photo description up to 200; review note 1 to 500.
- Photos: JPG, PNG or WebP only, through `media_service.validate`, `optimise_image`, `save_public`.
- Permissions: `site:journal:write` (owner, manager), `site:journal:publish` (owner only).
- Reserved slugs: `care-for-carved-wood`, `choosing-wood-for-furniture`, `how-a-made-to-order-piece-comes-together`.
- Public responses never contain `draft`, review notes or staff names.
- Upload routes are plain `def`.
- The `/site/admin` Content-Security-Policy does not change; the preview builds DOM nodes and never assigns `innerHTML`.
- CI checks `black --check app tests` and `ruff check app tests`. Format with `black`, not `ruff format`.
- Tests run against a throwaway Postgres set to UTC (`ALTER DATABASE ... SET timezone='UTC'`), with `ENV=test` and `DATABASE_URL` pointing at it. Never the `.env` database: the suite drops the schema.

## Review Focus

1. A link such as `[x](javascript:alert(1))` or an outside photo address in the body: refused with 422. (Task 2)
2. A title with no Latin letters (Telugu, Kannada): publishes with a usable `post-<8 hex>` address. (Task 3)
3. Two posts with the same title, or a title matching a reserved slug: both publish, the later one gets `-2`. (Task 3)
4. Take down, edit, publish again: same address and same first date. (Task 3)
5. HTML typed into a post (`<img src=x onerror=alert(1)>`): shown as text in the preview. (Task 6, browser check)

---

### Task 1: Posts, rights and versions

**Files:**
- Create: `app/models/journal.py`, `app/schemas/journal.py`, `app/services/journal_service.py`, `app/api/journal.py`, `alembic/versions/c3f9a1d7e5b2_journal.py`
- Modify: `app/models/__init__.py`, `app/main.py` (include router), `app/iam/actions.py`, `app/iam/defaults.py` (`PEOPLE_BOSS` gets `site:journal:write`), `tests/test_iam.py`
- Test: `tests/test_journal.py`

**Interfaces:**
- Produces:
  - `JournalPost` (`journal_posts`): `id` UUID, `slug` String(80) unique null, `live` JSONB null, `draft` JSONB null, `draft_state` String(10) null (`editing|submitted|returned`), `review_note` String(500) null, `author_id` FK users SET NULL, `version` int not null default 1, `published_on` Date null, `submitted_at`, `decided_at` DateTime null, `decided_by` FK users SET NULL, `created_at`, `updated_at` (naive UTC, as in `site_content.py`).
  - `JournalPhoto` (`journal_photos`): `id`, `post_id` FK cascade indexed, `storage_key`, `storage`, `alt` String(200), `created_at`.
  - Content JSON in `live` and `draft`: `{"title", "summary", "body", "tags", "cover_photo_id"}`.
  - Schemas: `JournalContentIn` (those five), `JournalSaveIn(JournalContentIn)` + `version: int`, `VersionIn(version)`, `ReturnIn(version, note)`, `JournalPhotoOut(id, url, alt)`, `JournalPostOut(id, slug, live, draft, draft_state, review_note, version, published_on, mine: bool, can_edit: bool, can_publish: bool, photos)`, `JournalRow(id, title, status, version, mine, updated_at)` where `status` is `live`, `live_with_changes`, `editing`, `submitted` or `returned`, and `title` comes from the draft if present.
  - `journal_service.get_locked(db, post_id, version: Optional[int]) -> JournalPost`: 404 if missing, 409 `"This post changed since you opened it. Open it again."` on version mismatch.
  - `journal_service.can_publish(db, user) -> bool`, `require_edit(db, user, post)` (403 unless author or publisher), `to_out(db, user, post) -> JournalPostOut`.
  - Routes: `GET /site/journal`, `POST /site/journal` (201), `GET /site/journal/{id}`, `PUT /site/journal/{id}`, `DELETE /site/journal/{id}?version=` (204); all `require("site:journal:write")`.
- Migration: `down_revision = "b2e8d6f4a1c3"`; creates both tables and grants `site:journal:write` to `manager-default`, following `d1e2f3a4b5c6` (safe to run twice).

- [ ] **Step 1: Write the failing tests** (use the `people` and `client` fixtures, as `tests/test_notifications.py` does)

```python
POST = {"title": "Teak week", "summary": "New teak in.", "body": "Hello", "tags": [], "cover_photo_id": None}

def new_post(client, people, role="manager", **over):
    r = client.post("/site/journal", headers=people[role]["h"], json={**POST, **over})
    assert r.status_code == 201, r.text
    return r.json()
```

| Test | Asserts |
|---|---|
| `test_owner_and_manager_can_write_others_cannot` | owner, manager: 201; sales, achari, worker, artisan: 403 |
| `test_a_new_post_is_an_unpublished_draft` | `live is None`, `draft_state == "editing"`, `version == 1`, `slug is None` |
| `test_a_manager_sees_all_but_edits_only_their_own` | manager GET owner's post 200, `can_edit False`; PUT 403; owner PUT on manager's post 200 |
| `test_a_stale_save_is_a_409` | two PUTs with `version=1`: second is 409 and the first text stays |
| `test_content_limits` | 422 for title `""`, title 121 chars, summary 201, body 20001, 6 tags, a 31-char tag |
| `test_delete_rules` | manager deletes own never-published 204; manager on owner's 403; owner any 204 |

In `tests/test_iam.py` add to `LEGACY_PEOPLE`: `"site:journal:write": OM`, `"site:journal:publish": {"owner"}`.

- [ ] **Step 2:** Run `pytest tests/test_journal.py tests/test_iam.py -q`. Expected: FAIL (404 on `/site/journal`, unknown actions).
- [ ] **Step 3:** Implement. Mutations use `get_locked` (`with_for_update`), bump `version`, and call `audit.record(db, user.id, "journal_posts", post.id, <action>, ...)` before commit. Saving sets `draft_state="editing"` and clears `review_note`. Manager delete is refused (403) once `published_on` is set.
- [ ] **Step 4:** Run the same command (PASS), then `alembic upgrade head` on an empty database (succeeds, one head).
- [ ] **Step 5:** Commit `Journal: posts, rights and versions`.

### Task 2: Photos and safe content

**Files:**
- Modify: `app/services/journal_service.py`, `app/api/journal.py`
- Test: `tests/test_journal_photos.py` (use the `store` fixture and `png_bytes` from `tests.test_public_api`)

**Interfaces:**
- Consumes: `get_locked`, `require_edit`.
- Produces:
  - `POST /site/journal/{id}/photos` (multipart `file`, `alt` form) → 201 `JournalPhotoOut`. Does not change `version`.
  - `journal_service.check_content(db, post, content: dict) -> None`, called on save (and on create, where the post has no photos yet): `cover_photo_id` must be one of the post's photos; every `![..](target)` must be one of its photo URLs; every `[..](target)` must start `https://` or a single `/`. Failure is 422 naming the target.
  - Deleting a post removes its photo files with `media_service.delete`, after the commit.

- [ ] **Step 1: Write the failing tests**

| Test | Asserts |
|---|---|
| `test_a_photo_is_stored_and_usable_in_the_text` | 201, url starts `/media/public/`; save with it as cover and `![a](<url>)` is 200 |
| `test_only_pictures` | `.glb` upload 415; `b"nope"` as `image/png` 400 |
| `test_the_twenty_first_photo_is_refused` | 409 |
| `test_unsafe_targets_are_refused` | 422 for `[x](javascript:alert(1))`, `[x](//evil.example)`, `[x](http://a.example)`, `![x](https://evil.example/a.png)`, another post's photo as cover and in text |
| `test_good_links_are_kept` | 200 for `[shop](/shop)` and `[s](https://example.com/a)` |
| `test_deleting_a_post_removes_its_files` | key gone from `store.objects` |
| `test_a_manager_cannot_add_photos_to_the_owners_post` | 403 |

- [ ] **Step 2:** Run `pytest tests/test_journal_photos.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement. One regex over the body for `!?\[[^\]]*\]\(\s*([^)\s]*)[^)]*\)` is enough; both renderers also ignore raw HTML and unsafe addresses.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit `Journal: photos and safe links`.

### Task 3: Approval

**Files:**
- Modify: `app/services/journal_service.py`, `app/api/journal.py`
- Test: `tests/test_journal_approval.py`

**Interfaces:**
- Produces:
  - `POST /site/journal/{id}/submit` (write, author or publisher; needs a draft with a summary, else 409/422)
  - `POST /{id}/publish`, `/{id}/return` (needs `submitted`, else 409), `/{id}/unpublish` (needs `live`, else 409): all `require("site:journal:publish")`
  - `journal_service.make_slug(db, title: str, post_id) -> str`: lower-case ASCII words joined by `-`, at most 70 characters; empty result gives `post-<first 8 hex of id>`; a taken or reserved slug gets `-2`, `-3`, ...
  - Publish: `live = draft`, `draft = draft_state = review_note = None`; sets `slug` and `published_on = site_service.today_india()` only if unset.
  - Unpublish: `draft = draft or live` (state `editing` if it had no draft), `live = None`; `slug` and `published_on` stay.

- [ ] **Step 1: Write the failing tests**

| Test | Asserts |
|---|---|
| `test_a_managers_post_goes_live_only_on_approval` | manager submit 200, publish 403; `live` null until owner publish |
| `test_editing_a_live_post_leaves_it_showing` | manager PUT: `live.title` unchanged, `draft.title` new |
| `test_the_owner_cannot_approve_unseen_text` | manager saves after submit: owner publish with old version 409; `draft_state == "editing"` |
| `test_send_back_with_a_note` | state `returned`, note kept; empty note 422; not submitted 409 |
| `test_a_summary_is_needed` | submit and publish with `summary=""` are 422 |
| `test_slug_from_title` | `"Teak Week: 2026!"` → `teak-week-2026`; same title again → `teak-week-2026-2`; `"Care for carved wood"` → `care-for-carved-wood-2`; a Telugu title → matches `^post-[0-9a-f]{8}$` |
| `test_take_down_and_publish_again_keeps_address_and_date` | same `slug`, same `published_on` |
| `test_take_down_keeps_a_newer_draft` | draft unchanged |
| `test_a_manager_cannot_take_down_or_delete_a_published_post` | 403 both, also after take-down |
| `test_each_step_is_audited` | `AuditLog` rows for submit, publish, return, unpublish |

- [ ] **Step 2:** Run `pytest tests/test_journal_approval.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement. Publish runs `check_content` again.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit `Journal: approval and publishing`.

### Task 4: Public reading

**Files:**
- Modify: `app/api/public.py`, `app/services/journal_service.py`, `app/schemas/journal.py`
- Test: `tests/test_journal_public.py`

**Interfaces:**
- Produces (the contract the website plan builds on):
  - `GET /public/journal?limit=50&offset=0` (limit 1 to 50) → `[PublicJournalCard(slug, title, summary, date, tags, cover_url, cover_alt, minutes)]`, newest `published_on` first.
  - `GET /public/journal/{slug}` → `PublicJournalPost(PublicJournalCard)` + `body`; 404 if unknown or not live.
  - `minutes = max(1, round(words / 200))`.

- [ ] **Step 1: Write the failing tests**

| Test | Asserts |
|---|---|
| `test_only_live_posts_are_listed` | drafts, submitted and taken-down posts absent and 404 by slug |
| `test_pending_changes_never_show` | live post with a secret word in its draft: word in neither response |
| `test_the_card_has_no_staff_fields` | keys equal exactly the card's fields |
| `test_cover_and_reading_time` | `cover_url` and `cover_alt` from the photo; 600 words → `minutes == 3`; no cover → both null |
| `test_paging` | `limit=51` is 422 |

- [ ] **Step 2:** Run `pytest tests/test_journal_public.py -q`. Expected: FAIL (404).
- [ ] **Step 3:** Implement beside `/public/banner`.
- [ ] **Step 4:** Run the tests and `tests/test_public_api.py`. Expected: PASS.
- [ ] **Step 5:** Commit `Journal: public routes`.

### Task 5: Notifications

**Files:**
- Modify: `app/services/notification_service.py`
- Test: `tests/test_journal_notifications.py`

**Interfaces:**
- Produces, in `feed`, with `screen="journal"`, `target_id` the post:
  - kind `journal_submitted`, id `journal:<post>:submitted:<submitted_at>`, to users with `site:journal:publish` other than the author, while the state is `submitted`.
  - kind `journal_decided`, id `journal:<post>:decided:<decided_at>`, to the author when someone else published or returned it.

- [ ] **Step 1: Write the failing tests** `test_the_owner_hears_of_a_submission` (owner yes; manager and sales no) and `test_the_author_hears_the_decision` (both outcomes; none when the owner publishes their own).
- [ ] **Step 2:** Run `pytest tests/test_journal_notifications.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement, filtering with `_naive(since)`.
- [ ] **Step 4:** Run it with `tests/test_notifications.py`. Expected: PASS.
- [ ] **Step 5:** Commit `Journal: notifications`.

### Task 6: The writing screen on `/site/admin`

**Files:**
- Modify: `app/static/site/admin.html`, `docs/ONBOARDING.md` (a short Journal section: who may do what, where to write)
- Test: `tests/test_journal.py`

**Interfaces:**
- Consumes: all `/site/journal` routes. Buttons follow `can_edit` and `can_publish` from `JournalPostOut`.

- [ ] **Step 1: Write the failing test** `test_the_admin_page_has_the_journal`: `GET /site/admin` contains `id="journal"`; and `"innerHTML" not in` the part of the page's script between `// journal start` and `// journal end`.
- [ ] **Step 2:** Run it. Expected: FAIL.
- [ ] **Step 3:** Add a "Journal" card: post list with status words; "New post"; fields for title, summary, text, tags (comma separated); buttons for heading, bold, link and list; photo upload with description, each photo offering "Use as cover" and "Insert in text"; live preview; Save, Send for approval, Publish / Approve, Send back (asks for a note), Take down and Delete (both confirm first). A 409 shows the server's message and keeps the typed text on screen. A 403 on the list hides the card. Photos need `fetch` without the JSON content type, as the banner upload does.
- [ ] **Step 4:** Run `pytest --ignore=tests/performance -q`, `black --check app tests`, `ruff check app tests`. Expected: all pass.
- [ ] **Step 5:** Browser check on a local server with an owner and a manager: write, add a photo, submit, send back, resubmit, approve, take down. Type `<img src=x onerror=alert(1)>` and `[x](javascript:alert(1))` into the text: the preview shows text only, and saving the link is refused. Check at phone width.
- [ ] **Step 6:** Commit `Journal: writing screen on /site/admin`.
