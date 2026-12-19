# =============================================================================
# Age of Mythology Retold — YAML Option Definitions
# =============================================================================
#
# Every player-facing option is defined here as an Archipelago `Choice`,
# `Range`, or `Toggle` subclass.  The `AomOptions` dataclass at the bottom
# binds each class to its YAML key — that is the single source of truth used
# by the Archipelago framework to parse YAMLs and by `aomWorld.options` at
# runtime.
#
# Lifecycle:
#   * The Archipelago website reads the option metadata (display_name,
#     internal_name, defaults, docstring) and renders the YAML template.
#   * At generation time the framework instantiates `AomOptions`, which
#     populates `self.options` on `aomWorld`.
#   * `aomWorld.generate_early()` (in __init__.py) reads `self.options.<x>.value`
#     to drive every world-shaping decision (excluded civs, disabled campaigns,
#     gem shop generation, etc.).  See the data-flow diagram in __init__.py.
#   * Many options are echoed into `fill_slot_data()` so the running game
#     client (client/ApClient.py + client/GameClient.py) can branch on them.
#
# Web display order is controlled by `aomWorld.web.option_groups` over in
# __init__.py — keep that list in sync when adding new options.
#
# -----------------------------------------------------------------------------
# ADDING A NEW OPTION
# -----------------------------------------------------------------------------
#   1. Subclass `Choice`/`Range`/`Toggle` here with `internal_name`,
#      `display_name`, defaults, and a docstring (the docstring becomes the
#      tooltip / YAML comment shown to players).
#   2. Add a field on `AomOptions` whose attribute name matches
#      `internal_name`.
#   3. Import the class in __init__.py and (if user-facing) add it to a group
#      in `aomWorld.web.option_groups`.
#   4. Read the value in `generate_early()` (or wherever applies) via
#      `self.options.<name>.value`.
#   5. If the running game needs to know about the option, surface it from
#      `fill_slot_data()` and consume it in client/ApClient.py + GameClient.py
#      (XS emitter).
#
# Disabling civs / campaigns:
#   The `shuffle_<civ>_major_gods` toggles drive `excluded_civs`, and the
#   `<campaign>_campaign` toggles drive `disabled_campaigns`.  Items.py and
#   Locations.py honor these by skipping civ-tagged items and excluded
#   campaigns; Rules.py honors them by skipping rules for missing locations.
# =============================================================================

from dataclasses import dataclass

from Options import Choice, DeathLink, DefaultOnToggle, PerGameCommonOptions, Range, StartInventoryPool, Toggle, Visibility


# ################
# # Goal Options #
# ################
#
# class Goal(Choice):
#     """Goal for this playthrough.
#
# fott_32_victory:
# Beat scenario 32, A Place in My Dreams, to win.
# Note: Beating scenario 32 requires all 3 Progressive Age Unlock items for whatever the civilization is for that scenario (vanilla Greek)
# (the Mythic Age is needed to build the Wonder)."""
#     internal_name = "goal"
#     display_name = "Goal"
#     option_fott_32_victory = 0
#     default = option_fott_32_victory


#####################
# Starting Campaign #
#####################

class StartingScenarios(Choice):
    """Which civilization block is unlocked at the start? All other enabled campaigns start locked.

greek:        Scenarios 1-10 (Fall of the Trident: Greek)
egyptian:     Scenarios 11-20 (Fall of the Trident: Egyptian)
norse:        Scenarios 21-30 (Fall of the Trident: Norse)
new_atlantis: Start with the New Atlantis Campaign.

Starting with the Greek block is the easiest."""
    internal_name = "starting_scenarios"
    display_name = "Starting Scenarios"
    option_greek        = 0
    option_egyptian     = 1
    option_norse        = 2
    option_new_atlantis = 3
    # Pillars of the Gods is not yet ready — disabled as a starting option.
    # option_pillars = 4
    default = option_greek


