# Zones, training & progress, goals & achievements

The README has the short version, [Training](../README.md#training). This page has the
details.

- [Zones](#zones)
- [W′ balance and training numbers](#w-balance-and-training-numbers)
- [Training & progress (optional)](#training--progress-optional)
- [Goals & achievements](#goals--achievements)

## Zones

Rider tab → **Training zones**.

- **Power zones** are % of FTP. The default is Coggan's 7: Z1 up to 55 %, Z2 to 75 %, Z3 to
  90 %, Z4 to 105 %, Z5 to 120 %, Z6 to 150 %, Z7 above. Each number is the top of its zone (a
  value right on it belongs to the lower zone); 2 to 7 zones, each top higher than the one before.
- **Heart-rate zones** are % of your **max HR** (default 60 / 70 / 80 / 90 %) or of your
  **threshold HR** (LTHR, default Friel's 81 / 90 / 94 / 100 %): pick the basis and enter the
  number. With neither set there are no HR zones.
- Each zone has one colour everywhere: the zone chip next to W/kg in the ride screen's top bar, workout charts
  and the editor, and the power line of activity charts. The 7 colours were checked with a
  colour-vision-deficiency palette validator (neighbouring zones stay apart for protan, deutan
  and tritan vision) and every bar is labelled Z1…Z7, so colour is never the only cue.
- **Time in zone** (power, and heart rate when you wore a strap) is shown after each ride, in
  each ride's details under Activities, as a small bar in the Activities list and, with Training
  & progress on, week by week on the Progress tab. It is worked out once when the ride is saved,
  with the zones you had then; rides saved before this feature get theirs (with the FTP they
  were ridden at) the first time the Activities list is opened.

## W′ balance and training numbers

On by default; untick *Training numbers on the ride screen* in the Rider tab to hide them.

- **W′bal** (top bar): W′ is the work, in kJ, you can do above your critical power (CP) before
  you have to back off; W′bal is how much of it is left, as a % with a gauge that turns amber
  under half and red under a quarter. It uses the Skiba differential model: above CP it falls by
  the watts over CP every second; below CP it comes back at (CP − power) × (what is missing ÷ W′)
  per second, so it refills quickly when you are nearly empty and slowly near full. Under it:
  how long you can hold your current power before it runs out (above CP), or the **matches**
  you have burned: hard efforts that each used at least a quarter of W′. The next match counts
  once a tenth of W′ has come back, so one long effort is one match.
- **CP and W′**: Rider tab → *Critical power for W′bal* (0 = use FTP) and *W′* (default 20 kJ,
  3–50 kJ). With Training & progress on, the Progress tab shows the critical-power fit of your
  3–20 min bests when there is one, and *Use for W′bal* sets both.
- **TSS so far** (top bar), with IF and NP under it; hover for the variability index and, after
  20 minutes with a heart-rate strap, the Pw:HR drift.
- **After the ride** the summary and the activity view add the lowest W′bal, matches burned and
  the time with under a quarter of W′ left ("in the red"); the **variability index** (NP ÷
  average power: about 1.0 when steady, higher with surges); with heart rate, the **efficiency
  factor** (NP ÷ average HR, to compare between similar rides as aerobic fitness improves) and
  **Pw:HR decoupling** (how much power per heartbeat fell from the first half of the ride to the
  second: under 5 % on a steady endurance ride means the aerobic base held up). The ride chart
  draws W′bal in green, full at the top. Rides saved before this have none of these.

## Training & progress (optional)

Off by default: tick *Training & progress* in the Rider tab. While it is off nothing of it
shows and nothing extra is computed or stored.

- **Progress tab**: today's fitness (CTL, the 42-day weighted average of daily TSS), fatigue
  (ATL, 7 days) and form (TSB = fitness − fatigue going into the day), charted over 6 weeks,
  4 months or a year; your **power curve** (best average power for 1 s … 60 min, all-time and
  the last 6 weeks, in W or W/kg with each ride's own weight); and weekly totals (time,
  distance, TSS, climbing). Tap a chart for the values.
- **FTP from your rides**: 95 % of your best 20 min (when it was a hard effort, at least 88 %
  of your FTP), a critical-power fit of your 3–20 min bests, or an FTP test workout (ramp:
  75 % of the best minute; 20 min test: 95 %), from the last 6 weeks. The Progress tab shows the
  estimate, how it was made and the rides it came from; *Use* sets your FTP (kept in an FTP
  history), *Ignore* hides it until the estimate changes. FTP never changes by itself, and
  ordinary rides only ever suggest raising it (an ERG sweet-spot session holds 90 % on purpose);
  a test may lower it.
- **Training plans**: *FTP builder* (6 weeks), *Base* (8 weeks), *Climbing* (6 weeks) and *Mountain event* (12 weeks), built
  from the workout library and generated workouts. Pick one and 2–6 rides a week; the plan puts
  the sessions on a calendar (hard days apart) and *Today's workout* appears on the Workouts
  tab, ridden with one click on the selected route. It adapts:
  - a plan workout ridden (or another ride that day with ≥ 60 % of its TSS) is *done*; a day
    that passes without one is *missed*; a finished week with half or more missed is repeated
    (at most twice) and the rest of the plan moves back;
  - after a plan ride, *How hard was it?*: *Easy* raises the next workouts' intensity 3 %,
    *Hard* lowers it 3 % (85–110 %); two *Hard* in a row also turn the next hard session into
    an endurance ride;
  - targets are in % of FTP, so accepting a new FTP rescales them; an intensity above 100 %
    is folded into the new FTP rather than counted twice;
  - *Mountain event* is for a long day in the mountains (a gran fondo, the Death Ride, the
    Marmotte). Give the event's date (and name): the plan ends on it, 12 weeks long, starting later
    when the event is further away, or partway in with less than 12 weeks to go. Each week has a long
    ride with long climbs at 72-75 % of FTP, growing from 2 to 5 hours, plus climbing intervals and
    tempo; weeks 4 and 8 are easier, and the last two taper. Mostly missed weeks are not repeated
    (that would push the plan past the day), and the plan shows the days to go.
  - *Pause* keeps the plan where it is and *Resume* moves the remaining sessions on by the days
    paused; *Quit plan* ends it (your rides stay).

The Progress tab reads a small cache, `training/index.json` (each ride's date, TSS and best
efforts), updated with new or changed rides when it is opened and rebuilt from `activities/`
if it is deleted; a few hundred rides take a second or two the first time.

### Rider type

The Progress tab names your rider type, like Wahoo SYSTM's 4DP or RGT's: **sprinter**, **puncheur**,
**pursuiter**, **time-trialist** or **all-rounder**, with your best 5 s, 1 min and 5 min of the last
90 days and your FTP in W/kg.

- Each bar spans Coggan's power profile for its duration, from untrained to world class (the
  men's table; women's sits about 10-15 % lower).
- The type compares your short bests with your FTP against a typical rider's (5 s about 3.6 x FTP,
  1 min 1.8 x, 5 min 1.18 x): the one 12 % or more above makes you a sprinter, a puncheur or a
  pursuiter; all of them well below, a time-trialist; none, an all-rounder.
- It needs your weight and a 5 s, 1 min and 5 min best (all time, if the last 90 days have none):
  ride hard now and then, or it reads your easy rides as your best.

### Progression levels

The Progress tab shows a level of 1-10 for each kind of effort: endurance, tempo, sweet spot,
threshold, VO2max and anaerobic (like TrainerRoad's progression levels).

- Each workout interval counts in the zone of its target (as a share of the ride's FTP: tempo
  76-87 %, sweet spot 88-94 %, threshold 95-105 %, VO2max 106-120 %, anaerobic over that), when
  you rode it well: an [execution score](workouts.md#execution-score) of 70 or more.
- A ride's level in a zone grows with its time there and its longest interval there: 3 × 10 min
  of sweet spot is about 4, 2 × 20 min about 5.4, 2 × 40 min about 8.8; 5 × 3 min at VO2max about 5.
- Your level is your best ride of the last 90 days, fading 0.15 a week once that ride is over two
  weeks old: what you can do now. Free rides (no targets) don't count.
- Old rides count too: the levels are worked out from each ride's samples.

To progress, pick a workout a little above your level in the zone you are working on.

## Goals & achievements

On by default and kept out of the way; untick *Goals & achievements* in the Rider tab to turn it
off (then nothing of it shows and nothing of it is computed). It lives in a box at the top of
the Rider tab.

- **Goals**: weekly (Monday to Sunday) and monthly targets for distance, time, climbing, number
  of rides or TSS, any mix. Each target is a progress ring on the Rider tab and, for the week,
  in the summary after a ride. The **streak** counts the weeks in a row you met the weekly goal,
  from the week you set it. It forgives: one missed week per calendar month is a *rest week*
  and doesn't break the streak (a second miss in the same month does).
- **Achievements**: 52, bronze, silver or gold, each with a plain rule:
  - *Rides*: your first ride; 10, 50 and 250 rides.
  - *Distance*: 100, 1,000, 5,000, 10,000 and 40,075 km (around the world) in total; 50, 100
    and 200 km in one ride.
  - *Climbing*: 1,000, 10,000 and 100,000 m in total; 1,000 and 2,500 m in one ride;
    **Everesting**, 8,848 m in one ride.
  - *Time*: 10 and 100 hours in total; 3 hours in one ride; a 250 TSS day.
  - *Famous climbs* (from the climb library, ridden to the top): the first, 5 and 15 different
    ones; Alpe d'Huez; Mont Ventoux (any side) and all three sides; the Stelvio.
  - *Collections* of the sample routes (Routes → samples), each ridden to its end, with the
    count so far shown: **California Alps** (the Death Ride's five climbs: Monitor and Ebbetts
    from both sides, and Carson Pass), the whole **Death Ride** course in one ride, the **Bay
    Area classics**, the **Victorian Alps**, **Mallorca** and **Castellón**. A sample route is
    recognised by its name, so a renamed copy doesn't count.
  - *Power*: 1,000 W for 5 s; 3, 4 and 5 W/kg for 20 minutes; an FTP test workout completed.
  - *Consistency*: riding in 4, 12 and 52 weeks in a row (with the same rest week a month);
    meeting your weekly goal once, 4 and 12 weeks in a row; meeting your monthly goal.
  - *Workouts*: 1, 10 and 50 workouts ridden to the end (90 % of their time).
  - *Racing*: a race finished, 10 races, a podium (top 3 of 3 or more), a win (of 2 or more);
    riding with a pacer and ending a ride ahead of one.
  - *Habits*: starting a ride before 7:00, or at 21:00 or later.

  They are worked out from your saved rides (the same small ride index as Training & progress,
  so a ride is read once). The first time, your past rides count: you get a single "you already
  earned N achievements" note, not a pile of pop-ups. After a ride its summary lists what it
  earned; during a ride a small note at the top says when you pass a milestone (100 km, say),
  without covering anything. The Rider tab lists them all, earned ones with the date, the rest
  with how far you are. Once earned an achievement stays, even if you delete the ride.
- **Unlockable looks**: some achievements unlock extras for *Your look*: jersey patterns
  (polka dots: 10,000 m climbed; pinstripe: 1,000 km; split: 10 workouts; stars: a 4-week goal
  streak; rainbow bands: a race win), helmet designs (stripe, checker, dots, gold), frame
  finishes (matte, pearl, chrome, gold: Everesting), ultra-deep wheels (a 1,000 W sprint) and a
  small **badge** next to your name in group rides (first ride, century, Everest, climber,
  podium, winner, 12-week streak, 4 W/kg, around the world). Locked ones are greyed out in the
  editor with what unlocks them. Everything that was in *Your look* before stays free. The
  extras are optional fields of the look, so a rider on an older simbici simply sees the plain
  version.

It is all kept in `motivation.json` (your goals, what you earned and when, the streak). Delete it
and it is rebuilt from your rides, except the goals. Nothing is sent anywhere and there are no
notifications outside the app.
