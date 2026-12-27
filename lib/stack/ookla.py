"""Install and verify Ookla's official Speedtest CLI, pinned to one release.

Only the official Ookla binary (`speedtest`) is supported. The unofficial
Python `speedtest-cli` (sivel) is not used: its share link is an image,
not an official Speedtest.net result page, and it is no longer installed.

Pinned release: Speedtest CLI 1.3.0 (build 1.3.0.102).

Distribution paths (both are official Ookla):
  * Ubuntu 22.04 (jammy), Debian 12 (bookworm), Debian 13 (trixie):
    Ookla's apt repository (packagecloud), exact package version
    1.3.0.102-1.bcc05cbb15, held by an apt pin. Ubuntu 24.04/26.04 have
    no package in that repository, so only the official archive is used
    there.
  * Other supported Ubuntu/Debian architectures: the pinned official
    archive from install.speedtest.net, checked against its SHA-256.

Ookla's EULA limits the free CLI to personal, non-commercial use on a
single personal computer, and forbids making it available on a network
to more than one device. A paid or multi-user service needs a separate
licence from Ookla. See https://www.speedtest.net/about/eula
"""
import hashlib
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path

OOKLA_VERSION = "1.3.0"
OOKLA_BUILD = "1.3.0.102"
OOKLA_DEB_VERSION = "1.3.0.102-1.bcc05cbb15"
OOKLA_REPO_URL = "https://packagecloud.io/ookla/speedtest-cli"
OOKLA_GPG_URL = "https://packagecloud.io/ookla/speedtest-cli/gpgkey"
OOKLA_ARCHIVE_BASE = "https://install.speedtest.net/app/cli"
EULA_URL = "https://www.speedtest.net/about/eula"

# architecture key -> (official archive suffix, pinned SHA-256 of that archive)
OOKLA_ARCHIVES = {
    "x86_64": ("x86_64", "e0ab79b62393c1d8950ac35cbf49385544b7bc515b6d2c354475dbccca055a7d"),
    "amd64": ("x86_64", "e0ab79b62393c1d8950ac35cbf49385544b7bc515b6d2c354475dbccca055a7d"),
    "aarch64": ("aarch64", "ef97c6f3c3717744e71ea986452599251c2f66105b84186fe7a364ebcb2279a6"),
    "arm64": ("aarch64", "ef97c6f3c3717744e71ea986452599251c2f66105b84186fe7a364ebcb2279a6"),
    "armv7l": ("armhf", "bc184230c0597b5c6c29c92d8087f517064697ee002d529143d6a65ed6fb373c"),
    "armv6l": ("armel", "674354a1a2dbb52a5d4d91391307ab03a4956ba1b7cb8bd822631ae228b8d364"),
    "i386": ("i386", "97356b34b36f81a0bb943c199c138dc58f7b030dc7c5d0251ef7ef44c1e4b1a7"),
    "i686": ("i386", "97356b34b36f81a0bb943c199c138dc58f7b030dc7c5d0251ef7ef44c1e4b1a7"),
}

# (os id, VERSION_CODENAME) -> (apt distro, apt codename, supported arches)
OOKLA_REPO_DISTROS = {
    ("ubuntu", "jammy"): ("ubuntu", "jammy", ("amd64", "arm64", "armhf", "armel", "i386")),
    ("debian", "bookworm"): ("debian", "bookworm", ("amd64", "arm64", "armhf", "armel", "i386")),
    ("debian", "trixie"): ("debian", "trixie", ("amd64", "arm64", "armhf", "armel", "i386")),
}

KEYRING = Path("/etc/apt/keyrings/ookla_speedtest-cli-archive-keyring.gpg")
APT_LIST = Path("/etc/apt/sources.list.d/ookla_speedtest-cli.list")
APT_PIN = Path("/etc/apt/preferences.d/ookla-speedtest-cli.pin")
BIN_TARGET = Path("/usr/local/bin/speedtest")
BIN_CANDIDATES = (
    "/usr/local/bin/speedtest",
    "/usr/bin/speedtest",
    "/bin/speedtest",
)


def archive_info(arch):
    """Return (url, sha256, archive_name) for an architecture, or None."""
    entry = OOKLA_ARCHIVES.get(str(arch or "").lower())
    if not entry:
        return None
    suffix, digest = entry
    name = f"ookla-speedtest-{OOKLA_VERSION}-linux-{suffix}.tgz"
    return f"{OOKLA_ARCHIVE_BASE}/{name}", digest, name


def detect_platform(os_release="/etc/os-release"):
    """Read OS id, version codename and machine arch without external tools."""
    data = {}
    path = Path(os_release)
    try:
        for line in path.read_text(errors="replace").splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                data[key.strip()] = value.strip().strip('"').strip("'")
    except OSError:
        pass
    return {
        "id": (data.get("ID") or "").strip().lower(),
        "version_id": (data.get("VERSION_ID") or "").strip(),
        "codename": (data.get("VERSION_CODENAME") or data.get("UBUNTU_CODENAME") or "").strip().lower(),
        "arch": (platform.machine() or "").strip().lower(),
    }


