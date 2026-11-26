"""MERKUR's own private certificate, so the phone gets a secure (https) address over Tailscale.

Nothing is registered anywhere online. On first start MERKUR makes:
  data/tls/merkur-ca.crt   a private certificate authority: AirDrop this to the iPhone once
  data/tls/server.crt/.key the certificate the app uses, signed by that authority
The server certificate is renewed by itself before it expires (iPhones accept at most
about a year); the authority lasts ten years, so the phone only needs it installed once.
Uses the openssl that ships with macOS.
"""
import json
import shutil
import ssl
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from .db import DATA_DIR

DIR = DATA_DIR / "tls"
CA_CRT, CA_KEY = DIR / "merkur-ca.crt", DIR / "merkur-ca.key"
CRT, KEY = DIR / "server.crt", DIR / "server.key"
SERVER_DAYS = 397
RENEW_BEFORE = timedelta(days=30)


def openssl():
    return shutil.which("openssl") or "/usr/bin/openssl"


def run(*args):
    subprocess.run([openssl(), *args], check=True, capture_output=True, timeout=60)


def tailscale_name(cli_candidates=("tailscale", "/Applications/Tailscale.app/Contents/MacOS/Tailscale")):
    """The Mac's MagicDNS name, e.g. your-mac.tail1234.ts.net, or None."""
    for cli in cli_candidates:
        if shutil.which(cli) or Path(cli).exists():
            try:
                out = subprocess.run([cli, "status", "--json"], capture_output=True, text=True, timeout=5).stdout
                name = (json.loads(out).get("Self") or {}).get("DNSName", "").rstrip(".")
                if name:
                    return name
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
    return None


def expires(crt):
    """Expiry of a certificate file, or None if it can't be read."""
    try:
        out = subprocess.run([openssl(), "x509", "-enddate", "-noout", "-in", str(crt)],
                             capture_output=True, text=True, timeout=10).stdout
        return datetime.strptime(out.strip().split("=", 1)[1].replace("  ", " "), "%b %d %H:%M:%S %Y %Z")
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def names_in(crt):
    try:
        return subprocess.run([openssl(), "x509", "-noout", "-text", "-in", str(crt)],
                              capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def make_ca():
    cnf = DIR / "ca.cnf"
    cnf.write_text("""[req]
distinguished_name=dn
prompt=no
[dn]
CN=MERKUR Private CA
O=MERKUR
[v3_ca]
basicConstraints=critical,CA:TRUE,pathlen:0
keyUsage=critical,keyCertSign,cRLSign
subjectKeyIdentifier=hash
""")
    run("genrsa", "-out", str(CA_KEY), "2048")
    CA_KEY.chmod(0o600)
    run("req", "-new", "-x509", "-sha256", "-days", "3650", "-key", str(CA_KEY), "-out", str(CA_CRT),
        "-config", str(cnf), "-extensions", "v3_ca")
    cnf.unlink()


def make_server(name, ip):
    ext = DIR / "server.ext"
    alt = [f"DNS:{name}", f"DNS:{name.split('.')[0]}", "DNS:localhost"] + ([f"IP:{ip}"] if ip else [])
    ext.write_text(f"""basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName={','.join(alt)}
""")
    csr = DIR / "server.csr"
    run("genrsa", "-out", str(KEY), "2048")
    KEY.chmod(0o600)
    run("req", "-new", "-key", str(KEY), "-subj", f"/CN={name}/O=MERKUR", "-out", str(csr))
    run("x509", "-req", "-sha256", "-in", str(csr), "-CA", str(CA_CRT), "-CAkey", str(CA_KEY),
        "-CAcreateserial", "-days", str(SERVER_DAYS), "-extfile", str(ext), "-out", str(CRT))
    csr.unlink()
    ext.unlink()


def ensure(name, ip=None):
    """Makes or renews the certificates for this name. Returns an SSL context, or None with a printed reason."""
    if not name:
        print("No Tailscale name found (turn on MagicDNS in Tailscale), so the phone address stays http.")
        return None
    try:
        DIR.mkdir(parents=True, exist_ok=True)
        DIR.chmod(0o700)
        ca_end = expires(CA_CRT) if CA_CRT.exists() else None
        if not ca_end or ca_end - datetime.utcnow() < RENEW_BEFORE:
            make_ca()
            print(f"Made a new private certificate. AirDrop {CA_CRT} to your iPhone "
                  "and trust it (see README, 'Face ID on the phone').")
            if CRT.exists():
                CRT.unlink()  # signed by the old authority
        end = expires(CRT) if CRT.exists() else None
        if not end or end - datetime.utcnow() < RENEW_BEFORE or f"DNS:{name}" not in names_in(CRT):
            make_server(name, ip)
        ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(str(CRT), str(KEY))
        return ctx
    except (OSError, subprocess.SubprocessError, ssl.SSLError) as err:
        print(f"Could not set up the private certificate ({err}); the phone address stays http.")
        return None
