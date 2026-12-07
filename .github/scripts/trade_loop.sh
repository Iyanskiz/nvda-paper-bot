#!/usr/bin/env bash
# Checks every 30 seconds while the market window is open, inside ONE GitHub Actions job.
# GitHub's own schedules skip or delay runs on busy days (Oct 20 2026: the first start came 4h48m late), so the loop
# never relies on them: it stays alive around the clock, idling outside market hours, and near GitHub's 6-hour job cap
# it starts the next run of this workflow itself. The schedule is only a backup in case that chain ever breaks.
#
# test hooks (all optional): FORCE_CLOSED=1 keeps the window shut, CLOCK_CMD prints "<weekday 1-7> <HHMM>" in utc,
# TICK_CMD replaces the scanner tick, REMOTE_URL is where the data branch goes, DRY_RUN=1 skips the global git config
# and starting the next run, PY picks the python, LOOP_SLEEP shortens the waits
set -u
# Everything runs inside main(), so bash has read the whole file before the loop starts: the loop pulls new code,
# and this file may change on disk while it runs.
main() {
start=$(date +%s)
last_save=0
last_alert=""
seeded=0
TMPD="${RUNNER_TEMP:-/tmp}"
KEEP="$TMPD/last_state.json"     # copy of the state after the last good tick
DC="$TMPD/datacache"             # last good scanner.json + universe.json, so a failed fetch never wipes the data branch
PUB="$TMPD/datapub"
JUDGE_BLOB=8ba7c84cb250f3d7a8a3890d3078329f200182b6   # git hash of the committed judge_model.txt
PY="${PY:-python}"
TICK_CMD="${TICK_CMD:-$PY scanner.py --tick}"
CLOCK_GIVEN="${CLOCK_CMD:+1}"
CLOCK_CMD="${CLOCK_CMD:-date -u +'%u %H%M'}"
REMOTE_URL="${REMOTE_URL:-https://x-access-token:${GH_TOKEN:-}@github.com/${GITHUB_REPOSITORY:-}.git}"
FORCE_CLOSED="${FORCE_CLOSED:-}"
TEST_MINUTES="${TEST_MINUTES:-}"
DRY_RUN="${DRY_RUN:-}"
LOOP_SLEEP="${LOOP_SLEEP:-}"
mkdir -p "$TMPD" && rm -f "$KEEP"

if [ -z "$DRY_RUN" ]; then
  git config --global user.name "paper-bot"
  git config --global user.email "41898282+github-actions[bot]@users.noreply.github.com"
fi

alert() {  # the next tick puts this in the bot log as a system note
  [ "$1" = "$last_alert" ] && return
  last_alert="$1"
  echo "ALERT: $1"
  echo "$1" >> .alert
}

json_ok() { [ -s "$1" ] && "$PY" -c "import json,sys; json.load(open(sys.argv[1]))" "$1" 2>/dev/null; }

in_window() {  # weekdays 13:00-21:10 UTC covers 9:00am-4:00pm New York time in both EDT and EST
  [ -n "$FORCE_CLOSED" ] && return 1
  [ -n "$TEST_MINUTES" ] && [ -z "$CLOCK_GIVEN" ] && return 0
  local dow hm
  read -r dow hm < <(eval "$CLOCK_CMD")
  [ "${dow:-9}" -le 5 ] && [ "$((10#${hm:-0}))" -ge 1300 ] && [ "$((10#${hm:-0}))" -le 2110 ]
}

nap() { sleep "${LOOP_SLEEP:-$1}"; }

# the bot is the only writer of the state, so in a rebase its own commits win (-X theirs = the commits being replayed).
# a bad state that still comes in gets caught by guard
pull() { git pull -q --rebase --autostash -X theirs; }

guard() {  # after every pull: never keep a broken or older state than the last good tick
  "$PY" scanner.py --guard "$KEEP"
  if [ $? -eq 3 ]; then
    git add scanner_state.json && { git diff --cached --quiet || git commit -q -m "restore account after a bad pull"; } || true
  fi
}

save_state() {  # stage the state, but only if it parses; otherwise put the last good copy back first
  if ! json_ok scanner_state.json; then
    if json_ok "$KEEP"; then
      cp "$KEEP" scanner_state.json
      alert "The account file was broken before saving; restored the last good copy."
    else
      echo "state file broken and no good copy yet: not saving"
      return
    fi
  fi
  git add scanner_state.json
}

sync_main() {  # pull, check, push whatever is waiting (a failed push earlier, or a restore)
  pull || { git rebase --abort 2>/dev/null; echo "pull failed (will retry next round)"; }
  guard
  if [ "$(git rev-list --count '@{u}..HEAD' 2>/dev/null || echo 0)" -gt 0 ]; then
    git push -q || echo "push failed (will retry next round)"
  fi
}

seed() {  # fill the data cache from the data branch (3 tries)
  local i out
  for i in 1 2 3; do
    if git fetch -q origin data 2>/dev/null; then
      mkdir -p "$DC"
      for f in scanner.json universe.json; do
        if git show "origin/data:$f" > "$DC/$f.tmp" 2>/dev/null && json_ok "$DC/$f.tmp"; then
          mv "$DC/$f.tmp" "$DC/$f"
        else
          rm -f "$DC/$f.tmp"
        fi
      done
      seeded=1
      echo "data cache seeded from the data branch ($(ls "$DC" | tr '\n' ' '))"
      return 0
    fi
    if out=$(git ls-remote --heads origin data 2>/dev/null) && [ -z "$out" ]; then
      seeded=1   # no data branch yet, nothing to lose
      echo "no data branch yet: starting a fresh data cache"
      return 0
    fi
    sleep $((2 * i))
  done
  echo "could not read the data branch (will retry before publishing)"
  return 1
}

publish() {  # one commit, force-pushed, so the data branch never grows. always the full set from the cache
  if [ "$seeded" != 1 ]; then
    seed || { echo "data branch still unreadable: not publishing this round"; return; }
  fi
  mkdir -p "$DC"
  local f
  for f in docs/*.json; do
    [ -f "$f" ] && json_ok "$f" && cp "$f" "$DC/"
  done
  [ -f "$DC/scanner.json" ] || return
  rm -rf "$PUB" && mkdir -p "$PUB" && cp "$DC"/*.json "$PUB"/
  (cd "$PUB" && git init -q -b data && git add -A \
    && git -c user.name=paper-bot -c user.email=41898282+github-actions[bot]@users.noreply.github.com \
         commit -q -m "live data $(date -u +'%Y-%m-%d %H:%M:%S') UTC" \
    && git push -q -f "$REMOTE_URL" data) || echo "publish failed (will retry next round)"
}

rescue_check() {  # a run whose handover push failed left the account on state-rescue: take it back if it's newer
  git fetch -q origin state-rescue 2>/dev/null || return 0
  git show origin/state-rescue:scanner_state.json > "$TMPD/rescue.json" 2>/dev/null || return 0
  if "$PY" - "$TMPD/rescue.json" scanner_state.json <<'EOF'
import json, sys
def k(p):
    try:
        s = json.load(open(p))
        return s.get("updated_at") or 0, len(s["book"]["trades"])
    except Exception:
        return -1, -1
(ru, rt), (mu, mt) = k(sys.argv[1]), k(sys.argv[2])
sys.exit(0 if ru >= 0 and (ru > mu or rt > mt) else 1)
EOF
  then
    cp "$TMPD/rescue.json" scanner_state.json
    git add scanner_state.json
    git commit -q -m "restore account from state-rescue" || true
    local i
    for i in 1 2 3 4 5; do
      pull && git push -q && break
      nap $((4 + i))
    done
    if [ "$(git rev-list --count '@{u}..HEAD' 2>/dev/null || echo 1)" -gt 0 ]; then
      echo "could not push the restored account yet; keeping state-rescue"
      return 0
    fi
    alert "Restored the account from the state-rescue branch (the last run could not save it to main)."
  fi
  git push -q origin --delete state-rescue || echo "could not delete state-rescue"
}

# ---- job start
mkdir -p docs
if [ "$(git hash-object judge_model.txt 2>/dev/null)" != "$JUDGE_BLOB" ] || grep -q $'\r' judge_model.txt 2>/dev/null; then
  alert "AI judge model file changed (hash or line endings differ from the committed one)."
fi
rescue_check
seed || true

limit=$((330 * 60))   # hand over at 5.5 hours, before GitHub's 6-hour cap
[ -n "$TEST_MINUTES" ] && limit=$((TEST_MINUTES * 60))
while true; do
  if in_window; then
    sync_main
    if eval "$TICK_CMD"; then
      json_ok scanner_state.json && cp scanner_state.json "$KEEP"
    else
      echo "tick failed (will retry next round)"
    fi
    # save to main when a trade or scan happened, otherwise every 15 minutes (the dashboard gets every check anyway)
    if [ -f .changed ] || [ $(( $(date +%s) - last_save )) -ge 900 ]; then
      rm -f .changed
      last_save=$(date +%s)
      save_state
    fi
    if ! git diff --cached --quiet; then
      git commit -q -m "bot: $(date -u +'%Y-%m-%d %H:%M') UTC"
      sync_main
    fi
    publish
  fi
  if [ $(( $(date +%s) - start )) -gt "$limit" ]; then
    save_state   # hand the latest account to the next run
    if ! git diff --cached --quiet; then
      git commit -q -m "bot: $(date -u +'%Y-%m-%d %H:%M') UTC (handover)"
    fi
    ok=0
    for i in 1 2 3 4 5; do
      if pull && git push -q; then ok=1; break; fi
      git rebase --abort 2>/dev/null
      echo "handover push failed (try $i of 5)"
      nap $((5 + RANDOM % 6))
    done
    if [ "$ok" = 1 ]; then
      guard   # the pull can't have rewound the account, but check anyway
      [ "$(git rev-list --count '@{u}..HEAD' 2>/dev/null || echo 0)" -gt 0 ] && { git push -q || true; }
    else
      # don't lose the fills: park the account on its own branch, the next run takes it back
      git push -q -f origin HEAD:refs/heads/state-rescue && echo "saved the account to state-rescue" \
        || echo "could not save state-rescue either"
    fi
    if [ -z "$TEST_MINUTES" ] && [ -z "$DRY_RUN" ]; then
      echo "near the 6-hour job limit: starting the next run to keep watching"
      gh workflow run trader.yml --ref main || echo "could not start the next run; the backup schedule will"
    fi
    break
  fi
  if in_window; then
    nap $(( 30 - $(date +%s) % 30 + 2 ))   # wake 2 seconds after the next :00 or :30
  else
    nap 60                                  # market closed: idle, check the clock once a minute
  fi
done
echo "loop finished at $(date -u +%H:%M) UTC"
}
main "$@"
exit
