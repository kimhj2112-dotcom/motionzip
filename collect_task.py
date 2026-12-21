"""예약 실행용: 오늘의 수집 지시(프롬프트 3개)를 고르고 MotionZip을 열어줍니다.
Windows 작업 스케줄러가 매주 화·목·토 10:00에 실행합니다.
"""
import json
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
PER_DAY = 3
PORT = 8765


def pick():
    prompts = json.loads((DATA / "prompts.json").read_text(encoding="utf-8"))["prompts"]
    log_file = DATA / "schedule_log.json"
    log = json.loads(log_file.read_text(encoding="utf-8")) if log_file.exists() else []
    last = {}  # 프롬프트 번호 -> 마지막으로 지시된 순번
    for n, entry in enumerate(log):
        for i in entry["idx"]:
            last[i] = n
    # 한 번도 안 한 것 → 오래전에 한 것 순서로, 분류가 겹치지 않게 선택
    order = sorted(range(len(prompts)), key=lambda i: (last.get(i, -1), i))
    chosen, cats = [], set()
    for i in order:
        if prompts[i]["cat"] not in cats:
            chosen.append(i)
            cats.add(prompts[i]["cat"])
        if len(chosen) == PER_DAY:
            break
    today = {"date": time.strftime("%Y-%m-%d %H:%M"), "idx": chosen}
    log.append(today)
    log_file.write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
    (DATA / "today.json").write_text(json.dumps(today, ensure_ascii=False, indent=2), encoding="utf-8")


def server_running():
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def main():
    pick()
    if not server_running():
        exe = Path(sys.executable)
        pyw = exe.with_name("pythonw.exe")
        subprocess.Popen(
            [str(pyw if pyw.exists() else exe), str(ROOT / "server.py"), "--no-browser"],
            cwd=ROOT,
            creationflags=0x00000008 | 0x00000200,  # DETACHED_PROCESS | NEW_PROCESS_GROUP
        )
        for _ in range(20):
            if server_running():
                break
            time.sleep(0.5)
    webbrowser.open(f"http://127.0.0.1:{PORT}/#today")


if __name__ == "__main__":
    main()
