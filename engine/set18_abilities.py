"""Set 18 abilities with explicitly sourced formulas (doc 99 entries 161.19–161.34).

The Unreal descriptions lack the tags used by the old generic classifier.
Each hook therefore owns its complete ability behavior and reads every magnitude
from its champion's parameters. Registration does not verify the source gaps
named in ``ABILITY_CAVEATS``.
"""

from collections import deque
from dataclasses import dataclass, replace

from engine.abilities import _ad, _ap, _damage, _hp
from engine.effects import EffectTrigger, register
from engine.hexgrid import distance
from engine.stats import StatBonuses
from engine.unit import StatusEffect

ABILITY_CAVEATS: dict[str, str] = {
    "ability_DA_18_MasterYi_AD": (
        "Native18.3B selected AD1–3star Double Strike uses a full second basic "
        "hit, sourced AS and takedown movement (161.66). Ordinary launch/connection, "
        "external grants, live stats, independent crit, contributor admission, "
        "refresh, UID retargeting and hex cadence are explicit principal conventions. "
        "Death/reset cancels unpaid work. Alternate AP-form ownership remains a "
        "systems qualification; no independent client conformance is claimed."
    ),
    "ability_DA_18_Alune": (
        "Native18.3B1–3star shards, five-phase Full Moon and50-moon capstone "
        "with5second stuns (161.66). Sourced counts/clocks and65/35 packets use "
        "declared launch/impact, lock, cohort, live-stat, independent Precision, "
        "death/revival and UID conventions. Attuned selects equipped-item count, "
        "then star, then UID instead of native fielded-time history. No independent "
        "client conformance is claimed."
    ),
    "ability_DA_CrimsonRaptor18": "Owned native Alpha only: actual positive pre-shield physical ON_HIT packets append provider flat Armor reduction until fight end, cumulative across packets/providers with native armor floor/sunder/lifecycle. Packet boundary and duration/stacking are principal-model conventions (161.58). Secondary registration earns no active/TinyBeak body or child attribution; missing active still warns and commits ordinary CAST_SKIPPED mana.",
    "ability_DA_Sentinel18": "Native1–3star AP+maxHP shield4s, captured strongest-line AP damage and flat next ordinary mana cost charge; owned Alpha genuine-cast Blue grants unscaled cumulative fight ManaRegen to live native mana cohort. Geometry, max-pending cost, channel notional observers, receipt/cohort/stack/lifetime/reset are explicit principal-model conventions (161.58). Numeric knockup and Blue client lifetime/recipient fidelity remain unverified; no stun implemented.",
    "ability_DA_18_Yorick": "Native1–3star AP self-heal through native Wound/cap/heal procs only (161.58). Strike magnitude scaling conflicts and SpiritWalker body/taunt/lifecycle remain missing.",
    'ability_DA_18_ElderDragon': 'Native1–3star ordinary adjacent cleave only: captured rawAD/shared ordinarycrit/primary-centered hidden-inclusive UID cohort; live defenses/procs, primarykill/reactive source death keep committed survivors; native projectile fizzle, no duplicated ordinary launches/casts. Geometry/ordering/commitment are root57model conventions; Owned Alpha positive pre-shield own damage strictly below live target maxHP fraction executes via native death path (161.58). Native flight, landing Fear, fire-rain Ignite, post-flight Omnivamp, Flame Breath and the 3star Riftbeast branch follow the 18.3B spell (161.85); packet threshold/order is a principal-model convention.',
    'ability_DA_Brambleback18': 'Native1–3star deathleap and AD-only8sfrenzy. Generic realenemydeath captures taunt-or-sticky target match before callbacks; UID notifications afteroldhooks/beforeclear, nested/revival events independent. LiveAD snapshot, native target/taunt/free adjacent landing, root/blocked stays while packet commits; physical Precision/procs, no passivecast/attack duplication. Active refreshes own AD status, otherproviders preserved. Death/landing/recast/timing conventions explicit; Owned Alpha admitted ordinary primary ON_HIT heals live maxHP through native Wound/cap/procs, including shielded/mitigatedzero/killing hits; dodge/fizzle/rawzero/nonattack/suppressed packets do not earn (161.58). Disputed armor-ignore and RedBuff Burn lifetime remain incomplete.',

    'ability_DA_18_Ornn': 'Native1–3star shield/cone only; snapshot AP/star/primary/axis/living hidden-inclusive cohort before sourced duration/AP shield and one AP magic packet each. Generic cone extent=max(native range,primary distance), normal independent Precision/procs; committed recipients survive primary/reactive caster death. Geometry, overlap and instant ordering are qualified conventions (161.56). Forge/Artifact ownership remains incomplete.',
    'ability_DA_18_Teemo': 'Native1–3star clusters/giant only; snapshot AP/star/primary and caster-distance/UID nearest living area cohort including hidden recipients. Each sourced cluster damages every surviving captured member, then giant hits original surviving primary. No split/retarget/invented travel; committed packets survive reactive caster death, normal Precision/procs. Timing/cohort conventions qualified (161.56); forage colors/collectibles/delivery remain incomplete.',
    'ability_DA_Krug18': 'Native1–3star growth/roll only; snapshot AP/star/AD, add combat-only AP health through actual derived maxHP delta preserving absolute missingHP without healing procs, then AD plus post-growth maxHP physical packet. Native free adjacent landing orders original distance/q/r; root/blocked stays put. Dead target fizzles without undoing growth; reset/new fights clear growth. Snapshot/landing/timing/procs conventions qualified (161.56); Kruglette/Slate/taunt remain incomplete.',

    "ability_DA_18_Kayle": "Native1–3star cumulative passive leaf only. Fourth Ascension/infinite range/large third wave and global Solar promotion remain missing. Current native star/AP/cohort/independent Precision captured at genuine preparation; after ordinary physical hit refresh source-specific timed Shred before bonus/wave, captured hidden-inclusive board ray excludes primary. Connected primary/reactive source death retains committed waves, native projectile fizzle suppresses callback. These timing/geometry/proc rules are qualified selected conventions (161.54), not client recovery.",
    "ability_DA_18_GnarSmall": "Declared native-bar Rage ignores ordinary mana gains/reductions and reports zero Mana spent; continuous alive elapsed time and committed ordinary attack launches grant authored capped Rage. One-way per-fight Mega retains native identity/base stats plus source flat HP through existing snapshot layering. Instant cluster/free-cell leap and actual-center physical/resist/stun packets; targetable farthest endpoint, protected displacement and separate hidden-inclusive path packets; singleton native execute preserves death hooks. Resource, form/HP, geometry, overlap, timing and removal are qualified conventions (161.53), not hidden client rules.",
    "ability_DA_Gromp18_AP": "Selected shipped AP form only: instantaneous first targetable intercept, cast AP and frozen corpse-center splash, native stacking flat spell DoT. Selected active Purple grants additive AP points at authored intervals; death/revival rebases its timer and fresh fights clear status. Geometry, snapshots, timing and additive AP units remain qualified (161.53); AD heavy Slow and dynamic Adaptor switching remain deferred.",
    "ability_DA_Taric18": "Owned optional Emerald partner follows strongest fielded Taric; once-per-source settled crossing, live source maxHP shield union (overlap once), cast AP snapshot recipient launch grants. Ranking, persistence, visibility, overlap and timing are unverified conventions (161.39).",
    "ability_DA_18_Sentry": "Continuous shared mana channel with whole-second live-AP packets, post-hit flat MR reduction, fixed target/range/stun interruption and selected-only cumulative Teal regen. Start resource/procs, pulse/exhaustion ordering and cumulative timing are explicit unverified conventions (161.37).",
    "ability_DA_Scuttlecrab18": "One adjacent attack dance with shared launch crit and committed hidden-inclusive area; refreshable targetable burrow with action restriction and snapshot-AP healing; selected Green observes settled allied HP crossings once per provider/recipient, including self/summons. Geometry/procs, burrow, rescue and cohort timing remain conventions (161.37).",
    "ability_DA_18_LeBlanc": "Active snapshots center and AP, immediate committed splash including hidden adjacent enemies, independent Precision/procs. Passive strongest star/cost/UID, full-fight positive-HP damage assists, initial-board instance weighting, fresh one-star identity, pool-required immediate delivery and real-owner post-damage settlement remain unverified conventions (161.36).",
    "ability_DA_Cinderling18": "Five immediate equal physical leaf packets snapshot AD/AP before the selected Scarlet cast gain; committed leaves survive source death and skip dead targets. Wound/Burn refresh after surviving impacts. Base-AD percentage stacks reset per fight. Alpha ownership, visibility, timing and independent Precision/procs remain conventions (161.35).",
    "ability_DA_Murkwolf18": "Lowest absolute HP then distance/UID, bounded nearest-origin free adjacent leap with coordinate ties; roots/occupancy stop movement only. Mixed primary then two refreshed ordinary attacks with live-launch AD physical riders inheriting one primary crit and normal procs/fizzles. Selected Grey grants live linearly interpolated missing-HP crit plus Precision. Selection, snapshots, geometry, budget/impact and interpolation remain conventions (161.35).",
    "ability_DA_Amumu18": "Whole-second catch-up pulses begin after one second; snapshot live HP/AP and hidden-inclusive radius recipients before healing, advance deadlines before callbacks and stop on source death. Active snapshots damage and pre-packet positive percent-HP Burn eligibility for all recipients, then damage/stun survivors with normal Precision/procs/immunity. Extra Burning duration is numerically single-source. Timing, geometry, snapshots and death remain conventions (161.34).",
    "ability_DA_18_Rengar": "Lowest HP-fraction target within range, then distance/UID; immediate nearest-origin free adjacent landing with coordinate ties, roots/blocked landing stop movement only. AD damage/AP heal endpoints snapshot; heal interpolates target post-packet missing HP if caster survives, lethal reaches maximum. Normal Precision/procs. Target pronoun, interpolation, order and geometry are conventions; three-star heal endpoints remain disputed (161.34).",
    "ability_DA_18_Veigar": "Strict pre-cast low-HP threshold and AP snapshot; one magic Precision blast. Permanent additive AP points require that blast's resolved lethal transition, including nested zero-HP cleanup but excluding rescued ownership, secondary lethals and positive-HP executes; source death does not erase credit. PvE/summons included. Owned reset/merge/ghost/search/snapshot lifetime, attribution and timing remain conventions (161.34).",
    "ability_DA_18_Ezreal": "Valid casts count per fight; ordinary casts snapshot AD/AP, blink one free hex away with distance/coordinate ties, hit the primary and grant exact owned combat-long AS if alive. Roots/occupancy stop only movement. The authored ordinal cast replaces the entire normal sequence, consumes only owned AS and uses the existing best line with hidden-inclusive travel order, linear data-floor falloff and normal Precision/procs. Selected packets survive reactive source death. Blink, replacement, lifetime, snapshots and geometry remain conventions (161.33).",
    "ability_DA_18_Tristana": "One charge per caster; recasts replace count/deadline and exact board-wide range/AS status. Cast AD/AP snapshots; launches strictly before expiry count, including later fizzles. Dead/removed attachment transfers through normal living-caster targeting at periodic/preparation/release, preserving count/deadline; hidden living attachment stays. Source death preserves attached release but prevents transfer. Expiry detaches before hidden-inclusive equal split; stale callbacks cannot replay replacements. Geometry, snapshots, range, launch counting, overlap/transfer and death remain conventions (161.33).",
    "ability_DA_18_Kennen": "Cast-only additive AP points per distinct living enemy with active positive percent-HP Burn; flat bleeds excluded. Immediate charge/shield, best nearby intended line reuses firestorm radius as unverified rush extent; roots/occupancy shorten movement without canceling intended hits. Fixed actual-landing storm splits cast-total AP damage across one-second/final fractional pulses and live hidden-inclusive occupants. Empty pulses are consumed; casts overlap and queued work survives death. AP lifetime, geometry, timing, split and normal Precision/procs remain conventions (161.33).",
    "ability_DA_Draven18": "UID-sorted random in-range launch target, then clamped AP-scaled proc before ordinary primary crit. Launch AD physical primary and owned physical bleeds with independent impact-time Precision; normal attack travel/mana/procs/fizzles. Active aims by own pending exact-label stream count then distance/UID, including overdue unpaid streams. Coincident axes divide the printed total per pass; outgoing detaches owned bleeds before residual payouts preserving crit, return uses fixed ray and generic round-trip travel with live membership and no new consumption. Geometry/coefficient, snapshots, RNG, ownership and post-death work remain conventions (161.33).",
    "ability_DA_18_Maokai": "Unrounded per-packet blocked damage is source-amplified incoming minus post-resist/durability, floored at zero, plus actual shields; overkill/execute excluded and normal proc suppression applies. Living nonlethal thresholds consume all crossings before callbacks. Each release snapshots caster max HP and cyclic nearest distance/UID targets; no summoned unit/travel. Once-only death release retains position/stats. Active snapshots HP damage/AP heal then heals live missing HP if surviving. Normal Precision/procs; selected packets persist reactive death. Accounting, geometry, snapshots, cycling and death remain conventions (161.33).",
    "ability_DA_18_Kobuko": "Independent uniform cast-snapshot AP/max-HP heal streams; recasts refresh one next-attack magic replacement whose AP/max-HP damage snapshots at launch. Normal attack crit/mana/procs and consumed-on-launch death fizzles apply. No action lock or charge expiry is invented. Source-corrected heal/HP parameters replace two guarded stale raw values; obsolete raw economy parameters are not ability effects. Healing cadence, snapshots, overlap and attack timing remain conventions (161.32).",
    "ability_DA_18_Rakan": "Self shield precedes selection of living positioned allies including self, hidden units and summons, by greatest unrounded enemy HP loss then UID. The shared ledger excludes shields, overkill, friendly/anonymous packets and direct execute. Cast-snapshot AP bonus decays linearly at configured global callback ticks, surviving caster death. Same caster/recipient refreshes exact status, changed recipients retain remaining buffs, different copies stack. Recipient death/removal and fight reset cancel. Ledger basis, selection, snapshot, decay and overlap remain conventions (161.32); malformed TFTraits AS rendering is reconciled to guarded tactics percentages.",
    "ability_DA_18_RekSai": "Elapsed combat-second pulses heal flat Heal plus live max HP, with normal Wound/cap/procs and no AP scaling. Nonstacking post-cast boost windows use logical deadlines (cast time, expiry], so coarse catch-up cannot gain future boosts. Active emerges in place, applies adjacent hidden-inclusive UID-ordered stun before cast-snapshot AP magic damage, stopping remaining packets on reactive caster death. Tactics supplies the numerically single-source HP term. In-place lunge, cadence/phase, live HP, snapshots and death rules remain conventions (161.32).",
    "ability_DA_18_Yunara": "Existing generic one-hex dash precedes target geometry; root/blocked movement still fires. Primary retains UID; nearest other targetable positioned enemies to its post-dash position are selected by distance/UID with no radius cap. Cast AD/AP snapshots feed immediate physical primary and full mixed secondary fractions, normal Precision/procs; chosen packets persist after reactive source death/movement. Dash direction/range, selection, instant travel, snapshots and death remain conventions (161.32); TFTraits omits the tactics AP term.",
    "ability_DA_18_Ashe": "Board-endpoint lines maximize targetable count, then endpoint distance/coordinates; hidden-inclusive occupants take instant cast-AD physical packets in distance/UID order with linear data-floor falloff. Fixed line pulses use cast AD/AP and live victim max HP with normal Precision/procs, one-second cadence plus final fraction. Exact owned Slow follows membership at configured callback ticks, ending on exit/expiry; overlapping trails remain independent and scheduled work survives caster death. Geometry, snapshots, HP basis, cadence/Slow and death remain conventions (161.32); TFTraits omits the tactics AP term and 18.4 changes remain deferred.",
    "ability_DA_Lux18_Base": "Living allies sharing current traits receive AP-scaled mana under engine lock rules. The pinned primary beam compounds its falloff to a native floor and composes with Avatar form effects. Target geometry, hit timing, same-source vulnerability refresh and Inferno's eligible assist ledger are qualified (161.32, 161.89, 161.90).",
    "ability_DA_18_Rammus": (
        "Cast AP shield and coefficient snapshots create independent owned releases; "
        "both depletion and expiry release after damage/procs settle, while death/reset cancel. "
        "Release snapshots live position/resists and living area occupants including hidden ones "
        "in UID order, with normal physical Precision/procs; selected packets persist through "
        "reactive source death/movement. One owned resist status refreshes and survives early "
        "shield loss. Taunt uses the damage radius and shield duration, preserves sticky targets, "
        "and obeys hard-CC immunity. Expiry-as-break, live stats, shape and taunt scope/lifetime "
        "remain unverified conventions (161.31)."
    ),
    "ability_DA_18_Malphite": (
        "Cast AP shield and coefficient snapshots own independent petrification and release work. "
        "Self-petrification bypasses hard-CC immunity; only its exact status is removed before "
        "depletion/expiry releases, leaving other shields' petrification active. External shield "
        "removal cancels release and leaves self-stun bounded by its authored deadline. Live caster "
        "position/resists/AP and living area occupants including hidden ones snapshot in UID order. "
        "Normal magic Precision/procs apply; selected packets persist through reactive source "
        "death/movement, while pre-release death/reset cancel. Expiry-as-break, self restriction, "
        "overlap, live stats and shape remain unverified conventions (161.31)."
    ),
    "ability_DA_18_Lillia": (
        "Cast-snapshot AP heal/damage; normal Wound/cap/heal procs precede nearest-target selection "
        "by caster distance then UID. Each magic packet precedes an independent Sleep on its "
        "surviving recipient; reactive source death stops delivery. Sleep counts subsequent actual "
        "HP loss, detaches ready owned stuns after damage/procs/kill, and wakes with live victim "
        "max-HP magic damage without AP scaling. Hidden/moved victims and source death retain "
        "callbacks; natural expiry/target death/reset cancel. Hard-CC immunity blocks Sleep, "
        "copies/recasts overlap, normal live Precision/procs apply. Selection, ordering, Sleep "
        "basis/overlap and wake timing/scaling remain unverified conventions (161.31)."
    ),
    "ability_DA_18_Sett": (
        "Once-per-fight ON_DAMAGED grants fixed data mana strictly below the live HP fraction "
        "while HP is positive, bypassing mana lock/gain multipliers and preserving overflow; "
        "trigger_effects=False suppresses this hook. Active cast snapshots AP-plus-max-HP heal, "
        "AD-plus-max-HP damage and hidden-inclusive cone occupants before healing. Cone length "
        "is max(current attack range, target distance), with generic default width and distance/UID "
        "order. Normal Wound/cap/heal procs precede immediate physical Precision/procs; reactive "
        "source death stops remaining packets. Threshold timing, bypass, cone geometry and "
        "instant heal/impact without sourced windup remain unverified conventions (161.31)."
    ),
    "ability_DA_18_Morgana": (
        "One combat-start Omnivamp status; cast snapshots AP packets and a fixed primary-position "
        "zone. Nearest targetable recipients by caster distance/UID take initial damage before "
        "new source-owned curse stacks. Only this caster's own initial/zone packets add her active "
        "curse damage. One-second pulses plus a proportional final fraction use live hidden-inclusive "
        "area membership in UID order; logical deadlines include matching curse expiry and exclude "
        "future-applied curses. Source death preserves scheduled zones/curses with normal dead-source "
        "proc/heal guards; recasts overlap and fresh fights reset. Anchor, curse scope/overlap, "
        "snapshots, timing, death and live Precision/procs remain unverified conventions (161.31)."
    ),
    "ability_DA_18_Akali_AD": "Shipped AD form only: one immediate mixed physical packet; active positive percent-health Burn, including stacking burns, enables the AD bonus. Flat bleeds do not. Cast snapshots, Burn eligibility, timing and normal Precision/procs remain conventions (161.30); alternate AP form is a systems gap.",
    "ability_DA_KogMaw18_AD": "Shipped AD form only: select nearest other positioned targetable enemy by caster distance then UID. Cast-snapshot mixed damage and both strict low-health thresholds; normal per-packet Precision/procs. Selection, threshold timing and immediate impact are conventions (161.30); alternate AP form is a systems gap.",
    "ability_DA_18_Varus": "Enumerate board-endpoint lines through the current target; maximize targetable enemy count, then endpoint distance and coordinates. Snapshot living area occupants including hidden ones in travel order; immediate mixed physical packets have linear falloff to the data minimum. Windup, geometry, ties, snapshots and Precision/procs are conventions (161.30).",
    "ability_DA_18_Sejuani": "AP-plus-max-HP shield stacks with independent expiry. Snapshot cone and line occupants toward the current target, including hidden enemies; cone uses max of current attack range and target distance with generic default width, line extends the target ray across board. Cone then line, overlap twice. Geometry, shield crit/overlap, immediate timing and Precision/procs remain conventions (161.30).",
    "ability_DA_18_Aphelios": "Snapshot AD/AP and swipe count at cast; completed positive effective bonus-AS increments after cap/Slow add swipes (tactics formula omitted by TFTraits). Evenly spaced original-UID swipes precede one live-center blast with fixed recipient-snapshot denominator; retained dead position centers it, absent position fizzles. Source death cancels remaining packets; recasts independent, fresh fights clear; ordinary actions continue. Timing/channel, rounding/AS, snapshots, death/split, geometry and per-packet live Precision/procs are conventions (161.30).",
    "ability_DA_Nidalee18_AP": "Shipped AP form only: recasts refresh finite charges and owned AS. Launch-snapshotted magic replacements use ordinary attack crit/mana/procs; final charge selects farthest among enemies with fewest equipped items, then UID. Launch consumption and normal death fizzles persist, last charge removes owned AS after scheduling. Target override bypasses range; shipped range1 means immediate javelins. Selection, timing/trajectory, snapshots and overlap are conventions (161.30); alternate AD form remains a systems gap.",
    "ability_DA_Karma18": (
        "A living positioned caster tethers the passed living targetable positioned "
        "enemy in this fight, without a range cap or channel lock. Nonpositive "
        "duration grants nothing. Cast AP snapshots feed existing timed damage "
        "with cast-time Precision and a delayed area burst after the final pulse. "
        "The burst follows the target's live or retained dead position, without "
        "retargeting; no position fizzles. Living area enemies include hidden/new "
        "arrivals, snapshot in UID order and roll independent live Precision. "
        "Normal defenses/amp/procs/omnivamp apply, including dead-source guards; "
        "caster death does not cancel damage. Slow follows packets on survivors, "
        "uses strongest multiplicative overlap after cap, bypasses hard-CC "
        "immunity and starts its full duration at actual callback execution. "
        "Recasts/copies keep independent work; fresh fights clear it. Geometry, "
        "snapshots, crit/cadence, action/channel, death and Slow conventions "
        "remain unverified (161.29)."
    ),
    "ability_DA_18_KhaZix": (
        "A living positioned caster chooses the farthest targetable positioned "
        "enemy within inclusive data range, then UID. Isolation snapshots all "
        "living positioned victim allies, including hidden units and summons. "
        "Immediate AP magic damage uses normal Precision/procs/omnivamp. Landing "
        "is an open adjacent board hex within origin range, ordered by origin "
        "distance then coordinates; root or blocked landing resolves in place. "
        "The selected enemy becomes the sticky target. Fixed nonnegative refund "
        "follows an isolated attempt, including shield/kill/zero damage, bypasses "
        "mana lock and gain multipliers, preserves overflow/lock and is suppressed "
        "by reactive caster death. Targeting, landing, root/blocked policy, timing, "
        "crit/procs and refund semantics remain unverified conventions (161.28); "
        "18.4's blocked-target exclusion is deferred with the patch refresh."
    ),
    "ability_DA_Fiddlesticks18": (
        "A living positioned caster selects targetable positioned enemies by "
        "caster distance then UID without a radius; no targets grants nothing. "
        "All flat MR reductions precede applications, persist until combat end, "
        "refresh by exact same-caster status and stack across copies. AP damage "
        "and one fixed heal total snapshot at cast. Each recipient independently "
        "rolls Precision once and uses the shared one-second damage cadence with "
        "a proportional final pulse, live defenses/amp and normal procs. Damage "
        "persists after caster death, retains hidden/moving recipients and drops "
        "dead targets without retargeting. Noncritical healing pays newly elapsed "
        "time while alive, independent of damage or recipient survival, with "
        "live Wound/cap/procs. Recasts keep independent streams; fresh fights "
        "clear state. No action/channel lock is added. Selection, reduction "
        "lifetime/overlap, snapshots, crit/cadence, healing and channel/death "
        "semantics remain unverified conventions (161.27)."
    ),
    "ability_DA_18_Elise": (
        "The first living cast grants combat-long flat max HP and the same "
        "derived current-HP increase without healing procs or Wound; no other "
        "form stats change. Subsequent casts refresh one owned AS bonus, "
        "decaying linearly at actual-time periodic updates. Formed attacks "
        "snapshot AP damage/heal and roll independent Precision in own "
        "preparation before primary crit, with no heal crit. Connected primary "
        "kills still heal; bonus damage requires a surviving target. Reactive "
        "caster death permits prepared damage but no heal. Normal procs/live "
        "amp and defenses apply; own damage/heal precedes Shen grants. "
        "Pre-form shots stay ordinary, death fizzles yield no heal, hidden "
        "targets still connect, and fresh fights clear form/decay. Health "
        "transition, lifetime, decay, snapshots, RNG/crit, procs and death/travel "
        "rules remain unverified conventions (161.26)."
    ),
    "ability_DA_18_Shen": (
        "A living positioned caster selects the nearest other damaged ally, "
        "then health fraction and UID, without a radius cap; hidden allies "
        "qualify. General noncritical shields and rider damage snapshot Shen "
        "AP at cast. Shields stack with independent expiry; recipient attack "
        "grants outlive shields and the grantor, refresh for the same grantor "
        "and stack across grantors. Launches consume charges without fizzle "
        "refund, removing only the exhausted grant's AS after its scheduling "
        "period. The recipient owns damage/credit, live amp, normal procs and "
        "omnivamp; each rider independently rolls recipient Precision after "
        "the primary launch crit. Existing callbacks precede grant callbacks, "
        "which stop at target death but survive reactive attacker death. "
        "Selection, snapshots, shield crit, attribution, crit/procs, overlap, "
        "lifetime and timing remain unverified conventions (161.25)."
    ),
    "ability_DA_18_Xayah": (
        "Charges are consumed at launch and recasts refresh the budget and AS; "
        "the last launch removes only this buff. Each feather snapshots AD/AP "
        "and uses ordinary attack crit, mana and procs. After damage, surviving "
        "targets lose flat armor, stacking across hits/copies until combat end "
        "with the existing zero floor. Projectiles retain normal death fizzles "
        "without refund and hit mid-flight-hidden targets. Charge timing, "
        "snapshots, refresh, crit/procs, armor order/lifetime/stacking and "
        "final-charge scheduling remain unverified conventions (161.24)."
    ),
    "ability_DA_18_Caitlyn": (
        "The attack counter persists across retargets and resets each fight. "
        "Every data-defined ordinal launch snapshots AD/AP for a replacement "
        "physical headshot using ordinary attack crit and procs; launches that "
        "fizzle still count. Normal source/target-death projectile fizzles and "
        "mid-flight-hidden impacts apply. External mana cannot cause an active "
        "cast. Counter, snapshot, crit/proc and projectile semantics remain "
        "unverified conventions (161.24)."
    ),
    "ability_DA_18_Warwick": (
        "Healing uses HP actually lost, excluding shield absorption and overkill; "
        "this damage-dealt basis is an unverified engine convention (161.19)."
    ),
    "ability_DA_18_Soraka": (
        "Target history belongs to each Soraka separately; whether allied copies "
        "share star history is unverified (161.19)."
    ),
    "ability_DA_18_Alistar": (
        "The two ally heal slots exclude Alistar; caster eligibility is not "
        "resolved by the tooltip (161.20)."
    ),
    "ability_DA_18_Leona": (
        "Starting AP is snapshotted and the resistance bonus decays linearly "
        "at periodic updates; the curve and snapshot rule are unverified (161.20)."
    ),
    "ability_DA_18_Hecarim": (
        "Riders hit immediately; each cast snapshots AP and heals uniformly "
        "at periodic updates. Recasts keep independent healing streams and "
        "refresh, rather than stack, resists. Impact timing, healing cadence, "
        "snapshot and overlap rules are unverified (161.20)."
    ),
    "ability_DA_Vi18": (
        "Recasts refresh rather than stack the temporary buffs; the overlap "
        "rule is not resolved by the tooltip (161.20)."
    ),
    "ability_DA_18_Diana": (
        "Orbs resolve immediately using snapshotted AP and an initial queue "
        "ordered by caster distance then UID. Allocation cycles through living "
        "targetable survivors without recruiting new targets; shields from "
        "recasts stack with independent expiry. Timing, allocation, retargeting "
        "and shield overlap are unverified (161.21)."
    ),
    "ability_DA_18_Ahri": (
        "All on-board centers in aim range compete by targetable enemy count, "
        "then caster distance and coordinates. The immediate blast snapshots "
        "AP, includes untargetable area occupants and uses linear distance "
        "falloff clamped at zero. Center scoring, ties, timing, snapshot and "
        "falloff interpretation remain unverified conventions (161.21)."
    ),
    "ability_DA_18_Cassiopeia": (
        "Secondary selection uses distance from the primary target then UID, "
        "and poison eligibility is shared across allied copies. Each application "
        "uses an AP snapshot and one Precision roll, the engine's one-second "
        "cadence with a fractional final pulse, and normal damage/proc dispatch. "
        "Poisons persist after caster death; current defenses and amplification "
        "apply to each pulse. Targeting, cadence, snapshot/crit, proc and "
        "post-death rules remain unverified conventions (161.22)."
    ),
    "ability_DA_18_Ivern": (
        "Allies include self and untargetable units, ordered by health fraction, "
        "caster distance then UID. Shields snapshot AP times (1 + caster damage "
        "amp), with independent Precision rolls per recipient; recast shields "
        "stack, while same-caster amp refreshes and different casters stack. "
        "The sixth and every later cast adds combat-long stacking attack speed. "
        "All buffs precede immediate blasts from snapshotted ally centers, even "
        "after reactive movement or death; each center uses live occupants, "
        "including untargetable enemies, and overlaps hit repeatedly. Damage "
        "uses snapshotted AP and live amp. Selection, multiplication, crit, "
        "overlap, threshold and timing rules remain unverified (161.23)."
    ),
    "ability_DA_18_Sivir": (
        "The immediate chain snapshots its mixed AD/AP base, with a fixed "
        "fraction on each bounce and normal per-hit Precision/procs. Bounces "
        "select the nearest other targetable enemy from the previous impact "
        "hex, then UID, without an invented range limit; later revisits are "
        "allowed. Direct lethal HP loss adds bounces, excluding proc-only "
        "kills, and caster death stops the chain. Timing, snapshot, range, "
        "selection/revisit and kill attribution remain unverified (161.23)."
    ),
}

