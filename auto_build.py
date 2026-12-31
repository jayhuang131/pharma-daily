# -*- coding: utf-8 -*-
"""全自动流水线 v2：抓取 → 摘要 → 新版渲染 → 同步 → 推送。

与旧版相比，任一步失败都会停止后续发布，不再用旧文件继续提交。
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path


PY = sys.executable
BASE = Path(__file__).resolve().parent
os.chdir(BASE)


class PipelineError(RuntimeError):
    pass


def run_step(title: str, command: list[str], allow_fail: bool = False) -> int:
    print(f"===== {title} =====", flush=True)
    result = subprocess.run(command, cwd=str(BASE))
    if result.returncode != 0 and not allow_fail:
        raise PipelineError(f"{title} 退出码 {result.returncode}")
    return result.returncode


def validate_final() -> tuple[str, int]:
    path = BASE / "pharma_final.json"
    if not path.is_file():
        raise PipelineError("pharma_final.json 不存在")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise PipelineError(f"pharma_final.json 无法读取: {exc}") from exc
    today = datetime.now().strftime("%Y-%m-%d")
    date = data.get("reportDate")
    total = sum(len(section.get("items", [])) for section in data.get("sections", []))
    if date != today:
        raise PipelineError(f"摘要数据不是今天的: reportDate={date!r}, today={today}")
    if total < 10:
        raise PipelineError(f"今天仅 {total} 条，低于最低发布阈值 10")
    return date, total


def sync_site(date_str: str) -> None:
    print("===== Step 4: sync to site/ =====", flush=True)
    site = BASE / "site"
    site.mkdir(exist_ok=True)
    names = ["index.html", "latest.html", "archive.html", "archive_meta.json", "weekly.html", "pharma_final.json", "pharma_build.py", "editorial_policy.py", "editorial_overrides.json", "editorial_decisions.json", "auto_build.py"]
    for name in names + [Path(p).name for p in glob.glob(str(BASE / "report-*.html"))]:
        source = BASE / name
        if not source.is_file():
            raise PipelineError(f"待同步文件不存在: {name}")
        shutil.copy2(source, site / name)
    # assets 由 pharma_build.py 写入 site/assets；这里再次校验，防止推送空样式页面。
    for name in ("styles.css", "site.js", "favicon.svg"):
        if not (site / "assets" / name).is_file():
            raise PipelineError(f"site/assets/{name} 缺失")
    latest = (site / "latest.html").read_text(encoding="utf-8")
    if date_str not in latest or 'href="assets/styles.css"' not in latest or "今日数据管道" in latest:
        raise PipelineError("site/latest.html 未通过 v2 版本校验")
    print(f"synced: {date_str} | files={len(names) + len(glob.glob(str(BASE / 'report-*.html')))}", flush=True)


def publish(date_str: str) -> None:
    print("===== Step 5: git push =====", flush=True)
    run_step("git add", ["git", "add", "-A"])
    commit = run_step("git commit", ["git", "commit", "-m", f"auto: {date_str} 日报"], allow_fail=True)
    if commit not in (0, 1):
        raise PipelineError(f"git commit 失败，退出码 {commit}")
    run_step("git push", ["git", "push", "origin", "main"])
    print("Git push done.", flush=True)


def main() -> int:
    started = time.time() - 2
    try:
        run_step("Step 1: pharma_fetch.py", [PY, "pharma_fetch.py"])
        raw = BASE / "pharma_raw.json"
        if not raw.is_file() or raw.stat().st_mtime < started:
            raise PipelineError("抓取步骤未产生本次的 pharma_raw.json，停止后续发布")

        run_step("Step 2: gen_summary.py", [PY, "gen_summary.py"])
        date_str, total = validate_final()

        run_step("Step 3: pharma_build.py v2", [PY, "pharma_build.py", "pharma_final.json"])
        sync_site(date_str)
        publish(date_str)
        print(f"===== DONE | date={date_str} total={total} =====", flush=True)
        return 0
    except PipelineError as exc:
        print(f"[PIPELINE STOPPED] {exc}", flush=True)
        return 2
    except Exception as exc:
        print(f"[PIPELINE ERROR] {type(exc).__name__}: {exc}", flush=True)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
