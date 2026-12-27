"""Hardware layer (hal.py) of the Tab5."""
import config_store
import hal


def test_tab5_pins_and_defaults():
    assert hal.BOARD == "Tab5" and not hal.HAS_BUTTONS
    assert hal.LAN_PINS == {"cs": 52, "rst": 48, "int": 51}
    assert hal.LAN_SPI == {"id": 1, "sck": 5, "mosi": 18, "miso": 19}
    c = config_store.defaults()
    assert (c["lan"]["cs"], c["lan"]["rst"], c["lan"]["int"]) == (52, 48, 51)
    assert c["wifi"]["mode"] == "off"                      # on the cable; without LAN the emergency access point starts
    assert hal.auto_rotation() == (3, "Tab5")
    assert hal.button_pressed("A") is False


def test_socket_budget_on_pc():
    assert hal.SOCKETS_FREE == 32 and hal.firmware_name() == "PC"
    assert hal.battery() == (None, None)