class FinalScenarios(Choice):
    """What unlocks the Final scenario block (scenarios 31-32)?

beat_70_percent_of_missions (recommended):
Beat 70% of the scenarios in your seed (rounded to the nearest whole number, at least 1, not counting 31 and 32) to open the Final section.
You may beat any combination of scenarios from any activated campaigns.

always_open:
The Final section is available from the start. This can result in a much shorter experience.

atlantis_key:
The Atlantis Key is shuffled randomly into the item pool. Finding it anywhere opens the Final section."""
    internal_name = "final_scenarios"
    display_name = "Final Scenarios"
    option_beat_70_percent_of_missions = 0
    option_always_open                 = 1
    option_atlantis_key                = 2
    alias_beat_75_percent_of_missions  = 0
    alias_beat_x_scenarios             = 0
    default = option_beat_70_percent_of_missions


class TotalMissions(Range):
    """The most missions your seed can hold, not counting 32. A Place in My Dreams (always on).

If your enabled campaigns have more missions than this, a random selection of them is kept.
The selection changes every seed, so you can turn on many campaigns and still play a short seed with variety.

Set to 47 to keep every mission in your enabled campaigns."""
    internal_name = "total_missions"
    display_name = "Total Missions"
    range_start = 1
    range_end   = 47
    default     = 10


#################
# Gem Shop      #
#################

class GemShop(Toggle):
    """
    Enable the Gem Shop.

    When enabled: beating scenarios earns Gems. Spend them in the shop to receive items or hints.
    Access the Gem Shop the AoM AP Launcher window.
    Shop A is open from the start. More shops open after beating scenarios or spending gems.
    When total_missions is low, there are fewer shops, they have fewer buttons, and open sooner.
    Later shops are the better deal: they give more items per Gem than earlier ones.

    When disabled: victories award items instead of Gems.
    """
    internal_name = "gem_shop"
    display_name = "Gem Shop"
    default = 1


class MaxProgressionItemsInEachShop(Range):
    """
    Maximum number of progression items allowed in each non-first shop (Shop B, Shop C, Shop D).

    Set to 0 to forbid progression items in shops entirely (recommended). Set to 15 to allow every slot in those 3 shops to hold any item.

    Careful setting this too high as you can't grind gems. If you spend your gems unwisely, you could softlock the seed.
    """
    internal_name = "max_progression_items_in_each_shop"
    display_name  = "Max Progression Items In Each Shop"
    range_start   = 0
    range_end     = 15
    default       = 0


class HintsInShop(DefaultOnToggle):
    """
    Include Mission Hint buttons in the Gem Shop.
    """
    internal_name = "hints_in_shop"
    display_name  = "Hints In Shop"


class StartingShopInfo(Range):
    """
    Start with this many Progressive Shop Info upgrades (Better Shop Information).
    """
    internal_name = "starting_shop_info"
    display_name  = "Starting Shop Info"
    range_start   = 0
    range_end     = 4
    default       = 0


#############
# Item Pool #
#############

class Random_Major_Gods(Toggle):
    """Randomize the major god for each scenario at generation time. The assigned god determines which techs and minor gods are available.
    Your scenarios draw from one civilization per 3 scenarios (counting 32), so short seeds focus on fewer civilizations.
    Think on your feet with this turned on."""
    internal_name = "random_major_gods"
    display_name = "Random Major gods"
    default = 1


class ForceDifferentGod(Toggle):
    """When random_major_gods is enabled, forces the random god to never be the vanilla major god for that scenario and makes it more likely to play a civilization different from the vanilla.
(e.g. 1. Omens is normally Poseidon, so you'll never play Poseidon on that mission with this on, and Zeus, Hades, and Demeter are much less likely)"""
    internal_name = "force_different_god"
    display_name = "Force Different Major god"
    default = 1


