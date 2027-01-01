# EDCMDR-core CHANGELOG

Last updated: 20261231

---

## Unreleased

### Removed: Closest to Sol
- `Travel` carries only `Furthest_From_Sol`: Frontier does not record how close a commander gets to the star itself, so `Closest_To_Sol` is no longer worked out or sent (the spec's `statistics_omit`). `sol.Reach` keeps the furthest only.

### Added: journal read status and a read after logout
- The journal is read once more five minutes after a logout (`event-sync` with `after_logout`), so a run shows in Squad Goals and contests without waiting out the half hour.
- `snapshot()` carries each commander's `journal` (last read, next read, last failure and why) from the `events` reply; `journal_line()` words it for hosts. After a failed read the events are read again at once to bring the reason back.
- Notes now say the sign-in is for having the journal read, for Squad Goals and contests.

## Released in 20261231

### Changed: a switch per gameplay loop, and Social
- New switches Exobiology, Exploration, Mining, Trade and Social. Every statistics section is under one switch (spec `statistics_groups`): each loop's own sections, its missions and its since-login figures under the loop; Deaths under CMDR PII; Bank_Account split by figure (spec `statistics_key_groups`: ships and their upkeep under Fleet, suits and weapons, upgraded ones from Pioneer Supplies included, under Armory, wealth and MercCoins under Statistics); FLEETCARRIER under Fleet carrier; Squadron under Squadron; Crafting and Material_Trader_Stats under Engineering; Social under Social; NPC crew, multicrew and other missions under Statistics. `LABELS` and `HELP` name and describe them.
- Prefs from before, in `settings.json` or as flat keys, give each new loop switch the Statistics switch and delay; Social starts off (`sharing.upgrade()`, `from_flat()`).

### Added: journal counts by loop, and Social
- Missions are counted by the loop the mission's name belongs to, in `Missions_Combat`, `Missions_Crime`, `Missions_Exploration`, `Missions_Mining` and `Missions_Trade`; missions of no loop stay in `Missions`.
- An interdiction followed within 90 seconds by `CommitCrime` of type interdiction was a crime: it is left out of `Interdictions` and counted under `Crimes_Committed`.
- `Deaths_In_Combat` in Deaths: deaths with a killer named.
- New section `Social`: `PvP_Kills`, `Commanders_Interdicted` and `Interdicted_By_Commanders` (each commander once a UTC day); `Wing_Minutes`, `Wing_Sessions` and `Wingmates`, and `Crew_Minutes`, `Crew_Sessions` and `Crewmates` (a wing or multicrew counts when it holds two five-minute spans with something done in them; turning in missions alone is not); `Friends_Kept` (on the list two weeks or more). Counts only: names are used to count each commander once and are not kept or sent.

### Added: since login
- Sections `Since_Login_Combat`, `_Crime`, `_Exploration`, `_Exobiology`, `_Mining` and `_Trade`: what happened since the latest LoadGame, with its time in `Login_Time` (`tally.Since`). The server confirms them against Frontier's copy of the journal.

### Changed: when the publisher pushes
- A category goes out when it changes, at most every two minutes (was one), and at once 45 seconds after login and at logout (`presence_of(fid)` in_game).
- `confirm` is pushed once at start when a reply asks, three minutes after login, every fifteen minutes in game while the since-login figures have changed since the last check, and five and twenty minutes after logout, whether or not a reply asked.

### Added: live
- For a verified commander sharing CMDR PII or a fleet carrier, the publisher pushes `live` with `frontier_token(fid)` at login, when the journal shows the carrier or the ranks changed (no sooner than ten minutes after the last), every thirty minutes in game regardless, and once after logout; the server reads Frontier's live profile and fleet carrier with it. `snapshot()` gives each commander's last result as `live`.
- Spec synced from the server.

---

## Released in 20261230

### Changed: sharing by switch, and Financial
- `SHAREABLE` is now the switches (spec `shares`) in the order hosts list them, alphabetical by name with presence last: armory, cmdr (CMDR PII: location, ranks, Powerplay), portrait, combat, crime, engineering, fleet, fleet_carrier, squadron, squadron_carrier, statistics, presence. `LABELS` names them, `HELP` says what each shares, `FINANCIAL_HELP` explains Financial; `UNDELAYED` is the switches with no delay.
- `prefs['financial']` replaces `wealth` (flat key `Financial` replaces `Wealth`): credit figures of every shared section.
- `edcmdr_core/sharing.py`: `shared()`, `strip()` and `upgrade()`. The publisher sends a category when any of its switches is on, stripped of what is not shared: statistics groups switched off, credit figures without Financial (`statistics_financial`, `fleet_financial`), carriers whose switch is off.
- Prefs from before the switches, in `settings.json` or as flat `Share_<category>` / `Wealth` keys, are read through `upgrade()`: statistics becomes statistics and combat, carriers both carrier switches, cmdr only when location, ranks and powerplay were all on, crime and financial off.
- Prefs changed by another host make the publisher send everything again, as a change made here does. Spec synced from the server.

---

### Added: more counts from the journals in `statistics`
- Five new sections, counted from the journal events read as `Interdictions` is (`edcmdr_core/tally.py`, which now counts interdictions too): `Missions` (completed, failed, abandoned, `Mission_Rewards`, `Donations`), `Discoveries` (`First_Discovered`, `First_Mapped`, `Codex_New_Entries`, each body or codex entry once), `Deaths` (on foot, to commanders, `Rebuys`, `Rebuy_Costs`), `Crimes_Committed` (by CrimeType) and `Kills` (`Ships_Destroyed`, `Ship_<symbol>` by target type, `People_Killed`, `Bond_Kills`, `Thargoids_Destroyed`). An event fed twice counts once. Spec synced from the server.

### Added: confirmation by Frontier
- When a reply asks (`confirm`), the publisher pushes `confirm` with `frontier_token(fid)` and the server checks the figures it holds against Frontier's copy of the journal. `snapshot()` gives each commander's last result as `confirmed` (`at`, `confirmed`, `unconfirmed`) and any problem as `confirm_note` (no Frontier sign-in, refused sign-in, another commander's). Paced by the server's `retry_after`.

---

### Added: interdiction counts in `statistics`
- New section `Interdictions`, counted from the journal events read: `Interdictions_Succeeded` and `Interdictions_Failed` (Interdiction, by Success), `Interdictions_Evaded` (EscapeInterdiction), `Interdictions_Lost` and `Interdictions_Submitted` (Interdicted, by Submitted). An event fed twice counts once. Spec synced from the server.

---

## Released in 20261227

### Added: ship specs in `fleet`
- Each ship carries the Loadout's `hull_value`, `modules_value`, `mass` (UnladenMass) and `fuel` (`[main, reserve]`); each module its `on`, `priority`, `value` and `health`, and its engineering `mods`: Frontier's engineered values as `[label, value, original]`, numeric ones only, up to `limits.eng_mods`. The site calculates ship totals from them. Spec synced from the server (new limit `eng_mods`).

---

## Released in 20261226

### Changed: the events switch is EDCMDR Competition
- `LABELS['events']` reads **EDCMDR Competition**, and `EVENTS_HELP` says it is required for EDCMDR Contests (site-run, with rewards, every verified commander with it on entered) and Squad Goals. The `events` pref, its default (on) and `SquadEvents` in `to_flat()` / `from_flat()` are unchanged. Needs the server's contests.

---

## Released in 20261224

### Added: furthest from and closest to Sol
- `statistics` carries a section of its own, `Travel`, beside Frontier's: `Furthest_From_Sol` and `Closest_To_Sol`, in light years. Between systems it is the arrival star's distance from Sol; inside Sol, the distance from the Sun itself, from `DistFromStarLS` (Docked, SupercruiseExit, ApproachSettlement), so a close pass shows in light seconds, kilometres or metres.
- `Closest_To_Sol` counts only a point the commander lived through: they docked or touched down after it, in the same system and session (no new journal, LoadGame or Shutdown between; a continuation file is the same session), and lost no ship within five minutes of it. Dying on foot or in an SRV loses no ship. Location, which follows a restart or a respawn, gives no close point. Core now reads Touchdown, Died, Disembark, Embark and the SRV launch and dock events for this. `edcmdr_core.sol` holds the reckoning and `fmt_near`, the smallest unit that reads well.
- The protocol spec lists `Travel` among the statistics sections, and `Travel.Closest_To_Sol` among those that may fall. Needs the server's matching spec first.

---

## Released in 20261223

### Added: experimental effect codes
- Each engineered module in `fleet` now carries `eng.effect`, the journal's `ExperimentalEffect` code (`special_thermal_spread`), beside the localised `experimental` name. The site uses it to open fittings in EDSY and Coriolis, which need the code: the name alone repeats across module types.

## Released in 20261209

### Added: the Copperhead
- `mediumsmuggler01` is the Copperhead in the ship names, so a commander flying one shows it by name rather than "Mediumsmuggler01".

### Changed: .gitignore
- Covers more key material, logs and editor files; the test journals stay tracked.

## Released in 20261208

### Fixed: whether the squadron has a Discord webhook
- `events_of()` keeps the reply's `webhook`, so a leader's form can say a webhook is saved for the squadron.

## Released in 20261207

### Removed: macOS
- `config_dir()` has no macOS location; the tests run on Linux and Windows only.

### Changed: protocol spec
- Synced from the server: 20 `event_metrics` and the `factions` event limit.

### Changed: refusals are logged
- `event_admin()` and `event_join()` log a refusal on the `edcmdr` logger before raising it, and the Squad Goals sync logs its refusals as warnings: code, HTTP status, message and the server's reference.
- `proto.describe(e)`: that line for any `ProtoError`.

## Released in 20261205

### Added: armory
- Protocol spec from the server with the new `armory` category and its limits (`suits`, `weapons`, `suit_loadouts`, `gear_mods`).
- `Commander` keeps suits, weapons and suit loadouts from BuySuit, BuyWeapon, UpgradeSuit, UpgradeWeapon, SellSuit, SellWeapon, SuitLoadout, SwitchSuitLoadout, CreateSuitLoadout, DeleteSuitLoadout, RenameSuitLoadout, LoadoutEquipModule and LoadoutRemoveModule (all now in `EVENTS`), and emits them as `armory`: `current` loadout, `suits` (flight suit last), `weapons`, `loadouts` with their weapon slots. Selling a suit drops its loadouts; selling a weapon empties its slots.
- `LABELS['armory']`: "Suits, weapons and loadouts".

## Released in 20261128

### Added
- Squad Goals in the publisher (beta: new and still being tested; feedback and bug reports welcome on the Indevlin Discord, https://discord.indevlin.com). For a verified commander taking part, the engine reads their events every 15 minutes and, while an event is open or settling and the host gives a Frontier token, has the server read Frontier's journal (`event-sync`), a few days per request, at the server's pace. `events_of()`, `refresh_events()`, `event_admin()`, `event_join()` and `sync_events_now()` for a host's UI; `snapshot()` carries each commander's `events` and an `events_note` when the player must sign in to Frontier.
- One sign-in: a commander who is enrolled but not verified is verified with the host's own Frontier sign-in (`frontier_token`), no browser and no second sign-in (`verify-finish` with `direct`); `verify_with_token()` does it on request and takes the commander over from another installation, as verifying does. A host turns the automatic part off with `auto_verify = False`. A commander who shares nothing is still enrolled when they take part in Squad Goals and the host holds a sign-in (the server keeps commanders with nothing published off the site).
- The `events` pref, "Take part in my squadron's events", on unless switched off; `SquadEvents` in `to_flat()` / `from_flat()`, its label in `LABELS` and its explanation in `EVENTS_HELP`.
- `edcmdr_core.state`: journal events → the categories ED Commanders accepts, with the ship-name table. It reads no files: each host feeds it events in journal order from its own reader. Feeding an event twice leaves the state as it was.
- `settings.to_flat()` / `from_flat()` and `LABELS`: sharing as flat keys for a host's own config, with the rules every host applies (presence is a section and a flag, net worth needs statistics, portraits are never delayed).
- `edcmdr_core.frontier`: when to remind a player about their Frontier sign-in (5 days before its 30, and once it has ended).

### Changed
- Protocol spec synced from the server: kinds `events`, `event-admin`, `event-join`, `event-sync`, `event_metrics`, `event_limits` and the new refusal codes.
- `Settings` re-reads `settings.json` when another host changed it: reads look at most once a second, writes always merge first.

### Fixed
- Windows: every text file is read and written as UTF-8 (settings, keys, the ship-name table, the test vectors), not in the Windows code page. The tests stopped before running on Windows.
- Windows: a change to the shared settings file saved within one tick of the clock after the last (about 15 ms, as when EDLD and the client save together) went unseen by the other program until its next change; the file is now told apart by its identity and size as well as its time.
- CI runs the tests with Python's encoding warning as an error on every OS, and lists the slowest tests. The tests' local servers skip the reverse lookup of 127.0.0.1 that took over half a minute on macOS.

## Released in 20261127

### Added
- First release: the protocol spec (pinned by protocol.lock), commander and build keys, signed pushes and signed-reply checks, the shared settings file, the one-publisher lock and the publisher, taken from EDCMDR-client 20261126 without change to what goes over the wire.
- Hosts name themselves (`Client(name, version, build_key)`) and supply commanders by subclassing `Publisher`.
- `tests/vectors.json`: fixed envelopes with their exact bytes and signatures, for every client and the server to test against.
- A PyInstaller hook, found through the `pyinstaller40` entry point, bundles the spec and version with no `--add-data`.
