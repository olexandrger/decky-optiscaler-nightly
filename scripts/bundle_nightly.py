#!/usr/bin/env python3
"""Bundle an OptiScaler nightly build in place of the pinned release.

    python3 scripts/bundle_nightly.py path/to/OptiScaler_v10.0.0-pre1_20261030.7z
    python3 scripts/bundle_nightly.py --latest      # newest optiscaler/OptiScaler-nightly

What it does, in order:

1. Unpacks the nightly into a scratch folder.
2. Keeps OptiScaler 10's own layout: OptiScaler.dll and OptiScaler.ini at the
   top, every DLL in the ``OptiScaler/`` folder next to them (dllmain.cpp,
   MainDllPath), so an install leaves a game's own DLLs of the same names alone.
   The licences move into ``OptiScaler/Licenses``; the setup scripts, the
   Streamline fetcher, the "extract here" marker, the empty ``plugins/``
   folder and ``custom/`` with its README are left out (an install creates
   ``OptiScaler/plugins`` itself).
3. Repacks it as ``bin/OptiScaler-<version>.7z`` (plain LZMA2, which every
   archiver the plugin looks for can read) and removes the previous archive.
   The archive is never committed (bin/.gitignore): CI bundles the newest
   nightly before testing and packaging, and so does a local checkout before
   running the tests.
4. Rewrites the pinned values in ``py_modules/optiscaler/constants.py``:
   version, archive name, SHA-256, the payload file/dir lists (retiring
   anything a previous bundle shipped that this one does not), and the hash
   and size of the bundled FidelityFX upscaler DLL that FSR 4 restore uses.
5. Copies the nightly's OptiScaler.ini to ``defaults/OptiScaler.reference.ini``.
6. Syncs asi/optiscaler_ref/Config.{h,cpp} to the commit the dll was built from
   and regenerates the ASI's Config layout (scripts/sync_optiscaler_headers.py).
   Run ``scripts/generate_schema.py`` afterwards to refresh Advanced settings.
"""

import argparse
import ast
import hashlib
import http.client
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"
CONSTANTS = ROOT / "py_modules" / "optiscaler" / "constants.py"
FSR4BUILD = ROOT / "py_modules" / "optiscaler" / "fsr4build.py"
REFERENCE_INI = ROOT / "defaults" / "OptiScaler.reference.ini"
PACKAGE_JSON = ROOT / "package.json"

NIGHTLY_REPO = "optiscaler/OptiScaler-nightly"
FFX_UPSCALER_DLL = "amd_fidelityfx_upscaler_dx12.dll"

OPTI_SUBDIR = "OptiScaler"
LICENSES = "Licenses"

# The two files the installer places itself, at the top of the game folder.
TOP_LEVEL = {"OptiScaler.dll", "OptiScaler.ini"}
# The nightlies' "!! EXTRACT ALL FILES TO GAME FOLDER !!": an empty file whose
# name is the instruction.
MARKER_RE = re.compile(r"^!!.*!!$")
# What arrange met that it neither installs nor knows to leave out: a nightly
# shipping something new. The release run's OptiScaler review lists it
# (scripts/optiscaler_review.py, AGENTS.md "Following OptiScaler").
# In tmp/ (git-ignored, not packaged: bin/ holds only the archive and the ASIs).
ARCHIVE_REPORT = ROOT / "tmp" / "archive-report.json"
# Files that never go in a game folder, wherever the archive has them.
NOT_PAYLOAD = {
    "setup_linux.sh",
    "setup_windows.bat",
    # Windows-only helper that downloads Streamline DLLs; nothing to run on a Deck.
    "Streamlined_fetcher_windows.bat",
    # OptiScaler/custom/ (since 20261221) holds only this guide to where players
    # put custom upscaler/FG/RR DLLs; OptiScaler needs neither it nor the folder.
    "Custom Plugins README.txt",
}


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def pe_file_version(path):
    """(major, minor, hotfix, build) from a PE's VS_FIXEDFILEINFO, or None."""
    data = Path(path).read_bytes()
    marker = data.find(b"\xbd\x04\xef\xfe")
    if marker < 0:
        return None
    ms, ls = struct.unpack("<II", data[marker + 8: marker + 16])
    return (ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF)


