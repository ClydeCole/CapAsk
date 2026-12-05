import re
import subprocess
from pathlib import Path
import xml.etree.ElementTree as ET


class XMLError(RuntimeError):
    pass

BOUNDS = re.compile(r'\[(-?\d+),(-?\d+)]\[(-?\d+),(-?\d+)]')

def screencap(
        binary: str = "adb",
        serial: str = "",
        xml_save_path: str = "/data/local/tmp/screen_dump.xml",
    ) -> list[str]:
    """回傳目前螢幕上的所有文字
    :param serial: adb 設備序列號. 同時接多台手機時才需要指定, 留空代表讓adb 自己選擇
    :param binary: adb 執行檔名稱或完整路徑
    :param xml_save_path: 手機上暫存XML 的檔案路徑
    :return: 文字列表, 例如 ["設定", "Wi-Fi", "藍牙"]
    """

    # 1. 創建adb 命令
    cmd = [binary]
    if serial:
        cmd = [binary, "-s", serial]

    # 2. 叫手機產生XML 檔案, 儲存到 xml_path
    subprocess.run(
        cmd + ["shell", "uiautomator", "dump", xml_save_path],
        capture_output=True, text=True, check=True
    )

    # 3. 將手機上XML 檔案的內容讀取出來, 傳輸給_parse_xml 解析
    dump = subprocess.run(
        cmd + ["exec-out", "cat", xml_save_path],
        capture_output=True, text=True, check=True
    ).stdout
    return _parse_xml(dump)

def _parse_xml(xml: str) -> list[str]:
    """把 UI 階層 XML 轉成文字清單."""
    items = []
    # 每個 <node> 就是一個控制項, 循環獲得node
    for node in ET.fromstring(xml).iter("node"):
        # 拿到文本, 如果還是得不到任何文本就continue 了
        text = (node.get("text") or "").strip() or (node.get("content-desc") or "").strip()
        if not text:
            continue

        match = BOUNDS.match(node.get("bounds") or "")
        # group(1)=左邊框x, group(2)=上邊框y, group(3)=右x, group(4)=下y.
        y, x = (int(match.group(2)), int(match.group(1))) if match else (0, 0)
        # 先用 (y, x) 當排序鍵存起來:
        #   y = 上緣座標, 越小越上面
        #   x = 左緣座標, 越小越左邊
        items.append(((y, x), text))
    items.sort()

    return list(dict.fromkeys(text for _, text in items))

if __name__ == '__main__':
    print(screencap())