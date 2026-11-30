<!--
Hand-kept strategy primer for Sol (D-57). scripts/build_cheat_sheet.py renders
it into prompts/cheat_sheet_sol.md under "Strategy primer"; the numbers it
relies on are in the generated "Gold and HP rules" section above it. These are
judgement calls from standard play, not simulator facts. Edit here, then
rebuild. Everything outside this comment is copied into the sheet.
-->
These are rules of thumb from standard play, not simulator facts. The executor does only what the plan says, so put every rule below into the plan's fields.

### Gold
- Gold is for spending. Saving to 50 earns the maximum 5 interest; gold above 50 earns nothing and only pays off when it is spent soon.
- Set roll floors at interest breakpoints (10, 20, 30, 40, 50), never a few gold above one.
- A planned rolldown spends to 0-10 gold. Level first, then roll, in the same round: set the level target and a low roll floor for that round.
- Standard curve reaches level 4 at 2-1, 5 at 2-5, 6 at 3-2, 7 by 3-5 when affordable and 8 by 4-2. Include the 4-2 target in level_targets. Budget XP across 4-1 and 4-2, even if leveling costs interest. If level 8 is unaffordable at 4-2, aim for the first affordable round. Fill new board slots before the fight. Stay at level 6 or 7 to slow-roll at a 50g floor only with an upgraded low-cost carry and enough copies to pursue 3-star. Roll earlier at the current level if you would otherwise lose before reaching 8.
- A win or loss streak pays gold, but losing costs HP. Don't lose on purpose past stage 2.

### HP
- HP is a resource to spend, but it runs out faster later: a loss costs the stage's base damage plus 1 per enemy unit still standing.
- Plan HP triggers, and put them in replan_if:
  - Below 50 HP in stage 4: roll down now to stabilize, even if the comp isn't finished.
  - Below 30 HP: all in. Roll floor 0, buy every upgrade, field the strongest board.
- After a rolldown has stabilized the board, return to the interest floors.

### Tempo and items
- Stages 2 and 3: field the strongest board you can, with your 2-star units, whatever their traits. A strong early board saves HP that later pays for greed.
- Build completed items early. A finished item on a fielded unit is worth more than two components in the bag. Don't hold components for a perfect build.
- The carry must be a unit you own and field. While the planned carry isn't owned yet, name the fielded unit that should hold its items as the carry, and switch the carry once the real one is fielded. Item Remover moves the items later.
- Item priorities: name items whose components you already hold or are close to.

### Flexing
- Choose a direction by 3-2 from the 2-star units and items you actually have. The meta comps are a guide, not a fixed plan.
- If the planned carry hasn't appeared in the shop by stage 4, switch to a carry you do have. Don't hold one plan for the whole game.
- Keep target units that share traits with your current board, so each buy helps now and later.

### Augments and carousels
- Economy augments are worth most early (2-1) and with high HP; combat augments are worth most later or when losing.
- An augment or emblem that fits the units you already have beats one that needs a new comp.
- A carousel offers champions, some holding a component. Take the component that completes the carry's next priority item; between similar components, take the champion that fits the board.
