# Your first ride

*[Leer en español](es/primera-salida.md)*

From opening simbici to the end of your first ride, in about ten minutes. The first time it opens,
simbici shows a short tour of the menu; the **?** button at the top shows it again.

![The first-ride tour lighting up the ride bar: Repeat, Time & food, Pacers, Test ride and Ride](img/guide-tour.jpg)

## 1. Start simbici

Install it as the [README](../../README.md#install--first-ride) explains, then run `./run.sh`
(Windows: `run-windows.bat`). Your browser opens on simbici. No trainer at hand? `./run.sh --sim`
gives you a simulated trainer and heart-rate strap, so you can try everything.

## 2. Connect your trainer

Open **Devices** and press **Scan for devices**. Wake the trainer first (pedal a few strokes) and
close Zwift or any other app connected to it: a trainer talks to one app at a time. Choose your
trainer for *Smart trainer*, and a heart-rate strap, power meter or cadence sensor if you have
them. They reconnect by themselves next time.

![The Devices tab: the smart trainer and heart-rate strap connected, and Scan for devices](img/guide-devices.jpg)

Trouble? See [troubleshooting](../troubleshooting.md).

## 3. Tell simbici about you

On **Rider**, set your **weight** and your **bike's** (together they set your speed uphill), and
your **FTP** if you know it (workouts and zones use it; 2.5–3 W per kg is a fair first guess).
Units, language and your rider's look are there too.

## 4. Pick a road

On **Routes**, click a route: it appears in 3D behind the menu, with its profile and climbs. The
sample routes include famous climbs; **Famous climbs** has more, **Import GPX / TCX / FIT** takes
a route file (from Strava, Komoot or RideWithGPS), and **Build a route** draws one on a map.

## 5. Ride

The bar at the bottom sets up the ride: **Repeat** (once, up and back, laps), **From / to** for
part of a long route, a ghost or pacers, and **Time & food** for how long it takes you. Tick
**Test ride** to try things without saving. Press **Ride**, then **Start** (or <kbd>Space</kbd>) when you're ready.

While you ride:

| Key | What it does |
|---|---|
| <kbd>↑</kbd> <kbd>↓</kbd> | Change gear |
| <kbd>Space</kbd> | Pause (stop pedalling and it pauses by itself too) |
| <kbd>C</kbd> | Camera |
| <kbd>E</kbd> | ERG on or off, in a workout |
| <kbd>[</kbd> <kbd>]</kbd> | Workout intensity −5 % / +5 % |
| <kbd>D</kbd> | Devices |
| <kbd>M</kbd> | Sound |

The trainer follows the road: it gets harder up the climbs and eases on the way down.

## 6. After the ride

Press **End ride**. The summary shows your power, heart rate, climbs and records; the ride is saved on
**Activities**, where you can export it as TCX or upload it to Strava or intervals.icu
(connect them on **Rider**).

## Next

- [Riding](../riding.md): everything about the ride screen, repeats, pacers and ghosts.
- [Workouts](../workouts.md) and [training](../training.md): structured workouts, plans and progress.
- [Training for a mountain event](mountain-event.md): the Death Ride, the Marmotte or your own big day.
