# Resync: handoff for the next Claude session

Written on 2 December 2026 at the end of a long Claude Code session. A new session (in any Claude account) has none of that
conversation: **read this whole file before doing anything**, then confirm with the owner what to work on first.

Resync is a capstone project (University of Cebu, BSIT): an AI-powered checker that reads a research manuscript (Word file or
Google Docs link), compares its sections, gives a Coherence Score in four areas, and shows recommendations that quote the paper.

## 1. Where everything is (this computer)

| What | Path | Repo / branch |
|---|---|---|
| Backend, working copy | `C:\Users\Sheena\resync_discard_wt` | `JustPeaked44/resync_backend`, branch `review/scoring-2026-11-29` (a git worktree) |
| Backend, `development` checkout | `C:\Users\Sheena\resync_backend` | same repo, branch `development`; holds the `.venv` and the `.env` |
| Frontend (web app) | `C:\Users\Sheena\Resync-development` | `Veelath/Resync`, branch `review/scoring-2026-11-29` (local `development` is fast-forwarded from it) |
| Scoring rules, full history | `docs/SCORING.md` in the backend (sections 24 to 34 cover 30 Nov to 2 Dec) | |
| Study guides | `C:\Users\Sheena\Resync-development\study-guides\` (`local\`, `word\`, `defense\`) | **not committed** |
| Test datasets | `C:\Users\Sheena\Resync-development\test-dataset\` (synthetic) and `real-dataset\` (real papers) and the two `.zip` files next to them | **not committed** |
| Scratch scripts and old scan logs | `C:\Users\Sheena\resync_why_tmp\` (for example `run_scan_offline.py`) | not a repo |
| Mobile app | **not in either repo on this computer** | unknown: ask the owner |

How work flows: edit and commit in `resync_discard_wt` (backend) and `Resync-development` (frontend) on branch
`review/scoring-2026-11-29`. When the owner says "push": fast-forward `development` from the review branch (backend:
`git merge --ff-only review/scoring-2026-11-29` inside `C:\Users\Sheena\resync_backend`; frontend:
`git fetch . review/scoring-2026-11-29:development` inside `Resync-development`), then push `development` and the review branch,
**backend first**.

Backup branch, in both repos and on GitHub: `scoring/fixed-cost-2026-12-01` (the earlier fixed-cost scoring, kept on purpose).

## 2. Current state (2 December 2026)

- Latest commits: backend `9aea66b` (development), frontend `091c0b1` (development). Both pushed.
- Scoring rules: **`scoring-2026-12-02.2`**. Every report prints the version it was scored with; older reports say "Newer rules exist".
- Tests: backend 674 pass (plus 2 that need a file on another drive: `tests/test_schema_names.py`,
  `test_p1_access.py::test_every_callable_security_definer_function_is_locked_by_a_migration`, skipped locally); frontend 162 pass.
- **Live system:**
  - Website: `https://resync-web-m.onrender.com` (Render rebuilds it from the frontend's `development`).
  - Backend API used by the live website: **`https://13-236-73-25.sslip.io`** (a separate server, *not* Render, even though
    `render.yaml` exists in the repo). **Pushing does not update it**: whoever runs that server must pull `development` and restart.
  - Modal runs only the ML rating model (`modal_app.py`); the scoring code is not on Modal.

### Commands

```
# backend tests (run inside C:\Users\Sheena\resync_discard_wt)
C:\Users\Sheena\resync_backend\.venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider --ignore=tests/test_schema_names.py --deselect tests/test_p1_access.py::test_every_callable_security_definer_function_is_locked_by_a_migration

# frontend tests and typecheck (inside C:\Users\Sheena\Resync-development; the old error in src/dev-preview.tsx is known)
npx tsx --test $(git ls-files | grep "\.test\.tsx\?$")
npx tsc --noEmit -p .

# local backend for the web app on http://localhost:5173 (inside resync_discard_wt)
ML_BACKEND=local C:/Users/Sheena/resync_backend/.venv/Scripts/python.exe -m uvicorn main:app --port 8001 --env-file C:/Users/Sheena/resync_backend/.env
# local frontend (inside Resync-development)
VITE_API_BASE_URL=http://localhost:8001 npx vite --port 5173 --strictPort

# full scan of one file without the web app (uses about 25 to 30 Gemini requests; the free tier allows about 14 a minute)
C:\Users\Sheena\resync_backend\.venv\Scripts\python.exe C:\Users\Sheena\resync_why_tmp\run_scan_offline.py "<path to .docx>"
```

## 3. How scoring works now (short version; details in docs/SCORING.md)

- **Pairs:** Neighbor Pairs (each main part with the next), Objective Pairs and Cross-Section Pairs (far-apart parts whose roles must
  agree; same-role groups count as one check). Only main parts are compared; data-dictionary entries, figure/screen descriptions and
  captions are left out of what is read.
- **Model:** a PyTorch model (v7, fine-tuned all-MiniLM-L6-v2) rates each pair 0 to 1 in four areas.
- **AI review:** Gemini 3.5 Flash-Lite reviews pairs rated below 0.95, must quote the paper word for word; quotes are verified; a
  second review lowers a finding it cannot confirm. Fixed rules (no AI) add headcounts, statistics reported two ways, numbers in
  words vs digits, p > 0.05 called significant, effect claims in correlational studies, unanswered objectives, missing parts.