# Whole tooltip mechanics are represented for these abilities. Semantic caveats
# above remain counted independently of omitted behavior.
ABILITY_PLAYER_COMBAT_EFFECTS = {"ability_DA_18_LeBlanc"}

ABILITY_AUDITS = {
    "ability_DA_18_MasterYi_AD": {
        "status": "audited", "missing": [],
        "required_params": (
            "DoubleStrikeAttackCount", "SecondStrikeDelayAttackFraction",
            "DoubleStrikeAttackSpeedFlat", "DoubleStrikeAttackSpeedAPRatio",
            "TakedownMovementSpeedBonus", "TakedownMovementSpeedDuration",
            "BaseMovementSpeed",
        ),
        "scope": "Selected native AD1–3star principal; alternate form and client fidelity remain qualified",
    },
    "ability_DA_18_Alune": {
        "status": "audited", "missing": [],
        "required_params": (
            "Damage", "FullMoonDamage", "NumMoonshards", "NumEnemies",
            "MoonshardInterval", "ShardFireDelay", "MoonfallImpactDelay",
            "MoonfallCastDuration", "FinalMoonDamageFraction", "ThreeStarMoonCount",
            "ThreeStarMoonInterval", "ThreeStarStunDuration", "ThreeStarLevelThreshold",
        ),
        "scope": "Native1–3star principal including50moons/stun; explicit runtime conventions",
    },
    "ability_DA_CrimsonRaptor18": {"status": "partial", "missing": ["active_TinyBeak_summon_body_lifecycle_and_attack_scaling"], "required_params": ("ArmorReduc",), "scope": "native secondary Orange only; no active or TinyBeak payload"},
    "ability_DA_Sentinel18": {"status": "partial", "missing": ["numeric_knockup_duration_pinned18_3", "Blue_client_recipient_stack_and_lifetime_fidelity"], "required_params": ("Shield", "Damage", "ShieldMaxHealthFraction", "ShieldDuration", "ManaReaveFlat", "TraitAlliesManaRegen"), "scope": "native1–3star selected58leaves; explicit principal model; whole ID incomplete"},
    "ability_DA_18_Yorick": {"status": "partial", "missing": ["strike_AP_vs_AD_percentage_source_conflict", "SpiritWalker_complete_body_taunt_and_spawn_lifecycle"], "required_params": ("Heal",), "scope": "native1–3star AP self-heal only; whole ID incomplete"},
    'ability_DA_18_ElderDragon': {'status': 'audited', 'missing': [], 'required_params': ('AttackAoERatio', 'TraitExecuteThreshold', 'ElderNative'), 'scope': 'Native18.3B whole1–3star incl. 3star Riftbeast promote/create; projections P1–P14 (161.85)'},
    'ability_DA_Brambleback18': {'status': 'partial', 'missing': ['armor_ignore_AP_star_formula_chronology_source_conflict', 'selected_Red_Buff_Burn_lifetime'], 'required_params': ('LeapDamage', 'BonusAttackDamage', 'Duration', 'TraitMaxHealthHeal'), 'scope': 'native1–3star selected57leaves; whole ID incomplete'},

    'ability_DA_18_Ornn': {'status': 'partial', 'missing': ['forge_threshold_schedule', 'forge_progress_ownership_and_reset', 'artifact_anvil_pool_and_offer_contract'], 'required_params': ('Shield', 'Damage', 'ShieldDuration'), 'scope': 'native1–3star active leaf only; whole ID incomplete'},
    'ability_DA_18_Teemo': {'status': 'partial', 'missing': ['forage_color_probabilities_or_selection', 'collectible_owner_spawn_pickup_expiry', 'authenticated_collected_resource_delivery'], 'required_params': ('Damage', 'GiantDamage', 'Clusters', 'NearestEnemies'), 'scope': 'native1–3star active leaf only; whole ID incomplete'},
    'ability_DA_Krug18': {'status': 'partial', 'missing': ['kruglette_complete_body_and_death_spawn_lifecycle', 'slate_shield_maxHP_basis_and_lifetime', 'child_taunt_ownership_targetability'], 'required_params': ('BonusHealth', 'Damage', 'RollMaxHealthFraction'), 'scope': 'native1–3star active leaf only; whole ID incomplete'},

    "ability_DA_18_Kayle": {"status": "partial", "missing": ["fourth_star_ascension", "fourth_star_infinite_range", "fourth_star_larger_third_wave", "solar_four_star_promotion"], "required_params": ("Damage", "SecondaryDamage", "ShredLevel", "ShredDuration", "AscensionStages"), "scope": "native1–3star passive only; fourth/Solar incomplete"},
    "ability_DA_18_GnarSmall": {"status": "audited", "missing": [], "required_params": ("LeapDamage", "ResistanceReduction", "TransformHealth", "Damage", "SecondaryDamage", "RagePerSecond", "RagePerAttack", "TransformSearchRadius", "TransformHexRadius", "StunDuration", "ResourceKind")},
    "ability_DA_Gromp18_AP": {"status": "audited", "missing": [], "required_params": ("Damage", "AreaDamage", "PoisonRadius", "PoisonDurationAP", "TraitTimer", "TraitTimedAP")},
    "ability_DA_Taric18": {"status": "audited", "missing": []},
    "ability_DA_18_Sentry": {"status": "audited", "missing": []},
    "ability_DA_Scuttlecrab18": {"status": "audited", "missing": []},
    "ability_DA_18_LeBlanc": {"status": "audited", "missing": []},
    "ability_DA_Cinderling18": {"status": "audited", "missing": []},
    "ability_DA_Murkwolf18": {"status": "audited", "missing": []},
    "ability_DA_Amumu18": {"status": "audited", "missing": []},
    "ability_DA_18_Rengar": {"status": "audited", "missing": []},
    "ability_DA_18_Veigar": {"status": "audited", "missing": []},
    "ability_DA_18_Ezreal": {"status": "audited", "missing": []},
    "ability_DA_18_Tristana": {"status": "audited", "missing": []},
    "ability_DA_18_Kennen": {"status": "audited", "missing": []},
    "ability_DA_Draven18": {"status": "audited", "missing": []},
    "ability_DA_18_Maokai": {"status": "audited", "missing": []},
    "ability_DA_18_Kobuko": {"status": "audited", "missing": []},
    "ability_DA_18_Rakan": {"status": "audited", "missing": []},
    "ability_DA_18_RekSai": {"status": "audited", "missing": []},
    "ability_DA_18_Yunara": {"status": "audited", "missing": []},
    "ability_DA_18_Ashe": {"status": "audited", "missing": []},
    "ability_DA_Lux18_Base": {"status": "audited", "missing": []},
    "ability_DA_18_Rammus": {"status": "audited", "missing": []},
    "ability_DA_18_Malphite": {"status": "audited", "missing": []},
    "ability_DA_18_Lillia": {"status": "audited", "missing": []},
    "ability_DA_18_Sett": {"status": "audited", "missing": []},
    "ability_DA_18_Morgana": {"status": "audited", "missing": []},
    "ability_DA_18_Akali_AD": {"status": "audited", "missing": []},
    "ability_TFT18_Akali": {"status": "audited", "missing": [], "required_params": ("AkaliNativeAP",)},
    "ability_DA_KogMaw18_AD": {"status": "audited", "missing": []},
    "ability_DA_18_Varus": {"status": "audited", "missing": []},
    "ability_DA_18_Sejuani": {"status": "audited", "missing": []},
    "ability_DA_18_Aphelios": {"status": "audited", "missing": []},
    "ability_DA_Nidalee18_AP": {"status": "audited", "missing": []},
    "ability_DA_Karma18": {"status": "audited", "missing": []},
    "ability_DA_18_KhaZix": {"status": "audited", "missing": []},
    "ability_DA_Fiddlesticks18": {"status": "audited", "missing": []},
    "ability_DA_18_Elise": {"status": "audited", "missing": []},
    "ability_DA_18_Shen": {"status": "audited", "missing": []},
    "ability_DA_18_Xayah": {"status": "audited", "missing": []},
    "ability_DA_18_Caitlyn": {"status": "audited", "missing": []},
    "ability_DA_18_Camille": {"status": "audited", "missing": []},
    "ability_DA_18_Warwick": {"status": "audited", "missing": []},
    "ability_DA_18_Soraka": {"status": "audited", "missing": []},
    "ability_DA_18_Alistar": {"status": "audited", "missing": []},
    "ability_DA_18_Leona": {"status": "audited", "missing": []},
    "ability_DA_18_Hecarim": {"status": "audited", "missing": []},
    "ability_DA_Vi18": {"status": "audited", "missing": []},
    "ability_DA_18_Diana": {"status": "audited", "missing": []},
    "ability_DA_18_Ahri": {"status": "audited", "missing": []},
    "ability_DA_18_Cassiopeia": {"status": "audited", "missing": []},
    "ability_DA_18_Ivern": {"status": "audited", "missing": []},
    "ability_DA_18_Sivir": {"status": "audited", "missing": []},
}


