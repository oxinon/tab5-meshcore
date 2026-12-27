#!/usr/bin/env python3
"""Copy files to the Tab5 (UIFlow2/MicroPython) -- in ONE serial connection.

Why not simply mpremote?  Opening the USB port often restarts the ESP32 (USB-Serial-JTAG), or the start
application of UIFlow2 is still running. mpremote sends Ctrl-C exactly once, right after opening -- while
the device is still booting -- and hangs or gives up with "could not enter raw repl". This script waits
for the start, sends Ctrl-C until ">>>" comes, and then does everything in the raw REPL without reconnecting.

  python3 tools/upload.py --port /dev/ttyACM0 --src STAGE_DIR [--dest /flash]
         [--tls DIR] [--force-tls] [--rm PATH ...] [--check]

  --src DIR    copy the content of DIR to --dest (folders are created); unchanged files
               (same SHA-256) are skipped.
  --tls DIR    cert.der/key.der to DEST/tls -- only if there is no cert.der yet
               (or --force-tls). Prints "TLS_UPLOADED" if they were copied.
  --rm PATH    delete files/empty folders on the device (errors do not matter).
  --check      only connect and show device/memory.
  --romfs IMG --romfs-id ID
               write a ROMFS image (mpremote romfs build) into the partition "romfs" -- only if
               /rom/romfs_id.txt on the device does not contain ID. Prints "ROMFS_WRITTEN".
  --reset      restart at the end (machine.reset)

Needs only pyserial (comes with mpremote).
"""
import argparse
import base64
import hashlib
import json
import os
import sys
import time

try:
    import serial
except ImportError:
    sys.exit("pyserial is missing:  pip install --user pyserial   (or: pip install --user mpremote)")


class DeviceError(Exception):
    pass


class Raw:
    def __init__(self, port, verbose=False):
        self.verbose = verbose
        # exclusive: a second program (open REPL in another window) is noticed at once
        try:
            self.s = serial.Serial(port, 115200, timeout=0.1, exclusive=True)
        except TypeError:
            self.s = serial.Serial(port, 115200, timeout=0.1)
        except serial.SerialException as e:
            raise DeviceError("Port {} cannot be opened: {}".format(port, e))

    def close(self):
        try:
            self.s.write(b"\r\x02")          # back to the normal REPL
            self.s.flush()
        except Exception:
            pass
        self.s.close()

    def _read_until(self, end, timeout):
        buf = b""
        t0 = time.time()
        while time.time() - t0 < timeout:
            c = self.s.read(4096)
            if c:
                buf += c
                if end in buf:
                    return buf
        raise DeviceError("Zeitlimit, erwartet {!r}, zuletzt: {!r}".format(end, buf[-200:]))

    def interrupt(self, timeout=40):
        """Wait for the start and stop the running program until the REPL shows '>>>'."""
        t0 = time.time()
        buf = b""
        lines = 0
        last_send = 0
        while time.time() - t0 < timeout:
            if time.time() - last_send > 0.7:
                self.s.write(b"\r\x03")
                last_send = time.time()
            c = self.s.read(4096)
            if c:
                buf = (buf + c)[-4000:]
                lines += c.count(b"\n")
                if self.verbose:
                    sys.stdout.write(c.decode("utf-8", "replace"))
            if buf.rstrip().endswith(b">>>"):
                # wait a moment: is there more boot output?
                time.sleep(0.4)
                more = self.s.read(4096)
                if not more or more.rstrip().endswith(b">>>"):
                    return lines
                buf += more
        raise DeviceError("no REPL ('>>>') after {} s; last output:\n{}".format(
            timeout, buf[-600:].decode("utf-8", "replace")))

    def enter_raw(self):
        for _ in range(3):
            self.s.reset_input_buffer()
            self.s.write(b"\r\x01")
            try:
                self._read_until(b"raw REPL; CTRL-B to exit\r\n>", 3)
                return
            except DeviceError:
                self.s.write(b"\r\x03\r\x02")
                time.sleep(0.5)
        raise DeviceError("The raw REPL cannot be opened")

    def exec(self, code, timeout=30):
        """Run code in the raw REPL. Answer: OK <stdout> \x04 <stderr> \x04 >"""
        if isinstance(code, str):
            code = code.encode()
        self.s.reset_input_buffer()
        for i in range(0, len(code), 256):
            self.s.write(code[i:i + 256])
            time.sleep(0.01)          # as pyboard.py: do not overrun the USB buffer of the ESP32
        self.s.write(b"\x04")
        buf = b""
        t0 = time.time()
        while time.time() - t0 < timeout:
            c = self.s.read(4096)
            if c:
                buf += c
                k = buf.find(b"OK")
                if k >= 0:
                    parts = buf[k + 2:].split(b"\x04")
                    if len(parts) >= 3 and parts[2].startswith(b">"):
                        if parts[1].strip():
                            raise DeviceError(parts[1].decode("utf-8", "replace").strip())
                        return parts[0].decode("utf-8", "replace")
                elif len(buf) > 2 and not buf.startswith(b"O"):
                    # raw REPL refuses (e.g. syntax too long) -> show the message
                    pass
        raise DeviceError("Time limit while running code, last: {!r}".format(buf[-200:]))


