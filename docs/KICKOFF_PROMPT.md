# Kickoff prompt (paste into Claude Code, opened in the repo folder)

Setup (once, by the person running it; Windows machine with ETABS 19 and Microsoft Word, Python 3.12):

1. `git clone https://github.com/Onease182/Structural-Analysis-Report-Creator.git` and open a terminal in that folder
   (or `git pull` in your existing clone).
2. Copy the revised `CLAUDE.md` into the repo root and `TASKS.md` and this file into `docs/`. Remove the old copies
   in `rules/` so there is one version only:
   ```
   git rm rules/CLAUDE.md rules/TASKS.md rules/KICKOFF_PROMPT.md
   git add CLAUDE.md docs/TASKS.md docs/KICKOFF_PROMPT.md
   ```
3. Check the sample fixtures are present: `tables/`, `sls_tables/`, `e2k_models/`. Commit `2d2fc80` deleted them.
   If they are missing: `git checkout a1a68eb -- tables sls_tables e2k_models`
   (the prompt below also checks this in T0).
4. `git commit -m "Update Claude Code instructions" && git push`.
5. Start Claude Code in the repo folder, allow it to run commands, and paste the prompt below.

---

```
You are working on the repository in the current folder
(https://github.com/Onease182/Structural-Analysis-Report-Creator.git), semi-autonomously: you work on your own
inside a task, and you stop for me at checkpoints and gates.

1. Read CLAUDE.md (repo root): sections 1 to 5b and the decisions table. Then read docs/PROGRESS.md if it
   exists, and only the task in docs/TASKS.md that you are working on (T0 first).
2. Work on branch autonomous-run. Commit and push after every task, keep docs/PROGRESS.md current, and resume
   at the first task that is not DONE. Earlier phases are already done (tag phase2-approved): verify each task
   against the repo with commands and mark finished work DONE with proof; do not redo it.
3. After each task STOP at the checkpoint: a summary of at most 10 lines (task, commit hash, test counts,
   decisions needing engineer review, next task) and wait for me to say "continue". Do not start the next
   task on your own.
4. Ask me at the gates in CLAUDE.md section 2 (engineering values not in config, source conflicts that change
   a printed number, deleting or renaming tracked files, changing what a test asserts, work outside the task
   list, a failure unfixed after 5 attempts, tag/PR/push outside autonomous-run). One short message, at most
   4 questions, your recommended option first. Everything else: choose the safest option, log it in
   docs/decisions_taken.md and continue.
5. Scope: ETABS 19 only. Foundation design and checks are halted (decision D18): do not work on them; their
   template placeholders are handled as DEFERRED (T1). The torsion limits are 1.5 (irregular) and 2.5 (extreme,
   not permitted), NBC 105:2025 cl. 5.4.2.1 and 5.4.2.2. nbc105_drift.py and config/nbc105_drift.yaml are
   owner-approved: keep and integrate them (T4g).
6. Never loosen or skip a test, never relabel a failure as a pass, never invent engineering values. Use the
   self-healing rules in CLAUDE.md section 3. Keep command output short (CLAUDE.md section 5b).

Begin with T0, then report at checkpoint G1.
```

---

If the session ends or hits a usage limit: open Claude Code again in the same folder and paste the same
prompt. It resumes from `docs/PROGRESS.md`.