# Defaults require ON_CAST. Explicit passive entrypoints must not make an
# arbitrary passive hook certify an otherwise missing active (161.24).
# Native67 selected1–3star candidates, with explicit geometry/proc/source
# qualifications; final frozen evidence is tracked separately from dispatch.
for _identity, _namespace in (
    ("ability_DA_18_Azir", "AzirNative"),
    ("ability_DA_18_Zyra", "ZyraNative"),
    ("ability_DA_Brambleback18", "BrambleNative"),
):
    ABILITY_AUDITS[_identity] = {
        "status": "audited", "missing": [], "required_params": (_namespace,),
    }
    ABILITY_CAVEATS[_identity] = (
        "Native18.3B selected1–3star principal67: original-owner offgrid/owned "
        "state, generation/death/proc and clock boundaries are explicit. "
        "Default214 world-to-model geometry, movement/ties, durability and "
        "crit/proc aggregation remain principal conventions. Companion outgoing1 "
        "is qualified model identity; no native4star/client-conformance claim."
    )

# The first trigger defines the entrypoint; all listed hooks are required.
ABILITY_REQUIRED_TRIGGERS = {
    "ability_DA_18_Azir": (EffectTrigger.ON_CAST, EffectTrigger.ON_ATTACK_PREPARE, EffectTrigger.ON_DEATH),
    "ability_DA_18_Zyra": (EffectTrigger.ON_CAST, EffectTrigger.ON_DEATH),
    "ability_DA_18_MasterYi_AD": (
        EffectTrigger.ON_ATTACK_PREPARE, EffectTrigger.ON_TAKEDOWN,
        EffectTrigger.ON_DEATH,
    ),
    "ability_DA_18_Alune": (EffectTrigger.ON_CAST, EffectTrigger.ON_DEATH),
    "ability_DA_CrimsonRaptor18": (EffectTrigger.ON_HIT,),
    "ability_DA_18_ElderDragon": (EffectTrigger.ON_ATTACK_PREPARE, EffectTrigger.ON_HIT, EffectTrigger.ON_DEATH),
    "ability_DA_Brambleback18": (
        EffectTrigger.ON_CAST, EffectTrigger.ON_COMBAT_START,
        EffectTrigger.ON_ATTACK_PREPARE, EffectTrigger.ON_ENEMY_DEATH,
        EffectTrigger.ON_HIT, EffectTrigger.PERIODIC, EffectTrigger.ON_DEATH,
        EffectTrigger.PHYSICAL_ARMOR_IGNORE,
    ),
    "ability_DA_18_Kayle": (EffectTrigger.ON_ATTACK_PREPARE,),
    "ability_DA_18_GnarSmall": (EffectTrigger.ON_CAST, EffectTrigger.ON_COMBAT_START),
    "ability_DA_Gromp18_AP": (EffectTrigger.ON_CAST, EffectTrigger.ON_COMBAT_START, EffectTrigger.PERIODIC, EffectTrigger.ON_DEATH),
    "ability_DA_Taric18": (EffectTrigger.ON_CAST, EffectTrigger.ON_COMBAT_START),
    "ability_DA_Scuttlecrab18": (
        EffectTrigger.ON_CAST,
        EffectTrigger.ON_COMBAT_START,
        EffectTrigger.ON_ATTACK_PREPARE,
        EffectTrigger.PERIODIC,
    ),
    "ability_DA_Murkwolf18": (EffectTrigger.ON_CAST, EffectTrigger.ON_COMBAT_START),
    "ability_DA_Amumu18": (
        EffectTrigger.ON_CAST,
        EffectTrigger.ON_COMBAT_START,
        EffectTrigger.PERIODIC,
    ),
    "ability_DA_18_Tristana": (
        EffectTrigger.ON_CAST,
        EffectTrigger.ON_ATTACK_PREPARE,
        EffectTrigger.PERIODIC,
    ),
    "ability_DA_Draven18": (EffectTrigger.ON_CAST, EffectTrigger.ON_ATTACK_PREPARE),
    "ability_DA_18_Maokai": (
        EffectTrigger.ON_CAST,
        EffectTrigger.ON_DAMAGED,
        EffectTrigger.ON_DEATH,
    ),
    "ability_DA_18_Kobuko": (
        EffectTrigger.ON_CAST,
        EffectTrigger.ON_ATTACK_PREPARE,
        EffectTrigger.PERIODIC,
    ),
    "ability_DA_18_RekSai": (
        EffectTrigger.ON_CAST,
        EffectTrigger.ON_COMBAT_START,
        EffectTrigger.PERIODIC,
    ),
    "ability_DA_18_Sett": (EffectTrigger.ON_CAST, EffectTrigger.ON_DAMAGED),
    "ability_DA_18_Morgana": (EffectTrigger.ON_CAST, EffectTrigger.ON_COMBAT_START),
    "ability_DA_Nidalee18_AP": (EffectTrigger.ON_CAST, EffectTrigger.ON_ATTACK_PREPARE),
    "ability_DA_Fiddlesticks18": (EffectTrigger.ON_CAST, EffectTrigger.PERIODIC),
    "ability_DA_18_Elise": (
        EffectTrigger.ON_CAST,
        EffectTrigger.ON_ATTACK_PREPARE,
        EffectTrigger.PERIODIC,
    ),
    "ability_DA_18_Caitlyn": (EffectTrigger.ON_ATTACK_PREPARE,),
    "ability_DA_18_Xayah": (EffectTrigger.ON_CAST, EffectTrigger.ON_ATTACK_PREPARE),
}


