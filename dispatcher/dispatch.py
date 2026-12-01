#!/usr/bin/env python3
"""AUREON Grok-free dispatcher: Codex CLI works queue.jsonl; runner does git/gh.
Never buys anything: the only limit action is redeeming EARNED free reset credits."""
import fcntl, json, os, re, subprocess, sys, time, uuid, datetime as dt

BASE = "/workspace/aureon-dispatch"
REPO = f"{BASE}/repo"
WT = f"{BASE}/worktrees"
LOGS = f"{BASE}/logs"
CODEX = "/home/box/.local/bin/codex"
GH_REPO = "Maxim825-lang/AUREON"
QUEUE = f"{BASE}/queue.jsonl"
STATE_JSON = f"{BASE}/state.json"
STATE_MD = f"{BASE}/state.md"
EVENTS = f"{BASE}/events.log"
P5_STOP, WEEK_STOP = 90.0, 90.0
WEEK_SLACK = 10.0          # % allowed above linear pace when no reset credits left
CODEX_TIMEOUT = 75 * 60
SENSITIVE = re.compile(r"(^\.claude/|^\.mcp\.json|^\.github/|hook|guard|redact|secret|token|auth|password|credential|"
                       r"deploy|render\.ya?ml|dockerfile|docker-compose|procfile|vercel|netlify|migrat|^aureon-analytics-web/drizzle/|"
                       r"\.env|settings\.json|run\.sh$|permissions\.py|approvals\.py)", re.I)
MSK = dt.timezone(dt.timedelta(hours=3))

def now(): return dt.datetime.now(MSK)
def ts(t=None): return (dt.datetime.fromtimestamp(t, MSK) if t else now()).strftime("%d.%m %H:%M MSK")

def heartbeat():
    try:
        with open(f"{BASE}/heartbeat", "w") as f: f.write(str(int(time.time())))
    except Exception: pass

def log(msg):
    line = f"[{now():%Y-%m-%d %H:%M:%S} MSK] {msg}"
    print(line, flush=True)
    with open(EVENTS, "a") as f: f.write(line + "\n")
    heartbeat()

def sh(cmd, cwd=None, timeout=1800, check=False, inp=None):
    r = subprocess.run(cmd, cwd=cwd, shell=isinstance(cmd, str), capture_output=True, text=True,
                       timeout=timeout, input=inp)
    if check and r.returncode != 0:
        raise RuntimeError(f"cmd failed ({r.returncode}): {cmd if isinstance(cmd,str) else ' '.join(cmd)}\n{r.stderr[-2000:]}")
    return r

def gh(*args, check=True, timeout=300):
    return sh(["gh", *args], cwd=REPO, check=check, timeout=timeout)

# ---------------- state ----------------
def load_state():
    if os.path.exists(STATE_JSON):
        return json.load(open(STATE_JSON))
    return {"tasks": {}, "current": None, "last_done": None, "limits": None, "resume_at": None}

def save_state(st, render=True):
    tmp = STATE_JSON + ".tmp"; json.dump(st, open(tmp, "w"), ensure_ascii=False, indent=1); os.replace(tmp, STATE_JSON)
    if render: render_md(st)

def render_md(st):
    q = load_queue(); L = st.get("limits") or {}
    out = ["# AUREON dispatch — state", f"_обновлено {ts()}_", ""]
    out.append(f"**Текущая задача:** {st.get('current') or '—'}")
    ld = st.get("last_done")
    out.append(f"**Последняя готовая:** {ld['id']} → PR #{ld['pr']}, merge `{ld.get('merge_sha','-')[:10]}` ({ld['at']})" if ld else "**Последняя готовая:** —")
    if L:
        out.append(f"**Codex лимиты ({L.get('at')}):** 5ч {L.get('p')}% (сброс {L.get('p_reset_h')}), неделя {L.get('s')}% (сброс {L.get('s_reset_h')}), бесплатных сбросов: {L.get('credits')}, план {L.get('plan')}")
    out.append(f"**Следующий запуск:** {st.get('resume_at') or 'по расписанию (каждые 20 мин)'}")
    out += ["", "| задача | статус | PR | заметка |", "|---|---|---|---|"]
    for t in q:
        s = st["tasks"].get(t["id"], {})
        pr = f"#{s['pr']}" if s.get("pr") else ""
        out.append(f"| {t['id']} | {s.get('status','pending')} | {pr} | {s.get('note','')[:140]} |")
    out += ["", "Журнал событий: events.log"]
    open(STATE_MD, "w").write("\n".join(out) + "\n")

def load_queue():
    q = [json.loads(l) for l in open(QUEUE) if l.strip()]
    return sorted(q, key=lambda t: t.get("priority", 99))

