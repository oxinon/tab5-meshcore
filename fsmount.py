# Mount /flash (LittleFS) again with a larger lookahead.
#
# Background (endurance test): single writes to /flash took up to 11 s
# while running. LittleFS looks for free blocks in a window ("lookahead"); when it is
# used up, it reads the WHOLE file system (all directories and block lists of all files).
# UIFlow mounts /flash with the default (lookahead 32 bytes = 256 of 1216 blocks). With a
# window over the whole area (152 bytes = 1216 blocks) this pass becomes rare.
# progsize stays 32 as when formatting (inisetup), readsize 128 as intended there.
#
# Has to run before the first file access (top of main.py). If something fails, /flash is mounted
# as before and the program runs as usual.

LOOKAHEAD = 160        # bytes, multiple of 8; 160 * 8 = 1280 blocks >= 1216 (vfs 4.75 MB / 4 KB)
INFO = {"tuned": False, "err": None}


def tune(lookahead=LOOKAHEAD):
    try:
        import vfs
        import os
        from flashbdev import vfs_bdev
    except ImportError:
        return False                    # PC tests / other firmware
    if vfs_bdev is None:
        return False
    try:
        os.chdir("/")
        vfs.umount("/flash")
    except OSError as e:
        INFO["err"] = "umount " + repr(e)
        try:
            os.chdir("/flash")
        except OSError:
            pass
        return False
    try:
        vfs.mount(vfs.VfsLfs2(vfs_bdev, readsize=128, progsize=32, lookahead=lookahead), "/flash")
        INFO["tuned"] = True
    except Exception as e:
        INFO["err"] = "mount " + repr(e)
        vfs.mount(vfs_bdev, "/flash")    # as UIFlow (_boot.py)
    os.chdir("/flash")
    return INFO["tuned"]
