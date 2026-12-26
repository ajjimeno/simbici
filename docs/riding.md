# Riding in detail

The README has the short version of each: [While you ride](../README.md#while-you-ride),
[Routes](../README.md#routes), [Pacers and ghosts](../README.md#pacers-and-ghosts) and
[Your look](../README.md#your-look). The **ride screen** is what is drawn over the 3D view
while you ride: the top bar, the climb, workout and pacer panels, and the elevation profile.

- [The simulator](#the-simulator)
- [While you ride](#while-you-ride)
- [Repeats, climbs and descents](#repeats-climbs-and-descents)
- [Pacers](#pacers)
- [Your look](#your-look)
- [Your own 3D rider model (optional)](#your-own-3d-rider-model-optional)
- [Phone companion](#phone-companion)

## The simulator

`simbici --sim` (or `./run.sh --sim`): A simulated trainer and HR strap connect automatically. The virtual rider rides the road in your
virtual gear: its cadence follows the road speed and the gear, it holds about 72% of FTP on the
flat rising to 95% on steep climbs, loses power grinding below ~60 rpm and spins out past
~110 rpm, so shift as you would on a bike. The *easier / harder* buttons change its effort
(50–150%, in 10% steps). Its heart rate follows the power with a lag, up to 190 bpm.
In ERG it spins at ~88 rpm whatever the gear, and its legs hold a limited torque: ask for more
watts than they can push (a high target, or *easier* a few times) and the cadence sinks under
the trainer's growing resistance until it stalls, as on a real trainer, unless ERG easing is on.

## While you ride

- **Auto-pause** (on by default; **Rider** tab → *Auto-pause*). When you stop pedalling and
  the bike has rolled to a stop (speed and power about zero, cadence zero) for more than 3 s
  (*Auto-pause after stopped for*), the ride clock stops: moving time, the workout timer and
  the recording all wait, and the ride screen shows *Auto-paused*. Pedal and it carries on. Elapsed
  time still counts, and ghosts and pacers ride on. Races and group rides never auto-pause,
  because everyone else keeps going, and the ride screen says so when you stop. Space still pauses
  by hand. Average power, NP and TSS are over moving time, so a coffee stop doesn't lower
  them. The summary and the saved ride show moving time and how long and how often the ride
  auto-paused. The phone companion's clock stops too.
- **Sensor warnings.** If power, cadence, heart rate or the trainer stop sending data for 5 s
  (*Warn when a sensor sends nothing for*), or a device drops and is reconnecting, a red note
  on the ride screen names it. It goes away when the data comes back. Each dropout is saved with the
  ride, and the summary lists them ("Heart rate sent no data at 12:30 for 0:08"). Samples
  from those stretches are marked, so their zeros don't pull NP down. A device you remove
  on the Devices tab is not warned about.
- **Devices during a ride.** The **Devices** button in the ride controls has a dot per device:
  green while its data flows, amber while it connects or has sent nothing for 3 s, red (and the
  button outlined) when it is disconnected or the trainer is missing. It, `D` or a click on a
  sensor warning opens a panel with each device, its state, its latest number ("202 W · live",
  "last data 8 s ago": no number once it is old) and **Reconnect**, which starts its connection again from
  scratch; a remembered device that is not connected has **Connect**. The ride goes on while
  the panel is open. Bluetooth and ANT+ devices also reconnect by themselves, and a trainer
  that comes back gets its ERG target or slope again. Pair a new device on the Devices tab.
- **Workout audio cues** (off by default; **Rider** tab → *Workout audio cues*, kept in this
  browser). During a workout a voice says what's next 10 s ahead ("Next: 3 minutes at 250
  watts in 10 seconds"), beeps 3-2-1 into each interval change, and says *Halfway*, *Last
  interval* and *Workout complete*. You can choose the voice (by default one for your
  browser's language), the volume, or *Beeps only*. Without speech in the browser, cues fall
  back to beeps. Cues follow the Sound switch (`M`), so they're silent when sound is off, and
  they never play in races.
- **Climb names**: a climb takes the name of the mountain pass or peak at its top when
  OpenStreetMap has one within 600 m ("Ebbetts Pass", "Col de la Faucille"; a pass before a
  peak a little nearer), else it stays "Climb 3". Downloaded once per route (with *Scenery from
  OpenStreetMap* on) and shown on the climb panel, the summit signs, *Time & food* and the
  climbs table.
- **Climb milestones** (on by default; **Rider** tab → *Climb milestones*). On a categorised
  climb (Cat 4 to HC), the climb panel's bar has a tick every 10 % (or every 25 %), lit once
  you pass it. Each time you pass one, a short badge on the panel says how far is left ("30%
  · 2.1 km to go"), with how you stand against your best time there if you have one. At the
  top it says "Summit! 12:34 (PB −0:15)". *On with voice* also says it ("Thirty percent. 2.1
  kilometres to go."), in your language and units, with the cue voice and volume above; like
  the cues it needs Sound on and stays quiet in races. Each milestone shows once per climb:
  riding back down or wobbling around a mark doesn't repeat it. The phone companion shows
  them too. Uncategorised climbs have none.
- **Eat & drink reminders** (off by default; **Rider** tab → *Eat & drink reminders*). On the
  ride clock, so pauses hold them back: "Drink: a few sips" every 15 minutes, and every 30
  minutes "Eat: about 30 g of carbohydrate" — half of *Carbohydrate per hour* (45, 60, 75 or
  90 g; 60 is a common start, 90 needs a trained gut). They show for a few seconds at the
  bottom of the screen; *On with voice* also says them, with Sound on and never in races. For
  a long day out like the Death Ride, the route's *Time & food* estimate gives the totals.
- **Screen stays on** (on by default; **Rider** tab → *Keep the screen awake while riding*).
  Trainer data isn't keyboard or mouse input, so a long ERG workout would otherwise let the
  screensaver or display sleep start. From the start of a ride to its end (paused included),
  and in a race's waiting room or while watching one, the browser holds a screen wake lock,
  and simbici asks the computer it runs on not to sleep (`caffeinate` on macOS, the
  Windows power request, `systemd-inhibit` on Linux where it exists). Both are let go when
  the ride ends or simbici quits. A browser on another device that opens simbici over the
  network by IP (`http://192.168…`) isn't allowed to keep its own screen on, as that needs
  https or this computer; set that device's screen timeout instead.
- **Ride sounds**: wind that grows with speed, tyre hum, the freewheel buzzing when you coast,
  a soft brake hiss when braking for a bend, a click on every gear change. All synthesised in the browser; `M` or the Sound button mutes.

## Repeats, climbs and descents

- **From / to** (a route with climbs; on a loop too, ridden from one place to the other): ride only part of it, from the start or the
  foot of a climb to the top of a climb or the finish — one pass of a long mountain day (the
  Death Ride's Monitor Pass, say) or the climbs you want. Remembered per route; Repeat applies to
  the part (out and back, hill repeats). A climb's best counts on the whole route and on every
  part of it; ghosts race earlier rides of the same part.
- **Fly over**: beside the Ride button, a look at the whole route from above before you ride it.
  The menu steps aside and the camera flies high behind a point running from the start to the
  finish (a 10 km climb in about a minute, a long day like the Death Ride in several), easing
  off while the ground loads; a strip at the bottom shows how far along it is, the height and
  the gradient. `↑` `↓` double or halve the speed (×½ to ×4); **Stop**, `Esc` or the finish
  bring the menu back.
- **Time & food**: beside the Ride button, how long the route (or the part chosen) takes you:
  climbs at the share of FTP you pick, flats a little under it, descents easy (under 55 km/h),
  with the thinner air of high passes counted; each climb's time, the finish time from your start
  time, the energy (kJ, about the kcal you burn), 60-90 g of carbohydrate and 0.5-0.75 L of drink
  an hour. *Altitude* counts the power you lose up high (Bassett et al. 1999): living low and
  there for a few days, about 12 % less at 2,000 m and 18 % at 2,700 m; used to it after weeks
  there, 8 % and 13 %. The efforts and watts shown are then sea-level ones (what your FTP measures).
  Riding time only: stops come on top. For a long mountain day (the Death Ride's 170 km
  and 4,000 m), pick the effort you can hold all day — usually 60-70 % of FTP on the climbs.
  After the ride, the summary's climbs table (and the activity's) has a **Plan** column: each
  climb's time from this estimate, at the effort you last chose here, and how far ahead (−,
  green) or behind (+, red) you rode it — a pacing check for a long day with several passes.
- **Repeat**: beside the Ride button, choose how many times to ride the route. A
  point-to-point route: *Once*, *Out and back* (turn at the top and descend the same road;
  the gradient, the trainer and the 3D view all follow), *Out and back ×2* to *×5*, or
  *Until I stop*; with ×2 or more, *End at the top* leaves out the last way down (hill
  repeats). A loop route: *1 lap* (the default; *Until I stop* when a workout is picked, so
  the workout sets the length), 2 to 5 laps, or *Until I stop*. The ride screen shows "Lap 2/3", the
  ride ends and is saved at the finish, every repeat of a climb is timed (the best counts) and
  its milestones show again, and the summary records the laps ridden.
- **Climb segments**: climbs are found automatically on any route and categorised (Cat 4 to HC).
  The climb panel shows the climb you're on, the distance to the top, and your time against your best
  on it, metre by metre. After the ride every completed climb gets its time, watts and VAM, with
  🏆 for a personal record.
- **Sprints**: the flattest, straightest 500 m of road on a route (up to three, at least
  4 km apart and away from the climbs) are sprints, with a purple SPRINT arch where each starts
  and ends. The climb panel shows one as you get near (distance to the line, your time, your
  best and how far ahead or behind it you are), and the ride's summary lists each sprint's time,
  power and average speed with your personal best, like the climbs. Hilly roads may have none.
- **Climb signs**: on every categorised climb, a roadside plate every km (every mile in
  imperial units) with the distance to the top and the grade of the next km, banded green,
  blue, red or black like the signs on the French and Spanish cols; at the top a summit sign
  with the climb's name and altitude, and a chequered "KOM" line painted across the road.
  They follow out-and-backs and repeats (on the way down you see their backs).
- **Road surface**: gravel and cobbles (from OpenStreetMap) roll slower, on screen and on the
  trainer. Not in races: there everyone rolls on the same tyres and tarmac.
- **Braking for bends**: on descents the rider brakes before tight bends to a speed it can
  corner at (0.45 g sideways: a 20 m hairpin at about 33 km/h) instead of flying through
  them; distance, recorded speed and pacers follow, power and the trainer don't change. The
  rider leans into bends, the chase camera banks a little, and the hands go to the drops
  when braking. Off in the Rider tab for free speed; races always ride free speed.
- **Life on the road** (Rider tab, each on by default): cars parked in towns and coming the
  other way, people on the pavements, and other cyclists riding the other way, about one a
  kilometre, slow up the hills and coasting down them. Only when you ride alone, not in group
  rides or races. Small flocks of birds wheel over the land ahead (not in rain or snow).
- **Time of day** (Rider tab): where the sun is, for today's date at the route's place:
  mid-morning (the default), midday (short shadows), or evening, when the sun is 7° over the
  western horizon (about 7 pm in a Californian July), with long shadows, a warm light and
  a golden haze.
- **Real wind** (off by default; Rider tab): the place's wind now, from Open-Meteo with the
  weather, slows you into a headwind and pushes you along with a tailwind, by which way the
  road points. Half the 10 m wind reaches a rider (the ground, hedges and houses slow it).
  The trainer feels it too, and the label under your speed shows it ("headwind 11 km/h").
  Never in races or group rides, where everyone must ride the same air.

## Pacers

**Pacers** are optional and off by default: press **Pacers** beside *Ride* to add up to three, or **Pacer**
(`P`) during a ride. Each one is a rider on the road beside you with a name tag showing its
target and the gap (`+12 s`: it is 12 s ahead of you; `−40 m`: you are 40 m ahead of it).
The pacer panel lists them with the gap and their power; `−` / `+` (or `,` / `.` for the selected one,
`;` to select the next) make it 5% easier or harder on the fly, `✕` removes it. Targets:

| Target | The pacer rides |
| --- | --- |
| Power | a fixed wattage |
| % of my FTP / W/kg | from your FTP or weight (Rider tab) |
| Speed | a constant speed, whatever the gradient |
| Finish time | so it reaches the end of the route at that time (`1:05:00`): the power is solved before the start over the route's gradients, either *constant power* or *harder on climbs* (more power uphill, less downhill), and corrected gently on the way |
| Current workout | the workout's targets (a percentage of them) |
| Rider profile | someone from your rider profiles (`profiles.json` or your `ProfileStore`): their weight and FTP, paced like a time-trialling race bot |
| My earlier ride | a replay of one of your rides on this route ("My best on this route" by default), by time and distance like the ghost; a percentage makes it faster or slower |

Pacers ride on the same physics as you (your weight, bike weight, CdA, rolling resistance, the
road's gradient and surface), so a 200 W pacer goes exactly as fast as you do at 200 W.
**Strict** pacers hold their target whatever you do; **waits for me** pacers ease off once they
are more than half of the allowed gap ahead (20 s by default: the time you need to get to them
at your speed) and never get further ahead than that. With **Draft behind pacers** on, sitting
on a pacer's wheel saves the same air drag as in races. The ride summary (and the saved
activity, under `summary.pacers`) has each pacer's time and yours against it. Pacers run in
simbici itself (the 4 Hz ride loop), not in the browser, so a tablet used as the screen shows
the same; they are not used in races.

## Your look

**Rider → Your look** sets how your cyclist looks, with a turning preview: jersey pattern
(plain, sash, hoops, chevron, side panels, gradient) in up to three colours, a number and a
name on the back, shorts (black, matched to the jersey, or bib with coloured bands), helmet
colour and shape (road or aero), glasses (dark, mirror, gold, clear or none), sock colour and
height, shoe colour, skin tone, an optional ponytail, height (1.50–2.05 m, the frame grows
with you) and build, and the bike's frame colour, wheels (shallow, deep or a rear disc) and bar
tape. It is saved in `settings.json` as `look`, and in a group ride the others see you as
you set yourself up (every value is checked: known keys only, colours as `#rrggbb`, choices
from fixed lists).

The **Road / Track** switch at the top of *Your look* shows your track look, which is kept
separately (`look.track`): a one-piece skinsuit with short or long sleeves in your jersey's
colours and design (no shorts line), the colour of your track helmets, a visor on the aero
helmet and overshoes (none, matching, white or black). The track bike takes your frame colour,
finish and bar tape. The helmet and wheels are chosen per kind of event: **timed events**
(pursuits, kilo, hour, flying 200, 500 m) default to the long-tailed aero helmet and a rear
disc with a tri-spoke front; **bunch** rides (derny, free ride) to your road helmet and a
spoked pair. Wheels: disc + tri-spoke, disc + deep, a deep pair or a spoked pair. The
preview shows a pursuit, a flying 200 or a derny ride. A look saved before this has no `track`:
it gets these defaults, the helmet in your road helmet's colour. An older simbici in a group
ride ignores `track` and sees your road look.

Riders far away are drawn with a simpler model, and the *tablet* and *low* graphics presets
use a lighter rider up close too. Some achievements unlock extra jersey patterns, helmet
designs, frame finishes and wheels (see [training.md](training.md#goals--achievements)).


### Your own 3D rider model (optional)

You can replace the built-in body with your own rigged model: save it as
`~/.simbici/models/rider.glb` (or `rider.gltf` with its `.bin` and textures next to it) and
reload the app. The local server serves only that folder, read-only, at `/models/`. No model
is bundled or downloaded. The bike, and the IK that keeps the feet on the pedals and the hands
on the bars, stay the same; the model's bones are turned to follow them. The model needs:

- a humanoid skeleton with **Mixamo-style bone names** (a `mixamorig:` or similar prefix is
  ignored): `Hips`, `Spine` (`Spine1`, `Spine2` optional), `Neck`, `Head`, `LeftUpLeg`,
  `LeftLeg`, `LeftFoot`, `RightUpLeg`, `RightLeg`, `RightFoot`, `LeftArm`, `LeftForeArm`,
  `LeftHand`, `RightArm`, `RightForeArm`, `RightHand`. Models exported from Mixamo, Blender's
  Rigify (renamed) or Ready Player Me-style avatars fit;
- Y up, standing in a T- or A-pose; it may face +Z (the glTF convention) or −Z, which is
  detected from the legs;
- any scale: it is resized so its leg length (hip to knee to ankle) matches the rider height
  set under *Your look*. Arms and torso keep the model's own proportions.

If the file is missing or a bone can't be found, the built-in rider is used (the browser
console says why). Your look's kit colours don't apply to a model's own textures.

## Phone companion

Use your phone as a remote and a second screen while you ride. In **Rider → Phone companion**
press **Turn on**, then **Pair a phone** and scan the QR code with the phone's camera (or open
the address shown on the phone and type the 6-digit code). The phone page shows power, heart
rate, cadence, speed, gear, grade, time and distance, the workout step with its target and
countdown, and has big buttons for: shift up / down (virtual gears; the phone gives a short
vibration where the browser allows it), ERG target ± (or workout intensity ± in a workout),
ERG on / off, pause / resume, skip a workout step (tap twice), lap marker and end ride (with a
confirm). The **Screen** tab draws the elevation profile with your position, a map, and the
standings in a race or group ride. It works in iOS Safari and Android Chrome, portrait or
landscape, updates about once a second and reconnects by itself. Browsers only let a web page
keep the screen on (Wake Lock) on https pages, so over the local network set Auto-Lock /
Screen timeout longer while you ride. Phone volume keys can't be used by web pages.

The security model is in [security.md](security.md#phone-companion).
