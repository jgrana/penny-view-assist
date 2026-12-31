# Chicken dance when a chicken timer rings (penny_cards.js 0.19.2)

When a finished timer has "chicken" in its name, the alarm card (`custom:penny-alarm`) shows Penny large, with a comb, a beak and
chicken legs, doing the chicken dance until the timer is stopped or snoozed: beak, wings, tail, claps, two seconds each. Every other
timer looks as before.

- The card looks for "chicken" in its `title`, which penny-ai's "timer done" automation builds from the timer's name.
- The dance is in the alarm card because its popup covers Penny Beacon, so Penny Beacon's own tricks would be hidden behind it.
- `CHICKEN_LEGS`, `CHICKEN_FACE` and `CHICKEN_CSS` in `penny_cards.js`. They are added to the drawing from
  `penny/whale/build_whale.py`, which is unchanged. Only transforms move.