# ---------------- limits ----------------
def read_limits():
    p = subprocess.Popen([CODEX, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True)
    def send(o): p.stdin.write(json.dumps(o) + "\n"); p.stdin.flush()
    try:
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"clientInfo": {"name": "aureon-dispatch", "version": "1"}}})
        send({"jsonrpc": "2.0", "method": "initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "account/rateLimits/read"})
        deadline = time.time() + 30
        while time.time() < deadline:
            line = p.stdout.readline()
            if not line: break
            try: m = json.loads(line)
            except Exception: continue
            if m.get("id") == 2: return m.get("result")
    finally:
        p.kill()
    return None

def consume_credit(credit_id):
    """Redeem one EARNED free reset credit (allowed by owner). Not a purchase."""
    p = subprocess.Popen([CODEX, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True)
    def send(o): p.stdin.write(json.dumps(o) + "\n"); p.stdin.flush()
    try:
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"clientInfo": {"name": "aureon-dispatch", "version": "1"}}})
        send({"jsonrpc": "2.0", "method": "initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "account/rateLimitResetCredit/consume",
              "params": {"creditId": credit_id, "idempotencyKey": str(uuid.uuid4())}})
        deadline = time.time() + 60
        while time.time() < deadline:
            line = p.stdout.readline()
            if not line: break
            try: m = json.loads(line)
            except Exception: continue
            if m.get("id") == 2: return m
    finally:
        p.kill()

def limits_gate(st):
    """Returns (ok, reason). Updates st['limits'] snapshot."""
    r = read_limits()
    if not r or "rateLimits" not in r:
        return False, "не удалось прочитать лимиты Codex"
    rl = r["rateLimits"]; pr, se = rl.get("primary") or {}, rl.get("secondary") or {}
    p, s = float(pr.get("usedPercent", 0)), float(se.get("usedPercent", 0))
    p_reset, s_reset = pr.get("resetsAt"), se.get("resetsAt")
    credits = [c for c in ((r.get("rateLimitResetCredits") or {}).get("credits") or []) if c.get("status") == "available"]
    credits.sort(key=lambda c: c.get("expiresAt") or 9e18)
    snap = {"at": ts(), "p": p, "s": s, "p_reset": p_reset, "s_reset": s_reset,
            "p_reset_h": ts(p_reset) if p_reset else "-", "s_reset_h": ts(s_reset) if s_reset else "-",
            "credits": len(credits), "plan": rl.get("planType"), "reached": rl.get("rateLimitReachedType")}
    old = st.get("limits") or {}
    st["limits"] = snap
    t = time.time()
    # Redeem earned free credit: weekly nearly exhausted with long wait, or a credit about to expire unused.
    want = None
    if credits:
        if s >= WEEK_STOP and s_reset and s_reset - t > 6 * 3600: want = "неделя ≥90%"
        elif (credits[0].get("expiresAt") or 9e18) - t < 36 * 3600 and (s >= 20 or p >= 20): want = "бесплатный сброс скоро сгорит"
    if want:
        res = consume_credit(credits[0]["id"])
        log(f"LIMITS: redeem earned free reset ({want}) -> {json.dumps((res or {}).get('result') or (res or {}).get('error'))}")
        return limits_gate(st)
    if p >= P5_STOP:
        st["resume_at"] = ts((p_reset or t + 1800) + 60)
        return False, f"5ч окно {p}% ≥ {P5_STOP}% — ждём сброса {ts(p_reset) if p_reset else ''}"
    if s >= WEEK_STOP:
        st["resume_at"] = ts((s_reset or t + 3600) + 60)
        return False, f"неделя {s}% ≥ {WEEK_STOP}% — ждём {ts(s_reset) if s_reset else ''}"
    if not credits and s_reset:
        elapsed = 1 - max(0, s_reset - t) / (7 * 86400)
        allowed = min(100, elapsed * 100 + WEEK_SLACK)
        if s > allowed:
            st["resume_at"] = None
            return False, f"темп недели: {s}% > допустимых {allowed:.0f}% (нет бесплатных сбросов)"
    st["resume_at"] = None
    if abs(old.get("p", -99) - p) >= 10 or abs(old.get("s", -99) - s) >= 5:
        log(f"LIMITS: 5h {p}% (reset {snap['p_reset_h']}), week {s}% (reset {snap['s_reset_h']}), free resets {len(credits)}")
    return True, "ok"

