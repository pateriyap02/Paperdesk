import struct
from pathlib import Path

out = b""
for label, name in [
    ("icp4", "16x16"),
    ("ic11", "16x16@2x"),
    ("icp5", "32x32"),
    ("ic12", "32x32@2x"),
    ("ic07", "128x128"),
    ("ic08", "256x256"),
    ("ic09", "512x512"),
    ("ic10", "512x512@2x"),
]:
    raw = Path(".build/Paperdesk.iconset/icon_" + name + ".png").read_bytes()
    out += label.encode() + struct.pack(">I", 8 + len(raw)) + raw
Path(".build/Paperdesk.icns").write_bytes(b"icns" + struct.pack(">I", 8 + len(out)) + out)
