"""Pi C 웹 서버: 모니터링 웹(web/dist) + 중앙 기록 CSV(logs/) 내려받기.

  /                      web/dist (python -m http.server 와 같음)
  /logs/index.json       {"today": Pi C 오늘 날짜, "files": [...]}  (웹 기록 패널의 날짜 고르기용)
  /logs/2026-12-02.csv   첨부 다운로드 (원본 이름). 웹 기록 패널이 읽어서 그리기도 한다
  그 밖의 /logs 주소     404 (목록 페이지는 따로 두지 않는다. 날짜 고르기는 웹 기록 패널에서)

- 파일 이름은 YYYY-MM-DD.csv 만 받고, 실제 경로가 logs/ 안일 때만 준다 (../, %2e%2e, %2f 모두 막힘).
- 기록은 계속 바뀌므로 /logs 아래 응답은 오류(404)까지 모두 Cache-Control: no-store.
- index.json 의 파일 목록에는 내려받을 수 있는 파일만 나온다 (다운로드와 같은 검사).
- "오늘"은 이 서버(Pi C)의 날짜다. 중앙(central/eventlog.py)이 파일 이름을 정하는 기준과 같다.
- 파이썬 기본 기능만 쓴다.

실행 (레포 맨 위에서): python3 deploy/web_server.py   (포트 PORT=8080, 폴더 WEB_DIR=web/dist, LOG_DIR=logs)
"""

import io
import json
import os
import re
import time
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

PORT = int(os.getenv("PORT", "8080"))
WEB_DIR = os.path.abspath(os.getenv("WEB_DIR", "web/dist"))
LOG_DIR = os.path.abspath(os.getenv("LOG_DIR", "logs"))   # 중앙과 같은 LOG_DIR 을 써야 한다
LOG_NAME = re.compile(r"\d{4}-\d{2}-\d{2}\.csv")          # 중앙이 만드는 파일 이름


def log_files():
    """내려받을 수 있는 기록 이름 (새 것부터). 다운로드와 같은 검사(log_path)를 거친 것만. 폴더가 없으면 빈 목록."""
    try:
        names = os.listdir(LOG_DIR)
    except OSError:
        return []
    return sorted((n for n in names if log_path(n) is not None), reverse=True)


def log_path(name):
    """요청한 이름이 기록 파일이면 실제 경로, 아니면 None."""
    if not LOG_NAME.fullmatch(name):
        return None
    path = os.path.realpath(os.path.join(LOG_DIR, name))
    root = os.path.realpath(LOG_DIR)
    if os.path.commonpath([path, root]) != root or not os.path.isfile(path):
        return None                                        # 바로가기(링크)로 밖을 가리키는 경우도 막음
    return path


class Handler(SimpleHTTPRequestHandler):
    no_store = False   # /logs 아래 요청이면 True: 성공·오류 응답 모두 Cache-Control: no-store

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=WEB_DIR, **kwargs)

    def end_headers(self):
        # 헤더를 보내는 마지막 단계에서 붙여서, 404 같은 오류 응답에도 빠지지 않게 한다
        # (오늘 CSV 가 생기기 전에 연 404 를 브라우저가 기억하면, 생긴 뒤에도 못 받는다)
        if self.no_store:
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def send_head(self):
        # GET, HEAD 둘 다 여기를 지난다. 경로는 디코딩한 뒤에 판단한다 (%2e%2e 등)
        path = unquote(urlsplit(self.path).path)
        self.no_store = path == "/logs" or path.startswith("/logs/")
        if path == "/logs":
            self.send_error(HTTPStatus.NOT_FOUND)
            return None
        if path.startswith("/logs/"):
            return self.send_log(path[len("/logs/"):])
        return super().send_head()

    def list_directory(self, path):
        # web/dist 안의 폴더 목록은 보여 주지 않는다
        self.send_error(HTTPStatus.NOT_FOUND)
        return None

    def send_bytes(self, body, ctype, extra=None):
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        return io.BytesIO(body)

    def send_log(self, name):
        if name == "index.json":
            body = json.dumps({"today": time.strftime("%Y-%m-%d"), "files": log_files()})
            return self.send_bytes(body.encode("utf-8"), "application/json")

        path = log_path(name)
        if path is None:
            self.send_error(HTTPStatus.NOT_FOUND)
            return None
        try:
            with open(path, "rb") as f:
                body = f.read()
        except OSError:
            self.send_error(HTTPStatus.NOT_FOUND)
            return None
        return self.send_bytes(body, "text/csv; charset=utf-8",
                               {"Content-Disposition": f'attachment; filename="{name}"'})


if __name__ == "__main__":
    print(f"웹: {WEB_DIR}, 기록: {LOG_DIR}, 포트 {PORT}", flush=True)
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()