# ---------------- codex ----------------
def codex_exec(prompt, wt, tag, sandbox="workspace-write"):
    lastf = f"{LOGS}/{tag}.last.md"
    with open(f"{LOGS}/{tag}.jsonl", "w") as out, open(f"{LOGS}/{tag}.err", "w") as err:
        p = subprocess.Popen([CODEX, "exec", "--json", "-C", wt, "-s", sandbox, "--skip-git-repo-check",
                              "-o", lastf, "-"], stdin=subprocess.PIPE, text=True, stdout=out, stderr=err,
                             start_new_session=True)
        p.stdin.write(prompt); p.stdin.close()
        t0 = time.monotonic(); rc = None
        while rc is None:
            try: rc = p.wait(timeout=60)
            except subprocess.TimeoutExpired:
                heartbeat()
                if time.monotonic() - t0 > CODEX_TIMEOUT:
                    import signal
                    try: os.killpg(p.pid, signal.SIGKILL)
                    except Exception: p.kill()
                    p.wait(); rc = 124
                    log(f"codex exec {tag}: TIMEOUT {CODEX_TIMEOUT//60} min, killed")
    last = open(lastf).read() if os.path.exists(lastf) else ""
    return rc, last

RULES = """## Жёсткие правила (AUREON, владелец — Максим)
- Ты работаешь в git worktree на отдельной ветке от свежего origin/main. Сети нет; git на запись недоступен — коммит/пуш/PR сделает оператор-скрипт. Не пытайся коммитить.
- Меняй только файлы из scope задачи (или минимально необходимые для неё). Никаких новых зависимостей, никаких изменений package.json/lock, CI, деплой-конфигов, миграций БД — если без этого никак, остановись и опиши в PR_BODY.md.
- Никогда не трогай секреты, токены, .env с реальными значениями; не печатай их. Не отключай и не ослабляй Claude hooks (.claude/), dangerous-command guards, redaction.
- Не выдумывай продуктовые фичи вне задачи и текста issue.
- Проверки: запусти те, что указаны ниже; если в песочнице что-то не запускается — честно напиши. Оператор всё равно перезапустит проверки вне песочницы.
- Перед завершением перечитай весь свой diff (git diff, git status, новые файлы) как строгий ревьюер и исправь найденное.
- Тело PR (русский, Markdown) запиши в файл PR_BODY.md в корне worktree: Что сделано; Критерии готовности (закрыты/нет); Тесты (команды и итог); Самопроверка; Follow-up. Первая строка: `Refs #<issue>` если issue указан. Оператор удалит файл перед коммитом.
- В конце выведи краткий отчёт: изменённые файлы и итоги команд.
"""

def checks_for(task):
    k = task["kind"]
    web = "aureon-analytics-web"
    if k in ("web", "feature"):
        c = [(web, "npx vitest run"), (web, "npm run -s lint"), (web, "npm run -s typecheck")]
        if k == "feature": c.append((web, "npx next build"))
        return c
    if k == "python":
        return [(".", "python3 -m pytest -q tests/test_redact.py"),
                (".", "if python3 -m flake8 --version >/dev/null 2>&1; then python3 -m flake8 aureon_core/redact.py; else echo 'flake8 not installed (skipped)'; fi")]
    if k == "config":
        return [(".", "bash -n .claude/helpers/setup-mcp.sh && python3 -m json.tool .mcp.json >/dev/null && echo ok")]
    if k == "docs":
        # only docs/ may change; ignore operator/runtime artefacts (PR_BODY.md, caches)
        return [(".", "! git status --porcelain --untracked-files=all | awk '{print $NF}' | grep -vE '^docs/|^PR_BODY\\.md$|__pycache__|\\.pytest_cache|\\.mypy_cache|^\\.codex'")]
    return []

def run_checks(task, wt):
    res, ok = [], True
    for d, c in checks_for(task):
        r = sh(c, cwd=os.path.join(wt, d), timeout=900)
        tail = (r.stdout + r.stderr)[-3000:]
        res.append({"cmd": c, "dir": d, "rc": r.returncode, "tail": tail})
        ok = ok and r.returncode == 0
    return ok, res

def checks_summary(res):
    return "\n".join(f"- `{x['cmd']}` ({x['dir']}): rc={x['rc']}" for x in res)

def build_prompt(task, issue_body):
    parts = [f"# Задача {task['id']}", "", json.dumps({k: task[k] for k in ("id", "goal", "scope", "done") if k in task}, ensure_ascii=False, indent=1), ""]
    if task["kind"] == "feature":
        parts += [open(f"{BASE}/prompts/common-f.md").read().replace("PR_BODY.<ID>.md", "PR_BODY.md"), ""]
    if issue_body:
        parts += [f"## Текст issue #{task['issue']}", issue_body[:20000], ""]
    parts += [RULES, "## Проверки (запускает оператор вне песочницы)"] + [f"- в `{d}`: `{c}`" for d, c in checks_for(task)]
    if task["kind"] in ("web", "feature"):
        parts.append("node_modules в aureon-analytics-web/ уже установлены. Прочитай aureon-analytics-web/AGENTS.md (Next.js 16).")
    if task["kind"] == "docs":
        parts.append("Это read-only discovery: меняй только файлы в docs/audits/. Укажи source commit: " + sh("git rev-parse HEAD", cwd=REPO).stdout.strip())
    return "\n".join(parts)

