"""Measure how a drive's filesystem keeps modification times, across OSes (Windows port, phase 4).

    python3 mtime_probe.py write <drive>     on the first computer: makes <drive>/photolib-mtime-probe/
    python3 mtime_probe.py read  <drive>     on every other computer, with the same drive plugged in

Each run appends what this OS reads back to probe.json on the drive, and prints the difference from the mtime
that was set, in milliseconds. Whole-hour differences mean the OS shifts times by timezone/DST.
Plain Python 3, no photolib imports, so it runs anywhere.
"""
import json
import os
import platform
import sys
import time
from pathlib import Path

# (name, seconds offset from a fixed base): odd seconds, sub-second parts, nanosecond detail
CASES = [("even", 0.0), ("odd", 1.0), ("half", 2.5), ("tenms", 3.01), ("ns", 4.123456789),
         ("winter", -150 * 86400 + 0.5), ("summer", 0.75)]
BASE = 1751371200                     # 2025-07-01 12:00:00 UTC (summer: DST active in many zones)


def main(mode, drive):
    d = Path(drive) / "photolib-mtime-probe"
    rec = d / "probe.json"
    if mode == "write":
        d.mkdir(exist_ok=True)
        data = {"set": {}, "reads": []}
        for name, off in CASES:
            f = d / f"{name}.bin"
            f.write_bytes(name.encode())
            ns = int((BASE + off) * 1e9)
            os.utime(f, ns=(ns, ns))
            data["set"][name] = ns
    else:
        data = json.loads(rec.read_text())
    got = {name: (d / f"{name}.bin").stat().st_mtime_ns for name in data["set"]}
    who = f"{platform.system()} {platform.release()} tz={time.strftime('%z')} ({mode})"
    data["reads"].append({"os": who, "mtime_ns": got})
    rec.write_text(json.dumps(data, indent=1))
    print(who)
    for name, want in data["set"].items():
        diff_ms = (got[name] - want) / 1e6
        print(f"  {name:7} set {want / 1e9:.9f}  read {got[name] / 1e9:.9f}  diff {diff_ms:+.3f} ms")
    if len(data["reads"]) > 1:
        print("all reads so far:")
        for r in data["reads"]:
            print("  " + r["os"] + ": " + ", ".join(
                f"{n} {(v - data['set'][n]) / 1e6:+.1f}ms" for n, v in r["mtime_ns"].items()))


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("write", "read"):
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
