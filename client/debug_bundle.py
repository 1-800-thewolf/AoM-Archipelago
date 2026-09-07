"""One-click troubleshooting bundle -- the `/logs` command.

A player who sees something strange runs one command and gets ONE zip on their
desktop, with a README telling them to hand it to whoever maintains this
apworld. Modeled on the FF1 PSP debug bundle; every section exists because the
matching fact has had to be extracted by hand from playtest reports:

  * client log tails       -- every diagnosis so far started in the log
  * slot_data + options    -- the options AS GENERATED (a yaml can be edited
                              after generation), plus a readable rendering:
                              gods per scenario, minor gods, god powers,
                              scenario keys / key rings, shop config
  * XS file identity       -- installed archipelago.xs / ap_init.xs /
                              ap_ai_init.xs hashed against the copies packaged
                              in the apworld ("stale cached trigger" is a known
                              failure class -- AoM also caches XS at launch, so
                              a matching file on disk can still be stale in a
                              running game; the AP_XS_BUILD token in the AI log
                              says what the GAME actually compiled)
  * AI echo log            -- tail + freshness of MythRetoldAIOutputPlayer12.txt,
                              the only channel the game has back to the client;
                              silent checks are almost always this pipeline
  * user.cfg               -- aiDebug / enableTriggerEcho present? Missing
                              lines kill ALL check detection with no error
  * progress               -- scenarios beaten, checks sent vs missing, items
                              received in order, shop purchases, gems, traps
  * cache / sessions       -- ap_randomizer_cache listing + the session jsons
                              (sent checks, shop, traps) verbatim
  * processes              -- is AoMRT_s.exe running, is its window hung,
                              duplicate client instances

DEFENSIVE BY CONTRACT: every collector is individually wrapped. A section that
fails records its own traceback into the bundle and the bundle still builds --
a debug tool that dies on the broken machine it was written for is worthless.

Nothing here writes to the game, the user folder, or the cache; every read is
best-effort and read-only.
"""

import collections
import datetime
import glob
import hashlib
import io
import json
import logging
import os
import platform
import re
import subprocess
import sys
import traceback
import zipfile
from pathlib import Path

BUNDLE_PREFIX = "AoMR_debug"
LOG_TAIL_BYTES = 3 << 20          # per client log file; whole file when smaller
LOG_FILES_KEPT = 3                # current + 2 previous runs
AI_LOG_TAIL_CHARS = 400_000       # decoded utf-16 tail of the AI echo log
BREADCRUMB_MAX = 500
ERROR_MAX = 12                    # WARNING+ records quoted at the top of report.txt
ERROR_LINES_EACH = 25             # per record, so one traceback can't eat the page
AI_LOG_STALE_S = 600              # log untouched this long while AoM runs -> flag

# Major god ids as emitted in slot_data god_assignments.  Mirrors the map in
# AoMCommandProcessor._cmd_gods (a local there, so not importable).
_GOD_NAMES = {
    1: "Zeus",   2: "Poseidon", 3: "Hades",
    4: "Isis",   5: "Ra",       6: "Set",
    7: "Odin",   8: "Thor",     9: "Loki",
    10: "Kronos", 11: "Oranos", 12: "Gaia",
    13: "Demeter", 14: "Freyr",
    15: "Nuwa", 16: "Fuxi", 17: "Shennong",
    18: "Amaterasu", 19: "Tsukuyomi", 20: "Susanoo",
    21: "Huitzilopochtli", 22: "Tezcatlipoca", 23: "Quetzalcoatl",
}

# The player-facing note that ships inside the zip. Deliberately generic: it
# must still read correctly for whoever maintains this apworld in future.
README_TEXT = """\
Age of Mythology: Retold Archipelago -- debug bundle
====================================================

This zip was made by the /logs command in the AoM: Retold client.

WHAT TO DO WITH IT
  Send this single file to the developer who maintains the AoM Retold apworld
  (post it wherever you report bugs for it -- the Archipelago Discord thread
  or channel for this game is the usual place). Say what you were doing when
  the problem happened; that plus this zip is normally enough to diagnose it.

WHAT IS IN IT
  report.txt                readable summary -- versions, game state, options
  client_log*.txt           the client's own log (the main diagnostic)
  breadcrumbs.log           the most recent log lines, even if a file rotated
  ap_state.json             checks you have sent, items you have received
  slot_data.json            the options your seed was generated with (raw)
  options_as_generated.json the same options, rendered readable: gods per
                            scenario, scenario keys, shop config
  xs/*.xs                   the trigger/AI script files installed in your
                            AoM user folder, verbatim
  ai_output_tail.txt        the game's AI echo log (how checks reach the client)
  user.cfg                  your AoM config file (echo settings live here)
  cache/*.json              local progress cache: sent checks, shop, traps
  manifest.json             every fact above, machine-readable

PRIVACY
  Your server password is removed. The bundle does include your slot name,
  the server address you connected to, and file paths on this computer
  (which contain your Windows user name). It never contains save games or
  any part of the game itself.
"""


