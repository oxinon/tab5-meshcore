"""perf: assign a stall to what was running when it began; times of flash writes."""
import perf


def test_stall_attributed_to_label_at_start(monkeypatch):
    now = [1000]
    monkeypatch.setattr(perf, "_ms", lambda: now[0])
    perf.begin("record")
    now[0] = 1050
    perf.begin("flash:oplog")      # blocked from 1050 to 2550
    now[0] = 2550
    perf.begin("room")             # then the display draws
    now[0] = 2570
    name, into, nxt = perf._at(1100)
    assert (name, into, nxt) == ("flash:oplog", 50, "room")


def test_flash_times(monkeypatch):
    perf.FLASH.clear()
    now = [0]
    monkeypatch.setattr(perf, "_ms", lambda: now[0])
    now[0] = 120
    assert perf.flash("config", 0) == 120
    now[0] = 150
    perf.flash("config", 140)
    assert perf.FLASH["config"] == [2, 120, 10]
    assert perf.summary()["flash"]["config"] == [2, 120, 10]


def test_lag50_attribution():
    """Assign every delay > 50 ms to what was running (count, longest, sum), the last 20 as a list."""
    import perf
    perf.LAG50.clear(); del perf.RECENT50[:]; del perf.STALLS[:]
    t = perf._ms()
    perf.begin("crah3")
    perf._lag(60, perf._ms())
    perf._lag(80, perf._ms())
    perf.begin("web_tls")
    perf._lag(120, perf._ms())
    s = perf.summary()
    assert s["lag50_by"]["crah3"] == [2, 80, 140] and s["lag50_by"]["web_tls"] == [1, 120, 120]
    assert [r[2] for r in s["lag50_recent"]] == ["crah3", "crah3", "web_tls"] and len(s["stalls"]) == 1
    for i in range(30):
        perf._lag(55, perf._ms())
    assert len(perf.summary()["lag50_recent"]) == 20


def test_hb_line_lists_new_stalls(monkeypatch):
    """The heartbeat line names the stalls since the last heartbeat (at most 3)."""
    monkeypatch.setattr(perf, "STALLS", [[10, 150, "old", 5, "x"], [40, 231, "flash:trend_f", 79, "genset"],
                                         [41, 120, "a", 1, "b"], [45, 300, "c", 2, "d"], [50, 9000, "ups", 8, "clock"]])
    line = perf.hb_line(60, 123, "192.0.2.50/5", 30)
    assert line.startswith("hb 60 123 lan=192.0.2.50/5 ")
    assert "stall=9000ms@ups+8>clock" in line and "stall=300ms@c+2>d" in line
    assert "flash:trend_f" not in line and "old" not in line      # only the last 3 since 30 s
    assert perf.hb_line(60, 1, "-/4", 51) == "hb 60 1 lan=-/4"


def test_eth_brief(monkeypatch):
    import eth

    class Nic:
        def status(self):
            return 4
    monkeypatch.setattr(eth, "_nic", Nic())
    monkeypatch.setitem(eth._state, "present", True)
    monkeypatch.setitem(eth._state, "ip", None)
    assert eth.brief() == "-/4"
    monkeypatch.setattr(eth, "_nic", None)
    monkeypatch.setitem(eth._state, "ip", "192.0.2.50")
    assert eth.brief() == "192.0.2.50/?"
