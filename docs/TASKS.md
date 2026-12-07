# Task board (`/tasks`)

A kanban board for staff work. There are no separate "teams" to set up: a team is a
person and everyone who reports to them (`reports_to_id`, see `GET /team/tree`).

Permission: `tasks:task:work`, held by every built-in role except the accountant.

## Columns

`todo`, `in_progress`, `blocked`, `review`, `done`. A card can also be `cancelled`, which
takes it off the board. Moving to `blocked` needs a `blocked_reason`; it is cleared when
the card moves on.

## Who may do what

| | Who |
|---|---|
| See a task | whoever has it, whoever made it, every manager above whoever has it, the owner |
| Give a task | to yourself or anyone under you; the owner to anyone |
| Backlog (`assignee_id: null`) | seen by its maker and the managers above the maker |
| Move between columns, comment | anyone who can see it |
| Edit, reassign, cancel or bring back | whoever made it, the managers above whoever has it, the owner (`can_edit: true`) |

## Routes

| Route | What |
|---|---|
| `POST /tasks` | `{title, description?, assignee_id?, priority?, due_date?}`. Leave `assignee_id` out for yourself, send `null` for the backlog. `priority`: low, normal, high, urgent |
| `GET /tasks/board` | `{columns: [{status, cards}]}`. `?person=<id>` one person, `?team=<id>` that person and all under them, `?done_days=14` how long finished cards stay (up to 90) |
| `GET /tasks/summary` | one row per person under you: `todo`, `in_progress`, `blocked`, `review`, `overdue`, `done_last_7_days`, `reports_to_id` (to draw the hierarchy) |
| `GET /tasks/{id}` | the task and its `history` (created, assigned, status, edited, comment) |
| `PATCH /tasks/{id}` | send only what changes |
| `POST /tasks/{id}/comments` | `{note}` |

Cards are ordered by priority, then due date; the done column newest first.

## Workshop jobs on the board

Production jobs appear as cards with `kind: "job"`: pending is `todo`, in progress is
`in_progress`, completed is `done`, cancelled ones are left off. They are worked out from
the jobs, so nothing is recorded twice. They cannot be moved here (starting a job takes
materials from stock): open them in Production. The person in charge and the assigned
workers are the card's people.

## Being told

`GET /notifications` (screen `tasks`, `target_id` the task):

| kind | Who hears it |
|---|---|
| `task_assigned` | the person it was given to |
| `task_comment` | whoever has it and whoever made it |
| `task_blocked`, `task_review` | whoever made it and the assignee's direct manager |
| `task_done` | whoever made it |

Nobody is told about their own actions. `GET /events` sends the `tasks` topic when a task
changes; workshop job changes are not on it, so keep the usual refresh for those.