# --------------------------------------------------------------- breadcrumbs ---
class _Ring(logging.Handler):
    """Keeps the last BREADCRUMB_MAX formatted log records in memory.

    The log FILE is the primary artifact, but a player can be hours into a
    session (the interesting line long since scrolled) or the file can rotate
    after the incident. This ring always holds the tail and ships even when a
    log file cannot be read at all."""

    def __init__(self):
        super().__init__(level=logging.INFO)
        self.buf = collections.deque(maxlen=BREADCRUMB_MAX)
        # WARNING+ kept SEPARATELY so report.txt can lead with the failure
        # instead of burying one traceback seven files deep in the zip.
        self.errors = collections.deque(maxlen=ERROR_MAX)
        self.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s: %(message)s"))

    def emit(self, record):
        try:
            line = self.format(record)          # includes exc_info if present
            self.buf.append(line)
            if record.levelno >= logging.WARNING:
                self.errors.append(line)
        except Exception:
            pass                          # a logging handler must never raise


_RING = None


def install_breadcrumbs():
    """Attach the ring to the root logger. Idempotent; safe to call twice."""
    global _RING
    if _RING is not None:
        return _RING
    _RING = _Ring()
    try:
        logging.getLogger().addHandler(_RING)
    except Exception:
        pass
    return _RING


# ------------------------------------------------------------------- helpers ---
def _safe(fn, *a, **kw):
    """Run a collector; return its value, or an {"error": traceback} marker."""
    try:
        return fn(*a, **kw)
    except Exception:
        return {"error": traceback.format_exc(limit=6)}


def _redactions(ctx):
    """Secrets to scrub out of every text file we ship."""
    out = []
    for v in (getattr(ctx, "password", None),):
        if v and isinstance(v, str) and len(v) >= 3:
            out.append(v)
    return out


def _scrub(text, secrets):
    for s in secrets:
        text = text.replace(s, "<redacted>")
    return text


def _stat(path):
    try:
        st = os.stat(path)
        return {"path": str(path), "bytes": st.st_size,
                "mtime": _iso_time(st.st_mtime)}
    except Exception as e:
        return {"path": str(path), "error": repr(e)}


def _iso_time(epoch=None):
    t = datetime.datetime.fromtimestamp(
        epoch if epoch is not None else _now(), datetime.timezone.utc)
    return t.strftime("%Y-%m-%d %H:%M:%SZ")


def _now():
    import time
    return time.time()


def _tail(path, limit=LOG_TAIL_BYTES):
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - limit))
        data = f.read()
    head = (b"" if size <= limit else
            f"[... {size - limit} earlier bytes trimmed ...]\n".encode())
    return (head + data).decode("utf-8", "replace")


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _gc(ctx):
    return getattr(ctx, "game_ctx", None)


def _scenario_names():
    """global_number -> display name, from the scenario catalog."""
    from ..locations.Scenarios import aomScenarioData
    return {s.global_number: s.display_name for s in aomScenarioData}


def _campaign_names():
    from ..locations.Scenarios import aomScenarioData
    return {s.campaign.id: s.campaign.campaign_name for s in aomScenarioData}


# ---------------------------------------------------------------- collectors ---
def _errors_section(ctx):
    """The WARNING+ records this session, newest last, each trimmed. This is
    the FIRST thing report.txt prints: in practice the answer is often a single
    traceback, and burying it costs a round-trip with the player."""
    if _RING is None:
        return {"note": "breadcrumbs not installed (bundle built outside the "
                        "client) -- see the log files in this zip"}
    out = []
    for line in _RING.errors:
        rows = line.splitlines()
        if len(rows) > ERROR_LINES_EACH:
            rows = (rows[:ERROR_LINES_EACH]
                    + [f"    [... {len(rows) - ERROR_LINES_EACH} more lines, "
                       f"full text in breadcrumbs.log ...]"])
        out.append("\n".join(rows))
    return out


def _env_section(ctx):
    from .ApClient import _find_apworld_path
    try:
        from .. import aomWorld
        apworld_ver = getattr(aomWorld, "apworld_version", "unknown")
    except Exception:
        apworld_ver = "unknown (pre-1.4.0 build)"
    try:
        import Utils
        ap_ver = getattr(Utils, "version_tuple", None)
        ap_ver = ".".join(str(x) for x in ap_ver[:3]) if ap_ver else "unknown"
    except Exception:
        ap_ver = "unknown"
    apworld_path = _find_apworld_path()
    gc = _gc(ctx)
    return {
        "generated": _iso_time(),
        "apworld_version": apworld_ver,
        "archipelago_version": ap_ver,
        "python": sys.version.split()[0],
        "platform": f"{platform.system()} {platform.release()} "
                    f"({platform.version()})",
        "frozen": bool(getattr(sys, "frozen", False)),
        "apworld_path": str(apworld_path) if apworld_path else
                        "(not found -- running from loose files?)",
        "apworld_stat": _stat(apworld_path) if apworld_path else None,
        "user_folder": getattr(gc, "user_folder", "") if gc else "(no context)",
    }


