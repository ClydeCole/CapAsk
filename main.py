import os
import sys
import logging
import subprocess
import time
import yaml
from pathlib import Path
from ai import AiAsk


class MainError(Exception):
    pass

# ----------------------------------------------------------------------
# 全域設定
# ----------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / "config.yaml"
log = logging.getLogger("main")

# ----------------------------------------------------------------------
# 工具函式
# ----------------------------------------------------------------------

#加載logging
def load_logging(debug: bool = False) -> None:
    """設定root logger"""
    level = logging.DEBUG if debug else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )

# 加載配置文件
def load_config_file(config_path: Path) -> dict:
    """
    讀取 YAML 配置
    :param config_path: Yaml 配置文件的Path 地址
    :return: 一個配置文件的字典
    """
    if not config_path.is_file():
        raise SystemExit(f"[FATAL] 找不到配置檔: {config_path}")
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            config_data = yaml.safe_load(f) or {}
    except yaml.YAMLError as e:
        raise SystemExit(f"配置檔格式錯誤: {e}") from e
    return config_data

def start_updater() -> None:
    """
    在背景啟動一個全新的進程執行updater.py
    主程序不等待其結束, 也不接收其輸出
    """
    try:
        subprocess.Popen( # Popen 一個後臺
            [sys.executable, str(BASE_DIR / "updater.py")],
            cwd=str(BASE_DIR),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True, # 脫離目前終端/進程組
        )
        log.info("已啟動背景更新檢查")
    except OSError as e:
        log.warning(f"啟動更新程序失敗: {e}")

def restart_program() -> None:
    """用新的程式碼重新啟動目前程序"""
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(sys.executable, [sys.executable, *sys.argv])

class CapAsk:
    def __init__(self):
        self.cfg = None
        self.img_save_path = None
        self.xml_save_path = None
        self.module = 1
        self._load_base()

        cfg_ai = self.cfg.get("ai", {})
        self.ai_model = cfg_ai.get("model", "deepseek-flash")

    def _load_base(self) -> None:
        """
        加載基礎配置選項, 包含:
        - 重新加載Yaml 配置數據
        - 重新加載文件保存路徑
        """
        self.cfg = load_config_file(CONFIG_FILE) # CONFIG 檔案
        _cfg_tmp_save = self.cfg.get("tmp_save", {})
        _img_path = Path(_cfg_tmp_save.get("img_save_path", "tmp/screen.png"))
        if not _img_path.is_absolute():
            _img_path = CONFIG_FILE.parent / _img_path
        _img_path.parent.mkdir(parents=True, exist_ok=True)
        self.img_save_path = _img_path
        self.xml_save_path = _cfg_tmp_save.get("xml_save_path", "/data/local/tmp/screen_dump.xml")

        _module = self.cfg.get("module")
        if not isinstance(_module, int) or isinstance(_module, bool):
            raise SystemExit("module 必須是整數 0, 1, 2")
        if _module not in (0, 1, 2):
            raise SystemExit("module 必須是 0, 1, 2")
        self.module = int(_module)

        # 判斷使用哪種方式獲取螢幕
        if self.module == 0 or self.module == 2:
            raise SystemExit("暫未完善, 請使用 module: 1 運行程序")
        else:
            self._capture = self._capture_adb

    def send_notify(self, message: str) -> None:
        """
        通過通知將答案發送給手機
        :param message: 通知的訊息
        """
        from notify import notify
        notify(self.cfg.get("notify_title", ""), message)

    # _capture 對手機畫面進行截圖
    def _capture_root(self) -> None:
        from screencap.root import screencap as r
        r(img_save_path=self.img_save_path)
        return None

    def _capture_adb(self) -> str:
        from screencap.uniautomator import screencap as u
        log.info("正在獲取螢幕數據中")
        content = ", ".join(
            f"({x})" for x in u(
                xml_save_path=self.xml_save_path,
            )
        ) # 獲取螢幕數據
        print("--------------------")
        log.info(f"螢幕數據: {content}")
        print("--------------------\n")
        return content

    def screencap(self) -> None:
        """取得目前螢幕內容並執行答題流程"""
        t_sc = time.time()
        subprocess.run(["termux-vibrate", "-d", "500"])
        # module 為：Termux ADB 以及 PC ADB 的時候，執行 _capture_adb()
        # module 為：root 的時候，使用獲取圖片的方式，執行 _capture_root()
        content = self._capture()
        # self._capture() 是 ADB 獲取的文字時，則會返回 content
        # self._capture() 是 root 獲取的圖片時，則 content 為 None

        t_ai = time.time()
        log.info(f"正在等待{self.ai_model} 回覆中")
        subprocess.run(["termux-vibrate", "-d", "250"])
        if content: # 如果有內容, 執行文字詢問 AI
            ai_result = ask_ai.text_content(content) # 獲取AI 回覆
        elif content is None: # 如果為None, 執行圖片詢問 AI
            ai_result = ask_ai.image(img_save_path=self.img_save_path)
        else: # ADB 有執行，但沒有取得文字
            log.warning("未取得螢幕文字，略過本次答題")
            self.send_notify("未取得螢幕文字")
            return
        log.info(f"{self.ai_model} 回復內容: {ai_result}\n")
        self.send_notify(ai_result)

        log.info(f"獲取螢幕數據消耗時間: {time.time() - t_sc:.3f}s")
        log.info(f"等待AI 回覆消耗時間: {time.time() - t_ai:.3f}s")

    def on_press(self, line) -> None:
        """
        當設定的按鍵為按下後執行一次的內容
        :param line: 按下的狀態
        """
        t = time.time()
        self.screencap()
        log.info(f"本次回答消耗時間: {time.time() - t:.3f}s")

        print("\n========================================\n")

    def run(self) -> None:
        """循環等待按鍵的按下"""
        import re

        _EVENT_PATTERN = re.compile(r"\b(KEY_VOLUMEUP|KEY_VOLUMEDOWN)\s+DOWN\b")
        while True:
            try:
                pro = subprocess.Popen(
                    ["adb", "shell", "getevent -l"],
                    stdout=subprocess.PIPE,
                    text=True,
                    bufsize=1,
                )
                for line in pro.stdout:
                    if _EVENT_PATTERN.search(line):
                        pro.kill()
                        pro.wait()
                        self.on_press(line)
            except Exception as e:
                log.info(f"出錯，2 秒後重試: {e}")
                time.sleep(2)

# ----------------------------------------------------------------------
# 程式進入點
# ----------------------------------------------------------------------
if __name__ == '__main__':
    capask = CapAsk()
    load_logging(debug=bool(capask.cfg.get("debug", False)))

    # 如果開啟auto_update
    if bool(capask.cfg.get("auto_update", True)):
        from updater import apply_pending_update
        if apply_pending_update(): # 如果暫存成功更新了本地
            restart_program() # 重啟
        start_updater() # 開啟背景更新檢查
    else:
        log.info("auto_update 已關閉，跳過自動更新與暫存套用")

    ask_ai = AiAsk(capask.cfg)
    capask.run()

