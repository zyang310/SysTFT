# Held-out planner sheet ablation

Paired on the first 25 fixed held-out seeds.
Lower placement is better. A negative difference favors the row's first condition.
Intervals use 10,000 percentile bootstrap resamples. Each contrast resamples paired seed differences.

Some games are missing or failed. Each contrast uses the available pairs.

| Condition | Finished | Mean placement (95% CI) | Top four | Fielded 2-star carry at 4-5 | Mean wall min | Total $ per game |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| K-FULL | 23/25 | 1.65 [1.09, 2.39] | 91% | 20/23 | 8.76 | 0.291 |
| K-NO-META | 25/25 | 1.88 [1.44, 2.40] | 96% | 24/25 | 8.56 | 0.288 |
| K-SIM-ONLY | 22/25 | 1.68 [1.18, 2.32] | 91% | 17/22 | 8.30 | 0.276 |
| K-NO-PRIMER | 22/25 | 2.77 [2.09, 3.55] | 82% | 14/22 | 8.28 | 0.261 |
| K-MIN | 24/25 | 2.29 [1.58, 3.08] | 79% | 17/24 | 8.38 | 0.274 |
| S2 | 21/25 | 4.10 [3.19, 5.00] | 57% | — | 5.24 | 0.000 |

## Paired placement differences

| Contrast | Seeds paired | Difference | 95% CI |
| --- | ---: | ---: | ---: |
| K-FULL - S2 | 20 | -2.35 | [-3.35, -1.40] |
| K-NO-META - K-FULL | 23 | 0.09 | [-0.57, 0.78] |
| K-NO-META - S2 | 21 | -2.19 | [-3.14, -1.29] |
| K-SIM-ONLY - K-FULL | 21 | -0.05 | [-0.67, 0.57] |
| K-SIM-ONLY - S2 | 19 | -2.63 | [-3.63, -1.68] |
| K-NO-PRIMER - K-FULL | 21 | 1.10 | [0.24, 2.00] |
| K-NO-PRIMER - S2 | 19 | -1.58 | [-2.37, -0.79] |
| K-MIN - K-FULL | 23 | 0.65 | [-0.30, 1.70] |
| K-MIN - S2 | 21 | -1.67 | [-2.86, -0.43] |
| K-SIM-ONLY - K-NO-META | 22 | -0.18 | [-0.86, 0.50] |
| K-NO-META - K-MIN | 24 | -0.46 | [-1.46, 0.50] |

## Model usage

Mean per finished game. Input includes cached input. Output includes reasoning tokens.

| Condition | Model | Mean input | Mean output | Mean cost |
| --- | --- | ---: | ---: | ---: |
| K-FULL | Jev | 1,733,265 | 162,598 | 0.073 |
| K-FULL | Sol | 165,638 | 10,731 | 0.218 |
| K-NO-META | Jev | 1,768,506 | 172,325 | 0.074 |
| K-NO-META | Sol | 130,823 | 10,777 | 0.213 |
| K-SIM-ONLY | Jev | 1,692,419 | 160,368 | 0.071 |
| K-SIM-ONLY | Sol | 137,115 | 10,158 | 0.205 |
| K-NO-PRIMER | Jev | 1,676,260 | 163,130 | 0.070 |
| K-NO-PRIMER | Sol | 135,035 | 9,401 | 0.191 |
| K-MIN | Jev | 1,802,636 | 181,758 | 0.076 |
| K-MIN | Sol | 111,185 | 10,129 | 0.198 |

## Planned comp distribution

- **K-FULL** — Other (Sivir) (5), Other (Karma) (3), Other (Varus) (3), Other (Xayah) (2), Other (Gromp) (1), Other (Lux) (1), Other (Pebbles) (1), Other (Morgana) (1), Other (Teemo) (1), Other (Ahri) (1), Other (Akali) (1), Other (Warwick) (1), Other (LeBlanc) (1), Other (Camille) (1)
- **K-NO-META** — Other (Karma) (3), Other (Xayah) (2), Other (Gromp) (2), Other (LeBlanc) (2), Other (Akali) (2), Other (Kog'Maw) (2), Other (Yunara) (1), Other (Fiddlesticks) (1), Other (Cassiopeia) (1), Other (Caitlyn) (1), Other (Pebbles) (1), Other (Varus) (1), Lunar Aphelios (1), Other (Nidalee) (1), Other (Diana) (1), Other (Sivir) (1), Other (Camille) (1), Other (Teemo) (1)
- **K-SIM-ONLY** — Lunar Aphelios (3), Other (Kayle) (2), Other (Karma) (2), Other (Varus) (2), Other (Sivir) (2), Other (Akali) (2), Other (Ahri) (1), Other (Gromp) (1), Other (Veigar) (1), Other (Ashe) (1), Brawler Rengar (1), Other (Yunara) (1), Other (Kha'Zix) (1), Other (Warwick) (1), Riftbeast Ahri (1)
- **K-NO-PRIMER** — Other (Sivir) (3), Other (Varus) (3), Brawler Rengar (3), Juggernaut Ashe (3), Rapidfire Mama Beak (2), Riftbeast Ahri (2), Other (Kayle) (1), Other (Karma) (1), Other (Cinderling) (1), Rapidfire Aphelios & Varus (1), Other (Xayah) (1), Other (Akali) (1)
- **K-MIN** — Other (Karma) (3), Other (Xayah) (3), Other (Yunara) (3), Riftbeast Ahri (3), Other (Ezreal) (2), Other (Cassiopeia) (2), Lunar Aphelios (2), Other (Akali) (2), Other (LeBlanc) (1), Other (Teemo) (1), Other (Camille) (1), Other (Varus) (1)

## Persistent unupgraded listed carries

Count games with a named carry and a board at both checkpoints. A game counts as persistent when the same listed carry remains in the plan and is below two stars across board and bench at both 4-1 and 4-5.

- **K-FULL** — 0 of 23 comparable games
- **K-NO-META** — 0 of 25 comparable games
- **K-SIM-ONLY** — 2 of 22 comparable games
- **K-NO-PRIMER** — 2 of 22 comparable games
- **K-MIN** — 3 of 24 comparable games

## Held-out trace example

K-full seed 100005 is the first completed seed with a changed carry after the checkpoint. At 3-7, the checkpoint reported a problem with Aphelios. Sol's plan used Xayah and was recorded at 4-1. At 4-5 the seat had 74 HP. Its final placement was 1.
