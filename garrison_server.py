"""위수 협의 도우미 로컬 서버: out/ 의 페이지를 보여 주고, 조작 화면 → OBS 오버레이로 상태를 전달한다.

  python garrison_server.py            # http://127.0.0.1:8770 (이 PC에서만)
  python garrison_server.py --lan      # 같은 와이파이의 휴대폰에서도 조작 (방화벽에서 허용 필요)

  조작 화면      http://127.0.0.1:8770/garrison.html          (브라우저나 OBS '사용자 지정 브라우저 도크')
  도크용 어두운  http://127.0.0.1:8770/garrison.html?dock
  OBS 오버레이   http://127.0.0.1:8770/garrison.html?obs       (OBS '브라우저' 소스, 배경 투명)
                 ?obs&layout=h  가로 띠 / &s=1.3 크기 / &w=520 폭

  /state  GET  → {"relay": true, "state": 마지막 상태 또는 null}
          POST ← 조작 화면이 바뀔 때마다 보내는 상태(JSON, 64KB 이하). 저장은 메모리에만.
  게임에는 아무 입력도 보내지 않는다.
"""

import argparse
import json
import socket
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out"
MAX_BODY = 64 * 1024

_state = {"state": None}
_lock = threading.Lock()


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):   # 폴링 로그로 창이 넘치지 않게
        pass

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.split("?")[0] == "/state":
            with _lock:
                return self._json(200, {"relay": True, "state": _state["state"]})
        if self.path in ("/", ""):
            self.send_response(302)
            self.send_header("Location", "/garrison.html")
            self.end_headers()
            return
        return super().do_GET()

    def do_POST(self):
        if self.path.split("?")[0] != "/state":
            return self._json(404, {"error": "not found"})
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > MAX_BODY:
            return self._json(413, {"error": "too large"})
        try:
            st = json.loads(self.rfile.read(n).decode("utf-8"))
            if not isinstance(st, dict):
                raise ValueError
        except Exception:
            return self._json(400, {"error": "bad json"})
        with _lock:
            _state["state"] = st
        return self._json(200, {"ok": True})


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))   # 실제로 보내지 않음, 내 주소만 알아냄
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def main():
    ap = argparse.ArgumentParser(description="위수 협의 도우미 로컬 서버 (OBS 오버레이 연결)")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--lan", action="store_true", help="같은 네트워크의 다른 기기(휴대폰)에서도 접속 허용")
    a = ap.parse_args()
    if not (OUT / "garrison.html").exists():
        raise SystemExit("out/garrison.html 이 없습니다. 먼저 python build_garrison.py")
    host = "0.0.0.0" if a.lan else "127.0.0.1"
    srv = ThreadingHTTPServer((host, a.port), partial(Handler, directory=str(OUT)))
    base = f"http://127.0.0.1:{a.port}"
    print("위수 협의 도우미 서버 시작 (끄려면 Ctrl+C)")
    print(f"  조작 화면     {base}/garrison.html")
    print(f"  OBS 도크용    {base}/garrison.html?dock")
    print(f"  OBS 오버레이  {base}/garrison.html?obs   (가로 띠: ?obs&layout=h)")
    if a.lan:
        print(f"  휴대폰 조작   http://{lan_ip()}:{a.port}/garrison.html")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
