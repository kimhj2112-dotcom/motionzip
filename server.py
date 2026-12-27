"""MotionZip - Meta AI / Gemini 무료 영상·모션그래픽 수집기 (표준 라이브러리만 사용)

실행:  python server.py   ->  http://127.0.0.1:8765 이 자동으로 열립니다.
"""
import json
import mimetypes
import os
import re
import shutil
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from update_prompts import FILE_LOCK as PROMPT_LOCK, Updater

ROOT = Path(__file__).resolve().parent
VIDEO_DIR = ROOT / "videos"
IMAGE_DIR = ROOT / "images"  # 프롬프트 대표 이미지 (GitHub에 함께 올림)
DATA_DIR = ROOT / "data"
LIB_FILE = DATA_DIR / "library.json"
PROMPT_FILE = DATA_DIR / "prompts.json"
DOWNLOADS = Path.home() / "Downloads"
VIDEO_EXT = {".mp4", ".webm", ".mov", ".m4v", ".gif", ".mkv"}
MAX_BYTES = 1024 * 1024 * 1024  # 1GB
PORT = 8765
LOCK = threading.Lock()
UPDATER = Updater()

VIDEO_DIR.mkdir(exist_ok=True)
DATA_DIR.mkdir(exist_ok=True)


def load_lib():
    if LIB_FILE.exists():
        return json.loads(LIB_FILE.read_text(encoding="utf-8"))
    return []


def save_lib(items):
    tmp = LIB_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(LIB_FILE)


def safe_name(name, ext):
    name = re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("._")[:60] or "video"
    cand = VIDEO_DIR / f"{name}{ext}"
    i = 2
    while cand.exists():
        cand = VIDEO_DIR / f"{name}_{i}{ext}"
        i += 1
    return cand


def sync_folder():
    """videos 폴더에 직접 넣은 파일도 목록에 자동 등록, 사라진 파일은 표시."""
    with LOCK:
        items = load_lib()
        known = {it.get("file") for it in items if it.get("file")}
        changed = False
        for f in sorted(VIDEO_DIR.iterdir()):
            if f.suffix.lower() in VIDEO_EXT and f.name not in known:
                items.append(new_item(title=f.stem, source="other", file=f.name))
                changed = True
        for it in items:
            missing = bool(it.get("file")) and not (VIDEO_DIR / it["file"]).exists()
            if it.get("missing") != missing:
                it["missing"] = missing
                changed = True
        if changed:
            save_lib(items)
        return items


def new_item(title, source, file=None, url=None, prompt=""):
    return {
        "id": uuid.uuid4().hex[:10],
        "title": title,
        "source": source,
        "file": file,
        "url": url,
        "prompt": prompt,
        "added": time.strftime("%Y-%m-%d %H:%M"),
    }


