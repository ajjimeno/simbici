# Workouts, ERG mode and the workout editor

The README has the short version, [Workouts](../README.md#workouts). This page has the
details: the files simbici imports, how ERG mode protects you at low cadence, and the
workout editor.

- [Importing workouts](#importing-workouts)
- [ERG mode](#erg-mode)
- [Workout editor](#workout-editor)

## Importing workouts

- Built-in workouts are original sessions in the standard `.zwo` format.
- **Your Zwift custom workouts**: Workouts → *Import from my Zwift folder* (it looks in
  `Documents/Zwift/Workouts`), or `simbici workout import-zwift [FOLDER]`.
- **Your intervals.icu calendar**: Workouts → *From intervals.icu* lists the rides planned for
  the next two weeks (by you or your coach), with their day, time and load; *Import* puts one in
  your workouts, and *Import again* replaces it after it was changed on intervals.icu. It uses the
  API key under Rider (intervals.icu → Settings → Developer), sent to intervals.icu only. Runs,
  notes and other events are left out.
- **Any `.zwo` file**: drag and drop it into the app, or `simbici workout add file.zwo`.
  Free `.zwo` files are easy to find online, and TrainerRoad / intervals.icu / WhatsOnZwift can
  export them.
- **`.erg` and `.mrc` files** (TrainerRoad, Golden Cheetah, PerfPRO, ...) import the same way.
  `.erg` powers are watts, turned into % FTP with the file's `FTP =` line (or your FTP when it has
  none); `.mrc` powers are % FTP. Between two points the target goes linearly from one to the
  other (a ramp), two points at the same minute are a step. Course text (on-screen messages) is
  ignored.
- **FIT workout files** (Garmin Connect, TrainingPeaks, intervals.icu exports): timed steps with
  a power target in % FTP or watts, power zones (ridden at the middle of the zone) or a range
  (ridden at its middle), warm-up / cool-down steps and repeats (an on/off repeat becomes an
  intervals block). Steps that end on distance, heart rate, calories or the lap button have no
  time to ride and are left out; steps without a power target become free rides. simbici reads
  FIT itself (no extra package).
- Every imported file becomes an ordinary workout: it is checked like one made in the editor
  (clear message on what is wrong, nothing saved), stored as `.zwo`, and can be edited and
  exported. At most 1 MB per file.
- Zwift's own built-in workout library is Zwift's content and is not bundled.

## ERG mode

In ERG the trainer holds the watts whatever your cadence, so it brakes harder as your legs slow
down: at 40 rpm a 250 W target takes twice the torque it does at 80 rpm, the legs slow further and
you grind to a halt (the "spiral of death"; some trainers also drop out of ERG then). simbici
watches the cadence and eases the target before that happens (Settings, the *ERG* fields next to
the trainer ones):

- **Low cadence**: below the threshold (default 55 rpm) for 2 s at a target of half your FTP or
  more, or cadence falling fast while the watts fall short, the target sent to the trainer drops
  with the cadence (target × (cadence / 90)², never below 25% of FTP). The ride screen shows
  *Cadence low: easing ERG* with what the trainer is asked for and the full target.
- **Ramp back**: once you spin above the threshold + 5 rpm for a second, the target climbs back
  over the ramp time (default 5 s; never faster than 100 W/s), with *ERG back to …* on the ride screen.
- **Full stop**: no cadence and no power for a second releases the resistance (25% of FTP) and
  shows *Spin up*; pedal again and it ramps back from there.
- **Workout step-ups** are spread over a few seconds (default 3 s, 0 = at once); drops go out at
  once. Small rises (ramps, +10 W) are not touched.
- A trainer that reports no cadence is only released on a full stop (no watts). Turn easing
  off to get the plain ERG of before.
- **Pause / end**: the trainer is set to a flat road with no ERG, and the target goes back on
  when you resume. ERG is also sent again every 5 s and after the trainer reconnects, so a
  trainer that dropped out of ERG picks it up again.

Rides record when ERG was eased: each second's sample keeps the planned `target` and adds
`eased` (`low`, `stopped`, `ramp` or `step`) and `erg_w` (what the trainer was asked for); the
summary has `erg_eased_s` and each interval `eased_s`, so a missed interval reads as eased, not
as a weak one.

## Execution score

After a workout the summary (and the ride's page later) shows how well you rode it: a score of
0-100 for the workout and for each interval, like Rouvy's or TrainerRoad's.

- An interval's score is 60 % **time in range**: the share of its seconds whose power, smoothed
  over 3 s so pedal noise doesn't count, was within 10 % of the target (or 15 W for easy
  targets). The first 7 s after a change of target don't count: legs and trainers take a moment.
- and 40 % **accuracy**: how close the interval's average came to its target (25 % off or more: 0).
- The workout's score weights each interval by its length and target watts, so the hard minutes
  count more than the recoveries. Free-ride segments have no score.
- 90 and over reads *excellent*, 75 *good*, 55 *fair*, under that *a hard one*: a hint to lower the
  intensity (or the FTP) next time, not a mark against you.

The summary saves it as `execution` (`score`, `in_range`), and each interval its `score` and
`in_range`.

## Workout editor

Workouts → **New workout**, or **Edit** / **Duplicate** on a workout card (built-in workouts are
read-only: *Duplicate* one to make it yours).

- A workout is a list of blocks: **warm-up** and **cool-down** (ramps), **steady**, **ramp**,
  **intervals** (on/off × repeats), **free ride** (the trainer follows the road) and **max effort**.
  Each has a duration (`m:ss`, `h:mm:ss`, or `5m` / `30s` / `1h`; a plain number is minutes), a
  target in % FTP (0–300%, with the watts for your FTP alongside) and an optional cadence.
- Add a block with the buttons above the list (it goes after the selected block), then remove,
  duplicate or move it with its buttons, by dragging ⠿ (mouse or finger), or with
  **Alt+↑ / Alt+↓**. **Ctrl+S** saves, **Esc** closes. Tap the chart to jump to a block.
- The chart, total time, estimated TSS and IF update as you type; mistakes are marked on the
  field with a message, and the server checks everything again.
- **Save** writes a standard `.zwo` to `~/.simbici/workouts/` (with the parsed copy simbici
  rides from), selects it, and it is ready to ride. **Export .zwo** downloads it for Zwift,
  TrainerRoad, intervals.icu and friends; **.erg** (watts at your FTP) and **.mrc** (% FTP)
  download it for ERG apps and head units. `.erg` / `.mrc` have no free ride or max effort, so
  a workout with those blocks exports as `.zwo` only.
- Opening and saving a workout keeps everything simbici reads from a `.zwo` (name, author,
  description, tags, every block's powers and cadences). Text events are not kept.
- API: `POST /api/workouts` (JSON) creates, `PUT /api/workouts/{id}` updates,
  `GET /api/workouts/{id}/edit` returns the blocks, `GET /api/workouts/{id}.zwo` downloads and
  `POST /api/workouts/zwo` (or `/erg`, `/mrc`) turns blocks into a file without saving.
