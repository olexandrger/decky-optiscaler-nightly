"""Facade tying the backend modules into the API the frontend calls."""

import re
import asyncio
import os
import time
from pathlib import Path

from . import autoplan, fsr4build, installer, live, monitor, reframework, running, steam
from .constants import (
    FSR4_DECK_MODELS,
    DEFAULT_PROXY,
    INI_NAME,
    OPTIPATCHER_NAME,
    OPTIPATCHER_VERSION,
    OPTISCALER_VERSION,
    LOG_NAME,
    PAYLOAD_ARCHIVE,
    PLUGIN_ID,
    PROXY_FILENAMES,
    REFRAMEWORK_DLL,
)
from .inifile import IniFile
from .payload import Payload
from . import keys, update
from .schema import SCHEMA, valid as _valid
from .settings import Settings
from .sysinfo import gpu_info
from .wiki import WikiClient


def _same_folder(a, b):
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return str(a) == str(b)


class OptiScalerService:
    def __init__(self, plugin_dir, settings_dir, runtime_dir, home, logger):
        self.plugin_dir = Path(plugin_dir)
        self.runtime_dir = Path(runtime_dir)
        self.home = Path(home)
        self.log = logger

        self.settings = Settings(Path(settings_dir) / "settings.json")
        self.payload = Payload(
            self.plugin_dir / "bin" / PAYLOAD_ARCHIVE, self.runtime_dir / "payload"
        )
        # The bundled copy is the floor: a Deck that has never reached the wiki
        # still gets a compatibility list rather than "no entry matched" for
        # every game it owns.
        self.wiki = WikiClient(
            self.runtime_dir / "wiki-cache",
            self.plugin_dir / "defaults" / "compat-list.json",
        )
        self._payload_lock = asyncio.Lock()
        self._mutation_lock = asyncio.Lock()
        # Background wiki refreshes in flight, by key. Answers come from cache
        # and the network never sits in front of one; this is what keeps the
        # cache current behind them, single-flight so a page opened three times
        # does not download three times.
        self._wiki_jobs = set()

    # -- helpers ---------------------------------------------------------
    @staticmethod
    def _foreign(target_dir):
        """An error result if this folder's OptiScaler is not this plugin's, else None.

        This plugin and upstream's Decky OptiScaler never share a game: what the
        other one (or another tool) installed is changed only by that tool.
        """
        info = installer.detect(target_dir)
        if info.get("foreign"):
            return {"ok": False, "foreign": True, "owner": info.get("owner"),
                    "error": installer.foreign_install_message(info)}
        return None

    @staticmethod
    async def _run(func, *args, **kwargs):
        return await asyncio.to_thread(func, *args, **kwargs)

    async def ensure_payload(self, force=False):
        async with self._payload_lock:
            if self.payload.ready and not force:
                return str(self.payload.root)
            root = await self._run(self.payload.ensure, force, self.log)
            return str(root)

    # -- keeping the wiki cache current ----------------------------------
    def _start_wiki_job(self, key, work):
        """Run one refresh behind whatever answer was just given.

        Failure is deliberately quiet here: the caller has already been served
        from cache, and a refresh that could not happen is reported by
        `wiki_status` rather than by interrupting something the user is doing.
        """
        if key in self._wiki_jobs:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._wiki_jobs.add(key)

        async def run():
            try:
                result = await self._run(work)
                if isinstance(result, dict) and result.get("changed"):
                    self.log.info("compatibility list updated: %s entries",
                                  result.get("count"))
            except Exception:
                self.log.exception("background wiki refresh failed (%s)", key)
            finally:
                self._wiki_jobs.discard(key)

        loop.create_task(run())

    def refresh_wiki_if_stale(self):
        """Start a list refresh when the cached one is old enough to matter."""
        if self.wiki.is_stale():
            self._start_wiki_job("list", self.wiki.revalidate)

    def refresh_page_if_stale(self, page):
        """Fetch one game's wiki page behind the answer, if it is worth trying.

        `page_needs_fetch` rather than `page_is_stale`: a page the wiki will not
        serve must not be re-attempted on every question, or a refresh is
        permanently in flight and the UI never stops waiting for one that is
        never going to arrive.
        """
        if self.wiki.page_needs_fetch(page):
            self._start_wiki_job(f"page:{page}", lambda: self.wiki.fetch_page(page))

    def prime_wiki(self):
        """Called at plugin start, so the list is current before it is asked for."""
        self.refresh_wiki_if_stale()

    # -- status ----------------------------------------------------------
    async def get_status(self):
        status = self.payload.status()
        status["optiscaler_version"] = OPTISCALER_VERSION
        status["proxy_filenames"] = PROXY_FILENAMES
        status["default_proxy"] = DEFAULT_PROXY
        return status

    # -- libraries -------------------------------------------------------
    def _libraries(self):
        """Steam library folders plus any the user added by hand."""
        libraries = []
        for path in steam.library_folders(self.home):
            libraries.append(
                {
                    "path": str(path),
                    "name": self._library_label(path),
                    "source": "steam",
                    "game_count": len(steam.steam_games(path)),
                    "available": True,
                }
            )
        for entry in self.settings.get("custom_libraries", []):
            path = Path(entry["path"])
            available = path.is_dir()
            libraries.append(
                {
                    "path": str(path),
                    "name": entry.get("name") or path.name,
                    "source": "custom",
                    "game_count": len(steam.folder_games(path)) if available else 0,
                    "available": available,
                }
            )
        return libraries

    async def list_libraries(self):
        return await self._run(self._libraries)

    def _library_label(self, path):
        path = Path(path)
        text = str(path)
        if str(self.home) in text:
            return "Internal Storage"
        if self._is_sd_card(path):
            return f"SD Card ({path.name})"
        # Anything else mounted under /run/media is removable, but it is a USB
        # stick or an external SSD - calling those an SD card was the bug this
        # replaced, and there is nothing here that can tell which kind it is.
        if text.startswith("/run/media"):
            return f"External Drive ({path.name})"
        return path.name or text

    @staticmethod
    def _mount_device(path):
        """The block device backing `path`, from /proc/mounts.

        The longest mount point that is a prefix of the path wins, which is what
        makes a library on a card mounted inside another filesystem resolve to
        the card rather than to whatever it sits in.
        """
        try:
            target = os.path.realpath(str(path))
            entries = Path("/proc/mounts").read_text(errors="replace").splitlines()
        except OSError:
            return None
        best = None
        best_len = -1
        for line in entries:
            fields = line.split()
            if len(fields) < 2:
                continue
            device = fields[0]
            # /proc/mounts escapes spaces and friends as octal.
            mount = (
                fields[1]
                .replace("\\040", " ")
                .replace("\\011", "\t")
                .replace("\\012", "\n")
                .replace("\\134", "\\")
            )
            if target == mount or target.startswith(mount.rstrip("/") + "/"):
                if len(mount) > best_len:
                    best, best_len = device, len(mount)
        return best

    @staticmethod
    def _disk_name(device):
        """`/dev/mmcblk0p1` -> `mmcblk0`: the drive, not the partition."""
        if not device or not device.startswith("/dev/"):
            return None
        name = os.path.basename(device)
        if name.startswith("mmcblk") or name.startswith("nvme"):
            # mmcblk0p1, nvme0n1p2 - the partition suffix is "p<n>".
            return name.rsplit("p", 1)[0] if "p" in name[6:] else name
        return name.rstrip("0123456789") or name

    def _is_sd_card(self, path):
        """Whether this really is the SD card, rather than any removable drive.

        The old test was the path — anything under /run/media, or with mmcblk
        anywhere in it — which labelled every USB stick and external SSD an SD
        card. The card is a property of the device, so the device is what is
        asked: an MMC drive that is not the one the system booted from. The
        exclusion matters on the 64 GB Deck, whose internal storage is eMMC and
        therefore an mmcblk device too.
        """
        device = self._mount_device(path)
        disk = self._disk_name(device)
        if not disk or not disk.startswith("mmcblk"):
            return False
        return disk != self._disk_name(self._mount_device("/"))

    async def add_custom_library(self, path, name=None):
        target = Path(path).expanduser()
        if not target.is_dir():
            return {"ok": False, "error": f"Not a directory: {target}"}
        added = await self._run(self.settings.add_library, str(target), name)
        if not added:
            return {"ok": False, "error": "That folder is already a library."}
        return {"ok": True, "path": str(target)}

    async def remove_custom_library(self, path):
        removed = await self._run(self.settings.remove_library, path)
        return {"ok": removed}

    async def browse(self, path=None):
        """Directory listing used by the custom-library folder picker."""
        def work():
            if not path:
                roots = [
                    {"path": str(self.home), "name": "Home"},
                    {"path": "/run/media", "name": "Removable media"},
                    {"path": "/", "name": "Filesystem root"},
                ]
                return {
                    "path": None,
                    "parent": None,
                    "entries": [r for r in roots if Path(r["path"]).is_dir()],
                }
            current = Path(path).expanduser()
            if not current.is_dir():
                return {"path": str(current), "parent": str(current.parent), "entries": []}
            entries = []
            try:
                for child in sorted(current.iterdir(), key=lambda p: p.name.lower()):
                    if child.is_dir() and not child.name.startswith("."):
                        entries.append({"path": str(child), "name": child.name})
            except PermissionError:
                pass
            return {
                "path": str(current),
                "parent": str(current.parent) if current.parent != current else None,
                "entries": entries,
            }

        return await self._run(work)

    # -- games -----------------------------------------------------------
    async def list_games(self, library_path, source="steam"):
        def work():
            games = (steam.steam_games(library_path) if source == "steam"
                     else steam.folder_games(library_path))
            for game in games:
                target = self.settings.get_target(game["path"])
                probe = target or game["path"]
                detection = installer.detect(probe)
                if not detection["installed"] and not target:
                    # Cheap top-level probe missed it; look one level deeper.
                    for candidate in steam.find_exe_dirs(game["path"])[:4]:
                        found = installer.detect(candidate["path"])
                        if found["installed"]:
                            detection = found
                            break
                game["installed"] = detection["installed"]
                game["filename"] = detection["filename"]
                game["install_path"] = detection["path"] if detection["installed"] else None
            return games

        return await self._run(work)

    async def list_all_games(self):
        """Every detected game across every library, as one flat list.

        The main page leads with games rather than libraries, because picking a
        game is what people came to do; libraries stay available for the cases
        where a folder has to be added by hand.
        """
        def work():
            seen = set()
            games = []
            for library in self._libraries():
                source = library["source"]
                found = (steam.steam_games(library["path"]) if source == "steam"
                         else steam.folder_games(library["path"]))
                for game in found:
                    if game["path"] in seen:
                        continue
                    seen.add(game["path"])
                    game["library"] = library["name"]
                    game["source"] = source
                    target = self.settings.get_target(game["path"])
                    probe = target or game["path"]
                    detection = installer.detect(probe)
                    if not detection["installed"] and not target:
                        for candidate in steam.find_exe_dirs(game["path"])[:4]:
                            deeper = installer.detect(candidate["path"])
                            if deeper["installed"]:
                                detection = deeper
                                break
                    game["installed"] = detection["installed"]
                    game["filename"] = detection["filename"]
                    game["install_path"] = detection["path"] if detection["installed"] else None
                    games.append(game)
            # Set-up games first, then alphabetical - the ones already managed
            # are the ones being come back to.
            games.sort(key=lambda g: (not g["installed"], g["name"].lower()))
            return games

        return await self._run(work)

    async def get_game(self, game_path, name=None):
        """Everything the game detail page needs."""
        def work():
            path = Path(game_path)
            candidates = steam.find_exe_dirs(path)
            saved_target = self.settings.get_target(str(path))
            # Where the game renders from while it runs beats the scored guess:
            # remembered, so the game page offers it once the game is closed.
            running_dir = steam.running_exe_dir(path)
            if running_dir:
                self.settings.set_seen_exe_dir(str(path), running_dir)
            seen_dir = self.settings.get_seen_exe_dir(str(path))
            if seen_dir and not Path(seen_dir).is_dir():
                seen_dir = None
            if seen_dir:
                same = next((c for c in candidates if _same_folder(c["path"], seen_dir)), None)
                if same:
                    seen_dir = same["path"]
                else:
                    # Deeper than the scan goes, or named like a folder it skips.
                    exes = sorted(e.name for e in Path(seen_dir).iterdir()
                                  if e.is_file() and e.name.lower().endswith(".exe"))[:12]
                    candidates.insert(0, {
                        "path": seen_dir, "score": 0.0, "executables": exes,
                        "relative": os.path.relpath(seen_dir, str(path)),
                    })

            detection = None
            for candidate in candidates:
                found = installer.detect(candidate["path"])
                if found["installed"]:
                    detection = found
                    break
            if detection is None:
                root = installer.detect(str(path))
                detection = root if root["installed"] else None

            if detection:
                target = detection["path"]
            elif seen_dir:
                target = seen_dir
            elif saved_target:
                target = saved_target
            elif candidates:
                target = candidates[0]["path"]
            else:
                target = str(path)

            info = installer.detect(target)
            ini_info = {"present": False, "legacy": False, "keys": 0}
            ini_path = Path(target) / INI_NAME
            if ini_path.is_file():
                values = IniFile(ini_path).to_dict()
                ini_info = {
                    "present": True,
                    # v0.9-final split FGType into FGInput/FGOutput; an ini that
                    # still has FGType was written by an older tool.
                    "legacy": any("FGType" in section for section in values.values()),
                    "keys": sum(len(v) for v in values.values()),
                }
            return {
                "ini_info": ini_info,
                "wiki_entry": self.settings.get_wiki_entry(str(path)),
                "fsr4_sources": installer.find_fsr4_sources(self.home),
                "gpu": gpu_info(),
                "path": str(path),
                "name": name or path.name,
                "target": target,
                "target_is_saved": bool(saved_target),
                # The folder the game was seen rendering from (None: not seen),
                # and whether that is now, so the page can say which.
                "seen_exe_dir": seen_dir,
                "seen_running": bool(running_dir),
                # Installed beside another executable than the one that renders:
                # OptiScaler loads from the renderer's folder, so likely not at all.
                "installed_elsewhere": bool(
                    detection and seen_dir and not _same_folder(detection["path"], seen_dir)
                    and not live.status(detection["path"]).get("attached")),
                "candidates": candidates,
                "install": info,
                "launch_option": installer.launch_option(info["filename"] or DEFAULT_PROXY),
                "reframework": reframework.status(target),
                "writable": os.access(target, os.W_OK) if Path(target).is_dir() else False,
                # From the last session's log, for a game that is not running.
                "xefg_max": running.xefg_max(target),
            }

        return await self._run(work)

    async def find_running_game(self, appid, shortcut=None):
        """Resolve an app id to its game folder and install state.

        ``shortcut`` is what the Steam client said about a non-Steam entry —
        its target, its start directory and its name — or None for a game
        Steam has a manifest for. A shortcut has no install directory anywhere
        in Steam's records, so without this a game added by hand answered "no
        install folder" and could not be opened at all: the Quick Access panel,
        Now Playing and the library context menu all come through here.
        """
        shortcut = shortcut or {}

        def work():
            game = steam.find_by_appid(self.home, appid, shortcut.get("exe"),
                                       shortcut.get("start_dir"), shortcut.get("name"))
            if not game:
                return {"found": False, "appid": str(appid)}
            return {"found": True, **game}

        game = await self._run(work)
        if not game.get("found"):
            return game
        detail = await self.get_game(game["path"], game["name"])
        return {**game, "detail": detail}

    async def verify_install(self, target_dir):
        """Confirm the bundled files really landed in the game folder."""
        try:
            payload_root = await self.ensure_payload()
            return {"ok": True, **await self._run(
                installer.verify_install, target_dir, payload_root
            )}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    # -- wiki search / manual selection ----------------------------------
    async def search_wiki(self, query, limit=30):
        self.refresh_wiki_if_stale()
        return await self._run(self.wiki.search, query, limit)

    async def set_wiki_entry(self, game_path, entry_name):
        """Pin a compatibility-list entry to a game, overriding name matching."""
        await self._run(self.settings.set_wiki_entry, game_path, entry_name)
        return {"ok": True}

    # -- FSR4 support files ----------------------------------------------
    def fsr4_build_cache(self):
        """Where downloaded FSR 4 builds live. Shared by every game, so a second
        game is a copy rather than a second download."""
        return self.runtime_dir / "fsr4-builds"

    async def get_fsr4_info(self, target_dir):
        """FSR4 readiness for one install, plus where the files could come from."""
        def work():
            status = installer.fsr4_status(target_dir)
            return {
                "status": status,
                "sources": installer.find_fsr4_sources(self.home),
                "gpu": gpu_info(),
            }

        return await self._run(work)

    async def set_fsr4_build(self, target_dir, build_id):
        """Enable a Steam Deck FSR 4 preset.

        ``build_id`` is a model of the bundled upscaler ("lite", "rdna2"), or a
        registered community build, which is downloaded, verified and installed
        with its INT8 settings.
        """
        if build_id in FSR4_DECK_MODELS and build_id != "int8":
            try:
                payload_root = await self.ensure_payload()
                async with self._mutation_lock:
                    result = await self._run(
                        installer.enable_fsr4_deck, target_dir, payload_root, build_id, self.log
                    )
                live_outcome = await self._run(
                    self._push_preset, target_dir, installer.deck_preset_changes(build_id))
                return {"ok": True, **result, "live": live_outcome}
            except Exception as exc:
                self.log.exception("FSR 4 setup failed for %s", target_dir)
                return {"ok": False, "error": str(exc)}
        try:
            build = fsr4build.find(build_id)
            if build is None:
                raise ValueError("Unsupported Steam Deck FSR 4 build")
            async with self._mutation_lock:
                await self._run(installer.require_stopped_install, target_dir)
                dll = await self._run(fsr4build.fetch, build, self.fsr4_build_cache(), self.log)
                # Installer checks again: the game may have started during download.
                result = await self._run(
                    installer.install_fsr4_build, target_dir, dll, build, self.log, True
                )
            return {"ok": True, **result}
        except Exception as exc:
            self.log.exception("FSR 4 setup failed for %s", target_dir)
            return {"ok": False, "error": str(exc)}

    # FSR4Model values (OptiTypes.h) and which of them FSR4Models::CanGpuRun
    # lets run whatever the GPU support: INT8 Lite always; INT8 and the RDNA2
    # INT8 model whenever the support is not None.
    _FSR4_MODEL_LITE = "3"
    _FSR4_SUPPORT_NONE = ("auto", "0", "", None)

    def _push_preset(self, target_dir, preset):
        """A Steam Deck FSR 4 preset into the running game, as OptiScaler's menu switches models.

        The menu's "FSR4 Model" combo writes Fsr4Model and rebuilds the upscaler
        on the same backend; OptiScaler's FSR 4 support check reads Fsr4Model at
        every rebuild (FSR4Models.cpp, hkIsSupported). So the model and the FSR
        version (live.py's LIVE_FIELDS) go in now, the way write_config pushes
        any live key, and whatever else differs from the running game waits for
        the next launch: a backend (a rebuild keeps the one running) or the GPU
        support (read once, when OptiScaler identifies the GPU).

        The GPU support of a Deck preset only waits when it would matter. With a
        model named, it decides nothing but whether that model may run
        (CanGpuRun): INT8 Lite always may, the RDNA2 model whenever the support
        is not None. Lite and RDNA2 set different supports (4 and 3), and
        demanding a restart for that blocked the switch between them, which
        OptiScaler's own menu does live.
        """
        state = live.status(target_dir)
        if not state.get("ready"):
            return {"ok": True, "sent": False, "reason": state.get("state"),
                    "attached": bool(state.get("attached"))}
        held = running.snapshot(target_dir).get("values", {})
        entries = [{"section": section, "key": key, "value": value}
                   for section, values in preset.items() for key, value in values.items()]

        def ini_key(entry):
            return f"{entry['section']}.{entry['key']}"

        model = str(preset.get("FSR", {}).get("Fsr4Model", "auto"))
        support = held.get("FSR.Fsr4GpuSupport")
        model_runs = model == self._FSR4_MODEL_LITE or (
            model not in self._FSR4_SUPPORT_NONE and str(support).lower() not in self._FSR4_SUPPORT_NONE)
        waits = sorted(
            ini_key(entry) for entry in entries
            if ini_key(entry) not in live.LIVE_FIELDS
            and not running.same(held.get(ini_key(entry)), entry["value"])
            and not (ini_key(entry) == "FSR.Fsr4GpuSupport" and model_runs))
        moved = [entry for entry in entries if ini_key(entry) in live.LIVE_FIELDS
                 and not running.same(held.get(ini_key(entry)), entry["value"])]
        if not moved:
            return ({"ok": True, "sent": False, "attached": True, "deferred": waits} if waits
                    else {"ok": True, "sent": False, "unchanged": True})
        outcome = live.apply_changes(target_dir, moved, can_reinit=state.get("can_reinit", False))
        outcome["attached"] = True
        outcome["deferred"] = sorted(set(outcome.get("deferred") or []) | set(waits))
        return outcome

    async def restore_fsr4_build(self, target_dir):
        try:
            payload_root = await self.ensure_payload()
            async with self._mutation_lock:
                result = await self._run(
                    installer.restore_fsr4_build, target_dir, payload_root, self.log
                )
            return {"ok": True, **result}
        except Exception as exc:
            self.log.exception("FSR 4 restore failed for %s", target_dir)
            return {"ok": False, "error": str(exc)}

    async def import_fsr4_files(self, target_dir, source_dir):
        try:
            async with self._mutation_lock:
                refused = self._foreign(target_dir)
                if refused:
                    return refused
                result = await self._run(
                    installer.import_fsr4_files, target_dir, source_dir, self.log
                )
            return {"ok": True, **result}
        except Exception as exc:
            self.log.exception("FSR4 import failed for %s", target_dir)
            return {"ok": False, "error": str(exc)}

    async def get_launch_options(self, appid):
        """What Steam passes a game, read out of its own config on disk.

        The frontend asks the client first, because that is live and this file
        is only flushed periodically. But `GetAppLaunchOptions` is missing from
        some client builds entirely, and on those the plugin could previously
        neither report the launch options nor undo them — so this is the answer
        of last resort rather than a nicety.
        """
        return await self._run(steam.launch_options, self.home, appid)

    async def record_launch_options(self, target_dir, options=None, appid=None):
        """Keep this game's launch options as they were before the install.

        ``options`` is what the frontend read from the Steam client, which is
        the freshest source; ``None`` means it could not read them, and Steam's
        own config file is then asked instead. Recording nothing is the last
        resort, because a missing record is what makes removing OptiScaler
        unable to put anything back.

        Written once, next to the install it belongs to, beside the manifest
        and the backup folder.
        """
        try:
            if options is None and appid is not None:
                found = await self._run(steam.launch_options, self.home, appid)
                if not found["found"]:
                    return {"ok": False, "error": "Steam would not report the launch options",
                            "recorded": False, "value": "", "written": False}
                options = found["value"]
            if options is None:
                return {"ok": False, "error": "no launch options to record",
                        "recorded": False, "value": "", "written": False}
            return {"ok": True, **await self._run(
                installer.record_launch_options, target_dir, options, self.log
            )}
        except Exception as exc:
            self.log.exception("could not record launch options for %s", target_dir)
            return {"ok": False, "error": str(exc)}

    async def get_pref(self, key, default=None):
        """One remembered UI choice, e.g. whether to set launch options."""
        return {"key": key, "value": self.settings.get_pref(key, default)}

    async def set_pref(self, key, value):
        await self._run(self.settings.set_pref, key, value)
        return {"ok": True, "key": key, "value": value}

    async def set_game_target(self, game_path, target_dir):
        await self._run(self.settings.set_target, game_path, target_dir)
        return {"ok": True}

    # -- wiki ------------------------------------------------------------
    async def get_recommendation(self, name, extra_names=None, force=False, game_path=None):
        """Wiki recommendation, honouring a manually pinned entry if there is one.

        Answered from the cache; anything out of date is refreshed behind the
        answer, both the list and this game's own detail page.
        """
        if not force:
            self.refresh_wiki_if_stale()
        pinned = self.settings.get_wiki_entry(game_path) if game_path else None
        if pinned:
            entry = await self._run(self.wiki.entry_by_name, pinned)
            if entry:
                result = await self._run(self.wiki.recommend_entry, entry, force)
                if not force:
                    self.refresh_page_if_stale(entry.get("page"))
                return result
        result = await self._run(self.wiki.recommend, name, extra_names, force)
        if not force:
            self.refresh_page_if_stale(result.get("page"))
        return result

    async def refresh_wiki(self):
        entries, meta = await self._run(self.wiki.load_entries, True)
        return {"count": len(entries), "meta": meta}

    async def wiki_status(self, force=False):
        """Is the compatibility list usable, how old is it, and what last failed?"""
        if not force:
            self.refresh_wiki_if_stale()
        status = await self._run(self.wiki.status, force)
        # What the UI watches to know a background refresh is worth waiting a
        # moment for: while this is true, the revision it holds may change.
        status["revalidating"] = bool(self._wiki_jobs)
        return status

    # -- automatic set-up ------------------------------------------------
    async def get_auto_plan(self, name, extra_names=None, force=False, game_path=None):
        """The wiki recommendation plus the plan built from it.

        Both together, because the plan is only meaningful next to the entry it
        was read out of: the UI shows what will be changed and cites the wiki
        row or field each item came from, so "automatic" is never a black box.
        """
        recommendation = await self.get_recommendation(name, extra_names, force, game_path)
        plan = await self._run(autoplan.build, recommendation)
        if game_path:
            plan["enabled"] = bool(self.settings.get_pref(_auto_key(game_path), False))
        return {"recommendation": recommendation, "plan": plan}

    async def set_auto_mode(self, game_path, enabled):
        """Remember whether one game's settings are driven by the wiki."""
        await self._run(self.settings.set_pref, _auto_key(game_path), bool(enabled) or None)
        return {"ok": True, "enabled": bool(enabled)}

    async def auto_install(self, target_dir, game_path=None, name=None, extra_names=None):
        """Install and configure a game the way its wiki entry describes.

        One call rather than a filename, an OptiPatcher toggle and a run of
        config writes done separately, because the ini has to exist before the
        wiki's settings can go into it, and a half-applied plan is worse than
        none. The Steam launch options are returned rather than set: only the
        frontend can talk to Steam.
        """
        planned = await self.get_auto_plan(name or Path(target_dir).name, extra_names,
                                           False, game_path)
        plan = planned["plan"]
        if not plan["available"]:
            return {"ok": False, "error": "no compatibility entry matched this game",
                    **planned}

        result = await self.install(target_dir, plan["filename"], False, plan["optipatcher"],
                                    plan.get("reframework"))
        if not result.get("ok"):
            return {"ok": False, "error": result.get("error"), **planned}

        changes = autoplan.setting_changes(plan) + autoplan.framegen_changes(plan)
        written = await self._write_wiki_settings(target_dir, changes)
        if game_path:
            await self._run(self.settings.set_target, game_path, target_dir)
        failed = _not_fully_written(written)
        if failed:
            # The files are in place, so the target is recorded; the game is
            # not following the wiki until its settings are actually in the ini.
            if game_path:
                await self.set_auto_mode(game_path, False)
            return {"ok": False, "error": f"OptiScaler is installed, but {failed}",
                    "install": result, "applied": written.get("applied", []),
                    "rejected": written.get("rejected", []), **planned}
        if game_path:
            await self.set_auto_mode(game_path, True)
        return {
            "ok": True,
            "install": result,
            "applied": written.get("applied", []),
            "rejected": written.get("rejected", []),
            **planned,
        }

    async def apply_auto_settings(self, target_dir, game_path=None, name=None,
                                  extra_names=None):
        """Re-apply the wiki's settings to a game that is already installed.

        Used when automatic mode is switched on. A wiki refresh only rebuilds
        the plan: nothing calls this behind the user's back (PD-06).
        """
        refused = self._foreign(target_dir)
        if refused:
            return refused
        planned = await self.get_auto_plan(name or Path(target_dir).name, extra_names,
                                           False, game_path)
        plan = planned["plan"]
        if not plan["available"]:
            return {"ok": False, "error": "no compatibility entry matched this game",
                    **planned}
        changes = autoplan.setting_changes(plan) + autoplan.framegen_changes(plan)
        written = await self._write_wiki_settings(target_dir, changes)
        failed = _not_fully_written(written)
        if failed:
            # The switch recorded automatic mode before asking for this: the
            # game is not following the wiki while its settings are not written.
            if game_path:
                await self.set_auto_mode(game_path, False)
            return {"ok": False, "error": failed, "applied": written.get("applied", []),
                    "rejected": written.get("rejected", []), **planned}
        if game_path:
            await self.set_auto_mode(game_path, True)
        return {"ok": True, "applied": written.get("applied", []),
                "live": written.get("live"), **planned}

    async def _write_wiki_settings(self, target_dir, changes):
        """Write a wiki plan's settings; a failure is an answer, not an exception."""
        if not changes:
            return {"ok": True, "applied": [], "rejected": []}
        try:
            return await self.write_config(target_dir, changes)
        except Exception as exc:  # noqa: BLE001 - reported to the caller
            return {"ok": False, "error": str(exc) or type(exc).__name__}

    # -- install ---------------------------------------------------------
    async def install(self, target_dir, filename=DEFAULT_PROXY, preserve_ini=True,
                      optipatcher=False, reframework_plan=None):
        """Install OptiScaler, and REFramework first when the plan calls for it.

        A failed REFramework download does not fail the install. The two are
        separate mods and the OptiScaler half is still worth having on disk;
        what matters is that the failure is *reported*, because for these games
        an install without REF is one that will do nothing and say nothing.

        Which is also why the requirement is still carried through here with
        automatic installation switched off: the plan says the game needs REF,
        the checklist says where to get it, and only the download is gone.
        """
        ref_result = {"required": False, "installed": False, "error": None}
        ref_files = None
        ref_revision = None
        if reframework_plan and reframework_plan.get("required"):
            ref_result["required"] = True
        # `automatic` is the whole gate: a game with no known build has never
        # had one, and since 0.0.5.3-testing no game does, because downloading
        # a third-party engine hook into somebody's game folder is not a
        # promise this plugin makes any more. The requirement still travelled
        # here and is still reported — the checklist says what the game needs
        # and where to get it — so this is a step left to the user, not an
        # error to put in front of them.
        if reframework_plan and reframework_plan.get("automatic"):
            try:
                ref_files = await self._run(
                    reframework.fetch, reframework_plan, self.reframework_cache(), self.log
                )
                ref_revision = await self._run(reframework.revision_of, ref_files)
            except Exception as exc:
                self.log.warning("REFramework download failed for %s: %s", target_dir, exc)
                ref_result["error"] = str(exc)
        try:
            payload_root = await self.ensure_payload()
            async with self._mutation_lock:
                result = await self._run(
                    installer.install, target_dir, payload_root, filename, preserve_ini,
                    self.log, self.live_asi_path(),
                    self.optipatcher_path() if optipatcher else None,
                    ref_files, ref_revision,
                )
            if ref_result["required"]:
                installed = result.get("reframework", {})
                ref_result["installed"] = bool(installed.get("installed"))
                ref_result["error"] = ref_result["error"] or installed.get("error")
                result["reframework"] = {**installed, **ref_result}
            # OptiScaler will not look for .asi plugins unless it is told to,
            # and both our live-control module and OptiPatcher are .asi plugins.
            if result.get("live", {}).get("installed") or result.get("optipatcher", {}).get(
                "installed"
            ):
                written = await self.write_config(target_dir, live.ini_requirements())
                # Without this switch OptiScaler never even looks in the plugins
                # folder, so a failure here is the difference between working
                # live control and none - it must not pass unreported.
                result["asi_loading_enabled"] = bool(written.get("applied"))
                if not written.get("ok") or not written.get("applied"):
                    result["asi_loading_error"] = written.get(
                        "error", "LoadAsiPlugins could not be written to OptiScaler.ini")
            return {"ok": True, **result}
        except Exception as exc:  # surfaced verbatim in the UI
            self.log.exception("install failed for %s", target_dir)
            return {"ok": False, "error": str(exc)}

    async def update_install(self, target_dir):
        """Reapply the bundled OptiScaler to a game this plugin set up earlier.

        For a game installed by an earlier build of the plugin: same proxy
        filename, OptiScaler.ini kept, OptiPatcher kept if the game had it, and
        the live-control ASI replaced by the one built for this OptiScaler. A
        running game keeps what it loaded until it restarts.
        """
        refused = self._foreign(target_dir)
        if refused:
            return refused
        manifest = await self._run(installer.read_manifest, Path(target_dir))
        if not manifest or manifest.get("plugin") != PLUGIN_ID or not manifest.get("filename"):
            return {"ok": False, "error": "Install OptiScaler with this plugin first."}
        if manifest.get("reframework"):
            return {"ok": False, "error": "This game's REFramework is managed too: reinstall "
                                          "from the game's page in Libraries & all settings."}
        # OptiPatcher stays: added at install, or later from its toggle (not
        # recorded before that toggle recorded it), wherever OptiScaler loads it from now.
        patcher = await self._run(lambda: (live.plugin_dir(target_dir) / OPTIPATCHER_NAME).is_file())
        return await self.install(target_dir, manifest["filename"], preserve_ini=True,
                                  optipatcher=bool(manifest.get("optipatcher")) or patcher)

    async def restore_previous(self, target_dir):
        """Go back to the OptiScaler this game had before its last update (game closed)."""
        refused = self._foreign(target_dir)
        if refused:
            return refused
        try:
            async with self._mutation_lock:
                result = await self._run(installer.restore_previous, target_dir, self.log)
            return {"ok": True, **result}
        except Exception as exc:  # surfaced verbatim in the UI
            self.log.exception("going back failed for %s", target_dir)
            return {"ok": False, "error": str(exc)}

    async def uninstall(self, target_dir, remove_ini=True):
        try:
            async with self._mutation_lock:
                result = await self._run(installer.uninstall, target_dir, remove_ini, self.log)
            return {"ok": True, **result}
        except Exception as exc:
            self.log.exception("uninstall failed for %s", target_dir)
            return {"ok": False, "error": str(exc)}

    # -- configuration ---------------------------------------------------
    async def read_config(self, target_dir):
        def work():
            path = Path(target_dir) / INI_NAME
            if not path.is_file():
                return {"ok": False, "error": "OptiScaler.ini not found", "values": {}}
            return {
                "ok": True,
                "path": str(path),
                "values": IniFile(path).to_dict(),
                "modified": path.stat().st_mtime,
                "fsr4_build": (fsr4build.identify(installer.layout.ffx_upscaler(path.parent)) or {}).get("id"),
            }

        return await self._run(work)

    async def write_config(self, target_dir, changes, push_live=True):
        """changes: [{section, key, value}] — value None/'' means 'auto'.

        ``push_live`` is off for writes that only record what the running game
        has already been told directly; pushing them again would re-send the
        same change through a path that does not mean the same thing.
        """
        async with self._mutation_lock:
            refused = self._foreign(target_dir)
            if refused:
                return refused
            result = await self._run(self._write_ini, target_dir, changes)
        if push_live:
            await self._push_written(target_dir, result)
        return result

    @staticmethod
    def _write_ini(target_dir, changes):
        """Write ``changes`` into the game's OptiScaler.ini; the caller holds the lock."""
        path = Path(target_dir) / INI_NAME
        if not path.is_file():
            return {"ok": False, "error": "OptiScaler.ini not found"}
        ini = IniFile(path)
        current = ini.to_dict()
        applied = []
        changed = []
        rejected = []
        for change in changes or []:
            section = change.get("section")
            key = change.get("key")
            if not section or not key:
                continue
            value = change.get("value")
            value = "auto" if value in (None, "") else str(value)
            meta = SCHEMA.get((section, key))
            if meta and not _valid(meta, value):
                rejected.append({"section": section, "key": key, "value": value})
                continue
            ini.set(section, key, value)
            entry = {"section": section, "key": key, "value": value}
            applied.append(entry)
            before = current.get(section, {}).get(key)
            if str(before if before not in (None, "") else "auto").strip().lower() != value.strip().lower():
                changed.append(entry)
        if applied:
            ini.save()
        return {"ok": True, "applied": applied, "changed": changed, "rejected": rejected,
                "written_at": time.time()}

    async def _push_written(self, target_dir, result):
        """Push what ``_write_ini`` wrote into the running game, when it can take it."""
        # The INI is the record of intent, but OptiScaler only reads it at
        # startup. If the live-control plugin is attached, push the same change
        # into the running game so it takes effect now instead of next launch.
        if result.get("ok") and result.get("applied"):
            def push():
                # Only claim a live change when the in-game plugin is actually
                # answering; otherwise the command file would sit unread and the
                # user would be told the change took effect when it did not.
                # "ready" rather than merely "attached": until the ASI has found
                # OptiScaler's Config it cannot apply anything.
                # A preset rewrites keys it shares with the current one (the
                # backend, picking FSR 3.1 over FSR 4): only what moved counts,
                # or an unchanged restart-only key would ask for a restart.
                moved = list(result.get("changed", []))
                state = live.status(target_dir)
                if state.get("ready"):
                    # ...and a live key the ini already says, but the running
                    # game holds otherwise (OptiScaler's key or menu changed it):
                    # the control showed the game's value, the user picked the
                    # ini's, and only the game can still change.
                    held = running.snapshot(target_dir).get("values", {})
                    for entry in result["applied"]:
                        ini_key = f"{entry['section']}.{entry['key']}"
                        if (entry not in moved and ini_key in live.LIVE_FIELDS and ini_key in held
                                and not running.same(held[ini_key], entry["value"])):
                            moved.append(entry)
                if not moved:
                    return {"ok": True, "sent": False, "unchanged": True}
                if not state.get("ready"):
                    return {"ok": True, "sent": False, "reason": state.get("state"),
                            "attached": bool(state.get("attached"))}
                outcome = live.apply_changes(target_dir, moved,
                                             can_reinit=state.get("can_reinit", False))
                outcome["attached"] = True
                return outcome

            result["live"] = await self._run(push)

    async def toggle_menu(self, target_dir):
        """Open or close OptiScaler's own overlay in the running game.

        Presses the game's [Menu] ShortcutKey (Insert unless changed) on a
        virtual keyboard. The frontend closes the Quick Access menu first so
        the key reaches the game rather than Steam's overlay.
        """
        try:
            vk = await self._run(self._shortcut, target_dir, "ShortcutKey")
            result = await self._run(keys.press, vk)
            return {"ok": True, **result}
        except Exception as exc:
            self.log.warning("could not press the OptiScaler menu key: %s", exc)
            return {"ok": False, "error": str(exc)}

    def _shortcut(self, target_dir, name):
        """One of OptiScaler's [Menu] shortcuts, as the game holds it.

        The running game's value first: the key can be rebound in OptiScaler's
        menu without saving. Then the ini, then OptiScaler's default.
        """
        default = keys.DEFAULT_SHORTCUTS[name]
        held = running.effective_int(target_dir, f"Menu.{name}")
        if held is not None:
            return keys.parse_shortcut(str(held), default)
        ini_path = Path(target_dir) / INI_NAME
        value = IniFile(ini_path).get("Menu", name) if ini_path.is_file() else None
        return keys.parse_shortcut(value, default)

    async def press_live_keys(self, target_dir, actions):
        """Press OptiScaler's own shortcut for a setting the panel turned on.

        ``actions`` are apply_changes' ``keys``: frame generation on, which
        takes OptiScaler's FG key (see live.LIVE_FIELDS). The Quick Access menu
        has to be closed first so the key reaches the game. A key toggles, so
        it is pressed only when the running game has the setting off, and only
        with a frame generator configured; anything else waits for a restart.
        """
        def work():
            snap = running.snapshot(target_dir)
            if not snap.get("ready"):
                return {"ok": False, "error": "The game is not running with the in-game plugin",
                        "pressed": [], "deferred": [a["ini_key"] for a in actions]}
            values = snap["values"]
            pressed, deferred, already = [], [], []
            for action in actions or []:
                ini_key, shortcut = action.get("ini_key"), action.get("shortcut")
                if shortcut not in keys.DEFAULT_SHORTCUTS or ini_key not in live.LIVE_FIELDS:
                    deferred.append(ini_key)
                    continue
                if values.get(ini_key) == "true":
                    already.append(ini_key)
                    continue
                if "nofg" in (values.get("FrameGen.FGInput", "").lower(), values.get("FrameGen.FGOutput", "").lower()):
                    deferred.append(ini_key)  # no generator to switch on until a restart
                    continue
                keys.press(self._shortcut(target_dir, shortcut))
                pressed.append(ini_key)
            return {"ok": True, "pressed": pressed, "already": already, "deferred": deferred}

        try:
            return await self._run(work)
        except Exception as exc:
            self.log.warning("could not press OptiScaler's key: %s", exc)
            return {"ok": False, "error": str(exc), "pressed": [],
                    "deferred": [a.get("ini_key") for a in actions or []]}

    async def check_update(self, force=False):
        """Whether the fork has a newer release than this build."""
        if not hasattr(self, "_updates"):
            self._updates = update.UpdateChecker(self.plugin_dir)
        try:
            return {"ok": True, **await self._run(self._updates.check, force)}
        except Exception as exc:
            self.log.info("update check failed: %s", exc)
            return {"ok": False, "error": str(exc),
                    "current": update.installed_version(self.plugin_dir)}

    def close(self):
        """Release what the service holds open (the virtual keyboard)."""
        keys.close()

    async def reset_config(self, target_dir):
        """Restore the stock OptiScaler.ini shipped with the bundled release."""
        refused = self._foreign(target_dir)
        if refused:
            return refused
        try:
            payload_root = Path(await self.ensure_payload())

            def work():
                import shutil
                destination = Path(target_dir) / INI_NAME
                shutil.copy2(payload_root / INI_NAME, destination)
                return {"ok": True, "path": str(destination)}

            async with self._mutation_lock:
                return await self._run(work)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    # -- live control ----------------------------------------------------
    def live_asi_path(self):
        """The compiled live-control plugin shipped inside this plugin."""
        candidate = self.plugin_dir / "bin" / live.ASI_NAME
        return str(candidate) if candidate.is_file() else None

    def reframework_cache(self):
        """Where downloaded REFramework builds are kept between installs.

        Under the runtime directory, so setting up a second Resident Evil game
        is a copy rather than a second 13 MB download on a handheld connection —
        and so it goes when the plugin does.
        """
        return self.runtime_dir / "reframework"

    async def get_reframework_status(self, target_dir, game_path=None, name=None,
                                     extra_names=None):
        """Whether this game needs REFramework, and whether it has it.

        Both halves in one answer, because either alone is unreadable: "present"
        means nothing for a game that does not want it, and "required" means
        nothing without knowing whether it is already there.
        """
        wanted = None
        if name or game_path:
            planned = await self.get_auto_plan(name or Path(target_dir).name, extra_names,
                                               False, game_path)
            wanted = planned["plan"].get("reframework")
        manifest = await self._run(installer.read_manifest, target_dir) or {}
        return await self._run(reframework.status, target_dir, wanted or {},
                               manifest.get("reframework_revision"))

    async def install_reframework(self, target_dir, game_path=None, name=None,
                                  extra_names=None):
        """Add REFramework to a game that is already set up, or retry a failure.

        Separate from the install for the same reason OptiPatcher is: a download
        over a handheld's connection is the part that fails, and having to
        reinstall OptiScaler to retry it would be a poor answer to a flaky
        network.
        """
        refused = self._foreign(target_dir)
        if refused:
            return refused
        try:
            planned = await self.get_auto_plan(name or Path(target_dir).name, extra_names,
                                               False, game_path)
            wanted = planned["plan"].get("reframework")
            if not wanted or not wanted.get("required"):
                return {"ok": False, "error": "this game's wiki entry does not ask for "
                                              "REFramework"}
            if not wanted.get("automatic"):
                return {"ok": False, "error": wanted.get("reason") or
                        "REFramework cannot be downloaded for this game",
                        "page": wanted.get("page")}
            files = await self._run(reframework.fetch, wanted, self.reframework_cache(),
                                    self.log)
            revision = await self._run(reframework.revision_of, files)
            async with self._mutation_lock:
                # Checked again: the folder may have changed hands during the download.
                refused = self._foreign(target_dir)
                if refused:
                    return refused
                result = await self._run(installer.add_files, target_dir, files, self.log,
                                         revision)
            if not result.get("ok"):
                return {"ok": False, "error": result.get("error")}
            return {"ok": True, "installed": True, "files": result["files"],
                    "status": await self._run(reframework.status, target_dir, wanted,
                                              revision)}
        except Exception as exc:
            self.log.exception("REFramework install failed for %s", target_dir)
            return {"ok": False, "error": str(exc)}

    async def remove_reframework(self, target_dir):
        """Take REFramework back out without touching OptiScaler.

        The isolation test a game that will not boot needs. Two mods went into
        that folder and either could be the one at fault; being able to remove
        one of them is the difference between a bug report and an answer.
        """
        try:
            async with self._mutation_lock:
                refused = self._foreign(target_dir)
                if refused:
                    return refused
                result = await self._run(installer.remove_files, target_dir,
                                         [REFRAMEWORK_DLL], self.log)
            return {"ok": True, **result}
        except Exception as exc:
            self.log.exception("REFramework removal failed for %s", target_dir)
            return {"ok": False, "error": str(exc)}

    def optipatcher_path(self):
        """The bundled OptiPatcher build, if this package shipped with one."""
        candidate = self.plugin_dir / "bin" / OPTIPATCHER_NAME
        return str(candidate) if candidate.is_file() else None

    async def get_optipatcher_status(self, target_dir):
        """Whether OptiPatcher is available here and installed for this game."""
        installed_path = live.plugin_dir(target_dir) / OPTIPATCHER_NAME
        return {
            "available": self.optipatcher_path() is not None,
            "installed": installed_path.is_file(),
            "version": OPTIPATCHER_VERSION,
        }

    async def install_optipatcher(self, target_dir, enabled=True):
        """Add or remove OptiPatcher for one game without reinstalling."""
        try:
            path = live.plugin_dir(target_dir) / OPTIPATCHER_NAME
            source = self.optipatcher_path()
            if enabled and not source:
                return {"ok": False, "error": "this build does not bundle OptiPatcher"}
            async with self._mutation_lock:
                refused = self._foreign(target_dir)
                if refused:
                    return refused
                if not enabled:
                    if path.is_file():
                        await self._run(path.unlink)
                    await self._run(installer.record_optipatcher, target_dir, False)
                    return {"ok": True, "installed": False}
                result = await self._run(
                    live.install_plugin_asi, target_dir, source, OPTIPATCHER_NAME, self.log
                )
                if not result.get("ok"):
                    return {"ok": False, "error": result.get("error")}
                # Recorded as this plugin's, so uninstall takes it out again.
                await self._run(installer.record_optipatcher, target_dir, True)
                # It is loaded by the same switch our own plugin needs, written
                # under the same lock so an uninstall cannot come in between.
                written = await self._run(self._write_ini, target_dir, live.ini_requirements())
            await self._push_written(target_dir, written)
            return {"ok": True, "installed": True}
        except Exception as exc:
            self.log.exception("optipatcher change failed for %s", target_dir)
            return {"ok": False, "error": str(exc)}

    async def get_running_config(self, target_dir):
        """The running game's settings as ini values, and which were changed in-game."""
        return await self._run(running.snapshot, target_dir)

    async def keep_running_changes(self, target_dir, keys):
        """Write what was changed in OptiScaler's menu to the ini, as it is now.

        Already in effect in the game, so nothing is pushed back to it.
        """
        snap = await self._run(running.snapshot, target_dir)
        if not snap.get("ready"):
            return {"ok": False, "error": "The game is not running with the in-game plugin"}
        wanted = [key for key in (keys or snap["unsaved"]) if key in snap["values"]]
        changes = [{"section": key.split(".", 1)[0], "key": key.split(".", 1)[1],
                    "value": snap["values"][key]} for key in wanted]
        if not changes:
            return {"ok": True, "kept": []}
        result = await self.write_config(target_dir, changes, push_live=False)
        result["kept"] = [f"{c['section']}.{c['key']}" for c in result.get("applied", [])]
        return result

    async def get_live_status(self, target_dir):
        """Whether settings can currently be changed without a restart."""
        source = self.live_asi_path()
        report = await self._run(live.status, target_dir, source)
        report["asi_available"] = source is not None
        report["live_keys"] = sorted(live.LIVE_FIELDS)
        report["fps_overlay_types"] = live.FPS_OVERLAY_TYPES
        report["fps_overlay_default"] = live.FPS_OVERLAY_DEFAULT
        report["low_latency_outputs"] = live.LOW_LATENCY_OUTPUTS
        return report

    async def install_live(self, target_dir):
        """Add live control to a game OptiScaler is already installed in."""
        source = self.live_asi_path()
        if not source:
            return {"ok": False, "error": "this build ships no live-control plugin"}
        async with self._mutation_lock:
            refused = self._foreign(target_dir)
            if refused:
                return refused
            result = await self._run(live.install_asi, target_dir, source, self.log)
            written = None
            if result.get("ok"):
                written = await self._run(self._write_ini, target_dir, live.ini_requirements())
        if written is not None:
            await self._push_written(target_dir, written)
            result["load_enabled"] = await self._run(live.load_enabled, target_dir)
        return result

    async def live_diagnostics(self, target_dir):
        """What decides live editing in this game, for the panel's diagnostics."""
        install = await self._run(installer.detect, target_dir)
        result = await self._run(live.diagnostics, target_dir, self.live_asi_path(), install)
        rows = await self._run(running.differences, target_dir)
        table = "\n".join(f"{key}: ini {ini} | loaded {loaded} | now {now}{' (volatile)' if volatile else ''}"
                          for key, ini, loaded, now, volatile in rows)
        # Which build of this plugin wrote the report: a report from an older
        # one describes bugs already fixed.
        header, _, rest = result["report"].partition("\n")
        version = update.installed_version(self.plugin_dir) or "unknown"
        result["report"] = f"{header}\nPlugin: Decky OptiScaler Nightly {version}\n{rest}"
        result["report"] += ("\n===== Running settings that differ from the ini "
                             f"({len(rows)}) =====\n{table or '(none)'}\n")
        result["logging"] = (await self._run(live.running_build, target_dir)) is not None \
            or (Path(target_dir) / LOG_NAME).is_file()
        return {"ok": True, **result}

    async def save_debug_report(self, target_dir):
        """Write the diagnostics, with the raw files, to ~/Downloads."""
        try:
            result = await self.live_diagnostics(target_dir)
            folder = self.home / "Downloads"
            folder.mkdir(parents=True, exist_ok=True)
            name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(target_dir).name)[:60] or "game"
            path = folder / f"decky-optiscaler-nightly-debug-{name}-{time.strftime('%Y%m%d-%H%M%S')}.txt"
            await self._run(path.write_text, result["report"], "utf-8")
            return {"ok": True, "path": str(path)}
        except OSError as exc:
            return {"ok": False, "error": str(exc)}

    async def get_live_log(self, target_dir, lines=40):
        return {"lines": await self._run(live.log_tail, target_dir, lines)}

    # -- monitoring ------------------------------------------------------
    async def get_monitor(self, target_dir):
        return await self._run(monitor.status, target_dir)

    async def clear_log(self, target_dir):
        cleared = await self._run(monitor.clear_log, target_dir)
        return {"ok": cleared}

    async def set_logging(self, target_dir, enabled):
        """Toggle LogToFile, which monitoring depends on."""
        return await self.write_config(
            target_dir,
            [
                {"section": "Log", "key": "LogToFile", "value": "true" if enabled else "false"},
                {"section": "Log", "key": "LogLevel", "value": "2" if enabled else "auto"},
                {"section": "Log", "key": "SingleFile", "value": "true"},
            ],
        )


def _not_fully_written(written):
    """Why a wiki plan's settings did not all reach the ini, or None if they did."""
    if not written.get("ok"):
        return f"the wiki's settings were not written: {written.get('error') or 'unknown error'}"
    rejected = written.get("rejected") or []
    if rejected:
        keys = ", ".join(f"[{r.get('section')}] {r.get('key')}={r.get('value')}" for r in rejected)
        return f"the ini refused some of the wiki's settings: {keys}"
    return None


def _auto_key(game_path):
    """Preference key holding whether one game is in automatic mode."""
    return f"auto_mode:{game_path}"