def _ap_section(ctx):
    """Server/slot identity plus what this slot has actually sent and received.
    The seed name is how the maintainer matches their own spoiler log."""
    if ctx is None:
        return {"note": "no client context (bundle built offline)"}
    from ..items.Items import item_id_to_name
    from ..locations.Locations import location_id_to_name
    gc = _gc(ctx)
    recv_net = list(getattr(ctx, "items_received", []) or [])
    sent = set(getattr(gc, "sent_checks", set()) or set())
    known = set(getattr(gc, "server_known_checks", set()) or set())
    return {
        "seed_name": getattr(gc, "ap_seed", None),
        "slot": getattr(ctx, "auth", None),
        "server": str(getattr(ctx, "server_address", None)),
        "connected": bool(getattr(ctx, "server", None)),
        "world_id": getattr(gc, "world_id", None),
        "session_id": getattr(gc, "session_id", None),
        "goal_sent": getattr(ctx, "finished_game", None),
        "checks_sent_local": len(sent),
        "checks_server_known": len(known),
        "checks_missing": len(getattr(ctx, "missing_locations", []) or []),
        "items_received": len(getattr(gc, "received_items", []) or []),
        "sent_locations": sorted(
            location_id_to_name.get(i, str(i)) for i in (sent | known)),
        "missing_locations": sorted(
            location_id_to_name.get(i, str(i))
            for i in (getattr(ctx, "missing_locations", set()) or set())),
        "received_order": [
            {"index": n,
             "item": item_id_to_name.get(getattr(it, "item", it),
                                         str(getattr(it, "item", it))),
             "from_player": getattr(it, "player", None)}
            for n, it in enumerate(recv_net)],
        "trap_queue": list(getattr(gc, "trap_queue", []) or []),
        "trap_ack_nonce": getattr(gc, "trap_ack_nonce", None),
        "traps_fired_this_scenario": getattr(gc, "traps_fired_this_scenario",
                                             None),
    }


def _options_section(ctx):
    """The options AS GENERATED, rendered readable. slot_data.json ships the
    raw dict; this is the same information with ids resolved to names -- gods
    per scenario, minor gods, god powers, scenario keys, shop config."""
    gc = _gc(ctx)
    if gc is None:
        return {"note": "no client context"}
    from ..items.Items import item_id_to_name
    snames = _scenario_names()
    cnames = _campaign_names()
    sn = lambda sid: snames.get(sid, str(sid))
    final_modes = {0: "beat_x_scenarios", 1: "always_open", 2: "atlantis_key"}
    out = {
        "final_mode": final_modes.get(gc.final_mode, gc.final_mode),
        "x_scenarios_threshold": gc.x_scenarios_threshold,
        "random_major_gods": gc.random_major_gods,
        "trap_percentage": getattr(gc, "trap_percentage", None),
        "gem_shop": gc.gem_shop_enabled,
        "wins_to_open_shop": gc.wins_to_open_shop,
        "shop_e_enabled": gc.shop_e_enabled,
        "relicsanity": gc.relicsanity_enabled,
        "optional_objectives": gc.optional_objectives_enabled,
        "max_keys_on_keyrings": gc.max_keys_on_keyrings,
        "excluded_civs": sorted(getattr(ctx, "_excluded_civs", ()) or ()),
        "disabled_campaigns": sorted(
            cnames.get(c, str(c))
            for c in (getattr(ctx, "_disabled_campaign_ids", set()) or set())),
        "gods_per_scenario": {
            sn(sid): _GOD_NAMES.get(g, f"god {g}")
            for sid, g in sorted((gc.god_assignments or {}).items())},
        "minor_gods_per_scenario": {
            sn(sid): v
            for sid, v in sorted((gc.minor_god_assignments or {}).items())},
        "god_powers_per_scenario": {
            sn(sid): v
            for sid, v in sorted((gc.god_power_assignments or {}).items())},
        "archaic_forbids": {
            sn(sid): v
            for sid, v in sorted((gc.archaic_forbids or {}).items())},
    }
    if gc.max_keys_on_keyrings == 1:
        out["scenario_keys"] = {
            sn(sid): item_id_to_name.get(kid, str(kid))
            for sid, kid in sorted((gc.scenario_to_key_id or {}).items())}
        out["starter_scenario_keys"] = [
            item_id_to_name.get(k, str(k))
            for k in (gc.starter_scenario_key_ids or [])]
    elif gc.max_keys_on_keyrings >= 2:
        out["key_rings"] = {
            (gc.ring_display_names or {}).get(
                rid, item_id_to_name.get(rid, str(rid))):
            [sn(s) for s in sids]
            for rid, sids in sorted(
                (gc.ring_item_id_to_scenarios or {}).items())}
        out["starter_ring"] = (
            item_id_to_name.get(gc.starter_ring_item_id,
                                str(gc.starter_ring_item_id))
            if gc.starter_ring_item_id else None)
    return out


