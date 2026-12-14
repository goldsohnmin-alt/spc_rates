"""PC 보충 실행: GitHub 실행에서 평가사(주로 NICE) 조회에 실패한 날짜를 이 PC에서 다시 만들어 올린다.

왜: 2026-11-19부터 NICE가 GitHub 서버 접속을 막았다. 이 PC(한국 인터넷)에서는 열린다.
충돌 방지:
  1) GitHub 실행이 돌고 있으면 끝날 때까지 기다린다(최대 WAIT_MAX 분).
  2) 시작 전·올리기 직전에 최신 결과를 받는다(git pull --rebase --autostash).
  3) '조회 실패'·'최근 평가 문서 없음' 줄이 있는 날짜만 다시 만든다(다른 날짜는 그대로).
  4) docs/·state/ 만 커밋한다(코드는 건드리지 않는다).
실행:  .venv\\Scripts\\python pc_fill.py        (작업 스케줄러용: run_pc_fill.bat)
기록:  output\\pc_fill.log (bat 로 실행할 때)

과거분 모드(PC_BACKFILL=1, run_pc_backfill.bat):
  2026-11-27부터 KOFIA가 GitHub 서버를 막아 GitHub 백필이 멈췄다. 이 PC가 하루 여러 번 나눠 채운다.
  - 아직 없는 날짜를 최근부터 거꾸로 BACKFILL_FROM(기본 2021-12-01)까지, 한 번에 RUN_MINUTES(기본 80)분.
  - 아침 06:00~09:59에는 돌지 않는다(매일 보충 실행이 먼저).
  - NICE가 막혀 있으면 돌지 않고 12시간 쉰다(output\\backfill_pause.txt). 계속 두드리면 이 PC 인터넷까지 막힐 수 있어서다.
  - 보충 실행과 동시에 돌지 않도록 output\\pc_run.lock 으로 서로 기다리거나 건너뛴다.

연속 실행(PC_CONTINUOUS=1, 2026-12-04부터 이 방식. 예약 없이 사용자가 요청할 때 작업을 수동으로 시작):
  - RUN_MINUTES(80분)씩 채우고 올리기를 되풀이한다. 도는 동안 PC가 잠들지 않게 한다.
  - 멈추는 때: output\\backfill_stop.txt 가 생기면(사용자 '멈춰'), 다음 07:30이 되면(아침 보충 실행 전),
    더 채울 날짜가 없으면, NICE가 막히면, 한 번 실행이 연달아 3번 실패하면.
"""
from __future__ import annotations

import datetime as dt
import faulthandler
import json
import os
import subprocess
import sys
import socket
import threading
import time
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
REPO = "goldsohnmin-alt/spc_rates"
WAIT_MAX = 90      # 분
POLL = 120         # 초
NET_MAX = 60       # 분. 인터넷이 안 될 때 기다리는 최대 시간(작업 스케줄러 시간 제한 안에서)
BACKFILL = os.environ.get("PC_BACKFILL") == "1"
LOCK = os.path.join(BASE, "output", "pc_run.lock")
LOCK_STALE = 5 * 60   # 분. 이보다 오래된 잠금은 꺼진 실행이 남긴 것으로 본다
PAUSE_FILE = os.path.join(BASE, "output", "backfill_pause.txt")
CONTINUOUS = BACKFILL and os.environ.get("PC_CONTINUOUS") == "1"
STOP_FILE = os.path.join(BASE, "output", "backfill_stop.txt")
END_AT = dt.time(7, 30)   # 연속 실행은 다음 이 시각 전에 끝낸다(아침 보충 실행 07:30, 업무 시작 08:00 전)
changed = False           # 마지막 _run() 이 새 결과를 만들었는가


def log(*a):
    print(dt.datetime.now().strftime("%Y-%m-%d %H:%M"), *a, flush=True)


def git(*args, check=True) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", *args], cwd=BASE, capture_output=True, text=True, encoding="utf-8")
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(args)} 실패: {r.stderr.strip() or r.stdout.strip()}")
    return r


