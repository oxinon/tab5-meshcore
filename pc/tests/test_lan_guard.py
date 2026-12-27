"""Self-healing of the LAN -- decision, target of the probe, age of the last source, log file."""
import lan_guard as lg
import config_store
import httpc
import eth

G = dict(lg.DEFAULTS)


def _reset():
    lg.STATE.update(probe_ok_once=False, probe_fails=0, stage=0)
    lg._T["stage"] = None


def test_no_action_before_probe_ever_worked():
    _reset()
    for _ in range(10):
        assert lg.decide(G, False, 999, 100, None, None) is None      # the target never answers


def test_source_alive_means_no_action():
    _reset()
    lg.decide(G, True, 5, 0, None, None)
    for _ in range(5):
        assert lg.decide(G, False, 10, 30, None, None) is None        # one source still answers


def test_escalation_w5500_then_reboot_then_recovered():
    _reset()
    assert lg.decide(G, True, 1, 0, None, None) is None
    assert lg.decide(G, False, 200, 30, None, None) is None
    assert lg.decide(G, False, 230, 60, None, None) is None
    assert lg.decide(G, False, 260, 90, None, None) == "w5500"
    assert lg.decide(G, False, 290, 120, None, None) is None          # waiting time after the restart of the W5500
    assert lg.decide(G, False, 380, 180, None, None) == "reboot"
    assert lg.decide(G, True, 0, 210, None, None) == "recovered"
    assert lg.STATE["stage"] == 0


def test_w5500_restart_heals():
    _reset()
    lg.decide(G, True, 1, 0, None, None)
    for t in (30, 60):
        lg.decide(G, False, 300, t, None, None)
    assert lg.decide(G, False, 300, 90, None, None) == "w5500"
    assert lg.decide(G, True, 0, 120, None, None) == "recovered"


def test_reboot_rate_limited():
    _reset()
    lg.decide(G, True, 1, 0, None, None)
    for t in (30, 60, 90):
        lg.decide(G, False, 300, t, None, None)
    assert lg.decide(G, False, 300, 200, 10000, 10000 + 600) == "reboot_suppressed"


def test_disabled():
    _reset()
    g = dict(G, enabled=False)
    lg.decide(g, True, 1, 0, None, None)
    for t in range(1, 10):
        assert lg.decide(g, False, 999, t * 30, None, None) is None


def test_probe_target(monkeypatch):
    monkeypatch.setitem(eth._state, "dns", "192.168.1.1")
    monkeypatch.setitem(eth._state, "gateway", "192.168.1.254")
    assert lg.probe_target() == "192.168.1.254"          # gateway first
    monkeypatch.setitem(eth._state, "gateway", None)
    assert lg.probe_target() == "192.168.1.1"


def test_source_age(monkeypatch):
    monkeypatch.setattr(httpc, "LAST_OK", [None])
    assert httpc.last_ok_age_s() is None
    monkeypatch.setattr(httpc, "LAST_OK", [5000])
    monkeypatch.setattr(httpc, "ticks_ms", lambda: 65000)
    assert httpc.last_ok_age_s() == 60


def test_log_file_trimmed(tmp_path):
    old = config_store.data_dir()
    config_store.set_data_dir(str(tmp_path))
    try:
        for i in range(40):
            lg.log("line {}".format(i))
        lines = lg.read_log()
        assert len(lines) == lg.LOG_LINES and lines[-1].endswith("line 39")
    finally:
        config_store.set_data_dir(old)
