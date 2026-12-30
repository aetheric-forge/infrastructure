"""Interactive creation of missing Phase 1 credentials, outside the checkout."""
import base64
import binascii
import getpass
import json
import os
from pathlib import Path
import sys
import tempfile
import warnings

from step_storage import profiles, check


def hidden(label):
    # getpass normally falls back to echoing input when terminal control fails.
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(label + ": ")
        except getpass.GetPassWarning:
            raise ValueError("cannot disable terminal echo, stopping") from None


def destinations(profile):
    root = Path.home()/".config/aetheric-forge/infrastructure"
    registry = root/"profiles.json"
    check(registry.is_file(), "enroll Phase 1 with make profile-save first")
    profiles.private(registry)
    data = profiles.read(registry)
    env = profile["environment"]
    enrolled = data["profiles"].get(env)
    check(enrolled, "no Phase 1 enrollment for " + env)
    profiles.validate_shared(data["shared"])
    profiles.validate(env, enrolled)
    target = enrolled["target"]
    check((target["context"], target["kube_system_uid"], target["kubeconfig"]) ==
          (profile["context"], profile["uid"], str(Path.home()/".kube/config")),
          "Phase 1 target differs from local profile")
    refs = {key: Path(enrolled["secret_files"][key])
            for key in ("external_dns_tsig", "cert_manager_tsig", "ldap_bind")}
    reserved = {registry, root/".lock"}
    for name, entry in data["profiles"].items():
        reserved.add(Path(entry["target"]["kubeconfig"]).resolve())
        for field, path in entry["secret_files"].items():
            if path and (name != env or field not in refs):
                reserved.add(Path(path).resolve())
    check(len(set(refs.values())) == len(refs) and reserved.isdisjoint(refs.values()),
          "use separate credential paths for each role and environment")
    for folder in {root, *(p.parent for p in refs.values())}:
        check(folder.resolve() == folder and folder.is_dir() and folder.stat().st_uid == os.getuid()
              and not folder.stat().st_mode & 0o077, "require owner-only directory " + str(folder))
    for path in refs.values():
        check(not path.is_symlink(), "refusing credential symlink")
        if path.exists():
            profiles.private(path)
    return refs, data["shared"]["ldap_uri"]


def save_missing(path, value):
    # Publish only a complete 0600 file. A concurrent creator wins without replacement.
    with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
        tmp.write(value.encode("utf-8"))
        tmp.flush()
        os.fsync(tmp.fileno())
        os.link(tmp.name, path)


def collect_credentials(profile):
    check(sys.stdin.isatty() and sys.stderr.isatty(), "use an interactive terminal for credentials")
    refs, ldap = destinations(profile)
    print("Local credentials for", profile["environment"], profile["context"], ldap)
    print("Hidden input. Blank skips a missing credential. Existing files are preserved.")
    pending = {}
    for field, key in (("external_dns_tsig", "key"), ("cert_manager_tsig", "challenge_key")):
        path = refs[field]
        if path.exists():
            print("Keeping", field)
            continue
        value = hidden("Base64 TSIG secret for " + profile[key])
        if value:
            try:
                raw = base64.b64decode(value, validate=True)
            except (ValueError, binascii.Error):
                raise ValueError("invalid base64 TSIG secret for " + field) from None
            check(raw and base64.b64encode(raw).decode() == value, "expected canonical base64 TSIG secret")
            pending[field] = value
    if pending:
        keys = [pending[k].encode() if k in pending else refs[k].read_bytes().strip()
                for k in ("external_dns_tsig","cert_manager_tsig") if k in pending or refs[k].exists()]
        check(len(set(keys)) == len(keys), "use distinct TSIG secrets")
    if refs["ldap_bind"].exists():
        print("Keeping ldap_bind")
    else:
        dn = hidden("LDAP bind DN")
        if dn:
            check("=" in dn and not any(c in dn for c in "\r\n\0"), "invalid LDAP bind DN")
            password = hidden("LDAP bind password")
            check(password and password == hidden("Confirm LDAP bind password"), "empty or mismatched LDAP password")
            pending["ldap_bind"] = json.dumps({"dn": dn, "password": password})
    for field, value in pending.items():
        save_missing(refs[field], value)
        print("Saved", field)
    print("Local files only. Run make profile-check to verify the enrolled paths.")