REVIEW_PROMPT = """Ты — строгий независимый ревьюер PR в репозитории AUREON. Код не меняй (read-only).
Задача PR: {task}
Head SHA: {sha}. Diff относительно origin/main: файл {diff} (прочитай его целиком; при необходимости смотри исходники в рабочей копии).
Результаты проверок оператора (вне песочницы):
{checks}

Проверь: корректность и баги, соответствие задаче и критериям, лишние/посторонние изменения, безопасность (секреты, XSS, утечки, ослабление hooks/guards/redaction), a11y для UI, качество тестов.
Severity: HIGH = баг/уязвимость/поломка, нельзя мержить; MEDIUM = заметная проблема, исправить до merge; LOW = мелочь/follow-up.
Ответ строго в формате (по-русски):
VERDICT: ACCEPT | ACCEPT WITH NOTES | REJECT
FINDINGS:
- HIGH: <файл:строка — суть>   (по строке на находку; если нет — строка "- none")
- MEDIUM: ...
- LOW: ...
SUMMARY: <1-3 предложения>
"""

def parse_review(text):
    m = re.search(r"VERDICT:\s*(ACCEPT WITH NOTES|ACCEPT|REJECT)", text or "")
    verdict = m.group(1) if m else "UNKNOWN"
    hi = len(re.findall(r"^\s*[-*]\s*\**HIGH\**\s*:", text or "", re.M))
    me = len(re.findall(r"^\s*[-*]\s*\**MEDIUM\**\s*:", text or "", re.M))
    lo = len(re.findall(r"^\s*[-*]\s*\**LOW\**\s*:", text or "", re.M))
    return verdict, hi, me, lo

def review(task, wt, sha, res, tag):
    diff = f"{LOGS}/{tag}.diff"
    open(diff, "w").write(sh("git diff origin/main...HEAD", cwd=wt).stdout)
    prompt = REVIEW_PROMPT.format(task=json.dumps({k: task[k] for k in ("id", "goal", "done") if k in task}, ensure_ascii=False),
                                  sha=sha, diff=diff, checks=checks_summary(res))
    rc, text = codex_exec(prompt, wt, tag, sandbox="read-only")
    v, hi, me, lo = parse_review(text)
    return v, hi, me, lo, text

# ---------------- task flow ----------------
def set_task(st, tid, **kw):
    st["tasks"].setdefault(tid, {}).update(kw); save_state(st)

def commit_push(wt, msg, branch, first):
    body = None
    pb = os.path.join(wt, "PR_BODY.md")
    if os.path.exists(pb):
        body = open(pb).read(); os.remove(pb)
    sh("git add -A", cwd=wt, check=True)
    if not sh("git diff --cached --name-only", cwd=wt).stdout.strip():
        return None, body
    sh(["git", "commit", "-q", "-m", msg], cwd=wt, check=True)
    sh(["git", "push", "-q", "-u", "origin", branch] if first else ["git", "push", "-q", "origin", branch], cwd=wt, check=True, timeout=300)
    return sh("git rev-parse HEAD", cwd=wt).stdout.strip(), body

def implement(task, wt, tag, extra=""):
    issue_body = ""
    if task.get("issue") and task["kind"] == "feature":
        issue_body = gh("issue", "view", str(task["issue"]), "-R", GH_REPO, "--json", "body", "--jq", ".body").stdout
    prompt = build_prompt(task, issue_body) + ("\n\n" + extra if extra else "")
    rc, last = codex_exec(prompt, wt, tag)
    ok, res = run_checks(task, wt)
    for attempt in (1, 2):
        if ok: break
        fails = "\n\n".join(f"### `{x['cmd']}` rc={x['rc']}\n```\n{x['tail'][-2500:]}\n```" for x in res if x["rc"] != 0)
        log(f"{task['id']}: checks failed, codex fix attempt {attempt}")
        rc, last = codex_exec(f"Продолжи задачу {task['id']} в этом worktree. Проверки оператора упали — исправь причину (не ослабляй тесты/линт), затем перечитай diff. Обнови PR_BODY.md.\n\n{fails}\n\n{RULES}", wt, f"{tag}-fix{attempt}")
        ok, res = run_checks(task, wt)
    return rc, ok, res

