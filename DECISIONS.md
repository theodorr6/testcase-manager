# DECISIONS.md — approved spec changes

> Human-owned and read-only to the building model, like `spec.md`. Every entry is a
> change the human approved, with the reason. Newest first.
>
> This lives apart from `progress.md` on purpose: that file is the model's to rewrite
> each iteration, and human-owned content kept inside it does not survive.

---

- **2026-11-05** — Iterations 2 and 3 swapped: base layout and component macros now
  come before auth. The login page needs a layout and components to live in, and
  building the macros first means every page in the project is composed from them
  rather than from inline classes copied off an earlier page.

- **2026-11-05** — Tailwind comes from `pytailwindcss` (a dev dependency) rather than
  a hand-downloaded binary. It installs the same standalone CLI via pip, keeps the
  binary inside the virtualenv, and verifies the download checksum. Tailwind v4 is
  configured in CSS, so there is no `tailwind.config.js` anywhere in this project.

- **2026-11-05** — Python pinned to 3.11 (3.11.7), matching the only installed
  interpreter. Nothing in the app requires 3.12+. `ruff.toml` targets `py311` to
  match. Revisit before 3.11 reaches end of life in late 2027.

- **2026-11-05** — Password hashing uses `argon2-cffi` directly instead of
  `passlib[argon2]`. passlib has been unmaintained since 2020 and breaks on Python
  3.13, where the stdlib `crypt` module was removed, so the wrapper adds risk
  without adding anything.

- **2026-11-05** — Priority label dropped; replaced with **Type** (Sanity, Smoke,
  Regression, …) as an admin-managed list.

- **2026-11-05** — Stack fixed to FastAPI + Jinja2 + HTMX + Tailwind standalone CLI,
  to match the backend stack the company already runs.

- **2026-11-05** — v1 covers the test case library only. No test runs or results.
