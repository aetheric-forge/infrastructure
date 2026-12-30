"""Validate custody exports locally. Never render signing material to disk."""
import base64
from datetime import datetime, timezone
from pathlib import Path
import re

from local_paths import paths, ROOT
from step_storage import profiles, check


def material(live):
    live.require("root","sha256","custody","recovery","issuer_delivery")
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization as ser
    except ImportError:
        raise ValueError("install cryptography>=42 for Step material validation") from None

    directory = paths()["FORGE_CONFIG_DIR"] / (live.env + "-step")
    check(directory.is_dir() and directory.resolve() == directory and
          not directory.is_relative_to(ROOT) and not directory.stat().st_mode & 0o077,
          f"prepare private custody delivery directory {directory} (0700)")

    def read(name):
        path = directory/name
        check(path.is_file(), "missing reviewed Step input " + str(path))
        profiles.private(path)
        return path.read_bytes()

    def certificate(pem, pin):
        cert = x509.load_pem_x509_certificate(pem)
        check(cert.public_bytes(ser.Encoding.PEM) == pem and cert.fingerprint(hashes.SHA256()).hex() == pin,
              "require one canonical PEM certificate matching reviewed SHA-256")
        check(cert.not_valid_before_utc <= datetime.now(timezone.utc) <= cert.not_valid_after_utc
              and cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca,
              "expired, premature or non-CA certificate")
        try:
            check(cert.extensions.get_extension_for_class(x509.KeyUsage).value.key_cert_sign,
                  "CA lacks certificate signing usage")
        except x509.ExtensionNotFound:
            pass
        return cert

    pem = Path(live.v["root"]).read_bytes()
    intermediate = read("intermediate_ca.crt")
    key = read("intermediate_ca_key")
    password = read("password").removesuffix(b"\n")
    pin = read("intermediate.sha256").decode().strip()
    check(re.fullmatch(rb"-----BEGIN ENCRYPTED PRIVATE KEY-----\n[A-Za-z0-9+/=\n]+\n-----END ENCRYPTED PRIVATE KEY-----\n?",key)
          and re.fullmatch(rb"[!-~]+", password) and b"-----BEGIN" not in password,
          "require encrypted PKCS#8 intermediate and one printable password line")
    try:
        root = certificate(pem, live.v["sha256"])
        signer = certificate(intermediate, pin)
        root.verify_directly_issued_by(root)
        signer.verify_directly_issued_by(root)
        public = ser.load_pem_private_key(key, password).public_key()
        check(public == signer.public_key() and public != root.public_key(),
              "expected distinct intermediate signing key")
    except Exception:
        raise ValueError("verify Step CA certificates, validity, fingerprints, chain, intermediate key and password") from None

    def metadata(name):
        return dict(name=name, namespace="step-ca", labels={"aethericforge.ca/environment":live.env})

    return [dict(apiVersion="v1",kind="ConfigMap",metadata=metadata("step-ca-chain"),
                 immutable=True,data={"root_ca.crt":pem.decode(),"intermediate_ca.crt":intermediate.decode()}),
            dict(apiVersion="v1",kind="Secret",metadata=metadata("step-ca-signer"),type="Opaque",
                 immutable=True,data={k:base64.b64encode(v).decode() for k,v in
                                      [("intermediate_ca_key",key),("password",password)]})]