def is_sensitive(task, wt):
    files = sh("git diff --name-only origin/main...HEAD", cwd=wt).stdout.split()
    hits = [f for f in files if SENSITIVE.search(f)]
    return bool(task.get("human")) or bool(hits), hits

def process(task, st):
    tid = task["id"]; tag = f"{tid}-{now():%m%d%H%M}"
    branch = f"dispatch/{tid.lower()}"
    if sh(["git", "ls-remote", "--exit-code", "--heads", "origin", branch], cwd=REPO).returncode == 0:
        branch += f"-{now():%m%d%H%M}"
    wt = f"{WT}/{tid}"
    sh("git fetch -q origin", cwd=REPO, check=True, timeout=300)
    if os.path.exists(wt):
        sh(["git", "worktree", "remove", "--force", wt], cwd=REPO)
    sh(["git", "worktree", "add", "-q", "-B", branch, wt, "origin/main"], cwd=REPO, check=True)
    st["current"] = f"{tid} (ветка {branch}, старт {ts()})"
    set_task(st, tid, status="in_progress", branch=branch, attempts=st["tasks"].get(tid, {}).get("attempts", 0) + 1)
    log(f"{tid}: start on {branch}")
    if task["kind"] in ("web", "feature"):
        r = sh("npm ci --prefer-offline --no-audit --no-fund --loglevel=error", cwd=f"{wt}/aureon-analytics-web", timeout=1200)
        if r.returncode != 0: raise RuntimeError("npm ci failed: " + r.stderr[-1500:])
    rc, ok, res = implement(task, wt, tag)
    if not sh("git status --porcelain", cwd=wt).stdout.strip():
        return finish(st, task, "blocked", note=f"Codex не внёс изменений (rc={rc})", wt=wt)
    if not ok:
        L = limits_gate(st)
        if not L[0]:
            return finish(st, task, "pending", note=f"прервано лимитом: {L[1]}", wt=wt)
        return finish(st, task, "blocked", note="проверки не прошли после 2 попыток: " + "; ".join(x["cmd"] for x in res if x["rc"]), wt=wt)
    sha, body = commit_push(wt, f"{tid}: {task['goal'][:60]}\n\nAutomated by aureon-dispatch (Codex CLI).", branch, True)
    body = body or f"Refs #{task.get('issue','4')}\n\n{task['goal']}"
    if task.get("issue") and not body.lstrip().startswith("Refs"):
        body = f"Refs #{task['issue']}\n\n" + body
    body += f"\n\n---\nЗадача `{tid}` из очереди aureon-dispatch (Codex CLI, без Grok). Проверки оператора:\n{checks_summary(res)}\n"
    bf = f"{LOGS}/{tag}.prbody.md"; open(bf, "w").write(body)
    title = f"[{tid}] {task['goal'].split(':')[0][:80]}" if len(task['goal']) > 0 else f"[{tid}]"
    url = gh("pr", "create", "-R", GH_REPO, "--draft", "--base", "main", "--head", branch, "--title", title, "--body-file", bf).stdout.strip()
    pr = int(url.rstrip("/").split("/")[-1])
    set_task(st, tid, pr=pr, head=sha)
    log(f"{tid}: draft PR #{pr} head {sha[:10]}")
    for rnd in (1, 2, 3, 4):
        v, hi, me, lo, text = review(task, wt, sha, res, f"{tag}-review{rnd}")
        cf = f"{LOGS}/{tag}.review{rnd}.comment.md"
        open(cf, "w").write(f"**Codex review (aureon-dispatch), раунд {rnd}** — head `{sha}`\n\n{text.strip() or 'VERDICT: UNKNOWN (ревьюер не дал ответа)'}\n\n<sub>Проверки оператора:\n{checks_summary(res)}</sub>\n")
        gh("pr", "comment", str(pr), "-R", GH_REPO, "--body-file", cf)
        log(f"{tid}: review r{rnd} PR #{pr}: {v} H{hi} M{me} L{lo}")
        clean = v in ("ACCEPT", "ACCEPT WITH NOTES") and hi == 0 and me == 0
        if clean: break
        if rnd == 4:
            return finish(st, task, "blocked", note=f"ревью после доработки: {v} H{hi} M{me}", wt=wt, pr=pr)
        rc, ok, res = implement(task, wt, f"{tag}-rework", extra="## Замечания ревьюера (исправь все HIGH и MEDIUM, LOW — по возможности)\n" + text)
        if not ok:
            return finish(st, task, "blocked", note="проверки упали после доработки по ревью", wt=wt, pr=pr)
        new, _ = commit_push(wt, f"{tid}: address review findings\n\nAutomated by aureon-dispatch (Codex CLI).", branch, False)
        if new: sha = new; set_task(st, tid, head=sha)
    sens, hits = is_sensitive(task, wt)
    if sens:
        gh("pr", "comment", str(pr), "-R", GH_REPO, "--body",
           f"aureon-dispatch: **needs-human-review** — задача затрагивает чувствительную зону ({', '.join(hits[:8]) or 'помечена в очереди'}). Автоматический merge не выполняется, PR остаётся черновиком.")
        return finish(st, task, "needs-human-review", note=f"ревью {v}; чувствительные файлы: {', '.join(hits[:5]) or 'по очереди'}", wt=wt, pr=pr)
    # merge gate
    for _ in range(6):
        info = json.loads(gh("pr", "view", str(pr), "-R", GH_REPO, "--json", "headRefOid,mergeable,state").stdout)
        if info["mergeable"] != "UNKNOWN": break
        time.sleep(10)
    if info["headRefOid"] != sha or info["mergeable"] != "MERGEABLE" or info["state"] != "OPEN":
        return finish(st, task, "blocked", note=f"merge gate: head/mergeable={info}", wt=wt, pr=pr)
    gh("pr", "ready", str(pr), "-R", GH_REPO)
    gh("pr", "merge", str(pr), "-R", GH_REPO, "--merge", "--match-head-commit", sha)
    msha = json.loads(gh("pr", "view", str(pr), "-R", GH_REPO, "--json", "mergeCommit").stdout)["mergeCommit"]["oid"]
    gh("issue", "comment", "4", "-R", GH_REPO, "--body",
       f"aureon-dispatch: `{tid}` → PR #{pr} merged (`{msha[:10]}`), Codex review: {v}.", check=False)
    st["last_done"] = {"id": tid, "pr": pr, "merge_sha": msha, "at": ts()}
    log(f"{tid}: MERGED PR #{pr} as {msha[:10]}")
    return finish(st, task, "done", note=f"merged {msha[:10]}, ревью {v}", wt=wt, pr=pr)

