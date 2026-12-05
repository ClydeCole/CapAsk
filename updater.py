"""
雲端更新檢查.
只做fast-forward 更新, 不會覆蓋本地提交.
"""

import logging
import os
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent
REPO_URL = "https://github.com/ClydeCole/CapAsk.git"
FETCH_TIMEOUT = 30
MERGE_TIMEOUT = 60

def _git(*args, timeout=30):
    """執行git 指令, 失敗時回傳 None"""
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"  # 避免卡在帳號密碼輸入

    try:
        return subprocess.run(
            ["git", "-C", str(ROOT), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    except FileNotFoundError:
        log.warning("找不到git, 跳過更新檢查")
        return None
    except subprocess.TimeoutExpired:
        log.warning("git %s 超時", " ".join(args))
        return None
    except OSError as exc:
        log.warning("執行git 失敗: %s", exc)
        return None


def check_and_update() -> bool:
    """
    從倉庫檢查目前分支是否有新提交, 有就fast-forward 拉取.
    :return: True 表示有更新, False 表示已是最新或更新失敗
    """
    branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    if branch is None or branch.returncode != 0:
        log.warning("無法取得目前分支, 跳過更新")
        return False

    branch = branch.stdout.strip()
    if branch == "HEAD":
        log.warning("目前是detached HEAD, 跳過自動更新")
        return False

    fetch = _git("fetch", "--quiet", REPO_URL, branch, timeout=FETCH_TIMEOUT)
    if fetch is None:
        return False
    if fetch.returncode != 0:
        log.warning("git fetch 失敗: %s", fetch.stderr.strip())
        return False

    local = _git("rev-parse", "HEAD")
    remote_rev = _git("rev-parse", "FETCH_HEAD")
    if local is None or remote_rev is None:
        return False
    if local.returncode != 0 or remote_rev.returncode != 0:
        log.warning("無法取得本地或遠端版本")
        return False

    local_sha = local.stdout.strip()
    remote_sha = remote_rev.stdout.strip()

    if local_sha == remote_sha:
        log.info("已是最新版本")
        return False

    # 只有遠端是本地後代時才更新, 避免覆蓋本地提交
    ancestor = _git("merge-base", "--is-ancestor", local_sha, remote_sha)
    if ancestor is None or ancestor.returncode != 0:
        log.warning("本地有未推送的提交, 跳過自動更新")
        return False

    merge = _git("merge", "--ff-only", remote_sha, timeout=MERGE_TIMEOUT)
    if merge is None:
        return False
    if merge.returncode != 0:
        log.warning("git merge 失敗: %s", merge.stderr.strip())
        return False

    log.info("更新成功: %s -> %s", local_sha[:8], remote_sha[:8])
    return True


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    updated = check_and_update()
    print("有更新, 程式碼已拉取" if updated else "沒有更新")