def _run(cmd, timeout=120):
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL)
        return done.returncode, (done.stdout or "").strip(), (done.stderr or "").strip()
    except FileNotFoundError:
        return 127, "", f"command not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout: {' '.join(cmd)}"
    except Exception as exc:
        return 1, "", str(exc)


def _say(_label):
    return lambda _message: None


def verify_binary(run, path, expected_version=OOKLA_VERSION):
    """True when `path --version` is the pinned official Ookla CLI."""
    if not path:
        return False
    rc, out, err = run([str(path), "--version"], timeout=15)
    text = f"{out}\n{err}"
    if rc != 0 or "ookla" not in text.lower():
        return False
    return f"Speedtest by Ookla {expected_version}" in text


def find_official(run=None):
    """Return (path, version_line) for an installed official binary, or (None, None)."""
    run = run or _run
    import os
    candidates = []
    override = os.environ.get("DEIZZEN_SPEEDTEST_BIN")
    if override:
        candidates.append(override)
    candidates.extend(BIN_CANDIDATES)
    which = shutil.which("speedtest")
    if which:
        candidates.append(which)
    seen = set()
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        if Path(candidate).name == "speedtest-cli":
            continue
        if not Path(candidate).is_file():
            continue
        rc, out, err = run([candidate, "--version"], timeout=15)
        text = (out or err or "").strip()
        if rc == 0 and "ookla" in text.lower():
            return candidate, text.splitlines()[0] if text else ""
    return None, None


def official_version(expected_version=OOKLA_VERSION):
    """Return the installed official version line, or None."""
    path, line = find_official()
    if path and f"Speedtest by Ookla {expected_version}" in (line or ""):
        return line
    return None


def _remove_unofficial(run, info, warn):
    """Remove the sivel Python package when present (it conflicts on PATH)."""
    rc, _out, _err = run(["dpkg", "-s", "speedtest-cli"], timeout=30)
    if rc == 0:
        info("removing unofficial speedtest-cli (sivel) before installing Ookla CLI")
        rc2, _out2, err2 = run(["apt-get", "remove", "-y", "speedtest-cli"], timeout=120)
        if rc2 != 0:
            warn(f"could not remove speedtest-cli: {(err2 or 'apt-get failed')[:200]}")


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 256), b""):
            digest.update(block)
    return digest.hexdigest()


def _install_from_repo(plat, run, info, warn):
    """Install the pinned deb from Ookla's apt repository. Returns dict or None."""
    repo = OOKLA_REPO_DISTROS.get((plat["id"], plat["codename"]))
    if not repo:
        return None
    distro, codename, arches = repo
    if plat["arch"] not in arches:
        return None
    info(f"installing pinned Ookla speedtest {OOKLA_DEB_VERSION} from Ookla's apt repository ({distro}/{codename})")
    try:
        KEYRING.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="ookla-key-") as tmp:
            raw_key = Path(tmp) / "key.asc"
            rc, _out, err = run(["curl", "-fsSL", "--retry", "3", "--connect-timeout", "20",
                                 "--max-time", "60", "-o", str(raw_key), OOKLA_GPG_URL], timeout=90)
            if rc != 0 or not raw_key.is_file():
                warn(f"Ookla repository key download failed: {(err or 'curl failed')[:200]}")
                return None
            rc, _out, err = run(["gpg", "--yes", "--dearmor", "-o", str(KEYRING), str(raw_key)], timeout=30)
            if rc != 0 or not KEYRING.is_file():
                warn(f"Ookla repository key import failed: {(err or 'gpg failed')[:200]}")
                return None
            KEYRING.chmod(0o644)
        APT_LIST.parent.mkdir(parents=True, exist_ok=True)
        APT_LIST.write_text(
            f"deb [signed-by={KEYRING}] {OOKLA_REPO_URL}/{distro}/ {codename} main\n",
            encoding="utf-8",
        )
        APT_LIST.chmod(0o644)
        APT_PIN.parent.mkdir(parents=True, exist_ok=True)
        APT_PIN.write_text(
            "Package: speedtest\n"
            f"Pin: version {OOKLA_DEB_VERSION}\n"
            "Pin-Priority: 1001\n",
            encoding="utf-8",
        )
        APT_PIN.chmod(0o644)
        rc, _out, err = run(["apt-get", "update"], timeout=300)
        if rc != 0:
            warn(f"apt-get update failed after adding Ookla repo: {(err or 'apt-get failed')[:200]}")
            return None
        rc, out, err = run(
            ["apt-get", "install", "-y", "--allow-downgrades", f"speedtest={OOKLA_DEB_VERSION}"],
            timeout=300,
        )
        if rc != 0:
            warn(f"pinned Ookla package install failed: {((err or out or 'apt-get failed')[:200])}")
            return None
    except OSError as exc:
        warn(f"Ookla apt repository setup failed: {exc}")
        return None
    for candidate in ("/usr/bin/speedtest", "/usr/local/bin/speedtest"):
        if verify_binary(run, candidate):
            return {"ok": True, "method": "apt-repo", "path": candidate,
                    "version": f"Speedtest by Ookla {OOKLA_BUILD}",
                    "detail": f"installed pinned Ookla speedtest={OOKLA_DEB_VERSION} from Ookla's apt repository"}
    warn("apt reported success but the pinned official Ookla speedtest was not found")
    return None


