"""Find the system close button only for a stalled CI launcher."""
import re
import sys
import xml.etree.ElementTree as ET


def close_button(xml):
    root = ET.fromstring(xml)
    nodes = {node.get("resource-id"): node for node in root.iter("node")
             if node.get("package") == "android"}
    title = nodes.get("android:id/alertTitle")
    close = nodes.get("android:id/aerr_close")
    if title is None or close is None:
        return None
    text = title.get("text", "").replace("\u2019", "'")
    if text not in ("Quickstep isn't responding", "Pixel Launcher isn't responding"):
        return None
    x, y, right, bottom = map(int, re.findall(r"\d+", close.get("bounds")))
    return (x + right) // 2, (y + bottom) // 2


if __name__ == "__main__":
    button = close_button(sys.stdin.buffer.read())
    if button:
        print(*button)