class HeroAbilities(Toggle):
    """Include custom hero special ability items in the item pool?

enabled (true):
Recommended setting for an exciting, hero-focused campaign.
The following items are included:

Arkantos:
  - Arkantos Lifesteal         (Arkantos' melee attacks heal him)
  - Arkantos Petrifying Shout  (shout ability petrifies and damages nearby enemies)
  - Arkantos is a House        (Arkantos provides +10 population capacity)
  - Arkantos Attack Speed      (increases melee attack speed)

Ajax:
  - Ajax Stunning Blow         (shield bash stuns the target for 10 seconds)
  - Ajax Shrink Strike         (melee attacks reduce the target's max HP and shrink it)
  - Ajax Shield Bash AOE       (shield bash hits a wide area)

Chiron:
  - Chiron Poison Arrow        (arrows apply a poison damage over time)
  - Chiron Crippling Fire      (arrows slow the target's attack rate significantly)
  - Chiron Shotgun Special     (special shot fires a ton of extra arrows)
  - Chiron's Swimming Lessons  (Chiron can swim in water)

Amanra:
  - Amanra Shockwave Jump      (leap attack sends targets flying)
  - Amanra Army of the Dead    (enemies slain by Amanra are reincarnated as allied minions)
  - Amanra Divine Smite        (melee attacks deal +5 divine damage)

Odysseus:
  - Odysseus Entangling Shot   (special shot stuns the target for 5 seconds)
  - Odysseus Swift Escape      (ranged attacks cripple the target's speed)
  - Odysseus Perfect Accuracy  (ranged attacks never miss)

Reginleif:
  - Reginleif Frost Strike     (javelins progressively freeze the target)
  - Reginleif +1 Projectile    (fire an additional javelin)

Kastor:
  - Kastor Undermines with Attacks  (melee attacks deal large damage over time to buildings)
  - Kastor Can Summon Soldiers      (Kastor can train Hoplites, Spearmen, Berserks, Murmillos, Yari Spearmen, Tlamanih Spearmen, Dao Swordsmen, Prodromos, War Elephants, Jarls, Destroyers, Samurai, Shorn Ones, and Tiger Cavalry)
  - Kastor is a Manor               (Kastor provides +20 population capacity)

disabled (false):
All above hero ability items are removed from the pool and replaced with
filler. Removing these makes the game much harder and less hero-focused."""
    internal_name = "hero_abilities"
    display_name = "Hero Abilities"
    default = 1


####################
# Options Dataclass #
####################


class TrapPercentage(Range):
    """
    Percentage of filler items to replace with traps (0 = no traps, 100 = all filler becomes traps).
    Traps fire randomly during scenarios. Only filler items are replaced; useful items are never swapped for traps.
    """
    internal_name = "trap_percentage"
    display_name  = "Trap Percentage"
    range_start   = 0
    range_end     = 100
    default       = 20

class LocalFillerFrequency(Range):
    """
    Percentage of filler items that will be placed locally in your own world instead of the shared multiworld pool.
    0 = all filler goes into the shared pool (default, fully multiworld).
    75 = up to 75% of filler items are guaranteed to stay in your own game.
    Has no effect in single-player games (all items are local anyway).
    """
    internal_name = "local_filler_frequency"
    display_name  = "Local Filler Frequency"
    range_start   = 0
    range_end     = 75
    default       = 0



class GreekMajorGods(Toggle):
    """Include Greek major gods in the random major god pool. Turn this off to never play as the Greeks.
Only applies when Random Major gods is enabled."""
    internal_name = "shuffle_greek_major_gods"
    display_name  = "Shuffle Greek Major gods"
    default = 1


class EgyptianMajorGods(Toggle):
    """Include Egyptian major gods in the random major god pool. Turn this off to never play as the Egyptians.
Only applies when Random Major gods is enabled."""
    internal_name = "shuffle_egyptian_major_gods"
    display_name  = "Shuffle Egyptian Major gods"
    default = 1


class NorseMajorGods(Toggle):
    """Include Norse major gods in the random major god pool. Turn this off to never play as the Norse.
Only applies when Random Major gods is enabled."""
    internal_name = "shuffle_norse_major_gods"
    display_name  = "Shuffle Norse Major gods"
    default = 1


class AtlanteanMajorGods(Toggle):
    """Include Atlantean major gods in the random major god pool. Turn this off to never play as the Atlanteans.
Only applies when Random Major gods is enabled."""
    internal_name = "shuffle_atlantean_major_gods"
    display_name  = "Shuffle Atlantean Major gods"
    default = 1


