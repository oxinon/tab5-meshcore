"""Traces of restarts and crashes from the firmware module bmsdiag -- with a simulated module."""
import os
import diag
import config_store


class FakeDiag:
    def __init__(self, rr=3, prev=None, cd=None, raw=b""):
        self.rr, self._prev, self._cd, self.raw = rr, prev, cd, raw
        self.notes, self.erased, self.level = [], False, None

    def log_level(self, n):
        self.level = n

    def reset_reason(self):
        return self.rr

    def prev(self):
        return self._prev

    def coredump(self):
        return None if self.erased else self._cd

    def coredump_read(self, off, n):
        return self.raw[off:off + n]

    def coredump_erase(self):
        self.erased = True
        return True

    def note(self, s):
        self.notes.append(s)


def _use(monkeypatch, tmp_path, fake):
    monkeypatch.setattr(diag, "bmsdiag", fake)
    monkeypatch.setattr(config_store, "data_dir", lambda: str(tmp_path))


def test_without_module_nothing_happens(monkeypatch):
    monkeypatch.setattr(diag, "bmsdiag", None)
    assert diag.boot() is None
    diag.note("hb 1 2")             # no error


def test_sw_restart_reports_task(monkeypatch, tmp_path):
    f = FakeDiag(3, {"boots": 7, "restart_task": "hosted_rx", "restart_ms": 8437123,
                     "log": b"hb 8407 20034320 lan=192.0.2.50/1\nW (8437000) transport: slave reset\n"})
    _use(monkeypatch, tmp_path, f)
    logged = []
    s = diag.boot(logged.append)
    assert s == "reset_reason SW(3), esp_restart by task 'hosted_rx' after 8437 s"
    assert logged == [s] and f.level == 2
    txt = open(os.path.join(str(tmp_path), "diag_1.txt")).read()
    assert "previous run (boot #7)" in txt and "slave reset" in txt and "hb 8407" in txt


def test_panic_saves_core_dump_and_erases(monkeypatch, tmp_path):
    raw = bytes(range(256)) * 40          # 10 KB, several blocks of 4 KB
    cd = {"size": len(raw), "ok": True, "task": "mp_task", "pc": 0x4ff01234, "ra": 0x4ff05678,
          "sp": 0x4ff3f000, "mcause": 7, "mtval": 4, "a": tuple(range(8)), "sha": "abc", "stack": bytes(64)}
    f = FakeDiag(4, None, cd, raw)
    _use(monkeypatch, tmp_path, f)
    s = diag.boot(lambda m: None)
    assert s.startswith("reset_reason PANIC(4), core dump: task 'mp_task' pc 0x4ff01234 ra 0x4ff05678 mcause 7")
    assert open(os.path.join(str(tmp_path), "coredump_1.bin"), "rb").read() == raw
    assert f.erased
    txt = open(os.path.join(str(tmp_path), "diag_1.txt")).read()
    assert "stack+000" in txt and "a0-a7 00000000 00000001" in txt


def test_rotation_keeps_four(monkeypatch, tmp_path):
    _use(monkeypatch, tmp_path, FakeDiag(3, {"boots": 1, "restart_task": None, "restart_ms": 0, "log": b"x"}))
    for _ in range(6):
        diag.boot(lambda m: None)
    names = sorted(n for n in os.listdir(str(tmp_path)) if n.startswith("diag_"))
    assert names == ["diag_1.txt", "diag_2.txt", "diag_3.txt", "diag_4.txt"]


def test_poweron_without_dump_is_quiet(monkeypatch, tmp_path):
    _use(monkeypatch, tmp_path, FakeDiag(1, None, None))
    logged = []
    assert diag.boot(logged.append) == "reset_reason POWERON(1)"
    assert logged == [] and not os.listdir(str(tmp_path))


def test_note_passes_through(monkeypatch, tmp_path):
    f = FakeDiag()
    _use(monkeypatch, tmp_path, f)
    diag.note("hb 60 1 lan=-/4")
    assert f.notes == ["hb 60 1 lan=-/4"]


def test_core_dumps_keep_two(monkeypatch, tmp_path):
    cd = {"size": 10, "ok": True}
    for _ in range(4):
        f = FakeDiag(4, None, dict(cd), b"0123456789")
        _use(monkeypatch, tmp_path, f)
        diag.boot(lambda m: None)
    names = sorted(n for n in os.listdir(str(tmp_path)) if n.startswith("coredump_"))
    assert names == ["coredump_1.bin", "coredump_2.bin"]


def test_panic_text_from_bms5(monkeypatch, tmp_path):
    pan = (b"\r\nabort() was called at PC 0x4ff0abcd on core 0\r\n\r\nCore  0 register dump:\r\nMEPC    : 0x4ff00001\r\n"
           b"E (5) core_dump_flash: Not enough space\r\n")
    f = FakeDiag(4, {"boots": 2, "restart_task": None, "restart_ms": 0, "log": b"hb 1", "panic": pan})
    _use(monkeypatch, tmp_path, f)
    s = diag.boot(lambda m: None)
    assert s == "reset_reason PANIC(4), panic: abort() was called at PC 0x4ff0abcd on core 0"
    txt = open(os.path.join(str(tmp_path), "diag_1.txt")).read()
    assert "panic output" in txt and "Not enough space" in txt and "MEPC" in txt