def _fetch_with_curl(url, dest, run):
    rc, _out, err = run(["curl", "-fsSL", "--retry", "3", "--connect-timeout", "20",
                         "--max-time", "180", "-o", str(dest), url], timeout=200)
    return rc == 0 and Path(dest).is_file(), err


def _install_from_archive(plat, run, info, warn, fetch=None):
    """Install the pinned official archive after SHA-256 verification."""
    info_data = archive_info(plat["arch"])
    if not info_data:
        return {"ok": False, "method": "archive", "path": None, "version": None,
                "detail": f"Unsupported architecture for official Ookla CLI: {plat['arch'] or 'unknown'}"}
    url, expected_sha, name = info_data
    fetch = fetch or (lambda u, d: _fetch_with_curl(u, d, run))
    info(f"installing pinned official Ookla CLI {OOKLA_VERSION} from {url}")
    with tempfile.TemporaryDirectory(prefix="ookla-install-") as tmp:
        tmpdir = Path(tmp)
        archive = tmpdir / name
        try:
            fetched, err = fetch(url, archive)
        except OSError as exc:
            fetched, err = False, str(exc)
        if not fetched:
            return {"ok": False, "method": "archive", "path": None, "version": None,
                    "detail": f"could not download official Ookla CLI: {(err or 'download failed')[:200]}"}
        actual = _sha256(archive)
        if actual != expected_sha:
            return {"ok": False, "method": "archive", "path": None, "version": None,
                    "detail": "SHA-256 mismatch for official Ookla CLI archive; nothing was installed"}
        work = tmpdir / "unpacked"
        work.mkdir()
        rc, out, err = run(["tar", "-xzf", str(archive), "-C", str(work), "speedtest"], timeout=60)
        binary = work / "speedtest"
        if rc != 0 or not binary.is_file():
            return {"ok": False, "method": "archive", "path": None, "version": None,
                    "detail": f"could not unpack official Ookla CLI: {(err or out or 'tar failed')[:200]}"}
        BIN_TARGET.parent.mkdir(parents=True, exist_ok=True)
        rc, out, err = run(["install", "-m", "0755", str(binary), str(BIN_TARGET)], timeout=30)
        if rc != 0 or not verify_binary(run, BIN_TARGET):
            return {"ok": False, "method": "archive", "path": None, "version": None,
                    "detail": f"official Ookla CLI install failed verification: {(err or out or 'install failed')[:200]}"}
        return {"ok": True, "method": "archive", "path": str(BIN_TARGET),
                "version": f"Speedtest by Ookla {OOKLA_BUILD}",
                "detail": f"installed pinned official Ookla CLI {OOKLA_VERSION} (SHA-256 verified)"}


def install_official(run=None, info=None, warn=None, os_release=None, arch=None, fetch=None):
    """Install the pinned official Ookla CLI on Ubuntu/Debian.

    Returns a dict with ok, method, path, version and detail. Never raises on
    a normal install failure, and never installs an unofficial CLI.
    """
    run = run or _run
    info = info or _say("info")
    warn = warn or _say("warn")
    plat = detect_platform(os_release or "/etc/os-release")
    if arch:
        plat["arch"] = str(arch).lower()
    if plat["id"] not in ("ubuntu", "debian"):
        return {"ok": False, "method": None, "path": None, "version": None,
                "detail": f"Unsupported OS for official Ookla CLI: {plat['id'] or 'unknown'} (need Ubuntu or Debian)"}
    if not archive_info(plat["arch"]):
        return {"ok": False, "method": None, "path": None, "version": None,
                "detail": f"Unsupported architecture for official Ookla CLI: {plat['arch'] or 'unknown'}"}
    _remove_unofficial(run, info, warn)
    repo_result = _install_from_repo(plat, run, info, warn)
    if repo_result:
        return repo_result
    result = _install_from_archive(plat, run, info, warn, fetch=fetch)
    if not result.get("ok"):
        warn(result.get("detail") or "official Ookla CLI install failed")
    return result


def status():
    """Diagnostic summary for menus/tests: pinned version and installed version."""
    path, line = find_official()
    installed = bool(line and f"Speedtest by Ookla {OOKLA_VERSION}" in line)
    return {"pinned": OOKLA_VERSION, "pinned_deb": OOKLA_DEB_VERSION,
            "path": path, "version": line, "installed": installed, "eula": EULA_URL}