@register("ability_DA_18_Camille")
def camille(ctx) -> None:
    """Mixed AD/AP physical slice and a flat, temporary self-shield."""
    _damage(
        ctx,
        ctx.target,
        _ad(ctx, "Damage") + _ap(ctx, "APDamage"),
        kind="physical",
        label="camille_slice",
    )
    ctx.sim.apply_shield(
        ctx.source,
        ctx.number("Shield"),
        duration=ctx.number("ShieldDuration"),
        source_label="camille_shield",
    )


@register("ability_DA_18_Warwick")
def warwick(ctx) -> None:
    """Physical bite, AP-scaled healing, and another persistent AS increment."""
    lost = _damage(
        ctx, ctx.target, _ad(ctx, "Damage"), kind="physical", label="warwick_bite"
    )
    ctx.sim.heal(ctx.source, lost * _ap(ctx, "Heal"), source_label="warwick_heal")
    ctx.source.add_status(
        StatusEffect(
            "warwick_attack_speed",
            bonuses=StatBonuses({"attack_speed_pct": ctx.number("AttackSpeedBuff")}),
        )
    )


@register("ability_DA_18_Soraka")
def soraka(ctx) -> None:
    """Previously struck targets receive a fixed number of additional stars."""
    target = ctx.target
    if target is None or not target.alive:
        return
    previously_hit = target.mark_count("soraka_star", ctx.source.uid) > 0
    _damage(ctx, target, _ap(ctx, "Damage"), label="soraka_star")
    if previously_hit:
        for _ in range(int(ctx.number("NumAdditionalStars"))):
            _damage(
                ctx, target, _ap(ctx, "SecondaryDamage"), label="soraka_additional_star"
            )
    else:
        target.add_mark("soraka_star", ctx.source.uid)