def _keys_section(ctx):
    """Which scenario gates the player holds. Same source as /keys."""
    gc = _gc(ctx)
    if gc is None or int(getattr(gc, "max_keys_on_keyrings", 0)) <= 0:
        return {"note": "scenario keys disabled for this slot"}
    from ..items.Items import item_id_to_name
    snames = _scenario_names()
    received = set(gc.received_items or [])
    entries = []
    if gc.max_keys_on_keyrings == 1:
        for sid, kid in sorted((gc.scenario_to_key_id or {}).items()):
            entries.append({
                "gate": item_id_to_name.get(kid, f"Scenario Key {kid}"),
                "unlocks": [snames.get(sid, str(sid))],
                "held": kid in received})
    else:
        for rid, sids in sorted((gc.ring_item_id_to_scenarios or {}).items()):
            entries.append({
                "gate": (gc.ring_display_names or {}).get(
                    rid, item_id_to_name.get(rid, f"Key Ring {rid}")),
                "unlocks": [snames.get(s, str(s)) for s in sorted(sids)],
                "held": rid in received})
    return {"max_keys_on_keyrings": gc.max_keys_on_keyrings,
            "held": sum(1 for e in entries if e["held"]),
            "total": len(entries),
            "gates": entries}


def _progress_section(ctx):
    """Scenarios beaten / in progress, gems, shop purchases. Same sources as
    /scenarios and the GUI status panel."""
    gc = _gc(ctx)
    if gc is None:
        return {"note": "no client context"}
    from .GameClient import GEM_ITEM_ID, VICTORY_LOCATION_IDS
    from ..locations.Locations import (aomLocationData, aomLocationType,
                                       location_id_to_name)
    sent = set(gc.sent_checks or set()) | set(gc.server_known_checks or set())
    pool = (set(getattr(ctx, "missing_locations", []) or [])
            | set(getattr(ctx, "checked_locations", []) or []))
    beaten, per_scenario = [], {}
    for loc in aomLocationData:
        if loc.type == aomLocationType.COMPLETION:
            continue
        name = loc.scenario.display_name
        if loc.type == aomLocationType.VICTORY:
            if loc.id in sent:
                beaten.append(name)
            continue
        if pool and loc.id not in pool:
            continue
        row = per_scenario.setdefault(name, {"checked": 0, "total": 0})
        row["total"] += 1
        if loc.id in sent:
            row["checked"] += 1
    gems_earned = sum(1 for i in (gc.received_items or []) if i == GEM_ITEM_ID)
    gems_spent = len(gc.purchased_slots or set())
    victories = len(sent & VICTORY_LOCATION_IDS)
    threshold = gc.wins_to_open_shop
    return {
        "scenarios_beaten": beaten,
        "per_scenario_checks": {
            n: f"{r['checked']}/{r['total']}" for n, r in per_scenario.items()
            if r["checked"] or r["total"]},
        "victories": victories,
        "gems": {"earned": gems_earned, "spent": gems_spent,
                 "available": max(0, gems_earned - gems_spent)},
        "shops_open": (4 if threshold == 0
                       else 1 + min(3, victories // threshold)),
        "shop_purchases": sorted(
            location_id_to_name.get(s, str(s)) if isinstance(s, int) else str(s)
            for s in (gc.purchased_slots or set())),
    }


def _xs_section(ctx):
    """Installed XS files vs the copies packaged inside the apworld. A DIFFERS
    verdict means the on-disk install is stale (reconnecting reinstalls them).
    A matching file can STILL be stale inside a running game -- AoM caches XS
    at scenario launch -- so the AP_XS_BUILD token in the AI log (see the
    ai_log section) is the authority on what the game actually compiled."""
    from .ApClient import _find_apworld_path
    gc = _gc(ctx)
    if gc is None or not gc.user_folder:
        return {"note": "no user folder -- XS files not checked"}
    from .GameClient import resolve_ci
    packaged = {}
    apworld_path = _find_apworld_path()
    if apworld_path:
        try:
            with zipfile.ZipFile(apworld_path) as zf:
                for fn in ("ap_init.xs", "archipelago.xs", "ap_ai_init.xs",
                           "ap_ai_runtime.xs"):
                    try:
                        packaged[fn] = hashlib.sha256(
                            zf.read(f"aom/triggers/{fn}")).hexdigest()
                    except KeyError:
                        pass
        except Exception as e:
            packaged = {"error": repr(e)}
    files = {
        "aom_state.xs": gc.aom_state_file,
        "archipelago.xs": resolve_ci(gc.trigger_folder, "archipelago.xs"),
        "ap_init.xs": resolve_ci(gc.trigger_folder, "ap_init.xs"),
        "ap_ai_init.xs": resolve_ci(gc.user_folder, "Game", "AI",
                                    "ap_ai_init.xs"),
        "ap_ai_runtime.xs": resolve_ci(gc.user_folder, "Game", "AI",
                                       "ap_ai_runtime.xs"),
    }
    rows = {}
    for name, path in files.items():
        row = _stat(path)
        if "error" not in row:
            try:
                row["sha256"] = _sha256(path)
            except Exception as e:
                row["sha256"] = f"unreadable: {e!r}"
            pk = packaged.get(name) if isinstance(packaged, dict) else None
            if name in ("aom_state.xs",):
                row["verdict"] = "generated per-connect (no packaged copy)"
            elif name == "ap_ai_runtime.xs" or pk is None:
                row["verdict"] = "generated/absent in apworld -- not compared"
            elif row["sha256"] == pk:
                row["verdict"] = "matches the apworld's copy"
            else:
                row["verdict"] = ("DIFFERS from the apworld's copy -- stale "
                                  "install (reconnect reinstalls it)")
        else:
            row["verdict"] = "MISSING"
        rows[name] = row
    return rows


def _usercfg_section(ctx):
    """aiDebug / enableTriggerEcho in user.cfg. When either is missing the
    game writes no AI echo log and NO checks ever reach the client."""
    gc = _gc(ctx)
    if gc is None or not gc.user_folder:
        return {"note": "no user folder"}
    from .GameClient import resolve_ci
    from .ApClient import _REQUIRED_CFG_LINES
    path = resolve_ci(gc.user_folder, "config", "user.cfg")
    out = _stat(path)
    if "error" in out:
        out["verdict"] = ("MISSING -- the game will not write the AI echo "
                          "log; no checks can be detected")
        return out
    try:
        lines = {l.strip() for l in
                 Path(path).read_text(errors="replace").splitlines()}
        missing = [l for l in _REQUIRED_CFG_LINES if l not in lines]
        out["required_lines_missing"] = missing
        out["verdict"] = ("ok" if not missing else
                          f"MISSING LINES {missing} -- check detection is "
                          f"dead until they are added (reconnect adds them)")
    except Exception as e:
        out["verdict"] = f"unreadable: {e!r}"
    return out


def _ai_log_section(ctx):
    """The AI echo log: freshness, token counts, the last tokens seen. This is
    the game's only channel back to the client -- 'my checks stopped sending'
    is answered here first. The tail body ships as ai_output_tail.txt."""
    gc = _gc(ctx)
    if gc is None or not gc.user_folder:
        return {"note": "no user folder"}
    path = gc.ai_output_file
    out = _stat(path)
    if "error" in out:
        out["verdict"] = ("MISSING -- the game has not created it. Either AoM "
                          "has not run a scenario since connect, or user.cfg "
                          "is missing its echo lines, or the wrong user "
                          "folder is configured")
        return out
    try:
        data = Path(path).read_bytes()
        if len(data) % 2:
            data = data[:-1]
        text = data.decode("utf-16-le", errors="ignore")
    except Exception as e:
        out["verdict"] = f"unreadable: {e!r}"
        return out
    out["age_s"] = round(_now() - os.path.getmtime(path), 1)
    tokens = re.findall(
        r"(AP_CHECK:\d+|AP_LOCKED:\w+|AP_SHOP:\w+|AP_TRAP_FIRED:|"
        r"AP_QUEUED_SEEN:|AP_RAND_GP:\S*|AP_XS_BUILD:\S+|APAI startup\.|"
        r"APAI heartbeat\.)", text)
    counts = collections.Counter(t.split(":")[0].rstrip(".") for t in tokens)
    out["token_counts"] = dict(counts)
    out["last_tokens"] = tokens[-25:]
    builds = [t for t in tokens if t.startswith("AP_XS_BUILD:")]
    out["last_xs_build_in_game"] = builds[-1] if builds else (
        "never seen -- the running game has not compiled this client "
        "session's XS (stale cache, or no scenario launched since connect)")
    # Compare against what this client session actually installed, so the
    # bundle states outright whether the game is running stale trigger XS.
    expected = getattr(gc, "xs_build_stamp", "") or ""
    out["xs_build_expected"] = expected or "not stamped yet (client has not generated ap_ai_runtime.xs)"
    if expected and builds:
        seen = builds[-1].split(":", 1)[1]
        out["xs_build_match"] = (
            "OK -- game is running this session's trigger XS" if seen == expected else
            f"STALE -- game is running build {seen}, this session installed {expected}; "
            f"quit AoM to desktop and relaunch with the client connected")
    elif expected:
        out["xs_build_match"] = (
            "UNKNOWN -- no build stamp echoed yet; stale if a scenario has already run")
    heartbeat = "APAI heartbeat" in counts or "APAI startup" in counts
    if not heartbeat:
        out["verdict"] = ("no APAI startup/heartbeat in the log -- the AP AI "
                          "script is not running in-game (scenario launched "
                          "without the mod, or AI files stale)")
    elif out["age_s"] > AI_LOG_STALE_S:
        out["verdict"] = (f"log untouched for {int(out['age_s'])}s -- fine if "
                          f"the game is closed or idling in menus; suspicious "
                          f"mid-scenario")
    else:
        out["verdict"] = "log is fresh and the AP AI script has run"
    out["tail"] = text[-AI_LOG_TAIL_CHARS:]
    return out


def _cache_section(ctx):
    """ap_randomizer_cache layout: the current session pointer, this session's
    state files, and any OTHER session folders (a stale one being loaded is
    the 'my items came back after a purge' failure)."""
    gc = _gc(ctx)
    if gc is None or not gc.user_folder or not gc.ap_seed:
        return {"note": "not connected -- no cache identity"}
    out = {"session_root": str(gc.session_root),
           "active_session": gc.session_id}
    try:
        ptr = gc.session_root / "current_session.txt"
        out["current_session_txt"] = (ptr.read_text().strip()
                                      if ptr.is_file() else "(absent)")
    except Exception as e:
        out["current_session_txt"] = repr(e)
    sessions = {}
    try:
        for d in sorted(gc.session_root.iterdir()):
            if d.is_dir():
                sessions[d.name] = {f.name: _stat(f) for f in d.iterdir()}
    except Exception as e:
        sessions = {"error": repr(e)}
    out["sessions"] = sessions
    state = {}
    for fn in ("ap_sent_checks.json", "ap_shop_state.json",
               "ap_trap_state.json"):
        p = gc.cache_folder / fn
        try:
            state[fn] = json.loads(p.read_text()) if p.is_file() else "(absent)"
        except Exception as e:
            state[fn] = repr(e)
    out["state_files"] = state
    return out


def _windows_of_pid(pid):
    """[(title, is_hung), ...] for a pid's visible top-level windows."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    out = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _l):
        wpid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if wpid.value == pid and user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(128)
            user32.GetWindowTextW(hwnd, buf, 128)
            out.append((buf.value, bool(user32.IsHungAppWindow(hwnd))))
        return True

    user32.EnumWindows(cb, 0)
    return out


def _process_section(ctx):
    """Running AoM / client processes. A second client instance is a recurring
    cause of check weirdness; a hung AoM window explains a silent game."""
    if os.name != "nt":
        return {"note": "process listing is Windows-only"}
    try:
        out = subprocess.run(
            ["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True,
            timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        ).stdout
    except Exception as e:
        return {"error": repr(e)}
    hits, aom_pids = [], []
    for line in out.splitlines():
        low = line.lower()
        if any(n in low for n in ("aomrt", "archipelago", "python")):
            hits.append(line.strip())
            if "aomrt" in low:
                try:
                    aom_pids.append(int(line.split('","')[1].strip('"')))
                except Exception:
                    pass
    res = {"matching": hits,
           "aom_instances": len(aom_pids),
           "client_instances": sum(1 for h in hits
                                   if "archipelago" in h.lower())}
    wins = []
    for pid in aom_pids[:3]:
        try:
            for title, hung in _windows_of_pid(pid):
                wins.append({"pid": pid, "title": title or "(untitled)",
                             "hung": hung})
        except Exception as e:
            wins.append({"pid": pid, "error": repr(e)})
    res["aom_windows"] = wins
    if any(w.get("hung") for w in wins):
        res["verdict"] = ("AoM WINDOW HUNG -- the game's UI thread has "
                          "stopped pumping messages")
    elif aom_pids:
        res["verdict"] = "AoM: Retold is running and its window responds"
    else:
        res["verdict"] = "AoM: Retold is not running"
    return res


# ------------------------------------------------------------------- report ---
def _render_report(m):
    """report.txt -- the part a human reads first. Same facts as manifest.json,
    ordered by how often each one turns out to be the answer."""
    w = io.StringIO()
    p = lambda s="": w.write(s + "\n")
    env, ap = m["environment"], m["archipelago"]
    opts = m.get("options") or {}
    p("Age of Mythology: Retold Archipelago -- debug bundle")
    p("=" * 60)
    p(f"generated        : {env.get('generated')}")
    p(f"slot / seed      : {ap.get('slot')} / {ap.get('seed_name')}")
    p(f"server           : {ap.get('server')} "
      f"(connected: {ap.get('connected')})")
    p(f"apworld version  : {env.get('apworld_version')}")
    p(f"AP / python      : {env.get('archipelago_version')} / "
      f"{env.get('python')}")
    p(f"platform         : {env.get('platform')}")
    p(f"user folder      : {env.get('user_folder')}")
    p()
    # Errors FIRST. Everything below is context for this.
    errs = m.get("recent_errors")
    p("-- recent errors and warnings " + "-" * 30)
    if isinstance(errs, dict):                     # collector failed / not armed
        p(errs.get("note") or errs.get("error") or "(unavailable)")
    elif not errs:
        p("(none logged this session)")
    else:
        p(f"{len(errs)} recorded, newest last:")
        for line in errs:
            p("")
            for row in line.splitlines():
                p("  " + row)
    p()
    # Second: is the game->client pipeline alive at all?
    p("-- game pipeline " + "-" * 43)
    procs = m.get("processes")
    if isinstance(procs, dict):
        p(f"process          : {procs.get('verdict') or procs.get('note') or procs.get('error')}")
        p(f"instances        : AoM {procs.get('aom_instances')}, "
          f"client {procs.get('client_instances')}")
    cfg = m.get("user_cfg")
    if isinstance(cfg, dict):
        p(f"user.cfg         : {cfg.get('verdict') or cfg.get('note')}")
    ai = m.get("ai_log")
    if isinstance(ai, dict):
        p(f"AI echo log      : {ai.get('verdict') or ai.get('note') or ai.get('error')}")
        if ai.get("token_counts"):
            p(f"  tokens         : {ai['token_counts']}")
        if ai.get("last_xs_build_in_game"):
            p(f"  XS in game     : {ai['last_xs_build_in_game']}")
    p()
    p("-- installed XS files " + "-" * 38)
    xs = m.get("xs_files")
    if isinstance(xs, dict) and "note" not in xs and "error" not in xs:
        for name, row in xs.items():
            p(f"  {name:<18}: {row.get('verdict')}"
              + (f"  ({row.get('mtime')})" if row.get("mtime") else ""))
    elif isinstance(xs, dict):
        p(xs.get("note") or xs.get("error"))
    p()
    p("-- options as generated " + "-" * 36)
    p(f"final mode       : {opts.get('final_mode')}"
      + (f" (threshold {opts.get('x_scenarios_threshold')})"
         if opts.get("final_mode") == "beat_x_scenarios" else ""))
    p(f"random gods      : {opts.get('random_major_gods')}   "
      f"gem shop: {opts.get('gem_shop')} (opens per {opts.get('wins_to_open_shop')} wins)   "
      f"shop E: {opts.get('shop_e_enabled')}")
    p(f"relicsanity      : {opts.get('relicsanity')}   "
      f"optional objectives: {opts.get('optional_objectives')}   "
      f"traps: {opts.get('trap_percentage')}%")
    p(f"scenario keys    : max_keys_on_keyrings = "
      f"{opts.get('max_keys_on_keyrings')}")
    if opts.get("disabled_campaigns"):
        p(f"disabled camps   : {', '.join(opts['disabled_campaigns'])}")
    if opts.get("excluded_civs"):
        p(f"excluded civs    : {', '.join(opts['excluded_civs'])}")
    gods = opts.get("gods_per_scenario") or {}
    if gods:
        p("gods per scenario:")
        for sname, god in gods.items():
            p(f"  {sname} ({god})")
    keys = m.get("keys")
    if isinstance(keys, dict) and keys.get("gates"):
        p(f"key gates held   : {keys.get('held')}/{keys.get('total')}")
        for g in keys["gates"]:
            mark = "x" if g["held"] else " "
            p(f"  [{mark}] {g['gate']}  ->  {', '.join(g['unlocks'])}")
    p()
    p("-- progress " + "-" * 48)
    prog = m.get("progress") or {}
    p(f"checks sent      : {ap.get('checks_sent_local')} local, "
      f"{ap.get('checks_server_known')} server-known "
      f"(missing {ap.get('checks_missing')})")
    p(f"items received   : {ap.get('items_received')}")
    p(f"goal reported    : {ap.get('goal_sent')}")
    beaten = prog.get("scenarios_beaten") or []
    p(f"scenarios beaten : {len(beaten)}")
    for name in beaten:
        p(f"  {name}")
    gems = prog.get("gems") or {}
    p(f"gems             : earned {gems.get('earned')}, spent "
      f"{gems.get('spent')}, available {gems.get('available')}   "
      f"shops open: {prog.get('shops_open')}")
    if prog.get("shop_purchases"):
        p(f"shop purchases   : {len(prog['shop_purchases'])}")
        for s in prog["shop_purchases"]:
            p(f"  {s}")
    if ap.get("trap_queue"):
        p(f"trap queue       : {ap['trap_queue']} "
          f"(ack nonce {ap.get('trap_ack_nonce')})")
    cache = m.get("cache")
    if isinstance(cache, dict) and cache.get("session_root"):
        p(f"session          : {cache.get('active_session')} "
          f"(pointer: {cache.get('current_session_txt')})")
        extra = [s for s in (cache.get("sessions") or {})
                 if s != cache.get("active_session")]
        if extra:
            p(f"  other sessions on disk: {len(extra)} (see manifest.json)")
    p()
    p("Full detail: manifest.json, ap_state.json, options_as_generated.json, "
      "the xs/ folder and the client logs in this zip.")
    return w.getvalue()


# -------------------------------------------------------------- bundle build ---
def _out_dir():
    """Desktop if there is one, else Documents, else the AP home -- the player
    has to be able to FIND this file without being talked to it."""
    home = os.path.expanduser("~")
    for d in (os.path.join(home, "Desktop"),
              os.path.join(home, "OneDrive", "Desktop"),
              os.path.join(home, "Documents")):
        if os.path.isdir(d) and os.access(d, os.W_OK):
            return d
    return os.getcwd()


def _log_files():
    """The client's own log files, newest first."""
    try:
        import Utils                      # absent outside the AP runtime
        d = Utils.user_path("logs")
    except Exception:
        return []
    files = glob.glob(os.path.join(d, "Age Of Mythology Retold Client*.txt"))
    files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return files[:LOG_FILES_KEPT]


def _yaml_files():
    """The player's own yaml, if this machine is also the one that generated.
    Usually absent (the host has it) -- options_as_generated.json is the real
    source of truth either way."""
    try:
        import Utils
        d = Utils.user_path("Players")
    except Exception:
        return []
    out = []
    for p in glob.glob(os.path.join(d, "**", "*.yaml"), recursive=True):
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                head = f.read(4096)
            if "Age Of Mythology Retold" in head:
                out.append(p)
        except Exception:
            pass
    return out[:5]


def build_bundle(ctx=None, out_dir=None):
    """Write the zip and return its path. Never raises past the disk write: a
    collector that blows up lands in the bundle as an error section instead."""
    secrets = _redactions(ctx)
    gc = _gc(ctx)
    manifest = {
        "bundle_format": 1,
        "recent_errors": _safe(_errors_section, ctx),
        "environment": _safe(_env_section, ctx),
        "archipelago": _safe(_ap_section, ctx),
        "options": _safe(_options_section, ctx),
        "keys": _safe(_keys_section, ctx),
        "progress": _safe(_progress_section, ctx),
        "xs_files": _safe(_xs_section, ctx),
        "user_cfg": _safe(_usercfg_section, ctx),
        "ai_log": _safe(_ai_log_section, ctx),
        "cache": _safe(_cache_section, ctx),
        "processes": _safe(_process_section, ctx),
    }
    # The AI log body ships as its own member; the manifest keeps the metadata.
    _ai = manifest["ai_log"]
    ai_tail = _ai.pop("tail", None) if isinstance(_ai, dict) else None
    ap = manifest["archipelago"]
    slot = str(ap.get("slot") or "noslot")
    seed = str(ap.get("seed_name") or "noseed")[:20]
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    safe = lambda s: "".join(c if c.isalnum() or c in "-_" else "_" for c in s)
    dest = os.path.join(out_dir or _out_dir(),
                        f"{BUNDLE_PREFIX}_{safe(slot)}_{safe(seed)}_{stamp}.zip")

    def text(zf, name, body):
        zf.writestr(name, _scrub(body, secrets))

    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        text(zf, "READ_ME_FIRST.txt", README_TEXT)
        text(zf, "manifest.json", json.dumps(manifest, indent=2, default=str))
        text(zf, "report.txt", _safe_render(manifest))
        text(zf, "ap_state.json", json.dumps(ap, indent=2, default=str))
        text(zf, "slot_data.json", json.dumps(
            getattr(ctx, "_raw_slot_data", None) or {}, indent=2, default=str))
        text(zf, "options_as_generated.json", json.dumps(
            manifest["options"], indent=2, default=str))
        if ai_tail:
            text(zf, "ai_output_tail.txt", ai_tail)
        if _RING is not None:
            text(zf, "breadcrumbs.log", "\n".join(_RING.buf))
        xs = manifest["xs_files"]
        if isinstance(xs, dict):
            for name, row in xs.items():
                path = row.get("path") if isinstance(row, dict) else None
                if path and os.path.isfile(path):
                    try:
                        text(zf, f"xs/{name}",
                             open(path, encoding="utf-8",
                                  errors="replace").read())
                    except Exception as e:
                        text(zf, f"xs/{name}.ERROR.txt", repr(e))
        if gc is not None and gc.user_folder:
            try:
                from .GameClient import resolve_ci
                cfg = resolve_ci(gc.user_folder, "config", "user.cfg")
                if os.path.isfile(cfg):
                    text(zf, "user.cfg",
                         open(cfg, encoding="utf-8", errors="replace").read())
            except Exception:
                pass
            try:
                for fn in ("ap_sent_checks.json", "ap_shop_state.json",
                           "ap_trap_state.json"):
                    p = gc.cache_folder / fn
                    if p.is_file():
                        text(zf, f"cache/{fn}",
                             p.read_text(errors="replace"))
            except Exception:
                pass
        for n, p in enumerate(_log_files()):
            try:
                text(zf, f"logs/{n}_{os.path.basename(p)}", _tail(p))
            except Exception as e:
                text(zf, f"logs/{n}_{os.path.basename(p)}.ERROR.txt", repr(e))
        for p in _yaml_files():
            try:
                text(zf, f"yaml/{os.path.basename(p)}",
                     open(p, encoding="utf-8", errors="replace").read())
            except Exception:
                pass
    return dest


def _safe_render(manifest):
    try:
        return _render_report(manifest)
    except Exception:
        return ("report.txt could not be rendered; every fact is still in "
                "manifest.json.\n\n" + traceback.format_exc())


def reveal(path):
    """Open the containing folder with the zip selected. Best-effort: returns
    True if a file manager was launched."""
    try:
        if os.name == "nt":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path])
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(path)])
        return True
    except Exception:
        return False
