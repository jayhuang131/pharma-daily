# -*- coding: utf-8 -*-
"""系统代理守护：v2rayN 没在运行时，如果 Windows 系统代理还指着 127.0.0.1:10808
（v2rayN / xray 被强杀、异常退出后常见），所有浏览器流量都会发给一个不存在的本地代理，
表现就是“没开 VPN 连国内网页都打不开”。这里检测到这种“残留代理”就自动关掉。

返回值：off（本来就是关的）/ vpn_running（v2rayN 在跑，不动）/ cleared（已清理）/ other（别的代理，不动）
"""
import ctypes
import subprocess
import winreg

INET = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
VPN_PROCESSES = ("v2rayn.exe", "xray.exe", "sing-box.exe")


def read_proxy():
    try:
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, INET)
        try:
            en = int(winreg.QueryValueEx(k, "ProxyEnable")[0])
        except FileNotFoundError:
            en = 0
        try:
            srv = str(winreg.QueryValueEx(k, "ProxyServer")[0])
        except FileNotFoundError:
            srv = ""
        winreg.CloseKey(k)
        return en, srv
    except Exception:
        return 0, ""


def vpn_running():
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, timeout=15)
        text = out.stdout.decode("utf-8", "ignore").lower()
        return any(n in text for n in VPN_PROCESSES)
    except Exception:
        return True  # 查不到进程就不动，宁可不动


def disable_system_proxy():
    k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, INET, 0, winreg.KEY_SET_VALUE)
    winreg.SetValueEx(k, "ProxyEnable", 0, winreg.REG_DWORD, 0)
    winreg.CloseKey(k)
    try:
        ctypes.windll.wininet.InternetSetOptionW(0, 39, 0, 0)  # SETTINGS_CHANGED
        ctypes.windll.wininet.InternetSetOptionW(0, 37, 0, 0)  # REFRESH
    except Exception:
        pass


def guard():
    en, srv = read_proxy()
    if en != 1:
        return "off"
    if "10808" not in srv:
        return "other"
    if vpn_running():
        return "vpn_running"
    try:
        disable_system_proxy()
    except Exception as e:
        return "error:" + str(e)[:60]
    return "cleared"


if __name__ == "__main__":
    r = guard()
    msgs = {
        "off": "系统代理本来就是关的，不需要处理。",
        "vpn_running": "v2rayN 正在运行，系统代理由它管理，不处理。",
        "cleared": "已自动关闭残留的系统代理（127.0.0.1:10808），现在可以正常打开网页了。",
        "other": "当前系统代理不是 v2rayN 设置的，未改动。",
    }
    print(msgs.get(r, "处理失败: " + r))