def _combat_state(ctx) -> dict:
    """Timers belong to this fight, even when owned units persist between rounds."""
    return ctx.sim.__dict__.setdefault("_set18_ability_state", {})


def _refresh_status(source, status: StatusEffect) -> None:
    """Refresh one ability's own buff without removing other sources."""
    source.status_effects = [
        s for s in source.status_effects if s.source != status.source
    ]
    source.add_status(status)  # Invalidates derived stats after both changes.


@register("ability_DA_18_Alistar")
def alistar(ctx) -> None:
    """Self-heal, cleanse disables, heal the weakest other allies, then bash."""
    source = ctx.source
    ctx.sim.heal(
        source,
        _ap(ctx, "Heal") + _hp(ctx, "SelfHealHealthRatio"),
        source_label="alistar_self_heal",
    )
    # A disable can share a status with a stat bonus or wound. Clear only the
    # disable flags, retaining the rest of that status and its remaining time.
    source.status_effects = [
        replace(s, stun=False, root=False, disarm=False)
        if s.stun or s.root or s.disarm
        else s
        for s in source.status_effects
    ]
    allies = sorted(
        ctx.sim.allies_of(source, include_self=False),
        key=lambda ally: (ally.health_fraction, ally.uid),
    )
    for ally in allies[: int(ctx.number("NumHealTargets"))]:
        ctx.sim.heal(ally, _ap(ctx, "AllyHeal"), source_label="alistar_ally_heal")
    _damage(ctx, ctx.target, _ap(ctx, "Damage"), label="alistar_slam")
    if ctx.target is not None:
        ctx.sim.apply_stun(
            ctx.target, ctx.number("StunDuration"), source_label="alistar_stun"
        )


