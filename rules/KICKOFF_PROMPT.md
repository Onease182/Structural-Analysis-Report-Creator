# Kickoff prompt (paste into Claude Code, opened in the repo folder)

Setup (once, by the person running it):

1. `git clone https://github.com/Onease182/Structural-Analysis-Report-Creator.git` and open a terminal in that folder
   (Windows machine with ETABS 2022 and Microsoft Word installed; Python 3.12).
2. Copy `CLAUDE.md` into the repo root and `TASKS.md` into the `docs/` folder. Commit them to `main`:
   `git add CLAUDE.md docs/TASKS.md && git commit -m "Add Claude Code instructions" && git push`.
3. Start Claude Code in the repo folder, allow it to run commands, and paste the prompt below.

---

```
You are working autonomously on the repository in the current folder
(https://github.com/Onease182/Structural-Analysis-Report-Creator.git).

1. Read CLAUDE.md completely, then docs/TASKS.md, then docs/PROGRESS.md if it exists.
2. Follow the working mode in CLAUDE.md: work on branch autonomous-run, commit and push after every
   task, keep docs/PROGRESS.md current, and resume at the first task that is not DONE.
3. Execute every task in docs/TASKS.md in order (T0 to T14). Do not ask me questions. When something
   fails, apply the self-healing rules in CLAUDE.md section 3 and keep going until it is fixed. Never
   loosen or skip a test, never relabel a failure as a pass, never invent engineering values.
4. Anything not specified: choose the safest option, log it in docs/decisions_taken.md, continue.
5. Stop only for a hard blocker (log it in docs/BLOCKERS.md). Otherwise finish T14: fresh-clone pytest
   evidence, the sample project built to a PDF, the QA report, the tag v0.1.0-rc1 and the pull request.
6. When finished, report: final commit hash, pytest counts from the fresh-clone evidence file, contract
   totals, the list of UNRESOLVED keys with reasons, the QA summary, and every item flagged
   "needs engineer review".

Begin with T0.
```

---

If the session ends or hits a usage limit: open Claude Code again in the same folder and paste the same
prompt. It resumes from `docs/PROGRESS.md`.