def finish(st, task, status, note, wt=None, pr=None):
    kw = {"status": status, "note": note, "at": ts()}
    if pr: kw["pr"] = pr
    st["current"] = None
    if status == "blocked" and task.get("kind") == "docs":
        pass  # docs-audit rejects don't pause feature autogen
    elif status == "blocked":
        st["consec_blocked"] = st.get("consec_blocked", 0) + 1
        pass  # no pause: keep working nonstop (Максим 01.12)
    elif status in ("done", "needs-human-review"):
        st["consec_blocked"] = 0
    set_task(st, task["id"], **kw)
    log(f"{task['id']}: -> {status}: {note}")
    if wt and os.path.exists(wt):
        sh(["git", "worktree", "remove", "--force", wt], cwd=REPO)
    return status

# ---------------- auto-generation of the next task ----------------
FORBIDDEN = re.compile(r"auth|авториз|аутентиф|secret|секрет|token|токен|deploy|деплой|migrat|миграц|password|парол|credential|"
                       r"login|логин|регистрац|sign.?in|oauth|session|сесси|\.env|hook|guard|redact", re.I)

GEN_PROMPT = """Ты — планировщик очереди разработки AUREON. Режим только чтение: ничего не меняй.
Нужно выбрать ОДНУ следующую крупную самостоятельную задачу для Codex (объём одного PR, ~1-3 часа работы),
которая ещё НЕ сделана и НЕ пересекается с открытыми PR и Cursor-ветками.
Контекст (файлы, прочитай все): {ctx}
- issue4.md — план/координация (issue #4); aur_issues.json — открытые issue AUR-* (тексты: `gh` недоступен, читай файлы issue_<n>.md если есть);
- merged_prs.json — недавно влитые PR (что уже сделано, в т.ч. черновики «Неделя 1»); open_prs.json — открытые PR; cursor_branches.txt — ветки Cursor;
- dispatch_state.json — статусы задач диспетчера; queue_ids.txt — уже занятые id; repo — рабочая копия main (можешь смотреть код, docs/PRODUCT_ROADMAP_2026.md).
Правила:
- Задача только из существующих issue AUR-* или плана issue #4; не выдумывай продуктовые фичи. Предпочитай следующий этап («Неделя 2» и т.п.) по issue, у которого «Неделя 1» уже влита, либо issue без PR.
- Запрещено: auth/вход/регистрация/сессии, секреты/токены/API-ключи, деплой/инфраструктура, миграции БД, hooks/guards/redaction, package.json/зависимости.
- Не бери issue, у которого есть открытый PR, Cursor-ветка, или задача диспетчера со статусом done/in_progress/pending/needs-human-review.
- Работа идёт без остановки. Если подходящей новой задачи нет, ОБЯЗАТЕЛЬНО возьми задачу диспетчера со статусом blocked (её черновой PR не считается препятствием) и переделай её заново с учётом замечаний ревью: id = <старый id>-R<n>, в goal укажи номер старого PR и что именно исправить. Если и таких нет — выбери улучшение по плану #4 / открытым issue: тесты, a11y, производительность, баги, документация docs/. Пустой ответ недопустим.
- kind: "feature" (UI в aureon-analytics-web), "web" (мелкая правка там же), "docs" (только docs/), "python" (только с тестами в tests/).
Выведи РОВНО одну строку JSON (последней строкой ответа), без markdown:
{{"id":"AUR-Fxx-W2","priority":0,"kind":"feature","issue":<номер>,"goal":"Issue #<n> [AUR-Fxx] ... — что именно сделать в этом PR","scope":["пути"],"done":["критерии готовности"]}}
"""

