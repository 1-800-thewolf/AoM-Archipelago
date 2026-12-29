## Age of Mythology: Retold — Fall of the Trident Archipelago Randomizer

An [Archipelago](https://archipelago.gg) multiworld randomizer for the **Fall of the Trident** campaign in Age of Mythology: Retold.

## Where is the options page?

The player options page for this game contains all the options you need to configure and export a config file. Player
options page link: [Age of Mythology Player Options Page](../player-options).

---
## Video Tutorial:
> https://youtu.be/Tjp0x-ZtOP0

---

## What Is This?

This mod transforms the AoM Campaigns into an Archipelago multiworld randomizer. Instead of progressing through the campaign in order and completing missions normally, items are shuffled into a randomized pool.

You might start a scenario unable to advance beyond the Classical Age, and the only military units you can train are myth units. You might find an upgrade giving Arkantos lifesteal and a petrifying shout.

**What is Archipelago?**
Archipelago is a free, open-source multiworld randomizer platform that connects players across dozens of different games simultaneously. Each player randomizes their own game, and items from one game can appear in another player's world. Learn more at [archipelago.gg](https://archipelago.gg).

> Archipelago also supports solo play if you want to play Fall of the Trident Archipelago Randomizer on your own.

---

## Features

**48 randomized scenarios** across the Greek, Egyptian, and Norse Fall of the Trident campaign sections.
- Also includes Golden Gift and New Atlantis Campaigns. 
- All sections unlock independently — finding the Egyptian Scenarios item immediately opens missions 11–20 regardless of Greek progress.

**Hundreds of items** in the pool, including:
- Hero special abilities (Arkantos lifesteal, Ajax shield bash in an area, Chiron poison arrow, Amanra reincarnating enemies as minions, and more)
- Progressive Age Unlock items per civilization
- Unit unlock items for each civ (Hoplite, Berserk, Spearman, and more)
- Section unlock items (Greek Scenarios, Egyptian Scenarios, Norse Scenarios, Atlantis Key)
- Resources
- Starting Army units that spawn in your base each scenario
- Stronger Relic items
- Hero stat boosts for major heroes

**Hundreds of locations** across all 48 scenarios plus optional Relicsanity.
-Primary Objectives are indicated in the upper right corner in each scenario. Secondary and option objectives aren't locations.

**Logic system** that ensures scenarios are only in logic when you have enough age unlocks and items to reasonably complete them. The game won't expect you to beat a Mythic Age scenario with nothing in your inventory.

**Configurable options** including:
- Starting civilization (Greek, Egyptian, or Norse)
- Starting age unlock items per civilization
- Final section unlock mode (beat X scenarios, Atlantis Key, or always open)
- Hero abilities toggle

---

## How It Works

**The Fall of the Trident Archipelago Randomizer** AoM Mod runs inside Age of Mythology: Retold. It reads a state file to apply received items at the start of each scenario (age unlocks, hero upgrades, unit unlocks, etc.) and fires objective checks to the client as you complete them.

**The Archipelago Client** is a background application that connects to your Archipelago server. It writes the state file the mod reads, polls for completed objective checks during gameplay, and sends and receives items between your game and the multiworld between scenarios.

  Due to AoM XS code limitations, checks can only be received and sent _between_ scenarios. Sorry. If anyone has a concrete solution to this problem, please let me know!