def run(argv):
    result = subprocess.run(argv, capture_output=True, text=True)
    if result.returncode != 0:
        sys.exit(f"{' '.join(argv[:2])} failed:\n{result.stderr or result.stdout}")


def archiver():
    for name in ("7z", "7zz", "7za"):
        if shutil.which(name):
            return name
    sys.exit("need 7z, 7zz or 7za on PATH (p7zip / 7-Zip)")


#: Waits between attempts. GitHub's release downloads sometimes answer 5xx
#: (a 504 after two minutes failed a scheduled run); a retry usually works.
RETRY_DELAYS = (15, 60, 180)


def _transient(error):
    """True for failures worth another attempt: 5xx, 429, timeouts, cut transfers."""
    if isinstance(error, urllib.error.HTTPError):
        return error.code >= 500 or error.code == 429
    return isinstance(error, (urllib.error.URLError, TimeoutError, ConnectionError,
                              http.client.IncompleteRead, http.client.RemoteDisconnected))


def with_retries(action, what, delays=RETRY_DELAYS, sleep=time.sleep):
    """Run action(); retry transient network failures after each delay in turn."""
    for attempt, delay in enumerate((*delays, None), start=1):
        try:
            return action()
        except Exception as error:  # noqa: BLE001 -- filtered by _transient
            if delay is None or not _transient(error):
                raise
            print(f"{what}: attempt {attempt} failed ({error}); retrying in {delay}s", flush=True)
            sleep(delay)


def download_latest(dest_dir, opener=urllib.request.urlopen, sleep=time.sleep, tag=None):
    """Download the newest nightly, or the one tagged ``tag`` (nightly-YYYYMMDD)."""
    api = (f"https://api.github.com/repos/{NIGHTLY_REPO}/releases/tags/{tag}" if tag
           else f"https://api.github.com/repos/{NIGHTLY_REPO}/releases?per_page=1")
    request = urllib.request.Request(api, headers={"Accept": "application/vnd.github+json"})
    # CI downloads on every push; anonymous API calls share a 60/hour limit per runner IP.
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        request.add_header("Authorization", f"Bearer {token}")

    def read_release():
        with opener(request, timeout=60) as response:
            body = json.load(response)
            return body if tag else body[0]

    release = with_retries(read_release, "reading the newest nightly", sleep=sleep)
    asset = next((a for a in release["assets"] if a["name"].endswith(".7z")), None)
    if not asset:
        sys.exit(f"{release['tag_name']} has no .7z asset")
    target = Path(dest_dir) / asset["name"]
    print(f"downloading {release['tag_name']}: {asset['name']}", flush=True)

    def fetch():
        # Each attempt starts the file over; a short body counts as a cut transfer.
        with opener(asset["browser_download_url"], timeout=600) as response, \
                open(target, "wb") as handle:
            shutil.copyfileobj(response, handle)
        size = target.stat().st_size
        if asset.get("size") and size != asset["size"]:
            raise http.client.IncompleteRead(b"", asset["size"] - size)

    with_retries(fetch, f"downloading {asset['name']}", sleep=sleep)
    return target