def actions_running() -> bool:
    """이 저장소의 GitHub 실행 중 돌고 있거나 대기 중인 것이 있는지(공개 API, 로그인 불필요)."""
    url = f"https://api.github.com/repos/{REPO}/actions/runs?per_page=10"
    req = urllib.request.Request(url, headers={"User-Agent": "spc-rates-pc-fill", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        runs = json.load(r)["workflow_runs"]
    return any(x["status"] in ("in_progress", "queued", "waiting") and x["name"].startswith("spc-rates")
               for x in runs)


def online() -> bool:
    """인터넷이 되는가(GitHub 주소를 찾고 접속까지 되는지 10초 안에 확인)."""
    try:
        socket.create_connection(("api.github.com", 443), timeout=10).close()
        return True
    except OSError:
        return False


def wait_online() -> bool:
    """인터넷이 될 때까지 1분마다 다시 확인한다(최대 NET_MAX 분, PC가 잠든 시간도 포함).
    2026-11-24: 로그인 직후 인터넷이 안 잡혀 'GitHub 실행 중'으로 잘못 알고 기다리다 끝난 일이 있었다."""
    start = time.time()
    while not online():
        if time.time() - start >= NET_MAX * 60:
            return False
        log(f"인터넷 연결이 안 되어 1분 뒤 다시 확인합니다 ({int(time.time() - start) // 60}분)")
        time.sleep(60)
    if time.time() - start > 5:
        log("인터넷이 연결되었습니다.")
    return True


def wait_for_actions() -> bool:
    start = time.time()
    while True:
        if not wait_online():
            log(f"인터넷이 {NET_MAX}분 넘게 연결되지 않아 이번에는 건너뜁니다.")
            return False
        try:
            if not actions_running():
                return True
            log(f"GitHub 실행이 돌고 있어 기다립니다 ({int(time.time() - start) // 60}분)")
        except Exception as e:      # 인터넷은 되는데 확인을 못 하면(GitHub 응답 문제) 안전하게 기다린다
            log("GitHub 실행 상태 확인 실패:", e)
        if time.time() - start >= WAIT_MAX * 60:
            log(f"GitHub 실행이 {WAIT_MAX}분 넘게 끝나지 않아 이번에는 건너뜁니다.")
            return False
        time.sleep(POLL)


def take_lock(wait_min: int) -> bool:
    """보충 실행과 과거분 실행이 동시에 돌지 않게 잠근다. wait_min 분까지 기다리고, 못 잡으면 False."""
    os.makedirs(os.path.dirname(LOCK), exist_ok=True)
    start = time.time()
    while True:
        try:
            fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{os.getpid()} {dt.datetime.now():%Y-%m-%d %H:%M} {'backfill' if BACKFILL else 'fill'}".encode())
            os.close(fd)
            return True
        except FileExistsError:
            age = (time.time() - os.path.getmtime(LOCK)) / 60
            if age > LOCK_STALE:
                log(f"{age:.0f}분 된 잠금 파일을 지웁니다(꺼진 실행이 남긴 것).")
                os.remove(LOCK)
                continue
            if time.time() - start >= wait_min * 60:
                return False
            log("다른 PC 실행이 돌고 있어 기다립니다.")
            time.sleep(POLL)


def drop_lock():
    try:
        os.remove(LOCK)
    except OSError:
        pass


def watchdog(minutes: float) -> threading.Timer:
    """수집이 minutes 분을 넘기면 어디서 멈췄는지 로그에 남기고 이 실행(Chrome 포함)을 끝낸다.
    2026-12-03 16:18: 인터넷이 불안정할 때 과거분 실행이 아무 기록 없이 멈춰 PC가 잠들 때까지 2시간 가까이 멈춰 있었다.
    이미 끝낸 날짜는 저장돼 있으므로, 다음 실행이 docs/·state/ 를 함께 커밋한다."""
    def fire():
        log(f"수집이 {minutes:.0f}분을 넘겨 멈춘 것으로 보고 끝냅니다. 멈춘 곳:")
        faulthandler.dump_traceback(file=sys.stdout, all_threads=True)
        sys.stdout.flush()
        drop_lock()
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(os.getpid())], capture_output=True)
        os._exit(1)
    t = threading.Timer(minutes * 60, fire)
    t.daemon = True
    t.start()
    return t


def backfill_ready() -> bool:
    """과거분 모드를 이번에 돌려도 되는가: 아침 시간·쉬는 기간·NICE 접속을 본다."""
    now = dt.datetime.now()
    if 6 <= now.hour < 10 and not CONTINUOUS:
        log("아침 06:00~09:59에는 과거분을 채우지 않습니다(매일 보충 실행이 먼저).")
        return False
    if os.path.exists(PAUSE_FILE):
        with open(PAUSE_FILE, encoding="utf-8") as f:
            until = dt.datetime.fromisoformat(f.read().split()[0])
        if now < until:
            log(f"NICE 차단으로 {until:%m-%d %H:%M}까지 과거분을 쉽니다.")
            return False
        os.remove(PAUSE_FILE)
    # 잠자기에서 깨어난 직후에는 인터넷이 아직 안 붙어 있다. 이것을 NICE 차단으로 오해하지 않게 먼저 기다린다
    # (2026-12-03 13:08: 깨어난 지 몇 초 만에 돌아 ConnectionError → 12시간 쉼으로 잘못 들어감)
    if not wait_online():
        log(f"인터넷이 {NET_MAX}분 넘게 연결되지 않아 이번에는 건너뜁니다.")
        return False
    sys.path.insert(0, BASE)
    import agencies
    if not agencies.probe_nice():
        until = now + dt.timedelta(hours=12)
        with open(PAUSE_FILE, "w", encoding="utf-8") as f:
            f.write(f"{until.isoformat(timespec='minutes')} {agencies.NICE_OFF}\n")
        log(f"{agencies.NICE_OFF}. 이 PC 인터넷까지 막히지 않게 {until:%m-%d %H:%M}까지 과거분을 쉽니다.")
        return False
    return True


def keep_awake(on: bool):
    """도는 동안 PC가 잠들지 않게 한다(화면은 꺼져도 됨). 덮개를 닫으면 이것과 상관없이 잠든다."""
    try:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | (0x00000001 if on else 0))
    except Exception:  # noqa: BLE001
        pass


