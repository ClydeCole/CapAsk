"""
雲端更新檢查.

只負責檢查遠端是否有新版本, 並下載到tmp/updater/ 暫存.
不會直接修改目前的工作目錄, 真正的套用留到下一次啟動時處理.
"""

import logging
import os
import re
import shutil
import subprocess
import yaml
from pathlib import Path

log = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
UPDATE_DIR = BASE_DIR / "tmp" / "updater"
REPO_URL = "https://github.com/ClydeCole/CapAsk.git"
GIT_TIMEOUT = 30
CLONE_TIMEOUT = 180

def _git(*args, timeout=GIT_TIMEOUT, cwd=BASE_DIR):
    """執行git 指令, 失敗時回傳 None"""
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"  # 避免卡在帳號密碼輸入

    try:
        return subprocess.run(
            ["git", "-C", str(cwd), *args],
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

def _cleanup_update_dir() -> None:
    """移除暫存目錄 (下載失敗或無法更新時使用)"""
    log.info("Start: _cleanup_update_dir()")
    if not UPDATE_DIR.exists():
        return
    try:
        shutil.rmtree(UPDATE_DIR)
    except OSError as e:
        log.warning("無法清理暫存目錄 %s: %s", UPDATE_DIR, e)

def _get_local_commit_sha() -> str | None:
    local = _git("rev-parse", "HEAD")
    if local is None or local.returncode != 0:
        log.warning("無法取得本地版本")
        return None
    return local.stdout.strip()

def _get_downloaded_commit_sha() -> str | None:
    downloaded_head = _git("rev-parse", "HEAD", cwd=UPDATE_DIR)
    if downloaded_head is None or downloaded_head.returncode != 0:
        log.warning("無法取得暫存版本")
        return None
    return downloaded_head.stdout.strip()

def _is_ancestor(local_sha: str, downloaded_sha: str) -> bool:
    """判斷 local_sha 是否為 downloaded_sha 的後代"""
    ancestor = _git("merge-base", "--is-ancestor", local_sha, downloaded_sha, cwd=UPDATE_DIR)
    if ancestor is None:
        return False
    if ancestor.returncode != 0:
        return False
    return True

def _has_pending_update() -> bool:
    """檢查tmp/updater/.git 是否存在 (只檢查, 不套用)"""
    if (UPDATE_DIR / ".git").is_dir():
        log.info("發現待套用的更新: %s", UPDATE_DIR)
        return True

    log.info("沒有待套用的更新")
    return False

def _backup_config() -> tuple[bool, bytes | None]:
    """
    讀取本地config.yaml 並回傳內容.
    :return: (是否成功, 內容); 檔案不存在時成功且內容為 None
    """
    config_path = BASE_DIR / "config.yaml"
    if not config_path.is_file():
        log.info("找不到config.yaml, 略過備份")
        return True, None

    try:
        data = config_path.read_bytes()
    except OSError as exc:
        log.warning("無法讀取config.yaml: %s", exc)
        return False, None

    # 另外保留一份實體備份, 方便使用者找回原本的設定
    backup_path = BASE_DIR / "tmp" / "config.yaml.bak"
    try:
        backup_path.parent.mkdir(parents=True, exist_ok=True)
        backup_path.write_bytes(data)
        log.info("已備份config.yaml 到 %s", backup_path)
    except OSError as exc:
        log.warning("無法寫入config.yaml.bak: %s", exc)

    log.info("已備份config.yaml (%d bytes)", len(data))
    return True, data

def _restore_config(data: bytes | None) -> bool:
    """
    將備份的 config.yaml 內容寫回.
    :param data: 先前備份的內容; None 表示原本沒有config.yaml
    :return: True 表示成功或不需要還原
    """
    if data is None:
        return True

    config_path = BASE_DIR / "config.yaml"
    try:
        config_path.write_bytes(data)
    except OSError as exc:
        log.warning("無法還原 config.yaml: %s", exc)
        return False

    log.info("已還原 config.yaml")
    return True

def _merge_dict(base: dict, override: dict) -> dict:
    """
    遞迴合併兩個dict, override 的值優先.
    key 的順序以base 為主; 只存在於override 的key 會加到最後.
    :param base: 新版本config
    :param override: 本地config
    :return config 的dick 數據
    """
    result = dict(base) # 先複製新版本, 保留新版本的key 順序
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            # 兩邊都是dict -> 繼續往下合併
            result[key] = _merge_dict(result[key], value)
        else:
            # 本地有這個key -> 覆蓋掉新版本的值; 本地獨有 -> 新增到最後
            result[key] = value
    return result

def _merge_config(local_data: bytes | None) -> bool:
    """
    將reset 後的新config.yaml 與本地備份合併.
    :param local_data: 本地原本的config.yaml 內容
    :return: True表示成功
    """
    if local_data is None:
        # 本地沒有config.yaml -> 直接保留reset 後的新版本
        return True

    config_path = BASE_DIR / "config.yaml"

    try:
        # 讀取本地與新版本的YAML
        local_cfg = yaml.safe_load(local_data.decode("utf-8")) or {}
        new_cfg = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        # 解析失敗 -> 放棄合併, 直接保留本地原始內容
        log.warning("無法合併config.yaml, 保留本地版本: %s", exc)
        return _restore_config(local_data)

    if not isinstance(local_cfg, dict) or not isinstance(new_cfg, dict):
        # 其中一邊不是key-value 結構 -> 保留本地原始內容
        log.warning("config.yaml 格式不是字典, 保留本地版本")
        return _restore_config(local_data)

    # 以新版本為基底, 套用本地值; 新版本新增的key 會保留
    merged = _merge_dict(new_cfg, local_cfg)
    try:
        # sort_keys=False 保留上面合併後的key 順序
        config_path.write_text(
            yaml.safe_dump(merged, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
    except OSError as exc:
        log.warning("無法寫回合併後的config.yaml: %s", exc)
        return False

    log.info("已合併config.yaml")
    return True

def _has_breaking_change(local_sha: str, new_sha: str) -> bool:
    """檢查更新範圍內是否有破壞性commit (標題含 !)."""
    # 取得local..new 之間所有commit 的標題
    result = _git("log", "--format=%s", f"{local_sha}..{new_sha}", cwd=UPDATE_DIR)
    if result is None or result.returncode != 0:
        log.warning("無法檢查破壞性變更, 當作一般更新")
        return False

    # 符合type(scope)!: 或type!: 的標題
    pattern = re.compile(r"^[^(]+(\([^)]*\))?!:")
    for subject in result.stdout.splitlines():
        subject = subject.strip()
        if pattern.match(subject):
            # 只要任何一個commit 有 ! 就算破壞性更新
            log.info("偵測到破壞性變更: %s", subject)
            return True
    return False

def _get_api_key(config_data: bytes | None) -> str | None:
    """從本地config.yaml 備份中取出ai.api_key."""
    if not config_data:
        return None

    try:
        cfg = yaml.safe_load(config_data.decode("utf-8")) or {}
    except (UnicodeDecodeError, yaml.YAMLError):
        log.warning("無法讀取本地api_key")
        return None

    if not isinstance(cfg, dict):
        return None
    # config 結構: ai.api_key
    ai_cfg = cfg.get("ai")
    if not isinstance(ai_cfg, dict):
        return None
    api_key = ai_cfg.get("api_key")
    return api_key if isinstance(api_key, str) and api_key else None

def _reset_config_keep_api_key(local_data: bytes | None) -> bool:
    """破壞性更新: 使用新版本config.yaml, 但保留本地ai.api_key."""
    config_path = BASE_DIR / "config.yaml"
    if not config_path.is_file():
        # 新版本沒有config.yaml -> 至少保留本地設定
        return _restore_config(local_data)

    api_key = _get_api_key(local_data)
    # 以新版本config 為基底
    try:
        new_cfg = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        log.warning("無法讀取新版本config.yaml: %s", exc)
        return False

    if not isinstance(new_cfg, dict):
        log.warning("新版本config.yaml 格式不是字典")
        return False

    # 只把本地api_key 補回去, 其他設定使用新版本
    if api_key is not None:
        ai_cfg = new_cfg.get("ai")
        if not isinstance(ai_cfg, dict):
            ai_cfg = {}
            new_cfg["ai"] = ai_cfg
        ai_cfg["api_key"] = api_key

    try:
        config_path.write_text(
            yaml.safe_dump(new_cfg, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
    except OSError as exc:
        log.warning("無法寫回重置後的 config.yaml: %s", exc)
        return False

    log.info("已重置config.yaml, 保留本地api_key 設定")
    return True

def _can_apply_update() -> bool:
    """確認暫存版本是本地版本的後代 (只檢查, 不套用)"""
    if not _has_pending_update():
        return False

    # 獲取兩個SHA
    local_sha = _get_local_commit_sha()
    downloaded_sha = _get_downloaded_commit_sha()
    # 檢查兩個SHA 是否為None
    if local_sha is None:
        return False
    if downloaded_sha is None:
        _cleanup_update_dir()
        return False

    # 兩個SHA 都不是None,
    assert local_sha is not None
    assert downloaded_sha is not None
    if not _is_ancestor(local_sha, downloaded_sha):
        log.warning("暫存版本不是本地版本的後代, 本地也許有未推送的提交")
        _cleanup_update_dir()
        return False

    log.info("版本檢查通過: %s -> %s", local_sha[:8], downloaded_sha[:8])
    return True

def check_and_download() -> bool:
    """
    檢查目前分支是否有新提交, 有就下載到tmp/updater/ 下
    下載後的目錄會包含 .git/, 供下次啟動時套用.
    :return: True 表示有更新且已下載, False 表示已是最新或下載失敗
    """
    # 已經有等待套用的更新, 不要重複下載覆蓋
    log.info("Start: check_and_download()")
    if (UPDATE_DIR / ".git").is_dir():
        log.info("已有待套用的更新: %s", UPDATE_DIR)
        return False

    # 或取一下branch 名稱, 返回subprocess.CompletedProcess 物件
    branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    if branch is None or branch.returncode != 0:
        log.warning("無法取得目前分支, 跳過更新")
        return False

    # 獲取當前分支名稱
    branch = branch.stdout.strip()  # 拿輸出, strip 格式化下
    if branch == "HEAD":
        log.warning("目前是detached HEAD, 跳過自動更新")
        return False
    log.info(f"Branch: {branch}")

    # 或取本地分支Commit SHA 哈希值
    local_sha = _get_local_commit_sha()
    if local_sha is None:
        return False
    log.info(f"Local SHA: {local_sha[:8]}")

    # 先查詢遠端分支指向的提交, 避免沒有更新時仍然下載整個倉庫
    remote = _git("ls-remote", REPO_URL, f"refs/heads/{branch}")
    if remote is None:
        return False
    if remote.returncode != 0:
        log.warning("git ls-remote失敗: %s", remote.stderr.strip())
        return False

    # 分割成多行, 遠端的Commit SHA 在第0 位
    remote_lines = remote.stdout.strip().splitlines()
    if not remote_lines:
        log.warning("遠端找不到分支: %s", branch)
        return False
    remote_sha = remote_lines[0].split()[0]
    log.info(f"Remote SHA: {remote_sha[:8]}")

    # 檢查本地和遠端的Commit SHA 是否相同
    if local_sha == remote_sha:
        log.info("已是最新版本")
        return False

    # 這裡只會剩下不完整的殘留 (含完整.git 的更新已在上面返回).
    # git clone 要求目標目錄不存在或為空, 先清掉才能重新下載.
    _cleanup_update_dir()
    try:
        UPDATE_DIR.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        log.warning("無法建立暫存目錄 %s: %s", UPDATE_DIR.parent, exc)
        return False

    # clone 倉庫
    log.info(f"Clone {REPO_URL} in to {UPDATE_DIR}")
    clone = _git(
        "clone", "--quiet", "--single-branch", "--branch", branch,
        REPO_URL, str(UPDATE_DIR),
        timeout=CLONE_TIMEOUT,
    )
    if clone is None or clone.returncode != 0:
        log.warning("git clone 失敗: %s", clone.stderr.strip() if clone else "未知錯誤")
        _cleanup_update_dir()
        return False

    # 以實際下載到的提交為準 (查詢與下載之間遠端可能又有新的提交)
    downloaded_sha = _get_downloaded_commit_sha()
    if downloaded_sha is None:
        _cleanup_update_dir()
        return False
    log.info(f"downloaded_sha: {downloaded_sha}")

    # 只有遠端是本地後代時才保留, 避免覆蓋本地提交
    log.info("Check ancestor")
    assert local_sha is not None
    assert downloaded_sha is not None
    if not _is_ancestor(local_sha, downloaded_sha):
        log.warning("本地有未推送的提交或遠端已變更, 跳過自動更新")
        _cleanup_update_dir()
        return False

    log.info(f"已下載更新到 {UPDATE_DIR}: {local_sha[:8]} -> {downloaded_sha[:8]}")
    return True


def apply_pending_update() -> bool:
    """
    將tmp/updater/ 內已下載的版本套用到目前專案.
    使用git fetch + git reset --hard, 效果等同強制更新到該版本.
    一般更新會合併config.yaml; 破壞性更新會重置並保留本地api_key.
    :return: True 表示已套用, False 表示沒有暫存或套用失敗
    """
    log.info("Start: apply_pending_update()")
    if not _can_apply_update():
        return False

    # 獲取當前分支
    branch_result = _git("rev-parse", "--abbrev-ref", "HEAD")
    if branch_result is None or branch_result.returncode != 0:
        log.warning("無法取得目前分支, 跳過套用")
        return False
    branch = branch_result.stdout.strip()
    if not branch or branch == "HEAD":
        log.warning("目前是detached HEAD, 跳過套用")
        return False

    # 獲取本地版本, 用來檢查更新範圍內是否有破壞性變更
    local_sha = _get_local_commit_sha()
    if local_sha is None:
        return False

    # 獲取暫存的SHA
    downloaded_sha = _get_downloaded_commit_sha()
    if downloaded_sha is None:
        return False

    # 檢查更新範圍內是否有破壞性commit (標題含 !)
    breaking = _has_breaking_change(local_sha, downloaded_sha)
    if breaking:
        log.info("此次更新包含破壞性變更, config.yaml 將重置並保留api_key 設定")

    # 先備份本地config.yaml, 套用後要用來合併或保留api_key
    backup_ok, config_data = _backup_config()
    if not backup_ok:
        return False

    log.info("正在套用更新: %s", downloaded_sha[:8])
    # 從暫存路徑獲取更新
    # git -C ./ fetch ./tmp/updater/ [現在所在的branch name]
    fetch = _git("fetch", str(UPDATE_DIR), branch)
    if fetch is None or fetch.returncode != 0:
        log.warning("git fetch 失敗: %s", fetch.stderr.strip() if fetch else "未知錯誤")
        return False

    # 強制把追蹤檔案更新到FETCH_HEAD, 並同步本地.git; 未追蹤檔案不會被刪除
    reset = _git("reset", "--hard", "FETCH_HEAD")
    if reset is None or reset.returncode != 0:
        log.warning("git reset 失敗: %s", reset.stderr.strip() if reset else "未知錯誤")
        _restore_config(config_data)
        return False

    # 一般更新: 合併 config.yaml (本地值優先)
    # 破壞性更新: 重置 config.yaml, 只保留本地 api_key
    if breaking:
        config_ok = _reset_config_keep_api_key(config_data)
    else:
        config_ok = _merge_config(config_data)

    if not config_ok:
        log.warning("更新已套用, 但config.yaml 處理失敗; 保留暫存以便下次重試")
        return False

    # 成功後才清除暫存; 失敗時保留以便下次重試
    _cleanup_update_dir()
    log.info("更新套用完成: %s", downloaded_sha[:8])
    return True


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    updated = check_and_download()
    print("有更新, 已下載到暫存目錄" if updated else "沒有更新")
