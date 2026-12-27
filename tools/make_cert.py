#!/usr/bin/env python3
"""
Makes a self-signed HTTPS certificate for the device (runs on the PC).

The device cannot make keys itself. This script makes an EC key (P-256, fast on the ESP32) and a
certificate, valid for 10 years, for the given names/IP addresses. copy_to_tab5.sh calls it by
itself if the device has none yet.

Usage:
  python3 tools/make_cert.py [--ip 192.168.0.50] [--name tab5.local] [--out tls]

Result in --out (default tls/):
  cert.der, key.der   -> go to /flash/tls/ on the device
  cert.pem, key.pem   -> for running on the PC (pc/run_pc.py)
  <SLUG>.crt          -> to import into browser/operating system, so that the warning disappears
                         (the IP address or name used to open the device has to be in the certificate)

Needs the Python package "cryptography" (pip install cryptography) or the program openssl.
"""

import argparse
import datetime
import ipaddress
import os
import shutil
import subprocess
import sys
import tempfile

DEFAULT_IPS = ["192.168.4.1"]                 # address in access point mode
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import app_info  # noqa: E402  (SLUG of the application)

DEFAULT_NAMES = [app_info.SLUG, app_info.SLUG + ".local"]
DAYS = 3650


def with_cryptography(out, cn, ips, names):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Tab5 MeshCore")])
    san = [x509.DNSName(n) for n in names] + [x509.IPAddress(ipaddress.ip_address(i)) for i in ips]
    now = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now)
            .not_valid_after(now + datetime.timedelta(days=DAYS))
            .add_extension(x509.SubjectAlternativeName(san), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(key, hashes.SHA256()))
    files = {
        "cert.der": cert.public_bytes(serialization.Encoding.DER),
        "cert.pem": cert.public_bytes(serialization.Encoding.PEM),
        "key.der": key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.TraditionalOpenSSL,
                                     serialization.NoEncryption()),
        "key.pem": key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                     serialization.NoEncryption()),
    }
    for fn, data in files.items():
        with open(os.path.join(out, fn), "wb") as f:
            f.write(data)


def with_openssl(out, cn, ips, names):
    exe = shutil.which("openssl")
    if not exe:
        sys.exit("Neither the Python package 'cryptography' nor 'openssl' was found. "
                 "Install one of them: pip install cryptography")
    san = ",".join(["DNS:" + n for n in names] + ["IP:" + i for i in ips])
    with tempfile.TemporaryDirectory() as tmp:
        key = os.path.join(out, "key.pem")
        subprocess.check_call([exe, "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", key])
        cnf = os.path.join(tmp, "req.cnf")
        with open(cnf, "w") as f:
            f.write("[req]\ndistinguished_name=dn\nprompt=no\nx509_extensions=ext\n[dn]\nCN={}\nO=Tab5 MeshCore\n"
                    "[ext]\nsubjectAltName={}\nbasicConstraints=critical,CA:FALSE\nextendedKeyUsage=serverAuth\n"
                    .format(cn, san))
        subprocess.check_call([exe, "req", "-new", "-x509", "-key", key, "-out", os.path.join(out, "cert.pem"),
                               "-days", str(DAYS), "-sha256", "-config", cnf])
        subprocess.check_call([exe, "x509", "-in", os.path.join(out, "cert.pem"), "-outform", "DER",
                               "-out", os.path.join(out, "cert.der")])
        subprocess.check_call([exe, "ec", "-in", key, "-outform", "DER", "-out", os.path.join(out, "key.der")],
                              stderr=subprocess.DEVNULL)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[1], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ip", action="append", default=[], help="IP address of the hub (several allowed)")
    ap.add_argument("--name", action="append", default=[], help="host name of the hub (several allowed)")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tls"))
    ap.add_argument("--force", action="store_true", help="overwrite an existing certificate")
    a = ap.parse_args(argv)
    for i in a.ip:
        ipaddress.ip_address(i)
    ips = list(dict.fromkeys(a.ip + DEFAULT_IPS))
    names = list(dict.fromkeys(a.name + DEFAULT_NAMES))
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    if os.path.exists(os.path.join(out, "cert.der")) and not a.force:
        print("Certificate already in {} (use --force to make a new one)".format(out))
        return 0
    cn = (a.name or a.ip or [app_info.SLUG])[0]
    try:
        with_cryptography(out, cn, ips, names)
        how = "cryptography"
    except ImportError:
        with_openssl(out, cn, ips, names)
        how = "openssl"
    shutil.copyfile(os.path.join(out, "cert.pem"), os.path.join(out, app_info.SLUG + ".crt"))
    for fn in ("key.der", "key.pem"):
        os.chmod(os.path.join(out, fn), 0o600)
    print("Certificate made with {} in {}".format(how, out))
    print("  valid for: " + ", ".join(names + ips))
    return 0


if __name__ == "__main__":
    sys.exit(main())