def generate_task(st):
    if st.get("autogen_paused"):
        return None
    d = f"{LOGS}/gen-{now():%m%d%H%M}"; os.makedirs(d, exist_ok=True)
    sh("git fetch -q origin && git checkout -q --detach origin/main", cwd=REPO, check=True, timeout=300)
    open(f"{d}/issue4.md", "w").write(gh("issue", "view", "4", "-R", GH_REPO, "--json", "body", "--jq", ".body").stdout)
    iss = json.loads(gh("issue", "list", "-R", GH_REPO, "--state", "open", "--limit", "200", "--search", "AUR- in:title",
                        "--json", "number,title,body").stdout)
    iss = [i for i in iss if re.match(r"\[AUR-", i["title"])]
    json.dump([{"number": i["number"], "title": i["title"]} for i in iss], open(f"{d}/aur_issues.json", "w"), ensure_ascii=False, indent=0)
    for i in iss:
        if i["title"].startswith("[AUR-F"):
            open(f"{d}/issue_{i['number']}.md", "w").write(i["title"] + "\n\n" + (i["body"] or "")[:12000])
    merged = json.loads(gh("pr", "list", "-R", GH_REPO, "--state", "merged", "--limit", "80", "--json", "number,title,headRefName").stdout)
    openp = json.loads(gh("pr", "list", "-R", GH_REPO, "--state", "open", "--limit", "100", "--json", "number,title,headRefName,isDraft,body").stdout)
    json.dump(merged, open(f"{d}/merged_prs.json", "w"), ensure_ascii=False, indent=0)
    json.dump([{k: p[k] for k in ("number", "title", "headRefName", "isDraft")} for p in openp], open(f"{d}/open_prs.json", "w"), ensure_ascii=False, indent=0)
    branches = sh("git ls-remote --heads origin 'cursor/*'", cwd=REPO).stdout
    open(f"{d}/cursor_branches.txt", "w").write(branches)
    json.dump(st["tasks"], open(f"{d}/dispatch_state.json", "w"), ensure_ascii=False, indent=0)
    q = load_queue(); open(f"{d}/queue_ids.txt", "w").write("\n".join(t["id"] for t in q))
    rc, out = codex_exec(GEN_PROMPT.format(ctx=d), REPO, f"gen-{now():%m%d%H%M}", sandbox="read-only")
    sh("git checkout -q --detach origin/main", cwd=REPO)
    task = None
    for line in reversed((out or "").strip().splitlines()):
        line = line.strip().strip("`")
        if line.startswith("{"):
            try: task = json.loads(line); break
            except Exception: pass
    why = validate_generated(task, st, q, iss, openp, branches, merged)
    if why:
        st["gen_fail"] = st.get("gen_fail", 0) + 1
        log(f"AUTOGEN: rejected ({why}); fail #{st['gen_fail']}")
        if st["gen_fail"] >= 3:
            st["gen_fail"] = 0; log("AUTOGEN: 3 failed generations, retrying next cycle (no pause)")
        save_state(st); return None
    st["gen_fail"] = 0
    task["priority"] = max([t.get("priority", 0) for t in q] + [0]) + 1
    task["generated"] = ts()
    task.pop("human", None)
    with open(QUEUE, "a") as f: f.write(json.dumps(task, ensure_ascii=False) + "\n")
    log(f"AUTOGEN: queued {task['id']} (issue #{task.get('issue')}): {task['goal'][:120]}")
    save_state(st)
    return task

