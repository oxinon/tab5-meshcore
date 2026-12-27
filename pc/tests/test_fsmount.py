import fsmount


def test_tune_is_noop_off_device():
    """On the PC there is no vfs/flashbdev: tune() does nothing and returns False."""
    assert fsmount.tune() is False and fsmount.INFO["tuned"] is False


def test_lookahead_covers_all_blocks():
    # vfs on the Tab5: 1216 blocks of 4 KB -> the window in bits has to cover all, a multiple of 8 bytes
    assert fsmount.LOOKAHEAD % 8 == 0 and fsmount.LOOKAHEAD * 8 >= 1216
