#!/bin/bash
# One GitHub Actions job: dispatcher cycles for up to ~5h30m, state synced back to this repo after every cycle.
# Everything noisy goes to $B/logs (never committed, never printed). Public log gets only short status lines.
set -u
ROOT=$(pwd); B=$RUNNER_TEMP/aureon-dispatch; mkdir -p "$B/logs" ~/.codex
END=$(( $(date +%s) + ${RUN_SECONDS:-19800} ))
cp -r dispatcher/. "$B/"
for f in queue.jsonl state.json state.md events.log control.json; do [ -f "state/$f" ] && cp "state/$f" "$B/"; done
umask 077
gpg -q --batch --pinentry-mode loopback --passphrase "$CODEX_AUTH_KEY" -d state/auth.json.gpg > ~/.codex/auth.json || { echo "auth decrypt failed"; exit 1; }
sed -i "s#^BASE = .*#BASE = \"$B\"#; s#^CODEX = .*#CODEX = \"$(command -v codex)\"#" "$B/dispatch.py"
gh auth setup-git >/dev/null 2>&1
git clone -q "https://github.com/Maxim825-lang/AUREON.git" "$B/repo" || { echo "AUREON clone failed"; exit 1; }
git -C "$B/repo" config user.name "AUREON Dispatch (Codex CLI)"
git -C "$B/repo" config user.email "codex-cli@users.noreply.github.com"

sync_state() {
  cd "$ROOT"
  for f in queue.jsonl state.json state.md events.log; do [ -f "$B/$f" ] && cp "$B/$f" "state/$f"; done
  if [ -f "$B/control.json" ]; then cp "$B/control.json" state/control.json; else rm -f state/control.json; fi
  # keep ERROR lines short in the public journal (stderr excerpts stay in runner logs only)
  sed -i -E 's/(: ERROR .{0,100}).*/\1 …/' state/events.log
  # Codex may refresh its tokens: persist the current login (encrypted) so the next job never reuses a revoked one
  gpg -q --batch --yes --pinentry-mode loopback --symmetric --cipher-algo AES256 --passphrase "$CODEX_AUTH_KEY" \
      -o state/auth.json.gpg.new ~/.codex/auth.json && \
    { cmp -s <(gpg -q --batch --pinentry-mode loopback --passphrase "$CODEX_AUTH_KEY" -d state/auth.json.gpg) ~/.codex/auth.json \
      && rm -f state/auth.json.gpg.new || mv state/auth.json.gpg.new state/auth.json.gpg; }
  git add -A state
  git diff --cached --quiet || { git commit -qm "state $(date -u +%FT%TZ)"; git pull -q --rebase -X theirs || true; git push -q || echo "state push failed"; }
}

while [ $(( END - $(date +%s) )) -gt 2700 ]; do
  t0=$(date +%s)
  # pick up queue/control edits pushed to this repo meanwhile
  git pull -q --rebase >/dev/null 2>&1 || true
  cp state/queue.jsonl "$B/queue.jsonl"; [ -f state/control.json ] && cp state/control.json "$B/control.json"
  timeout -k 60 $(( END - t0 - 120 )) python3 "$B/dispatch.py" cycle 1 >> "$B/logs/loop.out" 2>&1; rc=$?
  echo "cycle rc=$rc $(( $(date +%s) - t0 ))s; last: $(tail -n1 "$B/events.log" | cut -c1-90)"
  sync_state
  [ $(( $(date +%s) - t0 )) -lt 120 ] && sleep 600
done
sync_state
rm -f ~/.codex/auth.json