def validate_generated(t, st, q, iss, openp, branches, merged):
    if not isinstance(t, dict): return "нет валидной JSON-строки"
    for k in ("id", "kind", "goal", "scope", "done"):
        if not t.get(k): return f"нет поля {k}"
    if t["kind"] not in ("feature", "web", "docs", "python"): return f"kind {t['kind']}"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{2,60}", str(t["id"])): return "плохой id"
    ids = {x["id"].lower() for x in q}
    if t["id"].lower() in ids: return f"id {t['id']} уже есть в очереди"
    text = json.dumps({k: t.get(k) for k in ("id", "goal", "scope", "done")}, ensure_ascii=False)
    m = FORBIDDEN.search(text)
    if m: return f"запрещённая тема: {m.group(0)}"
    issue = t.get("issue")
    if issue is not None:
        try: issue = int(issue); t["issue"] = issue
        except Exception: return "issue не число"
        if issue != 4 and issue not in {i["number"] for i in iss}: return f"issue #{issue} не открытый AUR-*"
        busy = {x.get("issue") for x in q if st["tasks"].get(x["id"], {}).get("status", "pending") in ("done", "in_progress", "pending", "needs-human-review")}
        if issue != 4 and issue in busy: return f"issue #{issue} уже done/in_progress/в очереди"
        title = next((i["title"] for i in iss if i["number"] == issue), "")
        tag = re.match(r"\[(AUR-[A-Z]\d+)\]", title)
        tag = tag.group(1) if tag else None
        for p in openp:
            hay = f"{p['title']} {p['headRefName']} {(p.get('body') or '')[:600]}"
            if re.search(rf"#{issue}\b", hay) or (tag and re.search(rf"{tag}(?!\d)", hay, re.I)):
                return f"пересекается с открытым PR #{p['number']}"
        merged_heads = {p["headRefName"] for p in merged}
        live = [b.split("refs/heads/")[-1] for b in branches.splitlines() if "refs/heads/" in b]
        live = [b for b in live if b not in merged_heads]
        if tag and any(re.search(rf"{tag}(?!\d)", b, re.I) for b in live):
            return f"есть активная Cursor-ветка для {tag}"
    return None

def next_task(st):
    for t in load_queue():
        s = st["tasks"].get(t["id"], {})
        if s.get("status", "pending") == "pending" or (s.get("status") == "in_progress"):
            if s.get("attempts", 0) >= 3:
                set_task(st, t["id"], status="blocked", note="3 попытки без результата"); continue
            return t
    return None

def apply_control(st):
    """control.json: {"autogen_paused": null|"reason", "requeue": [ids]} — applied by the runner itself, then removed."""
    cf = f"{BASE}/control.json"
    if not os.path.exists(cf): return
    try: c = json.load(open(cf))
    except Exception as e:
        log(f"control.json unreadable: {e}"); os.rename(cf, cf + ".bad"); return
    if "autogen_paused" in c:
        st["autogen_paused"] = c["autogen_paused"]; st["consec_blocked"] = 0; st["gen_fail"] = 0
        log(f"CONTROL: autogen_paused={c['autogen_paused']}")
    for tid in c.get("requeue", []):
        if tid in st["tasks"]:
            st["tasks"][tid].update(status="pending", attempts=0, note=f"requeue via control.json {ts()}")
            log(f"CONTROL: requeue {tid}")
    os.remove(cf); save_state(st)

def cycle(max_tasks=50):
    os.makedirs(LOGS, exist_ok=True); os.makedirs(WT, exist_ok=True)
    lf = open(f"{BASE}/dispatch.lock", "w")
    try: fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("another runner holds the lock"); return
    st = load_state()
    if (st.get("autogen_paused") or "").startswith("3 "):
        st["autogen_paused"] = None; st["consec_blocked"] = 0
        log("AUTOGEN: unpaused (docs-blocked no longer counted)")
    st["mig_docs_pause"] = True
    for _ in range(max_tasks):
        apply_control(st)
        ok, why = limits_gate(st)
        if not ok:
            if st.get("blocked_reason") != why: log(f"PAUSE: {why}")
            st["blocked_reason"] = why; save_state(st); return
        st["blocked_reason"] = None
        t = next_task(st)
        if not t:
            if generate_task(st):
                t = next_task(st)
        if not t:
            if st.get("current") is not None or st.get("idle") is not True:
                log("queue empty" + (f"; autogen paused: {st['autogen_paused']}" if st.get("autogen_paused") else "; autogen gave nothing"))
                st["idle"] = True; save_state(st)
            return
        st["idle"] = False
        try:
            process(t, st)
        except Exception as e:
            log(f"{t['id']}: ERROR {str(e)[:500]}")
            st["current"] = None
            set_task(st, t["id"], status="pending", note=f"ошибка: {str(e)[:200]}")
            return

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "cycle"
    if cmd == "cycle": cycle(int(sys.argv[2]) if len(sys.argv) > 2 else 50)
    elif cmd == "limits":
        st = load_state(); print(limits_gate(st)); print(json.dumps(st["limits"], ensure_ascii=False)); save_state(st)
    elif cmd == "render": render_md(load_state())