def continuous() -> int:
    now = dt.datetime.now()
    end = dt.datetime.combine(now.date(), END_AT)
    if now >= end - dt.timedelta(minutes=20):
        end += dt.timedelta(days=1)
    if os.path.exists(STOP_FILE):
        os.remove(STOP_FILE)
    log(f"PC 과거분 연속 실행 시작 (멈춤 요청이 없으면 {end:%m-%d %H:%M} 전에 끝냄)")
    keep_awake(True)
    fails, why = 0, ""
    try:
        while True:
            left = (end - dt.datetime.now()).total_seconds() / 60 - 15   # 올리기 여유 15분
            if os.path.exists(STOP_FILE):
                why = "멈춤 요청"
                break
            if left < 20:
                why = f"{END_AT:%H:%M} 전 종료 시각"
                break
            if not backfill_ready():
                why = "준비 안 됨(NICE 차단 또는 인터넷)"
                break
            if not take_lock(120):
                why = "보충 실행이 120분 넘게 끝나지 않음"
                break
            os.environ["RUN_MINUTES"] = str(int(min(80, left - 10)))
            os.environ["STOP_FILE"] = STOP_FILE
            try:
                rc = _run()
                fails = 0 if rc == 0 else fails + 1
            except Exception as e:  # noqa: BLE001
                log("이번 차례 실패:", e)
                if os.path.isdir(os.path.join(BASE, ".git", "rebase-merge")) or os.path.isdir(os.path.join(BASE, ".git", "rebase-apply")):
                    git("rebase", "--abort", check=False)
                fails += 1
            finally:
                drop_lock()
            if fails >= 3:
                why = "연달아 3번 실패"
                break
            if os.path.exists(STOP_FILE):
                why = "멈춤 요청"
                break
            if fails == 0 and not changed:
                why = "더 채울 날짜 없음"
                break
            if fails:
                time.sleep(600)
    finally:
        keep_awake(False)
    log(f"PC 과거분 연속 실행 끝: {why}")
    return 0 if fails < 3 else 1


def main() -> int:
    if CONTINUOUS:
        return continuous()
    log("PC 과거분 실행 시작" if BACKFILL else "PC 보충 실행 시작")
    if BACKFILL and not backfill_ready():
        return 0
    # 과거분은 보충 실행이 돌고 있으면 이번 차례를 건너뛴다. 보충 실행은 과거분이 끝날 때까지 기다린다.
    if not take_lock(0 if BACKFILL else 120):
        log("다른 PC 실행이 돌고 있어 이번에는 건너뜁니다." if BACKFILL else "과거분 실행이 120분 넘게 끝나지 않아 건너뜁니다.")
        return 0 if BACKFILL else 1
    try:
        return _run()
    finally:
        drop_lock()


def _run() -> int:
    global changed
    changed = False
    if not wait_for_actions():
        return 1
    git("pull", "--rebase", "--autostash", "-q")

    if BACKFILL:
        os.environ.update(BACKFILL_DAYS=os.environ.get("BACKFILL_DAYS", "60"),
                          BACKFILL_FROM=os.environ.get("BACKFILL_FROM", "2021-12-01"),
                          RUN_MINUTES=os.environ.get("RUN_MINUTES", "80"),
                          REDO_DAYS=os.environ.get("REDO_DAYS", "5"))
    else:
        os.environ.update(REDO_ONLY="1", REDO_DAYS=os.environ.get("REDO_DAYS", "20"), RUN_MINUTES="60")
    sys.path.insert(0, BASE)
    import run_daily
    dog = watchdog(float(os.environ["RUN_MINUTES"]) + 30)
    try:
        run_daily.main()
    finally:
        dog.cancel()

    if not git("status", "--porcelain", "--", "docs", "state").stdout.strip():
        log("바뀐 결과가 없습니다.")
        return 0
    # data.json 은 실행 시각만 바뀌어도 달라진다. 연속 실행이 '다시 조회'만 되풀이하며 멈추지 않는 일이 없게
    # history.json·state/ 가 바뀌었을 때만 새 결과로 본다(2026-12-14 09:27~09:51 최근 3일만 1~2분마다 되풀이).
    changed = bool(git("status", "--porcelain", "--", "docs/history.json", "state").stdout.strip())
    git("add", "--", "docs", "state")
    git("commit", "-q", "-m", f"PC {'backfill' if BACKFILL else 'fill'} {dt.date.today().isoformat()}")
    if not wait_for_actions():
        log("올리기 직전 GitHub 실행이 끝나지 않아, 커밋만 해 두었습니다. 다음 실행 때 함께 올라갑니다.")
        return 1
    git("pull", "--rebase", "--autostash", "-q")
    git("push", "-q")
    log("올렸습니다.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        log("실패:", e)
        # 끝나지 않은 rebase 가 남지 않게 정리
        if os.path.isdir(os.path.join(BASE, ".git", "rebase-merge")) or os.path.isdir(os.path.join(BASE, ".git", "rebase-apply")):
            git("rebase", "--abort", check=False)
        sys.exit(1)