class ChineseMajorGods(Toggle):
    """Include Chinese major gods in the random major god pool. Turn this off to never play as the Chinese.
If you don't have the Chinese DLC, Favored Land won't work for you and some graphics may look wrong. Buy the Chinese DLC for best results, but you can still play as them even if you don't have the DLC.
Only applies when Random Major gods is enabled."""
    internal_name = "shuffle_chinese_major_gods"
    display_name  = "Shuffle Chinese Major gods"
    default = 0


class JapaneseMajorGods(Toggle):
    """Include Japanese major gods in the random major god pool. Turn this off to never play as the Japanese.
If you don't have the Japanese DLC, Japanese Experience Points won't work for you and some graphics may look wrong. Buy the Japanese DLC for best results, but you can still play as them even if you don't have the DLC.
Only applies when Random Major gods is enabled."""
    internal_name = "shuffle_japanese_major_gods"
    display_name  = "Shuffle Japanese Major gods"
    default = 0


class AztecMajorGods(Toggle):
    """Include Aztec major gods in the random major god pool. Turn this off to never play as the Aztecs.
    If you don't have the Aztec DLC, Aztec Tonalli favor won't work for you and some graphics may look wrong. Buy the Aztec DLC for best results, but you can still play as them even if you don't have the DLC. 
    Only applies when Random Major gods is enabled."""
    internal_name = "shuffle_aztec_major_gods"
    display_name  = "Shuffle Aztec Major gods"
    default = 0


class ShuffleDemeterFreyr(Toggle):
    """Include Demeter and Freyr in the random major god pool. Turn this off to never play as them.

Only applies when Random Major Gods is enabled."""
    internal_name = "shuffle_demeter_freyr"
    display_name  = "Shuffle Demeter and Freyr"
    default = 1


class DisableDemeterFreyr(Toggle):
    """Old name for shuffle_demeter_freyr, kept so old YAMLs still work.
True is the same as shuffle_demeter_freyr: false."""
    internal_name = "disable_demeter_freyr"
    display_name  = "Disable Demeter and Freyr"
    default = 0
    visibility = Visibility.none


# class MoreFrequentDLCGods(Toggle):
#     """Demeter and Freyr are more likely as random major gods.
#     If the random major god is Greek, you're more likely to play as Demeter and if the random major god is Norse Freyr is more likely.
#     Yes, you can actually play as these even if you don't have the DLC.
#     Only applies when Random Major gods is enabled."""
#     internal_name = "more_frequent_dlc_gods"
#     display_name  = "More Frequent DLC gods"
#     default = 0


class FottGreekCampaign(Toggle):
    """Include the Fall of the Trident: Greek campaign (scenarios 1-10).
When disabled, those 10 scenarios are unplayable and are removed from the pool."""
    internal_name = "fott_greek_campaign"
    display_name  = "FotT Greek Campaign"
    default = 1


class FottEgyptianCampaign(Toggle):
    """Include the Fall of the Trident: Egyptian campaign (scenarios 11-20).
When disabled, those 10 scenarios are unplayable and are removed from the pool."""
    internal_name = "fott_egyptian_campaign"
    display_name  = "FotT Egyptian Campaign"
    default = 1


class FottNorseCampaign(Toggle):
    """Include the Fall of the Trident: Norse campaign (scenarios 21-30).
When disabled, those 10 scenarios are unplayable and are removed from the pool."""
    internal_name = "fott_norse_campaign"
    display_name  = "FotT Norse Campaign"
    default = 1


class NewAtlantis(Toggle):
    """Include The New Atlantis campaign.
    When disabled, those 12 scenarios are unplayable and are removed from the pool."""
    internal_name = "new_atlantis_campaign"
    display_name  = "New Atlantis Campaign"
    default = 0


class GoldenGift(Toggle):
    """Include The Golden Gift campaign.
When disabled, those 4 scenarios are unplayable and are removed from the pool."""
    internal_name = "golden_gift_campaign"
    display_name  = "Golden Gift Campaign"
    default = 0

