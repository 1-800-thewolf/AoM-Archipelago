# world/aom/__init__.py
#
# =============================================================================
# Age of Mythology Retold — Archipelago World Definition
# =============================================================================
#
# Entry point for the AoMR Archipelago world.  Defines:
#   * aomWorld   — the Archipelago World subclass (item pool, regions, rules)
#   * aomWebWorld— web template / YAML option grouping for the website
#   * Vanilla data tables — _VANILLA_GODS, _MINOR_GOD_TECHS, _AGE_BASE_TECHS,
#                            _SCENARIO_STARTING_AGE, _VANILLA_MINOR_GOD_TECHS,
#                            _GOD_SPECIFIC_ARCHAIC_UNITS, _CIV_ARCHAIC_UNITS
#
# Architecture overview (data flow):
#   YAML options ─► Options.py ─► aomWorld.generate_early()
#                                        │
#                                        ├─► god_assignments        (random major gods)
#                                        ├─► minor_god_assignments  (floor age techs)
#                                        ├─► minor_god_full         (all 3 tiers)
#                                        ├─► archaic_forbids        (units to disable)
#                                        ├─► shop_obelisk_assignments (gem shop)
#                                        └─► god_power_assignments  (random GPs)
#                                        │
#                                  create_regions ─► regions/Regions.py
#                                  create_items   ─► items/Items.py
#                                  set_rules      ─► rules/Rules.py
#                                  fill_slot_data ─► sent to ApClient at game start
#                                        │
#                                        ▼
#                                  Archipelago server stores result, then at game-time
#                                  the AP client (client/ApClient.py) connects and
#                                  passes slot_data to GameClient.py which generates
#                                  triggers/aom_state.xs that the running game reads.
#
# =============================================================================
# EXTENDING THE WORLD — Quick-reference for adding more content
# =============================================================================
#
# ### Adding a new CAMPAIGN (e.g. The Titans expansion):
#   1. Pick a contiguous APScenarioID range that doesn't collide with existing
#      blocks.  Current blocks: 1-32 (FotT), 501-512 (New Atlantis), 601-604
#      (Golden Gift), 0 (Shop), 12 (FotT12 — Roc-bug-quirked).  Suggest 701+
#      for the next campaign.
#   2. Add a member to locations/Campaigns.py::aomCampaignData (and ensure its
#      `id` does not collide).
#   3. Define each scenario in locations/Scenarios.py::aomScenarioData with
#      .global_number set to your APScenarioID range.
#   4. Add scenario locations (objectives, relics, COMPLETION) in
#      locations/Locations.py.
#   5. Map each scenario's vanilla god in `_VANILLA_GODS` below and its starting
#      age in `_SCENARIO_STARTING_AGE`.
#   6. Add a vanilla minor god tech list per scenario in `_VANILLA_MINOR_GOD_TECHS`
#      so the non-random_major_gods path mirrors AoM defaults.
#   7. In the AoMR scenario editor, every scenario in the new campaign needs:
#        * `xsEnableRule("APActivateScenario");` early in its Game Start trigger
#        * `trQuestVarSet("APScenarioID", <your_id>);` before the rule fires
#        * StartingArmy spawn flag (Player 12 unit named "APSpawn" or similar
#          marker — see triggers/archipelago.xs::APFindStartingArmySpawn)
#        * Trap revealer (Player 12 Revealer set to LOS 1000 by editor trigger)
#        * Whatever per-scenario flags are required by the scenario's victory
#          conditions (these are scenario-specific — examine the existing FotT
#          scenarios in the editor for reference).
#   8. Create a YAML option in Options.py to opt the campaign in/out, mirror
#      the on/off pattern of FottGreekCampaign / NewAtlantis / GoldenGift.
#   9. Surface that option in `aomWebWorld.option_groups` and respect it in
#      `generate_early()` -> `disabled_campaigns`.
#  10. Add a Campaign item in items/Items.py that grants section access if
#      campaigns are gated.
#
# ### Adding a new MAJOR GOD (e.g. a 13th god):
#   1. Pick the next free numeric ID (current top is 12 = Gaia).
#   2. Add it to `_GOD_NAMES` and to the appropriate civ frozenset
#      (`_GREEK_GODS` etc.) — or make a new civ frozenset (see "new pantheon"
#      below).
#   3. Add three entries to `_MINOR_GOD_TECHS` for tiers (id,1), (id,2),
#      (id,3) — each a `[option_A, option_B]` of minor god tech consts.
#   4. If god-specific archaic units exist (e.g. unique heroes), list them in
#      `_GOD_SPECIFIC_ARCHAIC_UNITS` so they get forbidden when the god is
#      reassigned away from a vanilla scenario.
#   5. In triggers/archipelago.xs:
#        * Add `cAPMajorXxx` constants (top of file).
#        * Extend the major-god dispatch in APSetPlayerCiv (calls
#          trPlayerSetCiv with the new god name string).
#        * Extend APApplyAgeUnlocks branches to dispatch to the right civ's
#          APApply*MinorGods.
#        * Extend APInitGodPowers / APAnnounceGod / any other god switchboard.
#   6. Add the god to GameClient.py's god name maps if any.
#   7. Make sure the Archipelago YAML option list (Options.py
#      `Greek_Major_Gods` etc., or a new option for a new pantheon) covers it.
#
# ### Adding a new MINOR GOD (e.g. an alternate Athena):
#   1. Add new `cTechClassicalAge<NewMinor>` etc. age tech constants to the
#      relevant `cTech*` const list at the top of triggers/archipelago.xs.
#   2. Append to the relevant `_MINOR_GOD_TECHS[(major, tier)]` list (length 2).
#   3. Add to all four `APForceDisableAll<Civ>AgeTechs` and
#      `APDisableAll<Civ>AgeTechs` functions in triggers/archipelago.xs so the
#      tech can be force-cleared between switches.
#   4. The free sample myth unit is granted by the tech itself — no extra code
#      unless you want a custom spawn.
#
# ### Adding a whole new PANTHEON (e.g. Aztec):
#   This is the largest extension and crosses every major file.
#   1. Add the civ to `_civ_of_god`, `_civ_of_god_name`, create a new frozenset
#      `_AZTEC_GODS = frozenset({13,14,15})`, fold into `_ALL_GODS_WITH_ATLANTIS`
#      (or add a new aggregate set if needed).
#   2. Add `_AGE_BASE_TECHS["Aztec"] = {1:..., 2:..., 3:...}`.
#   3. Add per-god minor god lists in `_MINOR_GOD_TECHS`.
#   4. Add scenarios using these gods (see "new campaign" above).
#   5. In Options.py: add `AztecMajorGods` boolean and wire it into
#      `excluded_civs` in `generate_early()` of aomWorld.
#   6. In Items.py: add `<Aztec>AgeUnlock` item, civ-tagged units/myth units
#      and any culture-tagged items.  Make sure `culture` field is set so the
#      civ-exclusion logic in `create_items()` filters correctly.
#   7. In triggers/archipelago.xs:
#        * Add `cAPMajor*` constants for each new god.
#        * Add `APForceDisableAllAztecAgeTechs` / `APDisableAllAztecAgeTechs`.
#        * Add `APApplyAztecMinorGods` mirroring the existing Greek/Egyptian/
#          Norse/Atlantean variants.
#        * Extend `APApplyAgeUnlocks` to dispatch to the new civ.
#        * Extend `APSetPlayerCiv` to switch on the new civ.
#        * Add `cAZTEC_AGE_UNLOCK` item ID and counting branch.
#   8. In GameClient.py: add the civ's age tech IDs to the dispatch tables and
#      any per-civ unit unlocks emitted into the generated XS state.
#
# ### Adding a new CIVILIZATION-SPECIFIC item or location:
#   1. Items: add an entry in items/Items.py with `culture="<Civ>"` so the
#      `create_items()` exclusion logic filters when that civ is disabled.
#   2. Locations: add to locations/Locations.py.  If it's tied to a specific
#      scenario, set `scenario` to that scenario; the campaign disable check
#      in `create_items()` will hide locations in disabled campaigns.
#   3. Reinforce with a region-and-rules entry if it has prerequisites.
#
# =============================================================================

from __future__ import annotations

import copy
import logging
import math
import random
import time
from collections import Counter
from typing import Any, Mapping

from BaseClasses import Item, ItemClassification, Location, Tutorial
from Options import OptionError
try:
    from Options import OptionGroup
except ImportError:
    OptionGroup = None
from worlds.AutoWorld import WebWorld, World
from worlds.LauncherComponents import Component, Type, components, launch as launch_subprocess
import worlds.LauncherComponents as components_module

from .Options import (Random_Major_Gods, ForceDifferentGod,
    AomOptions,
    FinalScenarios,
    HeroAbilities,
    StartingScenarios,
    TotalMissions,
    GreekMajorGods,
    EgyptianMajorGods,
    NorseMajorGods,
    AtlanteanMajorGods,
    ChineseMajorGods,
    JapaneseMajorGods,
    AztecMajorGods,
    ShuffleDemeterFreyr,
    # MoreFrequentDLCGods,  # hidden from players; uncomment to re-expose
    NewAtlantis,
    GoldenGift,
    PillarsOfTheGods,
    Relicsanity,
    IndividualLocationLogic,
    OptionalObjectivesAreLocations,
    ExcludeScenario30,
    GemsAsFiller,
    LargestStartingHumanArmySize,
    LargestStartingMythUnitArmySize,
    GemShop,
    MaxProgressionItemsInEachShop,
    HintsInShop,
    StartingShopInfo,
    LocalFillerFrequency,
    FottGreekCampaign,
    FottEgyptianCampaign,
    FottNorseCampaign,
    MaxKeysOnKeyrings,
    DeathLink,
    RestartSendsDeathLink,
    LoseTownCenterSendsDeathLink,
    LoseXVillagersSendsDeathLink,
    TrapLink,
)
from .items import Items
from .locations import Campaigns, Locations
from .regions import Regions
from .rules import Rules

logger = logging.getLogger(__name__)

AOMR = "Age Of Mythology Retold"


class aomWebWorld(WebWorld):
    """Web settings and YAML template configuration for Age of Mythology Retold."""
    setup_en = Tutorial(
        tutorial_name="Start Guide",
        description="How to setup Age of Mythology Retold for Archipelago",
        language="English",
        file_name="guide_en.md",
        link="guide/en",
        authors=["1-800-thewolf"]
    )
    tutorials = [setup_en]
    game_info_languages=["en"]
    icon = "worlds/aom/aom_icon.png"
    option_groups = [
        OptionGroup("Shop", [
            GemShop,
            MaxProgressionItemsInEachShop,
            HintsInShop,
            StartingShopInfo,
        ]),
        OptionGroup("Campaigns", [
            FottGreekCampaign,
            FottEgyptianCampaign,
            FottNorseCampaign,
            NewAtlantis,
            GoldenGift,
            # HOTFIX: PillarsOfTheGods hidden (Visibility.none) until fully
            # wired — restore here when ready.
            Relicsanity,
            IndividualLocationLogic,
            # HOTFIX: OptionalObjectivesAreLocations hidden (Visibility.none)
            # until ready — restore here when it ships.
            ExcludeScenario30,
            MaxKeysOnKeyrings,
        ]),
        OptionGroup("Starting Campaign", [
            StartingScenarios,
        ]),
        OptionGroup("Final Section", [
            FinalScenarios,
            TotalMissions,
        ]),
        OptionGroup("Random Major Gods", [
            Random_Major_Gods,
            ForceDifferentGod,
            GreekMajorGods,
            EgyptianMajorGods,
            NorseMajorGods,
            AtlanteanMajorGods,
            ChineseMajorGods,
            JapaneseMajorGods,
            AztecMajorGods,
            ShuffleDemeterFreyr,
            # MoreFrequentDLCGods,  # hidden from players; uncomment to re-expose
        ]),
        OptionGroup("Item Pool", [
            HeroAbilities,
            LocalFillerFrequency,
            GemsAsFiller,
            LargestStartingHumanArmySize,
            LargestStartingMythUnitArmySize,
        ]),
        OptionGroup("Death Link", [
            DeathLink,
            RestartSendsDeathLink,
            LoseTownCenterSendsDeathLink,
            LoseXVillagersSendsDeathLink,
            TrapLink,
        ]),
    ] if OptionGroup is not None else []
    tutorials = []


_DISABLED_TRAPS: set = {
    "Trap: Spawn Units",      # not implemented (trap_type 5)
    "Trap: Transform Drops",  # not implemented (trap_type 6)

    "Trap: Flaming Weapons",  # fails to cast
    "Trap: Bronze",           # can't cast on allies
}

# Death Link casts only Heroic / Mythic age powers (techtree.xml), minus
# Citadel and Smiting Gust, plus Chicken Storm.  Unmapped Trap Links roll
# from the rest.
_DEATH_LINK_TRAPS: set = {
    "Trap: Ancestors", "Trap: Chaos", "Trap: Curse", "Trap: Drought Land",
    "Trap: Earth Monster", "Trap: Locust Swarm", "Trap: Purge", "Trap: Starfall",
    "Trap: Tempest", "Trap: Thunder Burst", "Trap: Traitor", "Trap: Fei Beasts",
    "Trap: Blazing Prairie", "Trap: Corrupted Ground", "Trap: Divine Slash",
    "Trap: Dragon Typhoon", "Trap: Earthquake", "Trap: Fimbulwinter",
    "Trap: Great Flood", "Trap: Implode", "Trap: Inferno", "Trap: Lightning Storm",
    "Trap: Meteor", "Trap: Nidhogg", "Trap: Tartarian Gate", "Trap: Tornado",
    "Trap: Yinglong's Wrath", "Trap: Volcano",
    "Trap: Chicken Storm",
}



# ---------------------------------------------------------------------------
# Random_Major_Gods — vanilla god per scenario and civ groupings
# ---------------------------------------------------------------------------
_VANILLA_GODS: dict = {
    1: 2, 2: 2, 3: 2, 4: 2,               # Poseidon
    5: 1, 6: 1, 7: 1, 8: 1, 9: 1, 10: 1,  # Zeus
    11: 4, 12: 5, 13: 6, 14: 4, 15: 4,    # Isis, Ra, Set
    16: 3,                                  # Hades
    17: 5, 18: 5, 19: 4, 20: 4,            # Ra, Isis
    21: 1,                                  # Zeus
    22: 8, 23: 8,                           # Thor
    24: 9, 25: 9,                           # Loki
    26: 7, 27: 7, 28: 7,                    # Odin
    29: 8, 30: 8,                           # Thor
    31: 1, 32: 1,                           # Zeus
    # New Atlantis (APScenarioIDs 501-512)
    501: 11, 502: 10, 503: 10, 504: 10, 505: 10, 506: 10,
    507:  5, 508:  6, 509:  8, 510: 12, 511: 11, 512: 12,
    # The Golden Gift (APScenarioIDs 601-604)
    601: 8, 602: 9, 603: 9, 604: 8,
    # Pillars of the Gods (APScenarioIDs 701-709)
    701: 17, 702: 16, 703: 15, 704: 17, 705: 17, 706: 16, 707: 17,
    708: 15, 709: 17,
}
_GREEK_GODS      = frozenset({1, 2, 3, 13})
_EGYPTIAN_GODS   = frozenset({4, 5, 6})
_NORSE_GODS      = frozenset({7, 8, 9, 14})
_ATLANTEAN_GODS  = frozenset({10, 11, 12})  # Kronos, Oranos, Gaia
_CHINESE_GODS    = frozenset({15, 16, 17})  # Nuwa, Fuxi, Shennong
_JAPANESE_GODS   = frozenset({18, 19, 20})  # Amaterasu, Tsukuyomi, Susanoo
_AZTEC_GODS      = frozenset({21, 22, 23})  # Huitzilopochtli, Tezcatlipoca, Quetzalcoatl
_ALL_GODS        = _GREEK_GODS | _EGYPTIAN_GODS | _NORSE_GODS
_ALL_GODS_WITH_ATLANTIS = _ALL_GODS | _ATLANTEAN_GODS | _CHINESE_GODS | _JAPANESE_GODS | _AZTEC_GODS
_GOD_NAMES     = {
    1: "Zeus",   2: "Poseidon", 3: "Hades",
    4: "Isis",   5: "Ra",       6: "Set",
    7: "Odin",   8: "Thor",     9: "Loki",
    10: "Kronos", 11: "Oranos", 12: "Gaia",
    13: "Demeter", 14: "Freyr",
    15: "Nuwa", 16: "Fuxi", 17: "Shennong",
    18: "Amaterasu", 19: "Tsukuyomi", 20: "Susanoo",
    21: "Huitzilopochtli", 22: "Tezcatlipoca", 23: "Quetzalcoatl",
}

def _civ_of_god(god: int) -> frozenset:
    """Return the frozenset of god ids belonging to the same civilization
    as `god`.  Used by `_generate_god_assignments` (force_different_god
    branch) when we want to exclude the entire vanilla civ from the
    candidate pool."""
    if god in _GREEK_GODS:     return _GREEK_GODS
    if god in _EGYPTIAN_GODS:  return _EGYPTIAN_GODS
    if god in _ATLANTEAN_GODS: return _ATLANTEAN_GODS
    if god in _CHINESE_GODS:   return _CHINESE_GODS
    if god in _JAPANESE_GODS:  return _JAPANESE_GODS
    if god in _AZTEC_GODS:     return _AZTEC_GODS
    return _NORSE_GODS

def _round_half_up(x: float) -> int:
    """Round a non-negative float to the nearest int, .5 up (round() is banker's)."""
    return int(x + 0.5)

def _civ_of_god_name(god: int) -> str:
    """Return the civilization label ("Greek"/"Egyptian"/"Norse"/"Atlantean"/"Chinese"/"Japanese"/"Aztec")
    for a god id.  Used wherever we need the civ as a string key — e.g. into
    `_AGE_BASE_TECHS`, into `_CIV_ARCHAIC_UNITS`, or for slot_data emission."""
    if god in _GREEK_GODS:     return "Greek"
    if god in _EGYPTIAN_GODS:  return "Egyptian"
    if god in _ATLANTEAN_GODS: return "Atlantean"
    if god in _CHINESE_GODS:   return "Chinese"
    if god in _JAPANESE_GODS:  return "Japanese"
    if god in _AZTEC_GODS:     return "Aztec"
    return "Norse"


# ---------------------------------------------------------------------------
# Random_Major_Gods — minor god tech choices per (major_god_id, age_tier)
# Each entry lists [option_A, option_B]; one is chosen randomly at generation.
# age_tier: 1=Classical 2=Heroic 3=Mythic
# ---------------------------------------------------------------------------
_MINOR_GOD_TECHS: dict[tuple, list] = {
    (1,1): ["cTechClassicalAgeAthena",  "cTechClassicalAgeHermes"],
    (1,2): ["cTechHeroicAgeApollo",     "cTechHeroicAgeDionysus"],
    (1,3): ["cTechMythicAgeHera",       "cTechMythicAgeHephaestus"],
    (2,1): ["cTechClassicalAgeHermes",  "cTechClassicalAgeAres"],
    (2,2): ["cTechHeroicAgeDionysus",   "cTechHeroicAgeAphrodite"],
    (2,3): ["cTechMythicAgeHephaestus", "cTechMythicAgeArtemis"],
    (3,1): ["cTechClassicalAgeAthena",  "cTechClassicalAgeAres"],
    (3,2): ["cTechHeroicAgeApollo",     "cTechHeroicAgeAphrodite"],
    (3,3): ["cTechMythicAgeHephaestus", "cTechMythicAgeArtemis"],
    (4,1): ["cTechClassicalAgeAnubis",  "cTechClassicalAgeBast"],
    (4,2): ["cTechHeroicAgeSobek",      "cTechHeroicAgeNephthys"],
    (4,3): ["cTechMythicAgeOsiris",     "cTechMythicAgeThoth"],
    (5,1): ["cTechClassicalAgeBast",    "cTechClassicalAgePtah"],
    (5,2): ["cTechHeroicAgeSekhmet",    "cTechHeroicAgeSobek"],
    (5,3): ["cTechMythicAgeOsiris",     "cTechMythicAgeHorus"],
    (6,1): ["cTechClassicalAgePtah",    "cTechClassicalAgeAnubis"],
    (6,2): ["cTechHeroicAgeSekhmet",    "cTechHeroicAgeNephthys"],
    (6,3): ["cTechMythicAgeHorus",      "cTechMythicAgeThoth"],
    (7,1): ["cTechClassicalAgeFreyja",  "cTechClassicalAgeHeimdall"],
    (7,2): ["cTechHeroicAgeNjord",      "cTechHeroicAgeSkadi"],
    (7,3): ["cTechMythicAgeBaldr",      "cTechMythicAgeTyr"],
    (8,1): ["cTechClassicalAgeFreyja",  "cTechClassicalAgeForseti"],
    (8,2): ["cTechHeroicAgeBragi",      "cTechHeroicAgeSkadi"],
    (8,3): ["cTechMythicAgeBaldr",      "cTechMythicAgeTyr"],
    (9,1): ["cTechClassicalAgeForseti", "cTechClassicalAgeHeimdall"],
    (9,2): ["cTechHeroicAgeBragi",      "cTechHeroicAgeNjord"],
    (9,3): ["cTechMythicAgeTyr",        "cTechMythicAgeHel"],
    (13,1): ["cTechClassicalAgeAres",   "cTechClassicalAgePan"],
    (13,2): ["cTechHeroicAgeAphrodite", "cTechHeroicAgeHestia"],
    (13,3): ["cTechMythicAgeHera",      "cTechMythicAgePersephone"],
    (14,1): ["cTechClassicalAgeUllr",   "cTechClassicalAgeFreyja"],
    (14,2): ["cTechHeroicAgeAegir",     "cTechHeroicAgeBragi"],
    (14,3): ["cTechMythicAgeVidar",     "cTechMythicAgeHel"],
    (10,1): ["cTechClassicalAgePrometheus", "cTechClassicalAgeLeto"],
    (10,2): ["cTechHeroicAgeHyperion",      "cTechHeroicAgeRheia"],
    (10,3): ["cTechMythicAgeHelios",        "cTechMythicAgeAtlas"],
    (11,1): ["cTechClassicalAgePrometheus", "cTechClassicalAgeOceanus"],
    (11,2): ["cTechHeroicAgeHyperion",      "cTechHeroicAgeTheia"],
    (11,3): ["cTechMythicAgeHelios",        "cTechMythicAgeHekate"],
    (12,1): ["cTechClassicalAgeLeto",       "cTechClassicalAgeOceanus"],
    (12,2): ["cTechHeroicAgeRheia",         "cTechHeroicAgeTheia"],
    (12,3): ["cTechMythicAgeAtlas",         "cTechMythicAgeHekate"],
    # Chinese — Nuwa (15) / Fuxi (16) / Shennong (17)
    # Per Memory Files\major_and_minor_gods.docx:
    #   Fuxi:     Xuannu/Chiyou, Goumang/Nuba,   Gonggong/Huangdi
    #   Nuwa:     Xuannu/Houtu,  Goumang/Rushou, Gonggong/Zhurong
    #   Shennong: Houtu/Chiyou,  Rushou/Nuba,    Huangdi/Zhurong
    (15,1): ["cTechClassicalAgeXuannu",     "cTechClassicalAgeHoutu"],
    (15,2): ["cTechHeroicAgeGoumang",       "cTechHeroicAgeRushou"],
    (15,3): ["cTechMythicAgeGonggong",      "cTechMythicAgeZhurong"],
    (16,1): ["cTechClassicalAgeXuannu",     "cTechClassicalAgeChiyou"],
    (16,2): ["cTechHeroicAgeGoumang",       "cTechHeroicAgeNuba"],
    (16,3): ["cTechMythicAgeGonggong",      "cTechMythicAgeHuangdi"],
    (17,1): ["cTechClassicalAgeHoutu",      "cTechClassicalAgeChiyou"],
    (17,2): ["cTechHeroicAgeRushou",        "cTechHeroicAgeNuba"],
    (17,3): ["cTechMythicAgeHuangdi",       "cTechMythicAgeZhurong"],
    # Japanese — Amaterasu (18) / Tsukuyomi (19) / Susanoo (20)
    # Per Memory Files\major_and_minor_gods.docx:
    #   Amaterasu: AmeNoUzume/Minakatatomi, Hachiman/Raijin,  Takemikazuchi/Okuninushi
    #   Tsukuyomi: AmeNoUzume/InariOkami,   Hachiman/Fujin,   Watatsumi/Okuninushi
    #   Susanoo:   Minakatatomi/InariOkami, Fujin/Raijin,     Takemikazuchi/Watatsumi
    (18,1): ["cTechClassicalAgeAmeNoUzume",   "cTechClassicalAgeMinakatatomi"],
    (18,2): ["cTechHeroicAgeHachiman",        "cTechHeroicAgeRaijin"],
    (18,3): ["cTechMythicAgeTakemikazuchi",   "cTechMythicAgeOkuninushi"],
    (19,1): ["cTechClassicalAgeAmeNoUzume",   "cTechClassicalAgeInariOkami"],
    (19,2): ["cTechHeroicAgeHachiman",        "cTechHeroicAgeFujin"],
    (19,3): ["cTechMythicAgeWatatsumi",       "cTechMythicAgeOkuninushi"],
    (20,1): ["cTechClassicalAgeMinakatatomi", "cTechClassicalAgeInariOkami"],
    (20,2): ["cTechHeroicAgeFujin",           "cTechHeroicAgeRaijin"],
    (20,3): ["cTechMythicAgeTakemikazuchi",   "cTechMythicAgeWatatsumi"],
    # Aztec — Huitzilopochtli (21) / Tezcatlipoca (22) / Quetzalcoatl (23)
    # Per Memory Files\major_and_minor_gods.docx:
    #   Huitzilopochtli: Patecatl/Malinalxochitl,  Coatlicue/Itzpapalotl,   Tlaloc/Mictlantecutli
    #   Tezcatlipoca:    Malinalxochitl/Huehuecoyotl, Coyolxauhqui/Itzpapalotl, Xolotl/Mictlantecutli
    #   Quetzalcoatl:    Patecatl/Huehuecoyotl,    Coatlicue/Coyolxauhqui,  Tlaloc/Xolotl
    (21,1): ["cTechClassicalAgePatecatl",       "cTechClassicalAgeMalinalxochitl"],
    (21,2): ["cTechHeroicAgeCoatlicue",         "cTechHeroicAgeItzpapalotl"],
    (21,3): ["cTechMythicAgeTlaloc",            "cTechMythicAgeMictlantecutli"],
    (22,1): ["cTechClassicalAgeMalinalxochitl", "cTechClassicalAgeHuehuecoyotl"],
    (22,2): ["cTechHeroicAgeCoyolxauhqui",      "cTechHeroicAgeItzpapalotl"],
    (22,3): ["cTechMythicAgeXolotl",            "cTechMythicAgeMictlantecutli"],
    (23,1): ["cTechClassicalAgePatecatl",       "cTechClassicalAgeHuehuecoyotl"],
    (23,2): ["cTechHeroicAgeCoatlicue",         "cTechHeroicAgeCoyolxauhqui"],
    (23,3): ["cTechMythicAgeTlaloc",            "cTechMythicAgeXolotl"],
}

