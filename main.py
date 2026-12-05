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
CONFIG_FILE = Path(__file__).resolve().parent / "config.yaml"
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

def restart_program():
    """重啟程序"""
    subprocess.Popen([sys.executable] + sys.argv)
    time.sleep(0.2)
    sys.exit(0)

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
        self.img_save_path = _cfg_tmp_save.get("img_save_path", "tmp/screen.png")
        self.xml_save_path = _cfg_tmp_save.get("xml_save_path", "/data/local/tmp/screen_dump.xml")

        _module = self.cfg.get("module")
        if not isinstance(_module, int) or isinstance(_module, bool):
            raise SystemExit("module 必須是整數 0, 1, 2")
        if _module not in (0, 1, 2):
            raise SystemExit("module 必須是 0, 1, 2")
        self.module = int(_module)

    def send_notify(self, message: str) -> None:
        """
        通過通知將答案發送給手機
        :param message: 通知的訊息
        """
        from notify import notify
        notify(self.cfg.get("notify_title", ""), message)

    def screencap(self) -> None:
        """對手機畫面進行截圖"""
        if self.module == 0:
            from screencap.root import screencap as r
        else:
            from screencap.uniautomator import screencap as u

            t_sc = time.time()
            log.info("正在獲取屏幕數據中")
            subprocess.run(["termux-vibrate", "-d", "250"])
            content = ", ".join(
                f"({x})" for x in u(
                    xml_save_path=self.xml_save_path,
                )
            ) # 獲取屏幕數據
            print("--------------------")
            log.info(f"屏幕數據: {content}")
            print("--------------------\n")
            t_sc_use = time.time() - t_sc

            t_ai = time.time()
            log.info(f"正在等待{self.ai_model} 回覆中")
            subprocess.run(["termux-vibrate", "-d", "250"])
            ai_result = ask_ai.text_content(content) # 獲取AI 回覆
            log.info(f"{self.ai_model} 回復內容: {ai_result}\n")
            self.send_notify(ai_result)
            t_ai_use = time.time() - t_ai

            log.info(f"獲取屏幕數據消耗时间: {t_sc_use:.3f}s")
            log.info(f"等待AI 回覆消耗時間: {t_ai_use:.3f}s")

    def on_press(self, line) -> None:
        """
        當設定的按鍵為按下後執行一次的內容
        :param line: 按下的狀態
        """
        t = time.time()
        self.screencap()
        log.info(f"本次回答消耗时间: {time.time() - t:.3f}s")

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
                        subprocess.run(["termux-vibrate", "-d", "500"])
                        self.on_press(line)
            except Exception as e:
                log.info(f"出错，2秒后重试: {e}")
                time.sleep(2)

# ----------------------------------------------------------------------
# 程式進入點
# ----------------------------------------------------------------------
if __name__ == '__main__':
    capask = CapAsk()
    load_logging(debug=bool(capask.cfg.get("debug", False)))

    if bool(capask.cfg.get("auto_update", True)):
        from updater import check_and_update
        if check_and_update():
            restart_program()
    ask_ai = AiAsk(capask.cfg)
    capask.run()