- **Area score** = points earned / checks counted, as a whole number. A check keeps: all (pass), half (Minor), a quarter (Moderate),
  none (Critical), or its own rating up to half (a weak link: a neighbouring pair rated below 50% in that area, nothing quoted).
- **Overall** = average of the applicable areas, rounded up; at most 99 when anything lost a point. **No score caps** (removed
  2 Dec by the owner; the old rule capped at 69 for any Critical and 84 for any Moderate). Bands: 85+ Strong, 70 to 84 Solid,
  below 70 Needs Revision.
- **Every lost point has a card in "To fix":** a problem whose recommendation is not shown costs nothing; advice that quotes only
  a table row is dropped; a same-study mismatch and a whole-paper conflict get a note card; a pair that lost points on an estimate
  (AI did not answer) is listed as "could not be fully checked". Each card also names its pair's weak link.
- **Display:** whole numbers everywhere; "Where points were lost" shows "-N points" in one colour; no "Full details" button.

## 4. What changed in the last days, and why (owner decisions)

| Date | Change | Why |
|---|---|---|
| 30 Nov | Main parts only; supporting text filtered; Pairings tab; To fix in paper order | Advice on tables and diagrams made no sense |
| 1 Dec | Scoring back to points over checks (from 29 Nov), weak links in every area, whole numbers | Fixed cost per problem kept showing 100 |
| 1 Dec | A problem costs points only with a visible card | Points were lost with no recommendation |
| 2 Dec | Table filter fixed (it hid 624 of 1,045 prose sentences of the team manuscript); link read like an upload | Logical Support lost points with no card; link and upload differed |
| 2 Dec | Score caps removed; same-study and whole-paper findings get cards; estimates listed | 69 overall with areas averaging 95 made no sense; 9 pairs lost points but 4 cards |
| 2 Dec | Buy credits window made smaller | It did not fit a laptop screen at 100% |

## 5. Rules for working with this owner (follow all of them)

1. **Never push unless the owner clearly says "push".** Pushing `development` redeploys the live website.
2. **Push the backend before the frontend.**
3. **Never run `modal deploy`.**
4. **Never read, change, show or print `.env` files or any keys.** Use them only through the app's own code.
5. **Never delete files or branches.** Never commit `.env`, `node_modules`, `.venv`, `*.pt` or build output.
6. **Merge, don't rebase.** No `reset --hard`, no force-push, no deleting commits.
7. **Never sign in or enter credentials in a browser** for the owner.
8. Stop only specific server processes you started yourself.
9. When the owner asks for a defense explanation, **do not change the system** unless asked.
10. Before a large or ambiguous change, **use the `grilling` skill**: ask concrete questions (with a recommended answer first) until
    the plan is agreed, write the plan, then wait for a go-ahead. The skill is in `C:\Users\Sheena\.claude\skills\grilling`.
11. Commit messages end with a `Co-Authored-By: Claude ...` line; write in plain words; bump `SCORING_VERSION` (backend
    `services/v7_scan.py`) and `CURRENT_SCORING_VERSION` (frontend `src/screens/results/traceability.ts`) together on every scoring
    rule change, and add a section to `docs/SCORING.md`.

## 6. Open items (ask the owner which to do first)

1. **Redeploy the live backend.** The server at `13-236-73-25.sslip.io` must be updated from `development` (`9aea66b` or later) for
   `scoring-2026-12-02.2` to reach users. This is outside the repos; ask who manages it. After it is updated, rescan "Test-2" and the
   team manuscript (`C:\Users\Sheena\Downloads\RESYNC- UPDATED (2).docx`) by upload and by Google Docs link and check that every
   lost point has a card.
2. **Manuscript fixes before the defense.** `study-guides\defense\Resync_Defense_Study_Guide_v2.docx` (and the `.md` beside it),
   Part 7: 22 places where the manuscript and the system disagree, each with what to say and replacement wording. The owner asked
   for explanations, **not system changes**, for these.
3. **Test datasets.** `real-dataset\` (10 published papers x 4 planted problems + 10 clean originals, ground truth in
   `real-dataset\ground_truth\`) and `test-dataset\` (40 synthetic). Not yet run through the AI scan (about 25 to 30 Gemini requests
   each, so spread over days); not committed. Ask before committing or scanning.
4. **Mobile app.** Its code is not on this computer. Confirm its technology, that it works with the current backend, and that it
   sends Google Docs links to `/api/scans/start` (the backend now reads them exactly like an upload).

Smaller known issues: the AI-text indicator is computed but never shown in the report; the AI-written summary is generated but not
shown; the website upload accepts only `.docx` although the backend reads PDF; known false alarms (a cited study's sample size,
subgroup counts, "borderline significant (p = 0.06)").

## 7. First message to paste into the new chat

> Read `C:\Users\Sheena\resync_discard_wt\docs\HANDOFF.md` completely before doing anything. It describes the Resync project, where
> the code is on this computer, the current state, the rules I want you to follow, and the open items. Follow every rule in
> section 5. Use the grilling skill before any large change. Then tell me in a few lines what you understood and ask me which open
> item to start with.