def remote_hashes(dev, paths):
    code = """import os, hashlib, binascii
r = {}
for p in %s:
    try:
        h = hashlib.sha256()
        with open(p, 'rb') as f:
            while True:
                b = f.read(1024)
                if not b:
                    break
                h.update(b)
        r[p] = binascii.hexlify(h.digest()).decode()
    except OSError:
        pass
print(r)""" % repr(paths)
    out = dev.exec(code, timeout=120).strip()
    return json.loads(out.replace("'", '"')) if out else {}


def put_file(dev, local, remote):
    with open(local, "rb") as f:
        data = f.read()
    dev.exec("import binascii\nf = open(%r, 'wb')\nw = f.write\na = binascii.a2b_base64" % remote)
    try:
        for i in range(0, len(data), 1536):
            dev.exec("w(a(%r))" % base64.b64encode(data[i:i + 1536]).decode())
    finally:
        dev.exec("f.close()")
    return len(data)


def mkdirs(dev, dirs):
    dev.exec("""import os
for d in %r:
    try:
        os.mkdir(d)
    except OSError:
        pass""" % sorted(dirs))


def write_romfs(dev, image, rom_id, force=False):
    """Write a ROMFS image into the partition (like 'mpremote romfs deploy', but in this connection)."""
    import zlib
    with open(image, "rb") as f:
        img = f.read()
    out = dev.exec("""import vfs
n = vfs.rom_ioctl(1) if hasattr(vfs, 'rom_ioctl') else 0
cur = ''
try:
    cur = open('/rom/romfs_id.txt').read().strip()
except Exception:
    pass
size = 0
if n and n > 0:
    dev = vfs.rom_ioctl(2, 0)
    size = dev.ioctl(4, 0) * dev.ioctl(5, 0)
print(n, size, cur)""").split()
    n, size, cur = int(out[0]), int(out[1]), (out[2] if len(out) > 2 else "")
    if n <= 0:
        raise DeviceError("no ROMFS partition (needs tab5-firmware, or install with ROMFS=0)")
    if rom_id and cur == rom_id and not force:
        print("    ROMFS unchanged ({})".format(rom_id))
        return False
    if len(img) > size:
        raise DeviceError("ROMFS image too large: {} > {} bytes".format(len(img), size))
    # get dev again on the device (do not rely on the previous exec: NameError seen once)
    bs = int(dev.exec("import vfs\ndev = vfs.rom_ioctl(2, 0)\nprint(dev.ioctl(5, 0))").strip().split()[-1])
    print("    writing ROMFS: {} KB (id {})".format(len(img) // 1024, rom_id))
    # Every command gets vfs/dev/imports itself: in the first run after stopping the application
    # the globals were lost between two commands (NameError: dev, seen several times).
    pre = ("import vfs\nfrom binascii import a2b_base64\nfrom io import BytesIO\nfrom deflate import DeflateIO, RAW\n"
           "dev = vfs.rom_ioctl(2, 0)\n")
    dev.exec("import vfs\ntry:\n vfs.umount('/rom')\nexcept Exception:\n pass")
    nblk = (len(img) + bs - 1) // bs
    dev.exec(pre + "for b in range(%d):\n dev.ioctl(6, b)" % nblk, timeout=60)
    chunk = min(4096, bs)
    t0 = time.time()
    # Block 0 (ROMFS header with romfs_id.txt) last: if writing is interrupted, the header is still erased and
    # the next run writes everything again.
    for off in list(range(chunk, len(img), chunk)) + [0]:
        part = img[off:off + chunk]
        part += bytes(chunk - len(part))
        c = zlib.compressobj(wbits=-9)
        z = c.compress(part) + c.flush()
        dev.exec(pre + "buf = DeflateIO(BytesIO(a2b_base64(%r)), RAW, 9).read()\ndev.writeblocks(%d, buf, %d)"
                 % (base64.b64encode(z).decode(), off // bs, off % bs))
    print("    ROMFS geschrieben in {:.0f} s".format(time.time() - t0))
    print("ROMFS_WRITTEN")
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="/dev/ttyACM0")
    ap.add_argument("--src")
    ap.add_argument("--dest", default="/flash")
    ap.add_argument("--tls")
    ap.add_argument("--force-tls", action="store_true")
    ap.add_argument("--rm", nargs="*", default=[])
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--romfs")
    ap.add_argument("--romfs-id", default="")
    ap.add_argument("--force-romfs", action="store_true")
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()

    dev = Raw(a.port, a.verbose)
    try:
        print("    waiting for the device and stopping the running program (Ctrl-C) ...")
        n = dev.interrupt()
        if n:
            print("    ({} lines of boot output skipped)".format(n))
        dev.enter_raw()
        info = dev.exec("import os, gc\ngc.collect()\nst = os.statvfs(%r)\n"
                        "print(os.uname().machine, '|', os.uname().release, '|', st[0] * st[3] // 1024, '|', gc.mem_free())"
                        % a.dest).strip()
        machine, rel, free_kb, mem = [x.strip() for x in info.split("|")]
        print("    connected: {} (MicroPython {}), {} KB free on {}, RAM free {} KB".format(
            machine, rel, free_kb, a.dest, int(mem) // 1024))
        if a.check:
            return 0
        if a.romfs:
            write_romfs(dev, a.romfs, a.romfs_id, a.force_romfs)

        files = []                                   # (local, remote)
        dirs = set()
        if a.src:
            for root, dnames, fnames in os.walk(a.src):
                dnames.sort()
                rel_root = os.path.relpath(root, a.src)
                rdir = a.dest if rel_root == "." else a.dest + "/" + rel_root.replace(os.sep, "/")
                if rel_root != ".":
                    dirs.add(rdir)
                for fn in sorted(fnames):
                    files.append((os.path.join(root, fn), rdir + "/" + fn))
        if a.tls:
            has = dev.exec("import os\ntry:\n    print('cert.der' in os.listdir(%r))\nexcept OSError:\n    print(False)"
                           % (a.dest + "/tls")).strip() == "True"
            if has and not a.force_tls:
                print("    HTTPS certificate on the device stays (NEW_CERT=1 for a new one)")
            else:
                dirs.add(a.dest + "/tls")
                for fn in ("cert.der", "key.der"):
                    files.append((os.path.join(a.tls, fn), a.dest + "/tls/" + fn))
                print("TLS_UPLOADED")

        if dirs:
            # parents before children
            mkdirs(dev, sorted(dirs, key=lambda d: d.count("/")))
        if files:
            remote = remote_hashes(dev, [r for _, r in files])
            todo = []
            for l, r in files:
                with open(l, "rb") as f:
                    if remote.get(r) != hashlib.sha256(f.read()).hexdigest():
                        todo.append((l, r))
            print("    {} files, {} unchanged, {} to copy".format(len(files), len(files) - len(todo), len(todo)))
            total = 0
            t0 = time.time()
            for i, (l, r) in enumerate(todo, 1):
                sys.stdout.write("    [{}/{}] {} ".format(i, len(todo), r))
                sys.stdout.flush()
                n = put_file(dev, l, r)
                total += n
                print("({} KB)".format((n + 1023) // 1024))
            if todo:
                dt = max(time.time() - t0, 0.1)
                print("    {} KB in {:.0f} s".format(total // 1024, dt))
        if a.rm:
            dev.exec("""import os
for p in %r:
    try:
        os.remove(p)
    except OSError:
        try:
            os.rmdir(p)
        except OSError:
            pass""" % a.rm)
        dev.exec("import os\nos.sync() if hasattr(os, 'sync') else None")
        if a.reset:
            print("    restarting ...")
            dev.s.write(b"import machine\r\nmachine.reset()\r\n\x04")
            dev.s.flush()
            time.sleep(0.5)
        return 0
    except DeviceError as e:
        print("\nFEHLER: {}".format(e), file=sys.stderr)
        return 2
    finally:
        dev.close()


if __name__ == "__main__":
    sys.exit(main())