def arrange(extracted, unclassified=None):
    """The bundle root, laid out as OptiScaler 10 ships it, minus what never goes in a game.

    OptiScaler.dll and OptiScaler.ini at the top, the rest in OptiScaler/. The
    licences move in there too, so the game folder gets nothing of OptiScaler's
    but its dll and ini. The setup scripts, the empty "!! EXTRACT ALL FILES TO
    GAME FOLDER !!" marker and empty folders (OptiScaler/plugins) are dropped.
    Anything else is new to this script: it goes in `unclassified` (archive
    paths) and is not installed (other files at the top are dropped, folders
    and non-DLL files in OptiScaler/ stay in the repack).
    """
    unclassified = [] if unclassified is None else unclassified
    root = next((p.parent for p in extracted.rglob("OptiScaler.dll")), None)
    if root is None:
        sys.exit("no OptiScaler.dll in the archive")
    deps = root / OPTI_SUBDIR
    if not deps.is_dir():
        sys.exit(f"no {OPTI_SUBDIR}/ folder next to OptiScaler.dll: not an OptiScaler 10 archive")
    licenses = root / LICENSES
    if licenses.is_dir():
        if (deps / LICENSES).exists():
            sys.exit(f"{LICENSES}/ exists both at the top level and in {OPTI_SUBDIR}/")
        shutil.move(str(licenses), str(deps / LICENSES))
    for item in sorted(root.iterdir()):
        if item.is_file() and item.name not in TOP_LEVEL:
            if item.name not in NOT_PAYLOAD and not MARKER_RE.match(item.name):
                unclassified.append(item.name)
            item.unlink()
        elif item.is_dir() and item != deps:
            unclassified.append(item.name + "/")
    for path in sorted(deps.rglob("*")):
        if path.is_file() and path.name in NOT_PAYLOAD:
            path.unlink()
        elif path.is_file() and path.suffix.lower() != ".dll" and LICENSES not in path.relative_to(deps).parts[:1]:
            unclassified.append(path.relative_to(root).as_posix())
    for path in sorted(deps.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if path.is_dir() and not any(path.iterdir()):
            path.rmdir()
    return root


def payload_lists(root):
    """(files, dirs) an install puts in a game folder, as paths in it, from the bundle root.

    An allowlist: every DLL under OptiScaler/ and the licences, never anything
    else the archive might carry. Nightlies also ship an empty "!! EXTRACT ALL
    FILES TO GAME FOLDER !!" marker and an empty plugins/ folder; a bundle that
    listed everything installed the marker into every game and treated the
    game's plugins/ as an install folder of its own. `dirs` are the folders
    the files go in, parents first (an install creates them and an uninstall
    removes them once empty: the player's own ASIs live in OptiScaler/plugins).
    """
    deps = root / OPTI_SUBDIR
    files = sorted(path.relative_to(root).as_posix() for path in deps.rglob("*")
                   if path.is_file() and (path.suffix.lower() == ".dll"
                                          or LICENSES in path.relative_to(deps).parts[:1]))
    dirs = set()
    for name in files:
        parent = Path(name).parent
        while parent != Path("."):
            dirs.add(parent.as_posix())
            parent = parent.parent
    return files, sorted(dirs, key=lambda d: (d.count("/"), d))


def nightly_date(archive_name, tag=None, built=None):
    """The nightly's date (YYYYMMDD), from the best evidence available.

    The release tag says it outright (nightly-20261117). Archive names have
    changed shape: OptiScaler_v10.0.0-pre1_20261030.7z until 16 Nov, then
    OptiScaler_v10.0.0-pre1_20261117_03b37db7.7z (commit appended); this repo
    stores OptiScaler-10.0.0-pre1-20261030.7z. Last, the dll's build stamp.
    """
    for text in (tag or "", archive_name or ""):
        match = re.search(r"(?<!\d)(20\d{6})(?!\d)", text)
        if match:
            return match.group(1)
    if built and re.match(r"20\d{6}", built):
        return built[:8]
    return None


def plugin_version(optiscaler_version):
    """The plugin's own version: the date of the nightly it bundles, YYYY.M.D.

    Every release is that nightly plus this fork's code, so its date is the
    version; the release workflow appends its run number (2026.11.23-42), which
    makes a fork-only change on the same nightly a new version for the
    updater. Plain numbers, so it stays a valid semver (no leading zeros).
    """
    match = re.search(r"(20\d{2})(\d{2})(\d{2})$", optiscaler_version)
    if not match:
        sys.exit(f"no nightly date at the end of {optiscaler_version!r}: keep the archive's dated name")
    return ".".join(str(int(part)) for part in match.groups())


def version_label(dll, archive_name, tag=None):
    major, minor, hotfix, build = pe_file_version(dll) or (0, 0, 0, 0)
    label = f"{major}.{minor}.{hotfix}-pre{build}"
    built = None
    try:
        import sync_optiscaler_headers
        built = sync_optiscaler_headers.build_info(Path(dll).read_bytes())[2]
    except (ValueError, OSError):
        pass
    date = nightly_date(archive_name, tag, built)
    if not date:
        # The plugin version, the release tag and "already released?" all
        # hang off this date: no date is a failed bundle, not a dateless one.
        sys.exit(f"cannot tell which nightly {archive_name} is: no date in its name, tag or dll")
    return f"{label}-{date}"


def read_list(source, name):
    match = re.search(rf"^{name}\s*=\s*(\[.*?\])", source, re.S | re.M)
    return ast.literal_eval(match.group(1)) if match else []


def write_list(source, name, values, comment=None):
    body = "[\n" + "".join(f'    "{v}",\n' for v in values) + "]"
    pattern = re.compile(rf"^{name}\s*=\s*\[.*?\]", re.S | re.M)
    if pattern.search(source):
        return pattern.sub(lambda _: f"{name} = {body}", source, count=1)
    anchor = re.search(r"^PAYLOAD_DIRS\s*=\s*\[.*?\]", source, re.S | re.M)
    block = (f"\n\n# {comment}\n" if comment else "\n\n") + f"{name} = {body}"
    return source[: anchor.end()] + block + source[anchor.end():]


def set_value(source, name, literal):
    pattern = re.compile(rf"^{name}\s*=\s*(\([^)]*\)|[^\n]+)", re.S | re.M)
    if not pattern.search(source):
        sys.exit(f"{name} not found in constants.py")
    return pattern.sub(lambda _: f"{name} = {literal}", source, count=1)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("archive", nargs="?", help="nightly .7z to bundle")
    parser.add_argument("--latest", action="store_true", help=f"download the newest {NIGHTLY_REPO} build")
    parser.add_argument("--tag", help=f"download this {NIGHTLY_REPO} release (nightly-YYYYMMDD) instead")
    args = parser.parse_args()
    if args.tag:
        args.latest = True
    if bool(args.archive) == args.latest:
        parser.error("give an archive path or --latest, not both")

    seven = archiver()
    with tempfile.TemporaryDirectory() as scratch:
        scratch = Path(scratch)
        archive = download_latest(scratch, tag=args.tag) if args.latest else Path(args.archive).resolve()
        extracted = scratch / "x"
        run([seven, "x", "-y", f"-o{extracted}", str(archive)])
        unclassified = []
        root = arrange(extracted, unclassified)

        version = version_label(root / "OptiScaler.dll", archive.name, args.tag)
        # The live-control ASI's Config layout comes from the source this dll
        # was built from; fetch it now so the bundle and the ASI never disagree.
        import sync_optiscaler_headers
        sync_optiscaler_headers.sync((root / "OptiScaler.dll").read_bytes())
        files, dirs = payload_lists(root)
        ffx = root / OPTI_SUBDIR / FFX_UPSCALER_DLL
        if not ffx.is_file():
            sys.exit(f"{OPTI_SUBDIR}/{FFX_UPSCALER_DLL} missing -- FSR 4 restore needs it")
        ffx_version = ".".join(map(str, (pe_file_version(ffx) or (0, 0, 0))[:3]))

        out_name = f"OptiScaler-{version}.7z"
        out = BIN / out_name
        # Packed under a temporary name first: a failed repack must not leave
        # bin/ without an archive. -mf=off: no BCJ2/BCJ filters (plain LZMA2,
        # which bsdtar and every 7-Zip read). Members relative to root.
        packed = scratch / out_name
        subprocess.run([seven, "a", "-t7z", "-mx=7", "-mf=off", "-mmt=on", str(packed), "."],
                       cwd=root, check=True, capture_output=True)
        for old in BIN.glob("OptiScaler-*.7z"):
            old.unlink()
        shutil.move(str(packed), str(out))
        shutil.copy2(root / "OptiScaler.ini", REFERENCE_INI)

        source = CONSTANTS.read_text(encoding="utf-8")
        old_files = read_list(source, "PAYLOAD_FILES")
        old_dirs = read_list(source, "PAYLOAD_DIRS")
        retired_files = sorted((set(old_files) | set(read_list(source, "RETIRED_PAYLOAD_FILES"))) - set(files))
        retired_dirs = sorted((set(old_dirs) | set(read_list(source, "RETIRED_PAYLOAD_DIRS"))) - set(dirs),
                              key=lambda d: (d.count("/"), d))

        source = set_value(source, "OPTISCALER_VERSION", f'"{version}"')
        source = set_value(source, "PAYLOAD_ARCHIVE", f'"{out_name}"')
        source = set_value(source, "PAYLOAD_SHA256", f'"{sha256(out)}"')
        source = write_list(source, "PAYLOAD_FILES", files)
        source = write_list(source, "PAYLOAD_DIRS", dirs)
        source = write_list(source, "RETIRED_PAYLOAD_FILES", retired_files,
                            "Shipped by an earlier bundle, not by this one (or not there: before "
                            "OptiScaler/, in the game folder itself). An install that owns them "
                            "removes them on upgrade.")
        source = write_list(source, "RETIRED_PAYLOAD_DIRS", retired_dirs,
                            "Folders an earlier bundle shipped (0.9.x spelled D3D12_Optiscaler); "
                            "the copied ones an install owns go on upgrade, OptiScaler/ "
                            "folders only once empty.")
        source = set_value(source, "FSR4_BUNDLED_FILE_SHA256", f'(\n    "{sha256(ffx)}"\n)')
        source = set_value(source, "FSR4_BUNDLED_FILE_BYTES", str(ffx.stat().st_size))
        CONSTANTS.write_text(source, encoding="utf-8")

        package = PACKAGE_JSON.read_text(encoding="utf-8")
        package = re.sub(r'("version"\s*:\s*")[^"]+(")', rf"\g<1>{plugin_version(version)}\g<2>", package,
                         count=1)
        PACKAGE_JSON.write_text(package, encoding="utf-8")

        label = FSR4BUILD.read_text(encoding="utf-8")
        label = re.sub(r'"Bundled \(FidelityFX SDK [^)]*\)"', f'"Bundled (FidelityFX SDK {ffx_version})"', label)
        FSR4BUILD.write_text(label, encoding="utf-8")

    print(f"bundled OptiScaler {version} (plugin version {plugin_version})")
    print(f"  bin/{out_name}  ({out.stat().st_size / 1e6:.1f} MB)")
    print(f"  payload files: {', '.join(files)}")
    print(f"  payload dirs:  {', '.join(dirs)}")
    if retired_files or retired_dirs:
        print(f"  retired:       {', '.join(retired_files + [d + '/' for d in retired_dirs])}")
    print(f"  bundled FSR upscaler: {ffx_version}")
    if unclassified:
        print(f"  not installed, new to this script: {', '.join(unclassified)}")
    ARCHIVE_REPORT.parent.mkdir(exist_ok=True)
    ARCHIVE_REPORT.write_text(json.dumps({"archive": archive.name, "unclassified": unclassified}, indent=2),
                              encoding="utf-8")
    print("next: python3 scripts/generate_schema.py && pnpm build && python3 scripts/package.py")


if __name__ == "__main__":
    main()