@dataclass
class _ResistanceDecay:
    started: float
    duration: float
    amount: float
    status: StatusEffect


@register("ability_DA_18_Leona", EffectTrigger.ON_COMBAT_START)
def leona_start(ctx) -> None:
    """Snapshot the starting bonus after normal item and trait setup."""
    duration = ctx.number("DecayDuration")
    if duration <= 0:
        return
    amount = _ap(ctx, "DecayingResists")
    status = StatusEffect(
        "leona_decaying_resists",
        remaining=duration,
        bonuses=StatBonuses({"armor": amount, "magic_resist": amount}),
    )
    _refresh_status(ctx.source, status)
    _combat_state(ctx)[("leona", ctx.source.uid)] = _ResistanceDecay(
        ctx.sim.t, duration, amount, status
    )


@register("ability_DA_18_Leona", EffectTrigger.PERIODIC)
def leona_decay(ctx) -> None:
    states = _combat_state(ctx)
    key = ("leona", ctx.source.uid)
    decay = states.get(key)
    if decay is None:
        return
    remaining = max(0.0, 1.0 - (ctx.sim.t - decay.started) / decay.duration)
    if remaining <= 0 or not any(s is decay.status for s in ctx.source.status_effects):
        ctx.source.status_effects = [
            s for s in ctx.source.status_effects if s is not decay.status
        ]
        ctx.source._invalidate()
        del states[key]
        return
    amount = decay.amount * remaining
    decay.status.bonuses = StatBonuses({"armor": amount, "magic_resist": amount})
    ctx.source._invalidate()


@register("ability_DA_18_Leona")
def leona(ctx) -> None:
    # Damage is a fractional armor ratio, not AD percent or an AP magnitude.
    _damage(
        ctx,
        ctx.target,
        ctx.source.derived_stats().armor * ctx.number("Damage"),
        label="leona_bash",
    )
    if ctx.target is not None:
        ctx.sim.apply_stun(
            ctx.target, ctx.number("StunDuration"), source_label="leona_stun"
        )


@dataclass
class _HealingOverTime:
    started: float
    duration: float
    total: float
    paid_elapsed: float = 0.0


@register("ability_DA_18_Hecarim")
def hecarim(ctx) -> None:
    """Refresh flat resists, begin one heal stream, and strike nearest enemies."""
    duration = ctx.number("Duration")
    resists = ctx.number("Resists")
    _refresh_status(
        ctx.source,
        StatusEffect(
            "hecarim_resists",
            remaining=duration,
            bonuses=StatBonuses({"armor": resists, "magic_resist": resists}),
        ),
    )
    if duration > 0:
        _combat_state(ctx).setdefault(("hecarim", ctx.source.uid), []).append(
            _HealingOverTime(ctx.sim.t, duration, _ap(ctx, "Heal"))
        )
    enemies = sorted(
        ctx.sim.targetable_enemies_of(ctx.source),
        key=lambda enemy: (distance(ctx.source.position, enemy.position), enemy.uid),
    )
    for enemy in enemies[: int(ctx.number("NumEnemies"))]:
        _damage(ctx, enemy, _ap(ctx, "Damage"), label="hecarim_rider")
        ctx.sim.apply_stun(
            enemy, ctx.number("StunDuration"), source_label="hecarim_stun"
        )


@register("ability_DA_18_Hecarim", EffectTrigger.PERIODIC)
def hecarim_heal(ctx) -> None:
    _pay_healing_streams(ctx, ("hecarim", ctx.source.uid), "hecarim_heal")


def _pay_healing_streams(ctx, key, label) -> None:
    """Pay only new elapsed time; expiry must not discard a final fraction."""
    states = _combat_state(ctx)
    pending = []
    for stream in states.get(key, ()):
        elapsed = min(stream.duration, max(0.0, ctx.sim.t - stream.started))
        due = elapsed - stream.paid_elapsed
        if due > 0:
            ctx.sim.heal(
                ctx.source, stream.total * due / stream.duration, source_label=label
            )
            stream.paid_elapsed = elapsed
        # Timers are separate from StatusEffect: expiry happens before this
        # dispatch and must not discard the final fraction of the healing.
        if elapsed < stream.duration:
            pending.append(stream)
    if pending:
        states[key] = pending
    else:
        states.pop(key, None)


@register("ability_DA_Vi18", EffectTrigger.ON_ATTACK)
def vi_attack_heal(ctx) -> None:
    ctx.sim.heal(ctx.source, _hp(ctx, "PassiveHeal"), source_label="vi_passive_heal")


@register("ability_DA_Vi18")
def vi(ctx) -> None:
    ctx.sim.heal(ctx.source, _ap(ctx, "Heal"), source_label="vi_active_heal")
    _refresh_status(
        ctx.source,
        StatusEffect(
            "vi_buff",
            remaining=ctx.number("SpellDuration"),
            cc_immune=True,
            bonuses=StatBonuses(
                {
                    "attack_speed_pct": ctx.number("BonusAttackSpeed"),
                    "durability": ctx.number("SpellDurability"),
                }
            ),
        ),
    )


@register("ability_DA_18_Diana")
def diana(ctx) -> None:
    """A flat timed shield and an immediate, evenly cycled orb volley."""
    ctx.sim.apply_shield(
        ctx.source,
        ctx.number("Shield"),
        duration=ctx.number("ShieldDuration"),
        source_label="diana_shield",
    )
    origin = ctx.source.position
    if origin is None:
        return
    radius = ctx.number("OrbRangeHexes")
    targets = deque(
        sorted(
            (
                enemy
                for enemy in ctx.sim.targetable_enemies_of(ctx.source)
                if enemy.position is not None
                and distance(origin, enemy.position) <= radius
            ),
            key=lambda enemy: (distance(origin, enemy.position), enemy.uid),
        )
    )
    amount = _ap(ctx, "Damage")
    remaining = int(ctx.number("NumOrbs"))
    while targets and remaining > 0:
        target = targets.popleft()
        # Reactive effects can make queued targets ineligible between hits.
        # Skipping one must not spend an orb or shift the remaining order.
        if not target.alive or target.is_untargetable:
            continue
        _damage(ctx, target, amount, label="diana_orb")
        remaining -= 1
        if target.alive and not target.is_untargetable:
            targets.append(target)


@register("ability_DA_18_Ahri")
def ahri(ctx) -> None:
    """Choose a ground center by enemy count, then resolve radial magic damage."""
    origin = ctx.source.position
    if origin is None:
        return
    enemies = [
        enemy
        for enemy in ctx.sim.targetable_enemies_of(ctx.source)
        if enemy.position is not None
    ]
    if not enemies:
        return
    aim_range = ctx.number("AbilityCenterHexRange")
    radius = ctx.number("HexRadius")
    centers = [
        hex_ for hex_ in ctx.sim.board.hexes if distance(origin, hex_) <= aim_range
    ]
    if not centers:
        return
    center = min(
        centers,
        key=lambda hex_: (
            -sum(distance(hex_, enemy.position) <= radius for enemy in enemies),
            distance(origin, hex_),
            hex_.q,
            hex_.r,
        ),
    )
    amount = _ap(ctx, "Damage")
    falloff = ctx.number("HexPercentDamageFalloffTooltip")
    for enemy in ctx.sim.units_within(center, radius, team=1 - ctx.source.team):
        fraction = max(0.0, 1.0 - falloff * distance(center, enemy.position))
        _damage(ctx, enemy, amount * fraction, label="ahri_bomb")


@register("ability_DA_18_Cassiopeia")
def cassiopeia(ctx) -> None:
    """Stack poison on the primary and spread to one currently unpoisoned foe."""
    from engine.combat import DamageType

    target = ctx.target
    if (
        target is None
        or not target.alive
        or target.is_untargetable
        or target.position is None
    ):
        return
    label = "cassiopeia_poison"
    candidates = [
        enemy
        for enemy in ctx.sim.targetable_enemies_of(ctx.source)
        if enemy.uid != target.uid
        and enemy.position is not None
        and not ctx.sim.has_damage_over_time(enemy, label)
    ]
    selected = [target]
    if candidates:
        selected.append(
            min(
                candidates,
                key=lambda enemy: (
                    distance(target.position, enemy.position),
                    enemy.uid,
                ),
            )
        )
    total = _ap(ctx, "Damage")
    duration = ctx.number("Duration")
    for enemy in selected:
        ctx.sim.apply_damage_over_time(
            ctx.source, enemy, total, duration, DamageType.MAGIC, source_label=label
        )


