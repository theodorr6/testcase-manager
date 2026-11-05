# Iteration review — a note for the human

**Not a task file.** Qwen never reads this and never acts on it. It is a checklist for
what to paste to Claude between iterations, before starting the next one — the one
verification step the building model should not perform on its own work.

## What to send

```
Review iteration <N>.

Diff:
<output of `git diff <previous-tag-or-commit>...HEAD`>

Qwen's report:
<paste its closing report verbatim>

progress.md log entry:
<paste the entry it added>
```

If the diff is large, send `git diff --stat` first and let Claude ask for the files
it wants in full.

## What happens

The diff is reviewed on **two separate axes**, each by a reviewer that has not seen
the code being written, and the findings are reported side by side rather than merged:

**Standards** — does the code follow `spec.md` §9 and §10? Type hints, SQLAlchemy 2.0
style, UTC datetimes, layering (nothing in `services/` importing FastAPI), config read
only through `core/config.py`, design tokens and component macros, `GLOSSARY.md`
vocabulary. Plus the usual smells: duplicated logic, a name that hides what it does, a
primitive standing in for a domain concept, abstraction built for a need the spec does
not have.

**Spec** — does the code do what the task and `spec.md` asked? Three questions:
what the spec asked for that is missing or partial; what the diff does that nothing
asked for; what looks implemented but looks wrong.

The axes stay separate because a change can pass one and fail the other. Code can
follow every convention while implementing the wrong thing, or do exactly what the
task asked while ignoring the project's conventions. Reported together, the clean axis
hides the failing one.

**Tests** are checked as part of both: that the new tests go through public interfaces
rather than internals, that their expected values come from the spec rather than being
recomputed the way the code computes them, and that they would actually fail if the
behaviour broke.

## What comes back

Findings per axis, each one pointing at a file and a line, separated into what must
change before the next iteration and what is a judgement call. Then one of:

- **Proceed** — here is the next iteration's prompt.
- **Fix first** — here is a short follow-up prompt for Qwen, scoped to the findings.
- **Spec problem** — the build revealed the spec is wrong; here is the change for you
  to approve, and the `Decisions` entry to log.

## Why not have Qwen review its own work

A model reviewing its own output in the same context reads its intentions rather than
its code: it knows what the function was meant to do, so it sees that instead of what
the function does. The review needs a reader who has only the diff and the spec.