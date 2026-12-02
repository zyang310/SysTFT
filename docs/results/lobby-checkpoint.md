# The 4-1 carry checkpoint in an eight-agent lobby

We attempted **13** lobbies. **11** completed and **2** failed. The mean within-lobby placement difference was **+0.18** (K-full minus K-no-checkpoint, 95% percentile bootstrap interval **−0.82 to +1.18**). K-full led in five lobbies and trailed in six. There were no ties.

The checkpoint changed the planned carry on time in all six instances where it fired, and K-full more often fielded a 2-star planned carry at 4-5. The placement interval includes zero and allows both a benefit and a cost. The three-place improvement seen in the five-seed dev pilot remains unconfirmed in these lobbies.

Each lobby contributes one difference. Its eight placements always sum to 36, and the seats compete for the same champions. Negative differences favor the checkpoint. The interval resamples lobbies 10,000 times. With about ten lobbies, only a large effect relative to between-lobby variation is likely to give an interval that excludes zero. This contrast applies to the fixed four-and-four opponent mix with one simulator snapshot and model pair.

[D-84 protocol](../dev2/decisions.md#d-84-isolate-the-4-1-carry-checkpoint-in-eight-agent-lobbies) · [Raw runs](https://github.com/zyang310/SysTFT/tree/main/runs/lobby-checkpoint) · [Per-seat data](lobby-checkpoint.json)

## Lobbies

| Seed | Seat order | Status | Placement by seat | K-full − control | Wall min | Jev | Sol |
|---:|---|---|---|---:|---:|---:|---:|
| 200000 | KNKNKNKN | ok | 4, 2, 1, 5, 8, 7, 6, 3 | +0.50 | 15.28 | $0.4864 | $1.9840 |
| 200001 | NKNKNKNK | ok | 2, 5, 3, 8, 1, 6, 7, 4 | +2.50 | 19.23 | $0.4664 | $1.7206 |
| 200002 | KNKNKNKN | ok | 8, 3, 5, 2, 7, 4, 1, 6 | +1.50 | 16.38 | $0.4882 | $1.6085 |
| 200003 | NKNKNKNK | failed | 8, 5, 7, 1, 4, 3, —, 6 | — | 15.05 | $0.4494 | $1.5187 |
| 200004 | KNKNKNKN | ok | 1, 4, 2, 6, 3, 7, 8, 5 | -2.00 | 17.38 | $0.5355 | $1.5661 |
| 200005 | NKNKNKNK | ok | 3, 4, 5, 8, 6, 1, 7, 2 | -1.50 | 15.39 | $0.4791 | $1.6235 |
| 200006 | KNKNKNKN | ok | 6, 1, 8, 3, 2, 5, 7, 4 | +2.50 | 13.26 | $0.4599 | $1.4771 |
| 200007 | NKNKNKNK | ok | 8, 4, 2, 5, 3, 6, 1, 7 | +2.00 | 15.89 | $0.5454 | $1.5076 |
| 200008 | KNKNKNKN | ok | 1, 8, 2, 5, 6, 3, 4, 7 | -2.50 | 13.95 | $0.4448 | $1.5901 |
| 200009 | NKNKNKNK | failed | 3, 1, 7, 4, 8, 6, —, 5 | — | 15.45 | $0.5562 | $1.9627 |
| 200010 | KNKNKNKN | ok | 2, 1, 7, 5, 4, 8, 3, 6 | -1.00 | 15.19 | $0.5322 | $1.7264 |
| 200011 | NKNKNKNK | ok | 2, 5, 1, 7, 6, 3, 8, 4 | +0.50 | 15.22 | $0.5887 | $1.7421 |
| 200012 | KNKNKNKN | ok | 5, 8, 4, 6, 7, 3, 1, 2 | -0.50 | 14.42 | $0.4474 | $1.8074 |

The pilot's trace-derived Jev cost was $0.4864. That set an initial budget of 12 more lobbies. Each subsequent launch reserved the highest observed cost. The pilot finished with eight valid placements and no control triggers.

Seeds 200003 and 200009 hit the known native artifact inventory error. Both used the odd seat rotation, leaving seven even and four odd rotations in the placement analysis. The failed attempts remain in the archive and count toward spending. [BUGS #7](https://github.com/zyang310/SysTFT/blob/main/BUGS.md#7-engine-crash-native-artifact-inventory-not-a-bijection)

The study paused between lobbies after seed 200010 and resumed from the same trace ledger at seed 200011.

## Mechanism and timing

Measures use seats in completed lobbies. Round snapshots for HP and level come from the end of the named round. The carry-hit denominator requires a named plan carry and a 4-5 board observation without elimination clearing the board. A persistent carry is the same listed unit at 4-1 and 4-5, below two stars across board and bench at both checkpoints. The denominator requires named carries and nonempty boards at both checkpoints.

| Measure | K-full | K-no-checkpoint |
|---|---:|---:|
| Seats | 44 | 44 |
| Mean placement | 4.59 | 4.41 |
| Checkpoint triggers | 6 | 0 |
| On-time carry changes after checkpoint | 6 | 0 |
| On-time carry changes on any 4-1 stage plan | 14 | 9 |
| 2-star or better planned carry at 4-5 | 38/41 | 31/40 |
| Persistent unupgraded listed carry | 1/41 | 4/40 |
| Mean HP at 4-2 (seats observed) | 52.50 (44) | 53.25 (44) |
| Mean level at 4-2 (seats observed) | 7.68 (44) | 7.64 (44) |
| Mean level at 4-5 (seats observed) | 7.86 (43) | 7.81 (42) |
| Written plans that missed the target | 81/463 | 69/449 |
| Seat-rounds held twice or more | 74/441 | 71/429 |
| Repeated holds with #23's queued same-round replan | 58/441 | 49/429 |
| Summed hold seconds | 7242.59 | 6951.80 |
| Mean hold seconds per seat | 164.60 | 158.00 |

The control recorded 0 checkpoint triggers across 52 trace-bearing seats, including failed attempts.

A written plan missed its target if it appeared in a later round or after the target's planning phase closed. The narrower #23 count requires the trace to show a same-round replan queued behind an earlier request for that round, as well as a repeated hold. Summed hold time is seat time and may run concurrently. [BUGS #23](https://github.com/zyang310/SysTFT/blob/main/BUGS.md#23-a-replan-raised-as-a-round-opens-queues-behind-that-rounds-plan-and-holds-the-round-a-second-time)

## Contesting at 4-1

For a seat with a named carry at the stage request, count other seats that named it in their own pre-request plan or fielded it on their opening 4-1 board. Count each peer once. A carry is contested if at least one peer meets either criterion. The placement contrast in each row averages within-lobby differences for lobbies with both arms in that row. The subgroup split is exploratory. Carry choices and contesting are observed during play, so the subgroup contrast can also reflect which carries and boards the seats brought into 4-1.

| 4-1 carry | K-full seats | Control seats | K-full mean peers | Control mean peers | K-full triggers | Lobbies with both arms | K-full − control | 95% CI |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| Contested | 25 | 24 | 1.88 | 1.79 | 5 | 10 | +0.54 | [-0.56, +1.62] |
| Uncontested | 19 | 20 | 0.00 | 0.00 | 1 | 8 | -1.18 | [-3.02, +0.90] |

Among the seven lobbies with both comparisons, the contested minus uncontested contrast was +2.24 places (95% interval +0.57 to +4.10). The estimated advantage was smaller on contested carries, opposite the predicted direction. The subgroup finding depends on which carries the seats chose and has only seven observations.

### Contested checkpoint trace

In seed 200002, K-full seat 2 replanned around Karma while seat 7 fielded Kog'Maw. Seat 2 fielded two 2-star Karmas at 4-5 and finished fifth. [Trace](https://github.com/zyang310/SysTFT/blob/main/runs/lobby-checkpoint/arm_lobby_checkpoint_even/200002/seat2/trace.jsonl) · [Ledger](https://github.com/zyang310/SysTFT/blob/main/runs/lobby-checkpoint/arm_lobby_checkpoint_even/200002/seat2/ledger.md)

```text
3-7 carry_pivot → 4-1
  At the 4-1 transition, Kog'Maw is only 1-star across the board and bench. Reassess the carry
  now. Prefer an upgraded carry you can field this round unless the current shop and resources
  give a credible immediate upgrade.
  Other seats planning Kog'Maw: []
  Other seats fielding Kog'Maw: [7]
4-1 plan v4 for 4-1 → carry Karma
```

## Tokens and cost

Usage covers all trace-bearing seats, including partial or failed attempts. Input totals include cached input and output totals include reasoning where reported. Costs use provider-reported amounts when available and the repository's configured token prices otherwise. Fallback records are counted separately from API attempts and carry no extra charge. A provider may bill calls that never returned traceable usage.

| Seats | Model | Traces | Input tokens | Output tokens | Tokens / seat | Total | Cost / seat | Non-success trace outcomes |
|---|---|---:|---:|---:|---:|---:|---:|---|
| k-full | Jev | 52 | 76,967,065 | 7,009,637 | 1,614,937 | $3.2326 | $0.0622 | fallback 2, timeout 2 |
| k-full | Sol | 52 | 8,094,129 | 550,050 | 166,234 | $10.9893 | $0.2113 | error 3, fallback 4, retry 1, timeout 30 |
| k-no-checkpoint | Jev | 52 | 77,310,625 | 6,927,327 | 1,619,961 | $3.2470 | $0.0624 | fallback 1, timeout 1 |
| k-no-checkpoint | Sol | 52 | 8,074,870 | 534,247 | 165,560 | $10.8453 | $0.2086 | error 5, fallback 1, timeout 23 |
| All | Jev | 104 | 154,277,690 | 13,936,964 | 1,617,449 | $6.4797 | $0.0623 | fallback 3, timeout 3 |
| All | Sol | 104 | 16,168,999 | 1,084,297 | 165,897 | $21.8346 | $0.2099 | error 8, fallback 5, retry 1, timeout 53 |

Combined trace-derived cost was $28.3143, or $0.2723 per seat. Jev stayed below the $7.00 cap. Neither provider reported a credit or rate limit.

Rebuild the JSON report from the archived traces with the following command.

```sh
uv run python scripts/analyze_lobby.py runs/lobby-checkpoint --output docs/results/lobby-checkpoint.json
```