@register("ability_DA_18_Ivern")
def ivern(ctx) -> None:
    """Shield chosen allies, grant their buffs, then blast each chosen center."""
    source = ctx.source
    origin = source.position
    if origin is None:
        return
    recipients = sorted(
        (ally for ally in ctx.sim.allies_of(source) if ally.position is not None),
        key=lambda ally: (
            ally.health_fraction,
            distance(origin, ally.position),
            ally.uid,
        ),
    )[: int(ctx.number("NumAlliesToShield"))]
    centers = [ally.position for ally in recipients]
    stats = source.derived_stats()
    shield = (
        ctx.number("ShieldAmount")
        * stats.ability_power_multiplier
        * (1 + stats.damage_amp)
    )
    damage = ctx.number("Damage") * stats.ability_power_multiplier
    precision = source.has_precision
    duration = ctx.number("ShieldDuration")
    state = _combat_state(ctx)
    key = ("ivern", source.uid)
    state[key] = state.get(key, 0) + 1
    empowered = state[key] >= ctx.number("CastThreshold")
    for ally in recipients:
        amount = shield
        if (
            precision
            and stats.crit_chance > 0
            and ctx.sim.rng.random() < stats.crit_chance
        ):
            amount *= stats.crit_damage
        ctx.sim.apply_shield(
            ally, amount, duration=duration, source_label="ivern_shield"
        )
        _refresh_status(
            ally,
            StatusEffect(
                f"ivern_amp:{source.uid}",
                remaining=duration,
                bonuses=StatBonuses({"damage_amp": ctx.number("DamageAmp")}),
            ),
        )
        if empowered:
            ally.add_status(
                StatusEffect(
                    f"ivern_attack_speed:{source.uid}",
                    bonuses=StatBonuses(
                        {"attack_speed_pct": ctx.number("AttackSpeed")}
                    ),
                )
            )
    # All shield snapshots precede the grants above. All blasts follow them,
    # so selecting the caster changes live damage amp consistently (161.23).
    for center in centers:
        for enemy in ctx.sim.units_within(center, 1, team=1 - source.team):
            _damage(ctx, enemy, damage, label="ivern_blast")


@register("ability_DA_18_Sivir")
def sivir(ctx) -> None:
    """Resolve a mixed-damage blade with a fixed-fraction, kill-extended chain."""
    target = ctx.target
    if (
        target is None
        or not target.alive
        or target.is_untargetable
        or target.position is None
    ):
        return
    base = _ad(ctx, "Damage") + _ap(ctx, "APDamage")
    bounce_damage = base * ctx.number("BounceDamage")
    remaining = int(ctx.number("NumBounces"))
    bonus = int(ctx.number("BonusKillBounces"))
    amount, label = base, "sivir_initial"
    while ctx.source.alive:
        impact = target.position
        before = target.current_hp
        lost = _damage(ctx, target, amount, kind="physical", label=label)
        # HP loss belongs to this hit, whereas later proc damage may also
        # kill during deal_damage. Keep those attribution cases apart (161.23).
        if lost >= before and not target.alive:
            remaining += bonus
        if remaining <= 0 or not ctx.source.alive:
            break
        candidates = [
            enemy
            for enemy in ctx.sim.targetable_enemies_of(ctx.source)
            if enemy.uid != target.uid and enemy.position is not None
        ]
        if not candidates:
            break
        target = min(
            candidates, key=lambda enemy: (distance(impact, enemy.position), enemy.uid)
        )
        remaining -= 1
        amount, label = bounce_damage, "sivir_bounce"


@dataclass
class _XayahAttacks:
    remaining: int
    status: StatusEffect


@register("ability_DA_18_Xayah")
def xayah(ctx) -> None:
    """Refresh the attack budget and its accompanying speed buff."""
    status = StatusEffect(
        "xayah_attack_speed",
        bonuses=StatBonuses({"attack_speed_pct": ctx.number("AttackSpeed")}),
    )
    _refresh_status(ctx.source, status)
    _combat_state(ctx)[("xayah", ctx.source.uid)] = _XayahAttacks(
        int(ctx.number("NumAttacks")), status
    )


@register("ability_DA_18_Xayah", EffectTrigger.ON_ATTACK_PREPARE)
def xayah_attack(ctx):
    """Consume at launch; each feather retains its own damage/armor snapshots."""
    from engine.combat import AttackPayload, DamageType

    states = _combat_state(ctx)
    key = ("xayah", ctx.source.uid)
    state = states.get(key)
    if state is None or state.remaining <= 0:
        return None
    damage, reduction = _ad(ctx, "Damage"), _ap(ctx, "ArmorReduction")
    state.remaining -= 1
    if state.remaining == 0:
        ctx.source.status_effects = [
            status for status in ctx.source.status_effects if status is not state.status
        ]
        ctx.source._invalidate()
        del states[key]

    def reduce_armor(impact):
        impact.target.add_status(
            StatusEffect(
                "xayah_armor_reduction", bonuses=StatBonuses({"armor": -reduction})
            )
        )

    return AttackPayload(damage, DamageType.PHYSICAL, "xayah_feather", reduce_armor)


@register("ability_DA_18_Caitlyn", EffectTrigger.ON_ATTACK_PREPARE)
def caitlyn_attack(ctx):
    """An ordinal launch replaces the whole auto with one mixed physical hit."""
    from engine.combat import AttackPayload, DamageType

    count = ctx.source.bump_counter("caitlyn_headshot")
    if count % int(ctx.number("HeadshotAttackCount")):
        return None
    return AttackPayload(
        _ad(ctx, "Damage") + _ap(ctx, "APDamage"),
        DamageType.PHYSICAL,
        "caitlyn_headshot",
    )


@register("ability_DA_18_Shen")
def shen(ctx) -> None:
    """Shield two recipients and give each an independent attack budget."""
    from engine.combat import DamageType

    source = ctx.source
    if not source.alive or source.position is None:
        return
    allies = sorted(
        (
            ally
            for ally in ctx.sim.allies_of(source, include_self=False)
            if ally.position is not None and ally.health_fraction < 1
        ),
        key=lambda ally: (
            distance(source.position, ally.position),
            ally.health_fraction,
            ally.uid,
        ),
    )
    # All magnitudes use the granting Shen's AP at cast time (161.25).
    self_shield, ally_shield = _ap(ctx, "SelfShield"), _ap(ctx, "AllyShield")
    damage = _ap(ctx, "Damage")
    duration = ctx.number("MagicShieldDuration")
    count = int(ctx.number("NumAttacksBuff"))
    bonuses = StatBonuses({"attack_speed_pct": ctx.number("AttackSpeedBuff")})
    recipients = [(source, self_shield, "shen_self_shield")]
    if allies:
        recipients.append((allies[0], ally_shield, "shen_ally_shield"))

    def prepare_hit(launch):
        amount, critical = damage, False
        stats = launch.source.derived_stats()
        if (
            launch.source.has_precision
            and stats.crit_chance > 0
            and launch.sim.rng.random() < stats.crit_chance
        ):
            amount *= stats.crit_damage
            critical = True

        def impact(hit):
            hit.sim.deal_damage(
                hit.source,
                hit.target,
                amount,
                DamageType.MAGIC,
                source_label="shen_attack_bonus",
                is_crit=critical,
                can_crit=False,
            )

        return impact

    for recipient, shield, label in recipients:
        ctx.sim.apply_shield(recipient, shield, duration=duration, source_label=label)
        ctx.sim.grant_attacks(
            recipient,
            key=f"shen_attacks:{source.uid}",
            count=count,
            bonuses=bonuses,
            prepare_hit=prepare_hit,
        )


@dataclass
class _EliseForm:
    decay_status: StatusEffect | None = None
    started: float = 0.0
    duration: float = 0.0
    amount: float = 0.0


@register("ability_DA_18_Elise")
def elise(ctx) -> None:
    """Transform once, then refresh only the subsequent-cast speed decay."""
    source = ctx.source
    if not source.alive:
        return
    states = _combat_state(ctx)
    key = ("elise", source.uid)
    state = states.get(key)
    if state is None:
        before = source.derived_stats().max_health
        source.add_status(
            StatusEffect(
                "elise_spider_form",
                bonuses=StatBonuses({"health": ctx.number("SpiderHealth")}),
            )
        )
        after = source.derived_stats().max_health
        # Preserve missing HP; this form transition is not a heal (161.26).
        source.current_hp = min(after, source.current_hp + after - before)
        states[key] = _EliseForm()
        return

    source.status_effects = [
        s for s in source.status_effects if s is not state.decay_status
    ]
    source._invalidate()
    state.decay_status = None
    duration = ctx.number("ASBuffDuration")
    if duration <= 0:
        return
    amount = ctx.number("DecayingAS")
    status = StatusEffect(
        "elise_decaying_as",
        remaining=duration,
        bonuses=StatBonuses({"attack_speed_pct": amount}),
    )
    source.add_status(status)
    state.decay_status = status
    state.started, state.duration, state.amount = ctx.sim.t, duration, amount


@register("ability_DA_18_Elise", EffectTrigger.PERIODIC)
def elise_decay(ctx) -> None:
    state = _combat_state(ctx).get(("elise", ctx.source.uid))
    if state is None or state.decay_status is None:
        return
    fraction = max(0.0, 1.0 - (ctx.sim.t - state.started) / state.duration)
    if fraction <= 0 or not any(
        s is state.decay_status for s in ctx.source.status_effects
    ):
        ctx.source.status_effects = [
            s for s in ctx.source.status_effects if s is not state.decay_status
        ]
        ctx.source._invalidate()
        state.decay_status = None
        return
    state.decay_status.bonuses = StatBonuses(
        {"attack_speed_pct": state.amount * fraction}
    )
    ctx.source._invalidate()


