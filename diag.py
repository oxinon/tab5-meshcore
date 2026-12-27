"""
Traces of restarts and crashes (needs the firmware module bmsdiag, from bms4 on; without it nothing happens).

Background: the panic output of the firmware goes to USB-Serial-JTAG and cannot be seen on the Tab5. bmsdiag
(C, firmware) therefore keeps what survives a restart:
  * the raw esp_reset_reason(): SW (esp_restart), PANIC, INT_WDT, TASK_WDT, BROWNOUT, ...
  * for esp_restart(): which task called it and after what running time
  * a ring buffer (3 KB, LP RAM) with IDF log lines (from WARN on) and the heartbeat lines (note)
  * after a panic a core dump (ELF) in the partition "coredump".
At the start (boot) this is evaluated: one line to restarts.log (lan_guard.log), the report to diag_1.txt
(diag_1 = newest, up to diag_4) and to the USB console ("diag> ..."), and a core dump as coredump_1.bin
(up to _2, then erased in the partition). Evaluate on the PC with the ELF file of the firmware build:
    esp-coredump info_corefile -t raw -c coredump_1.bin firmware.elf
"""
import os
import config_store

try:
    import bmsdiag
except ImportError:
    bmsdiag = None

KEEP = 4          # diag_1..4.txt (~4 KB each)
KEEP_CD = 2       # coredump_1..2.bin (up to 320 KB each; /flash has ~1.9 MB free)
# esp_reset_reason_t (ESP-IDF 5.5)
REASONS = ("UNKNOWN", "POWERON", "EXT", "SW", "PANIC", "INT_WDT", "TASK_WDT", "WDT", "DEEPSLEEP",
           "BROWNOUT", "SDIO", "USB", "JTAG", "EFUSE", "PWR_GLITCH", "CPU_LOCKUP")
STATE = {"reason": None, "summary": None}


def reason_name(r):
    return REASONS[r] if 0 <= r < len(REASONS) else str(r)


def note(line):
    """Line into the ring buffer of the firmware (survives the restart); without bmsdiag nothing."""
    if bmsdiag:
        try:
            bmsdiag.note(line)
        except Exception:
            pass


def _rotate(base, ext, keep=KEEP):
    for i in range(keep - 1, 0, -1):
        try:
            os.rename(config_store.path("{}_{}.{}".format(base, i, ext)),
                      config_store.path("{}_{}.{}".format(base, i + 1, ext)))
        except OSError:
            pass


def summary(rr, prev, cd):
    """One line for restarts.log from reset reason, data of the previous run and core dump summary."""
    s = "reset_reason {}({})".format(reason_name(rr), rr)
    if prev and prev.get("panic"):
        first = _text(prev["panic"]).strip().split("\n")[0][:120]
        if first:
            s += ", panic: " + first
    if prev and prev.get("restart_task"):
        s += ", esp_restart by task '{}' after {} s".format(prev["restart_task"], prev.get("restart_ms", 0) // 1000)
    if cd:
        if "task" in cd:
            s += ", core dump: task '{}' pc 0x{:08x} ra 0x{:08x} mcause {} mtval 0x{:08x}".format(
                cd["task"], cd["pc"], cd["ra"], cd["mcause"], cd["mtval"])
        else:
            s += ", core dump {} bytes (no summary)".format(cd.get("size", 0))
    return s


def report(rr, prev, cd):
    """Report as text: summary, core dump registers, end of the ring buffer of the previous run."""
    out = [summary(rr, prev, cd)]
    if cd and "a" in cd:
        out.append("core dump sp 0x{:08x} a0-a7 {} sha {} ok {}".format(
            cd["sp"], " ".join("{:08x}".format(x) for x in cd["a"]), cd.get("sha", ""), cd.get("ok")))
        st = cd.get("stack") or b""
        for i in range(0, min(len(st), 256), 32):
            out.append("stack+{:03x} {}".format(i, " ".join("{:08x}".format(
                int.from_bytes(st[j:j + 4], "little")) for j in range(i, min(i + 32, len(st)), 4))))
    if prev and prev.get("panic"):
        out.append("panic output (firmware bms5+):")
        out.extend(x for x in _text(prev["panic"]).split("\n")[:80] if x.strip())
    if prev:
        out.append("previous run (boot #{}), last log lines:".format(prev.get("boots")))
        out.extend(x for x in _text(prev.get("log") or b"").split("\n")[-60:] if x)
    return out


def _text(b):
    try:
        t = b.decode()
    except Exception:
        t = "".join(chr(c) if 32 <= c < 127 or c == 10 else "?" for c in b)
    return t.replace("\r", "")


def _save_coredump(cd):
    """Raw image to coredump_1.bin (4 KB blocks), then erase the partition. True if saved."""
    _rotate("coredump", "bin", KEEP_CD)
    n = cd.get("size", 0)
    with open(config_store.path("coredump_1.bin"), "wb") as f:
        off = 0
        while off < n:
            b = bmsdiag.coredump_read(off, 4096)
            if not b:
                break
            f.write(b)
            off += len(b)
    bmsdiag.coredump_erase()
    return off >= n


def boot(log=print):
    """Call once at the start. log(msg): line to restarts.log (lan_guard.log)."""
    if not bmsdiag:
        return None
    try:
        bmsdiag.log_level(2)          # IDF log from WARN on into the ring
        rr = bmsdiag.reset_reason()
        prev = bmsdiag.prev()
        cd = bmsdiag.coredump()
    except Exception as e:
        print("diag:", e)
        return None
    STATE["reason"] = reason_name(rr)
    STATE["summary"] = summary(rr, prev, cd)
    if rr == 1 and not cd:            # power-on: nothing to report
        print("diag:", STATE["summary"])
        return STATE["summary"]
    lines = report(rr, prev, cd)
    for x in lines:
        print("diag>", x)
    try:
        _rotate("diag", "txt")
        with open(config_store.path("diag_1.txt"), "w") as f:
            f.write("\n".join(lines) + "\n")
    except Exception as e:
        print("diag: save:", e)
    if cd:
        try:
            ok = _save_coredump(cd)
            print("diag: core dump saved to coredump_1.bin" + ("" if ok else " (incomplete)"))
        except Exception as e:
            print("diag: core dump save:", e)
    log(STATE["summary"])
    return STATE["summary"]
