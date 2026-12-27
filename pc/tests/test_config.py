"""Settings: defaults, taking over the config.json of another project, atomic saving."""
import json

import app
import app_info
import config_store


def test_defaults_contain_app_section():
    c = config_store.defaults()
    assert c["app"] == app.DEFAULT_CONFIG and c["ap"]["ssid"] == app_info.AP_SSID
    assert c["general"]["start_screen"] == "clock" and c["web"]["https"] is True


def test_old_config_keeps_network_and_access(tmp_path, monkeypatch):
    """config.json of another project: network, access point and colours stay, unknown sections are dropped."""
    monkeypatch.setattr(config_store, "_data_dir", str(tmp_path))
    (tmp_path / "config.json").write_text(json.dumps({
        "wifi": {"mode": "sta", "ssid": "net", "password": "pw"},
        "lan": {"timeout_s": 40, "static": {"enabled": True, "ip": "192.0.2.50", "netmask": "255.255.255.0",
                                            "gateway": "192.0.2.1", "dns": ""}},
        "ap": {"ssid": "Other", "password": "own-password"},
        "display": {"theme": {"preset": "night"}},
        "general": {"start_screen": "home", "other_view": "x"},
        "other": {"enabled": True, "token": "x"},
        "app": {"boards": [1], "display_pin": "1234"},
    }))
    c = config_store.load_config()
    assert c["wifi"]["ssid"] == "net" and c["lan"]["timeout_s"] == 40 and c["lan"]["static"]["ip"] == "192.0.2.50"
    assert c["ap"]["ssid"] == "Other" and c["ap"]["password"] == "own-password"
    assert c["display"]["theme"]["preset"] == "night"
    assert c["app"] == app.DEFAULT_CONFIG and "other" not in c and "other_view" not in c["general"]


def test_save_is_atomic_and_filtered(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "_data_dir", str(tmp_path))
    c = config_store.defaults()
    c["app"]["node"]["host"] = "192.0.2.5"
    c["app"]["unknown"] = 1
    clean = config_store.save_config(c)
    assert "unknown" not in clean["app"]
    assert not (tmp_path / (config_store.FILE + ".tmp")).exists()
    assert config_store.load_config()["app"]["node"]["host"] == "192.0.2.5"


def test_settings_of_tab5_home_are_never_changed(tmp_path, monkeypatch):
    """Network comes from config.json on the first start; saving goes to our own file, config.json stays as it is."""
    monkeypatch.setattr(config_store, "_data_dir", str(tmp_path))
    home = json.dumps({"wifi": {"mode": "sta", "ssid": "net", "password": "pw"},
                       "app": {"boards": [{"tiles": [1, 2]}], "node": {"host": "192.0.2.99"}}}).encode()
    (tmp_path / "config.json").write_bytes(home)
    c = config_store.load_config()
    assert c["wifi"]["ssid"] == "net" and c["app"] == app.DEFAULT_CONFIG
    c["wifi"]["ssid"] = "other"
    c["app"]["node"]["host"] = "192.0.2.5"
    config_store.save_config(c)
    config_store.save_config(config_store.load_config())
    c = config_store.load_config()
    assert c["wifi"]["ssid"] == "other" and c["app"]["node"]["host"] == "192.0.2.5"
    assert (tmp_path / "config.json").read_bytes() == home
    # own file damaged: back to the network settings of config.json instead of no network at all
    (tmp_path / config_store.FILE).write_text("{")
    assert config_store.load_config()["wifi"]["ssid"] == "net"
    assert (tmp_path / "config.json").read_bytes() == home
