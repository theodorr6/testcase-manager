# Test Case Manager

Internal test case app for a 5-person QA team. FastAPI + Jinja2 + HTMX + Tailwind
(standalone CLI, no Node), SQLAlchemy 2.0 on SQLite. Server-rendered, no JS framework.

`spec.md` is the contract, and read-only: you report problems with it, I change it.
`GLOSSARY.md` is the vocabulary and `DECISIONS.md` the record of approved changes —
both read-only too. `progress.md` is yours to keep updated.

## Every session

1. Read `progress.md`, then the `spec.md` sections your task names, then `GLOSSARY.md`.
2. Open your reply with the context check below, before writing any code.
3. Work ONE iteration. Stop when its acceptance criteria pass.
4. Before stopping: update `progress.md`, then tell me to commit.

Update `progress.md` section by section rather than rewriting the file: refresh
**Current status** (the test count too), set the iteration's row, add a **Log** entry at
the top of the log, and add anything new under **Known issues**. Under **Open questions**,
add new ones and leave resolved ones as they stand — I mark those closed.

Context check — four lines, answered from the files, not from memory:

```
Types seeded in spec.md §6:  <the three values>
Current iteration:           <number and status>
Files in scope:              <from the task file>
Conflicts with spec.md:      <what, or "none">
```

A wrong or blank line means the files are unread — read them now. Content on the
conflicts line means stop and ask me.

## Rules

- Build what the task asks, and nothing beyond it. `spec.md` §2 lists what v1 omits.
- Work in the files the task lists. When another needs changing, say which, and wait.
- Conventions and design tokens: `spec.md` §10 and §9. Names: `GLOSSARY.md`.
- Tests first: write the failing test, then the least code that passes it. One
  behaviour per cycle. Test through routes and service functions rather than
  internals, and take expected values from the spec, so a test can disagree with
  the code.
- Work from the dependencies in `requirements.txt`. When you need another, name it
  and ask.
- Run `pytest`, `ruff check .` and the app itself before calling an iteration done.
- Keep command output short, and skip reprinting files you just edited.
- Ask me when the spec is unclear or silent, instead of guessing. Put the question
  under **Open questions** in `progress.md` too, so it survives into the next session.
- Keep secrets and password hashes out of the repo, the logs and the templates. Auth
  and CSRF checks stay as specced; when a test fails against them, the test changes.

## Report

End with one line each: Done / Files / Tests / Verified / Deviations / Next. I read
the code myself, so skip the summary of it.
