# =============================================================================
# Age of Mythology Retold — Archipelago client (CLI + Tk GUI)
# =============================================================================
#
# Spawned by the Archipelago Launcher when the user clicks "Age Of Mythology
# Retold Client".  Connects to the AP server, exchanges items/locations, and
# bridges those events into the running game by writing XS state files into
# the player's AoMR user folder.
#
# Responsibilities:
#   * Authenticate to the AP server and load slot_data.
#   * Install the bundled XS trigger files (archipelago.xs, ap_init.xs,
#     ap_ai_*.xs) into the AoMR user folder so the game has them available.
#   * Maintain `user.cfg` so AI echo / trigger echo are enabled (we read
#     the AoMR log file to detect in-game events).
#   * Watch the AoMR log file for `APLocationCheck` markers emitted by the
#     game's XS triggers and forward them as AP location events.
#   * Receive items from the AP server, hand them to GameClient.py which
#     writes the per-game `aom_state.xs` (state file consumed by archipelago.xs).
#   * Surface a Tk-based status window via ApGui.py.
#
# Critical files & paths:
#   * `<user_folder>/trigger/archipelago.xs` and `ap_init.xs` — included from
#     each scenario.
#   * `<user_folder>/Game/AI/ap_ai_*.xs` — AI script referenced by every map.
#   * `<user_folder>/config/user.cfg` — must contain `aiDebug` and
#     `enableTriggerEcho` for the AP↔game bridge to work.
#   * `<user_folder>/Logs/<latest>.txt` — AoMR's stdout-equivalent.  We tail
#     this to detect game events.
#
# Slot data flow:
#   server -> on_package -> _load_slot_data -> self.game_ctx.<field>
#   The fields are then read by GameClient.py when emitting aom_state.xs.
#
# Adding a new server-to-game datum:
#   1. Emit it from `aomWorld.fill_slot_data` in __init__.py.
#   2. Read it in `_load_slot_data` here and store on `self.game_ctx`.
#   3. Reference it in GameClient.py XS emission and consume it in
#      archipelago.xs at runtime.
#
# Adding a new game-to-server event:
#   1. Make archipelago.xs print a unique token via trChatSend / aiEcho.
#   2. Add a regex pattern + handler in the log-watcher (search for
#      'APLocationCheck' / 'APStatus' to find existing patterns).
#   3. Implement the AP-side handling (typically calling
#      `await self.send_msgs([...])` to forward the event).
# =============================================================================

import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from typing import Optional

import Utils
import tkinter
import tkinter.filedialog
import tkinter.messagebox
from CommonClient import ClientCommandProcessor, CommonContext, get_base_parser, server_loop
from NetUtils import ClientStatus, NetworkItem, SlotType

from ..items.Items import aomItemData
from .ApGui import AoMManager
from .GameClient import AOMR_EXE_NAME, AoMGameContext, aomr_running, game_loop, generate_ap_ai_xs, on_death_link_received, on_items_received, on_trap_link_received, resolve_ci

logger = logging.getLogger("Client")

import zipfile

# Path to the icon file, bundled alongside this module
_ICON_PATH = Path(__file__).parent.parent / "aom_icon.ico"

# Trigger files bundled inside the apworld at aom/triggers/
# Format: (source filename in apworld, destination subfolder relative to user_folder)
_TRIGGER_FILES = [
    ("ap_init.xs",        "trigger"),   # scenario trigger include
    ("archipelago.xs",    "trigger"),   # main AP logic
    ("ap_ai_init.xs",     "Game\\AI"),  # stable AI entry point used by scenarios
    ("ap_ai_runtime.xs",  "Game\\AI"),  # runtime AI template; regenerated on connect
]


def _find_apworld_path() -> Optional[Path]:
    """Locate the .apworld zip file by walking up from this module's path."""
    for parent in Path(__file__).parents:
        if parent.suffix == ".apworld":
            return parent
    return None


def _install_trigger_files(user_folder: str) -> None:
    """
    Copy XS trigger files from the apworld zip to the player's trigger folder.
    Runs on every connection so files stay in sync with apworld updates.
    Destination: <user_folder>\\trigger\\
    Source:       aom/triggers/ inside aom.apworld
    """
    if not user_folder:
        logger.warning("Trigger install skipped: user folder not set.")
        return

    apworld_path = _find_apworld_path()
    if apworld_path is None:
        logger.warning("Could not locate aom.apworld — trigger files not installed.")
        return

    installed = []
    failed   = []
    try:
        with zipfile.ZipFile(apworld_path) as zf:
            for filename, subfolder in _TRIGGER_FILES:
                dest_dir = resolve_ci(user_folder, subfolder)
                dest_dir.mkdir(parents=True, exist_ok=True)
                source = f"aom/triggers/{filename}"
                dest   = resolve_ci(dest_dir, filename)
                try:
                    dest.write_bytes(zf.read(source))
                    installed.append(filename)
                except KeyError:
                    failed.append(filename)
                    logger.warning(f"Trigger file missing from apworld: {source}")
    except Exception as e:
        logger.error(f"Failed to open apworld for trigger install: {e}")
        return

    if installed:
        logger.info(f"Trigger files installed to {user_folder}: {installed}")
    if failed:
        logger.warning(
            f"Some trigger files could not be installed: {failed}. "
            f"Copy them manually to their destinations in {user_folder}"
        )


# Lines required in user.cfg for the AI echo log to function.
# aiDebug       — enables the AI subsystem and writes aiEcho() output to the log file.
# enableTriggerEcho — routes trMessageSetText() calls through the AI echo log.
_REQUIRED_CFG_LINES = ["aiDebug", "enableTriggerEcho"]


def _ensure_user_cfg(user_folder: str) -> None:
    """
    Ensures user.cfg in the player's AoMR user folder contains the two lines
    required for the mod's AI echo system to function. Creates the file if it
    does not exist. Appends only the missing lines if it already exists, so
    any custom settings the player has are preserved.
    """
    if not user_folder:
        logger.warning("user.cfg check skipped: user folder not set.")
        return

    cfg_path = resolve_ci(user_folder, "config", "user.cfg")

    # Read existing content if the file exists
    existing_lines: set[str] = set()
    if cfg_path.exists():
        try:
            existing_lines = {line.strip() for line in cfg_path.read_text().splitlines()}
        except Exception as e:
            logger.warning(f"Could not read user.cfg: {e}")
            return

    missing = [line for line in _REQUIRED_CFG_LINES if line not in existing_lines]

    if not missing:
        return  # Nothing to do

    try:
        with cfg_path.open("a") as f:
            # Add a newline separator if the file exists and doesn't end with one
            if cfg_path.stat().st_size > 0:
                f.write("\n")
            f.write("\n".join(missing) + "\n")
        logger.info(f"user.cfg updated with required lines: {missing}")
    except Exception as e:
        logger.error(
            f"Could not update user.cfg: {e}. "
            f"This usually means the wrong AoMR folder was selected at first-time setup. "
            f"Run /fix_aom_folder to clear the saved path and pick the correct folder. "
            f"The folder we need is likely here: "
            f"{_aomr_example_path()} "
            f"(not the Steam install directory). "
            f"If the path above is correct, add these lines manually to {cfg_path}: {missing}"
        )


AOMR = "Age Of Mythology Retold"
AOMR_CONFIG_FILE = "aomr_client.json"


def _load_user_folder() -> str:
    """Load the saved AoMR user folder path from `aomr_client.json` in the AP
    user directory.  This is the same folder set in the launcher GUI; we
    persist it so the player only has to point at it once."""
    try:
        config_path = Utils.user_path(AOMR_CONFIG_FILE)
        if os.path.exists(config_path):
            with open(config_path) as f:
                return json.load(f).get("user_folder", "")
    except Exception:
        pass
    return ""


def _save_user_folder(folder: str) -> None:
    """Persist the AoMR user folder path so the next launch picks it up
    automatically.  Counterpart to `_load_user_folder`."""
    try:
        config_path = Utils.user_path(AOMR_CONFIG_FILE)
        with open(config_path, "w") as f:
            json.dump({"user_folder": folder}, f, indent=2)
    except Exception as e:
        print(f"Warning: could not save config: {e}")


# Kept apart from AOMR_CONFIG_FILE, which /fix_aom_folder deletes and
# _save_user_folder overwrites whole.
AOMR_PREFS_FILE = "aomr_client_prefs.json"


def _load_auto_launch() -> bool:
    try:
        path = Utils.user_path(AOMR_PREFS_FILE)
        if os.path.exists(path):
            with open(path) as f:
                return bool(json.load(f).get("auto_launch", True))
    except Exception:
        pass
    return True


def _save_auto_launch(enabled: bool) -> bool:
    try:
        path = Utils.user_path(AOMR_PREFS_FILE)
        prefs = {}
        if os.path.exists(path):
            with open(path) as f:
                prefs = json.load(f)
        prefs["auto_launch"] = enabled
        with open(path, "w") as f:
            json.dump(prefs, f, indent=2)
        return True
    except Exception as e:
        logger.warning(f"Could not save auto-launch setting: {e}")
        return False


# Subdirectories AoMR creates inside every per-user (Steam-ID) folder.
# Used to recognise a valid user folder and to reject common wrong picks
# (the parent folder, the game install directory, etc.).
_AOMR_MARKER_DIRS = ("config", "Data", "Game", "mods", "scenario")


def _looks_like_aomr_folder(folder: str) -> bool:
    """True if `folder` exists and looks like an AoMR per-user folder — i.e.
    it contains the subdirectories AoMR creates (config, Data, Game, ...).
    The "temp" folder AoMR keeps alongside the real per-user folders is
    excluded — it also has those subdirs but is never the right pick."""
    if not folder:
        return False
    p = Path(folder)
    if not p.is_dir():
        return False
    if p.name.lower() == "temp":
        return False
    if _is_aomr_install_dir(folder):
        return False
    return any((p / d).is_dir() for d in _AOMR_MARKER_DIRS)


# Age of Mythology: Retold Steam application id — used to locate the Proton
# compatibility prefix on Linux / Steam Deck.
_AOMR_STEAM_APPID = "1934680"

# Tail shared by every base path: <prefix>/Games/Age of Mythology Retold.
_AOMR_GAMES_SUBPATH = ("Games", "Age of Mythology Retold")

# Game executable name — used to detect a running instance before auto-launch.
_AOMR_EXE_NAME = AOMR_EXE_NAME


def _is_aomr_install_dir(folder: str) -> bool:
    """True if `folder` is the game's install directory or sits inside it.
    The install dir has its own `game\\config`, `game\\data` etc., so it passes
    the marker-dir test, but the game never reads triggers or user.cfg from
    there — files installed to it are silently ignored."""
    if not folder:
        return False
    p = Path(folder)
    return any((d / _AOMR_EXE_NAME).is_file() for d in (p, *p.parents))


def _is_windows() -> bool:
    return os.name == "nt" or sys.platform.startswith("win")


def _is_aomr_running() -> bool:
    """True if an AoMRT_s.exe process is already alive on this machine.

    Best-effort: any failure to query the process table returns False so the
    worst case is asking Steam to launch a game that is already running —
    Steam itself refuses to start a second copy."""
    return aomr_running() is True


