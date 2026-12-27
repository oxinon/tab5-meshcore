"""Rules for MicroPython that do not show on the PC.

1. No imports of built-in modules in functions: MicroPython does not enter extensible built-in modules
   (time, machine, socket, binascii) into sys.modules and searches the file system at every "import"
   first -- ~110-130 ms per call on a Core2 (measured).
2. No Exception.__init__(self): MicroPython does not know it (AttributeError) -- super().__init__().
3. Every .py in the project folder goes to the device (copy_to_tab5.sh collects *.py) -- so do not
   put helper scripts there that have no business on the device (they belong into tools/ or pc/).
4. No folder of the project has the name of a module (/flash/catalog would hide catalog.py).
"""
import ast
import os

import pytest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
SLOW = {"time", "utime", "machine", "socket", "usocket", "binascii", "ubinascii"}
# places that run rarely (restart, start, hourly NTP sync)
ALLOWED = {
    ("hal.py", "reset"),
    ("hal.py", "hostname"),       # the result is cached
    ("hal.py", "__init__"),       # I2C/pins: once at the start
    ("hal.py", "open_uart"),      # once at the start
    ("ntp_clock.py", "*"),        # setting the clock: at the start and every hour
    ("eth.py", "*"),              # start of LAN
    ("wifi_manager.py", "*"),     # start of WiFi
    ("main.py", "*"),
}


def _py_files():
    return sorted(n for n in os.listdir(ROOT) if n.endswith(".py"))


def _slow_imports(path):
    tree = ast.parse(open(path, encoding="utf-8").read())
    found = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for node in ast.walk(fn):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            for n in names:
                if n.split(".")[0] in SLOW:
                    found.append((fn.name, n, node.lineno))
    return found


def test_no_slow_imports_in_functions():
    bad = []
    for name in _py_files():
        if (name, "*") in ALLOWED:
            continue
        for fn, mod, line in _slow_imports(os.path.join(ROOT, name)):
            if (name, fn) not in ALLOWED:
                bad.append("{}:{} {}() import {}".format(name, line, fn, mod))
    assert not bad, "Move the import to module level:\n" + "\n".join(bad)


def test_no_base_exception_init_calls():
    bad = []
    for name in _py_files():
        for i, line in enumerate(open(os.path.join(ROOT, name), encoding="utf-8"), 1):
            if "Exception.__init__(" in line or "Error.__init__(" in line:
                bad.append("{}:{}".format(name, i))
    assert not bad, "super().__init__() verwenden:\n" + "\n".join(bad)


def test_no_folder_shadows_a_module():
    mods = {n[:-3] for n in _py_files()}
    dirs = {n for n in os.listdir(ROOT) if os.path.isdir(os.path.join(ROOT, n))}
    assert not mods & dirs


def test_perf_heap_runs_on_cpython():
    import perf
    perf._heap(0)
    perf._heap(70000)


@pytest.mark.skipif(not __import__("shutil").which("mpy-cross"), reason="mpy-cross is not installed")
def test_every_module_compiles_for_micropython(tmp_path):
    """mpy-cross compiles every module (MicroPython syntax, e.g. no f-strings with = or walrus in lambdas)."""
    import subprocess
    for name in _py_files():
        r = subprocess.run(["mpy-cross", os.path.join(ROOT, name), "-o", str(tmp_path / (name[:-3] + ".mpy"))],
                           capture_output=True, text=True)
        assert r.returncode == 0, name + ": " + r.stderr


def test_no_cpython_only_methods():
    """Methods that do not exist in MicroPython (e.g. float.is_integer())."""
    bad = []
    for name in sorted(os.listdir(ROOT)):
        if name.endswith(".py"):
            src = open(os.path.join(ROOT, name)).read()
            for m in (".is_integer(", ".removeprefix(", ".removesuffix(", ".casefold(", ".isdecimal("):
                if m in src:
                    bad.append("{}: {}".format(name, m))
    assert not bad, bad