_AGE_BASE_TECHS: dict[str, dict] = {
    "Greek":     {1:"cTechClassicalAgeGreek",     2:"cTechHeroicAgeGreek",     3:"cTechMythicAgeGreek"},
    "Egyptian":  {1:"cTechClassicalAgeEgyptian",  2:"cTechHeroicAgeEgyptian",  3:"cTechMythicAgeEgyptian"},
    "Norse":     {1:"cTechClassicalAgeNorse",     2:"cTechHeroicAgeNorse",     3:"cTechMythicAgeNorse"},
    "Atlantean": {1:"cTechClassicalAgeAtlantean", 2:"cTechHeroicAgeAtlantean", 3:"cTechMythicAgeAtlantean"},
    "Chinese":   {1:"cTechClassicalAgeChinese",   2:"cTechHeroicAgeChinese",   3:"cTechMythicAgeChinese"},
    "Japanese":  {1:"cTechClassicalAgeJapanese",  2:"cTechHeroicAgeJapanese",  3:"cTechMythicAgeJapanese"},
    "Aztec":     {1:"cTechClassicalAgeAztec",     2:"cTechHeroicAgeAztec",     3:"cTechMythicAgeAztec"},
}

_SCENARIO_STARTING_AGE: dict[int, int] = {
    # Fall of the Trident
    1:1, 2:0, 3:0, 10:0, 11:1, 12:0, 21:1, 22:0, 25:1,
    4:1, 8:1, 15:1, 18:1, 23:1, 24:1, 26:1, 27:1, 29:1, 30:1,
    5:2, 6:2, 7:2, 13:2, 14:2, 17:2, 19:2, 20:2, 28:2, 31:2, 32:2,
    9:3, 16:3,
    # New Atlantis (501-512)
    501:2, 502:0, 503:2, 504:2, 505:2, 506:3,
    507:2, 508:2, 509:2, 510:2, 511:3, 512:3,
    # The Golden Gift (601-604)
    601:2, 602:2, 603:2, 604:3,
    # Pillars of the Gods (701-709)
    701:1, 702:1, 703:0, 704:2, 705:1, 706:2, 707:2, 708:3, 709:3,
}


# Vanilla minor god tech assignments per scenario (for non-random_major_gods runs).
# Includes base age tech + chosen minor god tech, in order: Classical, Heroic, Mythic.
_VANILLA_MINOR_GOD_TECHS: dict[int, list] = {
    1:  ["cTechClassicalAgeGreek",    "cTechClassicalAgeHermes"],
    4:  ["cTechClassicalAgeGreek",    "cTechClassicalAgeHermes"],
    5:  ["cTechClassicalAgeGreek",    "cTechClassicalAgeAthena",
         "cTechHeroicAgeGreek",       "cTechHeroicAgeDionysus"],
    6:  ["cTechClassicalAgeGreek",    "cTechClassicalAgeAthena"],
    7:  ["cTechClassicalAgeGreek",    "cTechClassicalAgeHermes",
         "cTechHeroicAgeGreek",       "cTechHeroicAgeDionysus"],
    8:  ["cTechClassicalAgeGreek",    "cTechClassicalAgeAthena"],
    9:  ["cTechClassicalAgeGreek",    "cTechClassicalAgeAthena",
         "cTechHeroicAgeGreek",       "cTechHeroicAgeDionysus",
         "cTechMythicAgeGreek",       "cTechMythicAgeHera"],
    11: ["cTechClassicalAgeEgyptian", "cTechClassicalAgePtah"],
    13: ["cTechClassicalAgeEgyptian", "cTechClassicalAgeAnubis",
         "cTechHeroicAgeEgyptian",    "cTechHeroicAgeNephthys"],
    14: ["cTechClassicalAgeEgyptian", "cTechClassicalAgeBast",
         "cTechHeroicAgeEgyptian",    "cTechHeroicAgeSobek"],
    15: ["cTechClassicalAgeEgyptian", "cTechClassicalAgeAnubis"],
    16: ["cTechClassicalAgeGreek",    "cTechClassicalAgeAres",
         "cTechHeroicAgeGreek",       "cTechHeroicAgeAphrodite",
         "cTechMythicAgeGreek",       "cTechMythicAgeArtemis"],
    17: ["cTechClassicalAgeEgyptian", "cTechClassicalAgeBast",
         "cTechHeroicAgeEgyptian",    "cTechHeroicAgeSekhmet"],
    18: ["cTechClassicalAgeEgyptian", "cTechClassicalAgeBast"],
    19: ["cTechClassicalAgeEgyptian", "cTechClassicalAgeBast",
         "cTechHeroicAgeEgyptian",    "cTechHeroicAgeSobek"],
    20: ["cTechClassicalAgeEgyptian", "cTechClassicalAgeBast",
         "cTechHeroicAgeEgyptian",    "cTechHeroicAgeNephthys"],
    21: ["cTechClassicalAgeGreek",    "cTechClassicalAgeHermes"],  # Zeus (vanilla god for scen 21)
    23: ["cTechClassicalAgeNorse",    "cTechClassicalAgeFreyja"],
    24: ["cTechClassicalAgeNorse",    "cTechClassicalAgeForseti"],
    25: ["cTechClassicalAgeNorse",    "cTechClassicalAgeForseti"],
    26: ["cTechClassicalAgeNorse",    "cTechClassicalAgeHeimdall"],
    27: ["cTechClassicalAgeNorse",    "cTechClassicalAgeFreyja"],
    28: ["cTechClassicalAgeNorse",    "cTechClassicalAgeFreyja",
         "cTechHeroicAgeNorse",       "cTechHeroicAgeSkadi"],
    29: ["cTechClassicalAgeNorse",    "cTechClassicalAgeForseti"],
    30: ["cTechClassicalAgeNorse",    "cTechClassicalAgeForseti"],
    31: ["cTechClassicalAgeGreek",    "cTechClassicalAgeAthena",
         "cTechHeroicAgeGreek",       "cTechHeroicAgeApollo"],
    32: ["cTechClassicalAgeGreek",    "cTechClassicalAgeAthena",
         "cTechHeroicAgeGreek",       "cTechHeroicAgeDionysus"],
    # ---------------------------------------------------------------------------
    # New Atlantis (APScenarioIDs 501-512)
    # ---------------------------------------------------------------------------
    501: ["cTechClassicalAgeAtlantean", "cTechClassicalAgePrometheus",
          "cTechHeroicAgeAtlantean",    "cTechHeroicAgeHyperion"],
    503: ["cTechClassicalAgeAtlantean", "cTechClassicalAgePrometheus",
          "cTechHeroicAgeAtlantean",    "cTechHeroicAgeHyperion"],
    504: ["cTechClassicalAgeAtlantean", "cTechClassicalAgePrometheus",
          "cTechHeroicAgeAtlantean",    "cTechHeroicAgeHyperion"],
    505: ["cTechClassicalAgeAtlantean", "cTechClassicalAgeLeto",
          "cTechHeroicAgeAtlantean",    "cTechHeroicAgeRheia"],
    506: ["cTechClassicalAgeAtlantean", "cTechClassicalAgePrometheus",
          "cTechHeroicAgeAtlantean",    "cTechHeroicAgeRheia",
          "cTechMythicAgeAtlantean",    "cTechMythicAgeAtlas"],
    507: ["cTechClassicalAgeEgyptian",  "cTechClassicalAgeBast",
          "cTechHeroicAgeEgyptian",     "cTechHeroicAgeSobek"],
    508: ["cTechClassicalAgeEgyptian",  "cTechClassicalAgeAnubis",
          "cTechHeroicAgeEgyptian",     "cTechHeroicAgeNephthys"],
    509: ["cTechClassicalAgeNorse",     "cTechClassicalAgeForseti",
          "cTechHeroicAgeNorse",        "cTechHeroicAgeSkadi"],
    510: ["cTechClassicalAgeAtlantean", "cTechClassicalAgeLeto",
          "cTechHeroicAgeAtlantean",    "cTechHeroicAgeRheia"],
    511: ["cTechClassicalAgeAtlantean", "cTechClassicalAgeOceanus",
          "cTechHeroicAgeAtlantean",    "cTechHeroicAgeHyperion",
          "cTechMythicAgeAtlantean",    "cTechMythicAgeHelios"],
    512: ["cTechClassicalAgeAtlantean", "cTechClassicalAgeOceanus",
          "cTechHeroicAgeAtlantean",    "cTechHeroicAgeRheia",
          "cTechMythicAgeAtlantean",    "cTechMythicAgeAtlas"],
    # ---------------------------------------------------------------------------
    # The Golden Gift (APScenarioIDs 601-604) — all start Heroic or Mythic
    # GG1 Thor:  Heroic start — Classical=Freyja, Heroic=Skadi
    601: ["cTechClassicalAgeNorse",    "cTechClassicalAgeFreyja",
          "cTechHeroicAgeNorse",       "cTechHeroicAgeSkadi"],
    # GG2 Loki:  Heroic start — Classical=Forseti, Heroic=Njord
    602: ["cTechClassicalAgeNorse",    "cTechClassicalAgeForseti",
          "cTechHeroicAgeNorse",       "cTechHeroicAgeNjord"],
    # GG3 Loki:  Heroic start — Classical=Heimdall, Heroic=Njord
    603: ["cTechClassicalAgeNorse",    "cTechClassicalAgeHeimdall",
          "cTechHeroicAgeNorse",       "cTechHeroicAgeNjord"],
    # GG4 Thor:  Mythic start — Classical=Freyja, Heroic=Skadi, Mythic=Tyr
    604: ["cTechClassicalAgeNorse",    "cTechClassicalAgeFreyja",
          "cTechHeroicAgeNorse",       "cTechHeroicAgeSkadi",
          "cTechMythicAgeNorse",       "cTechMythicAgeTyr"],
    # ---------------------------------------------------------------------------
    # Pillars of the Gods (APScenarioIDs 701-709) — Chinese pantheon
    # Best-effort vanilla picks (option A from _MINOR_GOD_TECHS); only consulted
    # when random_major_gods is off. 703 starts Archaic so takes no minor techs.
    # ---------------------------------------------------------------------------
    701: ["cTechClassicalAgeChinese",  "cTechClassicalAgeHoutu"],
    702: ["cTechClassicalAgeChinese",  "cTechClassicalAgeXuannu"],
    704: ["cTechClassicalAgeChinese",  "cTechClassicalAgeHoutu",
          "cTechHeroicAgeChinese",     "cTechHeroicAgeRushou"],
    705: ["cTechClassicalAgeChinese",  "cTechClassicalAgeHoutu"],
    706: ["cTechClassicalAgeChinese",  "cTechClassicalAgeXuannu",
          "cTechHeroicAgeChinese",     "cTechHeroicAgeGoumang"],
    707: ["cTechClassicalAgeChinese",  "cTechClassicalAgeHoutu",
          "cTechHeroicAgeChinese",     "cTechHeroicAgeRushou"],
    708: ["cTechClassicalAgeChinese",  "cTechClassicalAgeXuannu",
          "cTechHeroicAgeChinese",     "cTechHeroicAgeGoumang",
          "cTechMythicAgeChinese",     "cTechMythicAgeGonggong"],
    709: ["cTechClassicalAgeChinese",  "cTechClassicalAgeHoutu",
          "cTechHeroicAgeChinese",     "cTechHeroicAgeRushou",
          "cTechMythicAgeChinese",     "cTechMythicAgeHuangdi"],
}


def _fill_missing_floor_minor_gods(minor_god_full: dict, god_assignments: dict) -> dict:
    """Gives every floor tier (tier <= the scenario's starting age) a minor god.
    _VANILLA_MINOR_GOD_TECHS has no Heroic entry for scenario 6, so that tier
    got none and the player started a whole age low (Classical) with no way up
    (seen in-game).  Option A is used, as for above-floor tiers in vanilla mode.
    The client also runs this on the slot data of seeds generated before it."""
    for scenario_id, vanilla_god in _VANILLA_GODS.items():
        god_id = god_assignments.get(scenario_id, vanilla_god)
        for tier in range(1, _SCENARIO_STARTING_AGE.get(scenario_id, 0) + 1):
            options = _MINOR_GOD_TECHS.get((god_id, tier), [])
            tiers = minor_god_full.get(scenario_id, {})
            if len(options) >= 2 and tier not in tiers:
                tiers[tier] = [options[0], options[1], True]
                minor_god_full[scenario_id] = tiers
    return minor_god_full


# Random god power pools, index 0..3 = Archaic..Mythic.
_RANDOM_GP_TIER_POOLS: list[list[str]] = [
    ["Bolt", "Deconstruction", "LocustSwarm", "GreatHunt", "Shockwave", "GaiaForest",
     "Creation", "SolarShield", "BloodPact", "Tailwind"],
    ["Restoration", "Carnivora", "SpiderLair", "Eclipse",
     "ShiftingSands", "PlagueOfSerpents", "Undermine", "HealingSpring",
     "AsgardianBastion", "Vanish", "LightningWeapons", "EarthWall",
     "Swampland", "Goshinboku", "Infestation", "AgaveBloom", "Lullaby"],
    ["Traitor", "FlamingWeapons", "UnderworldPassage", "Bronze", "Curse",
     "Ancestors", "WalkingWoods", "Frost", "Chaos", "HesperidesTree",
     "Tempest", "ForestProtection", "DroughtLand", "VenomBeast",
     "ThunderBurst", "SmitingGust", "Purge", "EarthMonster", "Starfall"],
    ["LightningStorm", "Earthquake", "Meteor", "Tornado", "Nidhogg",
     "Implode", "TartarianGate", "Inferno", "GreatFlood", "YinglongsWrath",
     "BlazingPrairie", "DivineSlash", "DragonTyphoon", "Volcano",
     "MonolithOfTlaloc"],
]

# {scenario_id: {tier_index: {powers never rolled there}}}
_RANDOM_GP_BANNED: dict[int, dict[int, set[str]]] = {
    1:  {1: {"Undermine"}},  # FotT 1 Classical
    11: {1: {"Undermine"}},  # FotT 11 Classical
    16: {1: {"Undermine"}},  # FotT 16a Classical
}


def _replace_banned_god_powers(assignments: dict, seed: str = "") -> dict:
    """Rerolls banned random god powers in seeds generated before the ban.
    Deterministic per seed, so every reconnect writes the same power."""
    for scenario_id, tiers in _RANDOM_GP_BANNED.items():
        powers = assignments.get(scenario_id)
        if not powers:
            continue
        for tier, banned in tiers.items():
            if tier < len(powers) and powers[tier] in banned:
                pool = [gp for gp in _RANDOM_GP_TIER_POOLS[tier] if gp not in banned]
                powers[tier] = random.Random(f"{seed}:{scenario_id}:{tier}").choice(pool)
    return assignments


# ---------------------------------------------------------------------------
# Scenario-key bundling — sphere-1 scenarios (no logical requirements) per
# campaign. Used to seed the precollected starter bundle so the player
# always has something they can immediately play.
# ---------------------------------------------------------------------------
_SPHERE_ONE_BY_CAMPAIGN: dict[str, list[int]] = {
    "FOTT_GREEK":    [1, 9, 10],
    "FOTT_EGYPTIAN": [11, 16],
    "FOTT_NORSE":    [25, 29],
    "FOTT_FINAL":    [],
    "NEW_ATLANTIS":  [506],
    "GOLDEN_GIFT":   [604],
}

# Campaigns the starting_scenarios option offers, in option order.  A seed
# whose chosen one is disabled starts in the first of these still enabled,
# and in another campaign only when none is.
_STARTING_CAMPAIGNS: dict[int, Campaigns.aomCampaignData] = {
    StartingScenarios.option_greek:        Campaigns.aomCampaignData.FOTT_GREEK,
    StartingScenarios.option_egyptian:     Campaigns.aomCampaignData.FOTT_EGYPTIAN,
    StartingScenarios.option_norse:        Campaigns.aomCampaignData.FOTT_NORSE,
    StartingScenarios.option_new_atlantis: Campaigns.aomCampaignData.NEW_ATLANTIS,
}

# total_missions pick weight for a scenario whose campaign has no pick yet
# (others weigh 1).  At 3, all campaigns with 10 picks drop Golden Gift ~13% of
# seeds instead of ~40%, and Egyptian/Norse ~1% instead of ~10%.
_UNPICKED_CAMPAIGN_WEIGHT = 3.0

# Seed sizing (aomWorld._fit_progression).  Fill needs progression-capable
# checks for the whole progression pool plus a slack share of it: the larger
# share below _BIG_SEED_SCENARIOS kept scenarios (FotT 32 aside), the smaller
# from there.  Its budget is the pool those checks hold with that slack.
_PROGRESSION_SLACK = 0.5
_BIG_SEED_SCENARIOS = 8
_BIG_SEED_SLACK = 0.3
# The pool is trimmed at random toward the budget: always at least this share
# of the removable items, each removal keeping every gate in logic at the
# first margin, then at each next margin only while still over budget.
_TRIM_MIN_SHARE = 0.25
_TRIM_MARGINS = (1.25, 1.10, 1.00)
# Unit unlocks every civ keeps as progression after the trim, when it has them:
# (human, myth).  Seeds under _TINY_SEED_MISSIONS missions (32 aside) keep the
# tiny floor and make every other unit unlock useful.
_UNIT_FLOOR = (1, 2)
_TINY_SEED_MISSIONS = 3
_TINY_SEED_UNIT_FLOOR = (1, 1)

# Chance, by mission count (32 aside), that the first mission comes from every
# start-campaign mission one starting item can open, not only the
# _SPHERE_ONE_BY_CAMPAIGN openers; _seed_start supplies that item.
_WIDE_START_CHANCE = {1: 1.0, 2: 1.0, 3: 0.6, 4: 0.25}
# Human unlocks the floor takes last: siege, not an army (AbstractSiegeWeapon).
_SIEGE_UNLOCKS = frozenset({"Can train Cheiroballista", "Can train Fire Archer"})
# Victory Bonus checks cover any shortfall, and give the start a slot in logic
# for every gate item plus the spare, up to the max (fill places gate items
# last).  Scenarios beatable at the start get this many bonus checks per one
# an early scenario gets (points gate up to a third of FotT 32's); deeper ones
# get some only once those are full.
_START_ROOM_SPARE = 2
_START_ROOM_MAX = 8
_BONUS_START_SHARE = 2
_BONUS_EARLY_SHARE_OF_32 = 1 / 3

# Points gates scale with seed size (aomWorld.points_scale): (kept scenarios
# besides 32, share of each gate), linear between rows.  Small seeds can't
# carry full gates; big ones carry so many points that gates must rise to stay
# what holds the late scenarios back.
_POINTS_SHARE_BY_SIZE = ((1, 0.3), (7, 1.0), (14, 1.0), (30, 1.5), (47, 1.5))

def _points_share(kept: int) -> float:
    """Share of each points gate a seed keeping `kept` scenarios besides 32
    plays at, from _POINTS_SHARE_BY_SIZE."""
    rows = _POINTS_SHARE_BY_SIZE
    kept = min(max(kept, rows[0][0]), rows[-1][0])
    for (n0, s0), (n1, s1) in zip(rows, rows[1:]):
        if kept <= n1:
            return s0 + (s1 - s0) * (kept - n0) / (n1 - n0)
    return rows[-1][1]


# Random gods come from at most one civ per this many kept scenarios (32
# included), so small seeds carry fewer civs' unlock items.
_SCENARIOS_PER_CIV = 4

# The first this many non-progression items are all useful before useful and
# filler alternate, so small seeds still get useful items.
_USEFUL_FIRST = 15

# Small seeds are topped up to this many filler/useful items usable on FotT 32
# (about what a 10-mission seed holds), on check bonus checks.
_FOTT32_USABLE_TARGET = 46
_PROG_WONDER_COPIES = 6
_FOTT32_STACKABLE = (Items.StartingResourcesLarge, Items.PassiveIncomeLarge, Items.PassiveIncome)

# One seed in this many is a Wonder Route seed: scenario 32 needs 5 Progressive
# Wonders (made progression) instead of the Mythic Age.
_WONDER_ROUTE_ODDS = 20
_WONDER_ROUTE_COPIES = 5


# ---------------------------------------------------------------------------
# Archaic-age units enabled by the scenario editor per vanilla god/civ.
# These need to be explicitly forbidden if the assigned god differs.
# ---------------------------------------------------------------------------

# Units specific to a particular Greek major god (not available to other Greek gods)
_GOD_SPECIFIC_ARCHAIC_UNITS: dict[int, list] = {
    1: ["Jason", "Myrmidon"],          # Zeus
    2: ["Theseus", "Hetairos"],        # Poseidon
    3: ["Ajax", "Gastraphetoros"],     # Hades
    13: ["Orpheus", "Iolaus", "Icarus", "Midas", "AmazonArcher", "HarpyMyth"],  # Demeter
}

# Civ-wide archaic units (available for any major god of that civ)
_CIV_ARCHAIC_UNITS: dict[str, list] = {
    "Greek":     ["Pegasus", "VillagerGreek"],
    "Egyptian":  ["Mercenary", "Priest", "Pharaoh", "VillagerEgyptian"],
    "Norse":     ["Berserk", "Hersir", "VillagerDwarf", "VillagerNorse"],
    "Atlantean": ["Oracle", "VillagerAtlantean"],
    "Chinese":   ["Pioneer", "Sage", "Kuafu", "SkyLantern", "VillagerChinese"],
    "Japanese":  ["Miko", "Bushi", "OnnaMusha", "Daimyo", "Onmyoji", "VillagerJapanese"],
    "Aztec":     ["WarriorPriest", "VillagerAztec"],
}