def _launch_aomr_via_steam() -> bool:
    """Ask Steam to launch AoM: Retold via the steam://rungameid URI.

    Returns True if the launch request was handed off to the OS."""
    uri = f"steam://rungameid/{_AOMR_STEAM_APPID}"
    try:
        if _is_windows():
            os.startfile(uri)  # type: ignore[attr-defined]
        else:
            import subprocess
            subprocess.Popen(
                ["xdg-open", uri],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        return True
    except Exception as ex:
        logger.warning(f"Could not auto-launch AoM: Retold via Steam: {ex}")
        return False


def _aomr_example_path() -> str:
    """Human-readable example of where the AoMR user folder lives, tailored to
    the host OS so the on-screen guidance is actually findable by the player."""
    if _is_windows():
        return "C:\\Users\\[YourName]\\Games\\Age of Mythology Retold\\[SteamID]"
    # Linux / Steam Deck: the game runs under Proton, so its user data lives
    # inside the Steam compatibility prefix for the AoMR app id.
    return (
        f"~/.steam/steam/steamapps/compatdata/{_AOMR_STEAM_APPID}/pfx/drive_c/"
        "users/steamuser/Games/Age of Mythology Retold/[SteamID]"
    )


def _parse_steam_library_paths(steam_root: Path) -> list:
    """Extract every Steam library path from `<steam_root>/steamapps/libraryfolders.vdf`.

    Steam stores games across multiple libraries (internal drive, SD card,
    external disks); each library's `compatdata` holds the Proton prefix for
    games installed there. The VDF lists them as `"path"  "<dir>"` entries.
    We regex them out rather than depend on a VDF parser. Returns [] if the
    file is missing or unreadable."""
    vdf = steam_root / "steamapps" / "libraryfolders.vdf"
    paths: list = []
    try:
        text = vdf.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return paths
    import re
    for m in re.finditer(r'"path"\s*"([^"]+)"', text):
        raw = m.group(1).replace("\\\\", "/").replace("\\", "/")
        p = Path(raw)
        if p not in paths:
            paths.append(p)
    return paths


def _steam_roots() -> list:
    """Candidate Steam install roots for this OS (existing or not)."""
    if _is_windows():
        roots: list = []
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                roots.append(Path(winreg.QueryValueEx(key, "SteamPath")[0]))
        except OSError:
            pass
        roots.append(Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam")
        return roots
    home = Path(os.path.expanduser("~"))
    return [
        home / ".steam" / "steam",
        home / ".local" / "share" / "Steam",
        home / ".steam" / "root",
        home / ".var" / "app" / "com.valvesoftware.Steam" / ".steam" / "steam",
        home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
    ]


def _steam_library_roots() -> list:
    """Every Steam root plus every library listed in its libraryfolders.vdf."""
    libraries: list = []
    for root in _steam_roots():
        for lib in [root, *_parse_steam_library_paths(root)]:
            if lib not in libraries:
                libraries.append(lib)
    return libraries


def _aomr_install_dirs() -> list:
    """Every AoMR install directory found in the local Steam libraries."""
    found: list = []
    for lib in _steam_library_roots():
        d = lib / "steamapps" / "common" / "Age of Mythology Retold"
        if (d / _AOMR_EXE_NAME).is_file() and d not in found:
            found.append(d)
    return found


# AP AI scripts the client generates.  The scenario's Player 12 AI is loaded
# by filename, and the install dir's game/ai is the game's own AI folder.
_AP_AI_FILENAMES = ("ap_ai_init.xs", "ap_ai_runtime.xs")


def _stale_install_ai_files() -> list:
    """AP AI scripts sitting in the game install's game/ai folder.

    Clients from before `_is_aomr_install_dir` existed accepted the install
    dir as the user folder and wrote `Game/AI/ap_ai_*.xs` there, which is the
    game's own base AI folder.  A player whose saved folder was later fixed
    kept a copy there that the game loaded instead of the user folder's: the
    AI log reported the same old AP_XS_BUILD on every fresh launch.  The
    client never writes there now, and the game ships no file by these
    names, so any copy is stale."""
    return [
        path
        for install in _aomr_install_dirs()
        for path in (resolve_ci(install, "game", "ai", fn) for fn in _AP_AI_FILENAMES)
        if path.is_file()
    ]


def _remove_ap_ai_from_install_dirs() -> list:
    """Delete every `_stale_install_ai_files` path; returns those that could
    not be deleted.  Runs on every connect, before the game is launched."""
    left = []
    for path in _stale_install_ai_files():
        try:
            path.unlink()
            logger.info(f"Removed a stale {path.name} from the game's install folder: {path}")
        except OSError as e:
            logger.warning(f"Could not remove a stale {path.name} from the game's install folder ({e}): {path}")
            left.append(path)
    if left:
        logger.warning(
            "Old Archipelago AI scripts in the game's install folder are blocking "
            "this session's scripts. Run /fix_aom_folder to remove them "
            "(Windows may ask for permission), then restart Age of Mythology."
        )
    return left


def _delete_as_admin(paths: list) -> bool:
    """Windows: delete `paths` from an elevated cmd.exe, which shows the UAC
    prompt.  Returns True if the prompt was accepted and the command started;
    the delete itself finishes asynchronously."""
    import ctypes
    args = "/c del /f /q " + " ".join(f'"{p}"' for p in paths)
    return ctypes.windll.shell32.ShellExecuteW(None, "runas", "cmd.exe", args, None, 0) > 32


# Oldest AoM mod version this apworld works with.  The scenarios (and so every
# objective / relic trigger) come from the mod, not the apworld: an outdated
# mod still sends objective checks but silently lacks newer triggers (a 0.4.0
# copy had no relicsanity triggers at all).  Bump when the apworld starts
# relying on triggers added in a newer mod release.
MIN_MOD_VERSION = "1.3"
# Marker shipped inside the mod (relative to the mod folder) holding its version.
# It sits at the mod root: any file AoM does not recognise under game\ marks the
# whole mod a data mod (SafeForRanked 0), which blocks the Daily Celestial
# Challenge.  Mods published before the move keep it in game\.
MOD_VERSION_FILES = (("ap_mod_version.txt",), ("game", "ap_mod_version.txt"))


def _version_tuple(text: str) -> tuple:
    return tuple(int(part) for part in text.split("."))


def _find_ap_mods(user_folder: str) -> list:
    """Every mod in `myth-mod-status.json` that carries the AP scenarios, with
    its version and whether it is new enough.  Version comes from the mod's
    MOD_VERSION_FILES, else the "Current version: X" line of its mod.io
    description (copies published before the marker existed).  Each row:
    title, path, enabled, priority, version ("" if unknown), source, ok
    (True / False / None when the version is unknown)."""
    import re
    mods_dir = resolve_ci(user_folder, "mods")
    try:
        entries = json.loads(resolve_ci(mods_dir, "myth-mod-status.json")
                             .read_text(encoding="utf-8", errors="replace")).get("Mods", [])
    except (OSError, ValueError):
        return []
    found = []
    for mod in entries:
        folder = resolve_ci(mods_dir, *str(mod.get("Path", "")).replace("\\", "/").strip("/").split("/"))
        if not (resolve_ci(folder, "game", "campaign", "fott_ap").is_dir()
                or "archipelago" in str(mod.get("Title", "")).lower()):
            continue
        version, source = "", "unknown"
        for marker in MOD_VERSION_FILES:
            try:
                version = resolve_ci(folder, *marker).read_text(encoding="utf-8").strip()
                source = "marker file"
                break
            except OSError:
                pass
        else:
            m = re.search(r"Current version:\W*(\d+(?:\.\d+)+)", str(mod.get("Description", "")))
            if m:
                version, source = m.group(1), "mod description"
        try:
            ok = _version_tuple(version) >= _version_tuple(MIN_MOD_VERSION) if version else None
        except ValueError:
            ok = None
        found.append({
            "title": mod.get("Title"), "path": str(folder), "enabled": bool(mod.get("Enabled")),
            "priority": mod.get("Priority"), "version": version, "source": source, "ok": ok,
        })
    return found


MOD_MIRROR_DIR   = "Archipelago Randomizer (AP client copy)"
MOD_MIRROR_STAMP = "ap_client_copy.json"


def _is_mod_mirror(mod: dict) -> bool:
    return Path(mod["path"]).name.lower() == MOD_MIRROR_DIR.lower()


def _mod_tree_signature(folder: Path) -> str:
    import hashlib
    h = hashlib.sha1()
    for root, dirs, files in os.walk(folder):
        dirs.sort()
        for name in sorted(files):
            p = Path(root) / name
            st = p.stat()
            h.update(f"{p.relative_to(folder).as_posix()}|{st.st_size}|{st.st_mtime_ns}\n".encode("utf-8"))
    return h.hexdigest()


def _mod_copy_plan(user_folder: str) -> Optional[dict]:
    """What _sync_mod_mirror works from: myth-mod-status.json, the subscribed
    AP mod to copy (enabled first, then the highest ap_mod_version.txt, then
    the lowest Priority number) and the copy's folder and entry.  None when
    the mod list can't be read."""
    mods_dir = resolve_ci(user_folder, "mods")
    status_path = resolve_ci(mods_dir, "myth-mod-status.json")
    try:
        data = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    entries = data.get("Mods", [])
    by_path = {str(resolve_ci(mods_dir, *str(e.get("Path", "")).replace("\\", "/").strip("/").split("/"))): e
               for e in entries}
    subs = [m for m in _find_ap_mods(user_folder) if not _is_mod_mirror(m)
            and str(m["path"]) in by_path
            and str(by_path[str(m["path"])].get("Path", "")).lower().startswith("subscribed")]

    def version(m):
        try:
            return _version_tuple(m["version"]) if m["version"] else ()
        except ValueError:
            return ()
    subs.sort(key=lambda m: m["priority"] if isinstance(m["priority"], int) else 1 << 30)
    subs.sort(key=version, reverse=True)
    subs.sort(key=lambda m: not m["enabled"])
    mirror = resolve_ci(mods_dir, "local", MOD_MIRROR_DIR)
    source = subs[0] if subs else None
    return {"data": data, "entries": entries, "status_path": status_path,
            "source": source, "source_entry": by_path[str(source["path"])] if source else None,
            "enabled_subs": [m for m in subs if m["enabled"]],
            "mirror": mirror, "mirror_entry": by_path.get(str(mirror))}


def _mod_copy_stamp(mirror: Path) -> dict:
    try:
        return json.loads((mirror / MOD_MIRROR_STAMP).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _mod_copy_stale(user_folder: str) -> bool:
    """True when the client's registered copy no longer matches the subscribed
    mod it should mirror (updated, or another subscription now wins)."""
    plan = _mod_copy_plan(user_folder)
    if plan is None or plan["source"] is None or plan["mirror_entry"] is None:
        return False
    if not plan["source"]["enabled"]:
        return False
    stamp = _mod_copy_stamp(plan["mirror"])
    source = Path(plan["source"]["path"])
    return stamp.get("source") != str(source) or stamp.get("signature") != _mod_tree_signature(source)


def _mod_copy_source_signature(user_folder: str) -> Optional[str]:
    """Which subscribed AP mod the copy should mirror, and its files."""
    plan = _mod_copy_plan(user_folder)
    if plan is None or plan["source"] is None:
        return None
    return plan["source"]["path"] + "|" + _mod_tree_signature(Path(plan["source"]["path"]))


def _write_mod_status(plan: dict) -> bool:
    try:
        plan["status_path"].write_text(json.dumps(plan["data"], ensure_ascii=False, separators=(",", ":")),
                                       encoding="utf-8")
        return True
    except OSError as ex:
        logger.info(f"Could not update myth-mod-status.json: {ex}")
        return False


def _copy_mod_verified(user_folder: str, source: Path, mirror: Path, version: str) -> Optional[str]:
    """Copies `source` over `mirror` and returns None, or the reason it failed.
    The copy is built in the client cache, must hash the same as the source
    before and after copying, and replaces the old copy by two renames, so a
    locked file fails cleanly instead of leaving a half-deleted mod behind."""
    import shutil
    work = resolve_ci(user_folder, "ap_randomizer_cache") / "mod_copy_work"
    shutil.rmtree(work, ignore_errors=True)
    staging = work / "new"
    old = work / "old"
    try:
        work.mkdir(parents=True, exist_ok=True)
        before = _mod_tree_signature(source)
        shutil.copytree(source, staging)
        copied = _mod_tree_signature(staging)
        after = _mod_tree_signature(source)
        if not (before == copied == after):
            return "the copy did not match the subscribed mod"
        (staging / MOD_MIRROR_STAMP).write_text(
            json.dumps({"source": str(source), "signature": before, "version": version}), encoding="utf-8")
        mirror.parent.mkdir(parents=True, exist_ok=True)
        if mirror.exists():
            mirror.rename(old)
        try:
            staging.rename(mirror)
        except OSError:
            if old.exists() and not mirror.exists():
                old.rename(mirror)
            raise
        return None
    except OSError as ex:
        return str(ex)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _sync_mod_mirror(user_folder: str) -> str:
    """Players with only the mod.io subscription get a copy of it in
    mods\\local (MOD_MIRROR_DIR), registered in myth-mod-status.json ahead of
    every enabled AP subscription, so in-mission item notices and campaign-
    screen labels work for them too.  The copy follows its source: refreshed
    when the source's files change, enabled exactly when the source is.  A copy
    that could not be brought up to date is disabled, so the game loads the
    subscription instead of stale files.  Measured in-game: the game loads a
    local mod another program registers, a lower Priority number wins, and a
    local folder it finds unregistered is added LAST (behind the
    subscription).  Runs only while AoM is closed: the game reads the mod list
    and mod files at launch.  Returns "copied", "same", "failed" or "skipped"."""
    if any(d.name.lower() != MOD_MIRROR_DIR.lower() for d in _local_ap_mod_dirs(user_folder)):
        return "skipped"
    if aomr_running() is not False:
        return "skipped"
    plan = _mod_copy_plan(user_folder)
    if plan is None:
        return "skipped"
    mirror, mirror_entry = plan["mirror"], plan["mirror_entry"]
    if plan["source"] is None:
        if mirror_entry is not None and mirror_entry.get("Enabled"):
            mirror_entry["Enabled"] = False
            _write_mod_status(plan)
        return "skipped"
    source = Path(plan["source"]["path"])
    source_entry = plan["source_entry"]

    result = "same"
    stamp = _mod_copy_stamp(mirror)
    if stamp.get("source") != str(source) or stamp.get("signature") != _mod_tree_signature(source):
        problem = _copy_mod_verified(user_folder, source, mirror, plan["source"]["version"])
        if problem is not None:
            if mirror_entry is not None and mirror_entry.get("Enabled"):
                mirror_entry["Enabled"] = False
                _write_mod_status(plan)
            logger.info(f"Could not update the client's copy of the Archipelago mod ({problem}). AoM uses your "
                        f"subscribed copy until it works, and items that arrive during a mission take effect only "
                        f"after you restart that mission. The client tries again the next time AoM is closed.")
            return "failed"
        logger.info(f"Copied the Archipelago mod (version {plan['source']['version'] or 'unknown'}) "
                    f"from {source} to {mirror}.")
        result = "copied"

    changed = False
    if mirror_entry is None:
        mirror_entry = {k: source_entry[k] for k in ("Author", "Description") if k in source_entry}
        mirror_entry.update({"Title": f"{source_entry.get('Title', 'Archipelago Randomizer')} (AP client copy)",
                             "Path": f"local\\{MOD_MIRROR_DIR}\\", "WorkshopID": 0,
                             "LastUpdate": "0", "InstallTime": "0", "Priority": 1 << 30, "Enabled": True})
        plan["entries"].append(mirror_entry)
        changed = True
    if mirror_entry.get("Enabled") != bool(source_entry.get("Enabled")):
        mirror_entry["Enabled"] = bool(source_entry.get("Enabled"))
        changed = True
    pris = [m["priority"] for m in plan["enabled_subs"] if isinstance(m["priority"], int)]
    if not pris and isinstance(source_entry.get("Priority"), int):
        pris = [source_entry["Priority"]]
    if pris:
        top = min(pris)
        if not (isinstance(mirror_entry.get("Priority"), int) and mirror_entry["Priority"] < top):
            for e in plan["entries"]:
                if e is not mirror_entry and isinstance(e.get("Priority"), int) and e["Priority"] >= top:
                    e["Priority"] += 1
            mirror_entry["Priority"] = top
            changed = True
    if changed:
        _write_mod_status(plan)
    return result


def _local_ap_mod_dirs(user_folder: str) -> list:
    """Root folder of every enabled AP mod under mods\\local: the only copies
    the client writes into (item mailbox sounds, campaign progress names).
    Subscribed (mod.io) copies are skipped: the mod manager may restore or
    re-verify them; _sync_mod_mirror gives subscription-only players a local
    copy instead."""
    try:
        local_root = resolve_ci(user_folder, "mods", "local").resolve()
    except OSError:
        return []
    dirs = []
    for mod in _find_ap_mods(user_folder):
        if not mod["enabled"]:
            continue
        folder = Path(mod["path"])
        try:
            folder.resolve().relative_to(local_root)
        except (OSError, ValueError):
            continue
        dirs.append(folder)
    return dirs


def _mod_copy_pending(user_folder: str) -> bool:
    """True when items can't reach a running mission only because the client's
    mods\\local copy is missing: an enabled subscribed AP mod exists and no
    enabled local one.  _sync_mod_mirror builds the copy while AoM is closed."""
    if _local_ap_mod_dirs(user_folder):
        return False
    try:
        subscribed = resolve_ci(user_folder, "mods", "subscribed").resolve()
    except OSError:
        return False
    for mod in _find_ap_mods(user_folder):
        if not mod["enabled"] or _is_mod_mirror(mod):
            continue
        try:
            Path(mod["path"]).resolve().relative_to(subscribed)
            return True
        except (OSError, ValueError):
            continue
    return False


def _aomr_at_main_menu(user_folder: str) -> bool:
    """True when the map AoM loaded last is a main-menu background, i.e. the
    game is in its menus and not in a mission (MythLog.txt logs every load,
    and leaving a mission loads a background again)."""
    import re
    path = resolve_ci(Path(user_folder).parent, "temp", "Logs", "MythLog.txt")
    try:
        text = path.read_bytes().decode("utf-8", "replace")
    except OSError:
        return False
    loads = re.findall(r"Loading game file: (\S+)", text)
    return bool(loads) and loads[-1].lower().startswith("backgrounds")


def _close_aomr(force: bool = False) -> bool:
    """Ask AoM to quit (WM_CLOSE to its window); `force` ends the process.
    Windows only."""
    if not _is_windows():
        return False
    if force:
        import subprocess
        out = subprocess.run(["taskkill", "/F", "/IM", AOMR_EXE_NAME], capture_output=True,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return out.returncode == 0
    import ctypes
    hwnd = ctypes.windll.user32.FindWindowW("MythRetold", None)
    if not hwnd:
        return False
    return bool(ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0))


def _mod_version_problems(user_folder: str) -> list:
    """Player-facing warnings for the enabled AP mod(s) in `user_folder`;
    empty when exactly one up-to-date AP mod is enabled."""
    found = _find_ap_mods(user_folder)
    enabled = [m for m in found if m["enabled"] and not _is_mod_mirror(m)]
    fix = ("In Age of Mythology open Mods, uninstall the Archipelago Randomizer mod, "
           "install it again, then restart the game.")
    if not enabled:
        return ["No Archipelago Randomizer mod is enabled in Age of Mythology, so no "
                "scenario can send checks. Install and enable it from the in-game Mods menu."]
    problems = []
    copy = next((m for m in found if m["enabled"] and _is_mod_mirror(m)), None)
    if copy is not None and _mod_copy_stale(user_folder):
        problems.append(f"The client's copy of the Archipelago Randomizer mod (version {copy['version'] or 'unknown'}) "
                        f"is older than your subscribed mod, and AoM loads the copy. The client updates it the next "
                        f"time AoM is closed.")
    if len(enabled) > 1:
        problems.append("More than one Archipelago Randomizer mod is enabled: "
                        + ", ".join(f"{m['title']} ({m['version'] or 'unknown version'})" for m in enabled)
                        + ". Disable all but the newest in the in-game Mods menu.")
    for m in enabled:
        if m["ok"] is False:
            problems.append(f"Your Archipelago Randomizer mod is OUT OF DATE (version {m['version']}, "
                            f"this apworld needs {MIN_MOD_VERSION} or newer). Checks such as relics "
                            f"will not send. {fix}")
        elif m["ok"] is None:
            problems.append(f"Could not tell which version of the Archipelago Randomizer mod is "
                            f"installed ({m['title']}). If some checks never send, it is probably "
                            f"out of date. {fix}")
    return problems


def _aomr_base_dirs() -> list:
    """Candidate base directories AoMR creates per-Steam-ID user folders under.

    On Windows this is just %USERPROFILE%\\Games\\Age of Mythology Retold.
    On Linux / Steam Deck the game runs under Proton, so its user data lives
    inside the Steam compatibility prefix for the AoMR app id; several Steam
    layouts (native, legacy, Flatpak) are probed.  Returns existing dirs first,
    in priority order, but always includes the primary candidate so callers
    have a sensible default to open a picker at."""
    home = Path(os.path.expanduser("~"))
    if _is_windows():
        return [home.joinpath(*_AOMR_GAMES_SUBPATH)]

    prefixes: list = []
    # Honor an explicitly exported Proton prefix first.
    env_prefix = os.environ.get("STEAM_COMPAT_DATA_PATH")
    if env_prefix:
        prefixes.append(Path(env_prefix))
    # Steam Deck / multi-library installs: the game (and therefore its
    # compatdata prefix) may live in a library on the SD card or any extra
    # drive. Discover every library path from libraryfolders.vdf under the
    # known roots, plus common Deck SD-card mount points as a fallback.
    library_roots = _steam_library_roots()
    # /run/media/<user>/<label> (Deck) and /run/media/<label> (KDE) SD-card /
    # external-drive mounts that may not be listed in libraryfolders.vdf.
    media_bases = [Path("/run/media")]
    try:
        for u in Path("/run/media").iterdir():
            media_bases.append(u)
    except OSError:
        pass
    for mount_base in media_bases:
        try:
            for child in mount_base.iterdir():
                if (child / "steamapps").is_dir() and child not in library_roots:
                    library_roots.append(child)
        except OSError:
            pass
    for root in library_roots:
        prefixes.append(root / "steamapps" / "compatdata" / _AOMR_STEAM_APPID / "pfx")

    bases = [
        p / "drive_c" / "users" / "steamuser" / Path(*_AOMR_GAMES_SUBPATH)
        for p in prefixes
    ]
    # De-dupe while preserving order; existing dirs sorted to the front.
    seen: set = set()
    ordered: list = []
    for b in bases:
        s = str(b)
        if s not in seen:
            seen.add(s)
            ordered.append(b)
    ordered.sort(key=lambda b: (not b.is_dir(),))
    return ordered


def _aomr_base_dir() -> Path:
    """Primary base directory for opening the folder picker / showing guidance.
    Returns the first existing candidate, else the first candidate overall."""
    candidates = _aomr_base_dirs()
    for c in candidates:
        if c.is_dir():
            return c
    return candidates[0]


def _scan_aomr_user_folders(base: Path) -> list:
    """Return every immediate subfolder of `base` that looks like an AoMR
    per-user folder.  Used both for auto-detection and for guiding the user
    when they accidentally pick the parent folder.  Paths use native
    separators (str(Path)) so they stay valid on both Windows and Linux."""
    found: list = []
    try:
        if base.is_dir():
            for child in sorted(base.iterdir()):
                if child.is_dir() and _looks_like_aomr_folder(str(child)):
                    found.append(str(Path(child)))
    except Exception:
        pass
    return found


def _autodetect_user_folders() -> list:
    """Auto-detect AoMR user folders at the standard base path(s).  Normally
    returns exactly one (the player's Steam-ID folder); empty if AoMR user
    data is absent (game never run, or installed to a non-standard path)."""
    candidates: list = []
    for base in _aomr_base_dirs():
        candidates.extend(_scan_aomr_user_folders(base))
    # The real per-user folder is named with the numeric Steam ID.  When any
    # numeric-named folder exists, restrict to those so detection is not
    # derailed by other siblings the game may create next to it.
    numeric = [c for c in candidates if Path(c).name.isdigit()]
    if len(numeric) > 1:
        active = {os.path.normcase(f) for f in
                  (_aomr_active_user_folder(b) for b in {Path(c).parent for c in numeric}) if f}
        chosen = [c for c in numeric if os.path.normcase(c) in active]
        if len(chosen) == 1:
            return chosen
    if numeric:
        return numeric
    return candidates


def _mythlog_path(base: Path) -> Path:
    return resolve_ci(base, "temp", "Logs", "MythLog.txt")


def _aomr_active_user_folder(base: Path) -> str:
    """The per-user folder under `base` that AoM ran from on its latest launch,
    named by the `Mod Status File Path:` line of MythLog.txt (in the shared
    temp folder, so readable whichever account folder is saved).  Only the
    folder name is taken from the log: under Proton the logged path is a Wine
    path.  "" when the log or the line is missing."""
    import re
    try:
        text = _mythlog_path(base).read_bytes().decode("utf-8", "replace")
    except OSError:
        return ""
    m = re.search(r"Mod Status File Path:\s*(.+?)[\\/]+mods[\\/]+myth-mod-status\.json", text, re.IGNORECASE)
    if not m:
        return ""
    name = re.split(r"[\\/]", m.group(1).strip())[-1]
    folder = str(resolve_ci(base, name))
    return folder if name and _looks_like_aomr_folder(folder) else ""


def _copy_missing_tree(src: Path, dst: Path) -> None:
    """Copy every file of `src` that `dst` does not have yet."""
    import shutil
    for path in src.rglob("*"):
        if not path.is_file():
            continue
        target = dst / path.relative_to(src)
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)


def _heal_user_folder(folder: str) -> str:
    """When the saved user folder is not the account folder AoM last ran from
    (two Steam/Xbox account folders, and the other one got picked), switch to
    the one AoM uses: carry the client's cache over, save it, return it.
    Returns `folder` unchanged when it is right or AoM's choice is unknown."""
    if not folder:
        return folder
    active = _aomr_active_user_folder(Path(folder).parent)
    if not active or os.path.normcase(active) == os.path.normcase(folder):
        return folder
    from .GameClient import CACHE_DIR_NAME
    old_cache = resolve_ci(folder, CACHE_DIR_NAME)
    if old_cache.is_dir():
        try:
            _copy_missing_tree(old_cache, Path(active) / CACHE_DIR_NAME)
        except OSError as ex:
            logger.warning(f"Could not copy the client's cache from {old_cache} to {active}: {ex}")
    _save_user_folder(active)
    logger.info(f"Age of Mythology runs from the user folder {active}, not {folder}. "
                f"The client switched to it and installs its files there.")
    return active


def _confirm_detected_folder(folder: str) -> bool:
    """Ask the player to confirm an auto-detected user folder before using it."""
    root = tkinter.Tk()
    root.withdraw()
    root.wm_attributes("-topmost", True)
    try:
        root.iconbitmap(str(_ICON_PATH))
    except Exception:
        pass  # icon is optional
    try:
        return bool(tkinter.messagebox.askyesno(
            "AoMR user folder found",
            "Found your Age of Mythology: Retold user folder:\n\n"
            f"{folder}\n\nUse this folder?",
        ))
    finally:
        root.destroy()


def _resolve_mods_local_dir(user_folder: str) -> Path:
    """Build the path to the player's local mods directory under the AoMR user
    folder.  Used when verifying the AoMR Archipelago mod is installed."""
    return Path(user_folder) / "mods" / "local"


# -----------------------------------------------------------------------
# Scenario progress helpers
# -----------------------------------------------------------------------

def _count_beaten_scenarios(ctx: "AoMContext") -> int:
    """
    Counts how many non-final scenarios the player has beaten by checking
    which Victory location IDs are in sent_checks or server_known_checks
    (a Victory location emptied by another player's collect counts too).
    Completion locations have address=None (they are AP events, never sent
    as LocationChecks). Victory locations are real addressed locations that
    ARE sent when the player wins a scenario, so they appear in sent_checks.
    Scenarios that count: FotT 1-30 (global_number <= 30), all of New Atlantis
    (501-512), and all of The Golden Gift (601-604). FotT 31 (the goal) is
    excluded.
    """
    from ..locations.Locations import aomLocationData, aomLocationType
    checked = ctx.game_ctx.sent_checks | ctx.game_ctx.server_known_checks
    beaten = 0
    for loc in aomLocationData:
        if loc.type != aomLocationType.VICTORY:
            continue
        gn = loc.scenario.global_number
        counts = (gn <= 30) or (501 <= gn <= 512) or (601 <= gn <= 604)
        if counts and loc.id in checked:
            beaten += 1
    return beaten


def _get_atlantis_status(ctx: "AoMContext") -> tuple[str, bool]:
    """
    Returns (status_text, is_green) for the status strip's Atlantis readout.
    is_green=True  → bright green (unlocked / open)
    is_green=False → yellow (in progress or neutral)
    """
    from ..items.Items import aomItemData
    threshold  = getattr(ctx, "_x_scenarios_threshold", None)
    final_mode = getattr(ctx, "_final_mode_value", None)

    # Check whether Atlantis Key is in received items
    atlantis_key_id = aomItemData.ATLANTIS_KEY.id
    has_key = atlantis_key_id in ctx.game_ctx.received_items

    if has_key:
        return ("Atlantis open", True)

    if final_mode == 0 and threshold is not None:
        # beat_70_percent_of_missions mode — no key item; Final section opens on completion count
        beaten = _count_beaten_scenarios(ctx)
        if beaten >= threshold:
            return ("Atlantis open", True)
        return (f"Atlantis {beaten}/{threshold}", False)

    if final_mode == 2:
        # atlantis_key mode — key is somewhere in the multiworld
        return ("Atlantis: key in multiworld", False)

    if final_mode == 1:
        # always_open
        return ("Atlantis open", True)

    return ("", False)


def _ap_client_buy_shop_slot(ctx: "AoMContext", slot_id: str) -> None:
    """Process an AP-client gem-shop purchase (A-D).

    Replaces the in-game XS shop's AP_SHOP aiEcho path.  Routes through the
    same `_resolve_shop_signal` so dedup + persistence + hint broadcast all
    behave identically.  Loc-id checks are sent in a single batch.
    """
    from .GameClient import _resolve_shop_signal
    gc = ctx.game_ctx
    if not gc.gem_shop_enabled:
        return
    if slot_id in gc.purchased_slots:
        return
    loc_ids = _resolve_shop_signal(gc, slot_id)
    new_locs = [lid for lid in loc_ids
                if lid not in gc.sent_checks and lid not in gc.server_known_checks]
    for lid in new_locs:
        gc.sent_checks.add(lid)
    if new_locs:
        from .GameClient import save_sent_checks
        save_sent_checks(gc)
        asyncio.ensure_future(ctx.on_locations_received_batch(new_locs))


def _ap_client_buy_shop_e_card(ctx: "AoMContext", deck_idx: int,
                                loc_id: int, kind: str) -> None:
    """Process an AP-client Shop E card purchase.

    Bookkeeping mirrors `_resolve_shop_signal`:
      * append `E_<loc_id>` to purchased_slots for gem accounting
      * persist shop state + rewrite aom_state.xs
      * send the location check for the card
      * if kind == "hint", trigger a mission-hint broadcast for an unbeaten
        scenario (range covers all currently-active scenarios)

    No-op if E disabled or this card already bought.
    """
    from .GameClient import save_shop_state, save_sent_checks, write_aom_state
    gc = ctx.game_ctx
    if not gc.shop_e_enabled:
        return
    slot_id = f"E_{loc_id}"
    if slot_id in gc.purchased_slots:
        return
    gc.purchased_slots.add(slot_id)
    save_shop_state(gc)
    write_aom_state(gc)

    # Hint cards hold no reward — they never check their location, so no item
    # is sent.  Item/filler cards check the location as normal.
    if kind != "hint" and loc_id not in gc.sent_checks and loc_id not in gc.server_known_checks:
        gc.sent_checks.add(loc_id)
        save_sent_checks(gc)
        asyncio.ensure_future(ctx.on_locations_received_batch([loc_id]))

    if kind == "hint":
        # Reveal exactly one random unbeaten mission's checks.  send_mission_hints
        # draws from every campaign (all of aomScenarioData), so NA / GG / any
        # future campaign are all candidates automatically.
        try:
            ctx.send_mission_hints((1, 1))
        except Exception as ex:
            logger.warning(f"Shop E hint broadcast failed: {ex}")

    _update_atlantis_ui(ctx)


def _quality_of(flags: int = 0) -> str:
    return ("progression" if flags & 0b001 else "trap" if flags & 0b100
            else "useful" if flags & 0b010 else "filler")


def _own_location_hints(ctx: "AoMContext") -> dict:
    """Known items in this slot's locations: hints from the server's
    _read_hints_<team>_<slot> store (CommonClient subscribes to it on
    connect), plus the victory gems the YAML settings make deducible.
    loc_id -> (quality, is_gem, item text)."""
    from ..items.Items import ID_TO_ITEM, Gem, aomItemData, item_type_to_classification
    hints = ctx.stored_data.get(f"_read_hints_{ctx.team}_{ctx.slot}") or []
    out = {}
    for h in hints:
        get = h.get if isinstance(h, dict) else (lambda k, _h=h: getattr(_h, k, None))
        try:
            if int(get("finding_player")) != ctx.slot:
                continue
            loc_id, item_id = int(get("location")), int(get("item"))
            receiver, flags = int(get("receiving_player")), int(get("item_flags") or 0)
        except (TypeError, ValueError):
            continue
        quality = _quality_of(flags)
        own = receiver == ctx.slot
        it = ID_TO_ITEM.get(item_id) if own else None
        text = ctx.item_names.lookup_in_slot(item_id, receiver)
        if not own:
            text += f" ({ctx.player_names.get(receiver, receiver)})"
        out[loc_id] = (quality, it is not None and isinstance(it.type, Gem), text)
    gem = (_quality_of(int(item_type_to_classification[Gem])), True, aomItemData.GEM.item_name)
    for loc_id in ctx.game_ctx.known_gem_victories:
        out.setdefault(loc_id, gem)
    return out


_USEFUL_COPIES: dict = {}


def _useful_copies(item_id: int = 0):
    """How many copies of one of our items do anything in game (None = every
    copy adds more), read off how archipelago.xs applies each kind."""
    if not _USEFUL_COPIES:
        from ..items import Items as I
        once = (I.Victory, I.Campaign, I.FinalUnlock, I.ScenarioKey, I.KeyRing,
                I.TitanAgeUnlock, I.HeroSpecialEffect, I.HeroActionBoost,
                I.ArkantosHousing, I.ChironSwimmingLessons, I.StartingEconomyTech,
                I.StartingMilitaryTech, I.StartingDockTech, I.StartingBuildingsTech)
        flag_relic_effects = {"pop", "gold_cost", "wood_cost", "favor_cost",
                              "food_cost", "build_speed"}
        for it in I.aomItemData:
            t = it.type
            if isinstance(t, once) or "UnitUnlock" in type(t).__name__:
                cap = 1
            elif isinstance(t, I.RelicEffect) and t.effect_id in flag_relic_effects:
                cap = 1
            elif isinstance(t, I.AgeUnlock):
                cap = 4
            elif isinstance(t, I.ProgressiveWonder):
                cap = 6
            elif isinstance(t, I.ProgressiveShopInfo):
                cap = 4
            else:
                cap = None
            _USEFUL_COPIES[it.id] = cap
    return _USEFUL_COPIES.get(item_id)


def _spent_locations(ctx: "AoMContext") -> set:
    """Unchecked locations whose item no longer does anything: its owner has
    reached their goal, or it is one of our own items we already hold every
    useful copy of (e.g. one an admin /send gave us early)."""
    loc_items = getattr(ctx, "_loc_items", None) or {}
    if not loc_items:
        return set()
    stored = getattr(ctx, "stored_data", None) or {}
    goaled = {int(k.rsplit("_", 1)[1]) for k, v in stored.items()
              if k.startswith(f"_read_client_status_{ctx.team}_") and v == ClientStatus.CLIENT_GOAL}
    from collections import Counter
    have = Counter(ctx.game_ctx.received_items)
    spent = set()
    for lid, (iid, player) in loc_items.items():
        if player in goaled:
            spent.add(lid)
        elif player == ctx.slot:
            cap = _useful_copies(iid)
            if cap is not None and have[iid] >= cap:
                spent.add(lid)
    return spent


def _update_atlantis_ui(ctx: "AoMContext") -> None:
    """Push the current Atlantis and shop status to the UI labels if the UI is ready."""
    if not (hasattr(ctx, "ui") and ctx.ui and hasattr(ctx.ui, "update_atlantis_status")):
        return
    text, green = _get_atlantis_status(ctx)
    ctx.ui.update_atlantis_status(text, green)

    if hasattr(ctx.ui, "update_shop_status"):
        if not ctx.game_ctx.gem_shop_enabled:
            ctx.ui.update_shop_status(None)
        else:
            from .GameClient import GEM_ITEM_ID
            gems_earned = sum(1 for i in ctx.game_ctx.received_items if i == GEM_ITEM_ID)
            gems_spent  = len(ctx.game_ctx.purchased_slots)
            ctx.ui.update_shop_status(max(0, gems_earned - gems_spent))

    if hasattr(ctx.ui, "update_trap_status"):
        # Auto-derive trap_type -> display name from Items.py.  New traps
        # added there flow through automatically — no edit needed here.
        # Strips the "Trap: " prefix so the GUI shows just the GP name.
        from ..items.Items import Trap as _Trap
        _TRAP_NAMES = {
            it.type.trap_type: (it.item_name[6:] if it.item_name.startswith("Trap: ") else it.item_name)
            for it in aomItemData
            if it.type_data == _Trap
        }
        queue = ctx.game_ctx.trap_queue
        next_name = _TRAP_NAMES.get(queue[0], f"Trap {queue[0]}") if queue else ""
        ctx.ui.update_trap_status(len(queue), next_name)

    if hasattr(ctx.ui, "update_scenarios_view"):
        scenario_to_key_id        = getattr(ctx.game_ctx, "scenario_to_key_id", {}) or {}
        scenario_to_ring_item_id  = getattr(ctx.game_ctx, "scenario_to_ring_item_id", {}) or {}
        ring_display_names        = getattr(ctx.game_ctx, "ring_display_names", {}) or {}
        mk = int(getattr(ctx.game_ctx, "max_keys_on_keyrings", 0))
        # Per-scenario gate item id — Scenario Key when mk==1, Key Ring when mk>=2.
        if mk == 1:
            scenario_to_gate_id = scenario_to_key_id
            from ..items.Items import item_id_to_name as _iid2name
            gate_display_names  = {
                kid: _iid2name.get(kid, f"Scenario Key {kid}")
                for kid in scenario_to_key_id.values()
            }
        else:
            scenario_to_gate_id = scenario_to_ring_item_id
            gate_display_names  = ring_display_names
        received  = set(ctx.game_ctx.received_items)
        held_gates = {iid for iid in scenario_to_gate_id.values() if iid in received}
        from ..items.Items import aomItemData as _IData
        threshold_val = getattr(ctx, "_x_scenarios_threshold", None)
        beaten = _count_beaten_scenarios(ctx)
        has_atlantis_now = (_IData.ATLANTIS_KEY.id in received) or (
            threshold_val is not None and beaten >= threshold_val
        )
        campaign_unlocked_by_id = {
            1: _IData.GREEK_SCENARIOS.id    in received,
            2: _IData.EGYPTIAN_SCENARIOS.id in received,
            3: _IData.NORSE_SCENARIOS.id    in received,
            4: has_atlantis_now,
            5: _IData.UNLOCK_NEW_ATLANTIS.id in received,
            6: _IData.UNLOCK_GOLDEN_GIFT.id  in received,
        }
        disabled_ids = set(getattr(ctx, "_disabled_campaign_ids", set()))
        
        # Build scenario_to_god mapping
        scenario_to_god = {}
        god_names = {
            1: "Zeus",   2: "Poseidon", 3: "Hades",
            4: "Isis",   5: "Ra",       6: "Set",
            7: "Odin",   8: "Thor",     9: "Loki",
            10: "Kronos", 11: "Oranos", 12: "Gaia",
            13: "Demeter", 14: "Freyr",
            15: "Nuwa", 16: "Fuxi", 17: "Shennong",
            18: "Amaterasu", 19: "Tsukuyomi", 20: "Susanoo",
            21: "Huitzilopochtli", 22: "Tezcatlipoca", 23: "Quetzalcoatl",
        }
        god_assignments = getattr(ctx.game_ctx, "god_assignments", {}) or {}
        from ..rules.Rules import _VANILLA_GODS
        for scenario_id, god_id in {**_VANILLA_GODS, **god_assignments}.items():
            if god_id in god_names:
                scenario_to_god[scenario_id] = god_names[god_id]
        
        # Per-scenario check lists for the Scenarios tab.
        # _display_checks  = locally sent + server-confirmed (covers released/force-checked locs)
        # _pool_loc_ids     = every location ID the server actually placed in the pool for this
        #                     slot.  Using this as the "total" source means any location removed
        #                     at generation time (relicsanity off, excluded objectives, etc.) is
        #                     automatically excluded from the count without needing to mirror
        #                     every generation-side option in the client.
        _display_checks = ctx.game_ctx.sent_checks | ctx.game_ctx.server_known_checks
        _spent          = _spent_locations(ctx)
        _pool_loc_ids   = ctx.missing_locations | ctx.checked_locations
        from ..locations.Locations import SCENARIO_TO_LOCATIONS, VICTORY_BONUS_IDS, CHECK_BONUS_IDS, aomLocationType
        from ..locations.Scenarios import aomScenarioData
        # Only check-worthy location types; COMPLETION locations are never checks.
        _check_types = (aomLocationType.OBJECTIVE, aomLocationType.VICTORY, aomLocationType.RELIC, aomLocationType.OPTIONAL_OBJECTIVE)

        # Full gate 1-5 in-logic replica: reuse the generation-side rule math
        # against a name→count multiset of the player's received items so the
        # GUI can flag scenarios that are reachable right now.
        scenario_in_logic = {}
        location_in_logic = {}
        try:
            from ..items.Items import ID_TO_ITEM
            from ..rules.Rules import compute_scenarios_in_logic, compute_locations_in_logic
            from collections import Counter
            received_counts = Counter()
            for _iid in ctx.game_ctx.received_items:
                _it = ID_TO_ITEM.get(_iid)
                if _it is not None:
                    received_counts[_it.item_name] += 1
            entry_ok = {}
            scenario_in_logic = compute_scenarios_in_logic(
                received_counts,
                god_assignments,
                campaign_unlocked_by_id,
                scenario_to_gate_id,
                held_gates,
                mk,
                disabled_ids,
                minor_god_assignments=getattr(
                    ctx.game_ctx, "minor_god_assignments", {}
                ),
                trap_percentage=int(getattr(ctx.game_ctx, "trap_percentage", 0)),
                excluded_scenario_numbers=getattr(ctx.game_ctx, "excluded_scenarios", set()),
                multiworld_scale=float(getattr(ctx.game_ctx, "points_scale", 1.0)),
                points_caps=getattr(ctx.game_ctx, "points_caps", {}),
                entry_ok_out=entry_ok,
                wonder_route=bool(getattr(ctx.game_ctx, "wonder_route", False)),
            )
            if getattr(ctx.game_ctx, "individual_location_logic", False):
                location_in_logic = compute_locations_in_logic(
                    received_counts,
                    god_assignments,
                    entry_ok,
                    minor_god_assignments=getattr(
                        ctx.game_ctx, "minor_god_assignments", {}
                    ),
                    trap_percentage=int(getattr(ctx.game_ctx, "trap_percentage", 0)),
                    multiworld_scale=float(getattr(ctx.game_ctx, "points_scale", 1.0)),
                    points_caps=getattr(ctx.game_ctx, "points_caps", {}),
                )
        except Exception as _ex:
            import logging
            logging.getLogger(__name__).warning(f"in-logic computation failed: {_ex}")
            entry_ok = {}

        # Per-check glance state: found / green (in logic) / yellow (scenario
        # playable, check out of logic) / red (scenario not unlocked).
        _kind_order = {aomLocationType.VICTORY: 0, aomLocationType.OBJECTIVE: 1,
                       aomLocationType.OPTIONAL_OBJECTIVE: 1, aomLocationType.RELIC: 2}
        _kind_letter = {0: "V", 1: "O", 2: "R"}
        loc_hints = _own_location_hints(ctx)
        scenario_checks = {}
        for scenario in aomScenarioData:
            sid = scenario.global_number
            pool_locs = sorted(
                (l for l in SCENARIO_TO_LOCATIONS.get(scenario, [])
                 if l.type in _check_types and l.id in _pool_loc_ids),
                key=lambda l: (_kind_order[l.type], l.id),
            )
            if not pool_locs:
                continue
            rows = []
            for l in pool_locs:
                # A Victory still counts toward the Atlantis / Final gates, so
                # it stays open even when its item is spent.
                if not entry_ok.get(sid, False):
                    open_st = "red"
                elif location_in_logic.get(l.id, scenario_in_logic.get(sid, False)):
                    open_st = "green"
                else:
                    open_st = "yellow"
                if l.id in _display_checks or (l.id in _spent and l.type != aomLocationType.VICTORY):
                    st = "found"
                else:
                    st = open_st
                rows.append((l.location_name, _kind_letter[_kind_order[l.type]], st,
                             loc_hints.get(l.id)))
                for k, bid in enumerate(CHECK_BONUS_IDS.get(l.id, ()), start=1):
                    if bid in _pool_loc_ids:
                        rows.append((f"{l.location_name} (Bonus {k})",
                                     _kind_letter[_kind_order[l.type]],
                                     "found" if bid in _display_checks or bid in _spent else open_st,
                                     loc_hints.get(bid)))
                if l.type == aomLocationType.VICTORY:
                    for k, bid in enumerate(VICTORY_BONUS_IDS.get(scenario, ()), start=1):
                        if bid in _pool_loc_ids:
                            rows.append((f"Victory Bonus {k}", "V",
                                         "found" if bid in _display_checks or bid in _spent else open_st,
                                         loc_hints.get(bid)))
            scenario_checks[sid] = rows

        ctx.ui.update_scenarios_view(
            mk, scenario_to_gate_id, gate_display_names,
            held_gates, campaign_unlocked_by_id, disabled_ids,
            scenario_to_god,
            scenario_checks=scenario_checks,
            excluded_scenarios=ctx.game_ctx.excluded_scenarios,
        )

    if hasattr(ctx.ui, "update_civs_view"):
        excluded_civs = getattr(ctx, "_excluded_civs", frozenset())
        random_major_gods = getattr(ctx.game_ctx, "random_major_gods", False)
        received_ids = list(ctx.game_ctx.received_items)
        ctx.ui.update_civs_view(
            received_ids=received_ids,
            excluded_civs=excluded_civs,
            random_major_gods=random_major_gods,
            pool_counts=getattr(ctx, "_item_pool_counts", None),
        )

    if hasattr(ctx.ui, "update_gem_shop_view"):
        from .GameClient import GEM_ITEM_ID, VICTORY_LOCATION_IDS
        gc = ctx.game_ctx
        if not gc.gem_shop_enabled:
            ctx.ui.update_gem_shop_view(
                gem_shop_enabled=False,
                gems_available=0, threshold=0, beaten_count=0,
                shop_item_details={}, shop_hint_config={},
                shop_slot_order=[], shop_obelisk_assignments={},
                purchased_slots=set(), info_level=0,
            )
        else:
            from ..items.Items import aomItemData as _ID
            PROG_INFO_ID = _ID.PROGRESSIVE_SHOP_INFO.id
            gems_earned = sum(1 for i in gc.received_items if i == GEM_ITEM_ID)
            gems_spent  = len(gc.purchased_slots)
            gems_avail  = max(0, gems_earned - gems_spent)
            threshold   = gc.wins_to_open_shop
            beaten      = len((gc.sent_checks | gc.server_known_checks) & VICTORY_LOCATION_IDS)
            info_level  = min(4, sum(1 for i in gc.received_items if i == PROG_INFO_ID))
            ctx.ui.update_gem_shop_view(
                gem_shop_enabled=True,
                gems_available=gems_avail,
                threshold=threshold,
                beaten_count=beaten,
                shop_item_details=gc.shop_item_details,
                shop_hint_config=gc.shop_hint_config,
                shop_slot_order=gc.shop_slot_order,
                shop_obelisk_assignments=gc.shop_obelisk_assignments,
                purchased_slots=set(gc.purchased_slots),
                info_level=info_level,
                shop_e_enabled=bool(gc.shop_e_enabled),
                shop_e_decks=gc.shop_e_decks,
                on_buy_clicked=lambda sid: _ap_client_buy_shop_slot(ctx, sid),
                on_buy_e_card=lambda di, lid, kind: _ap_client_buy_shop_e_card(ctx, di, lid, kind),
            )

    if hasattr(ctx.ui, "update_relics_view"):
        relicsanity = getattr(ctx.game_ctx, "relicsanity_enabled", False)
        checked_locs = (getattr(ctx.game_ctx, "sent_checks", set())
                        | getattr(ctx.game_ctx, "server_known_checks", set()))
        disabled_ids = set(getattr(ctx, "_disabled_campaign_ids", set()))
        ctx.ui.update_relics_view(
            relicsanity=relicsanity,
            checked_locs=checked_locs,
            disabled_campaign_ids=disabled_ids,
            campaign_unlocked_by_id=campaign_unlocked_by_id,
            scenario_in_logic=locals().get("scenario_in_logic", {}),
            location_in_logic=locals().get("location_in_logic", {}),
        )


def _format_progress(ctx: "AoMContext") -> str:

    """
    Returns a human-readable progress string for beat_70_percent_of_missions mode.
    Returns an empty string if the mode is not active.
    """
    threshold = getattr(ctx, "_x_scenarios_threshold", None)
    if threshold is None:
        return ""
    beaten = _count_beaten_scenarios(ctx)
    if beaten >= threshold:
        return f"Scenarios beaten: {beaten} / {threshold} — Atlantis is Open!"
    return f"Scenarios beaten: {beaten} / {threshold}"


class AoMCommandProcessor(ClientCommandProcessor):

    ctx: "AoMContext"

    def _cmd_status(self) -> None:
        """Print current client status and scenario progress."""
        ctx = self.ctx
        self.output(f"User folder: {ctx.game_ctx.user_folder}")
        self.output(f"Items received: {len(ctx.game_ctx.received_items)}")
        self.output(f"Checks sent: {len(ctx.game_ctx.sent_checks)}")
        progress = _format_progress(ctx)
        if progress:
            self.output(progress)
        elif getattr(ctx, "_x_scenarios_threshold", None) is None:
            self.output("Final section mode: not beat_70_percent_of_missions (no progress tracking)")
        self.output(f"Auto-launch AoM on connect: {'on' if _load_auto_launch() else 'off'}")

    def _cmd_auto_launch(self, setting: str = "") -> None:
        """Turn opening AoM: Retold on connect on or off: /auto_launch off.
        The setting is remembered for future sessions. With no argument, shows
        the current setting."""
        current = _load_auto_launch()
        choice = setting.strip().lower()
        if not choice:
            self.output(f"Auto-launch is {'on' if current else 'off'}. Use /auto_launch on or /auto_launch off.")
            return
        if choice not in ("on", "off"):
            self.output("Use /auto_launch on or /auto_launch off.")
            return
        enabled = choice == "on"
        if not _save_auto_launch(enabled):
            self.output("Could not save the setting — see the log for details.")
            return
        if enabled:
            self.output("Auto-launch on: AoM: Retold opens when you connect.")
        else:
            self.output("Auto-launch off: AoM: Retold will not open when you connect. Remembered for future sessions.")
        if self.ctx._auto_launched:
            self.output("This session already connected, so the change applies from the next session.")

    def _gate_entries(self):
        """Enumerate this slot's scenario-gate items.

        Returns ``(max_keys_on_keyrings, entries)`` where each entry is
        ``(gate_item_id, gate_item_name, [(scenario id, display name)], held)``,
        with each gate's scenarios sorted by scenario number.
        The gate name is the exact AP item name, so it can be pasted straight
        into ``!hint``.  Empty entry list when the option is off or slot data
        has not arrived yet.
        """
        from ..locations.Scenarios import aomScenarioData
        from ..items.Items import item_id_to_name

        ctx = self.ctx
        mk  = int(getattr(ctx.game_ctx, "max_keys_on_keyrings", 0))
        if mk <= 0:
            return mk, []

        received     = set(ctx.game_ctx.received_items)
        disabled_ids = set(getattr(ctx, "_disabled_campaign_ids", set()))
        sid_to_name  = {s.global_number: s.display_name for s in aomScenarioData}
        sid_to_camp  = {s.global_number: s.campaign.id  for s in aomScenarioData}

        entries: list = []
        if mk == 1:
            scenario_to_key_id = getattr(ctx.game_ctx, "scenario_to_key_id", {}) or {}
            for sid, kid in sorted(scenario_to_key_id.items()):
                if sid_to_camp.get(sid) in disabled_ids:
                    continue
                name = item_id_to_name.get(kid, f"Scenario Key {kid}")
                entries.append((kid, name, [(sid, sid_to_name.get(sid, str(sid)))], kid in received))
        else:
            ring_item_id_to_scenarios = getattr(ctx.game_ctx, "ring_item_id_to_scenarios", {}) or {}
            ring_display_names        = getattr(ctx.game_ctx, "ring_display_names", {}) or {}
            for rid in sorted(ring_item_id_to_scenarios):
                sids = [
                    s for s in ring_item_id_to_scenarios[rid]
                    if sid_to_camp.get(s) not in disabled_ids
                ]
                if not sids:
                    continue
                name = ring_display_names.get(rid, item_id_to_name.get(rid, f"Scenario Key Ring {rid}"))
                entries.append(
                    (rid, name, [(s, sid_to_name.get(s, str(s))) for s in sorted(sids)], rid in received)
                )
        return mk, entries

    def _cmd_scenarios(self) -> None:
        """List scenario completion status by category, with section unlock summary."""
        from ..locations.Locations import aomLocationData, aomLocationType
        from ..locations.Scenarios import aomScenarioData
        from ..items.Items import aomItemData

        ctx = self.ctx
        # Union of locally-sent and server-confirmed covers force-released locations.
        sent     = ctx.game_ctx.sent_checks | ctx.game_ctx.server_known_checks
        received = set(ctx.game_ctx.received_items)

        # Build per-scenario stats
        scenario_stats: dict = {}
        for scenario in aomScenarioData:
            scenario_stats[scenario] = {"checked": 0, "total": 0, "beaten": False}

        # Count against the slot's actual generated pool, not the full static
        # catalog — locations that were never generated for this slot
        # (relicsanity off, optional objectives off, etc.) must not show as
        # missing checks.  Mirrors the GUI's scenario_check_counts logic.
        pool_loc_ids = set(ctx.missing_locations) | set(ctx.checked_locations)
        for loc in aomLocationData:
            if loc.type == aomLocationType.COMPLETION:
                continue
            if loc.type == aomLocationType.VICTORY:
                if loc.id in sent:
                    scenario_stats[loc.scenario]["beaten"] = True
                continue
            if pool_loc_ids and loc.id not in pool_loc_ids:
                continue
            stats = scenario_stats[loc.scenario]
            stats["total"] += 1
            if loc.id in sent:
                stats["checked"] += 1

        # Section unlock status
        has_greek    = aomItemData.GREEK_SCENARIOS.id    in received
        has_egyptian = aomItemData.EGYPTIAN_SCENARIOS.id in received
        has_norse    = aomItemData.NORSE_SCENARIOS.id    in received
        has_atlantis = aomItemData.ATLANTIS_KEY.id       in received
        has_na       = aomItemData.UNLOCK_NEW_ATLANTIS.id in received
        has_gg       = aomItemData.UNLOCK_GOLDEN_GIFT.id  in received
        has_potg     = aomItemData.UNLOCK_PILLARS_OF_THE_GODS.id in received
        threshold    = getattr(ctx, "_x_scenarios_threshold", None)
        beaten_count = _count_beaten_scenarios(ctx)
        if not has_atlantis and threshold is not None and beaten_count >= threshold:
            has_atlantis = True

        # Campaign IDs: 1=FOTT Greek, 2=FOTT Egyptian, 3=FOTT Norse, 5=New Atlantis, 6=Golden Gift
        disabled_ids: set[int] = getattr(ctx, "_disabled_campaign_ids", set())

        # Campaign block summary
        def block_line(name: str, unlocked: bool, extra: str = "") -> str:
            icon   = "v" if unlocked else "X"
            status = "Unlocked" if unlocked else "Locked"
            suffix = f" ({extra})" if extra else ""
            return f"  [{icon}] {name}: {status}{suffix}"

        if threshold is not None:
            final_extra = f"{beaten_count}/{threshold} missions beaten"
        elif not has_atlantis:
            final_extra = "find the Atlantis Key"
        else:
            final_extra = ""

        self.output("Campaign Blocks:")
        if 1 not in disabled_ids:
            self.output(block_line("Greek Scenarios",        has_greek))
        if 2 not in disabled_ids:
            self.output(block_line("Egyptian Scenarios",     has_egyptian))
        if 3 not in disabled_ids:
            self.output(block_line("Norse Scenarios",        has_norse))
        self.output(block_line("Final Scenarios",            has_atlantis, final_extra))
        if 5 not in disabled_ids:
            self.output(block_line("New Atlantis Scenarios", has_na))
        if 6 not in disabled_ids:
            self.output(block_line("Golden Gift Scenarios",  has_gg))
        # HOTFIX: Pillars of the Gods is not wired up yet — never show it,
        # even for seeds whose slot_data predates the hard-disable.  Restore
        # the disabled_ids gate when the campaign ships:
        # if 7 not in disabled_ids:
        #     self.output(block_line("Pillars of the Gods Scenarios", has_potg))

        # Sort scenarios into categories.
        # Beaten = victory sent. In Progress = any checked AND any missing (including beaten with missing).
        beaten_list    = []
        in_progress    = []
        untouched_list = []

        excluded = ctx.game_ctx.excluded_scenarios
        for scenario in aomScenarioData:
            if scenario.campaign.id in disabled_ids or scenario.global_number in excluded:
                continue
            stats    = scenario_stats[scenario]
            name     = scenario.display_name
            missing  = stats["total"] - stats["checked"]
            if stats["beaten"]:
                beaten_list.append(name)
                if missing > 0:
                    in_progress.append(f"{name} ({stats['checked']}/{stats['total']} checks — beaten, {missing} missing)")
            elif stats["checked"] > 0:
                in_progress.append(f"{name} ({stats['checked']}/{stats['total']} checks)")
            else:
                untouched_list.append(name)

        self.output(f"=== Beaten ({len(beaten_list)}) ===")
        for name in beaten_list:
            self.output(f"  {name}")

        self.output(f"=== In Progress ({len(in_progress)}) ===")
        for entry in in_progress:
            self.output(f"  {entry}")

        self.output(f"=== Not Started ({len(untouched_list)}) ===")
        for name in untouched_list:
            self.output(f"  {name}")

        # Per-scenario unlock status — only meaningful when max_keys_on_keyrings > 0.
        mk = int(getattr(ctx.game_ctx, "max_keys_on_keyrings", 0))
        if mk > 0:
            scenario_to_key_id        = getattr(ctx.game_ctx, "scenario_to_key_id", {}) or {}
            scenario_to_ring_item_id  = getattr(ctx.game_ctx, "scenario_to_ring_item_id", {}) or {}

            _, gate_entries = self._gate_entries()
            all_gate_ids = [gid for gid, _n, _c, _h in gate_entries]
            held_gates   = {gid for gid, _n, _c, held in gate_entries if held}
            if mk == 1:
                self.output(f"=== Scenario Keys ===")
                self.output(f"  Scenario Keys Found: {len(held_gates)}/{len(all_gate_ids)}")
            else:
                self.output(f"=== Scenario Key Rings (max keys per ring: {mk}) ===")
                self.output(f"  Key Rings Found: {len(held_gates)}/{len(all_gate_ids)}")
                self.output("  Ring legend:")
                for _gid, rname, contents, held in gate_entries:
                    held_mark = " (held)" if held else ""
                    self.output(f"    {rname}{held_mark}: "
                                f"{', '.join(n for _s, n in contents)}")
                self.output("  Use /keys for the ring legend with copy-paste !hint lines.")
            self.output(f"  You Have Keys For:")
            self.output("")

            # Collect every unlocked scenario in aomScenarioData order (which is
            # already sorted by campaign then chapter), then print as a flat list.
            for scenario in aomScenarioData:
                if scenario.campaign.id in disabled_ids:
                    continue
                if mk == 1:
                    gid = scenario_to_key_id.get(scenario.global_number)
                else:
                    gid = scenario_to_ring_item_id.get(scenario.global_number)
                if gid is None or gid not in held_gates:
                    continue
                self.output(f"  {scenario.display_name}")

    def _cmd_keys(self) -> None:
        """Show which key unlocks which scenario, with !hint lines to copy."""
        from ..locations.Scenarios import aomScenarioData

        ctx = self.ctx
        if not getattr(ctx, "slot", None):
            self.output("Not connected — no slot data yet.")
            return

        mk, gate_entries = self._gate_entries()
        if mk <= 0:
            self.output("Scenario keys are disabled for this slot (max_keys_on_keyrings = 0).")
            return
        if not gate_entries:
            self.output("No scenario gate items in this slot's data.")
            return

        label = "Scenario Keys" if mk == 1 else "Scenario Key Rings"
        suffix = "" if mk == 1 else f" (max keys per ring: {mk})"
        held_count = sum(1 for e in gate_entries if e[3])
        scen_total = sum(len(e[2]) for e in gate_entries)
        scen_held  = sum(len(e[2]) for e in gate_entries if e[3])

        self.output(f"=== {label}{suffix} ===")
        self.output(f"  Found: {held_count}/{len(gate_entries)}"
                    f"   |   scenarios unlocked: {scen_held}/{scen_total}")

        # --- Scenario -> gate, in campaign/chapter order ---------------------
        # This is the lookup players actually want: "I want to play X, which
        # key do I hint for?"  aomScenarioData is already ordered by campaign
        # then chapter, so walking it gives grouped, sorted output for free.
        sid_to_gate = {
            sid: (name, held)
            for _gid, name, contents, held in gate_entries
            for sid, _sname in contents
        }
        self.output("")
        self.output("  --- Which key unlocks which scenario ---")
        current_campaign = None
        for scenario in aomScenarioData:
            gate = sid_to_gate.get(scenario.global_number)
            if gate is None:
                continue
            if scenario.campaign is not current_campaign:
                current_campaign = scenario.campaign
                self.output(f"  [{current_campaign.campaign_name}]")
            gate_name, held = gate
            mark = "x" if held else " "
            self.output(f"    [{mark}] {scenario.display_name}  ->  {gate_name}")

        # --- Missing gates, with copy-paste hint lines -----------------------
        missing = [e for e in gate_entries if not e[3]]
        self.output("")
        if not missing:
            self.output(f"  You hold every {'key' if mk == 1 else 'key ring'} in this seed.")
            return
        self.output(f"  --- Missing ({len(missing)}) — copy a !hint line ---")
        for _gid, name, contents, _held in missing:
            self.output(f"    !hint {name}")
            if mk > 1:
                self.output(f"        unlocks: {', '.join(n for _s, n in contents)}")

    # ---------------------------------------------------------------------------
    # Civilization item commands — unit/myth unlocks and age unlocks only
    # ---------------------------------------------------------------------------

    # UNUSED: shadowed by later `_cmd_civ_items` (line ~839) and `_cmd_generic` (line ~868)
    # which use a different signature (culture: str) and don't call `_is_civ_item`.
    # The early definitions below were dead because Python class semantics let the
    # second `def` overwrite the first. Kept (commented) until the maintainer
    # decides which API to keep.
    #
    # @staticmethod
    # def _is_civ_item(item) -> bool:
    #     """True only for items whose type carries a `culture` field (age unlocks,
    #     unit unlocks, myth unit unlocks). Starting army items, hero stat boosts, hero
    #     special effects, hero action boosts, and villager items are generic and
    #     always return False regardless of the unit or hero's in-game civ."""
    #     try:
    #         from ..items.Items import (
    #             UnitUnlockProgression, UnitUnlockUseful, AgeUnlock,
    #             MythUnitUnlockProgression, MythUnitUnlockUseful, MythUnitUnlockFiller,
    #             AtlanteanUnitUnlockProgression, AtlanteanUnitUnlockUseful,
    #             AtlanteanMythUnitUnlock,
    #         )
    #         civ_types = (
    #             UnitUnlockProgression, UnitUnlockUseful, AgeUnlock,
    #             MythUnitUnlockProgression, MythUnitUnlockUseful, MythUnitUnlockFiller,
    #             AtlanteanUnitUnlockProgression, AtlanteanUnitUnlockUseful,
    #             AtlanteanMythUnitUnlock,
    #         )
    #     except ImportError:
    #         return False
    #     return isinstance(item.type, civ_types)
    #
    # def _cmd_civ_items(self, civ_label: str, civ_filter) -> None:
    #     """Generic helper: list received items matching a civ filter."""
    #     ctx = self.ctx
    #     try:
    #         from ..items.Items import aomItemData
    #     except Exception:
    #         self.output("Could not load item data.")
    #         return
    #     received_set = set(ctx.game_ctx.received_items)
    #     matched = [item.item_name for item in aomItemData
    #                if item.id in received_set and civ_filter(item)]
    #     if not matched:
    #         self.output(f"No {civ_label} items received yet.")
    #         return
    #     self.output(f"=== {civ_label} Items Received ({len(matched)}) ===")
    #     for name in matched:
    #         self.output(f"  {name}")

    def _cmd_greek(self) -> None:
        """Show Greek age progress and received civ-specific items.
        Includes: age unlocks, unit unlocks, myth unit unlocks,
        and villager carry capacity items.
        Does NOT include starting army items or hero items (those are generic — use /generic)."""
        ctx = self.ctx
        try:
            from ..items.Items import aomItemData, AgeUnlock
        except Exception:
            self.output("Could not load item data.")
            return
        received_set = set(ctx.game_ctx.received_items)
        age_item = next(
            (it for it in aomItemData
             if isinstance(it.type, AgeUnlock)
             and getattr(it.type, "culture", None) == "Greek"),
            None
        )
        age_count = ctx.game_ctx.received_items.count(age_item.id) if age_item else 0
        age_names = ["Archaic", "Classical", "Heroic", "Mythic"]
        self.output(f"Can reach the Greek {age_names[min(age_count, 3)]} Age")
        items = [it.item_name for it in aomItemData
                 if it.id in received_set
                 and "Age Unlock" not in it.item_name
                 and (
                     getattr(getattr(it, "type", None), "culture", None) == "Greek"
                     or "Greek" in getattr(getattr(it, "type", None), "unit_name", "")
                 )]
        if items:
            self.output(f"Items received ({len(items)}):")
            for name in items:
                self.output(f"  {name}")

    def _cmd_egypt(self) -> None:
        """Show Egyptian age progress and received civ-specific items.
        Includes: age unlocks, unit unlocks, myth unit unlocks,
        and villager carry capacity items.
        Does NOT include starting army items or hero items (those are generic — use /generic)."""
        ctx = self.ctx
        try:
            from ..items.Items import aomItemData, AgeUnlock
        except Exception:
            self.output("Could not load item data.")
            return
        received_set = set(ctx.game_ctx.received_items)
        age_item = next(
            (it for it in aomItemData
             if isinstance(it.type, AgeUnlock)
             and getattr(it.type, "culture", None) == "Egyptian"),
            None
        )
        age_count = ctx.game_ctx.received_items.count(age_item.id) if age_item else 0
        age_names = ["Archaic", "Classical", "Heroic", "Mythic"]
        self.output(f"Can reach the Egyptian {age_names[min(age_count, 3)]} Age")
        items = [it.item_name for it in aomItemData
                 if it.id in received_set
                 and "Age Unlock" not in it.item_name
                 and (
                     getattr(getattr(it, "type", None), "culture", None) == "Egyptian"
                     or "Egyptian" in getattr(getattr(it, "type", None), "unit_name", "")
                 )]
        if items:
            self.output(f"Items received ({len(items)}):")
            for name in items:
                self.output(f"  {name}")

    def _cmd_norse(self) -> None:
        """Show Norse age progress and received civ-specific items.
        Includes: age unlocks, unit unlocks, myth unit unlocks,
        and villager carry capacity items.
        Does NOT include starting army items or hero items (those are generic — use /generic)."""
        ctx = self.ctx
        try:
            from ..items.Items import aomItemData, AgeUnlock
        except Exception:
            self.output("Could not load item data.")
            return
        received_set = set(ctx.game_ctx.received_items)
        age_item = next(
            (it for it in aomItemData
             if isinstance(it.type, AgeUnlock)
             and getattr(it.type, "culture", None) == "Norse"),
            None
        )
        age_count = ctx.game_ctx.received_items.count(age_item.id) if age_item else 0
        age_names = ["Archaic", "Classical", "Heroic", "Mythic"]
        self.output(f"Can reach the Norse {age_names[min(age_count, 3)]} Age")
        items = [it.item_name for it in aomItemData
                 if it.id in received_set
                 and "Age Unlock" not in it.item_name
                 and (
                     getattr(getattr(it, "type", None), "culture", None) == "Norse"
                     or "Norse" in getattr(getattr(it, "type", None), "unit_name", "")
                 )]
        if items:
            self.output(f"Items received ({len(items)}):")
            for name in items:
                self.output(f"  {name}")

    def _cmd_atlantean(self) -> None:
        """Show Atlantean age progress and received civ-specific items.
        Includes: age unlocks, unit unlocks, myth unit unlocks,
        and villager carry capacity items.
        Does NOT include starting army items or hero items (those are generic — use /generic)."""
        ctx = self.ctx
        try:
            from ..items.Items import aomItemData, AgeUnlock
        except Exception:
            self.output("Could not load item data.")
            return
        received_set = set(ctx.game_ctx.received_items)
        age_item = next(
            (it for it in aomItemData
             if isinstance(it.type, AgeUnlock)
             and getattr(it.type, "culture", None) == "Atlantean"),
            None
        )
        age_count = ctx.game_ctx.received_items.count(age_item.id) if age_item else 0
        age_names = ["Archaic", "Classical", "Heroic", "Mythic"]
        self.output(f"Can reach the Atlantean {age_names[min(age_count, 3)]} Age")
        items = [it.item_name for it in aomItemData
                 if it.id in received_set
                 and "Age Unlock" not in it.item_name
                 and (
                     getattr(getattr(it, "type", None), "culture", None) == "Atlantean"
                     or "Atlantean" in getattr(getattr(it, "type", None), "unit_name", "")
                 )]
        if items:
            self.output(f"Items received ({len(items)}):")
            for name in items:
                self.output(f"  {name}")

    # UNUSED: shadowed by later `_cmd_generic` (~line 868). Kept (commented).
    # def _cmd_generic(self) -> None:
    #     """Show received generic items: resources, passive income, starting army items,
    #     hero stat boosts, hero abilities, villager discounts, starting tech items,
    #     gems, and shop info. Starting army items and hero items are generic regardless
    #     of the unit or hero's in-game civilization."""
    #     self._cmd_civ_items("Generic", lambda item: not self._is_civ_item(item))

    def _cmd_chinese(self) -> None:
        """Show Chinese age progress and received civ-specific items.
        Includes: age unlocks, unit unlocks, myth unit unlocks.
        Does NOT include starting army items or hero items (those are generic — use /generic)."""
        self._cmd_civ_progress("Chinese")

    def _cmd_japanese(self) -> None:
        """Show Japanese age progress and received civ-specific items.
        Includes: age unlocks, unit unlocks, myth unit unlocks.
        Does NOT include starting army items or hero items (those are generic — use /generic)."""
        self._cmd_civ_progress("Japanese")

    def _cmd_aztec(self) -> None:
        """Show Aztec age progress and received civ-specific items.
        Includes: age unlocks, unit unlocks, myth unit unlocks.
        Does NOT include starting army items or hero items (those are generic — use /generic)."""
        self._cmd_civ_progress("Aztec")

    def _cmd_civ_progress(self, culture: str) -> None:
        """Shared implementation for /chinese, /japanese, /aztec."""
        ctx = self.ctx
        try:
            from ..items.Items import aomItemData, AgeUnlock
        except Exception:
            self.output("Could not load item data.")
            return
        received_set = set(ctx.game_ctx.received_items)
        age_item = next(
            (it for it in aomItemData
             if isinstance(it.type, AgeUnlock)
             and getattr(it.type, "culture", None) == culture),
            None
        )
        age_count = ctx.game_ctx.received_items.count(age_item.id) if age_item else 0
        age_names = ["Archaic", "Classical", "Heroic", "Mythic"]
        self.output(f"Can reach the {culture} {age_names[min(age_count, 3)]} Age")
        items = [it.item_name for it in aomItemData
                 if it.id in received_set
                 and "Age Unlock" not in it.item_name
                 and (
                     getattr(getattr(it, "type", None), "culture", None) == culture
                     or culture in getattr(getattr(it, "type", None), "unit_name", "")
                 )]
        if items:
            self.output(f"Items received ({len(items)}):")
            for name in items:
                self.output(f"  {name}")

    # Aliases for civ commands
    _cmd_egyptian = _cmd_egypt
    _cmd_atlant   = _cmd_atlantean
    _cmd_atlantis = _cmd_atlantean
    _cmd_china    = _cmd_chinese
    _cmd_japan    = _cmd_japanese
    _cmd_aztecs   = _cmd_aztec
    _cmd_mexica   = _cmd_aztec

    # Aliases for /scenarios
    _cmd_scenario  = _cmd_scenarios
    _cmd_mission   = _cmd_scenarios
    _cmd_missions  = _cmd_scenarios
    _cmd_progress  = _cmd_scenarios
    _cmd_keyring   = _cmd_keys
    _cmd_keyrings  = _cmd_keys



    def _cmd_purge_current_seed_data(self) -> None:
        """Start a fresh playthrough of the current seed+slot. Generates a new
        session UUID so received items, sent checks, shop purchases, and trap
        queue from the previous playthrough are not loaded, then re-syncs your
        items (including starting unlocks) from the server. The previous
        session's files remain on disk under the same generation folder; use
        /purge_aom_cache to delete them. Must be connected."""
        ctx = self.ctx.game_ctx
        if not ctx.ap_seed or not ctx.ap_slot:
            self.output("Not connected — connect first, then run /purge_current_seed_data.")
            return
        from .GameClient import start_new_session, write_aom_state
        old = ctx.session_id
        new = start_new_session(ctx)
        # Rewrite aom_state.xs immediately so the in-game trigger sees an empty
        # item list; also clear the AI output log so stale AP_CHECK lines from
        # the previous playthrough cannot replay.
        try:
            write_aom_state(ctx)
        except Exception as ex:
            logger.warning(f"Failed to rewrite aom_state.xs after /purge_current_seed_data: {ex}")
        try:
            log_file = ctx.ai_output_file
            log_file.parent.mkdir(parents=True, exist_ok=True)
            log_file.write_bytes(b"")
        except Exception as ex:
            logger.warning(f"Failed to clear AI output log: {ex}")
        ctx.log_start_offset = 0
        self.output(f"Fresh playthrough started. Session {new[:8]}… (was {old[:8] if old else 'none'}…).")
        self.output("Cleared local progress for this seed: sent checks, shop purchases, and trap queue.")
        # The session wipe also cleared received items — including the
        # precollected starting-campaign unlock and starter Key Ring, which
        # the server only pushes in the full ReceivedItems packet at connect
        # time.  Request a full re-sync so they come back without reconnecting.
        self.output("Re-syncing your items from the server — starting unlocks will reappear in a few seconds.")
        Utils.async_start(self.ctx.send_msgs([{"cmd": "Sync"}]))
        self.output("If scenarios still show as locked after that, disconnect and reconnect.")

    def _cmd_purge_aom_cache(self) -> None:
        """Delete all cached session state (sent checks, shop state, trap state,
        and session pointers). The ap_randomizer_cache folder itself is kept but
        everything inside it is removed. Use /purge_current_seed_data instead if
        you only want to start a fresh playthrough of the current seed."""
        import shutil
        from pathlib import Path
        from .GameClient import CACHE_DIR_NAME
        cache_root = Path(self.ctx.game_ctx.user_folder) / CACHE_DIR_NAME
        if not cache_root.exists():
            self.output("Cache directory does not exist — nothing to purge.")
            return
        deleted = 0
        errors  = 0
        for child in list(cache_root.iterdir()):
            try:
                if child.is_dir():
                    shutil.rmtree(child)
                else:
                    child.unlink()
                deleted += 1
            except Exception as ex:
                self.output(f"Failed to delete {child.name}: {ex}")
                errors += 1
        # Clear in-memory session id so the next connect creates a fresh one
        self.ctx.game_ctx.session_id = ""
        if errors == 0:
            self.output(f"Cache purged: {deleted} item{'' if deleted == 1 else 's'} removed.")
        else:
            self.output(f"Cache partially purged: {deleted} removed, {errors} failed.")


    def _cmd_fix_aom_folder(self) -> None:
        """Clear the saved AoMR user folder and prompt for a new one.
        Use this if the wrong directory was selected during first-time setup
        (for example, the Steam install folder instead of the AoMR user folder).
        The correct folder is typically here:
        C:\\Users\\[YourName]\\Games\\Age of Mythology Retold\\[SteamID]
        Also removes old Archipelago files a wrongly picked folder left in the
        game's install folder.
        """
        self._repair_install_ai_files()
        try:
            config_path = Utils.user_path(AOMR_CONFIG_FILE)
            if os.path.exists(config_path):
                os.remove(config_path)
                self.output(f"Removed saved config: {config_path}")
            else:
                self.output(f"No saved config to remove at: {config_path}")
        except Exception as e:
            self.output(f"Could not remove saved config: {e}")
            return

        self.output(
            "Pick your AoMR user folder. The correct folder is typically here: "
            f"{_aomr_example_path()}"
        )
        folder = AoMContext._prompt_for_folder()
        if not folder:
            self.output("No folder selected. Run /fix_aom_folder again to retry.")
            return
        self.ctx.game_ctx.user_folder = folder
        self.output(f"Saved new AoMR user folder: {folder}")
        self.output("Reconnect (or restart the client) to apply the new folder.")

    def _repair_install_ai_files(self) -> None:
        """Part of /fix_aom_folder: remove AP AI scripts an old client left in
        the game install's game/ai (see `_stale_install_ai_files`), asking
        Windows for permission if a plain delete is refused.  Silent when
        there is nothing to do."""
        if not _stale_install_ai_files():
            return
        left = _remove_ap_ai_from_install_dirs()
        done = ("Removed old Archipelago files from the game's install folder. "
                "Restart Age of Mythology before starting a scenario.")
        if not left:
            self.output(done)
            return
        if not _is_windows() or not _delete_as_admin(left):
            self.output("Could not remove these old files from the game's install folder "
                        "(permission was refused):")
            for path in left:
                self.output(f"  {path}")
            return
        self.output("Waiting for Windows to finish removing old files from the game's install folder…")

        async def confirm():
            for _ in range(20):
                await asyncio.sleep(0.5)
                if not any(p.is_file() for p in left):
                    self.output(done)
                    return
            self.output("The old files are still there. Run /fix_aom_folder again, "
                        "or run /logs and send the file to the apworld maintainer.")

        Utils.async_start(confirm())

    def _cmd_logs(self) -> None:
        """Save one .logs file on your Desktop with everything needed to troubleshoot:
        client logs, seed options (gods, keys, shop), installed XS files, the
        AI echo log, local progress and process state. Send that file to
        whoever maintains this apworld when you report a bug."""
        import functools
        from . import debug_bundle as DB
        ctx = self.ctx if isinstance(self.ctx, AoMContext) else None
        self.output("Collecting debug info… (a few seconds)")

        def finish(path, err=None):
            if err is not None:
                self.output(f"Could not write the debug bundle: {err!r}")
                self.output("Send your client log instead -- it is in the "
                            "'logs' folder next to the Archipelago launcher.")
                return
            DB.reveal(path)
            self.output("Debug bundle saved:")
            self.output(f"  {path}")
            self.output("Send that ONE file to the developer who maintains "
                        "the AoM Retold apworld (post it wherever you report "
                        "bugs for this game), along with a sentence about "
                        "what you were doing when the problem happened.")
            self.output("It contains your logs, seed options, installed "
                        "script files and local progress. Your server "
                        "password is not included.")

        async def go():
            try:
                path = await asyncio.get_event_loop().run_in_executor(
                    None, functools.partial(DB.build_bundle, ctx))
            except Exception as e:      # build_bundle is defensive, but the
                finish(None, e)         # disk can still be full / read-only
                return
            finish(path)

        if ctx is None:                 # no context: still worth a log bundle
            try:
                finish(DB.build_bundle(None))
            except Exception as e:
                finish(None, e)
            return
        Utils.async_start(go())

    def _cmd_aom_logs(self) -> None:
        # Legacy alias for /logs. No docstring: CommandProcessor only lists
        # commands that have one, so this stays out of /help.
        self._cmd_logs()

    def _cmd_log(self) -> None:
        """Alias for /logs."""
        self._cmd_logs()

    def _cmd_gods(self) -> None:
        """Show the randomized major god for each active scenario.
        Only available when Random_Major_Gods is enabled.

        Output format: scenario_name (GodName)
        Example: 1. Omens (Set)
        """
        ctx = self.ctx
        if not ctx.game_ctx.random_major_gods:
            self.output("Random_Major_Gods is not enabled for this seed.")
            return

        god_names = {
            1: "Zeus",   2: "Poseidon", 3: "Hades",
            4: "Isis",   5: "Ra",       6: "Set",
            7: "Odin",   8: "Thor",     9: "Loki",
            10: "Kronos", 11: "Oranos", 12: "Gaia",
            13: "Demeter", 14: "Freyr",
            15: "Nuwa", 16: "Fuxi", 17: "Shennong",
            18: "Amaterasu", 19: "Tsukuyomi", 20: "Susanoo",
            21: "Huitzilopochtli", 22: "Tezcatlipoca", 23: "Quetzalcoatl",
        }
        # Scenario names keyed by APScenarioID.
        # FotT uses IDs 1-32, New Atlantis 501-512, Golden Gift 601-604.
        scenario_names = {
            # Fall of the Trident
            1:"1. Omens",                        2:"2. Consequences",
            3:"3. Scratching the Surface",        4:"4. A Fine Plan",
            5:"5. Just Enough Rope",              6:"6. I Hope This Works",
            7:"7. More Bandits",                  8:"8. Bad News",
            9:"9. Revelation",                    10:"10. Strangers",
            11:"11. The Lost Relic",              12:"12. Light Sleeper",
            13:"13. Tug of War",                  14:"14. Isis, Hear My Plea",
            15:"15. Let's Go",                    16:"16. Good Advice",
            17:"17. The Jackal's Stronghold",     18:"18. A Long Way From Home",
            19:"19. Watch That First Step",       20:"20. Where They Belong",
            21:"21. Old Friends",                 22:"22. North",
            23:"23. The Dwarven Forge",           24:"24. Not From Around Here",
            25:"25. Welcoming Committee",         26:"26. Union",
            27:"27. The Well of Urd",             28:"28. Beneath the Surface",
            29:"29. Unlikely Heroes",             30:"30. All Is Not Lost",
            31:"31. Welcome Back",                32:"32. A Place in My Dreams",
            # New Atlantis
            501:"NA1. A Lost People",             502:"NA2. Atlantis Reborn",
            503:"NA3. Greetings From Greece",     504:"NA4. Odin's Tower",
            505:"NA5. The Ancient Relics",        506:"NA6. Mount Olympus",
            507:"NA7. Betrayal at Sikyos",        508:"NA8. Cerberus",
            509:"NA9. Rampage",                   510:"NA10. Making Amends",
            511:"NA11. Atlantis Betrayed",        512:"NA12. War of the Titans",
            # The Golden Gift
            601:"GG1. Brokk's Journey",           602:"GG2. Eitri's Journey",
            603:"GG3. Fight at the Forge",        604:"GG4. Loki's Temples",
            # Pillars of the Gods (701-709)
            701: "POTG1. Shennong's Chosen",      702: "POTG2. Houyi's Pride",
            703: "POTG3. Stronger Together",      704: "POTG4. The God Trap",
            705: "POTG5. Overcoming Fixations",   706: "POTG6. Reality's Collapse",
            707: "POTG7. Shattered Underworlds",  708: "POTG8. Divine Intervention",
            709: "POTG9. Duel of the Deathless",

        }

        assignments = ctx.game_ctx.god_assignments
        if not assignments:
            self.output("No god assignments found.")
            return

        disabled_ids: set[int] = getattr(ctx, "_disabled_campaign_ids", set())

        # Group by campaign for readable output; skip disabled campaigns
        # Campaign IDs: 1-4 = FotT (Greek/Egyptian/Norse/Final), 5 = New Atlantis, 6 = Golden Gift, 7 = Pillars of the Gods
        # FotT scenario IDs 1-32 map to campaigns by range:
        #   1-10 → Greek (1), 11-20 → Egyptian (2), 21-30 → Norse (3), 31-32 → Final (4)
        def _fott_camp(n: int) -> int:
            if n <= 10: return 1
            if n <= 20: return 2
            if n <= 30: return 3
            return 4

        fott_ids = [n for n in range(1, 33)    if n in assignments and _fott_camp(n) not in disabled_ids]
        na_ids   = [n for n in range(501, 513) if n in assignments and 5 not in disabled_ids]
        gg_ids   = [n for n in range(601, 605) if n in assignments and 6 not in disabled_ids]
        # HOTFIX: Pillars of the Gods is not wired up yet — never list it,
        # even for seeds whose slot_data predates the hard-disable.
        potg_ids: list[int] = []

        def print_group(ids, header):
            if not ids:
                return
            self.output(header)
            for n in ids:
                god_id = assignments[n]
                god    = god_names.get(god_id, "Unknown")
                name   = scenario_names.get(n, str(n))
                self.output(f"  {name} ({god})")

        print_group(fott_ids, "=== Fall of the Trident ===")
        print_group(na_ids,   "=== The New Atlantis ===")
        print_group(gg_ids,   "=== The Golden Gift ===")
        print_group(potg_ids, "=== Pillars of the Gods ===")

        # NOTE: Age expectation display was removed to reduce clutter.
        # To re-enable it, import _SCENARIO_DATA from rules.Rules and add:
        #   start_age_num, min_required_unlocks, _, is_exempt, _ = _SCENARIO_DATA.get(n, (1,0,0.0,True,False))
        #   no_tc     = is_exempt or n == 7
        #   floor_age = ["Archaic","Classical","Heroic","Mythic"][min(min_required_unlocks, 3)]
        #   age_label = "Starting Age Only" if (no_tc or min_required_unlocks == 0) else
        #               f"Must reach {floor_age} ({min_required_unlocks} unlocks, Mythic possible with 3)"
        # Then append f" — {age_label}" to each output line.

    # Alias for /gods
    _cmd_god = _cmd_gods


    # ---------------------------------------------------------------------------
    # Civilization item commands — show unit/myth/age unlock items per civ
    # /generic shows everything else
    # ---------------------------------------------------------------------------

    _CIV_ITEM_TYPES = None  # populated lazily

    def _get_civ_item_types(self):
        """Return the set of type classes that are civ-specific (unit/myth/age unlocks, villager items)."""
        try:
            from ..items.Items import (
                AgeUnlock, UnitUnlockProgression, UnitUnlockUseful,
                MythUnitUnlockProgression, MythUnitUnlockUseful, MythUnitUnlockFiller,
                VillagerCarryCapacity,
            )
            types = (AgeUnlock, UnitUnlockProgression, UnitUnlockUseful,
                     MythUnitUnlockProgression, MythUnitUnlockUseful, MythUnitUnlockFiller,
                     VillagerCarryCapacity)
            try:
                from ..items.Items import (
                    AtlanteanUnitUnlockProgression, AtlanteanUnitUnlockUseful,
                    AtlanteanMythUnitUnlock,
                )
                types = types + (AtlanteanUnitUnlockProgression,
                                 AtlanteanUnitUnlockUseful, AtlanteanMythUnitUnlock)
            except (ImportError, AttributeError):
                pass
            try:
                from ..items.Items import (
                    ChineseUnitUnlockProgression, ChineseUnitUnlockUseful,
                    ChineseMythUnitUnlock,
                )
                types = types + (ChineseUnitUnlockProgression,
                                 ChineseUnitUnlockUseful, ChineseMythUnitUnlock)
            except (ImportError, AttributeError):
                pass
            try:
                from ..items.Items import (
                    JapaneseUnitUnlockProgression, JapaneseUnitUnlockUseful,
                    JapaneseMythUnitUnlock,
                )
                types = types + (JapaneseUnitUnlockProgression,
                                 JapaneseUnitUnlockUseful, JapaneseMythUnitUnlock)
            except (ImportError, AttributeError):
                pass
            try:
                from ..items.Items import (
                    AztecUnitUnlockProgression, AztecUnitUnlockUseful,
                    AztecMythUnitUnlock,
                )
                types = types + (AztecUnitUnlockProgression,
                                 AztecUnitUnlockUseful, AztecMythUnitUnlock)
            except (ImportError, AttributeError):
                pass
            return types
        except (ImportError, AttributeError):
            return ()

    def _cmd_civ_items(self, civ_label: str, culture: str) -> None:
        """List received unit unlocks, myth unit unlocks, and age unlocks for a civ."""
        ctx = self.ctx
        try:
            from ..items.Items import aomItemData
        except Exception:
            self.output("Could not load item data.")
            return

        civ_types = self._get_civ_item_types()
        received_set = set(ctx.game_ctx.received_items)
        matched = []
        for item in aomItemData:
            if item.id not in received_set:
                continue
            t = item.type
            if not isinstance(t, civ_types):
                continue
            if hasattr(t, "culture") and t.culture == culture:
                matched.append(item.item_name)

        count = len(matched)
        self.output(f"=== {civ_label} Items Received ({count}) ===")
        if not matched:
            self.output("  (none)")
        else:
            for name in matched:
                self.output(f"  {name}")

    def _cmd_generic(self) -> None:
        """Show received items that are not unit unlocks, myth unit unlocks, age unlocks, villager items, or traps."""
        ctx = self.ctx
        try:
            from ..items.Items import aomItemData, Victory, Campaign, FinalUnlock, Trap
        except Exception:
            self.output("Could not load item data.")
            return

        civ_types = self._get_civ_item_types()
        skip_types = civ_types
        try:
            skip_types = skip_types + (Victory, Campaign, FinalUnlock, Trap)
        except Exception:
            pass

        received_ids = ctx.game_ctx.received_items
        # Count multiples using a counter
        from collections import Counter
        counts = Counter(received_ids)
        received_set = set(received_ids)

        matched = []
        for item in aomItemData:
            if item.id not in received_set:
                continue
            if isinstance(item.type, skip_types):
                continue
            n = counts[item.id]
            label = f"  {item.item_name}" if n == 1 else f"  {item.item_name} x{n}"
            matched.append(label)

        self.output(f"=== Generic Items Received ({len(matched)}) ===")
        if not matched:
            self.output("  (none)")
        else:
            for line in matched:
                self.output(line)

class AoMContext(CommonContext):
    """Per-connection AP client state.

    Inherits from `CommonContext` (the standard AP framework class).  Owns:
      * `game_ctx`            — `AoMGameContext` from GameClient.py; the half
                                that talks to the running game.
      * `_game_loop_task`     — async task running the log-tail loop and
                                state-file emission loop.
      * cached slot_data fields (random_major_gods, gem_shop, etc.) used by
        the GUI status panel and by the AP-side check tracking.

    `items_handling = 0b111` enables full item handling (received items,
    starting inventory, and items from other players).
    """
    game = AOMR
    command_processor = AoMCommandProcessor
    items_handling = 0b111

    def __init__(self, server_address: Optional[str], password: Optional[str], user_folder: str = ""):
        """Args:
            server_address: AP server URI (e.g. 'archipelago.gg:38281').
            password:       optional server password.
            user_folder:    AoMR user folder path; if empty we'll prompt the
                            user with a folder picker on first connect.
        """
        super().__init__(server_address, password)
        self.game_ctx = AoMGameContext(
            user_folder=user_folder,
            client_interface=self,
        )
        self._game_loop_task: Optional[asyncio.Task] = None
        self._mod_copy_task: Optional[asyncio.Task] = None
        # monotonic time the player accepted the AoM restart offer; None otherwise.
        self._aomr_restart_at: Optional[float] = None
        # Bounce times of our own Trap Links, so the server's echo is ignored.
        self._trap_link_sent: set = set()
        # (seed, slot) -> location ids asked for by mission hint purchases.
        self._requested_hints: dict[tuple, set[int]] = {}
        # One auto-launch of the game per client session, on first slot connect.
        self._auto_launched = False
        # Set from the Connected packet; see _report_goal_if_earned.
        self._goal_location_server_checked = False

    @staticmethod
    def _prompt_for_folder() -> str:
        """Open a folder picker for the AoMR user folder and validate it.

        Opens the dialog at the standard AoMR base path when it exists, and
        re-prompts with an explanatory message if the chosen folder is not an
        AoMR per-user folder (e.g. the player picked the parent folder or the
        game install directory).  Returns "" if the player cancels."""
        base = _aomr_base_dir()
        initial_dir = str(base) if base.is_dir() else os.path.expanduser("~")

        # One-time info popup before the picker — the file dialog's title bar
        # truncates, so the full instructions go here.
        info_root = tkinter.Tk()
        info_root.withdraw()
        info_root.wm_attributes("-topmost", True)
        try:
            info_root.iconbitmap(str(_ICON_PATH))
        except Exception:
            pass  # icon is optional
        try:
            tkinter.messagebox.showinfo(
                "Select your AoMR folder",
                "Next, pick your Age of Mythology: Retold user folder.\n\n"
                "It is the folder named with a big number (your Steam ID), "
                "usually here:\n\n"
                f"{_aomr_example_path()}\n\n"
                "It contains these subfolders as well as others:\n"
                "config, Data, Game, mods, scenario, (and more)",
            )
        finally:
            info_root.destroy()

        while True:
            root = tkinter.Tk()
            root.withdraw()
            root.wm_attributes("-topmost", True)
            try:
                root.iconbitmap(str(_ICON_PATH))
            except Exception:
                pass  # icon is optional; don't block folder selection if missing

            folder = tkinter.filedialog.askdirectory(
                title=("Select your AoMR folder with the big number. It's probably here: "
                       f"{_aomr_example_path()}"),
                initialdir=initial_dir,
                mustexist=True,
            )

            if not folder:
                root.destroy()
                return ""

            # Normalize to native path separators (\ on Windows, / on Linux).
            folder = str(Path(folder))

            if _looks_like_aomr_folder(folder):
                root.destroy()
                _save_user_folder(folder)
                return folder

            # Wrong pick — guide the player.  If they selected the parent
            # folder, point them at the Steam-ID subfolder inside it.
            children = _scan_aomr_user_folders(Path(folder))
            if _is_aomr_install_dir(folder):
                hint = ("\n\nThat is the game's install folder. The user "
                        "folder is a different place, usually:\n\n"
                        f"{_aomr_example_path()}")
            elif children:
                hint = ("\n\nThat looks like the parent folder. Open it and "
                        "select the subfolder named with your Steam ID:\n\n"
                        f"{children[0]}")
            else:
                hint = ("\n\nThe correct folder is usually:\n\n"
                        f"{base}\\<your Steam ID>\n\n"
                        "It contains these subfolders as well as others:\n"
                        "config, Data, Game, mods, scenario, (and more)")
            tkinter.messagebox.showwarning(
                "Not an AoMR user folder",
                "That folder doesn't look like an Age of Mythology: Retold "
                "user folder." + hint,
            )
            root.destroy()

    async def server_auth(self, password_requested: bool = False) -> None:
        if password_requested and not self.password:
            await super().server_auth(password_requested)
        await self.get_username()
        await self.send_connect()

    def on_package(self, cmd: str, args: dict) -> None:
        if cmd == "RoomInfo":
            # Capture seed_name directly from the RoomInfo packet rather than
            # relying on the base class attribute name, which may not yet be set
            # by the time our Connected handler runs.
            self.game_ctx.ap_seed = args.get("seed_name", "") or ""
        if cmd == "Connected":
            self._on_connected(args)
        if cmd == "ReceivedItems":
            self._handle_received_items(args)
        if cmd == "LocationInfo":
            self._on_location_info(args)
        if cmd == "Bounced" and "TrapLink" in args.get("tags", []):
            self._on_trap_link(args.get("data", {}))
        if cmd == "RoomUpdate" and "checked_locations" in args:
            self._on_server_checked(args["checked_locations"])
        if cmd in ("Retrieved", "SetReply"):
            key = f"_read_hints_{self.team}_{self.slot}"
            changed = list(args.get("keys", {})) + [args.get("key") or ""]
            if key in changed or any(k.startswith("_read_client_status_") for k in changed):
                _update_atlantis_ui(self)

    def _on_server_checked(self, locations: list) -> None:
        """Locations the server marked checked after connect, including ones
        emptied by another player's release or collect: cross them off in the
        tabs and drop their in-game check toast from the next mission load."""
        new = set(locations) - self.game_ctx.server_known_checks
        if not new:
            return
        self.game_ctx.server_known_checks |= new
        if new <= self.game_ctx.sent_checks:
            return
        _update_atlantis_ui(self)
        from .GameClient import write_aom_state
        try:
            write_aom_state(self.game_ctx)
        except Exception as ex:
            logger.warning(f"Failed to rewrite aom_state.xs after RoomUpdate: {ex}")
        _update_atlantis_ui(self)

    def _on_location_info(self, args: dict) -> None:
        """Scout results (ours on connect, or the hint scouts): remember what
        each location holds for the in-game check toast."""
        from .GameClient import sent_check_text, write_aom_state
        added = 0
        for raw in args.get("locations", []):
            try:
                item_id, loc_id, player, flags = (int(x) for x in raw[:4])
                name = self.item_names.lookup_in_slot(item_id, player)
                owner = self.player_names.get(player, "")
            except Exception as ex:
                logger.warning(f"Unreadable LocationInfo entry {raw!r}: {ex}")
                continue
            own = player == self.slot
            if loc_id in self.missing_locations or loc_id in self.checked_locations:
                self._loc_items[loc_id] = (item_id, player)
            text = sent_check_text(name, owner, flags, own)
            if self.game_ctx.sent_texts.get(loc_id) != text:
                self.game_ctx.sent_texts[loc_id] = text
                added += 1
            if own:
                self.game_ctx.sent_own_items[loc_id] = item_id
        if added:
            try:
                write_aom_state(self.game_ctx)
            except Exception as ex:
                logger.warning(f"Failed to rewrite aom_state.xs after LocationInfo: {ex}")
            _update_atlantis_ui(self)

    def _on_connected(self, args: dict) -> None:
        slot_data = args.get("slot_data", {})
        # Kept verbatim for /logs (slot_data.json in the debug bundle).
        self._raw_slot_data = dict(slot_data)
        self.game_ctx.user_folder = _heal_user_folder(self.game_ctx.user_folder)

        # Populate cache identity fields FIRST — cache_folder is derived from these,
        # and all disk state (sent_checks, shop state, trap state) is loaded from it.
        # Using server + seed_name + slot_name + world_id as the cache key guarantees
        # each unique session gets its own subdirectory with no cross-contamination.
        self.game_ctx.ap_server  = getattr(self, "server_address", "") or ""
        self.game_ctx.ap_slot    = getattr(self, "auth",           "") or ""
        self.game_ctx.world_id   = int(slot_data.get("world_id", 0))
        # ap_seed is set by the RoomInfo handler (on_package) before Connected fires;
        # do not overwrite it here — getattr(self, "seed_name") may return "" on
        # some AP versions and would clobber the correctly captured value.

        # Clear all in-memory game state before applying the new session.
        # Without this, received_items from the previous connection persist in
        # memory and get written into aom_state.xs before the new ReceivedItems
        # packet arrives, causing the new slot to start with the old slot's items.
        self.game_ctx.received_items      = []
        self.game_ctx.received_senders    = []
        self.game_ctx.received_flags      = {}
        self.game_ctx.slot              = int(self.slot) if self.slot is not None else -1
        self.game_ctx.player_names        = {int(k): str(v) for k, v in self.player_names.items()}
        self.game_ctx.sent_checks          = set()
        self.game_ctx.server_known_checks  = set()
        self._loc_items                    = {}
        self.game_ctx.locked_warning_campaigns = set()
        self.game_ctx.locked_warning_scenarios = set()
        self.game_ctx.trap_queue           = []
        self.game_ctx.trap_ack_nonce       = 0
        self.game_ctx.purchased_slots      = set()
        self.game_ctx.live_victory_seen    = False
        self.game_ctx.sent_texts           = {}
        self.game_ctx.sent_own_items       = {}

        server_checks = set(args.get("checked_locations", []))

        # Goal provenance, half one: did the server already know the goal
        # location was checked before this connect?  That is the only proof a
        # goal earned in an earlier session really happened, and it survives a
        # cache purge, a client reinstall and a move to another machine.
        from .GameClient import GOAL_VICTORY_LOCATION_ID
        self._goal_location_server_checked = GOAL_VICTORY_LOCATION_ID in server_checks

        # Load persisted state for this session from disk.
        # Because cache_folder is uniquely scoped to server/seed/slot/world_id,
        # a new world always resolves to an empty (non-existent) directory,
        # so stale checks from previous sessions can never load here.
        from .GameClient import (load_sent_checks, load_shop_state,
                                  load_trap_state, load_or_create_session_id)
        # save_sent_checks removed from import — only called from inside GameClient itself.
        # Resolve which replay-session of this generation we belong to. Must
        # happen before any load_* call: cache_folder depends on session_id.
        try:
            from .. import aomWorld
            logger.info(f"AoMR apworld version: {aomWorld.apworld_version}")
        except Exception:
            logger.info("AoMR apworld version: unknown (pre-1.3.7 build)")

        load_or_create_session_id(self.game_ctx)
        load_sent_checks(self.game_ctx)
        load_shop_state(self.game_ctx)
        load_trap_state(self.game_ctx)

        # Drain AP_CHECK lines already flushed to the AI output log BEFORE the
        # truncation later in this handler destroys them.  The game flushes the
        # Player-12 echo buffer while the client may be down or reconnecting
        # (auto-reconnect also re-runs this handler), so checks fired mid-mission
        # — relics especially — can be sitting in the log unread.  Only ids
        # that belong to this slot's generated pool and aren't already tracked
        # are recovered, so stale lines from a different seed can never replay.
        try:
            # The whole pool, not just missing_locations: a Victory another
            # player's collect already checked still has to land in
            # sent_checks when you really beat it, or beat-X never counts it.
            pool_locs = set(args.get("missing_locations", [])) | server_checks
            drained = self._drain_ai_log_checks(pool_locs)
            if drained:
                from .GameClient import save_sent_checks
                self.game_ctx.sent_checks |= drained
                save_sent_checks(self.game_ctx)
                logger.info(
                    f"Recovered {len(drained)} check{'' if len(drained) == 1 else 's'} "
                    f"from the AI output log: {sorted(drained)}"
                )
        except Exception as ex:
            logger.warning(f"Failed to drain AI output log before truncation: {ex}")

        # If we have locally-tracked checks that the server doesn't know about,
        # the send_msgs call failed previously (transient disconnect, client
        # restart, etc.). Resend them now before updating from the server's list.
        unconfirmed = self.game_ctx.sent_checks - server_checks
        if unconfirmed:
            logger.warning(
                f"Resending {len(unconfirmed)} location{'' if len(unconfirmed) == 1 else 's'} "
                f"the server hasn't acknowledged: {sorted(unconfirmed)}"
            )
            asyncio.create_task(
                self.send_msgs([{"cmd": "LocationChecks", "locations": list(unconfirmed)}])
            )

        # Victory Bonus and check bonus checks ride on their check: send any the
        # server still lacks for a check you made.  A check emptied by another
        # player's collect is server-known but not made, so it owes nothing.
        from ..locations.Locations import VICTORY_LOCATIONS, VICTORY_BONUS_IDS, CHECK_BONUS_IDS
        _missing = set(args.get("missing_locations", []))
        _won = self.game_ctx.sent_checks
        _owed_bonus = [
            lid for scen, vic in VICTORY_LOCATIONS.items() if vic.id in _won
            for lid in VICTORY_BONUS_IDS.get(scen, ()) if lid in _missing
        ] + [
            lid for parent in _won
            for lid in CHECK_BONUS_IDS.get(parent, ()) if lid in _missing
        ]
        if _owed_bonus:
            asyncio.create_task(
                self.send_msgs([{"cmd": "LocationChecks", "locations": _owed_bonus}])
            )

        # Store server's confirmed checks in a separate set used only for
        # in-memory deduplication. Never merged into sent_checks (which is
        # persisted) — keeping them separate ensures server-known checks are
        # never written to the local cache and cannot contaminate future sessions.
        self.game_ctx.server_known_checks = server_checks

        # Cache slot_data for UI and game state file
        final_mode  = slot_data.get("final_mode", -1)
        x_scenarios = slot_data.get("x_scenarios", 0)
        self._final_mode_value = final_mode
        self._x_scenarios_threshold = int(x_scenarios) if final_mode == 0 else None
        self.game_ctx.final_mode = final_mode
        self.game_ctx.x_scenarios_threshold = int(x_scenarios)
        self.game_ctx.random_major_gods = bool(slot_data.get("random_major_gods", False))
        raw_gods = slot_data.get("god_assignments", {})
        self.game_ctx.god_assignments = {int(k): int(v) for k, v in raw_gods.items()} if raw_gods else {}
        self.game_ctx.trap_percentage = int(slot_data.get("trap_percentage", 0))
        self.game_ctx.death_link_on = bool(slot_data.get("death_link", False))
        self.game_ctx.restart_sends_death_link = bool(slot_data.get("restart_sends_death_link", True))
        self.game_ctx.tc_loss_sends_death_link = bool(slot_data.get("lose_town_center_sends_death_link", True))
        self.game_ctx.death_link_lose_units = int(slot_data.get("lose_x_villagers_sends_death_link", 0))
        self.game_ctx.death_link_traps = [int(t) for t in slot_data.get("death_link_traps", [])]
        if "trap_link_traps" in slot_data:
            self.game_ctx.trap_link_traps = [int(t) for t in slot_data["trap_link_traps"]]
        else:
            from .. import _DEATH_LINK_TRAPS
            from ..items.Items import aomItemData, Trap as _Trap
            harsh = {it.type.trap_type for it in aomItemData
                     if isinstance(it.type, _Trap) and it.item_name in _DEATH_LINK_TRAPS}
            enabled = self.game_ctx.death_link_traps
            self.game_ctx.death_link_traps = [t for t in enabled if t in harsh]
            self.game_ctx.trap_link_traps = [t for t in enabled if t not in harsh]
        Utils.async_start(self.update_death_link(self.game_ctx.death_link_on))
        self.game_ctx.trap_link_on = bool(slot_data.get("trap_link", False))
        Utils.async_start(self.update_trap_link(self.game_ctx.trap_link_on))
        self.game_ctx.points_scale = float(slot_data.get("points_scale", 1.0))
        self.game_ctx.points_caps = {int(n): float(c) for n, c in
                                     slot_data.get("points_caps", {}).items()}
        self.game_ctx.individual_location_logic = bool(slot_data.get("individual_location_logic", False))
        self.game_ctx.wonder_route = bool(slot_data.get("wonder_route", False))
        if self.game_ctx.wonder_route:
            logger.info(
                "Wonder Route seed: A Place in My Dreams (scenario 32) needs 5 Progressive Wonders. "
                "With them you can build the Wonder in any age, so the Mythic Age isn't guaranteed this seed."
            )
        raw_minor = slot_data.get("minor_god_assignments", {})
        self.game_ctx.minor_god_assignments = (
            {int(k): v for k, v in raw_minor.items()} if raw_minor else {}
        )
        raw_full = slot_data.get("minor_god_full", {})
        self.game_ctx.minor_god_full = (
            {int(k): {int(t): v for t, v in tiers.items()} for k, tiers in raw_full.items()}
            if raw_full else {}
        )
        # Seeds generated before the fix lack scenario 6's Heroic minor god.
        try:
            from .. import _fill_missing_floor_minor_gods
            _fill_missing_floor_minor_gods(self.game_ctx.minor_god_full, self.game_ctx.god_assignments)
        except ImportError:
            pass
        raw_forbids = slot_data.get("archaic_forbids", {})
        self.game_ctx.archaic_forbids = (
            {int(k): v for k, v in raw_forbids.items()} if raw_forbids else {}
        )
        raw_gp = slot_data.get("god_power_assignments", {})
        self.game_ctx.god_power_assignments = (
            {int(k): list(v) for k, v in raw_gp.items()} if raw_gp else {}
        )
        try:
            from .. import _replace_banned_god_powers
            _replace_banned_god_powers(self.game_ctx.god_power_assignments, self.game_ctx.ap_seed)
        except ImportError:
            pass
        self.game_ctx.gem_shop_enabled      = bool(slot_data.get("gem_shop", True))
        self.game_ctx.known_gem_victories   = {int(x) for x in slot_data.get("known_gem_victories", [])}
        self.game_ctx.relicsanity_enabled   = bool(slot_data.get("relicsanity", False))
        self.game_ctx.optional_objectives_enabled = bool(slot_data.get("optional_objectives", False))
        self.game_ctx.wins_to_open_shop     = int(slot_data.get("wins_to_open_shop", 4))
        self._excluded_civs: frozenset[str] = frozenset(slot_data.get("excluded_civs", []))
        self._item_pool_counts: dict[int, int] = {
            int(k): int(v) for k, v in slot_data.get("item_pool_counts", {}).items()}
        self._disabled_campaign_ids: set[int] = set(slot_data.get("disabled_campaigns", []))
        # New slot context — drop the GUI's build-once tab skeletons so the
        # Scenarios/Relics/Civs/Gem Shop tabs rebuild from THIS slot's data
        # instead of whatever slot this process connected to first.
        if getattr(self, "ui", None) and hasattr(self.ui, "reset_slot_views"):
            try:
                self.ui.reset_slot_views()
            except Exception as ex:
                logger.warning(f"Failed to reset GUI slot views: {ex}")
        self.game_ctx.shop_obelisk_assignments = slot_data.get("shop_obelisk_assignments", {})
        self.game_ctx.shop_item_details     = {int(k): v for k, v in slot_data.get("shop_item_details", {}).items()}
        self.game_ctx.shop_hint_config      = slot_data.get("shop_hint_config", {})
        # Shop E (gem sink) — list of 4 decks, each a list of card-info dicts.
        # Empty/missing when the budget gate kept E off, or for legacy slots.
        self.game_ctx.shop_e_enabled       = bool(slot_data.get("shop_e_enabled", False))
        self.game_ctx.shop_e_decks         = slot_data.get("shop_e_decks", []) or []

        # Scenario unlock items: per-scenario Scenario Keys (max==1) or Key
        # Rings (max>=2).  See aom/__init__.py::_generate_keyring_assignments.
        self.game_ctx.max_keys_on_keyrings = int(slot_data.get("max_keys_on_keyrings", 0))
        raw_s2k = slot_data.get("scenario_to_key_id", {})
        self.game_ctx.scenario_to_key_id = (
            {int(k): int(v) for k, v in raw_s2k.items()} if raw_s2k else {}
        )
        raw_s2r = slot_data.get("scenario_to_ring_item_id", {})
        self.game_ctx.scenario_to_ring_item_id = (
            {int(k): int(v) for k, v in raw_s2r.items()} if raw_s2r else {}
        )
        raw_r2s = slot_data.get("ring_item_id_to_scenarios", {})
        self.game_ctx.ring_item_id_to_scenarios = (
            {int(k): [int(x) for x in v] for k, v in raw_r2s.items()} if raw_r2s else {}
        )
        self.game_ctx.excluded_scenarios = {int(x) for x in slot_data.get("excluded_scenarios", [])}
        raw_rdn = slot_data.get("ring_display_names", {})
        self.game_ctx.ring_display_names = (
            {int(k): str(v) for k, v in raw_rdn.items()} if raw_rdn else {}
        )
        _starter_ring = slot_data.get("starter_ring_item_id", None)
        self.game_ctx.starter_ring_item_id = int(_starter_ring) if _starter_ring else 0
        _raw_ssk = slot_data.get("starter_scenario_key_ids", [])
        self.game_ctx.starter_scenario_key_ids = (
            [int(x) for x in _raw_ssk] if _raw_ssk else []
        )
        raw_kdl = slot_data.get("scenario_to_key_delivery_loc_id", {})
        self.game_ctx.scenario_to_key_delivery_loc_id = (
            {int(k): int(v) for k, v in raw_kdl.items()} if raw_kdl else {}
        )
        # Convenience: ApClient-local mirrors (used by the UI refresh loop).
        self._max_keys_on_keyrings = self.game_ctx.max_keys_on_keyrings
        self._scenario_to_key_id   = self.game_ctx.scenario_to_key_id
        from ..locations.Locations import SHOP_SLOT_ORDER
        _removed_slots = set(slot_data.get("removed_shop_slots", []))
        # Older seeds carry no shop_slot_order; their item buttons are exactly
        # the ones with an obelisk assignment (SHOP_SLOT_ORDER has since grown
        # extra item slots they never used).
        self.game_ctx.shop_slot_order       = slot_data.get("shop_slot_order") or [
            s for s in SHOP_SLOT_ORDER
            if s not in _removed_slots
            and ("_ITEM_" not in s or s in self.game_ctx.shop_obelisk_assignments)
        ]
        _update_atlantis_ui(self)
        self._install_user_folder_files()
        from .GameClient import write_campaign_status
        if not self.game_ctx.local_mod_dirs:
            logger.info(
                "Until AoM restarts, items that arrive during a mission take effect only after you restart that "
                "mission, and in-mission 'new items received' notices and campaign-screen 'not in this seed' labels "
                "are off. The client sets up the Archipelago mod for these the next time AoM is closed."
            )
        self.game_ctx.slot_locations = (set(args.get("missing_locations", []))
                                        | set(args.get("checked_locations", [])))
        write_campaign_status(self.game_ctx)
        mods_local = _resolve_mods_local_dir(self.game_ctx.user_folder)
        generate_ap_ai_xs(self.game_ctx, mods_local)
        from .GameClient import write_aom_state
        write_aom_state(self.game_ctx)
        # Hint-free scout of every unchecked location, so the check toast can
        # say what was sent and to whom (answered by _on_location_info).
        missing = sorted(args.get("missing_locations", []))
        if missing:
            asyncio.create_task(
                self.send_msgs([{"cmd": "LocationScouts", "locations": missing, "create_as_hint": 0}])
            )
        # Every player's goal status, so locations holding items for someone
        # already done grey out in the Scenarios tab (answered via stored_data).
        self.set_notify(*(f"_read_client_status_{self.team}_{s}"
                          for s, info in self.slot_info.items() if info.type == SlotType.player))

        # Start each connection with a fresh AI output log so AP_CHECK lines
        # from previous worlds cannot be replayed into the new session.
        # v0.3.3 previously relied on a byte offset into the existing log,
        # which could still cause current-session checks to be missed if the
        # offset/session state became misaligned. Truncating here lets the
        # runtime parser read the recreated log from byte 0.
        # Only truncate an EXISTING log. On case-sensitive filesystems (Linux),
        # creating the file ourselves at a literal-cased path the game doesn't
        # use would leave us tailing a phantom empty log forever. If it does not
        # exist yet, leave it — the game (Proton/Wine) creates it, and the
        # case-insensitive resolver in ai_output_file finds the real file later.
        log_file = self.game_ctx.ai_output_file
        if log_file.exists():
            try:
                log_file.write_bytes(b"")
                logger.info(f"Cleared AI output log for new session: {log_file}")
            except Exception as ex:
                logger.warning(f"Failed to clear AI output log {log_file}: {ex}")
        else:
            logger.info(f"AI output log not present yet; will read it once the game creates it: {log_file}")

        # After truncating the log, always parse from the beginning of the new
        # session output.
        self.game_ctx.log_start_offset = 0
        self._start_game_loop()
        if self._mod_copy_task is None or self._mod_copy_task.done():
            self._mod_copy_task = asyncio.create_task(self._watch_mod_copy(), name="AoMRModCopy")

        # Auto-launch the game after the first successful slot connect — the
        # intended play order is connect first, then start AoM so it picks up
        # the freshly written state/trigger files. Skipped when the game is
        # already running.
        if not self._auto_launched:
            self._auto_launched = True
            if not _load_auto_launch():
                logger.info("Auto-launch is off — start AoM: Retold yourself. /auto_launch on turns it back on.")
            elif _is_aomr_running():
                logger.info("AoM: Retold is already running — skipping auto-launch.")
            elif _launch_aomr_via_steam():
                logger.info("Launching AoM: Retold via Steam...")

    def _drain_ai_log_checks(self, valid_pool: set) -> set:
        """Parse the current AI output log for AP_CHECK ids that belong to
        `valid_pool` (this slot's locations) and aren't already tracked
        locally.  Read-only; the caller decides what to do with the
        result.  Uses the same UTF-16-LE decode as read_new_checks.

        The log lives outside the per-session cache and is only truncated on
        connect, so a previous playthrough of a DIFFERENT generation can leave
        AP_CHECK lines in it.  `valid_pool` is no defence there: location ids
        are fixed per game, so on a fresh slot every stale id is "missing" and
        would replay — including the final Victory location, which instantly
        goals the new slot.  So only ids echoed after an AP_XS_BUILD stamp
        that THIS session wrote are recovered; a log from another seed (or a
        first-ever connect, which has nothing to recover) yields nothing."""
        import re
        if not valid_pool:
            return set()
        from .GameClient import load_xs_build_stamps
        known_stamps = load_xs_build_stamps(self.game_ctx)
        if not known_stamps:
            return set()
        log_file = self.game_ctx.ai_output_file
        if not log_file.exists():
            return set()
        try:
            file_bytes = log_file.read_bytes()
        except OSError:
            return set()
        if not file_bytes:
            return set()
        if len(file_bytes) % 2 != 0:
            file_bytes = file_bytes[:-1]
        content = file_bytes.decode("utf-16-le", errors="ignore")
        found: set = set()
        trusted = False
        for match in re.finditer(r"AP_XS_BUILD:(\S+)|AP_CHECK:(\d+)", content):
            stamp, loc = match.group(1), match.group(2)
            if stamp is not None:
                trusted = stamp in known_stamps
            elif trusted:
                found.add(int(loc))
        return {
            loc_id for loc_id in found
            if loc_id in valid_pool
            and loc_id not in self.game_ctx.sent_checks
        }

    def _report_goal_if_earned(self) -> bool:
        """Send CLIENT_GOAL only when the Victory item can be traced to the
        player actually winning FotT 32.

        Receiving the item is not proof on its own: the connect-time
        ReceivedItems packet replays the whole inventory, so any path that puts
        the goal location into sent_checks -- a recovered log line, a resent
        cache, an admin grant -- would otherwise goal the slot instantly and
        unrecoverably.  A real win leaves exactly one of two traces:

          * the running game echoed the goal check this session, or
          * the server already had the goal location checked at connect.

        Anything else is refused.  Returns True if the goal was reported."""
        if self.game_ctx.live_victory_seen or self._goal_location_server_checked:
            Utils.async_start(
                self.send_msgs([{"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}])
            )
            return True
        logger.warning(
            "Archipelago: received the Victory item, but this client never saw you "
            "beat 'A Place in My Dreams' and the server has no record of that check. "
            "NOT reporting the goal -- doing so would end the seed. If you really did "
            "just win, disconnect and reconnect once the Victory check has been sent."
        )
        return False

    def _handle_received_items(self, args: dict) -> None:
        index: int = args.get("index", 0)
        items: list[NetworkItem] = args["items"]
        item_ids = []
        item_senders = []
        for network_item in items:
            item_id = network_item.item
            from ..items.Items import ID_TO_ITEM
            item_data = ID_TO_ITEM.get(item_id)
            if item_data is None:
                logger.warning(f"Unknown item ID received: {item_id}")
                continue
            if item_data.item_name == "Victory":
                self._report_goal_if_earned()
            item_ids.append(item_id)
            item_senders.append(int(network_item.player))
            self.game_ctx.received_flags[item_id] = int(network_item.flags)

        # Key Ring handling.  Announce (index > 0 only, avoids login spam):
        # log which scenarios a freshly arrived ring unlocks.  Legacy fan-out
        # (runs on EVERY index, including the connect-time index==0 batch):
        # seeds from older apworld versions carry `Key for ...` virtual
        # locations that must be checked when their ring arrives.  Running on
        # index==0 heals rings that arrived while the client was offline and
        # the precollected starter ring, whose checks were previously stuck
        # forever.  New seeds ship an empty scenario_to_key_delivery_loc_id
        # map, so the fan-out is a no-op there.  Dedupe vs checked_locations
        # keeps the connect-time sweep idempotent.
        ring_id_to_scenarios = getattr(
            self.game_ctx, "ring_item_id_to_scenarios", {}
        ) or {}
        if ring_id_to_scenarios:
            scenario_to_kd = getattr(
                self.game_ctx, "scenario_to_key_delivery_loc_id", {}
            ) or {}
            _ring_names = getattr(self.game_ctx, "ring_display_names", {}) or {}
            _sid_to_display: dict[int, str] = {}
            if index > 0:
                from ..locations.Scenarios import aomScenarioData as _ScenAnn
                _sid_to_display = {
                    s.global_number: s.display_name for s in _ScenAnn
                }
            _kd_locs: list[int] = []
            for _rid in item_ids:
                _sids = ring_id_to_scenarios.get(_rid)
                if not _sids:
                    continue
                if index > 0:
                    _ring_label = _ring_names.get(_rid, f"Scenario Key Ring ({_rid})")
                    _scen_list = ", ".join(
                        _sid_to_display.get(_sid, str(_sid)) for _sid in _sids
                    )
                    logger.info(f"{_ring_label} unlocks: {_scen_list}")
                for _sid in _sids:
                    _kd = scenario_to_kd.get(_sid)
                    if _kd is not None and _kd not in self.checked_locations:
                        _kd_locs.append(_kd)
            if _kd_locs:
                Utils.async_start(
                    self.send_msgs([{"cmd": "LocationChecks", "locations": _kd_locs}])
                )

        # Progressive Wonder notification — when a copy arrives, count the new
        # total and emit a chat line describing the cumulative state.  Tiered
        # wording so the line always reflects the strictly-best perks active.
        # Skipped on connect-time resend (index == 0) to avoid spam.
        PROGRESSIVE_WONDER_ID = 5104
        if index > 0 and PROGRESSIVE_WONDER_ID in item_ids:
            _new_count = self.game_ctx.received_items.count(PROGRESSIVE_WONDER_ID) + \
                         sum(1 for _i in item_ids if _i == PROGRESSIVE_WONDER_ID)
            _new_count = min(_new_count, 6)
            # Build cumulative wording reflecting the strictly-best perks active.
            # Tier scheme:
            #   1 build in Mythic age | 2 -20% cost | 3 +35% build speed
            #   4 build anywhere      | 5 any age   | 6 -40% cost (extra 20%)
            # The placement phrase combines WHERE (anywhere from tier 4) and
            # WHEN (any age from tier 5) — "anywhere" never replaces "any age".
            _perks: list[str] = []
            if _new_count >= 5:
                _perks.append("Wonders can be built anywhere in any age")
            elif _new_count >= 4:
                _perks.append("Wonders can be built anywhere in the Mythic Age")
            elif _new_count >= 1:
                _perks.append("Wonders can be built in the Mythic Age")
            if _new_count >= 6:
                _perks.append("Wonders cost 40% less")
            elif _new_count >= 2:
                _perks.append("Wonders cost 20% less")
            if _new_count >= 3:
                _perks.append("Wonders build 35% faster")
            _summary = ", ".join(_perks) if _perks else "(no perks yet)"
            logger.info(
                f"{_new_count} Wonder Item{'s' if _new_count != 1 else ''}: {_summary}"
            )

        # Progressive Shop Info upgrades never broadcast hints — hints are only
        # provided by explicitly buying a hint from the shop (see the "hint"
        # branch in _resolve_shop_signal).
        if index == 0:
            on_items_received(self.game_ctx, item_ids, item_senders)
        else:
            combined = self.game_ctx.received_items + item_ids
            known = self.game_ctx.received_senders
            if len(known) != len(self.game_ctx.received_items):
                known = [-1] * len(self.game_ctx.received_items)
            on_items_received(self.game_ctx, combined, known + item_senders)

        # Queue newly received traps — only for incremental updates (index > 0).
        # On full resend (index == 0), load_trap_state already holds the correct
        # persisted queue; adding everything again would inflate it.
        if index > 0:
            from ..items.Items import Trap as _Trap, ID_TO_ITEM
            from .GameClient import save_trap_state, write_aom_state
            new_traps = []
            for _item_id in item_ids:
                _item_data = ID_TO_ITEM.get(_item_id)
                if _item_data is not None and isinstance(_item_data.type, _Trap):
                    new_traps.append(_item_data.type.trap_type)
            if new_traps:
                self.game_ctx.trap_queue.extend(new_traps)
                self.send_trap_links(new_traps)
                save_trap_state(self.game_ctx)
                write_aom_state(self.game_ctx)
                logger.debug(f"Traps queued: {new_traps} (total: {len(self.game_ctx.trap_queue)})")

        _update_atlantis_ui(self)

    def send_mission_hints(self, missions_range: tuple) -> None:
        """
        Scout all unchecked, unhinted locations in a random set of unbeaten
        scenarios, skipping scenarios with nothing left to hint.
        missions_range: (min, max) number of missions to hint.

        Candidate missions are drawn from the entire scenario table
        (`aomScenarioData`) filtered to this player's pool, so every campaign —
        FotT, New Atlantis, Golden Gift, and any future campaign (e.g. Chinese)
        added to `aomScenarioData` / `SCENARIO_TO_LOCATIONS` — is automatically
        eligible.  No campaign or scenario-number range is hardcoded here.
        """
        import random
        from ..locations.Locations import aomLocationData, aomLocationType
        from .GameClient import VICTORY_LOCATION_IDS

        # Find scenarios that haven't been beaten and have unchecked locations
        from ..locations.Scenarios import aomScenarioData
        from ..locations.Locations import SCENARIO_TO_LOCATIONS

        # Restrict to locations that actually exist in this player's pool.
        # Disabled campaigns (e.g., FotT scenarios when the player has them
        # off) are absent from missing_locations; scouting their IDs causes
        # the server to drop the connection.
        valid_loc_ids = self.missing_locations | self.checked_locations

        # The server's hint list lags a purchase by a round trip, so hints
        # requested this session count too (two buttons bought back to back).
        slot_key = (self.game_ctx.ap_seed, self.slot)
        requested = self._requested_hints.setdefault(slot_key, set())
        hinted = requested | set(_own_location_hints(self))

        unbeaten = []
        for scenario in aomScenarioData:
            vic_loc = next((l for l in SCENARIO_TO_LOCATIONS.get(scenario, [])
                            if l.type == aomLocationType.VICTORY), None)
            if vic_loc is None or vic_loc.id not in valid_loc_ids:
                continue
            if vic_loc.id not in self.game_ctx.sent_checks:
                # Find unhinted objective + relic locations for this scenario,
                # filtered to those present in the player's pool.  Relic ids are
                # only in valid_loc_ids when relicsanity is on, so they're
                # naturally excluded otherwise.
                unchecked = [l.id for l in SCENARIO_TO_LOCATIONS.get(scenario, [])
                             if l.type in (aomLocationType.OBJECTIVE, aomLocationType.RELIC, aomLocationType.OPTIONAL_OBJECTIVE)
                             and l.id in valid_loc_ids
                             and l.id not in hinted
                             and l.id not in self.game_ctx.server_known_checks
                             and l.id not in self.game_ctx.sent_checks]
                if unchecked:
                    unbeaten.append((scenario.global_number, unchecked))

        if not unbeaten:
            logger.info("Every unbeaten mission is already hinted.")
            return

        count    = random.randint(missions_range[0], missions_range[1])
        chosen   = random.sample(unbeaten, min(count, len(unbeaten)))
        hint_ids = [loc_id for _, locs in chosen for loc_id in locs]

        if not hint_ids:
            return
        requested.update(hint_ids)

        async def _do_scout(ids: list[int], mission_nums: list[int]) -> None:
            try:
                await self.send_msgs([{
                    "cmd": "LocationScouts",
                    "locations": ids,
                    "create_as_hint": 2,
                }])
                logger.info(
                    f"Hinted {len(ids)} location{'' if len(ids) == 1 else 's'} across "
                    f"mission{'' if len(mission_nums) == 1 else 's'} "
                    f"{', '.join(str(m) for m in mission_nums)}"
                )
            except Exception as ex:
                requested.difference_update(ids)
                logger.error(f"Failed to send hint LocationScouts: {ex}")

        mission_nums = [n for n, _ in chosen]
        asyncio.ensure_future(_do_scout(hint_ids, mission_nums))

    async def on_location_received(self, location_id: int) -> None:
        from ..locations.Locations import (aomLocationData, aomLocationType, VICTORY_BONUS_IDS,
                                           CHECK_BONUS_IDS)

        # Look up this location to determine its type
        loc_data = next((l for l in aomLocationData if l.id == location_id), None)

        pool = set(self.missing_locations) | set(self.checked_locations)
        locations_to_send = [location_id]
        locations_to_send.extend(lid for lid in CHECK_BONUS_IDS.get(location_id, ()) if lid in pool)

        if loc_data is not None and loc_data.type == aomLocationType.VICTORY:
            # When a Victory check fires, also send the paired Completion check.
            # Completion locations have local_id=1 (victory=0), so completion_id
            # is always victory_id + 1. This grants the FOTT_N Complete event
            # item in the player's AP state, which is required for:
            #   - beat_70_percent_of_missions final section completion-count gate
            #   - always_open / atlantis_key final section tracking
            completion_id = location_id + 1
            locations_to_send.append(completion_id)
            locations_to_send.extend(lid for lid in VICTORY_BONUS_IDS.get(loc_data.scenario, ())
                                     if lid in pool)

            # Print progress and update UI after a scenario victory
            if loc_data.scenario.global_number <= 30:
                progress = _format_progress(self)
                if progress:
                    logger.info(f"[AoMR] {progress}")
                _update_atlantis_ui(self)

        await self.send_msgs([{"cmd": "LocationChecks", "locations": locations_to_send}])

    async def update_trap_link(self, on: bool) -> None:
        old_tags = self.tags.copy()
        if on:
            self.tags.add("TrapLink")
        else:
            self.tags -= {"TrapLink"}
        if old_tags != self.tags and self.server and not self.server.socket.closed:
            await self.send_msgs([{"cmd": "ConnectUpdate", "tags": self.tags}])

    def _on_trap_link(self, data: dict) -> None:
        """Another game's trap: cast the AoM trap picked for its name."""
        if not self.game_ctx.trap_link_on:
            return
        source = data.get("source", "")
        if source == self.player_names.get(self.slot) and data.get("time") in self._trap_link_sent:
            return
        name = str(data.get("trap_name", ""))
        from ..items.TrapLink import TRAP_LINK_RECEIVE
        from ..items.Items import aomItemData, Trap as _Trap
        aom_trap = TRAP_LINK_RECEIVE.get(name.strip().lower())
        trap_type = 0
        if aom_trap is None:
            aom_trap = "Random trap"
        if aom_trap != "Random trap":
            item = next((it for it in aomItemData if it.item_name == f"Trap: {aom_trap}"), None)
            if item is not None and isinstance(item.type, _Trap):
                trap_type = item.type.trap_type
            if (trap_type not in self.game_ctx.death_link_traps
                    and trap_type not in self.game_ctx.trap_link_traps):
                aom_trap = "Random trap"
                trap_type = 0
        logger.info(f"Trap Link: {source} sent {name} -> {aom_trap}. "
                    f"If you're in a mission, it strikes you now.")
        on_trap_link_received(self.game_ctx, trap_type)

    def send_trap_links(self, trap_types: list) -> None:
        if not self.game_ctx.trap_link_on or not trap_types:
            return
        import time as _time
        from ..items.TrapLink import TRAP_LINK_SEND
        from ..items.Items import aomItemData, Trap as _Trap
        by_type = {it.type.trap_type: it.item_name.removeprefix("Trap: ")
                   for it in aomItemData if isinstance(it.type, _Trap)}
        source = self.player_names.get(self.slot) or self.auth or "Age of Mythology"
        msgs = []
        for trap_type in trap_types:
            name = TRAP_LINK_SEND.get(by_type.get(trap_type, ""))
            if not name:
                continue
            stamp = _time.time()
            self._trap_link_sent.add(stamp)
            msgs.append({"cmd": "Bounce", "tags": ["TrapLink"],
                         "data": {"time": stamp, "source": source, "trap_name": name}})
        if msgs:
            Utils.async_start(self.send_msgs(msgs))

    def on_deathlink(self, data: dict) -> None:
        super().on_deathlink(data)
        if not self.game_ctx.death_link_on:
            return
        if on_death_link_received(self.game_ctx):
            logger.info("Death Link: if you're in a mission, a random god power strikes you now.")
        else:
            logger.info("Death Link received less than a minute after the last one; ignored.")

    async def on_locations_received_batch(self, location_ids: list[int]) -> None:
        """Send a batch of LocationChecks in a single message.

        Expands VICTORY locations to also include their paired completion id.
        Used for shop purchases that yield multiple item locations at once,
        avoiding rapid-fire individual LocationChecks messages that have caused
        server disconnects.
        """
        from ..locations.Locations import (aomLocationData, aomLocationType, VICTORY_BONUS_IDS,
                                           CHECK_BONUS_IDS)

        locations_to_send: list[int] = []
        for loc_id in location_ids:
            locations_to_send.append(loc_id)
            locations_to_send.extend(CHECK_BONUS_IDS.get(loc_id, ()))
            loc_data = next((l for l in aomLocationData if l.id == loc_id), None)
            if loc_data is not None and loc_data.type == aomLocationType.VICTORY:
                locations_to_send.append(loc_id + 1)
                locations_to_send.extend(VICTORY_BONUS_IDS.get(loc_data.scenario, ()))
                if loc_data.scenario.global_number <= 30:
                    progress = _format_progress(self)
                    if progress:
                        logger.info(f"[AoMR] {progress}")
                    _update_atlantis_ui(self)

        # Only send locations that exist in this slot's generated pool.  The
        # in-game triggers emit AP_CHECK unconditionally (relic and optional-
        # objective bands included), so the pool filter lives here: ids for
        # features this slot didn't generate are dropped instead of being
        # sent to the server as unknown locations.
        pool = set(self.missing_locations) | set(self.checked_locations)
        if pool:
            dropped = [lid for lid in locations_to_send if lid not in pool]
            if dropped:
                logger.debug(f"Dropping {len(dropped)} check id(s) not in this slot's pool: {sorted(dropped)}")
            locations_to_send = [lid for lid in locations_to_send if lid in pool]

        if not locations_to_send:
            return
        await self.send_msgs([{"cmd": "LocationChecks", "locations": locations_to_send}])

    def _start_game_loop(self) -> None:
        if self._game_loop_task is None or self._game_loop_task.done():
            self._game_loop_task = asyncio.create_task(
                game_loop(self.game_ctx), name="AoMRGameLoop"
            )
            logger.info("AoMR game loop started.")

    def _install_user_folder_files(self) -> None:
        folder = self.game_ctx.user_folder
        _install_trigger_files(folder)
        # Ensure user.cfg has the required lines for AI echo to function
        _ensure_user_cfg(folder)
        _remove_ap_ai_from_install_dirs()
        _sync_mod_mirror(folder)
        for problem in _mod_version_problems(folder):
            logger.warning(f"Archipelago: {problem}")
        self._refresh_local_mod_dirs()

    def _heal_user_folder_now(self) -> None:
        """AoM started from another account folder than the client uses: switch
        to it mid-session and install this session's files there."""
        old = self.game_ctx.user_folder
        new = _heal_user_folder(old)
        if new == old:
            return
        self.game_ctx.user_folder = new
        if self.game_ctx.slot < 0:
            return
        from .GameClient import write_aom_state, write_campaign_status
        self._install_user_folder_files()
        write_campaign_status(self.game_ctx)
        generate_ap_ai_xs(self.game_ctx, _resolve_mods_local_dir(new))
        write_aom_state(self.game_ctx)
        logger.info("If a mission is open now, restart it so it loads the Archipelago files.")

    def _refresh_local_mod_dirs(self) -> None:
        from .GameClient import MAILBOX_SOUND_SUBDIR
        self.game_ctx.local_mod_dirs = _local_ap_mod_dirs(self.game_ctx.user_folder)
        self.game_ctx.mailbox_sound_dirs = [resolve_ci(d, *MAILBOX_SOUND_SUBDIR) for d in self.game_ctx.local_mod_dirs]
        self.game_ctx.mailbox_written = {}

    async def _watch_mod_copy(self) -> None:
        """Items reach a running mission only through the mods\\local copy, and
        _sync_mod_mirror can build or refresh it only while AoM is closed.  Runs
        it each time AoM closes, and once per session, while AoM sits in its
        menus with the copy missing or older than the subscribed mod, offers to
        restart AoM so the copy is brought up to date now.  No offer when the
        subscription changed during this AoM run: the game itself asks the
        player to close it after a mod install or update."""
        import time
        from .GameClient import write_campaign_status
        loop = asyncio.get_running_loop()
        was_running = None
        offered = False
        next_offer_check = 0.0
        source_at_launch = None
        launch_seen_at = None
        while self.game_ctx.running:
            await asyncio.sleep(5.0)
            running = await loop.run_in_executor(None, aomr_running)
            if running is None:
                continue
            if running and was_running is not True:
                launch_seen_at = time.time()
            if running and launch_seen_at is not None:
                # MythLog.txt is rewritten at launch: once it is newer than
                # the launch, it names the account folder AoM runs from.
                try:
                    fresh = _mythlog_path(Path(self.game_ctx.user_folder).parent).stat().st_mtime >= launch_seen_at - 10
                except OSError:
                    fresh = False
                if fresh:
                    launch_seen_at = None
                    self._heal_user_folder_now()
            user_folder = self.game_ctx.user_folder
            if running is False:
                if was_running is not False:
                    result = await loop.run_in_executor(None, _sync_mod_mirror, user_folder)
                    self._refresh_local_mod_dirs()
                    if self.game_ctx.local_mod_dirs:
                        write_campaign_status(self.game_ctx)
                    if result == "copied":
                        logger.info("From AoM's next start, items that arrive during a mission take effect "
                                    "right away.")
                    if self._aomr_restart_at is not None:
                        self._aomr_restart_at = None
                        if _launch_aomr_via_steam():
                            logger.info("Launching AoM: Retold via Steam...")
            elif was_running is not True:
                source_at_launch = await loop.run_in_executor(None, _mod_copy_source_signature, user_folder)
            elif self._aomr_restart_at is not None:
                waited = time.monotonic() - self._aomr_restart_at
                if waited > 180:
                    self._aomr_restart_at = None
                    logger.info("AoM did not close, so it was not restarted. The client updates the Archipelago "
                                "mod the next time AoM is closed.")
                elif waited > 60 and await loop.run_in_executor(None, _aomr_at_main_menu, user_folder):
                    await loop.run_in_executor(None, _close_aomr, True)
            elif not offered and _is_windows() and time.monotonic() >= next_offer_check:
                next_offer_check = time.monotonic() + 10
                pending = await loop.run_in_executor(None, _mod_copy_pending, user_folder)
                stale = not pending and await loop.run_in_executor(None, _mod_copy_stale, user_folder)
                if ((pending or stale)
                        and await loop.run_in_executor(None, _mod_copy_source_signature, user_folder) == source_at_launch
                        and await loop.run_in_executor(None, _aomr_at_main_menu, user_folder)):
                    offered = True
                    self._offer_aomr_restart(updated=stale)
            was_running = running

    def _offer_aomr_restart(self, updated: bool = False) -> None:
        if getattr(self, "ui", None) is not None and hasattr(self.ui, "show_aomr_restart_offer"):
            self.ui.show_aomr_restart_offer(self._restart_aomr, updated)
        else:
            logger.info("Quit AoM to the desktop and start it again so items that arrive during a mission take "
                        "effect right away: the client updates the Archipelago mod while AoM is closed.")

    def _restart_aomr(self) -> None:
        if not _aomr_at_main_menu(self.game_ctx.user_folder):
            logger.info("AoM is in a mission now, so it was not restarted. The client updates the Archipelago "
                        "mod the next time AoM is closed.")
            return
        import time
        self._aomr_restart_at = time.monotonic()
        _close_aomr()
        logger.info("Closing AoM: Retold to update the Archipelago mod; the client starts it again once it has closed.")


def main(
    connect: Optional[str] = None,
    password: Optional[str] = None,
    name: Optional[str] = None,
) -> None:
    """Entry point invoked by the Archipelago Launcher (see __init__.py
    `run_client`).  Sets up logging, prompts the user for the AoMR user
    folder if not already saved, then launches the async server loop and
    Tk UI.

    Args:
        connect:  optional initial AP server URI (skips the connect prompt)
        password: optional initial server password
        name:     optional initial slot name
    """
    Utils.init_logging("Age Of Mythology Retold Client")
    # Ring-buffer the log from the first line: /logs ships the tail even
    # when the log file rotated or the interesting line scrolled hours ago.
    from . import debug_bundle as _DB
    _DB.install_breadcrumbs()

    # Resolve the AoMR user folder before starting the async loop.
    # Order: saved value -> auto-detect (confirmed) -> manual folder picker.
    user_folder = _load_user_folder()
    if _is_aomr_install_dir(user_folder):
        # Saved by an older client that accepted the install dir; re-detect.
        user_folder = ""
    user_folder = _heal_user_folder(user_folder)
    if not user_folder:
        detected = _autodetect_user_folders()
        if len(detected) == 1 and _confirm_detected_folder(detected[0]):
            user_folder = detected[0]
            _save_user_folder(user_folder)
        else:
            user_folder = AoMContext._prompt_for_folder()

    async def _main(
        connect: Optional[str],
        password: Optional[str],
        name: Optional[str],
        user_folder: str,
    ) -> None:
        parser = get_base_parser()
        args, _ = parser.parse_known_args()
        ctx = AoMContext(connect or args.connect, password or args.password, user_folder=user_folder)
        ctx.auth = name

        ctx.server_task = asyncio.create_task(server_loop(ctx), name="ServerLoop")
        AoMManager.start_ap_ui(ctx)

        await ctx.exit_event.wait()

        ctx.game_ctx.running = False
        if ctx._game_loop_task and not ctx._game_loop_task.done():
            ctx._game_loop_task.cancel()
        if ctx._mod_copy_task and not ctx._mod_copy_task.done():
            ctx._mod_copy_task.cancel()

        await ctx.shutdown()

    import colorama
    colorama.init()
    asyncio.run(_main(connect, password, name, user_folder))
    colorama.deinit()