def try_download(url, title):
    """URL이 실제 영상 파일이면 videos/ 에 저장하고 파일명을 반환. 아니면 None."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 MotionZip"})
    with urllib.request.urlopen(req, timeout=30) as r:
        ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        path_ext = Path(urllib.parse.urlparse(r.geturl()).path).suffix.lower()
        if not (ctype.startswith("video/") or ctype == "image/gif" or path_ext in VIDEO_EXT):
            return None
        ext = path_ext if path_ext in VIDEO_EXT else (mimetypes.guess_extension(ctype) or ".mp4")
        dest = safe_name(title, ext)
        part = dest.with_suffix(dest.suffix + ".part")
        size = 0
        with open(part, "wb") as fh:
            while chunk := r.read(1024 * 256):
                size += len(chunk)
                if size > MAX_BYTES:
                    fh.close()
                    part.unlink(missing_ok=True)
                    raise ValueError("1GB를 넘는 파일은 받지 않습니다")
                fh.write(chunk)
        part.replace(dest)
        return dest.name


def download_candidates(days=7):
    """최근 N일 동안 다운로드 폴더에 생긴 영상 파일 목록."""
    if not DOWNLOADS.exists():
        return []
    cutoff = time.time() - days * 86400
    imported = {it.get("origin") for it in load_lib()}
    out = []
    for f in DOWNLOADS.iterdir():
        if f.is_file() and f.suffix.lower() in VIDEO_EXT and f.stat().st_mtime >= cutoff:
            low = f.name.lower()
            guess = "gemini" if ("gemini" in low or "veo" in low) else ("meta" if "meta" in low else "other")
            out.append({
                "name": f.name,
                "size": f.stat().st_size,
                "mtime": time.strftime("%m-%d %H:%M", time.localtime(f.stat().st_mtime)),
                "guess": guess,
                "imported": str(f) in imported,
            })
    return sorted(out, key=lambda x: x["mtime"], reverse=True)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    # ---------- helpers ----------
    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def send_file(self, path: Path):
        if not path.is_file():
            return self.send_error(404)
        size = path.stat().st_size
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        m = re.match(r"bytes=(\d*)-(\d*)", rng or "")
        if m and size:
            if m.group(1):
                start = int(m.group(1))
                if m.group(2):
                    end = min(int(m.group(2)), size - 1)
            elif m.group(2):
                start = max(0, size - int(m.group(2)))
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        length = max(0, end - start + 1)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text") else ""))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        self.end_headers()
        with open(path, "rb") as fh:
            fh.seek(start)
            left = length
            try:
                while left > 0:
                    chunk = fh.read(min(1024 * 512, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
                pass

    # ---------- routes ----------
    def do_GET(self):
        p = urllib.parse.unquote(urllib.parse.urlparse(self.path).path)
        if p in ("/", "/index.html"):
            return self.send_file(ROOT / "index.html")
        if p == "/api/library":
            return self.send_json(sync_folder())
        if p == "/api/prompts":
            with PROMPT_LOCK:
                return self.send_json(json.loads(PROMPT_FILE.read_text(encoding="utf-8")))
        if p == "/api/update":
            return self.send_json(UPDATER.status())
        m = re.fullmatch(r"/p/([A-Za-z0-9_-]{1,20})/?", p)
        if m:  # 프롬프트 공유용 짧은 주소 → 그 프롬프트가 펼쳐진 화면으로
            self.send_response(302)
            self.send_header("Location", f"/#p={m.group(1)}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if p == "/api/today":
            f = DATA_DIR / "today.json"
            return self.send_json(json.loads(f.read_text(encoding="utf-8")) if f.exists() else None)
        if p == "/api/downloads":
            return self.send_json(download_candidates())
        if p.startswith("/images/"):
            f = (IMAGE_DIR / p[len("/images/"):]).resolve()
            if f.parent != IMAGE_DIR.resolve():
                return self.send_error(403)
            return self.send_file(f)
        if p.startswith("/videos/"):
            f = (VIDEO_DIR / p[len("/videos/"):]).resolve()
            if f.parent != VIDEO_DIR:
                return self.send_error(403)
            return self.send_file(f)
        self.send_error(404)

    def do_POST(self):
        p = urllib.parse.urlparse(self.path).path
        try:
            data = self.read_json()
            if p == "/api/add":
                return self.api_add(data)
            if p == "/api/import":
                return self.api_import(data)
            if p == "/api/delete":
                return self.api_delete(data)
            if p == "/api/reveal":
                return self.api_reveal(data)
            if p == "/api/update":
                ok, msg = UPDATER.start()
                return self.send_json({"ok": ok, "error": msg}, 200 if ok else 409)
            if p == "/api/update/cancel":
                return self.send_json({"ok": UPDATER.cancel()})
            self.send_error(404)
        except Exception as e:  # noqa
            self.send_json({"ok": False, "error": str(e)}, 500)

    def api_add(self, d):
        url = (d.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            return self.send_json({"ok": False, "error": "http(s) 주소를 넣어주세요"}, 400)
        title = (d.get("title") or "").strip() or Path(urllib.parse.urlparse(url).path).stem or "video"
        source = d.get("source") or "other"
        file, note = None, ""
        try:
            file = try_download(url, title)
            if not file:
                note = "영상 파일 주소가 아니어서 링크로 저장했습니다 (클릭 시 원본 페이지가 열립니다)"
        except Exception as e:  # noqa
            note = f"다운로드 실패 → 링크로 저장: {e}"
        item = new_item(title, source, file=file, url=url, prompt=d.get("prompt", ""))
        with LOCK:
            items = load_lib()
            items.append(item)
            save_lib(items)
        self.send_json({"ok": True, "downloaded": bool(file), "note": note, "item": item})

    def api_import(self, d):
        name = d.get("name", "")
        src = (DOWNLOADS / name).resolve()
        if src.parent != DOWNLOADS.resolve() or not src.is_file() or src.suffix.lower() not in VIDEO_EXT:
            return self.send_json({"ok": False, "error": "파일을 찾을 수 없습니다"}, 400)
        title = d.get("title") or src.stem
        dest = safe_name(title, src.suffix.lower())
        shutil.copy2(src, dest)  # 원본은 다운로드 폴더에 그대로 둠
        item = new_item(title, d.get("source") or "other", file=dest.name, prompt=d.get("prompt", ""))
        item["origin"] = str(src)
        with LOCK:
            items = load_lib()
            items.append(item)
            save_lib(items)
        self.send_json({"ok": True, "item": item})

    def api_delete(self, d):
        with LOCK:
            items = load_lib()
            keep = [it for it in items if it["id"] != d.get("id")]
            gone = [it for it in items if it["id"] == d.get("id")]
            if gone and d.get("removeFile") and gone[0].get("file"):
                (VIDEO_DIR / gone[0]["file"]).unlink(missing_ok=True)
            save_lib(keep)
        self.send_json({"ok": True})

    def api_reveal(self, d):
        target = VIDEO_DIR
        for it in load_lib():
            if it["id"] == d.get("id") and it.get("file"):
                target = VIDEO_DIR / it["file"]
        if sys.platform == "win32":
            if target.is_file():
                os.system(f'explorer /select,"{target}"')
            else:
                os.startfile(target)
        self.send_json({"ok": True})


def main():
    if not LIB_FILE.exists():
        save_lib([])
    url = f"http://127.0.0.1:{PORT}"
    import socket
    with socket.socket() as s:
        s.settimeout(0.5)
        already = s.connect_ex(("127.0.0.1", PORT)) == 0
    try:
        if already:
            raise OSError("in use")
        ThreadingHTTPServer.allow_reuse_address = False
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:  # 이미 실행 중이면 창만 열기
        print("이미 실행 중입니다:", url)
        if "--no-browser" not in sys.argv:
            webbrowser.open(url)
        return
    print(f"MotionZip 실행 중: {url}  (종료: Ctrl+C)")
    print(f"영상 저장 폴더: {VIDEO_DIR}")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
