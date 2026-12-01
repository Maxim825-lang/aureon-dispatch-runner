# aureon-dispatch-runner
Always-on runner for the AUREON Codex dispatcher (GitHub Actions, public repo → free minutes).
- `dispatcher/` — dispatch.py (same logic as the box version) + prompts.
- `state/` — queue.jsonl, state.json/state.md, events.log, control.json; `auth.json.gpg` = Codex login, AES256-encrypted (key only in Actions secrets).
- `runner.sh` — one job: cycles `dispatch.py cycle 1` up to ~5h30m, syncs state after each cycle, then re-dispatches itself.
- Logs of codex/checks never leave the runner (not committed, not printed).
- Add work: append to `state/queue.jsonl`, or write `state/control.json`. Stop: disable the workflow (Actions → aureon-dispatch → Disable).
