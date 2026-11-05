# GLOSSARY.md — project vocabulary

> One word per concept, used in code, tests, UI labels, commit messages and
> conversation. Consistent names are what stop an identifier drifting from
> `test_case` to `testcase` to `tc` across three sessions.
>
> Human-owned, like `spec.md`. Propose additions under **Open questions** in
> `progress.md`.

---

## Core concepts

**Test case** — one documented check: a name, prerequisites, a description and an
ordered list of steps, plus its labels. The unit this app exists to manage. Code:
`test_case`, `TestCase`. Never `testcase`, `tc` or `case` in identifiers.

**Step** — one line of a test case's repro steps: an **action** and its **expected
result**. Ordered by `position`, 1-based, contiguous. Code: `test_step`, `TestStep`.

**Action** — what the tester does in a step. **Expected result** — what should happen
as a result. Both belong to the step, not to the test case.

**Prerequisites** — the state the system must be in before step 1. A property of the
test case. Singular form is not used.

## Labels

A **label** is any of the three things a test case is classified by: its type, its
team, and whether it is automated. Used as a collective noun only; the UI names each
one specifically.

**Type** — the kind of testing a case belongs to: Sanity, Smoke, Regression. An
admin-managed list, not an enum. Code: `test_case_type`, `TestCaseType`. This
replaced an earlier "Priority" field, which no longer exists anywhere.

**Team** — the product team the test case belongs to. An admin-managed list. Each QA
engineer works with one product team, but the app does not restrict anyone's access
by team: a team is a label on a test case, not a permission boundary.

**Automated** — whether an automated test covers this case. A boolean, surfaced as a
badge. Code: `is_automated`. The words "manual" and "not automated" are display text
only; there is no `is_manual` field.

## Identity and ownership

**Display ID** — the human-facing identifier of a test case, rendered `TC-{id}` from
the primary key. There is no separate key column, and no `key` field.

**Author** — the user who created the test case. **Updated by** — the user who last
saved it. Both recorded for information; neither grants any permission. Every signed-in
user can edit every test case.

**Jira key** — the ticket identifier for the case, e.g. `QA-1234`. Stored as the key
alone; the clickable URL is composed with the `JIRA_BASE_URL` setting at render time.

## Users

**User** — someone who can sign in. Created by an admin; there is no self-signup.

**Admin** — a user with `is_admin`, who additionally reaches the `/admin/*` screens.
The only permission distinction in the app.

**Active / inactive** — whether a user, team or type is in use. Teams, types and users
go inactive rather than being deleted, so existing test cases keep their references.
"Delete" in the UI means deactivate, except for test cases, which are really deleted.

## Words with no meaning in v1

Avoid these in names, comments and UI text. They describe things the app does not have,
and using them invites building them.

**Run**, **execution**, **result**, **pass/fail**, **plan**, **cycle** — executing test
cases and recording outcomes. Planned, not built. See `spec.md` §11.

**Suite**, **folder**, **tree** — grouping test cases beyond their labels. Not a
concept here; filtering by type and team does this job.

**Attachment**, **screenshot** — not in v1.

**Project** — not a concept. The app serves one organisation; Team is the only
grouping.
