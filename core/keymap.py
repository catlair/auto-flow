"""键名映射：pynput Key/KeyCode ↔ 脚本键名（与 Tauri 版 macro-recorder 兼容）。"""
from __future__ import annotations

from pynput.keyboard import Key, KeyCode

# pynput Key.name → 脚本键名
_NAME_MAP = {
    "space": "Space", "enter": "Return", "esc": "Escape", "tab": "Tab",
    "backspace": "Backspace", "delete": "Delete", "home": "Home", "end": "End",
    "page_up": "PageUp", "page_down": "PageDown", "up": "UpArrow", "down": "DownArrow",
    "left": "LeftArrow", "right": "RightArrow", "cmd": "Command", "option": "Option",
    "alt_l": "Option", "alt_r": "Option", "ctrl": "Control", "ctrl_l": "Control",
    "ctrl_r": "Control", "shift": "Shift", "shift_l": "Shift", "shift_r": "Shift",
    "caps_lock": "CapsLock", "f1": "F1", "f2": "F2", "f3": "F3", "f4": "F4",
    "f5": "F5", "f6": "F6", "f7": "F7", "f8": "F8", "f9": "F9", "f10": "F10",
    "f11": "F11", "f12": "F12",
}

# 脚本键名 → pynput Key（回放用）
_REV_MAP = {v: k for k, v in _NAME_MAP.items()}


def key_to_name(key) -> str:
    """pynput 按键对象 → 脚本键名。"""
    if isinstance(key, Key):
        return _NAME_MAP.get(key.name, key.name.capitalize())
    if isinstance(key, KeyCode):
        if key.vk is not None and (key.char is None or key.char == ""):
            return f"vk:{key.vk}"
        return key.char or "?"
    return str(key)


# 字符 → macOS 虚拟键码（US 布局）。大小写映射到同一个键：
# 游戏读的是物理键位，不区分大小写；要真打大写，那是「输入文本」的事，不走这里。
_CHAR_TO_VK = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17,
    "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24,
    "9": 25, "7": 26, "-": 27, "8": 28, "0": 29,
    "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "l": 37, "j": 38,
    "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46,
    ".": 47, " ": 49, "`": 50,
}


def name_to_key(name: str):
    """脚本键名 → pynput 可按下的对象。"""
    if not name:
        return None
    if name.startswith("vk:"):
        try:
            return KeyCode.from_vk(int(name[3:]))
        except ValueError:
            return None
    if name in _REV_MAP:            # 脚本键名（Space/Return/UpArrow/F9…）
        pname = _REV_MAP[name]
        return Key[pname] if pname in Key.__members__ else None
    low = name.lower()
    if low in _NAME_MAP:            # 直接给了 pynput 名（space/enter/f9…）
        return Key[low] if low in Key.__members__ else None
    if len(name) == 1:
        # 单字符**必须**换成虚拟键码，不能直接返回字符：
        # pynput 收到字符时走的是「设置 Unicode 字符串」那条通道，
        # 游戏（原生输入）不认这种事件——按键像没按一样。
        # 2026-12-14 两次真机事故：键盘节点按 "1" 无反应、录制回放里的 "1" 也失效。
        vk = _CHAR_TO_VK.get(name.lower())
        return KeyCode.from_vk(vk) if vk is not None else name
    if low in Key.__members__:      # 其它 pynput 原始名
        return Key[low]
    return None