class PillarsOfTheGods(Toggle):
    """Include The Pillars of The Gods campaign.
    When disabled, those 9 scenarios are unplayable and are removed from the pool."""
    internal_name = "pillars_of_the_gods"
    display_name = "Pillars of The Gods Campaign"
    default = 0
    # HOTFIX: campaign not fully wired yet — hide from players. Remove when ready.
    visibility = Visibility.none

class MaxKeysOnKeyrings(Range):
    """Maximum number of Scenario Keys carried by a Key Ring item.

When more than 0, every scenario is locked behind a Scenario Key and one or more Scenario Keys are found on Key Ring items.
When a player finds a Key Ring, every Scenario Key on that ring is delivered to you.

You begin with one starter Key Ring which includes at least one scenario you can attempt immediately. The remaining rings are shuffled into the item pool.

To Turn this Off:
0 — feature disabled; scenarios are not locked behind keys at all. Unlocking a campaign gives you access to all the scenarios in that branch.
"""
    internal_name = "max_keys_on_keyrings"
    display_name  = "Max Keys on Keyrings"
    range_start   = 0
    range_end     = 15
    default       = 0


class Relicsanity(Toggle):
    """Include Relicsanity locations in the pool.

When enabled, every relic in the campaigns becomes its own check — garrison the relic to get the check.
Roughly doubles locations and items in your world.
"""
    internal_name = "relicsanity"
    display_name  = "Relicsanity"
    default = 0


class IndividualLocationLogic(DefaultOnToggle):
    """Give individual checks inside a scenario their own logic.

When enabled, easy checks like early objectives and nearby relics can be in logic before you meet the requirements to win the scenario.
You may be logically expected to dip into multiple scenarios to get checks without beating them.
When disabled, every check in a scenario is in logic only once the whole scenario is.
"""
    internal_name = "individual_location_logic"
    display_name  = "Individual Location Logic"


class OptionalObjectivesAreLocations(Toggle):
    """Turn each scenario's optional objectives into Archipelago locations.
    """
    internal_name = "optional_objectives_are_locations"
    display_name  = "Optional Objectives Are Locations"
    default = 0
    # HOTFIX: hidden until optional-objective checks are player-ready.
    visibility = Visibility.none


class ExcludeScenario30(Toggle):
    """Exclude scenario 30, "All Is Not Lost", from the world.

When enabled, scenario 30 is removed and unplayable.
"""
    internal_name = "exclude_scenario_30"
    display_name  = "Exclude 30. All Is Not Lost"
    default = 1


class GemsAsFiller(Toggle):
    """Allow Gems to be used as filler items.

Normally Gems are awarded only by Victory locations. When enabled, about 10% of filler items (at least 1) become
extra Gems, and the Gem Shop grows to match. Extra Gems never appear in Shop E, and appear in Shops A-D only on
seeds large enough to have Shop E. Has no effect when the Gem Shop is disabled."""
    internal_name = "gems_as_filler"
    display_name  = "Gems As Filler"
    default = 0


class LargestStartingHumanArmySize(Range):
    """How many human starting-army items (Hoplites, Berserks, Villagers, Oracles, etc.) to shuffle into the item pool,
on a scale from 0 (none) to 10 (every human starting-army item your campaigns allow).
"""
    internal_name = "largest_starting_human_army_size"
    display_name  = "Largest Starting Human Army Size"
    range_start   = 0
    range_end     = 10
    default       = 8


class LargestStartingMythUnitArmySize(Range):
    """How many myth-unit starting-army items (Cyclops, Trolls, Rocs, etc.) to shuffle into the item pool,
on a scale from 0 (none) to 10 (every myth-unit starting-army item).
"""
    internal_name = "largest_starting_myth_unit_army_size"
    display_name  = "Largest Starting Myth Unit Army Size"
    range_start   = 0
    range_end     = 10
    default       = 4


class RestartSendsDeathLink(DefaultOnToggle):
    """Restarting a mission counts as a death and sends a Death Link.

Only matters when Death Link is on. Quitting or restarting a mission also sends Death Link.
"""
    internal_name = "restart_sends_death_link"
    display_name  = "Restart Sends Death Link"