def _compute_archaic_forbids(vanilla_god_id: int, assigned_god_id: int) -> list:
    """Returns the list of proto unit names to forbid when the assigned god
    differs from the vanilla god."""
    vanilla_civ  = _civ_of_god_name(vanilla_god_id)
    assigned_civ = _civ_of_god_name(assigned_god_id)
    forbid: list = []

    # Forbid vanilla god-specific units if god changed
    if assigned_god_id != vanilla_god_id:
        forbid.extend(_GOD_SPECIFIC_ARCHAIC_UNITS.get(vanilla_god_id, []))

    # Forbid all vanilla civ-wide archaic units if civ changed
    if assigned_civ != vanilla_civ:
        forbid.extend(_CIV_ARCHAIC_UNITS.get(vanilla_civ, []))

    return forbid

class aomWorld(World):
    web = aomWebWorld()
    """
    Age of Mythology Retold — Fall of the Trident Archipelago world.

    32 scenarios across Greek, Egyptian, Norse, and Final campaign sections.
    Sections unlock independently. Each scenario has its own age and point
    requirements. Beat scenarios to earn items and advance toward Atlantis.
    """

    game = AOMR
    options_dataclass = AomOptions
    options: AomOptions
    topology_present = True
    ut_can_gen_without_yaml = True

    # Bump on every release.  The client logs this at connect so support can
    # verify which apworld build produced a log without asking the player.
    apworld_version = "1.4.3"

    item_names = set(item.item_name for item in Items.aomItemData)
    location_names = set(location.global_name() for location in Locations.aomLocationData)

    item_name_to_id = Items.item_name_to_id
    item_id_to_name = Items.item_id_to_name
    location_name_to_id = Locations.location_name_to_id
    location_id_to_name = Locations.location_id_to_name

    def create_regions(self) -> None:
        """Archipelago hook — delegates to `regions/Regions.py::create_regions`,
        which builds the menu/region/location graph for this player slot."""
        Regions.create_regions(self.multiworld, self.player)

    def _starting_campaign(self) -> Campaigns.aomCampaignData:
        """Resolve which campaign the player begins with — used by
        `create_items()` to precollect that campaign's section unlock and by
        Rules.py to gate Final-section access in beat_70_percent_of_missions mode.
        Honors `_fallback_start_campaign` if `generate_early()` redirected
        away from a disabled-by-YAML campaign."""
        fallback = getattr(self, "_fallback_start_campaign", None)
        if fallback is not None:
            return fallback
        return _STARTING_CAMPAIGNS.get(int(self.options.starting_scenarios.value),
                                       Campaigns.aomCampaignData.FOTT_GREEK)

    def _final_mode(self) -> int:
        """Return the FinalScenarios option value — controls whether the Final
        section is gated by the Atlantis Key item or by completion-count of
        non-final scenarios.  Read by `create_items()` and `Rules.py`."""
        return int(self.options.final_scenarios.value)

    def create_item(self, name: str) -> Item:
        """Archipelago hook — convert an item name string into an `Item`
        object owned by this player.  Looks up classification from
        `Items.item_type_to_classification` and id from the item's data
        record.  Called from many places — `create_items` for the main pool,
        and by Rules.py for forced placements (Victory, Gem, ProgressiveShopInfo)."""
        item = Items.NAME_TO_ITEM[name]
        return Item(
            item.item_name,
            Items.item_type_to_classification[item.type_data],
            item.id,
            self.player,
        )

    def get_filler_item_name(self) -> str:
        """Archipelago hook — return the name of an arbitrary filler item.
        Called by the multiworld when it needs to pad an item pool.
        Excludes Gem because gems are locked to Victory locations by
        `Rules.place_gems()` and must not appear at non-victory slots."""
        # Exclude Gem: gems are locked to Victory locations by place_gems() and
        # should never appear as padding filler at objective/relic locations.
        # Prefer the pool snapshotted by create_items — it is already filtered
        # by campaign/civ/hero-ability exclusions, so framework filler requests
        # can't mint items for civs this slot never activated.  Fall back to
        # the global table only if called before create_items ran.
        non_gem = getattr(self, "_filler_name_pool", None)
        if not non_gem:
            non_gem = [item.item_name for item in Items.filler_items
                       if not isinstance(item.type, Items.Gem)]
        # Never a Gem, even with gems_as_filler: the shop is sized in
        # generate_early for an exact gem total, and framework filler requests
        # come too late to grow it.
        return self.random.choice(non_gem)

    def generate_early(self) -> None:
        """Archipelago hook — runs once before regions/items/rules are built.
        Reads YAML options and produces all derived per-world tables that
        downstream stages and the slot_data payload depend on:

          * `excluded_civs`            — civs the player opted out of
          * `_allowed_god_ids`         — gods available for random_major_gods
          * `god_assignments`          — random major god per scenario
          * `minor_god_assignments`    — floor base+minor age techs per scenario
          * `minor_god_full`           — chosen+rejected per tier per scenario
          * `archaic_forbids`          — archaic units to forbid at scenario start
          * `gem_shop_enabled` + assignments
          * `relicsanity_enabled`
          * `disabled_campaigns`
          * `_fallback_start_campaign` (only if starting campaign was disabled)
          * `god_power_assignments`    — random GP per tier per scenario

        Order matters — the random-driven generators are deterministic with
        respect to `self.random`, and re-ordering would invalidate existing
        seeds for in-progress runs."""
        self._setup_ut_regen()
        _rmg_on = bool(self.options.random_major_gods.value)

        # Own RNG so the roll leaves self.random's stream untouched.
        self.wonder_route = random.Random(
            f"{self.ut_seed}:wonder_route"
        ).randrange(_WONDER_ROUTE_ODDS) == 0
        if self.wonder_route:
            logger.info("AoMR: Wonder Route seed: scenario 32 needs "
                        f"{_WONDER_ROUTE_COPIES} Progressive Wonders.")

        # Compute excluded civilizations from per-pantheon boolean options.
        # Only applies when random_major_gods is enabled.
        _CIV_GODS = {"Greek": set(_GREEK_GODS), "Egyptian": set(_EGYPTIAN_GODS), "Norse": set(_NORSE_GODS), "Atlantean": set(_ATLANTEAN_GODS), "Chinese": set(_CHINESE_GODS), "Japanese": set(_JAPANESE_GODS), "Aztec": set(_AZTEC_GODS)}
        if _rmg_on:
            self.excluded_civs: frozenset[str] = frozenset(
                civ for civ, opt in [
                    ("Greek",    self.options.shuffle_greek_major_gods),
                    ("Egyptian", self.options.shuffle_egyptian_major_gods),
                    ("Norse",    self.options.shuffle_norse_major_gods),
                    ("Atlantean",self.options.shuffle_atlantean_major_gods),
                    ("Chinese",  self.options.shuffle_chinese_major_gods),
                    ("Japanese", self.options.shuffle_japanese_major_gods),
                    ("Aztec",    self.options.shuffle_aztec_major_gods),
                ] if not bool(opt.value)
            )
            # Validation: at least one pantheon must be active
            if len(self.excluded_civs) == 7:
                raise OptionError(
                    "AoMR Archipelago: All pantheons are disabled. "
                    "Set at least one pantheon to true in your options YAML "
                    "(shuffle_greek_major_gods, shuffle_egyptian_major_gods, "
                    "shuffle_norse_major_gods, shuffle_atlantean_major_gods, "
                    "shuffle_chinese_major_gods, shuffle_japanese_major_gods, "
                    "or shuffle_aztec_major_gods)."
                )
        else:
            self.excluded_civs = frozenset()
        self._allowed_god_ids: set[int] = set(_ALL_GODS_WITH_ATLANTIS) - {
            g for civ in self.excluded_civs for g in _CIV_GODS.get(civ, set())
        }
        # Old YAMLs use disable_demeter_freyr; fold it in so the spoiler shows the real setting.
        if bool(self.options.disable_demeter_freyr.value):
            self.options.shuffle_demeter_freyr.value = 0
        if not bool(self.options.shuffle_demeter_freyr.value):
            self._allowed_god_ids -= {13, 14}

        if _rmg_on:
            self.god_assignments: dict[int, int] = self._generate_god_assignments()
        else:
            self.god_assignments = {}

        # Disabled-campaign set: campaigns can be opted out via YAML.
        # FOTT_FINAL is always enabled (its scenarios are the goal).
        #
        # ADDING A CAMPAIGN — every optional campaign MUST be wired here.  This
        # set is the single source of truth that Regions.py, Locations.py,
        # Rules.py, create_items (pool sizing), the keyring assignment and
        # fill_slot_data all consult to skip a campaign's scenarios/locations.
        # A campaign that has a `<name>_campaign` YAML toggle but is NOT added
        # to this set will be force-generated regardless of the option (its
        # scenarios, locations, keys and pool slots all materialize), inflating
        # item-placement load and silently ignoring the player's choice.  Add a
        # matching `if not bool(self.options.<opt>.value): ...add(<CAMPAIGN>)`
        # line below, then make sure the campaign appears in aomCampaignData,
        # aomScenarioData and the location tables.
        from .locations.Campaigns import aomCampaignData
        self.disabled_campaigns: set[aomCampaignData] = set()
        if not bool(self.options.fott_greek_campaign.value):
            self.disabled_campaigns.add(aomCampaignData.FOTT_GREEK)
        if not bool(self.options.fott_egyptian_campaign.value):
            self.disabled_campaigns.add(aomCampaignData.FOTT_EGYPTIAN)
        if not bool(self.options.fott_norse_campaign.value):
            self.disabled_campaigns.add(aomCampaignData.FOTT_NORSE)
        if not bool(self.options.new_atlantis_campaign.value):
            self.disabled_campaigns.add(aomCampaignData.NEW_ATLANTIS)
        if not bool(self.options.golden_gift_campaign.value):
            self.disabled_campaigns.add(aomCampaignData.GOLDEN_GIFT)
        # HOTFIX: Pillars of the Gods is not fully wired yet — force-disable
        # regardless of the YAML option.  Revert to the option check below
        # (uncomment) when the campaign is ready to ship.
        # if not bool(self.options.pillars_of_the_gods.value):
        #     self.disabled_campaigns.add(aomCampaignData.PILLARS_OF_THE_GODS)
        self.disabled_campaigns.add(aomCampaignData.PILLARS_OF_THE_GODS)
        if not any(bool(o.value) for o in (
                self.options.fott_greek_campaign, self.options.fott_egyptian_campaign,
                self.options.fott_norse_campaign, self.options.new_atlantis_campaign,
                self.options.golden_gift_campaign)):
            raise OptionError(
                "AoMR Archipelago: All campaigns are disabled. Set at least one of "
                "fott_greek_campaign, fott_egyptian_campaign, fott_norse_campaign, "
                "new_atlantis_campaign or golden_gift_campaign to true in your options YAML."
            )

        # If the chosen starting campaign is disabled, fall back to the first
        # enabled starting campaign, else to any enabled campaign.
        _start = self._starting_campaign()
        if _start in self.disabled_campaigns:
            _others = [c for c in aomCampaignData
                       if c not in _STARTING_CAMPAIGNS.values() and c != aomCampaignData.FOTT_FINAL]
            for _fallback in [*_STARTING_CAMPAIGNS.values(), *_others]:
                if _fallback not in self.disabled_campaigns:
                    self._fallback_start_campaign = _fallback
                    break

        # Per-scenario exclusion set (global_numbers).  An excluded scenario
        # behaves like one in a disabled campaign: no region, no locations, no
        # scenario key, no completion event.  Every aomScenarioData loop that
        # honors disabled_campaigns also skips these numbers.  The client locks
        # excluded scenarios in game (APExcluded<id>), so they can't be played
        # even when their campaign is unlocked.
        from .locations.Scenarios import aomScenarioData as _ScenData
        self.excluded_scenarios: set[int] = set()
        if bool(self.options.exclude_scenario_30.value):
            self.excluded_scenarios.add(_ScenData.FOTT_30.global_number)
        self._pick_scenarios()
        if _rmg_on:
            self._concentrate_civs()

        # Effective civ exclusion: union of YAML-opted-out civs and civs that
        # play none of this seed's scenarios.  Such a civ's progression items
        # (age unlocks, myth-unit progression, unit unlocks) would be pure dead
        # weight, eating progression-legal slots and tightening the squeeze, so
        # create_items drops them like YAML-excluded civs.  With
        # random_major_gods off each scenario plays its vanilla god.
        _seed_gods = self.god_assignments if _rmg_on else _VANILLA_GODS
        _assigned_civs = {
            _civ_of_god_name(_seed_gods[s.global_number]) for s in _ScenData
            if s.campaign not in self.disabled_campaigns
            and s.global_number not in self.excluded_scenarios
            and s.global_number in _seed_gods
        }
        _all_civs = {"Greek", "Egyptian", "Norse", "Atlantean",
                     "Chinese", "Japanese", "Aztec"}
        _auto_excluded = (_all_civs - _assigned_civs) - set(self.excluded_civs)
        self.effective_excluded_civs: frozenset[str] = frozenset(
            self.excluded_civs | (_all_civs - _assigned_civs)
        )
        if _auto_excluded:
            logger.info(
                "AoMR: auto-excluded civs that play none of this seed's "
                f"scenarios: {sorted(_auto_excluded)}. Their age unlocks, "
                "myth-unit progression, and unit items are dropped from the pool."
            )
        self.minor_god_assignments: dict[int, list] = self._generate_minor_god_assignments()
        self.minor_god_full: dict[int, dict]        = _fill_missing_floor_minor_gods(
            self._generate_minor_god_full(), self.god_assignments)
        self.archaic_forbids: dict[int, list]       = self._generate_archaic_forbids()
        self.gem_shop_enabled: bool = bool(self.options.gem_shop.value)

        # Relicsanity flag — read once so Regions/Rules/create_items can branch on it.
        self.relicsanity_enabled: bool = bool(self.options.relicsanity.value)

        # Optional-objective-sanity flag — Regions.py filters OPTIONAL_OBJECTIVE
        # locations out when off, and the location counts below honor it.
        # HOTFIX: forced off until optional-objective checks are player-ready;
        # restore `bool(self.options.optional_objectives_are_locations.value)`.
        self.optional_objectives_enabled: bool = False

        # Local-filler staging list: filler items destined for local-only
        # placement are collected here during create_items, then placed by
        # pre_fill via fast_fill into this player's own unfilled locations.
        self.local_filler_items: list[Item] = []

        # Shop generation.  Sized by the seed's gem count, so it runs after the
        # campaign / scenario exclusions.  Everything before _plan_shop_layout
        # is option-only (no RNG draws).
        # Gems: one per Victory that place_gems locks a Gem onto.
        self.shop_gem_count: int = sum(
            1 for s in _ScenData
            if s != _ScenData.FOTT_32
            and s.campaign not in self.disabled_campaigns
            and s.global_number not in self.excluded_scenarios
        )
        # gems_as_filler: create_items turns filler into Gems, so the shop is
        # sized for them here, before the pool exists.
        self.filler_gem_count: int = 0
        if self.gem_shop_enabled and bool(self.options.gems_as_filler.value):
            self.filler_gem_count = self._estimate_filler_gems(self.shop_gem_count)
        self.shop_gem_count += self.filler_gem_count
        self.shop_small_seed: bool = self.shop_gem_count <= Locations.SMALL_SEED_MAX_GEMS
        # Small seeds open only as many shops as can each offer 2+ buttons.
        self.shop_open_tiers: int = len(Locations.PROGRESSIVE_INFO_TIERS)
        if self.shop_small_seed:
            self.shop_open_tiers = min(self.shop_open_tiers, max(1, self.shop_gem_count // 2))
            if self.shop_gem_count < Locations.SHOP_D_MIN_GEMS:
                self.shop_open_tiers = min(self.shop_open_tiers, 3)
        self.shop_scale: float = min(1.0, self.shop_gem_count / Locations.SHOP_FULL_SCALE_GEMS)
        self.wins_to_open_shop_eff: int = self._effective_wins_to_open_shop()

        # Starting Progressive Shop Info (option + start_inventory_from_pool +
        # start_inventory, capped at 4) removes that many Better Shop
        # Information buttons, last shop first.  Small seeds get 1-3 free
        # levels as a floor.  PSI never lives in itempool
        # (place_progressive_shop_info locks it), so the from_pool entry is
        # popped and precollected in create_items, like Gems.
        self.removed_shop_slots: set[str] = set()
        self.starting_psi_to_precollect: int = 0
        self.active_psi_tiers: list[str] = list(Locations.PROGRESSIVE_INFO_TIERS)
        self.shop_layout: dict[str, tuple[int, int]] = {}
        self.shop_active_item_ids: list[int] = []
        if self.gem_shop_enabled:
            _psi_name = Items.aomItemData.PROGRESSIVE_SHOP_INFO.item_name
            _opt_psi  = int(self.options.starting_shop_info.value)
            _pool_psi = 0
            sifp = getattr(self.options, "start_inventory_from_pool", None)
            sifp_val = getattr(sifp, "value", None) if sifp else None
            if isinstance(sifp_val, dict):
                _pool_psi = int(sifp_val.pop(_psi_name, 0) or 0)
            _si_psi = int(self.options.start_inventory.value.get(_psi_name, 0) or 0)
            _free_psi = 0
            if self.shop_small_seed:
                _free_psi = min(3, 1 + (Locations.SMALL_SEED_MAX_GEMS - self.shop_gem_count) // 4)
            if (self.shop_gem_count < len(Locations.PROGRESSIVE_INFO_TIERS) + 1
                    or self.shop_gem_count <= sum(self._shop_item_button_floor().values())):
                # So few gems that every button should sell items.
                _free_psi = len(Locations.PROGRESSIVE_INFO_TIERS)
            _free_psi = max(_free_psi, len(Locations.PROGRESSIVE_INFO_TIERS) - self.shop_open_tiers)
            n_psi = min(len(self.active_psi_tiers), max(_free_psi, _opt_psi + _pool_psi + _si_psi))
            self.starting_psi_to_precollect = max(0, n_psi - _si_psi)
            removed_psi_tiers = list(reversed(self.active_psi_tiers))[:n_psi]
            self.active_psi_tiers = [t for t in self.active_psi_tiers
                                     if t not in removed_psi_tiers]
            self.removed_shop_slots.update(f"{t}_HINT_1" for t in removed_psi_tiers)

            self.shop_layout = self._plan_shop_layout()
            self.shop_obelisk_assignments, self.shop_progression_slots = (
                self._generate_shop_assignments()
            )
        else:
            self.shop_obelisk_assignments = {}
            self.shop_progression_slots   = {}

        # Multiworld-size point-threshold scale: eases per-scenario point gates
        # in large asyncs (where filler point items are spread thin) while
        # preserving the gradient.  Read by Rules.set_scenario_age_and_point_rules
        # and the client's reachability replica (via slot_data).
        self.points_scale: float = Rules._multiworld_scale_factor(self.ut_players)
        _kept_n = sum(1 for s in self._kept_scenarios() if s.global_number != 32)
        self.progression_slack = (_BIG_SEED_SLACK if _kept_n >= _BIG_SEED_SCENARIOS
                                  else _PROGRESSION_SLACK)
        self.points_scale *= _points_share(_kept_n)
        self.points_caps: dict[int, float] = {}

        # beat_70_percent_of_missions: the Final section opens after 70% (nearest
        # whole number, .5 up, at least 1) of the kept non-Final scenarios are beaten.
        self.final_threshold = 0
        if int(self.options.final_scenarios.value) == FinalScenarios.option_beat_70_percent_of_missions:
            from .locations.Scenarios import aomScenarioData
            enabled_scenario_count = sum(
                1 for s in aomScenarioData
                if s.campaign not in self.disabled_campaigns
                and s.campaign != aomCampaignData.FOTT_FINAL
                and s.global_number not in self.excluded_scenarios
            )
            self.final_threshold = max(1, _round_half_up(enabled_scenario_count * 7 / 10))

            # Feasibility clamp (coarse pre-pass).  Replay the per-scenario
            # reachability rules with EVERY catalog item held (99 copies each) —
            # an upper bound on what fill could ever make completable.  Scenarios
            # still out of logic here can NEVER be completed no matter how fill
            # places items (e.g. a god draw whose scenario-32 civ can't reach the
            # age its gate needs), so clamp x down to that ceiling instead of
            # failing hours into fill with an opaque "Game appears as unbeatable".
            #
            # This pass OVERCOUNTS: 99-of-everything feeds count_points far more
            # points than the finite real pool grants, so point-gated scenarios
            # the real pool can't satisfy still read reachable.  A second,
            # authoritative clamp in create_items() (see _reclamp_final_threshold)
            # re-runs this with the ACTUAL pool counts once the pool exists and
            # tightens x further.  This pass stays as a cheap early reject for the
            # structurally-impossible cases (bad god draw) that don't need the
            # pool to detect.
            from .items import Items as _Items
            _max_state = {name: 99 for name in _Items.item_name_to_id}
            max_reach = max(1, self._max_reachable_nonfinal_scenarios(_max_state))
            if self.final_threshold > max_reach:
                logger.warning(
                    f"AoMR: only {max_reach} scenarios are completable even "
                    "with every item under this seed's god assignment "
                    f"(70% threshold={self.final_threshold}). Lowering the "
                    f"threshold to {max_reach} so the Final section can actually unlock."
                )
                self.final_threshold = max_reach

        # Pre-determined random god powers per scenario per tier (uses self.random
        # for deterministic regeneration). Must run after disabled_campaigns is set.
        self.god_power_assignments: dict[int, list[str]] = self._generate_god_power_assignments()

        # Scenario-key bundling — must run after disabled_campaigns is set (so we
        # only bundle scenarios in active campaigns) and after god_assignments
        # (not strictly needed but keeps RNG ordering predictable).
        self._generate_keyring_assignments()

        # `start_inventory_from_pool: Gem: N` support — Gems are force-placed
        # by Rules.place_gems and never live in itempool, so AP's default
        # processing emits a "tried to remove items that don't exist" warning
        # and does nothing.  We intercept here: precollect N Gems via
        # create_items + skip N Victory placements via place_gems so the
        # economy stays balanced (N earned gems get swapped for filler in the
        # pool, player starts with those N gems instead).
        self.starting_gems_from_pool: int = 0
        if self.gem_shop_enabled:
            sifp = getattr(self.options, "start_inventory_from_pool", None)
            sifp_val = getattr(sifp, "value", None) if sifp else None
            if isinstance(sifp_val, dict):
                _n = int(sifp_val.get("Gem", 0) or 0)
                if _n > 0:
                    self.starting_gems_from_pool = _n
                    # Pop the entry so AP's own start_inventory_from_pool pass
                    # doesn't warn about a non-pool item — we handle precollect
                    # + Victory swap ourselves below.
                    sifp_val.pop("Gem", None)

        # Shop E (gem sink) — only enabled when the gem pool can afford every
        # A-D slot plus every E card.  Must run after gem_shop_enabled and
        # disabled_campaigns are settled.
        self._generate_shop_e()
        # Filler Gems may land in shops A-D only when victory Gems alone buy
        # every A-D button; otherwise a Gem inside a button could leave that
        # button unbuyable once the player runs dry.
        self.filler_gems_in_shops: bool = bool(
            self.filler_gem_count and self.shop_e_enabled
            and self.shop_gem_count - self.filler_gem_count >= self.shop_ad_cost()
        )

    _UT_SKIP_OPTIONS = frozenset({"item_links", "plando_items"})

    def _setup_ut_regen(self) -> None:
        """Universal Tracker: a normal generation records an RNG seed, the
        player count and every option, and reseeds self.random from that seed.
        A UT re-gen (no YAML needed) restores all three from slot_data, so
        every scenario pick, god draw, key ring, bonus check and points gate
        comes out the same as the real seed."""
        passthrough = getattr(self.multiworld, "re_gen_passthrough", {}).get(self.game)
        if passthrough and "ut_seed" in passthrough:
            self.ut_seed = int(passthrough["ut_seed"])
            self.ut_players = int(passthrough["ut_players"])
            for name, value in passthrough["ut_options"].items():
                opt = getattr(self.options, name, None)
                if opt is None or name in self._UT_SKIP_OPTIONS:
                    continue
                if isinstance(opt.value, set):
                    value = set(value)
                opt.value = value
        else:
            self.ut_seed = self.random.getrandbits(64)
            self.ut_players = self.multiworld.players
        self.ut_options = {
            name: (sorted(opt.value) if isinstance(opt.value, set) else copy.deepcopy(opt.value))
            for name, opt in vars(self.options).items()
            if name not in self._UT_SKIP_OPTIONS
        }
        self.random.seed(self.ut_seed)

    @staticmethod
    def interpret_slot_data(slot_data: dict) -> dict:
        return slot_data

    def _estimate_filler_gems(self, victory_gems: int = 0) -> int:
        """10% (min 1) of the pool filler create_items will build.  The shop
        must be sized before the pool exists, so the filler count is
        estimated from the pool's location count: useful + progression items
        take ~60% of a small pool and saturate near 122 slots, and traps
        replace filler at trap_percentage.  The extra Gems can open another
        small-seed shop (15+ more slots), so this repeats until stable."""
        trap_share = self.options.trap_percentage.value / 100
        n = 0
        for _ in range(5):
            total = victory_gems + n
            open_tiers = len(Locations.PROGRESSIVE_INFO_TIERS)
            if total <= Locations.SMALL_SEED_MAX_GEMS:
                open_tiers = min(open_tiers, max(1, total // 2))
                if total < Locations.SHOP_D_MIN_GEMS:
                    open_tiers = min(open_tiers, 3)
            pool = len(self._checks()) - 1 - victory_gems + Locations.ITEMS_PER_SHOP * open_tiers
            filler = max(0.4 * pool, pool - 122) * (1 - trap_share)
            new_n = max(1, _round_half_up(filler / 10))
            if new_n == n:
                break
            n = new_n
        return n

    def _opens_with_one_item(self, n: int, scale: float) -> bool:
        """Whether scenario `n`, entered at the start, is beatable with no
        item or with one logic item, at points scale `scale`."""
        skip = (Items.Victory, Items.Campaign, Items.FinalUnlock, Items.ScenarioKey,
                Items.KeyRing, Items.TitanAgeUnlock)
        from .locations.Scenarios import aomScenarioData
        others = {s.global_number for s in aomScenarioData} - {n}

        def beatable(counts: dict) -> bool:
            return Rules.compute_scenarios_in_logic(
                received_counts=counts, god_assignments=self.god_assignments or {},
                campaign_unlocked_by_id={c.id: True for c in Campaigns.aomCampaignData},
                scenario_to_gate_id={}, held_gate_ids=set(), max_keys_on_keyrings=0,
                trap_percentage=int(self.options.trap_percentage.value),
                excluded_scenario_numbers=others, multiworld_scale=scale,
                wonder_route=self.wonder_route).get(n, False)

        return beatable({}) or any(
            beatable({name: 1}) for name, it in Items.NAME_TO_ITEM.items()
            if not isinstance(it.type, skip))

    def _pick_scenarios(self) -> None:
        """total_missions: keep a random subset of the eligible scenarios
        (every enabled, non-excluded one but 32, which is always kept) and add
        the rest to excluded_scenarios.  One scenario playable from the start
        is always kept; every other pick is uniform per scenario, except that
        scenarios from a campaign with no pick yet weigh _UNPICKED_CAMPAIGN_WEIGHT,
        so whole campaigns drop out less often.  A campaign left with no
        scenario is disabled like a YAML-disabled one."""
        from .locations.Scenarios import aomScenarioData
        eligible = [
            s for s in aomScenarioData
            if s != aomScenarioData.FOTT_32
            and s.campaign not in self.disabled_campaigns
            and s.global_number not in self.excluded_scenarios
        ]
        cap = int(self.options.total_missions.value)
        if len(eligible) <= cap:
            return
        start = self._starting_campaign()
        entries = [s for s in eligible
                   if s.global_number in _SPHERE_ONE_BY_CAMPAIGN.get(start.name, [])]
        wide_start = cap in _WIDE_START_CHANCE and self.random.random() < _WIDE_START_CHANCE[cap]
        if wide_start:
            scale = Rules._multiworld_scale_factor(self.ut_players) * _points_share(cap)
            wide = [s for s in eligible if s.campaign == start
                    and self._opens_with_one_item(s.global_number, scale)]
            entries = wide or entries
        if not entries:
            _start_entries = {n for c in _STARTING_CAMPAIGNS.values()
                              for n in _SPHERE_ONE_BY_CAMPAIGN.get(c.name, [])}
            entries = [s for s in eligible if s.global_number in _start_entries]
        if not entries:
            _all_entries = {n for ids in _SPHERE_ONE_BY_CAMPAIGN.values() for n in ids}
            entries = [s for s in eligible if s.global_number in _all_entries]
        picked = [self.random.choice(entries)] if entries else []
        if wide_start and picked:
            self.first_mission = picked[0].global_number
        rest = [s for s in eligible if s not in picked]
        while len(picked) < cap:
            have = {s.campaign for s in picked}
            weights = [
                1.0 if s.campaign in have or s.campaign == Campaigns.aomCampaignData.FOTT_FINAL
                else _UNPICKED_CAMPAIGN_WEIGHT
                for s in rest
            ]
            choice = self.random.choices(rest, weights)[0]
            picked.append(choice)
            rest.remove(choice)
        self.excluded_scenarios.update(s.global_number for s in rest)
        kept_campaigns = {s.campaign for s in picked} | {Campaigns.aomCampaignData.FOTT_FINAL}
        self.disabled_campaigns.update(s.campaign for s in rest if s.campaign not in kept_campaigns)
        if start in self.disabled_campaigns and picked:
            self._fallback_start_campaign = picked[0].campaign

    def _concentrate_civs(self) -> None:
        """Random gods: the kept scenarios play at most one civ per
        _SCENARIOS_PER_CIV of them.  Keeps a random subset of the civs they
        already play; scenarios outside it re-roll a god from it (never their
        vanilla god under force_different_god)."""
        kept = [s.global_number for s in self._kept_scenarios()
                if s.global_number in self.god_assignments]
        civs = sorted({_civ_of_god_name(self.god_assignments[n]) for n in kept})
        limit = max(1, math.ceil(len(kept) / _SCENARIOS_PER_CIV))
        if len(civs) <= limit:
            return
        chosen = set(self.random.sample(civs, limit))
        pool = [g for g in sorted(self._allowed_god_ids) if _civ_of_god_name(g) in chosen]
        force = bool(self.options.force_different_god.value)
        for n in kept:
            if _civ_of_god_name(self.god_assignments[n]) in chosen:
                continue
            candidates = [g for g in pool if not (force and g == _VANILLA_GODS[n])] or pool
            self.god_assignments[n] = self.random.choice(candidates)

    def _kept_scenarios(self) -> list:
        """The scenarios this seed plays, FotT 32 included."""
        from .locations.Scenarios import aomScenarioData
        return [s for s in aomScenarioData
                if s.campaign not in self.disabled_campaigns
                and s.global_number not in self.excluded_scenarios]

    def _fit_progression(self, progression_pool: list, civ_extras: list, room: int) -> int:
        """Size the progression pool to the seed's `room` (progression-capable
        checks): trim it toward the budget (trimmed unit unlocks join the
        nice-to-have civ items), give every civ its unit floor back from
        those, lowest tier first, top it up to the budget with the rest (the
        ones left over stay useful; on tiny seeds unit unlocks always do),
        then add Victory Bonus checks for what still doesn't fit.  Returns
        how many."""
        budget = int(room / (1 + self.progression_slack))
        self._seed_start(progression_pool, civ_extras)
        civ_extras += self._trim_progression(progression_pool, budget)
        units = Rules._UNIT_SCORE
        tiny = len(self._kept_scenarios()) - 1 < _TINY_SEED_MISSIONS
        floors = _TINY_SEED_UNIT_FLOOR if tiny else _UNIT_FLOOR
        self.random.shuffle(civ_extras)
        for civ in sorted({units[n][0] for n in civ_extras + [it.name for it in progression_pool]
                           if n in units}):
            for is_human, floor in zip((True, False), floors):
                def kind(n: str) -> bool:
                    return n in units and units[n][0] == civ and units[n][3] == is_human
                have = sum(1 for it in progression_pool if kind(it.name))
                spare_units = sorted(filter(kind, civ_extras),
                                     key=lambda n: (n in _SIEGE_UNLOCKS, units[n][1]))
                for n in spare_units[:max(0, floor - have)]:
                    civ_extras.remove(n)
                    item = self.create_item(n)
                    if not item.advancement:
                        item.classification = ItemClassification.progression_skip_balancing
                    progression_pool.append(item)
        topup = [n for n in civ_extras if not (tiny and n in units)]
        spare = max(0, budget - len(progression_pool))
        progression_pool.extend(self.create_item(n) for n in topup[:spare])
        for n in topup[:spare]:
            civ_extras.remove(n)
        return self._add_victory_bonus_locations(progression_pool, room)

    def _seed_start(self, progression_pool: list, civ_extras: list) -> None:
        """When no kept scenario is beatable at the start (a Golden Gift start
        has only GG 4's points gate; a small seed's first mission may need one
        item), move one progression item, or one nice-to-have civ item, that
        opens one into the starting inventory, so a solo seed has a check for
        its first item."""
        start = Counter(it.name for it in self.multiworld.precollected_items[self.player]
                        if it.advancement)
        if self._logic(start, at_start=True)[0]:
            return
        fixed = (Items.Victory, Items.Campaign, Items.FinalUnlock, Items.ScenarioKey,
                 Items.KeyRing, Items.AgeUnlock)
        names = sorted({it.name for it in progression_pool} | set(civ_extras))
        names.sort(key=lambda n: isinstance(Items.NAME_TO_ITEM[n].type, fixed))
        opens = [n for n in names if self._logic(start + Counter({n: 1}), at_start=True)[0]]
        if not opens:
            return
        plain = [n for n in opens if not isinstance(Items.NAME_TO_ITEM[n].type, fixed)]
        pick = self.random.choice(plain or opens)
        item = next((it for it in progression_pool if it.name == pick), None)
        if item is None:
            civ_extras.remove(pick)
            item = self.create_item(pick)
        else:
            progression_pool.remove(item)
        self.multiworld.push_precollected(item)
        logger.info(f"AoMR: nothing beatable at the start; starting with {pick}.")

    def _add_victory_bonus_locations(self, progression_pool: list, room: int) -> int:
        """Add Victory Bonus checks so `room` holds the progression pool with
        the slack to spare and the start has a slot in logic for every gate
        item (campaign unlock, Atlantis Key, key or key ring) plus
        _START_ROOM_SPARE, up to _START_ROOM_MAX.  The start share goes to the
        scenarios beatable at the start (the easiest one if none is); the rest
        is dealt to them and to the early ones, _BONUS_START_SHARE to 1, and
        to deeper ones only once those are full, lowest gate first.  A seed
        with fewer scenarios than the Max Scenarios default gives every start
        and early Victory at least one.  A bonus check shares its Victory's
        logic.  Returns how many."""
        self.victory_bonus_counts: dict[int, int] = {}
        start = Counter(it.name for it in self.multiworld.precollected_items[self.player]
                        if it.advancement)
        beatable, in_logic = self._logic(start, at_start=True)
        kept = [s for s in self._kept_scenarios() if s.global_number != 32]
        targets = [s for s in kept if s.global_number in beatable]
        gate_types = (Items.Campaign, Items.FinalUnlock, Items.ScenarioKey, Items.KeyRing)
        gates = sum(1 for it in progression_pool
                    if isinstance(Items.NAME_TO_ITEM[it.name].type, gate_types))
        start_room = sum(1 for loc in self._checks()
                         if loc.id in in_logic and self._holds_progression(loc))
        need = math.ceil(len(progression_pool) * (1 + self.progression_slack)) - room
        start_min = 0
        if targets:
            start_min = max(0, min(gates + _START_ROOM_SPARE, _START_ROOM_MAX) - start_room)
        else:
            targets = sorted(kept, key=lambda s: Rules._SCENARIO_DATA[s.global_number][1:3])[:1]
        later = [s for s in kept if s not in targets]
        self.random.shuffle(targets)
        self.random.shuffle(later)
        gate = {s: Rules._SCENARIO_DATA[s.global_number][2] for s in kept}
        early_gate = Rules._SCENARIO_DATA[32][2] * _BONUS_EARLY_SHARE_OF_32
        early = [s for s in later if gate[s] <= early_gate]
        deep = sorted((s for s in later if gate[s] > early_gate), key=gate.get)
        share = {**{s: _BONUS_START_SHARE for s in targets}, **{s: 1 for s in early}}
        if len(kept) < TotalMissions.default:
            start_min = max(start_min, len(targets))
        cap = Locations.MAX_VICTORY_BONUS
        dealt = Counter()
        for k in range(min(start_min, len(targets) * cap)):
            dealt[targets[k % len(targets)]] += 1
        if len(kept) < TotalMissions.default:
            dealt.update(early)
        while sum(dealt.values()) < need:
            open_ = [s for s in targets + early if dealt[s] < cap]
            if open_:
                dealt[min(open_, key=lambda s: dealt[s] / share[s])] += 1
                continue
            open_ = [s for s in deep if dealt[s] < cap]
            if not open_:
                break
            dealt[open_[0]] += 1
        deal = [s for s in targets + later for _ in range(dealt[s])]
        for scenario in deal:
            i = self.victory_bonus_counts.get(scenario.global_number, 0)
            loc_id = Locations.VICTORY_BONUS_IDS[scenario][i]
            region = self.multiworld.get_region(scenario.region_name, self.player)
            region.locations.append(
                Location(self.player, Locations.location_id_to_name[loc_id], loc_id, region))
            self.victory_bonus_counts[scenario.global_number] = i + 1
        logger.info(f"AoMR: start room {start_room} for {gates} gate items; "
                    f"Victory Bonus checks {len(deal)} {self.victory_bonus_counts}, "
                    f"start {sorted(s.global_number for s in targets)}")
        return len(deal)

    def _trim_progression(self, progression_pool: list, budget: int) -> list[str]:
        """Randomly remove progression items so each seed gets a different set:
        at least _TRIM_MIN_SHARE of the removable ones, then more while the
        pool is over `budget`.  A removal stands only if everything the full
        pool holds in logic stays in logic with points gates at the current
        margin; the next of _TRIM_MARGINS is tried only while still over
        budget.  Gate items and Age Unlocks stay; a hero left with no way into
        a kept scenario loses its other items too.  Returns the unit unlocks
        removed."""
        fixed = (Items.Victory, Items.Campaign, Items.FinalUnlock, Items.ScenarioKey,
                 Items.KeyRing, Items.AgeUnlock)
        removable = [it for it in progression_pool
                     if not isinstance(Items.NAME_TO_ITEM[it.name].type, fixed)]
        if not removable:
            return []
        kept = {s.global_number for s in self._kept_scenarios()}
        home = {h for h, scs in Rules._HERO_ROSTER.items()
                if scs & (kept - {505} if h == "Kastor" else kept)}
        dreams = Items.aomItemData.AJAX_AMANRA_DREAMS.item_name
        chiron = Items.aomItemData.CHIRON_DIDNT_DIE.item_name

        def heroes(counts: Counter) -> set:
            out = home | {h for j, h in Rules._JOINS_ITEM_HERO.items() if counts[j]}
            if counts[dreams] and 32 in kept:
                out |= {"Ajax", "Amanra"}
            if counts[chiron] and kept & {29, 30, 31, 32}:
                out.add("Chiron")
            return out

        tally = Counter(it.name for it in progression_pool)
        tally.update(i.name for i in self.multiworld.precollected_items[self.player]
                     if i.advancement)
        goals = {m: self._logic(tally, margin=m) for m in (1.0, *_TRIM_MARGINS)}

        def holds(counts: Counter, margin: float) -> bool:
            return all(all(want <= got for want, got in zip(goals[m], self._logic(counts, margin=m)))
                       for m in (1.0, margin))

        minimum = math.ceil(len(removable) * _TRIM_MIN_SHARE)
        order = removable[:]
        self.random.shuffle(order)
        removed = 0
        units: list[str] = []
        for margin in _TRIM_MARGINS:
            for it in order:
                if len(progression_pool) <= budget and (removed >= minimum or margin != _TRIM_MARGINS[0]):
                    break
                if not any(p is it for p in progression_pool):
                    continue
                trial = tally.copy()
                trial[it.name] -= 1
                lost = heroes(tally) - heroes(trial)
                batch = [it] + [p for p in progression_pool if p is not it
                                and Rules._HERO_SCORE.get(p.name, ("",))[0] in lost]
                trial.subtract(p.name for p in batch[1:])
                if not holds(trial, margin):
                    continue
                tally = trial
                progression_pool[:] = [p for p in progression_pool if not any(p is b for b in batch)]
                removed += len(batch)
                units += [b.name for b in batch if b.name in Rules._UNIT_SCORE]
        logger.info(f"AoMR: progression trim removed {removed} of {len(removable)} "
                    f"removable items (minimum {minimum}, budget {budget}, pool now "
                    f"{len(progression_pool)}; {len(units)} unit unlocks made useful)")
        return units

    def _holds_progression(self, loc) -> bool:
        """Whether fill may put a progression item on this check: not a Victory
        that holds a Gem or the Victory item, nor one of 32's excluded objectives."""
        if loc.scenario.global_number == 32:
            return (loc.type != Locations.aomLocationType.VICTORY
                    and loc.location_name not in Rules.FOTT_32_FILLER_OBJECTIVES)
        return loc.type != Locations.aomLocationType.VICTORY or not self.gem_shop_enabled

    def shop_ad_cost(self) -> int:
        """Gems needed to buy every remaining A-D button (Shop E unlock)."""
        return len(Locations.SHOP_SLOT_ORDER) - len(self.removed_shop_slots)

    def _generate_shop_e(self) -> None:
        """Generate Shop E deck composition and gem-budget gate.

        Shop E is the post-A-D gem sink.  48 cards distributed across 4 decks
        of 12, with progressive top-down reveal in the AP client UI.

        Card kinds per spec:
          * 4 "useful-or-worse" cards    — may hold useful/filler/trap
          * 4 "mission-hint" cards        — when purchased, client broadcasts a
                                            hint for one unbeaten scenario
          * 40 "filler-only" cards        — filler/trap only

        Shuffle (per user spec):
          1. Combine 40 filler + 4 hint = 44 cards, shuffle → `big`.
          2. Take big[:8].  Add 4 useful → `small` of 12.  Shuffle small.
          3. Big remainder = big[8:] = 36 cards.  Slice into 4 decks of 9.
          4. Distribute small evenly: 3 cards per deck, prepended to its 9.

        Result: each of the 4 decks = 12 ordered cards; top 3 positions of
        any deck draw from `small`, so useful cards always land near the top.

        Gem-budget gate: gems_in_pool >= cost(A-D) + cost(E).  When the gate
        fails, or on a small seed (whose A-D buttons already match its gems),
        Shop E stays disabled — no locations registered, no items added, no UI
        tab.  hints_in_shop off replaces the hint cards with filler.
        """
        # Attributes always defined so downstream code can branch cleanly.
        self.shop_e_enabled: bool                  = False
        self.shop_e_decks:   list[list[int]]       = []   # 4 lists of 12 loc_ids
        self.shop_e_card_kind: dict[int, str]      = {}   # loc_id -> "useful"|"hint"|"filler"
        self.shop_e_useful_ids: set[int]           = set()
        self.shop_e_hint_ids:   set[int]           = set()
        self.shop_e_filler_ids: set[int]           = set()

        if not self.gem_shop_enabled or self.shop_small_seed:
            return

        from .locations.Locations import (
            SHOP_E_LOCATION_IDS, SHOP_E_DECK_COUNT,
            SHOP_E_DEFAULT_DECK_DEPTH, SHOP_E_MAX_DECK_DEPTH,
        )

        # ---- Gem budget --------------------------------------------------
        gems_in_pool = self.shop_gem_count

        # A-D buyable buttons at full size (before removed_shop_slots):
        #   A = 6 items + 1 PSI + 2 mission hints              = 9
        #   B = 4 items + 1 PSI + 2 mission hints              = 7
        #   C = 3 items + 1 PSI + 1 mission hint               = 5
        #   D = 2 items + 1 PSI                                = 3
        # Total = 24, minus scaling / starting-info / hints_in_shop removals.
        ad_cost = self.shop_ad_cost()
        excess  = gems_in_pool - ad_cost
        if excess < 1:
            return

        # ---- Per-deck depth -------------------------------------------------
        # Player can buy `excess` cards from Shop E in total.  We size each deck
        # so the shop can absorb the excess (and a bit more) without going
        # absurdly deep on small-excess seeds:
        #   excess in [1, default-1]   → depth = excess           (1..11)
        #   excess in [default, 4*default] → depth = default      (12)
        #   excess > 4*default         → depth = ceil(excess / 4) (≥ 13)
        # Always clamped to [1, SHOP_E_MAX_DECK_DEPTH].
        if excess >= SHOP_E_DECK_COUNT * SHOP_E_DEFAULT_DECK_DEPTH:
            from math import ceil
            per_deck_depth = ceil(excess / SHOP_E_DECK_COUNT)
        else:
            per_deck_depth = min(excess, SHOP_E_DEFAULT_DECK_DEPTH)
        per_deck_depth = max(1, min(per_deck_depth, SHOP_E_MAX_DECK_DEPTH))

        total_cards = SHOP_E_DECK_COUNT * per_deck_depth

        # ---- Card-kind composition ------------------------------------------
        # 4 useful (always — 1 per deck minimum), then up to 4 hints, then
        # filler fills the rest.  Drop filler first, then hints, when total
        # is small.
        useful_count = SHOP_E_DECK_COUNT                                    # 4
        hint_count   = max(0, min(SHOP_E_DECK_COUNT, total_cards - useful_count))
        if not bool(self.options.hints_in_shop.value):
            hint_count = 0
        filler_count = max(0, total_cards - useful_count - hint_count)

        ids = list(SHOP_E_LOCATION_IDS[:total_cards])
        useful_ids = set(ids[:useful_count])
        hint_ids   = set(ids[useful_count:useful_count + hint_count])
        filler_ids = set(ids[useful_count + hint_count:])

        # ---- Shuffle so useful cards land near the top of every deck --------
        #
        # We carve `top_per_deck = min(3, depth)` slots off the top of each
        # deck.  All 4 useful cards plus enough hint/filler to fill the
        # top region go into the "top pool", which is shuffled then sliced
        # `top_per_deck` cards into each of the 4 output decks.  The rest of
        # the cards go into a "bottom pool", shuffled and sliced into the
        # bottom of each deck.  This guarantees useful cards are always within
        # the first `top_per_deck` positions of some deck — even when depth=1
        # (each deck IS just the useful card).
        top_per_deck     = min(3, per_deck_depth)
        bottom_per_deck  = per_deck_depth - top_per_deck
        top_pool_size    = SHOP_E_DECK_COUNT * top_per_deck
        bottom_pool_size = SHOP_E_DECK_COUNT * bottom_per_deck

        non_useful = list(hint_ids) + list(filler_ids)
        self.random.shuffle(non_useful)
        top_non_useful_needed = top_pool_size - useful_count
        top_non_useful        = non_useful[:top_non_useful_needed]
        bottom_pool           = non_useful[top_non_useful_needed:top_non_useful_needed + bottom_pool_size]

        top_pool = list(useful_ids) + top_non_useful
        self.random.shuffle(top_pool)

        decks: list[list[int]] = []
        for d in range(SHOP_E_DECK_COUNT):
            top    = top_pool[d * top_per_deck:(d + 1) * top_per_deck]
            bottom = bottom_pool[d * bottom_per_deck:(d + 1) * bottom_per_deck]
            decks.append(top + bottom)
            assert len(decks[-1]) == per_deck_depth, "Shop E deck size mismatch"

        # ---- Stash --------------------------------------------------------
        self.shop_e_enabled        = True
        self.shop_e_decks          = decks
        self.shop_e_useful_ids     = useful_ids
        self.shop_e_hint_ids       = hint_ids
        self.shop_e_filler_ids     = filler_ids
        self.shop_e_per_deck_depth = per_deck_depth
        self.shop_e_active_ids     = set(ids)   # subset of SHOP_E_LOCATION_IDS we actually use
        kind_map = {}
        for lid in useful_ids: kind_map[lid] = "useful"
        for lid in hint_ids:   kind_map[lid] = "hint"
        for lid in filler_ids: kind_map[lid] = "filler"
        self.shop_e_card_kind = kind_map


    def _effective_wins_to_open_shop(self) -> int:
        """Wins between shop openings: SHOP_WINS_PER_TIER on a
        SHOP_FULL_SCALE_WINS-win seed, scaled down on smaller seeds and capped
        so the last open shop is always reachable in logic.  Without
        gems_as_filler the first Gem comes with the first win, so the gap is
        at least SHOP_MIN_WINS_NO_FILLER.  Under 3 wins every shop opens at
        once (0)."""
        n = Locations.SHOP_WINS_PER_TIER
        from .locations.Scenarios import aomScenarioData
        from .locations.Campaigns import aomCampaignData
        wins = sum(
            1 for s in aomScenarioData
            if s.campaign not in self.disabled_campaigns
            and s.campaign != aomCampaignData.FOTT_FINAL
            and s.global_number not in self.excluded_scenarios
        )
        if wins < 3:
            return 0
        if wins < Locations.SHOP_FULL_SCALE_WINS:
            n = min(n, _round_half_up(n * wins / Locations.SHOP_FULL_SCALE_WINS))
        if not self.options.gems_as_filler.value:
            n = max(n, Locations.SHOP_MIN_WINS_NO_FILLER)
        gaps = self.shop_open_tiers - 1
        return max(1, min(n, wins // gaps)) if gaps else max(1, n)

    def _shop_item_button_floor(self) -> dict[str, int]:
        """Fewest item buttons each open shop of a small seed may have."""
        floor = {t: min(2, self.shop_gem_count)
                 for t, *_ in Locations.SHOP_TIER_CONFIGS[:self.shop_open_tiers]}
        if self._shop_single_button_last():
            floor[Locations.SHOP_TIER_CONFIGS[self.shop_open_tiers - 1][0]] = 1
        return floor

    def _shop_single_button_last(self) -> bool:
        """Small seeds' last open shop is one button holding the last Gem."""
        return (self.shop_open_tiers >= 2
                and self.shop_gem_count <= Locations.SINGLE_BUTTON_LAST_SHOP_MAX_GEMS)

    def _plan_shop_layout(self) -> dict[str, tuple[int, int]]:
        """Per-tier (item_buttons, items) for this seed's gem count, adding the
        matching item / mission-hint slots to removed_shop_slots.  Full size
        from SHOP_FULL_SCALE_GEMS gems up; fewer gems scale item buttons and
        mission hints down.  Small seeds have no Shop E: they open only
        shop_open_tiers shops, give each its _shop_item_button_floor, then pad
        or trim until the open shops hold exactly one button per gem.
        A shop holds ITEMS_PER_SHOP items, or SHOP_STEP_ITEMS more than the
        fullest earlier shop with no more item buttons than it has."""
        s = self.shop_scale
        hints_on = bool(self.options.hints_in_shop.value)
        tiers = [t for t, *_ in Locations.SHOP_TIER_CONFIGS]
        open_tiers = tiers[:self.shop_open_tiers]
        item_btns: dict[str, int] = {}
        items: dict[str, int] = {}
        max_btns: dict[str, int] = {}
        for tier, _display, item_obs, hint_obs in Locations.SHOP_TIER_CONFIGS:
            max_btns[tier] = item_obs + Locations.SHOP_EXTRA_ITEM_SLOTS[tier]
            item_btns[tier] = max(1, _round_half_up(item_obs * s)) if tier in open_tiers else 0
            keep_hints = _round_half_up((hint_obs - 1) * s) if hints_on and tier in open_tiers else 0
            self.removed_shop_slots.update(
                f"{tier}_HINT_{h}" for h in range(2 + keep_hints, hint_obs + 1)
            )

        def hint_btns(t: str) -> int:
            return sum(1 for sl in Locations.SHOP_SLOT_ORDER
                       if sl.startswith(t + "_HINT_") and sl not in self.removed_shop_slots)

        if self.shop_small_seed:
            floor = self._shop_item_button_floor()
            cap = dict(max_btns)
            if self._shop_single_button_last():
                cap[open_tiers[-1]] = 1
            for t in open_tiers:
                item_btns[t] = min(cap[t], max(item_btns[t], floor[t]))
            short = self.shop_gem_count - sum(hint_btns(t) + item_btns[t] for t in open_tiers)
            while short > 0:
                room = [t for t in open_tiers if item_btns[t] < cap[t]]
                if not room:
                    break
                for t in room[:short]:
                    item_btns[t] += 1
                short -= len(room[:short])
            while short < 0:
                cut = [t for t in reversed(open_tiers) if item_btns[t] > floor[t]]
                if cut:
                    for t in cut[:-short]:
                        item_btns[t] -= 1
                    short += len(cut[:-short])
                    continue
                mission_hints = [sl for t in reversed(open_tiers)
                                 for sl in reversed(Locations.SHOP_SLOT_ORDER)
                                 if sl.startswith(t + "_HINT_") and sl != t + "_HINT_1"
                                 and sl not in self.removed_shop_slots]
                if not mission_hints:
                    break
                self.removed_shop_slots.add(mission_hints[0])
                short += 1
        for i, t in enumerate(tiers):
            beaten = [items[e] for e in tiers[:i] if item_btns[e] <= item_btns[t]]
            if not item_btns[t]:
                items[t] = 0
            elif beaten:
                items[t] = max(beaten) + self.random.randint(*Locations.SHOP_STEP_ITEMS)
            else:
                items[t] = Locations.ITEMS_PER_SHOP
        self.removed_shop_slots.update(
            f"{t}_ITEM_{i}" for t in tiers for i in range(item_btns[t] + 1, max_btns[t] + 1)
        )
        return {t: (item_btns[t], items[t]) for t in tiers}

    def _generate_shop_assignments(self) -> tuple:
        """
        Randomly distributes each tier's items (per shop_layout) across its
        item buttons, min 1 each.  At most max_progression_items_in_each_shop
        progression slots per non-A shop (15 = every slot).  Fills
        shop_active_item_ids.
        Returns (obelisk_assignments, progression_slots).
        """
        from .locations.Locations import SHOP_TIER_CONFIGS, TIER_ITEM_IDS, ITEMS_PER_SHOP
        assignments: dict[str, list[int]] = {}
        progression_slots: dict[str, set[int]] = {}

        max_prog = int(self.options.max_progression_items_in_each_shop.value)
        max_prog = max(0, min(ITEMS_PER_SHOP, max_prog))

        # Gem-shop softlock guard.  Only relevant when gem_shop is on (this
        # function is only called in that case).  When shops are
        # immediately accessible and key rings carry few keys (i.e. there
        # are many small ring items in the pool), progression items in
        # shops can be paid for in the wrong order and soft-lock the
        # seed.  Two layers:
        #   * Hard clamp — auto-zero progression-in-shops on the worst
        #     combination, so the seed stays solvable no matter how the
        #     player spends gems.  Scenario keys must be enabled
        #     (max_keys_on_keyrings > 0) for this branch to apply;
        #     a value of 0 disables scenario keys entirely and removes
        #     that specific softlock vector.
        #   * Advisory warning — emit on a looser set of risky combos so
        #     players get a heads-up without forcing a behaviour change.
        wins_to_open = self.wins_to_open_shop_eff
        ring_cap     = int(self.options.max_keys_on_keyrings.value)
        if max_prog > 0:
            if wins_to_open <= 1 and 0 < ring_cap <= 2:
                logger.warning(
                    "AoMR: gem-shop softlock risk detected "
                    f"(wins between shops={wins_to_open}, "
                    f"max_keys_on_keyrings={ring_cap}, "
                    f"max_progression_items_in_each_shop={max_prog}). "
                    "With shops opening immediately and very small key "
                    "rings, gems spent on the wrong shop slots can "
                    "soft-lock the seed. Auto-clamping "
                    "max_progression_items_in_each_shop to 0."
                )
                max_prog = 0
            elif wins_to_open <= 2 or 0 < ring_cap <= 3:
                logger.warning(
                    "AoMR: gem-shop softlock risk "
                    f"(wins between shops={wins_to_open}, "
                    f"max_keys_on_keyrings={ring_cap}, "
                    f"max_progression_items_in_each_shop={max_prog}). "
                    "Shops open quickly and/or key rings carry few keys. "
                    "Spending gems on the wrong progression slots "
                    "may soft-lock progress. Generation continues."
                )

        for tier_name, _display, _item_obs, _hint_obs in SHOP_TIER_CONFIGS:
            n_btns, n_items = self.shop_layout[tier_name]
            locs = list(TIER_ITEM_IDS[tier_name])[:n_items]
            self.shop_active_item_ids.extend(locs)
            self.random.shuffle(locs)

            # Marsh (tier A) never allows progression regardless of the option.
            n_prog = 0 if tier_name == "A" else n_items if max_prog == ITEMS_PER_SHOP else max_prog
            progression_slots[tier_name] = set(locs[:n_prog])

            counts = self._random_distribute(n_items, n_btns)
            self.random.shuffle(counts)

            ptr = 0
            for i, count in enumerate(counts, start=1):
                obelisk_id = f"{tier_name}_ITEM_{i}"
                assignments[obelisk_id] = locs[ptr:ptr + count]
                ptr += count

        return assignments, progression_slots

    def _random_distribute(self, total: int, bins: int) -> list:
        """Distribute total items across bins, minimum 1 per bin."""
        counts = [1] * bins
        for _ in range(total - bins):
            counts[self.random.randrange(bins)] += 1
        return counts

    def _generate_god_assignments(self) -> dict[int, int]:
        """Randomly assign a major god to each scenario using the world seed.
        Respects self._allowed_god_ids to exclude disabled civilizations.
        When more_frequent_dlc_gods is enabled, biases each Greek pick toward
        Demeter (id 13) and each Norse pick toward Freyr (id 14) at 50%."""
        force    = bool(self.options.force_different_god.value)
        # more_frequent_dlc_gods is hidden from players; treat as always off.
        dlc_bias = False
        allowed = frozenset(self._allowed_god_ids)
        assignments: dict[int, int] = {}
        # Iterate all scenario IDs that have vanilla god assignments:
        # FotT (1-32), New Atlantis (501-512), Golden Gift (601-604)
        for scenario_id in sorted(sid for sid in _VANILLA_GODS):
            vanilla = _VANILLA_GODS[scenario_id]
            if force:
                if self.random.random() < 0.5:
                    candidates = list(allowed - _civ_of_god(vanilla))
                else:
                    candidates = list(allowed - {vanilla})
            else:
                candidates = list(allowed)
            if not candidates:
                # Fallback: if exclusions eliminated all candidates, use full allowed set
                candidates = list(allowed)
            if not candidates:
                candidates = [vanilla]  # absolute fallback
            assignments[scenario_id] = self._weighted_god_choice(candidates, dlc_bias)
        return assignments

    def _weighted_god_choice(self, candidates: list, dlc_bias: bool = False) -> int:
        """Pick one god from `candidates`. When `dlc_bias` is on, each civ
        present in `candidates` first rolls 50/50 between its DLC god and the
        rest of that civ's gods; then a civ is picked, then a god within it.
        Without the bias this is just a uniform random choice (legacy behavior)."""
        if not dlc_bias:
            return self.random.choice(candidates)
        cand_set = set(candidates)
        # Group candidates by civ, partitioning Greek/Norse into DLC vs base.
        # `_DLC_GOD_BY_CIV` lists the DLC major per civ; if it's not in the
        # candidate pool (e.g. excluded by force_different_god), no bias applies.
        _DLC_GOD_BY_CIV = {"Greek": 13, "Norse": 14}
        civs_present = sorted({_civ_of_god_name(g) for g in cand_set})
        chosen_civ = self.random.choice(civs_present)
        civ_pool = [g for g in cand_set if _civ_of_god_name(g) == chosen_civ]
        dlc_id = _DLC_GOD_BY_CIV.get(chosen_civ)
        if dlc_id is not None and dlc_id in civ_pool:
            others = [g for g in civ_pool if g != dlc_id]
            if others and self.random.random() < 0.5:
                return dlc_id
            if not others:
                return dlc_id
            return self.random.choice(others)
        return self.random.choice(civ_pool)

    # UNUSED: never called. Kept (commented) as a manual-debug helper for RNG drift.
    # def _log_god_assignments(self, assignments: dict[int, int]) -> None:
    #     """Diagnostic log dump of every scenario's assigned god — useful when
    #     debugging seed/RNG drift between generations.  Currently not called
    #     from a production code path; left in for manual debugging.
    #
    #     Args:
    #         assignments: scenario_id -> god_id (1-12) mapping.
    #     """
    #     from .locations.Scenarios import aomScenarioData
    #     lines = ["Random_Major_Gods god assignments:"]
    #     for scenario in aomScenarioData:
    #         n   = scenario.global_number
    #         god = _GOD_NAMES.get(assignments.get(n, 0), "Unknown")
    #         lines.append(f"  {scenario.display_name}: {god}")
    #     logger.info("\n".join(lines))

    def _generate_archaic_forbids(self) -> dict[int, list]:
        """Returns {scenario_id: [unit_name, ...]} of units to forbid at
        scenario start because they belong to the vanilla god/civ but the
        assigned god is different."""
        result: dict[int, list] = {}
        for scenario_id in _VANILLA_GODS:
            vanilla_god  = _VANILLA_GODS[scenario_id]
            assigned_god = self.god_assignments.get(scenario_id, vanilla_god)
            forbids      = _compute_archaic_forbids(vanilla_god, assigned_god)
            if forbids:
                result[scenario_id] = forbids
        return result

    def _generate_minor_god_assignments(self) -> dict[int, list]:
        """
        Returns {scenario_id: [tech_const, ...]} listing age techs to activate
        at scenario start, in order (Classical base, Classical minor, Heroic base...).

        When random_major_gods is on: picks randomly from valid minor gods for the
        assigned major god up to the scenario's starting age.
        When random_major_gods is off: uses the vanilla campaign minor god table.
        """
        if not self.options.random_major_gods:
            return dict(_VANILLA_MINOR_GOD_TECHS)

        result: dict[int, list] = {}
        for scenario_id in _VANILLA_GODS:
            god_id       = self.god_assignments.get(scenario_id, _VANILLA_GODS[scenario_id])
            starting_age = _SCENARIO_STARTING_AGE.get(scenario_id, 0)
            god_civ      = _civ_of_god_name(god_id)
            techs: list  = []
            for tier in range(1, starting_age + 1):
                base = _AGE_BASE_TECHS[god_civ].get(tier)
                if base:
                    techs.append(base)
                options = _MINOR_GOD_TECHS.get((god_id, tier), [])
                if options:
                    techs.append(self.random.choice(options))
            if techs:
                result[scenario_id] = techs
        return result

    def _generate_minor_god_full(self) -> dict[int, dict]:
        """
        Returns {scenario_id: {tier: [chosen_tech, rejected_tech, is_floor]}}
        for ALL tiers (1-3) of every scenario.

        Floor-tier choices (tier <= starting_age) are extracted from the already-
        generated minor_god_assignments so the RNG sequence for those tiers is not
        disturbed.  Above-floor tiers use self.random (random_major_gods mode) or
        always option-A (vanilla mode) so no existing item-placement seeds are
        broken when random_major_gods is off.
        """
        result: dict[int, dict] = {}
        for scenario_id in sorted(_VANILLA_GODS.keys()):
            god_id       = self.god_assignments.get(scenario_id, _VANILLA_GODS[scenario_id])
            starting_age = _SCENARIO_STARTING_AGE.get(scenario_id, 0)
            floor_techs  = self.minor_god_assignments.get(scenario_id, [])
            tier_data: dict[int, list] = {}
            for tier in range(1, 4):
                options = _MINOR_GOD_TECHS.get((god_id, tier), [])
                if len(options) < 2:
                    continue
                if tier <= starting_age:
                    # Floor tier: extract the pre-made choice from minor_god_assignments.
                    # Format is [base_tech, minor_god_tech, base_tech, minor_god_tech, ...]
                    # so minor god for tier T is at odd index (T-1)*2 + 1.
                    idx = (tier - 1) * 2 + 1
                    if idx < len(floor_techs):
                        chosen   = floor_techs[idx]
                        rejected = options[1] if options[0] == chosen else options[0]
                        tier_data[tier] = [chosen, rejected, True]
                else:
                    # Above-floor tier: new seeded choice (or deterministic option-A).
                    if self.options.random_major_gods:
                        chosen = self.random.choice(options)
                    else:
                        chosen = options[0]
                    rejected = options[1] if options[0] == chosen else options[0]
                    tier_data[tier] = [chosen, rejected, False]
            if tier_data:
                result[scenario_id] = tier_data
        return result

    def _generate_god_power_assignments(self) -> dict[int, list[str]]:
        """
        Pre-determine 4 random god powers, one per tier, for every scenario in
        every active campaign. Scenarios in disabled campaigns get an empty list.

        Returns {APScenarioID: [tier1, tier2, tier3, tier4]}
        """
        from .locations.Scenarios import aomScenarioData

        result: dict[int, list[str]] = {}

        for scenario in aomScenarioData:
            scenario_id = scenario.global_number

            if scenario.campaign in self.disabled_campaigns:
                result[scenario_id] = []
                continue

            banned = _RANDOM_GP_BANNED.get(scenario_id, {})
            result[scenario_id] = [
                self.random.choice([gp for gp in pool if gp not in banned.get(tier, ())])
                for tier, pool in enumerate(_RANDOM_GP_TIER_POOLS)
            ]

        return result

    def _generate_keyring_assignments(self) -> None:
        """Compute scenario-key Key Ring assignments per the
        `max_keys_on_keyrings` option.

        Semantics:
          * max = 0  -> feature disabled. No keys at all; scenarios are not
            gated by Scenario Keys.
          * max = 1  -> individual Scenario Key items (one per scenario)
            shuffled directly into the multiworld. No Key Ring items.
          * max >= 2 -> scenarios bundled onto Key Ring items.  Each ring
            carries 1..max scenario keys, size rolled with a discrete
            binomial(n=max-1, p=0.5) + 1 distribution (mode near (max+1)/2).
            The starter ring (precollected) carries exactly ceil(max/2)
            scenarios and is guaranteed to include at least one sphere-1
            scenario so the player has something to play immediately.
            Receiving any ring delivers every scenario key it carries.

        Result attributes (always set, even when feature disabled):
          * `max_keys_on_keyrings` (int)
          * `scenario_bundles` (list[list[int]]) — ring index → scenario IDs
                (index 0 = starter ring; matches order of rings)
          * `scenario_to_key_id` (dict[int, int]) — scenario global → AP key id
          * `scenario_to_ring_item_id` (dict[int, int]) — scenario global → AP
                ring item id that carries it (empty when max <= 1)
          * `ring_item_id_to_scenarios` (dict[int, list[int]]) — AP ring item id
                → list of scenario global numbers (empty when max <= 1)
          * `ring_display_names` (dict[int, str]) — AP ring item id → friendly
                name ("Scenario Key Ring 3") (empty when max <= 1)
          * `starter_ring_item_id` (int | None) — the precollected ring item id
                when max >= 2 (None otherwise)
          * `starter_scenario_key_ids` (list[int]) — precollected individual
                Scenario Key item ids when max == 1 (mirrors old behavior)
        """
        from .locations.Scenarios import aomScenarioData

        N = int(self.options.max_keys_on_keyrings.value)
        self.max_keys_on_keyrings = N
        self.scenario_bundles: list[list[int]] = []
        self.scenario_to_key_id: dict[int, int] = {}
        self.scenario_to_ring_item_id: dict[int, int] = {}
        self.ring_item_id_to_scenarios: dict[int, list[int]] = {}
        self.ring_display_names: dict[int, str] = {}
        self.starter_ring_item_id: int | None = None
        self.starter_scenario_key_ids: list[int] = []

        if N <= 0:
            return

        # All active scenario IDs (in active campaigns).  FOTT_FINAL (31 & 32)
        # is excluded: access to the final scenarios is governed solely by the
        # final_scenarios option (always_open / beat_70_percent_of_missions / atlantis_key), never by
        # scenario keys or key rings, regardless of max_keys_on_keyrings.
        from .locations.Campaigns import aomCampaignData as _C_keys
        active_scenarios: list[int] = [
            s.global_number for s in aomScenarioData
            if s.campaign not in self.disabled_campaigns
            and s.campaign != _C_keys.FOTT_FINAL
            and s.global_number not in self.excluded_scenarios
        ]
        if not active_scenarios:
            return

        # Per-scenario key id map is always populated so other code paths
        # (slot_data, debugging) can still resolve scenario -> key item id
        # even when keys are bundled onto rings.
        for sid in active_scenarios:
            kid = Items.SCENARIO_TO_KEY_ID.get(sid)
            if kid is not None:
                self.scenario_to_key_id[sid] = kid

        # Starter sphere-1 seed: at least one scenario the player can attempt
        # immediately (matches starting campaign when possible).
        start_campaign = self._starting_campaign()
        sphere_ones = [
            sid for sid in _SPHERE_ONE_BY_CAMPAIGN.get(start_campaign.name, [])
            if sid in active_scenarios
        ]
        if getattr(self, "first_mission", None) in active_scenarios:
            sphere_ones = [self.first_mission]
        if not sphere_ones:
            for camp_name, ids in _SPHERE_ONE_BY_CAMPAIGN.items():
                sphere_ones = [sid for sid in ids if sid in active_scenarios]
                if sphere_ones:
                    break

        remaining_pool = list(active_scenarios)
        self.random.shuffle(remaining_pool)

        # ---- max == 1: per-scenario keys, no rings ----
        if N == 1:
            # Starter "bundle" is still ceil(1/2) = 1 scenario for symmetry.
            starter: list[int] = []
            if sphere_ones:
                seed_sid = self.random.choice(sphere_ones)
                starter.append(seed_sid)
                remaining_pool.remove(seed_sid)
            self.scenario_bundles = [starter] + [[sid] for sid in remaining_pool]
            self.starter_scenario_key_ids = [
                self.scenario_to_key_id[sid]
                for sid in starter if sid in self.scenario_to_key_id
            ]
            return

        # ---- max >= 2: bundle onto Key Ring items ----
        # Starter ring size = ceil(N/2), always (no binomial roll for starter).
        starter_size = (N + 1) // 2
        starter_size = min(starter_size, len(active_scenarios))

        starter: list[int] = []
        if sphere_ones:
            seed_sid = self.random.choice(sphere_ones)
            starter.append(seed_sid)
            remaining_pool.remove(seed_sid)
        while len(starter) < starter_size and remaining_pool:
            starter.append(remaining_pool.pop())

        bundles: list[list[int]] = [starter]

        # Non-starter rings: size ~ 1 + Binomial(n=max-1, p=0.5).
        # Range [1, max], mode near (max+1)/2; max-sized rings rare.
        # self.random has no binomialvariate, so sample via sum of fair coins.
        while remaining_pool:
            roll_size = 1 + sum(
                1 for _ in range(N - 1) if self.random.random() < 0.5
            )
            roll_size = max(1, min(roll_size, len(remaining_pool)))
            bundles.append(remaining_pool[:roll_size])
            remaining_pool = remaining_pool[roll_size:]

        self.scenario_bundles = [list(b) for b in bundles]

        # Allocate stable ring item ids from the static registry, one per
        # ring index (index 0 = starter -> ring 1, index 1 -> ring 2, ...).
        for ring_idx, scenarios in enumerate(self.scenario_bundles):
            ring_index_1based = ring_idx + 1
            ring_item_id = Items.RING_INDEX_TO_ITEM_ID.get(ring_index_1based)
            if ring_item_id is None:
                # Safety: more rings than pre-allocated.  Should not happen
                # because MAX_KEY_RINGS == total scenarios across all campaigns.
                raise RuntimeError(
                    f"AoMR: more key rings ({len(self.scenario_bundles)}) than "
                    f"pre-allocated ring item IDs ({len(Items.RING_INDEX_TO_ITEM_ID)})."
                )
            self.ring_item_id_to_scenarios[ring_item_id] = list(scenarios)
            self.ring_display_names[ring_item_id] = Items.item_id_to_name[ring_item_id]
            for sid in scenarios:
                self.scenario_to_ring_item_id[sid] = ring_item_id

        # Index 0 is the starter ring.
        if self.scenario_bundles:
            self.starter_ring_item_id = Items.RING_INDEX_TO_ITEM_ID[1]

    def _max_reachable_nonfinal_scenarios(self, received_counts: dict) -> int:
        """Number of non-Final scenarios completable when the player holds the
        item counts in `received_counts`.  Used by both feasibility clamps:
        generate_early passes 99-of-everything (coarse upper bound); create_items
        passes the actual pool tally (authoritative).  max_keys=0 so the key gate
        never blocks — keys are obtainable items, not a structural ceiling."""
        from .locations.Scenarios import aomScenarioData
        _campaign_unlocked = {
            c.id: (c not in self.disabled_campaigns) for c in Campaigns.aomCampaignData
        }
        _reach = Rules.compute_scenarios_in_logic(
            received_counts=received_counts,
            god_assignments=self.god_assignments,
            campaign_unlocked_by_id=_campaign_unlocked,
            scenario_to_gate_id={},
            held_gate_ids=set(),
            max_keys_on_keyrings=0,
            disabled_campaign_ids={c.id for c in self.disabled_campaigns},
            minor_god_assignments=getattr(self, "minor_god_assignments", {}),
            trap_percentage=int(self.options.trap_percentage.value),
            excluded_scenario_numbers=self.excluded_scenarios,
            multiworld_scale=self.points_scale,
            points_caps=self.points_caps,
        )
        _final_ids = {
            s.global_number for s in aomScenarioData
            if s.campaign == Campaigns.aomCampaignData.FOTT_FINAL
        }
        return sum(1 for n, ok in _reach.items() if ok and n not in _final_ids)

    def _reclamp_final_threshold(self, itempool: list) -> None:
        """Authoritative feasibility clamp using the REAL pool counts.

        The generate_early clamp uses 99-of-everything and overcounts points, so
        vanilla-god seeds with a threshold near the enabled count can still abort
        fill "Game appears as unbeatable".  Once create_items has built the actual
        pool we know exactly how many point-bearing copies the player can ever
        hold, so re-run the reachability sweep with those counts and clamp the
        threshold down to what is genuinely completable.  Runs before set_rules (Final gate) and
        fill_slot_data, so the tightened value propagates to both."""
        if int(self.options.final_scenarios.value) != FinalScenarios.option_beat_70_percent_of_missions:
            return
        received_counts: dict = {}
        for it in itempool:
            received_counts[it.name] = received_counts.get(it.name, 0) + 1
        for it in self.multiworld.precollected_items.get(self.player, []):
            received_counts[it.name] = received_counts.get(it.name, 0) + 1
        max_reach = max(1, self._max_reachable_nonfinal_scenarios(received_counts))
        if self.final_threshold > max_reach:
            logger.warning(
                f"AoMR: with the actual item pool only {max_reach} scenarios are "
                f"completable under this seed's god assignment (70% threshold="
                f"{self.final_threshold}). Lowering the threshold to {max_reach} "
                "so the Final section can actually unlock."
            )
            self.final_threshold = max_reach

    def _cap_points_gates(self, counts: Mapping[str, int], margin: float) -> None:
        """Cap the points gate of each kept scenario that `counts` can't beat
        only for points: the most points it supplies there, over `margin`.
        Big seeds raise every gate, but a scenario's civ may draw too few
        point items to meet it (random gods)."""
        trap_pct = int(self.options.trap_percentage.value)

        def beatable(caps: Mapping[int, float]) -> dict[int, bool]:
            return Rules.compute_scenarios_in_logic(
                received_counts=dict(counts), god_assignments=self.god_assignments or {},
                campaign_unlocked_by_id={c.id: True for c in Campaigns.aomCampaignData},
                scenario_to_gate_id={}, held_gate_ids=set(), max_keys_on_keyrings=0,
                disabled_campaign_ids={c.id for c in self.disabled_campaigns},
                minor_god_assignments=self.minor_god_assignments,
                trap_percentage=trap_pct, excluded_scenario_numbers=self.excluded_scenarios,
                multiworld_scale=self.points_scale, wonder_route=self.wonder_route,
                points_caps=caps)

        for n, ok in beatable(self.points_caps).items():
            if ok or not beatable({**self.points_caps, n: 0.0})[n]:
                continue
            gate = min(Rules._trap_scaled_points(Rules._SCENARIO_DATA[n][2], trap_pct,
                                                 self.points_scale),
                       self.points_caps.get(n, math.inf))
            lo, hi = 0, int(gate * 2)
            while hi - lo > 1:
                mid = (lo + hi) // 2
                if beatable({**self.points_caps, n: mid / 2})[n]:
                    lo = mid
                else:
                    hi = mid
            self.points_caps[n] = float(math.floor(lo / 2 / margin))
            logger.info(f"AoMR: scenario {n} points gate {gate:g} capped to "
                        f"{self.points_caps[n]:g} (pool supplies {lo / 2:g}).")

    def _checks(self) -> list:
        """This seed's scenario checks: every location of a kept scenario but
        its Completion event (relics with relicsanity, optional objectives
        when on), not counting Victory Bonus checks."""
        T = Locations.aomLocationType
        return [loc for loc in Locations.aomLocationData
                if loc.type != T.COMPLETION
                and loc.scenario.campaign not in self.disabled_campaigns
                and loc.scenario.global_number not in self.excluded_scenarios
                and (self.relicsanity_enabled or loc.type != T.RELIC)
                and (self.optional_objectives_enabled or loc.type != T.OPTIONAL_OBJECTIVE)]

    def _logic(self, counts: Mapping[str, int], at_start: bool = False,
               margin: float = 1.0) -> tuple[frozenset, frozenset]:
        """The scenarios beatable and the checks in logic holding `counts`,
        replaying Rules: campaign unlocks, keys or key rings, the age, military
        and points gates (scaled by `margin`), and per-check requirements.  The
        Final section counts as open, or with `at_start` only if its own rule
        opens it then."""
        mode = self._final_mode()
        unlocked = {it.type.vanilla_campaign.id: counts.get(it.item_name, 0) > 0
                    for it in Items.aomItemData if isinstance(it.type, Items.Campaign)}
        unlocked[Campaigns.aomCampaignData.FOTT_FINAL.id] = (
            not at_start
            or mode == FinalScenarios.option_always_open
            or (mode == FinalScenarios.option_atlantis_key
                and counts.get(Items.aomItemData.ATLANTIS_KEY.item_name, 0) > 0))
        keys = self.max_keys_on_keyrings
        gate_of = (self.scenario_to_key_id if keys == 1
                   else self.scenario_to_ring_item_id if keys >= 2 else {})
        held = {g for g in set(gate_of.values()) if counts.get(Items.item_id_to_name[g], 0) > 0}
        gods = self.god_assignments or {}
        trap_pct = int(self.options.trap_percentage.value)
        caps = {n: c * margin for n, c in self.points_caps.items()}
        entry: dict = {}
        scen = Rules.compute_scenarios_in_logic(
            received_counts=dict(counts), god_assignments=gods,
            campaign_unlocked_by_id=unlocked, scenario_to_gate_id=gate_of,
            held_gate_ids=held, max_keys_on_keyrings=keys,
            disabled_campaign_ids={c.id for c in self.disabled_campaigns},
            minor_god_assignments=self.minor_god_assignments,
            trap_percentage=trap_pct, excluded_scenario_numbers=self.excluded_scenarios,
            multiworld_scale=self.points_scale * margin, entry_ok_out=entry,
            wonder_route=self.wonder_route, points_caps=caps)
        tagged = Rules.compute_locations_in_logic(
            dict(counts), gods, entry, minor_god_assignments=self.minor_god_assignments,
            trap_percentage=trap_pct, multiworld_scale=self.points_scale * margin,
            points_caps=caps,
        ) if self.options.individual_location_logic.value else {}
        beatable = frozenset(n for n, ok in scen.items() if ok)
        return beatable, frozenset(
            loc.id for loc in self._checks()
            if loc.scenario.global_number in entry
            and tagged.get(loc.id, loc.scenario.global_number in beatable))

    def _split_civ_items(self, progression_pool: list, groups: tuple = ()) -> list[str]:
        """Per civ, keep as progression only the Age Unlocks its kept scenarios
        need: the fewest copies that keep each of them, and each of their
        per-location checks, in logic with this pool.  Unit unlocks for tiers
        no scenario of the civ reaches with those copies move out too.  Returns
        the moved copies and units as nice-to-have extras, unless no copy could
        ever help (none of the civ's scenarios has a town centre); unit unlocks
        no copy could reach are dropped from every pool."""
        from .locations.Scenarios import aomScenarioData
        gods = self.god_assignments or {}
        by_civ: dict[str, list[int]] = {}
        for s in aomScenarioData:
            n = s.global_number
            if (s.campaign in self.disabled_campaigns or n in self.excluded_scenarios
                    or n not in Rules._SCENARIO_DATA):
                continue
            civ = Rules._GOD_TO_CIV.get(gods.get(n) or Rules._VANILLA_GODS[n], "Greek")
            by_civ.setdefault(civ, []).append(n)
        precollected = [i for i in self.multiworld.precollected_items[self.player] if i.advancement]
        tally = Counter(it.name for it in progression_pool + precollected)
        scenario_of = {loc.id: loc.scenario.global_number for loc in self._checks()}
        full_scens, full_checks = self._logic(tally)
        extras: list[str] = []
        kept: dict[str, int] = {}
        for civ, scens in by_civ.items():
            name = Rules._CIV_UNLOCK_NAMES[civ][0]
            pre = sum(1 for i in precollected if i.name == name)
            have = tally.get(name, 0)
            need = (full_scens & set(scens),
                    frozenset(lid for lid in full_checks if scenario_of[lid] in scens))
            k = next((t for t in range(pre, have)
                      if all(want <= got for want, got in zip(need, self._logic({**tally, name: t})))),
                     have)
            kept[civ] = k
            has_tc = any(n not in Rules._SCENARIO_NO_TC for n in scens)

            def reach(copies: int) -> int:
                return max(max(Rules._SCENARIO_DATA[n][0] - 1, min(copies, 3),
                               Rules._SCENARIO_AGE_CAP.get(n, 0)) for n in scens)
            reach_logic = reach(k)
            reach_max = max(reach_logic, 3 if has_tc else reach(0))
            surplus = have - max(k, pre)
            for _ in range(surplus):
                progression_pool.remove(next(i for i in progression_pool if i.name == name))
            if has_tc:
                extras += [name] * surplus
            for it in [i for i in progression_pool if Rules._UNIT_SCORE.get(i.name, ("",))[0] == civ]:
                tier = Rules._UNIT_SCORE[it.name][1]
                if tier > reach_logic:
                    progression_pool.remove(it)
                    if tier <= reach_max:
                        extras.append(it.name)
            for group in groups:
                for names in group.values():
                    names[:] = [n for n in names if Rules._UNIT_SCORE.get(n, ("",))[0] != civ
                                or Rules._UNIT_SCORE[n][1] <= reach_max]
        logger.info(f"AoMR: Age Unlocks needed per civ: {kept}; nice-to-have extras: {len(extras)}")
        return extras

    def _fott32_points(self, name: str, civ32: str, heroes: set) -> float | None:
        """Points `name` scores on FotT 32 (0 for an item that helps there
        without scoring), or None when it does nothing there."""
        data = Items.NAME_TO_ITEM.get(name)
        if data is None:
            return None
        t = data.type
        if isinstance(t, (Items.Victory, Items.Campaign, Items.FinalUnlock, Items.ScenarioKey,
                          Items.KeyRing, Items.Gem, Items.ProgressiveShopInfo, Items.Trap,
                          Items.AgeUnlock, Items.TitanAgeUnlock)):
            return None
        if name in Rules._UNIT_SCORE:
            civ, _, pts, _ = Rules._UNIT_SCORE[name]
            return pts if civ == civ32 else None
        culture = getattr(t, "culture", None)
        if culture:
            return 0.0 if culture == civ32 else None
        if name in Rules._HERO_SCORE:
            hero, pts = Rules._HERO_SCORE[name]
            return pts if hero in heroes else None
        if isinstance(t, Items.ChironSwimmingLessons):
            return 0.0 if "Chiron" in heroes and 32 in Rules.DOCK_SCENARIOS else None
        if name in Rules._JOINS_ITEM_HERO or name in (Rules._DREAMS_ITEM_NAME,
                                                      Rules._CHIRON_DIDNT_DIE_NAME):
            return 2.0
        if isinstance(t, Items.StartingDockTech):
            return 0.0 if 32 in Rules.DOCK_SCENARIOS else None
        if isinstance(t, Items.VillagerCarryCapacity):
            return 0.0 if civ32 in t.unit_name else None
        if name in Rules._RELIC_EFFECT_NAMES:
            return 0.2 * Rules._RELIC_COUNT_BY_SCENARIO.get(32, 0)
        if name == Rules._WONDER_ITEM_NAME:
            return 1.0
        return Rules._GENERIC_PTS.get(name, 0.0)

    def _top_up_fott32(self, itempool: list, catalog: set) -> list:
        """Small seeds: add filler/useful items usable on FotT 32 until the seed
        holds _FOTT32_USABLE_TARGET of them, each on a new check bonus check
        (up to Locations.CHECK_BONUS_PER_CHECK per check of a kept scenario
        but 32), then on Victory Bonus checks.  Unique items not in the seed
        come first, point items before the rest, then stackable resources.
        Starting armies stay out (the army-size options cap them).  Never
        progression, and drawn on its own RNG, so logic and the rest of the
        seed are as without it.  Returns the items."""
        self.check_bonus_parents: dict[int, str] = {}
        rng = random.Random(f"{self.ut_seed}:fott32_top_up")
        civ32 = _civ_of_god_name(self.god_assignments.get(32, _VANILLA_GODS[32]))
        held = ([it.name for it in itempool] + list(self.shop_e_forced_items.values())
                + [it.name for it in self.multiworld.precollected_items[self.player]])
        base_heroes = {h for h, scs in Rules._HERO_ROSTER.items() if 32 in scs}

        def heroes(names: list) -> set:
            out = set(base_heroes)
            out.update(h for j, h in Rules._JOINS_ITEM_HERO.items() if j in names)
            if Rules._CHIRON_DIDNT_DIE_NAME in names:
                out.add("Chiron")
            if Rules._DREAMS_ITEM_NAME in names:
                out |= {"Ajax", "Amanra"}
            return out

        hero_set = heroes(held)
        current = sum(
            1 for it in itempool
            if not it.advancement and it.classification != ItemClassification.trap
            and self._fott32_points(it.name, civ32, hero_set) is not None
        ) + sum(1 for n in self.shop_e_forced_items.values()
                if self._fott32_points(n, civ32, hero_set) is not None)
        need = _FOTT32_USABLE_TARGET - current
        if need <= 0:
            return []

        enablers = set(Rules._JOINS_ITEM_HERO) | {Rules._DREAMS_ITEM_NAME,
                                                  Rules._CHIRON_DIDNT_DIE_NAME}
        techs = [Items.aomItemData.STARTING_ECONOMY_TECH, Items.aomItemData.STARTING_MILITARY_TECH,
                 Items.aomItemData.STARTING_BUILDINGS_TECH, Items.aomItemData.STARTING_DOCK_TECH]
        pending = [n for n in sorted(catalog | {t.item_name for t in techs})
                   if n not in held and n != Rules._WONDER_ITEM_NAME
                   and (n in enablers
                        or not isinstance(Items.NAME_TO_ITEM[n].type, Items.StartingArmy))]
        pending += [Rules._WONDER_ITEM_NAME] * max(
            0, _PROG_WONDER_COPIES - held.count(Rules._WONDER_ITEM_NAME))
        rng.shuffle(pending)
        chosen: list[str] = []
        while len(chosen) < need:
            hero_set = heroes(held + chosen)
            scored = [(p, n) for n in pending
                      if (p := self._fott32_points(n, civ32, hero_set)) is not None]
            if not scored:
                break
            pick = next((n for p, n in scored if p >= 1), scored[0][1])
            pending.remove(pick)
            chosen.append(pick)
        stack = sorted(n for n in catalog
                       if isinstance(Items.NAME_TO_ITEM[n].type, _FOTT32_STACKABLE))
        rng.shuffle(stack)
        while stack and len(chosen) < need:
            chosen.append(stack[(len(chosen)) % len(stack)])

        parents = [loc for loc in self._checks() if loc.id in Locations.CHECK_BONUS_IDS]
        rng.shuffle(parents)
        spots = [(loc, k) for k in range(Locations.CHECK_BONUS_PER_CHECK) for loc in parents]
        for loc, k in spots[:len(chosen)]:
            loc_id = Locations.CHECK_BONUS_IDS[loc.id][k]
            parent = self.multiworld.get_location(loc.global_name(), self.player)
            parent.parent_region.locations.append(Location(
                self.player, Locations.location_id_to_name[loc_id], loc_id, parent.parent_region))
            self.check_bonus_parents[loc_id] = loc.global_name()
        overflow = len(chosen) - min(len(chosen), len(spots))
        kept = sorted((s for s in self._kept_scenarios() if s.global_number != 32),
                      key=lambda s: Rules._SCENARIO_DATA[s.global_number][1:3])
        added = 0
        while added < overflow:
            open_ = [s for s in kept
                     if self.victory_bonus_counts.get(s.global_number, 0) < Locations.MAX_VICTORY_BONUS]
            if not open_:
                break
            for scenario in open_[:overflow - added]:
                i = self.victory_bonus_counts.get(scenario.global_number, 0)
                loc_id = Locations.VICTORY_BONUS_IDS[scenario][i]
                region = self.multiworld.get_region(scenario.region_name, self.player)
                region.locations.append(
                    Location(self.player, Locations.location_id_to_name[loc_id], loc_id, region))
                self.victory_bonus_counts[scenario.global_number] = i + 1
                added += 1
        chosen = chosen[:len(self.check_bonus_parents) + added]

        items = []
        for name in chosen:
            item = self.create_item(name)
            if item.advancement:
                item.classification = ItemClassification.useful
            items.append(item)
        logger.info(f"AoMR: FotT 32 top-up: {current} usable filler/useful items, added "
                    f"{len(items)} ({len(self.check_bonus_parents)} check bonus, "
                    f"{added} Victory Bonus checks)")
        return items

    def create_items(self) -> None:
        """
        Build the item pool.

        Pool tiers (in order):
        1. Progression items — section unlocks, age unlocks, unit progression
        2. Atlantis Key — in pool for atlantis_key mode only; beat_70_percent_of_missions mode gates
           the Final section directly on completion count (no key item needed)
        3. Useful items — round-robined evenly across types
        4. Filler items — pad any remaining slots; also absorbs items removed
           by options (starting age unlocks, hero abilities disabled)

        Starting age unlocks and the starting section are precollected and do
        not occupy location slots. Hero abilities items are skipped entirely
        when hero_abilities is disabled; dynamic filler padding covers the gap.
        """
        start_campaign = self._starting_campaign()
        final_mode     = self._final_mode()

        hero_abilities_on = bool(self.options.hero_abilities.value)
        hero_ability_types = (Items.HeroSpecialEffect, Items.HeroActionBoost, Items.ArkantosHousing,
                              Items.ChironSwimmingLessons)
        myth_unit_types    = (Items.MythUnitUnlockProgression, Items.MythUnitUnlockUseful,
                               Items.MythUnitUnlockFiller, Items.AtlanteanMythUnitUnlock,
                               Items.ChineseMythUnitUnlock, Items.JapaneseMythUnitUnlock,
                               Items.AztecMythUnitUnlock)
        atlantean_types    = (Items.AtlanteanUnitUnlockProgression, Items.AtlanteanUnitUnlockUseful,
                               Items.AtlanteanMythUnitUnlock)
        chinese_types      = (Items.ChineseUnitUnlockProgression, Items.ChineseUnitUnlockUseful,
                               Items.ChineseMythUnitUnlock)
        japanese_types     = (Items.JapaneseUnitUnlockProgression, Items.JapaneseUnitUnlockUseful,
                               Items.JapaneseMythUnitUnlock)
        aztec_types        = (Items.AztecUnitUnlockProgression, Items.AztecUnitUnlockUseful,
                               Items.AztecMythUnitUnlock)
        random_major_gods_on        = bool(self.options.random_major_gods.value)
        # Native-DLC-civ campaigns: their scenarios are played as that civ, so the
        # civ's unit items must be in the pool whenever the campaign is enabled,
        # even with random_major_gods off (otherwise those scenarios are
        # unbeatable — see the Atlantean/Chinese skip guards below).
        _new_atlantis_in_pool = Campaigns.aomCampaignData.NEW_ATLANTIS not in self.disabled_campaigns
        _pillars_in_pool      = Campaigns.aomCampaignData.PILLARS_OF_THE_GODS not in self.disabled_campaigns

        # Age unlocks are never precollected — players use start_inventory or
        # start_inventory_from_pool in their YAML if they want starting unlocks.
        starting_age_unlocks = {
            "Greek": 0, "Egyptian": 0, "Norse": 0, "Atlantean": 0, "Chinese": 0,
            "Japanese": 0, "Aztec": 0,
        }
        age_unlock_counts: dict[str, int] = {"Greek": 0, "Egyptian": 0, "Norse": 0}

        progression_pool: list[Item] = []
        useful_groups: dict[type, list[str]] = {}
        filler_groups: dict[type, list[str]] = {}

        from .locations.Scenarios import aomScenarioData as _ScenData
        _playable = {s.global_number for s in _ScenData
                     if s.campaign not in self.disabled_campaigns
                     and s.global_number not in self.excluded_scenarios}
        _hero_scenarios = {h: set(scs) & _playable for h, scs in Rules._HERO_ROSTER.items()}
        # NA 5: Kastor is there only via Kastor Joins.
        _hero_scenarios["Kastor"].discard(505)
        # A Joins item is kept only if some playable scenario lacks its hero.
        _joins_hero = {
            Items.aomItemData.KASTOR_JOINS:    "Kastor",
            Items.aomItemData.ODYSSEUS_JOINS:  "Odysseus",
            Items.aomItemData.REGINLEIF_JOINS: "Reginleif",
        }
        _hero_unlock_kept = {j: bool(_playable - _hero_scenarios[h]) for j, h in _joins_hero.items()}
        # FotT 32 (the goal) is always playable, so both always have an effect.
        _hero_unlock_kept[Items.aomItemData.AJAX_AMANRA_DREAMS] = True
        _hero_unlock_kept[Items.aomItemData.CHIRON_DIDNT_DIE] = True
        _reachable_heroes = {h for h, scs in _hero_scenarios.items() if scs}
        for j, h in _joins_hero.items():
            if _hero_unlock_kept[j]:
                _reachable_heroes.add(h)
        # Dreams / Chiron didn't die are useful items that the useful-pool trim
        # could drop; when a hero is only present through one of them, it is
        # front-loaded below so that hero's upgrades are never orphaned.
        _required_hero_unlocks: list[str] = []
        for _unlock, _heroes in ((Items.aomItemData.AJAX_AMANRA_DREAMS, {"Ajax", "Amanra"}),
                                 (Items.aomItemData.CHIRON_DIDNT_DIE, {"Chiron"})):
            if _hero_unlock_kept[_unlock]:
                if not _heroes <= _reachable_heroes:
                    _required_hero_unlocks.append(_unlock.item_name)
                _reachable_heroes |= _heroes

        # Chiron can be on FotT 29-32 only via Chiron didn't die.
        _chiron_swims = bool((_hero_scenarios["Chiron"] | (_playable & {29, 30, 31, 32}))
                             & Rules.DOCK_SCENARIOS)

        def _hero_of_item(it):
            if it == Items.aomItemData.CHIRON_SWIMMING_LESSONS:
                return "Chiron"
            entry = Rules._HERO_SCORE.get(it.item_name)
            return entry[0] if entry else None

        for item in Items.aomItemData:
            item_type = item.type_data
            classification = Items.item_type_to_classification[item_type]

            # Victory, Gem, and ProgressiveShopInfo are locked to specific locations by Rules.py.
            if item_type in (Items.Victory, Items.Gem, Items.ProgressiveShopInfo):
                continue
            if item_type == Items.Trap or (isinstance(item_type, type) and issubclass(item_type, Items.Trap)):
                continue  # traps placed via trap_count option below

            # Chaneque starting-army item is retained only for back-compat with
            # already-generated seeds (XS still spawns Chaneque for its id).
            # New generation uses Centzon Totochtin instead, so keep it out of the pool.
            if item == Items.aomItemData.STARTING_ARMY_CHANEQUE:
                continue

            # Scenario Keys and Key Ring items are not aomItemData enum
            # members (registered as duck-typed objects in items/Items.py).
            # They are pushed explicitly below depending on
            # `self.max_keys_on_keyrings`: 0 -> none, 1 -> per-scenario keys,
            # >=2 -> Key Ring items only.

            # Swimming needs a playable mission with both water and Chiron.
            if item == Items.aomItemData.CHIRON_SWIMMING_LESSONS and not _chiron_swims:
                continue

            # Section unlock items
            if item_type == Items.Campaign:
                if item.type.vanilla_campaign == Campaigns.aomCampaignData.FOTT_FINAL:
                    continue  # Final section has no Campaign item
                if item.type.vanilla_campaign in self.disabled_campaigns:
                    continue  # campaign disabled — no unlock item
                ap_item = self.create_item(item.item_name)
                if item.type.vanilla_campaign == start_campaign:
                    self.multiworld.push_precollected(ap_item)
                else:
                    progression_pool.append(ap_item)
                continue

            # Atlantis Key — always in pool EXCEPT in beat_70_percent_of_missions mode where Rules.py
            # beat_70_percent_of_missions mode gates the Final section on completion count instead
            if item_type == Items.FinalUnlock:
                if final_mode != FinalScenarios.option_beat_70_percent_of_missions:
                    progression_pool.append(self.create_item(item.item_name))
                continue

            # Age unlock items — add 3 base copies per civ + extras for Greek
            # Each civ has exactly one AgeUnlock item now; create_items adds
            # multiple copies explicitly rather than via the enum.
            if item_type == Items.AgeUnlock:
                continue  # handled explicitly below after the item loop

            # Titan Age unlocks — added explicitly below (one per activated civ,
            # gated by random_major_gods + civ exclusion).  Skip here so they
            # aren't also bucketed by the generic useful path (which would
            # duplicate every civ's Titan Age item in the pool).
            if item_type == Items.TitanAgeUnlock:
                continue

            # Hero ability items — skip if disabled; filler padding covers the gap
            if isinstance(item.type, hero_ability_types) and not hero_abilities_on:
                continue

            # Hero items — kept only when their hero appears in at least one
            # playable scenario (see _reachable_heroes above the loop).
            if item in _hero_unlock_kept:
                if not _hero_unlock_kept[item]:
                    continue
            else:
                _item_hero = _hero_of_item(item)
                if _item_hero and _item_hero not in _reachable_heroes:
                    continue

            # Atlantean items — needed when random_major_gods is on OR the New
            # Atlantis campaign (natively Atlantean) is enabled.  Without them the
            # Atlantean NA scenarios (501-505,510-512) have ZERO trainable-unit
            # items, so their per-scenario rules can never be satisfied (the
            # rule requires at least one "Can train <civ unit>") and the
            # scenarios are unbeatable — and a vanilla NA player can't field any
            # Atlantean army.  Skip only when neither condition holds.
            if isinstance(item.type, atlantean_types) \
                    and not random_major_gods_on and _new_atlantis_in_pool is False:
                continue

            # Chinese items — needed when random_major_gods is on OR the Pillars
            # of the Gods campaign (natively Chinese) is enabled (same reasoning
            # as Atlantean/New Atlantis above).
            if isinstance(item.type, chinese_types) \
                    and not random_major_gods_on and _pillars_in_pool is False:
                continue

            # Japanese items — skip if random_major_gods is off (Japanese not in the pool)
            if isinstance(item.type, japanese_types) and not random_major_gods_on:
                continue

            # Aztec items — skip if random_major_gods is off (Aztec not in the pool)
            if isinstance(item.type, aztec_types) and not random_major_gods_on:
                continue

            # Civ-specific items — skip if that civ is excluded (YAML opt-out)
            # OR if it plays none of this seed's scenarios
            # (dead-weight progression items eat scenario slots for nothing).
            # Generic items (starting-armys, heroes, resources) are never skipped.
            if self.effective_excluded_civs:
                # Primary: items with a culture field (unit unlocks, myth unlocks, age unlocks)
                _item_civ = getattr(item.type, "culture", None)
                # Secondary: VillagerCarryCapacity encodes civ in unit_name ("VillagerGreek" etc.)
                # Starting-army items are generic and must never be civ-excluded
                # (e.g. "VillagerGreek"/"VillagerNorse" starting armies spawn for
                # any civ), so the unit_name heuristic skips them.
                if not _item_civ and not isinstance(item.type, Items.StartingArmy):
                    _unit_name = getattr(item.type, "unit_name", "")
                    if   "Greek"    in _unit_name: _item_civ = "Greek"
                    elif "Egyptian" in _unit_name: _item_civ = "Egyptian"
                    elif "Norse"    in _unit_name: _item_civ = "Norse"
                    elif "Atlantean"in _unit_name: _item_civ = "Atlantean"
                    elif "Chinese"  in _unit_name: _item_civ = "Chinese"
                    elif "Japanese" in _unit_name: _item_civ = "Japanese"
                    elif "Aztec"    in _unit_name: _item_civ = "Aztec"
                if _item_civ and _item_civ in self.effective_excluded_civs:
                    continue

            # Starting tech items are added explicitly below (1 copy each)
            if isinstance(item.type, (Items.StartingEconomyTech, Items.StartingMilitaryTech,
                                       Items.StartingDockTech, Items.StartingBuildingsTech)):
                continue

            # "Joins the Campaign" items are catalogued StartingArmyUseful but
            # are treated as progression: each grants a flat +2 points on every
            # scenario (see Rules.count_points), so guaranteeing them reachable
            # raises the guaranteed-points floor that gates high-threshold
            # scenarios under accessibility=full.
            if item in (Items.aomItemData.KASTOR_JOINS,
                        Items.aomItemData.ODYSSEUS_JOINS,
                        Items.aomItemData.REGINLEIF_JOINS):
                _join_item = self.create_item(item.item_name)
                _join_item.classification = ItemClassification.progression
                progression_pool.append(_join_item)
                continue

            # All remaining items bucketed by classification
            if classification == ItemClassification.progression:
                progression_pool.append(self.create_item(item.item_name))
            elif classification == ItemClassification.useful:
                useful_groups.setdefault(item_type, []).append(item.item_name)
            elif classification == ItemClassification.filler:
                filler_groups.setdefault(item_type, []).append(item.item_name)
            else:
                raise ValueError(
                    f"Unhandled classification for {item.item_name}: {classification}"
                )

        _catalog_names = ({it.name for it in progression_pool}
                          | {n for names in useful_groups.values() for n in names}
                          | {n for names in filler_groups.values() for n in names})

        # Myth-unit starting-army throttle (largest_starting_myth_unit_army_size).
        # Too many strong starting myth units gives the player a runaway
        # opening army, so each age tier is capped separately.  Surplus items
        # are dropped from the pool; the existing padding/sizing logic
        # backfills the slots with infinite-filler items.  The human throttle
        # runs after pool assembly (see largest_starting_human_army_size below).
        # Ages sourced from techtree.xml (which tech enables the proto unit).
        # Every StartingArmy proto must land in one of the sets below; an
        # unlisted proto silently counts as human combat.
        _HEROIC_MYTH_REINF_PROTOS: frozenset = frozenset({
            "BattleBoar", "Behemoth", "Hamadryad", "Roc",
            "BaiHu", "Oni", "Tzitzimitl",
            "PiXiu", "TaoTie", "ObsidianButterfly",
        })
        _MYTHIC_MYTH_REINF_PROTOS: frozenset = frozenset({
            "FireGiant", "Siren", "Lampades", "Phoenix", "Colossus",
            "QingLong", "Umibozu", "Ahuizotl",
        })
        _CLASSICAL_MYTH_REINF_PROTOS: frozenset = frozenset({
            "Cyclops", "Wadjet", "Anubite", "Troll", "Draugr",
            "Automaton", "Caladria", "QiLin", "Jorogumo",
            "Chaneque", "CentzonTotochtin",
        })
        _ALL_MYTH_REINF_PROTOS = (_CLASSICAL_MYTH_REINF_PROTOS
                                  | _HEROIC_MYTH_REINF_PROTOS
                                  | _MYTHIC_MYTH_REINF_PROTOS)
        # "Joins the Campaign"-style hero items: never throttled.
        _HERO_REINF_PROTOS: frozenset = frozenset({
            "Reginleif", "OdysseusSPC", "Kastor", "AjaxSPC", "ChironSPC",
        })
        _ECO_REINF_PROTOS: frozenset = frozenset({
            "VillagerGreek", "VillagerAtlantean", "VillagerNorse", "Kuafu",
            "Priest", "Oracle", "RelicMonkey",
        })
        # Myth level -> (Classical, Heroic, Mythic) item caps.  5 is the
        # hand-tuned balance (14 of the 28 myth items); below it every tier
        # shrinks with Mythic dropping out first, above it each tier climbs
        # toward its full size; 10 (None) is uncapped.
        _MYTH_TIER_CAPS = (
            (0, 0, 0), (1, 1, 0), (2, 2, 1), (4, 3, 2), (5, 4, 2),
            (6, 5, 3),
            (7, 6, 4), (8, 7, 5), (8, 8, 6), (9, 9, 7),
            None,
        )
        _myth_caps = _MYTH_TIER_CAPS[self.options.largest_starting_myth_unit_army_size.value]

        def _reinf_proto(name: str) -> str | None:
            _data = Items.NAME_TO_ITEM.get(name)
            if _data is None or not isinstance(_data.type, Items.StartingArmy):
                return None
            return getattr(_data.type, "unit_name", "") or ""

        def _trim_myth_reinf(age_protos: frozenset, cap: int) -> None:
            """Walk useful_groups and filler_groups; collect (type_, name) for
            starting-army items whose proto is in `age_protos`.  If count > cap,
            randomly drop the surplus from the groups."""
            hits: list[tuple] = []
            for _group in (useful_groups, filler_groups):
                for _type, _names in _group.items():
                    if not issubclass(_type, Items.StartingArmy):
                        continue
                    for _name in _names:
                        _data = Items.NAME_TO_ITEM.get(_name)
                        if _data is None:
                            continue
                        _proto = getattr(_data.type, "unit_name", "") or ""
                        if _proto in age_protos:
                            hits.append((_group, _type, _name))
            if len(hits) <= cap:
                return
            self.random.shuffle(hits)
            for _group, _type, _name in hits[cap:]:
                if _name in _group.get(_type, []):
                    _group[_type].remove(_name)
            logger.info(
                f"AoMR: myth-unit starting-army throttle — kept {cap} of "
                f"{len(hits)} candidates (dropped {len(hits) - cap})."
            )

        if _myth_caps is not None:
            _classical_cap, _heroic_cap, _mythic_cap = _myth_caps
            _trim_myth_reinf(_HEROIC_MYTH_REINF_PROTOS, _heroic_cap)
            _trim_myth_reinf(_MYTHIC_MYTH_REINF_PROTOS, _mythic_cap)
            _trim_myth_reinf(_CLASSICAL_MYTH_REINF_PROTOS, _classical_cap)

        # Progressive Wonder — 6 stackable copies, useful classification.
        # Each one the player owns unlocks one wonder-perk tier (see
        # `Items.ProgressiveWonder` docstring and XS APApplyProgressiveWonder).
        # The catalog entry is already added to `useful_groups` once via the
        # main item loop; bump the count to 6 by appending 5 more copies.
        _pw_type = Items.ProgressiveWonder
        _pw_name = Items.aomItemData.PROGRESSIVE_WONDER.item_name
        _existing = useful_groups.get(_pw_type, []).count(_pw_name)
        _extras = max(0, _PROG_WONDER_COPIES - _existing)
        if _extras > 0:
            useful_groups.setdefault(_pw_type, []).extend([_pw_name] * _extras)
        if self.wonder_route:
            _pw_useful = useful_groups[_pw_type]
            for _ in range(_WONDER_ROUTE_COPIES):
                _pw_useful.remove(_pw_name)
                _pw_item = self.create_item(_pw_name)
                _pw_item.classification = ItemClassification.progression
                progression_pool.append(_pw_item)

        # Age unlock items, precollecting starting unlocks.
        # 4 copies per civ: 1=Classical, 2=Heroic, 3=Mythic, 4=Titan.
        # The 4th copy is the former per-civ Titan Age item, now folded into the
        # progressive track (see Items.AgeUnlock / Items.TitanAgeUnlock).
        age_unlock_config = [
            (Items.aomItemData.GREEK_AGE_UNLOCK,    "Greek",    4),
            (Items.aomItemData.EGYPTIAN_AGE_UNLOCK, "Egyptian", 4),
            (Items.aomItemData.NORSE_AGE_UNLOCK,    "Norse",    4),
        ]
        # DLC-civ age unlocks.  Added when random_major_gods is on, OR when that
        # civ's native campaign is enabled — the New Atlantis scenarios are
        # vanilla Atlantean and Pillars of the Gods is vanilla Chinese, so those
        # campaigns need their age unlocks to gate Classical/Heroic/Mythic even
        # with random_major_gods off (without them, age-advancing NA/PoTG
        # scenarios like 502/510 are unbeatable).  Japanese/Aztec have no native
        # campaign, so they ride solely on random_major_gods.
        if random_major_gods_on or _new_atlantis_in_pool:
            age_unlock_config.append(
                (Items.aomItemData.ATLANTEAN_AGE_UNLOCK, "Atlantean", 4)
            )
        if random_major_gods_on or _pillars_in_pool:
            age_unlock_config.append(
                (Items.aomItemData.CHINESE_AGE_UNLOCK, "Chinese", 4)
            )
        if random_major_gods_on:
            age_unlock_config.append(
                (Items.aomItemData.JAPANESE_AGE_UNLOCK, "Japanese", 4)
            )
            age_unlock_config.append(
                (Items.aomItemData.AZTEC_AGE_UNLOCK, "Aztec", 4)
            )
        for item_data, culture, count in age_unlock_config:
            # Skip age unlocks for civs that play none of this seed's
            # scenarios (YAML-excluded, or never assigned / vanilla).
            if culture in self.effective_excluded_civs:
                continue
            precollect_n = starting_age_unlocks[culture]
            for i in range(count):
                ap_item = self.create_item(item_data.item_name)
                if i < precollect_n:
                    self.multiworld.push_precollected(ap_item)
                else:
                    progression_pool.append(ap_item)

        # Titan Age unlocks — RETIRED.  The Titan Age is now the 4th copy of the
        # Progressive Age Unlock added above, so no standalone Titan items are
        # placed into the pool anymore (the TitanAgeUnlock items remain defined
        # only for backwards compatibility with pre-overhaul seeds).

        # Starting Tech items — 1 copy each.
        # Economy and Military are Useful; Dock and Buildings are Filler.
        # Each item grants all techs of that category up to the scenario's starting age.
        for tech_item in [
            Items.aomItemData.STARTING_ECONOMY_TECH,
            Items.aomItemData.STARTING_MILITARY_TECH,
        ]:
            useful_groups.setdefault(type(tech_item.type), []).append(tech_item.item_name)
        _filler_techs = [Items.aomItemData.STARTING_BUILDINGS_TECH]
        if _playable & Rules.DOCK_SCENARIOS:
            _filler_techs.append(Items.aomItemData.STARTING_DOCK_TECH)
        for tech_item in _filler_techs:
            filler_groups.setdefault(type(tech_item.type), []).append(tech_item.item_name)

        # Scenario unlock items.
        #   max_keys_on_keyrings == 0 -> nothing pushed (feature disabled).
        #   max_keys_on_keyrings == 1 -> one Scenario Key per active scenario
        #       pushed individually (classic per-scenario-key behavior); the
        #       sphere-1 starter key (if any) is precollected.
        #   max_keys_on_keyrings >= 2 -> one Scenario Key Ring per bundle
        #       pushed instead; the starter ring is precollected. Receiving a
        #       ring unlocks every scenario it carries (handled client-side).
        if self.max_keys_on_keyrings == 1:
            starter_ids = set(self.starter_scenario_key_ids)
            for sid, kid in self.scenario_to_key_id.items():
                key_name = Items.item_id_to_name[kid]
                ap_item = self.create_item(key_name)
                if kid in starter_ids:
                    self.multiworld.push_precollected(ap_item)
                else:
                    progression_pool.append(ap_item)
        elif self.max_keys_on_keyrings >= 2:
            for ring_item_id, ring_name in self.ring_display_names.items():
                ap_item = self.create_item(ring_name)
                if ring_item_id == self.starter_ring_item_id:
                    self.multiworld.push_precollected(ap_item)
                else:
                    progression_pool.append(ap_item)

        # Point items logic must see move out of the useful/filler groups before
        # the civ split.
        for _group in (useful_groups, filler_groups):
            for _names in _group.values():
                for _name in [n for n in _names if Rules.counts_in_logic(n)]:
                    _item = self.create_item(_name)
                    _item.classification = ItemClassification.progression_skip_balancing
                    progression_pool.append(_item)
                _names[:] = [n for n in _names if not Rules.counts_in_logic(n)]

        self._cap_points_gates(
            Counter(it.name for it in progression_pool
                    + [i for i in self.multiworld.precollected_items[self.player] if i.advancement]),
            _TRIM_MARGINS[0])
        civ_extras = self._split_civ_items(progression_pool, (useful_groups, filler_groups))

        # Visible location count:
        #   Campaign non-COMPLETION locations minus the locations Rules.py locks
        #   to fixed items (which therefore can't hold pool items).
        #
        # Always-locked: scenario 32 Victory is locked to the Victory item.
        # Gem-shop-locked (when enabled): every other Victory location holds a
        #   Gem (place_gems) and every Progressive Info hint slot holds a
        #   Progressive Shop Info item (place_progressive_shop_info).
        # The shop item slots remain free fill targets.
        gem_shop_on = self.gem_shop_enabled
        checks = self._checks()
        visible_location_count = len(checks) - 1  # scenario 32 Victory holds the Victory item
        if gem_shop_on:
            # Subtract the remaining Victory locations — Rules.place_gems locks
            # every Victory except scenario 32 (which is already subtracted above).
            # When start_inventory_from_pool requested N Gems, place_gems skips
            # N Victories so they become free-fill — reduce the locked count
            # by N to keep visible_location_count consistent.
            locked_gem_count = sum(1 for loc in checks
                                   if loc.type == Locations.aomLocationType.VICTORY) - 1
            _n_starting_gems = int(getattr(self, "starting_gems_from_pool", 0))
            locked_gem_count = max(0, locked_gem_count - _n_starting_gems)
            visible_location_count -= locked_gem_count
            # Active shop item slots are free fill targets.
            visible_location_count += len(self.shop_active_item_ids)
            # Progressive Shop Info hint slots are locked by
            # Rules.place_progressive_shop_info — do NOT add them.
            # Shop E card locations are fully force-placed by
            # `Rules.place_shop_e_items` (4 useful + 44 filler drawn off the
            # top of the useful/filler pools) so they do NOT contribute to
            # visible_location_count and their items don't enter `itempool`.

        # Progression-legal location count: scenario locations that can host
        # progression items, plus only the shop slots that allow progression
        # (per max_progression_items_in_each_shop; Marsh tier never allows
        # progression). visible_location_count above includes ALL shop item
        # slots, which masks the real squeeze when shops forbid progression —
        # so we re-check here with the tighter count and fail early with a
        # clear message instead of dying inside Fill.
        progression_legal_count = (len(checks)
                                   - 1  # scenario 32 Victory holds the Victory item
                                   - len(Rules.FOTT_32_FILLER_OBJECTIVES))  # EXCLUDED by exclude_scenario_32_locations
        if gem_shop_on:
            progression_legal_count -= locked_gem_count
            progression_legal_count += sum(
                len(slots) for slots in self.shop_progression_slots.values()
            )

        _bonus = self._fit_progression(progression_pool, civ_extras, progression_legal_count)
        visible_location_count  += _bonus
        progression_legal_count += _bonus

        if len(progression_pool) > progression_legal_count:
            raise ValueError(
                f"AoMR: progression pool ({len(progression_pool)} items) "
                f"exceeds the number of locations that can legally hold "
                f"progression items ({progression_legal_count}). "
                f"Causes: too few enabled campaigns, per-scenario keys "
                f"(max_keys_on_keyrings=1) inflating the pool, "
                f"max_progression_items_in_each_shop=0 blocking shop slots, "
                f"or random_major_gods adding civ items without enough "
                f"scenario locations to host them. "
                f"Fixes: enable more campaigns, raise max_keys_on_keyrings "
                f"so keys bundle onto rings, "
                f"raise max_progression_items_in_each_shop, enable relicsanity, "
                f"or disable random_major_gods."
            )

        # Trap cycle — deck-of-cards pool: every enabled trap type is shuffled,
        # popped one at a time, then the deck is reshuffled when empty so no
        # trap type repeats until every other type has been drawn.
        #
        # Adding a NEW TRAP is automatic from this list's perspective:
        #   1. Add a `TRAP_<NAME>` entry in items/Items.py (Trap(trap_type=N)).
        #   2. Add the matching trapType case in triggers/archipelago.xs:
        #        APTrapGetName, the targeting `else if` block (only for
        #        non-default targets), and the execution dispatch.
        #   3. Confirm the GP name exists in Memory Files/god powers/
        #      all_god_power_names.txt.
        # The trap is auto-included here on next generation; no edit to this
        # file needed.  To EXCLUDE a trap (buggy / non-castable in current
        # build), add its item_name to the module-level `_DISABLED_TRAPS` —
        # keeps the item in the catalog (so existing seeds don't break) but
        # removes it from the active trap pool.
        _trap_deck_base = [
            it.item_name for it in Items.aomItemData
            if it.type_data == Items.Trap
            and it.item_name not in _DISABLED_TRAPS
        ]
        # Build infinite deck: reshuffle each time a full cycle completes
        _trap_deck: list[str] = []
        def _next_trap() -> str:
            nonlocal _trap_deck
            if not _trap_deck:
                _trap_deck = list(_trap_deck_base)
                self.random.shuffle(_trap_deck)
            return _trap_deck.pop()

        trap_pct = int(self.options.trap_percentage.value)  # 0-100

        # Flatten useful and filler into shuffled lists
        all_useful  = [n for names in useful_groups.values() for n in names]
        all_filler  = [n for names in filler_groups.values() for n in names]
        # Infinite padding pool: filler items only (never useful, so the
        # EXCLUDED slots always have enough filler to fill them).
        # Build from filler_groups (already filtered by campaign/civ/hero-ability
        # exclusions in the main item loop) rather than iterating Items.aomItemData
        # directly — otherwise Chiron/Arkantos/Kastor/etc. filler items would leak
        # into the infinite padding pool even when their campaigns are disabled.
        all_nonreinf_filler_inf = [
            name
            for type_, names in filler_groups.items()
            for name in names
            if not issubclass(type_, Items.StartingArmy)
        ]
        # Snapshot the filtered filler names for get_filler_item_name() so
        # framework-level filler requests (item_links, start_inventory_from_pool,
        # multiworld padding) can't mint items for excluded civs/campaigns.
        self._filler_name_pool = [
            name
            for type_, names in filler_groups.items()
            for name in names
            if not issubclass(type_, (Items.Gem, Items.StartingArmy))
        ]

        # Cap "Joins the Campaign" items at exactly 1 copy in the pool.
        # They appear once via all_useful (each is a unique enum member), but
        # this deduplication makes the cap explicit and robust against future changes.
        _joins_item_names = frozenset({
            Items.aomItemData.REGINLEIF_JOINS.item_name,
            Items.aomItemData.ODYSSEUS_JOINS.item_name,
            Items.aomItemData.KASTOR_JOINS.item_name,
        })
        _seen_joins: set = set()
        _deduped_useful = []
        for _name in all_useful:
            if _name in _joins_item_names:
                if _name in _seen_joins:
                    continue
                _seen_joins.add(_name)
            _deduped_useful.append(_name)
        all_useful = _deduped_useful

        self.random.shuffle(all_useful)
        for _name in _required_hero_unlocks:
            if _name in all_useful:
                all_useful.remove(_name)
                all_useful.insert(0, _name)
        all_useful = civ_extras + all_useful
        self.random.shuffle(all_filler)
        self.random.shuffle(all_nonreinf_filler_inf)

        # Shop E force-placement reservation.  When Shop E is enabled, reserve
        # 4 useful-or-worse names + 44 filler names off the top of the shuffled
        # pools so `Rules.place_shop_e_items` can place them on the 48 card
        # locations.  These items do NOT enter `itempool`, so the locations are
        # invisible to AP's fill — necessary because adding 48 EXCLUDED slots
        # plus 48 padding filler crowded out progression placement on
        # all-campaigns + relicsanity + key-rings + random-major-gods configs.
        self.shop_e_forced_items: dict[int, str] = {}
        if getattr(self, "shop_e_enabled", False):
            e_useful_ids = set(getattr(self, "shop_e_useful_ids", set()))
            e_hint_ids   = set(getattr(self, "shop_e_hint_ids", set()))
            e_active_ids = list(getattr(self, "shop_e_active_ids", set()))
            # Shop E filler cards roll traps at HALF the YAML trap rate, so even
            # at trap_percentage=100 only ~half of Shop E filler becomes traps.
            shop_e_trap_pct = trap_pct // 2

            def _e_placeholder() -> str:
                # Non-draining filler from the infinite pool — used where a card
                # has no real reward (hint cards) so the meaningful filler pool
                # is not consumed.
                return all_nonreinf_filler_inf[
                    len(self.shop_e_forced_items) % len(all_nonreinf_filler_inf)
                ]

            # Useful slots first.
            for _lid in e_useful_ids:
                if all_useful:
                    self.shop_e_forced_items[_lid] = all_useful.pop()
                elif all_filler:
                    self.shop_e_forced_items[_lid] = all_filler.pop()
                else:
                    self.shop_e_forced_items[_lid] = _e_placeholder()
            # Remaining active slots: hint cards hold no real reward (the client
            # fires a mission hint and never checks the location); filler cards
            # hold filler, or a trap at half the YAML trap rate.
            for _lid in e_active_ids:
                if _lid in e_useful_ids:
                    continue
                if _lid in e_hint_ids:
                    self.shop_e_forced_items[_lid] = _e_placeholder()
                elif shop_e_trap_pct > 0 and self.random.randint(1, 100) <= shop_e_trap_pct:
                    self.shop_e_forced_items[_lid] = _next_trap()
                elif all_filler:
                    self.shop_e_forced_items[_lid] = all_filler.pop()
                else:
                    self.shop_e_forced_items[_lid] = _e_placeholder()

        # Useful-pool capacity guard.  If the useful list is longer than the
        # slots that can hold it, Fill's remaining_fill phase errors with "No
        # more spots to place N items".  Trim the surplus and let the infinite
        # filler padding loop downstream cover those slots instead.
        _excluded_count = len(Rules.FOTT_32_FILLER_OBJECTIVES)
        # Safety buffer: AP's fill is not optimal — useful items can fail to
        # place even when the raw count fits, because filler items might grab
        # useful-capable slots before the last few useful items are placed.
        # Reserve ~10% of capacity as slack so the filler pool always has more
        # room than the filler-only (EXCLUDED) demand.
        _safety = (visible_location_count - len(progression_pool)) // 6
        useful_capacity = max(
            0,
            visible_location_count
            - _excluded_count
            - len(progression_pool)
            - _safety
            - self.filler_gem_count,
        )
        if len(all_useful) > useful_capacity:
            _trimmed = len(all_useful) - useful_capacity
            logger.warning(
                f"AoMR: useful pool ({len(all_useful)}) exceeds useful-capable "
                f"slot count ({useful_capacity} = {visible_location_count} slots "
                f"- {_excluded_count} excluded - {len(progression_pool)} "
                f"progression). Dropping {_trimmed} useful items; filler "
                "padding will cover those slots."
            )
            all_useful = all_useful[:useful_capacity]

        # Fill remaining slots in two phases:
        #   Unique phase  (while either pool has items): the first _USEFUL_FIRST
        #     items are useful, then 1:1 useful:filler alternation.
        #     Useful exhausted mid-phase → draw filler that turn instead.
        #     Filler exhausted mid-phase → cycle infinite non-starting-army filler.
        #   Padding phase (both pools exhausted): pure filler from the infinite
        #     filler pool.  No useful items in padding.
        # Trap replacement: filler/overflow turns roll against trap_pct; useful turns roll
        # against useful_trap_pct (10% of trap_pct).
        itempool: list[Item] = []
        itempool.extend(progression_pool)
        remaining_slots = visible_location_count - len(itempool)

        u_idx = f_idx = inf_idx = 0
        useful_trap_pct = trap_pct // 10  # 10% of the filler trap rate
        want_useful = True   # unique phase: alternates each slot
        for _ in range(remaining_slots):
            both_exhausted = (u_idx >= len(all_useful)) and (f_idx >= len(all_filler))

            if both_exhausted:
                # Padding phase: pure filler (trap-substituted at trap_pct).
                pad_name = all_nonreinf_filler_inf[inf_idx % len(all_nonreinf_filler_inf)]
                inf_idx += 1
                if trap_pct > 0 and self.random.randint(1, 100) <= trap_pct:
                    itempool.append(self.create_item(_next_trap()))
                else:
                    itempool.append(self.create_item(pad_name))
            else:
                # Unique phase: 1:1 useful:filler
                if want_useful:
                    if u_idx < len(all_useful):
                        useful_name = all_useful[u_idx]; u_idx += 1
                        if useful_trap_pct > 0 and self.random.randint(1, 100) <= useful_trap_pct:
                            itempool.append(self.create_item(_next_trap()))
                        else:
                            _useful_item = self.create_item(useful_name)
                            if _useful_item.advancement:
                                _useful_item.classification = ItemClassification.useful
                            itempool.append(_useful_item)
                    else:
                        # Useful exhausted — draw filler instead
                        if f_idx < len(all_filler):
                            filler_name = all_filler[f_idx]; f_idx += 1
                        else:
                            filler_name = all_nonreinf_filler_inf[inf_idx % len(all_nonreinf_filler_inf)]
                            inf_idx += 1
                        if trap_pct > 0 and self.random.randint(1, 100) <= trap_pct:
                            itempool.append(self.create_item(_next_trap()))
                        else:
                            itempool.append(self.create_item(filler_name))
                else:
                    # Filler turn — never fall back to useful
                    if f_idx < len(all_filler):
                        filler_name = all_filler[f_idx]; f_idx += 1
                    else:
                        filler_name = all_nonreinf_filler_inf[inf_idx % len(all_nonreinf_filler_inf)]
                        inf_idx += 1
                    if trap_pct > 0 and self.random.randint(1, 100) <= trap_pct:
                        itempool.append(self.create_item(_next_trap()))
                    else:
                        itempool.append(self.create_item(filler_name))
                want_useful = u_idx < _USEFUL_FIRST or not want_useful

        # Human starting-army throttle (largest_starting_human_army_size): keep
        # tenths of the human starting-army items this seed actually drew
        # (itempool + Shop E reservations) and swap the rest for padding
        # filler.  Runs after assembly because small seeds never draw the whole
        # unique pool.  Economy units are drawn under a 20%..45% band of the
        # kept count (natural share ~30%); both bounds round up, and the floor
        # rises when combat units can't fill the rest.
        _non_human_protos = _ALL_MYTH_REINF_PROTOS | _HERO_REINF_PROTOS
        _eco_slots: list[tuple[str, int]] = []
        _combat_slots: list[tuple[str, int]] = []
        for _where, _key, _name in (
            [("pool", i, it.name) for i, it in enumerate(itempool) if not it.advancement]
            + [("shop_e", lid, n) for lid, n in self.shop_e_forced_items.items()]
        ):
            _proto = _reinf_proto(_name)
            if _proto is None or _proto in _non_human_protos:
                continue
            (_eco_slots if _proto in _ECO_REINF_PROTOS else _combat_slots).append((_where, _key))
        _human_total = len(_eco_slots) + len(_combat_slots)
        _human_keep = round(self.options.largest_starting_human_army_size.value * _human_total / 10)
        if _human_keep < _human_total:
            _eco_hi = min(len(_eco_slots), (_human_keep * 45 + 99) // 100)
            _eco_lo = max(min(_eco_hi, (_human_keep * 20 + 99) // 100),
                          _human_keep - len(_combat_slots))
            _n_eco = self.random.randint(_eco_lo, max(_eco_lo, _eco_hi))
            self.random.shuffle(_eco_slots)
            self.random.shuffle(_combat_slots)
            for _where, _key in _eco_slots[_n_eco:] + _combat_slots[_human_keep - _n_eco:]:
                _pad = all_nonreinf_filler_inf[inf_idx % len(all_nonreinf_filler_inf)]
                inf_idx += 1
                if _where == "pool":
                    itempool[_key] = self.create_item(_pad)
                else:
                    self.shop_e_forced_items[_key] = _pad
            logger.info(
                f"AoMR: human starting-army throttle — kept {_human_keep} of "
                f"{_human_total} ({_n_eco} economy)."
            )

        # gems_as_filler: exactly filler_gem_count pool items become Gems, as
        # the shop was sized for that total.  Filler first; traps, then useful
        # items only if the estimate outran the real filler.
        if self.filler_gem_count:
            _filler_names = {it.item_name for it in Items.filler_items}
            # Not the point items logic promoted to progression: the seed needs those.
            _filler_spots = [i for i, it in enumerate(itempool)
                             if it.name in _filler_names and not it.advancement]
            _gem_spots = self.random.sample(_filler_spots, min(self.filler_gem_count, len(_filler_spots)))
            for _kind in (ItemClassification.trap, ItemClassification.useful):
                _short = self.filler_gem_count - len(_gem_spots)
                if _short <= 0:
                    break
                _more = [i for i, it in enumerate(itempool) if it.classification == _kind]
                _gem_spots += self.random.sample(_more, min(_short, len(_more)))
            for i in _gem_spots:
                itempool[i] = self.create_item(Items.aomItemData.GEM.item_name)
            logger.info(
                f"AoMR: gems_as_filler turned {len(_gem_spots)} of {len(_filler_spots)} "
                "pool filler items into Gems."
            )

        if len(itempool) != visible_location_count:
            raise ValueError(
                f"Item pool size mismatch after padding. "
                f"Visible locations: {visible_location_count}, "
                f"items in pool: {len(itempool)}."
            )

        # Authoritative feasibility clamp — now that the real pool exists, tighten
        # the 70% threshold against actual point-item counts (the generate_early
        # clamp overcounts with 99-of-everything). Runs before set_rules/slot_data.
        self._cap_points_gates(
            Counter(it.name for it in itempool
                    + list(self.multiworld.precollected_items[self.player]) if it.advancement),
            1.0)
        self._reclamp_final_threshold(itempool)

        # Pre-collected starting Gems (from start_inventory_from_pool: Gem: N).
        # Pushed here so they aren't part of itempool — place_gems already
        # skipped N Victory locations to free up the equivalent free-fill
        # slots, which itempool padding above filled with filler/useful.
        _n_pre_gems = int(getattr(self, "starting_gems_from_pool", 0))
        if _n_pre_gems > 0:
            for _ in range(_n_pre_gems):
                self.multiworld.push_precollected(
                    self.create_item(Items.aomItemData.GEM.item_name)
                )
        for _ in range(self.starting_psi_to_precollect):
            self.multiworld.push_precollected(
                self.create_item(Items.aomItemData.PROGRESSIVE_SHOP_INFO.item_name)
            )

        itempool += self._top_up_fott32(itempool, _catalog_names)

        # Split itempool: route a percentage of filler items into
        # self.local_filler_items so pre_fill can place them locally.
        local_pct = self.options.local_filler_frequency.value  # 0-75
        if local_pct > 0 and self.ut_players > 1:
            filler_item_names = {item.item_name for item in Items.filler_items}
            # Not the point items logic promoted to progression: pre_fill places
            # these without checking item rules.
            filler_indices = [i for i, it in enumerate(itempool)
                              if it.name in filler_item_names and not it.advancement]
            n_local = int(len(filler_indices) * (local_pct / 100))
            self.random.shuffle(filler_indices)
            local_indices = set(filler_indices[:n_local])
            for i, it in enumerate(itempool):
                if i in local_indices:
                    self.local_filler_items.append(it)
                else:
                    self.multiworld.itempool.append(it)
        else:
            self.multiworld.itempool += itempool

    def set_rules(self) -> None:
        """Archipelago hook — install access/completion rules and forced
        placements (Victory, Gem, Progressive Shop Info).  Delegates to
        `rules/Rules.py::set_rules`.  A check bonus check takes its check's
        rules."""
        Rules.set_rules(self)
        for loc_id, parent_name in self.check_bonus_parents.items():
            parent = self.multiworld.get_location(parent_name, self.player)
            loc = self.multiworld.get_location(Locations.location_id_to_name[loc_id], self.player)
            loc.access_rule = parent.access_rule
            loc.item_rule = parent.item_rule
            loc.progress_type = parent.progress_type

    def pre_fill(self) -> None:
        """Pre-fill phase.  Places locally-staged filler items into this
        player's own unfilled locations using `fast_fill` (only when
        `local_filler_frequency > 0` and the multiworld has more than one
        player)."""
        # --- Local-filler fast_fill ---
        if self.local_filler_items:
            from Fill import fast_fill
            unfilled = self.multiworld.get_unfilled_locations(self.player)
            self.random.shuffle(unfilled)
            self.random.shuffle(self.local_filler_items)
            fast_fill(self.multiworld, self.local_filler_items, unfilled)


    def write_spoiler(self, spoiler_handle) -> None:
        """Emit the seed's scenario list (with Victory Bonus counts) and, when
        `max_keys_on_keyrings >= 2`, the Key Ring legend into the spoiler log."""
        from .locations.Scenarios import aomScenarioData
        sid_to_display = {s.global_number: s.display_name for s in aomScenarioData}

        slot_label = f"Player {self.player}"
        try:
            player_name = self.multiworld.get_player_name(self.player)
            slot_label = f"{slot_label} ({player_name})"
        except Exception:
            pass

        bonus = getattr(self, "victory_bonus_counts", {})
        check_bonus = Counter(
            Locations.aomLocationData(Locations.CHECK_BONUS_ID_TO_PARENT[i]).scenario.global_number
            for i in getattr(self, "check_bonus_parents", {}))
        spoiler_handle.write(
            f"\n\nAge of Mythology Retold — Scenarios in this seed ({slot_label}):\n"
        )
        for s in aomScenarioData:
            if s.campaign in self.disabled_campaigns or s.global_number in self.excluded_scenarios:
                continue
            extra = "".join(
                f" (+{counts[s.global_number]} {label})"
                for counts, label in ((bonus, "Victory Bonus"), (check_bonus, "check bonus"))
                if counts.get(s.global_number))
            spoiler_handle.write(f"  {s.display_name}{extra}\n")

        if int(getattr(self, "max_keys_on_keyrings", 0)) < 2:
            return
        if not self.ring_item_id_to_scenarios:
            return

        spoiler_handle.write(
            f"\n\nAge of Mythology Retold — Key Ring contents ({slot_label}):\n"
        )
        # Order rings by their index (1, 2, 3, ...).
        ordered = sorted(
            self.ring_item_id_to_scenarios.items(),
            key=lambda kv: Items.RING_ITEM_ID_TO_INDEX.get(kv[0], kv[0]),
        )
        starter_id = self.starter_ring_item_id
        for ring_item_id, scenarios in ordered:
            ring_name = self.ring_display_names.get(
                ring_item_id, Items.item_id_to_name.get(ring_item_id, str(ring_item_id))
            )
            tag = " [starter]" if ring_item_id == starter_id else ""
            spoiler_handle.write(f"  {ring_name}{tag}:\n")
            for sid in scenarios:
                key_name = Items.item_id_to_name.get(
                    self.scenario_to_key_id.get(sid, -1),
                    f"{sid_to_display.get(sid, sid)} Scenario Key",
                )
                spoiler_handle.write(f"    - {key_name}\n")


    def fill_slot_data(self) -> Mapping[str, Any]:
        """Archipelago hook — produce the per-slot data blob that the
        Archipelago server stores and ships to the client at connect time.

        Everything the running game needs to know up-front lives here:
        version stamps, disabled campaigns, world id, final-mode flag,
        random_major_gods state and god/minor-god/archaic/godpower
        assignments, plus shop assignments + per-slot item details when
        gem_shop is enabled.

        Receiver: client/ApClient.py — copies fields into `self.game_ctx`
        (see `_load_slot_data`) which then feeds GameClient.py for XS
        emission.

        Bumping schema: increment `version_minor` for additive changes;
        bump `version_major` only when older clients can't read the new
        payload (then update ApClient.py compatibility checks)."""
        data: dict = {
            "version_public": 0,
            "version_major":  2,
            "version_minor":  6,
            "disabled_campaigns": [c.id for c in self.disabled_campaigns],
            "excluded_scenarios": sorted(getattr(self, "excluded_scenarios", set())),
            "points_scale":   float(getattr(self, "points_scale", 1.0)),
            "points_caps":    {str(n): c for n, c in self.points_caps.items()},
            "world_id":       ((time.time_ns() >> 17) + self.player) & 0x7FFF_FFFF,
            "final_mode":     int(self.options.final_scenarios.value),
            "x_scenarios":    int(self.final_threshold),
            "random_major_gods":      bool(self.options.random_major_gods.value),
            "gem_shop":       self.gem_shop_enabled,
            "relicsanity":    self.relicsanity_enabled,
            "optional_objectives": self.optional_objectives_enabled,
            "excluded_civs":  sorted(self.effective_excluded_civs),
            "ut_seed":        str(self.ut_seed),
            "ut_players":     self.ut_players,
            "ut_options":     self.ut_options,
        }
        # Every copy of this slot's items, wherever placed (Civilizations tab).
        _items = [loc.item for loc in self.multiworld.get_filled_locations()]
        _items += self.multiworld.precollected_items[self.player]
        _codes = [it.code for it in _items if it.player == self.player and it.code is not None]
        data["item_pool_counts"] = {str(c): _codes.count(c) for c in set(_codes)}
        # Victory gems the player can deduce from YAML settings alone.  Starting
        # gems free up random victories, so then none is knowable.
        gem_name = Items.aomItemData.GEM.item_name
        data["known_gem_victories"] = [
            loc.address for loc in self.multiworld.get_locations(self.player)
            if loc.locked and loc.item is not None and loc.item.name == gem_name
        ] if self.gem_shop_enabled and not int(getattr(self, "starting_gems_from_pool", 0)) else []
        if self.options.random_major_gods:
            data["god_assignments"] = self.god_assignments
        data["minor_god_assignments"] = self.minor_god_assignments
        data["minor_god_full"]        = self.minor_god_full
        data["archaic_forbids"]       = self.archaic_forbids
        data["god_power_assignments"] = self.god_power_assignments
        data["trap_percentage"]       = int(self.options.trap_percentage.value)
        data["death_link"]            = bool(self.options.death_link.value)
        data["restart_sends_death_link"] = bool(self.options.restart_sends_death_link.value)
        data["lose_town_center_sends_death_link"] = bool(self.options.lose_town_center_sends_death_link.value)
        data["lose_x_villagers_sends_death_link"] = int(self.options.lose_x_villagers_sends_death_link.value)
        data["trap_link"]             = bool(self.options.trap_link.value)
        data["death_link_traps"] = sorted(
            it.type.trap_type for it in Items.aomItemData
            if it.type_data == Items.Trap
            and it.item_name not in _DISABLED_TRAPS
            and it.item_name in _DEATH_LINK_TRAPS
        )
        data["trap_link_traps"] = sorted(
            it.type.trap_type for it in Items.aomItemData
            if it.type_data == Items.Trap
            and it.item_name not in _DISABLED_TRAPS
            and it.item_name not in _DEATH_LINK_TRAPS
        )
        data["individual_location_logic"] = bool(self.options.individual_location_logic.value)
        data["wonder_route"] = bool(self.wonder_route)

        # Scenario unlock items: per-scenario keys (max==1) or Key Rings (max>=2).
        data["max_keys_on_keyrings"]      = int(self.max_keys_on_keyrings)
        data["scenario_to_key_id"]        = dict(self.scenario_to_key_id)
        data["scenario_to_ring_item_id"]  = dict(self.scenario_to_ring_item_id)
        # ring_item_id_to_scenarios uses int keys here -> stringify for JSON
        data["ring_item_id_to_scenarios"] = {
            str(rid): list(sids)
            for rid, sids in self.ring_item_id_to_scenarios.items()
        }
        data["ring_display_names"]        = {
            str(rid): name for rid, name in self.ring_display_names.items()
        }
        data["starter_ring_item_id"]      = self.starter_ring_item_id
        data["starter_scenario_key_ids"]  = list(self.starter_scenario_key_ids)
        # Legacy field: "Key for ..." delivery locations are no longer
        # generated (rings gate scenarios directly), but the client still
        # reads this map so it can heal in-flight seeds from older versions.
        data["scenario_to_key_delivery_loc_id"] = {}
        # Per-scenario display label keyed by global_number.  Lets the client
        # render /progress from structured data rather than parsing item-name
        # strings — avoids the "NA " double-prefix / missing-prefix bug.
        from .locations.Scenarios import aomScenarioData
        data["scenario_display_names"]   = {
            s.global_number: s.display_name
            for s in aomScenarioData
            if s.campaign not in self.disabled_campaigns
        }

        if self.gem_shop_enabled:
            data["wins_to_open_shop"]   = self.wins_to_open_shop_eff

            # Obelisk → location_id list (determined at generation)
            data["shop_obelisk_assignments"] = {
                k: list(v) for k, v in self.shop_obelisk_assignments.items()
            }

            # Per-location item details (populated after fill)
            shop_item_details: dict[int, dict] = {}
            for loc_id in self.shop_active_item_ids:
                name = Locations.location_id_to_name.get(loc_id)
                if name:
                    location = self.multiworld.get_location(name, self.player)
                    if location and location.item:
                        shop_item_details[loc_id] = {
                            "player":         location.item.player,
                            "player_name":    self.multiworld.get_player_name(location.item.player),
                            "item_name":      location.item.name,
                            "classification": location.item.classification.name.lower(),
                        }
            data["shop_item_details"] = shop_item_details

            # Hint slot configs.  Per-tier hint composition:
            #   A — every HINT slot is a mission-hint button (no PSI).
            #         A_HINT_1, A_HINT_2  each hint  random(1..4) missions
            #   B — HINT_1 is PSI; remaining hints                  random(1..3)
            #   C — HINT_1 is PSI; remaining hints                  random(1..2)
            #   D — HINT_1 is PSI; no other hints
            # Mission count is rolled once at gen time so it appears as a
            # static value on the button.  Smaller seeds scale the upper bound,
            # never below 2 so every button is a real roll.
            _MISSION_RANGES = {
                t: (1, max(2, _round_half_up(hi * self.shop_scale)))
                for t, hi in (("A", 4), ("B", 3), ("C", 2))
            }
            shop_hint_config: dict[str, dict] = {}
            for tier, _display, _item_obs, hint_obs in Locations.SHOP_TIER_CONFIGS:
                psi_used = False
                for h in range(1, hint_obs + 1):
                    slot_id = f"{tier}_HINT_{h}"
                    if slot_id in self.removed_shop_slots:
                        psi_used = True
                        continue
                    if tier in Locations.PROGRESSIVE_INFO_TIERS and not psi_used:
                        # PSI always at HINT_1 for tiers that have one.
                        shop_hint_config[slot_id] = {
                            "type":   "progressive_info",
                            "loc_id": Locations.PROGRESSIVE_INFO_IDS[tier],
                        }
                        psi_used = True
                        continue
                    rng = _MISSION_RANGES.get(tier)
                    if rng is None:
                        # D has no mission hints; shouldn't reach here.
                        continue
                    count = self.random.randint(rng[0], rng[1])
                    shop_hint_config[slot_id] = {
                        "type":           "mission_hints",
                        "missions_count": count,
                        # Preserve the original range field for clients that
                        # still read it; new code should prefer missions_count.
                        "missions_range": (count, count),
                    }
            data["shop_hint_config"] = shop_hint_config
            data["removed_shop_slots"] = sorted(self.removed_shop_slots)
            data["shop_slot_order"] = [s for s in Locations.SHOP_SLOT_ORDER
                                       if s not in self.removed_shop_slots]

            # Shop E (gem sink) — 4 decks of 12 cards, ordered.  Only present
            # when the budget gate passed in generate_early.  Client uses the
            # deck order to control top-card reveal; card_kind tells it whether
            # purchase should also broadcast a mission hint.
            data["shop_e_enabled"] = bool(getattr(self, "shop_e_enabled", False))
            if self.shop_e_enabled:
                # Serialise deck contents with full per-card item details so
                # the client can render obfuscated previews identical to A-D.
                e_decks_serialised: list[list[dict]] = []
                for deck in self.shop_e_decks:
                    deck_out: list[dict] = []
                    for loc_id in deck:
                        kind = self.shop_e_card_kind.get(loc_id, "filler")
                        entry: dict = {"loc_id": loc_id, "kind": kind}
                        name = Locations.location_id_to_name.get(loc_id)
                        if name:
                            location = self.multiworld.get_location(name, self.player)
                            if location and location.item:
                                entry["item_name"]      = location.item.name
                                entry["player"]         = location.item.player
                                entry["player_name"]    = self.multiworld.get_player_name(location.item.player)
                                entry["classification"] = location.item.classification.name.lower()
                        deck_out.append(entry)
                    e_decks_serialised.append(deck_out)
                data["shop_e_decks"] = e_decks_serialised

        return data

def run_client(*args: Any) -> None:
    """Archipelago Launcher entry point — invoked when the user clicks
    "Age Of Mythology Retold Client" in the AP Launcher.  Spawns the AP
    client (client/ApClient.py::main) in its own subprocess so the
    Launcher's event loop is not blocked.  *args are forwarded by the
    Launcher and currently unused — kept for forward compatibility."""
    print("Running Age Of Mythology Retold Client")
    from .client.ApClient import main
    launch_subprocess(main, name="aomClient")


components.append(
    Component(
        "Age Of Mythology Retold Client",
        func=run_client,
        component_type=Type.CLIENT,
        icon="aomr",
    )
)
components_module.icon_paths["aomr"] = f"ap:{__name__}/aom_icon.png"