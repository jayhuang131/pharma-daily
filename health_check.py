# -*- coding: utf-8 -*-
"""晨报流水线 v2 健康检查：核对当天数据、新版页面与远端推送。

代理是抓取条件，但直连也能推送成功时不再把整条流水线误报为失败。
"""
import json
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

try:
    import proxy_guard
except Exception:
    proxy_guard = None

BASE = Path(__file__).resolve().parent
PROXY = "http://127.0.0.1:10808"
GIT = os.environ.get("PHARMA_GIT") or shutil.which("git") or r"C:\Users\zijia\.workbuddy\vendor\PortableGit\cmd\git.exe"


def check_proxy():
    try:
        result = subprocess.run(["curl", "-s", "-o", "NUL", "-w", "%{http_code}", "--max-time", "8", "-x", PROXY, "https://github.com"], capture_output=True, timeout=15)
        code = result.stdout.decode("utf-8", "ignore").strip()
        return code.startswith(("2", "3")), "proxy_http_" + (code or "none")
    except Exception as exc:
        return False, "proxy_error:" + str(exc)[:60]


def check_report():
    data_path = BASE / "pharma_final.json"
    if not data_path.is_file():
        return False, "no pharma_final.json"
    try:
        data = json.loads(data_path.read_text(encoding="utf-8"))
        date = data.get("reportDate", "")
        total = sum(len(section.get("items", [])) for section in data.get("sections", []))
        today = datetime.now().strftime("%Y-%m-%d")
        if date != today:
            return False, f"reportDate={date} != today={today}"
        if total < 10:
            return False, f"only {total} items"
        site = BASE / "site"
        required = [site / "index.html", site / "latest.html", site / "archive.html", site / "assets" / "styles.css", site / "assets" / "site.js", site / f"report-{date}.html"]
        missing = [str(path.relative_to(site)) for path in required if not path.is_file() or path.stat().st_size < 100]
        if missing:
            return False, "missing:" + ",".join(missing)
        latest = (site / "latest.html").read_text(encoding="utf-8")
        if date not in latest or 'href="assets/styles.css"' not in latest or "ms-badge" in latest or "今日数据管道" in latest:
            return False, "site/latest.html is not the current v2 page"
        meta = json.loads((site / "archive_meta.json").read_text(encoding="utf-8")).get(date, {})
        main_n, secondary_n, removed_n = int(meta.get("total", 0)), int(meta.get("secondary", 0)), int(meta.get("filtered_out", 0))
        if main_n < 10:
            return False, f"editorial main pool too small: {main_n}"
        return True, f"{date} raw={total} -> main={main_n} secondary={secondary_n} filtered={removed_n} | site v2 verified"
    except Exception as exc:
        return False, "report_error:" + str(exc)[:80]


def check_push():
    try:
        head = subprocess.run([GIT, "-C", str(BASE), "rev-parse", "HEAD"], capture_output=True, timeout=10).stdout.decode().strip()
        origin = subprocess.run([GIT, "-C", str(BASE), "rev-parse", "origin/main"], capture_output=True, timeout=10).stdout.decode().strip()
        if not head or not origin:
            return False, "git_rev_parse_failed"
        return head == origin, f"head={head[:8]} origin={origin[:8]}"
    except Exception as exc:
        return False, "push_error:" + str(exc)[:60]


def main():
    guard_msg = "disabled"
    if proxy_guard is not None:
        try:
            guard_msg = proxy_guard.guard()
        except Exception as exc:
            guard_msg = "guard_error:" + str(exc)[:60]
    proxy_ok, proxy_msg = check_proxy()
    report_ok, report_msg = check_report()
    push_ok, push_msg = check_push()
    # 核心验收是当天内容已生成并成功推到远端；代理只作为诊断信息。
    ok = report_ok and push_ok
    reasons = []
    if not report_ok:
        reasons.append("report:" + report_msg)
    if not push_ok:
        reasons.append("push:" + push_msg)
    health = {
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "ok": ok,
        "ui_version": "v2",
        "proxy": {"ok": proxy_ok, "detail": proxy_msg},
        "report": {"ok": report_ok, "detail": report_msg},
        "push": {"ok": push_ok, "detail": push_msg},
        "reasons": reasons,
        "proxy_guard": guard_msg,
    }
    (BASE / "health.json").write_text(json.dumps(health, ensure_ascii=False, indent=1), encoding="utf-8")
    flag = BASE / "NEED_FIX.flag"
    if not ok:
        flag.write_text(health["time"] + " | " + " ; ".join(reasons), encoding="utf-8")
    else:
        try:
            flag.unlink()
        except OSError:
            pass
    print("health:", "OK" if ok else "FAIL", "|", " ; ".join(reasons) if reasons else "all good" + ("" if proxy_ok else " | proxy is down but direct publish succeeded"))


if __name__ == "__main__":
    main()