class LoseTownCenterSendsDeathLink(DefaultOnToggle):
    """Losing a Town Center counts as a death and sends a Death Link.

Only matters when Death Link is on. Being defeated still sends Death Link.
"""
    internal_name = "lose_town_center_sends_death_link"
    display_name  = "Lose Town Center Sends Death Link"


class LoseXVillagersSendsDeathLink(Range):
    """Losing this many villagers in a mission counts as a death and sends Death Link,
    then the count starts over. 0 turns this off.

Every civilization's workers count (Gatherers, Dwarves, Laborers, Kuafu, ...), and fishing
ships too. A villager counts when it is killed or converted; deleting one does not. Losses
during the Death Link cooldown don't count. An in-game counter shows the progress.

Only matters when Death Link is on.
"""
    internal_name = "lose_x_villagers_sends_death_link"
    display_name  = "Lose X Villagers Sends Death Link"
    range_start   = 0
    range_end     = 50
    default       = 0


class TrapLink(Toggle):
    """When you get a trap, every other Trap Link game gets one too, and their traps reach you.

A trap from another game becomes the corresponding AoM god power, cast on you immediately.
"""
    internal_name = "trap_link"
    display_name  = "Trap Link"


@dataclass
class AomOptions(PerGameCommonOptions):
    """All options for the Age of Mythology Retold Archipelago world."""
    start_inventory_from_pool:          StartInventoryPool
    # goal:                             Goal  # hidden from players; uncomment to re-expose
    gem_shop:                           GemShop
    max_progression_items_in_each_shop: MaxProgressionItemsInEachShop
    hints_in_shop:                      HintsInShop
    starting_shop_info:                 StartingShopInfo
    fott_greek_campaign:               FottGreekCampaign
    fott_egyptian_campaign:             FottEgyptianCampaign
    fott_norse_campaign:                FottNorseCampaign
    new_atlantis_campaign:              NewAtlantis
    golden_gift_campaign:               GoldenGift
    pillars_of_the_gods:                PillarsOfTheGods
    relicsanity:                        Relicsanity
    individual_location_logic:          IndividualLocationLogic
    optional_objectives_are_locations:  OptionalObjectivesAreLocations
    exclude_scenario_30:                ExcludeScenario30
    gems_as_filler:                     GemsAsFiller
    largest_starting_human_army_size:   LargestStartingHumanArmySize
    largest_starting_myth_unit_army_size: LargestStartingMythUnitArmySize
    max_keys_on_keyrings:               MaxKeysOnKeyrings
    starting_scenarios:                 StartingScenarios
    final_scenarios:                    FinalScenarios
    total_missions:                     TotalMissions
    random_major_gods:                  Random_Major_Gods
    force_different_god:                ForceDifferentGod
    shuffle_greek_major_gods:           GreekMajorGods
    shuffle_egyptian_major_gods:        EgyptianMajorGods
    shuffle_norse_major_gods:           NorseMajorGods
    shuffle_atlantean_major_gods:       AtlanteanMajorGods
    shuffle_chinese_major_gods:         ChineseMajorGods
    shuffle_japanese_major_gods:        JapaneseMajorGods
    shuffle_aztec_major_gods:           AztecMajorGods
    shuffle_demeter_freyr:              ShuffleDemeterFreyr
    disable_demeter_freyr:              DisableDemeterFreyr  # hidden; old YAMLs only
    # more_frequent_dlc_gods:           MoreFrequentDLCGods  # hidden from players; uncomment to re-expose
    hero_abilities:                     HeroAbilities
    local_filler_frequency:             LocalFillerFrequency
    trap_percentage:                    TrapPercentage
    death_link:                         DeathLink
    restart_sends_death_link:           RestartSendsDeathLink
    lose_town_center_sends_death_link:  LoseTownCenterSendsDeathLink
    lose_x_villagers_sends_death_link:  LoseXVillagersSendsDeathLink
    trap_link:                          TrapLink