@register("ability_DA_18_Elise", EffectTrigger.ON_ATTACK_PREPARE)
def elise_attack(ctx):
    """Snapshot additive spider damage and healing for this connected attack."""
    from engine.combat import AttackPayload, DamageType

    if not ctx.source.alive or ("elise", ctx.source.uid) not in _combat_state(ctx):
        return None
    stats = ctx.source.derived_stats()
    damage, healing = _ap(ctx, "Damage"), _ap(ctx, "Heal")
    critical = False
    if (
        ctx.source.has_precision
        and stats.crit_chance > 0
        and ctx.sim.rng.random() < stats.crit_chance
    ):
        damage *= stats.crit_damage
        critical = True

    def impact(hit):
        if hit.target.alive:
            hit.sim.deal_damage(
                hit.source,
                hit.target,
                damage,
                DamageType.MAGIC,
                source_label="elise_spider_bonus",
                is_crit=critical,
                can_crit=False,
            )
        hit.sim.heal(hit.source, healing, source_label="elise_spider_heal")

    return AttackPayload(
        stats.attack_damage,
        DamageType.PHYSICAL,
        on_hit=impact,
        is_replacement=False,
        on_hit_requires_living_target=False,
    )


@register("ability_DA_Fiddlesticks18")
def fiddlesticks(ctx) -> None:
    """Reduce selected resists, then start independent damage and heal streams."""
    from engine.combat import DamageType

    source = ctx.source
    if not source.alive or source.position is None:
        return
    selected = sorted(
        (
            enemy
            for enemy in ctx.sim.targetable_enemies_of(source)
            if enemy.position is not None
        ),
        key=lambda enemy: (distance(source.position, enemy.position), enemy.uid),
    )[: max(0, int(ctx.number("NumTargets")))]
    if not selected:
        return
    damage, healing = _ap(ctx, "Damage"), _ap(ctx, "Heal")
    duration, reduction = ctx.number("CastDuration"), ctx.number("MRReduction")
    states = _combat_state(ctx)
    for enemy in selected:
        key = ("fiddlesticks_mr", source.uid, enemy.uid)
        old = states.get(key)
        enemy.status_effects = [
            status for status in enemy.status_effects if status is not old
        ]
        status = StatusEffect(
            f"fiddlesticks_mr:{source.uid}",
            bonuses=StatBonuses({"magic_resist": -reduction}),
        )
        enemy.add_status(status)
        states[key] = status
    if duration <= 0:
        return
    states.setdefault(("fiddlesticks", source.uid), []).append(
        _HealingOverTime(ctx.sim.t, duration, healing)
    )
    for enemy in selected:
        ctx.sim.apply_damage_over_time(
            source,
            enemy,
            damage,
            duration,
            DamageType.MAGIC,
            source_label="fiddlesticks_drain",
        )


@register("ability_DA_Fiddlesticks18", EffectTrigger.PERIODIC)
def fiddlesticks_heal(ctx) -> None:
    _pay_healing_streams(ctx, ("fiddlesticks", ctx.source.uid), "fiddlesticks_heal")


@register("ability_DA_18_KhaZix")
def khazix(ctx) -> None:
    """Immediate targeted leap with the explicit landing/refund model (161.28)."""
    from engine.combat import EventKind

    source = ctx.source
    if not source.alive or source.position is None:
        return
    origin = source.position
    reach = max(0, int(ctx.number("LeapRangeHexes")))
    candidates = sorted(
        (
            enemy
            for enemy in ctx.sim.targetable_enemies_of(source)
            if enemy.position is not None and distance(origin, enemy.position) <= reach
        ),
        key=lambda enemy: (-distance(origin, enemy.position), enemy.uid),
    )
    if not candidates:
        return
    victim = candidates[0]
    isolated = not any(
        ally.uid != victim.uid
        and ally.position is not None
        and distance(victim.position, ally.position) <= 1
        for ally in ctx.sim.allies_of(victim)
    )
    damage = _ap(ctx, "IsolatedDamage" if isolated else "Damage")
    source.target_uid = victim.uid
    if not source.is_rooted:
        taken = ctx.sim.occupied
        landings = [
            hex_
            for hex_ in ctx.sim.board.neighbors(victim.position)
            if distance(origin, hex_) <= reach and (hex_ not in taken or hex_ == origin)
        ]
        if landings:
            landing = min(
                landings, key=lambda hex_: (distance(origin, hex_), hex_.q, hex_.r)
            )
            if landing != origin:
                source.position = landing
                ctx.sim.log.add(
                    ctx.sim.t,
                    ctx.sim.tick_index,
                    EventKind.MOVE,
                    source,
                    to=str(landing),
                    via="khazix_leap",
                )
    _damage(ctx, victim, damage, label="khazix_leap")
    # A tooltip refund is distinct from ordinary mana gain: do not erase the
    # cast lock or multiply the fixed return by Invoker/emblem bonuses.
    refund = max(0.0, ctx.number("IsolateManaGrant"))
    if isolated and source.alive and refund > 0:
        source.current_mana += refund
        ctx.sim.log.add(
            ctx.sim.t,
            ctx.sim.tick_index,
            EventKind.MANA,
            source,
            amount=refund,
            total=source.current_mana,
            reason="khazix_isolation",
        )


@register("ability_DA_Karma18")
def karma(ctx) -> None:
    """Tether one UID, then resolve a live-center burst and Slow (161.29)."""
    from engine.combat import DamageType

    source, target = ctx.source, ctx.target
    if (
        not source.alive
        or source.position is None
        or target is None
        or not target.alive
        or target.is_untargetable
        or target.position is None
        or target.team == source.team
        or ctx.sim.by_uid.get(target.uid) is not target
    ):
        return
    duration = ctx.number("TetherDuration")
    if duration <= 0:
        return
    tether, burst = _ap(ctx, "Damage"), _ap(ctx, "BurstDamage")
    radius = max(0, int(ctx.number("AoEHexRange")))
    slow, slow_duration = ctx.number("SlowPercent"), ctx.number("SlowDuration")
    ctx.sim.apply_damage_over_time(
        source, target, tether, duration, DamageType.MAGIC, source_label="karma_tether"
    )

    def release() -> None:
        if target.position is None:
            return
        recipients = ctx.sim.units_within(target.position, radius, team=1 - source.team)
        for recipient in recipients:
            _damage(ctx, recipient, burst, label="karma_burst")
            if recipient.alive:
                ctx.sim.apply_slow(
                    recipient, slow, slow_duration, source_label="karma_slow"
                )

    ctx.sim.schedule_effect(duration, release)


# Batch modules register their hooks after shared Set 18 helpers are defined.
from engine import (  # noqa: E402
    native_kayle_integration as _native_kayle_integration,  # noqa: F401
)
from engine import (  # noqa: E402
    native_teemo_integration as _native_teemo_integration,  # noqa: E402,F401
)
from engine import set18_active_leaves as _set18_active_leaves  # noqa: E402,F401
from engine import set18_alpha_abilities as _set18_alpha_abilities  # noqa: E402,F401
from engine import set18_alpha_reactions as _set18_alpha_reactions  # noqa: E402,F401
from engine import set18_alune_yi as _set18_alune_yi  # noqa: E402,F401
from engine import set18_aphelios as _set18_aphelios  # noqa: E402,F401
from engine import set18_azir_zyra as _set18_azir_zyra  # noqa: E402,F401
from engine import set18_bramble_native as _set18_bramble_native  # noqa: E402,F401
from engine import set18_burn_leap as _set18_burn_leap  # noqa: E402,F401
from engine import set18_channel_green as _set18_channel_green  # noqa: E402,F401
from engine import set18_charge_batch as _set18_charge_batch  # noqa: E402,F401
from engine import (  # noqa: E402
    set18_child_integration as _set18_child_integration,  # noqa: E402,F401
)
from engine import set18_coven as _set18_coven  # noqa: E402,F401
from engine import set18_elder_bramble as _set18_elder_bramble  # noqa: E402,F401
from engine import set18_elderwood as _set18_elderwood  # noqa: E402
from engine import set18_geometry_batch as _set18_geometry_batch  # noqa: E402,F401
from engine import set18_gnar as _set18_gnar  # noqa: E402,F401
from engine import set18_greenfather as _set18_greenfather  # noqa: E402
from engine import set18_gromp as _set18_gromp  # noqa: E402,F401
from engine import (  # noqa: E402
    set18_instant_abilities as _set18_instant_abilities,  # noqa: E402,F401
)
from engine import set18_kayle as _set18_kayle  # noqa: E402,F401
from engine import set18_leblanc as _set18_leblanc  # noqa: E402,F401
from engine import set18_maokai as _set18_maokai  # noqa: E402,F401
from engine import set18_morgana as _set18_morgana  # noqa: E402,F401
from engine import set18_nidalee as _set18_nidalee  # noqa: E402,F401
from engine import set18_primal as _set18_primal  # noqa: E402
from engine import set18_pve as _set18_pve  # noqa: E402,F401
from engine import (  # noqa: E402
    set18_reactive_abilities as _set18_reactive_abilities,  # noqa: E402,F401
)
from engine import set18_sentinel_yorick as _set18_sentinel_yorick  # noqa: E402,F401
from engine import set18_shield_release as _set18_shield_release  # noqa: E402,F401
from engine import set18_storm_axes as _set18_storm_axes  # noqa: E402,F401
from engine import set18_support_batch as _set18_support_batch  # noqa: E402,F401
from engine import set18_taric as _set18_taric  # noqa: E402,F401
from engine import set18_veigar as _set18_veigar  # noqa: E402,F401

_set18_primal.register()  # explicit registration (doc 99 entry 161.83)
_set18_elderwood.register()  # explicit registration (doc 99 entry 161.86)
_set18_greenfather.register()  # explicit registration (doc 99 entry 161.87)
