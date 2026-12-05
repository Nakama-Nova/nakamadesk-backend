# Journal: posts written by the owner and managers

Status: draft, waiting for approval. Not built.

## Why
The website's Journal is a blog, but each post is an `.mdx` file in `vriksha-storefront`, so publishing means
editing code. The owner or a manager should be able to share anything they want from a screen. A manager's
writing goes live only after the owner approves it.

## Goals
- Write, save and publish a post with a title, summary, text, cover photo, more photos and tags.
- Two places to write: the backend's `/site/admin` web page (phone or PC) and a Journal screen in the desktop app.
- Nothing a manager writes or changes reaches the public without the owner's approval.

## Not goals
Scheduling, categories, comments on posts, sending a newsletter, video embeds, writing offline, moving the three
existing posts into the database.

Failure even if it "works": unapproved text showing publicly; published posts vanishing while the server sleeps.

## Approaches
| Option | Trade-off |
|---|---|
| A. `/site/admin` only | Cheapest, works on a phone; not in the desktop app |
| B. Desktop only | Familiar; shop PCs only, needs a desktop release |
| **C. Both (chosen by the owner)** | Write from either; two screens to keep in step |

## Who may do what
Two new permissions: `site:journal:write` (owner, manager) and `site:journal:publish` (owner).

| Action | Manager | Owner |
|---|---|---|
| Create and edit a draft | own posts | any post |
| Send for approval | yes | not needed |
| Publish, approve, send back with a note, take down | no | yes |
| Delete | own, never published | any |
| See posts | all | all |

## Life of a post
One row holds two versions: `live` (what the public sees, empty until first publish) and `draft` (pending
changes, empty when there are none).

- Saving writes `draft` only. The draft's state is `editing`, `submitted` or `returned` (with the owner's note).
- Publish or approve copies `draft` to `live` and clears `draft`.
- A manager changing a live post leaves `live` showing until approval. Saving a submitted draft puts it back to
  `editing`, so it must be sent again.
- Every save raises a `version` number. Save, approve and send back must quote the version they saw; otherwise
  409. So the owner never approves text they have not read, and two screens cannot silently overwrite each other.
- Taking down moves `live` back to `draft` (unless a newer draft exists, which is kept) and clears `live`.
- The owner gets a notification when a post is sent for approval; the author when it is approved or sent back.

## Content (builder's calls)
- Title up to 120 characters, summary up to 200 (required to submit or publish), text up to 20,000, up to 5 tags.
- Text is a small Markdown set: headings, bold, italic, links (`https://` or a path on the site), lists, photos.
  Raw HTML is never interpreted.
- Photos: JPG, PNG or WebP, checked and shrunk by the existing `media_service`, with a short description each.
  Photos in the text must be ones uploaded to the post. They are stored as public files under unguessable names,
  so a draft's photo is readable by someone who has its exact address.
- The cover photo is optional. A post holds up to 20 photos; their files are removed when the post is deleted,
  not before, so a live version never loses a picture. The owner may delete a live post (after a confirmation).
- The address (slug) comes from the title and is fixed at first publish. The three file posts' slugs are reserved.
- The shown date is the first publish day in India. Posts are signed by the studio; staff names are not public.

## Backend
- Table `journal_posts` and `journal_photos`, one migration.
- Staff routes under `/site/journal`: list, read, create, save, delete, photo upload, submit, publish (also
  approves), send back, take down. Each change is in the audit log.
- Public routes: `GET /public/journal` and `GET /public/journal/{slug}`, `live` content only.
- Upload routes are plain `def` (see issue 146).

## Web page (`/site/admin`)
A Journal card: list with status, editor with a few format buttons, photo upload, preview, and the buttons the
person's rights allow. The preview builds page elements from the Markdown subset, never from raw HTML, and keeps
the page's strict content security policy. A manager and an owner both use their staff login.

## Desktop (`nakama-desktop`)
A Journal screen with the same list, editor, preview (Qt's own Markdown display) and actions. Needs a release.

## Website (`vriksha-storefront`)
- The Journal list, post pages, sitemap and RSS merge file posts and backend posts, newest first.
- New posts must appear without a redeploy: post pages can no longer be limited to those known at build time.
  Changes show within about a minute.
- The server stops every night (00:00 to 04:55 IST) on purpose. A refresh that cannot reach it must keep the
  last good page, never cache an empty list. A build with no backend shows the file posts only and still succeeds.
- Markdown is displayed with `react-markdown` (new dependency; ignores raw HTML).

## Order of work
Three separate pull requests, each usable when it lands:
1. Backend and web page (posts can be written and approved).
2. Website (posts become visible).
3. Desktop screen.

## Testing
Backend: each row of the rights table, the version conflict, public routes never returning draft content, photo
checks. Website: merging, order, and the unreachable-server cases. Desktop: the screen's actions by role.
