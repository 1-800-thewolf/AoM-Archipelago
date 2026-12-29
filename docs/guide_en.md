# Age of Mythology Retold Setup Guide

## Installation

### Requirements
- [Age of Mythology: Retold (Steam)](https://store.steampowered.com/app/1934680/Age_of_Mythology_Retold/)
- [Archipelago](https://github.com/ArchipelagoMW/Archipelago/releases) 0.6.5 or later

### Steps

**1. Install the AoM mod**

Subscribe to the **Fall of the Trident Archipelago Randomizer** mod on the Age of Mythology: Retold mod platform and enable it in your in-game mod manager. Quit AoM and keep the game closed for now.
<img width="1577" height="1276" alt="image" src="https://github.com/user-attachments/assets/0839e1f9-e182-4dad-9ab2-e2dc60c7cb6a" />
<img width="1066" height="298" alt="image" src="https://github.com/user-attachments/assets/a92311d4-3e07-4777-8d30-97bc73e17b70" />
<img width="298" height="166" alt="image" src="https://github.com/user-attachments/assets/03a42723-789a-4d7e-9b97-7b10aeeda7bd" />


**2. Install the apworld**

Download `aom.apworld` from the [latest release](https://github.com/1-800-thewolf/AoM-Archipelago/releases/latest) and launch it, or manually place it in your Archipelago `custom_worlds` folder normally here:
```
C:\ProgramData\Archipelago\custom_worlds\
```

**3. Launch the client**

Open the Archipelago Launcher and select **Age of Mythology Retold Client**. On first launch, a folder picker will appear — navigate to and select your AoM Retold user data folder. This is the folder named after your Steam ID and it's a series of numbers like 12315152:
```
C:\Users\[YourName]\Games\Age of Mythology Retold\[SteamID]\
```
<img width="790" height="246" alt="image" src="https://github.com/user-attachments/assets/3a4f2c7b-1840-416b-9f3f-e00c83f639d9" />

**4. Connect to your server**
Connect to your Archipelago server using the client as you would with any other AP game. The client will automatically install the required trigger files into your game folder on first connect. Make sure AoM is closed the very first time you connect.
The general process for this step is this:
1. [Archipelago guides and overview](https://archipelago.gg/tutorial/)
2. [Generate a game in your own Archipelago Client](https://archipelago.gg/tutorial/Archipelago/setup_en#generating-a-game)
3. [Host the game on the website](https://archipelago.gg/tutorial/Archipelago/setup_en#hosting-an-archipelago-server)
4. [Connect to the Archipelago server](https://archipelago.gg/tutorial/Archipelago/setup_en#connecting-to-an-archipelago-server)

**Important**: Connect to your Archipelago server with AoM _closed_ the first time you play. The client sets up required files on first connect and if AoM is already running, they won't load correctly.

**5. Play**

Launch scenarios through the in-game mod, not the vanilla campaign menu. The Archipelago client must be running and connected while you play.

<img width="572" height="380" alt="image" src="https://github.com/user-attachments/assets/b29fa941-f570-4369-8a3a-338d7be8b3dd" />
<img width="430" height="260" alt="image" src="https://github.com/user-attachments/assets/78d9cf4f-056a-4e41-9fb3-dc51f4b57422" />
<img width="254" height="220" alt="image" src="https://github.com/user-attachments/assets/dab9476d-5dda-48ff-bb48-8cb68c06a178" />

---

**Troubleshooting if the campaign doesn't appear**

**6. Close AoM and reconnect**

You don't need to copy the mod anywhere yourself. When you connect with AoM closed, the client copies your subscribed mod into your `mods\local` folder and keeps that copy up to date. The copy shows in the Mods menu as "... (AP client copy)". If the campaign still doesn't appear, close AoM, connect the client again and let it start the game.

**Return to step 5**

---

## Generating a Game

To generate a multiworld, each player needs a YAML configuration file. Generate a template from the Archipelago launcher or copy the example in the repository as a starting point.

Key options to consider:
- `starting_scenarios` — which civilization to begin with (greek is recommended for the first time)
- `final_scenarios` — what unlocks the last two missions (beat_70_percent_of_missions is recommended: beat 70% of your seed's missions, rounded to the nearest whole number)
- `total_missions` — the most missions in your seed (32 is always added). Turn on many campaigns and keep this low for a short seed with variety.
- `hero_abilities` — include hero special ability items in the pool (recommended: true). The randomizer is much harder with this turned off.

---

## How to play again:
> https://youtu.be/3vlax2LfKq8
---

## Notes

- The mod must be **enabled** in the AoM Retold mod manager before launching a scenario. Game updates may disable mods — re-enable after any update.
- The client must remain running and connected throughout your play session for checks to register.

---

For support, questions, and discussion, please join us on the [AoM:R Archipelago discord](https://discord.com/channels/731205301247803413/1302047515482390588).

Link to the [Archipelago Discord](https://discord.gg/archipelago) if you're not already a member.