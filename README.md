# simbici

A **free cycling simulator** for indoor cycling: ride and **race on any road in the world** in 3D,
or on the **track**. Import a GPX file or pick a famous climb, race others online or bots, or
ride timed events on a velodrome. Source-available, free for non-commercial use.
The terrain comes from real elevation data, with satellite imagery on top. Your smart trainer
(Zwift Hub, Wahoo KICKR, Tacx, Elite, Saris, or any **FTMS** trainer) follows the road's gradient,
and your **heart-rate** strap is recorded. Structured **workouts** (Zwift `.zwo` format) run in ERG
mode, and every ride is saved with its intervals and can be exported as **TCX** for Strava,
intervals.icu, TrainingPeaks or Garmin Connect.

You can also ride on a **250 m velodrome** with a fixed-gear track bike, with timed events, derny
pacing and bunch races against bots. On the road you can **race** others online or bots on your
own computer.

It's a small, portable **Python core with a CLI** (Bluetooth, physics, routes, recording), and the
3D app runs in your browser on top of it. It works on **Windows, macOS and Linux**.

<table>
  <tr>
    <td width="50%"><img src="docs/readme/hero-road.jpg" alt="A road race against bots high on Mt Hotham: riding in the bunch up the mountain road, with the riders' names, the live leaderboard and the climb panel"></td>
    <td width="50%"><img src="docs/readme/hero-track.jpg" alt="A points race on the velodrome: the bunch strung out on the steep banking, with the rider in the track kit and the riders' names"></td>
  </tr>
  <tr>
    <td><b>On the road:</b> a race up the last 2.4 km of Mt Hotham (Victoria, Australia), above the
      tree line. Riders' names over their heads, the live leaderboard by category, the climb's
      distance to the top and its profile along the bottom.
      <a href="#competitions">Competitions</a> · <a href="#routes">Routes</a></td>
    <td><b>On the track:</b> a points race on the 250 m velodrome, lap 4 of 40, the bunch strung
      out on the 42° banking. You ride a fixed gear in your track kit; the panel shows the lap,
      your place and the points before the next sprint.
      <a href="#track-mode">Track mode</a></td>
  </tr>
</table>

## Contents

- [Features](#features)
- [Install & first ride](#install--first-ride):
  [Windows](#windows-10--11) · [macOS](#macos-intel-or-apple-silicon) · [Linux](#linux) ·
  [Try it without hardware](#try-it-without-hardware) · [First ride](#first-ride) ·
  [Ride keys](#ride-keys) · [While you ride](#while-you-ride) ·
  [Several riders on one computer](#several-riders-on-one-computer)
- [Hardware](#hardware):
  [Requirements](#hardware-requirements) · [Trainers and sensors](#trainers-and-sensors) ·
  [ANT+](#ant) · [Zwift hardware and virtual gears](#zwift-hardware-and-virtual-gears) ·
  [Handlebar controllers](#handlebar-controllers-zwift-ride--play--click) ·
  [A tablet as the screen](#a-tablet-as-the-screen-amazon-fire-ipad-android) ·
  [Phone companion](#phone-companion)
- [Riding](#riding):
  [Routes](#routes) · [The 3D world](#the-3d-world) ·
  [Route builder, links and famous climbs](#route-builder-links-and-famous-climbs) ·
  [Workouts](#workouts) · [Track mode](#track-mode) · [Pacers and ghosts](#pacers-and-ghosts) ·
  [Your look](#your-look) · [Street-level photos](#street-level-photos-optional) ·
  [Languages](#languages)
- [Riding with others](#riding-with-others):
  [Group rides on your network](#group-rides-on-your-network) ·
  [Group rides over the internet](#group-rides-over-the-internet) ·
  [Competitions](#competitions) · [Online accounts](#online-accounts-in-development)
- [Training](#training):
  [Zones](#zones) · [Training & progress](#training--progress-optional) ·
  [Goals & achievements](#goals--achievements)
- [Your data](#your-data):
  [Strava and intervals.icu](#strava-and-intervalsicu) · [Backup & restore](#backup--restore) ·
  [Where things are stored](#where-things-are-stored) · [Command line](#command-line)
- [Map data and terms](#map-data-and-terms) · [Trademarks](#trademarks) · [License](#license)
- Guides: [your first ride](docs/guides/first-ride.md) ·
  [training for a mountain event](docs/guides/mountain-event.md) ·
  en español: [tu primera salida](docs/guides/es/primera-salida.md) ·
  [entrenar para un evento de montaña](docs/guides/es/evento-de-montana.md)
- More in [`docs/`](docs): [troubleshooting](docs/troubleshooting.md),
  [running a race server or relay](docs/race-server.md),
  [running the accounts service](docs/accounts-server.md), [security](docs/security.md),
  [development](docs/development.md)

## Features

- **Any GPX / TCX route**, with the elevation rebuilt where it is missing or noisy, and the
  route list grouped by area. See [Routes](#routes).
- **A realistic 3D world** built from the route: real terrain, satellite imagery, the road at its
  real width, bridges, guardrails and the buildings from OpenStreetMap. See [The 3D world](#the-3d-world).
- **Climbs**: found and categorised on any route, with km signs by the road, a climb panel
  and your time against your best. See [Routes](#routes).
- **Route builder, links and famous climbs**: draw a route on a map, paste a Strava, Komoot or
  RideWithGPS link, or pick one of 44 famous climbs. See [Route builder](#route-builder-links-and-famous-climbs).
- **Smart trainer control (FTMS)**: the real gradient, a difficulty slider and 24 virtual gears,
  or ERG that eases off when your cadence drops. See [Trainers and sensors](#trainers-and-sensors).
- **Heart rate, power meters and ANT+.** See [Hardware](#hardware).
- **The whole app from the handlebar**: menus, the ride screen and saving the ride with a Zwift Ride
  or Zwift Play, no keyboard needed. See [Handlebar controllers](#handlebar-controllers-zwift-ride--play--click).
- **Several riders on one computer**: *Who's riding?* asks at the start and switches any time. See
  [Several riders](#several-riders-on-one-computer).
- **Workouts**: 27 built-in sessions, a workout editor, and `.zwo`, `.erg`, `.mrc` and FIT
  imports. See [Workouts](#workouts).
- **Track mode**: a 250 m velodrome, a fixed gear, timed events, derny pacing and bunch races. See
  [Track mode](#track-mode).
- **Race your ghost and pacers** that hold a target for you to follow. See [Pacers and ghosts](#pacers-and-ghosts).
- **Your look**: kit, bike and a separate track look; or your own 3D model. See [Your look](#your-look).
- **Group rides** on your network or over the internet, with drafting. See [Riding with others](#riding-with-others).
- **Competitions**: road races and time trials against bots or other riders, with a live
  leaderboard; anyone can watch. See [Competitions](#competitions).
- **Training & progress** (optional), **zones**, and **goals & achievements**. See [Training](#training).
- **Ride history** with every second and every interval, TCX export, and uploads to Strava and
  intervals.icu. See [Your data](#your-data).
- **Phone companion** and **a tablet as the screen.** See [Phone companion](#phone-companion).
- **Street-level photos** (optional): Mapillary or Google Street View pictures beside the 3D
  view. See [Street-level photos](#street-level-photos-optional).
- **Simulator mode** (`--sim`): a virtual rider and HR strap, so you can try everything without
  hardware.
- **CLI**: scan, pair, import, ride headless with a terminal dashboard, list activities. See
  [Command line](#command-line).
- **English and Spanish.** See [Languages](#languages).

## Install & first ride

You need **Python 3.10 or newer** and a computer with **Bluetooth LE**. The first time you run it,
the launcher scripts create a private virtual environment and install the dependencies
(`bleak`, `aiohttp`, `pillow`).

```bash
git clone https://github.com/ajjimeno/simbici.git
cd simbici
```

If something doesn't connect, see [docs/troubleshooting.md](docs/troubleshooting.md).

### Windows 10 / 11

1. Install Python from <https://www.python.org/downloads/windows/> and tick
   **"Add python.exe to PATH"** in the installer.
2. Make sure Bluetooth is on (Settings → Bluetooth & devices). **Don't pair** the trainer or HR
   strap in Windows settings: simbici connects to them directly.
3. Double-click **`run-windows.bat`**, or from PowerShell:

   ```powershell
   py -m venv .venv
   .venv\Scripts\pip install -e .
   .venv\Scripts\simbici
   ```

Your browser opens at <http://127.0.0.1:8765/>.

> **WSL users:** WSL2 can't see the PC's Bluetooth adapter. Run simbici with Windows Python as
> above, not inside WSL. You can also attach the adapter to WSL with
> [usbipd-win](https://github.com/dorssel/usbipd-win), but that's fiddly.

### macOS (Intel or Apple silicon)

1. Install Python 3.10 or newer: `brew install python`, or the installer from python.org.
   The `python3` that comes with Apple's command-line tools is 3.9, which is too old; `run.sh`
   tells you if that's the one it finds.
2. In a terminal:

   ```bash
   ./run.sh
   ```

   or manually: `python3 -m venv .venv && .venv/bin/pip install -e . && .venv/bin/simbici`
3. The first time it scans, macOS asks to let **Terminal** (or iTerm/VS Code) use Bluetooth.
   Allow it under System Settings → Privacy & Security → Bluetooth. On macOS, devices have UUIDs
   instead of MAC addresses; that's normal.

### Linux

1. You need BlueZ (installed on nearly every desktop distro) and Python 3.10+ with venv:

   ```bash
   sudo apt install python3-venv bluez        # Debian/Ubuntu
   sudo dnf install python3 bluez             # Fedora
   ```

2. Make sure the adapter is up: `bluetoothctl show` should say `Powered: yes`.
3. Run `./run.sh`.

If scanning fails with a permissions error, add yourself to the `bluetooth` group
(`sudo usermod -aG bluetooth $USER`, then log out and in).

### Try it without hardware

```bash
./run.sh --sim            # Windows: run-windows.bat --sim
```

A simulated trainer and HR strap connect automatically, and a virtual rider rides the road in
your virtual gear; the *easier / harder* buttons change its effort. How it rides is in
[docs/riding.md](docs/riding.md#the-simulator).

### First ride

1. **Rider** tab: set your weight and FTP. Leave trainer difficulty at 0.5 to start; that's
   Zwift's default, where a 10% climb feels like 5%.
2. **Devices** tab: pedal a few strokes to wake the trainer, **close Zwift** (and the Zwift
   Companion app, which can also hold the connection), then press **Scan**. Click *Use as trainer*
   on your trainer and *Use as hr* on your strap. They're remembered and reconnect automatically
   next time.
3. **Routes** tab: a fresh install starts with six sample routes: the Vilafamés loop
   (Castellón), the Berkeley Hills loop, Old La Honda, Half Moon Bay – Pescadero, the Col de la
   Faucille from Gex and Falls Creek. **Add sample routes** adds the rest. Or drop in a GPX
   file from Strava, Komoot, RideWithGPS, Garmin Connect, or any route planner.
   [`simbici/samples/`](simbici/samples) has Victorian climbs (Falls Creek, from Mount Beauty
   and the Back of Falls, Mt Hotham from Harrietville and from Omeo, Mt Buffalo, Mt Donna
   Buang, Mt Baw Baw, Mt Buller, Lake Mountain, Mt Macedon), Melbourne's Beach Road, both sides
   of the Desierto de las Palmas, the Vilafamés and Onda loops and the seaside Vía Verde del Mar
   (Castellón), five California Alps passes around
   Markleeville (Monitor ×2, Ebbetts ×2, Carson), nine San Francisco Bay Area climbs (Mt
   Diablo ×2, Mt Hamilton, Mt Tamalpais, Old La Honda, Kings Mountain, Tunitas Creek,
   Montebello, Mt Umunhum) and flatter endurance rides (Half Moon Bay – Pescadero, Calaveras
   Rd, the Berkeley Hills loop). For an easy, flat ride: Beach Road or the Vía Verde del Mar,
   with *Out and back*:
   `simbici route add simbici/samples/*.gpx` adds them from the command line.
4. Optionally pick a **workout**, then press **Ride**. Start pedalling and the ride starts by itself.

The **ride screen** is what is drawn over the 3D view while you ride: the top bar with your
power, heart rate, cadence, speed and gear, the climb, workout and pacer panels, and the
elevation profile. Its text size is under **Rider → Ride screen text size**.

When you end the ride you get a summary with an interval table, and the ride is saved under
**Activities** with charts and a TCX download. Rides are also checkpointed every minute, so
nothing is lost if the computer crashes.

![A saved ride: power, heart rate and elevation, the climbs and the workout's intervals](docs/readme/activity.jpg)

### Ride keys

A Zwift Ride or Zwift Play does all of these from the handlebar: see
[Handlebar controllers](#handlebar-controllers-zwift-ride--play--click).

| Key | Action |
| --- | --- |
| `Space` | start / pause |
| `↑` `↓` or `+` `−` | virtual gear (1–24) |
| `E` | ERG on/off |
| `[` `]` | workout intensity −/+ 5% |
| `S` | skip workout segment |
| `C` | camera: chase / first person / side / drone |
| `V` / `F` | street-level photos on/off / full screen |
| `←` `→` | steer across the road (from the edge to just over the middle) |
| `L` | swap road side (keep left/right) |
| `M` | sound on/off |
| `D` | devices: their state and latest data, Reconnect |
| `P` | add a pacer |
| `,` `.` / `;` | selected pacer −/+ 5% / select the next pacer |

### While you ride

- **Auto-pause** (on by default): when you stop pedalling and the bike rolls to a stop, the
  ride clock stops, and it carries on when you pedal. Never in races or group rides.
- **Sensor warnings**: a red note on the ride screen names a sensor that stops sending data,
  and the summary lists each dropout. The **Devices** button (`D`, or a click on the note) shows
  each device's state and latest data, with Reconnect, while you keep riding.
- **Workout audio cues** (off by default): a voice says what's next and beeps into each
  interval change.
- **Climb milestones** (on by default): ticks on the climb panel's bar and a badge every
  10 % with how far is left.
- **Screen stays on** (on by default) from the start of a ride to its end, and simbici asks
  the computer not to sleep.
- **Ride sounds**: wind that grows with speed, tyre hum, the freewheel buzzing when you coast,
  a soft brake hiss when braking for a bend, a click on every gear change. All synthesised in the browser; `M` or the Sound button mutes.

All of them are set in the **Rider** tab; the details are in
[docs/riding.md](docs/riding.md#while-you-ride).

### Several riders on one computer

Press the button with your jersey, at the top of the menu, to open **Who's riding?**: pick a
rider, or type a name and press **Add**. simbici restarts as that rider in a few seconds and
connects your devices. Finish your ride first. Once there are two riders, simbici asks who is
riding each time it starts. The handlebar buttons work here too (typing a new name needs a keyboard).

To start as one rider without being asked, run `simbici serve --rider alex`. The older
`python -m simbici.riders` still works and asks in the terminal.

- **Me** (`default` on the command line; your name once you set one) is your original data.
  If you used simbici before it had riders, you are that rider: your data stays where it is, and
  nothing asks who is riding until you add somebody. The other commands (`simbici activities`,
  `simbici ride`...) are for this rider.
- Named riders have separate settings, account connections, upload queues, rides, training
  history, goals and achievements under `riders/rider-NAME`. Connect each account separately.
  New riders inherit the default trainer, power meter, cadence sensor and controllers.
  Pair personal heart rate monitors separately.
- Named riders and the default rider share imported routes. Deleting a route affects everyone.
  Back up and restore the shared library from the default rider.
  Downloaded terrain and imagery are shared too: a route one rider rode is ready for the
  others. (Riders with other `tile_sources` than yours in `settings.json` keep their own.)
- **Guest** uses a separate temporary library and cannot connect an online account or Strava or restore a backup. Its folder
  is removed on normal shutdown. Files exported separately remain.

This picker helps prevent accidental mix-ups. Anyone with access to the same computer login
can select another rider or read their files. Use separate operating system logins for privacy.

## Hardware

### Hardware requirements

| | Minimum | Recommended |
| --- | --- | --- |
| **Computer** | Any 64-bit Windows 10/11, macOS 11+ or Linux machine from the last ~8 years | Recent laptop/desktop, or Apple M-series |
| **CPU / RAM** | Dual-core, 4 GB RAM | Quad-core, 8 GB RAM |
| **Graphics** | WebGL 2 capable integrated GPU (Intel UHD 620 class); use *Graphics quality: low* | Intel Iris Xe / AMD Radeon 680M / Apple M1 or better for *medium*; a discrete GPU (GTX 1060 / RX 580 or newer) for *high* |
| **Browser** | Any current browser with WebGL 2: Chrome, Edge, Firefox, or Safari 16.4+ | Chrome / Edge (fastest WebGL) |
| **Bluetooth** | Bluetooth 4.0 LE, built in or a USB dongle | Bluetooth 5 dongle on a USB extension cable near the trainer (fewer dropouts) |
| **Internet** | Needed the first time you ride a route (about 50–150 MB of terrain and imagery for a 30 km route at *medium*; cached afterwards) | Broadband for faster first loads |
| **Disk** | ~200 MB plus the tile cache | 1–2 GB for a library of cached routes |

**Browsers:**

- **Chrome and Edge** draw the 3D world fastest, and Chrome is the browser the automated tests use.
- **Firefox** works, usually a little slower in 3D.
- **Safari** needs version 16.4 or later (2023): older versions can't load the terrain.
- **Tablets** on your network (`simbici serve --lan`): Amazon Fire tablets get the light *tablet*
  graphics preset automatically; iPads and Android tablets work in their usual browser.
- No Web Bluetooth is needed: simbici's Python side talks to the trainer and sensors, so the
  browser only draws the ride.

These requirements are estimates for typical hardware. The renderer was tested with Chrome's
software (CPU) renderer, which is far slower than any real GPU. If the frame rate is low, set
**Rider → Graphics quality → low**.

### Trainers and sensors

Bluetooth LE; ANT+ too with a USB stick, see [ANT+](#ant).

- **Smart trainer with FTMS**, so simbici can control resistance: Zwift Hub / Hub One, Wahoo KICKR
  family (recent firmware), Tacx Neo / Flux / Flow Smart, Elite Suito / Direto / Justo, Saris H3,
  JetBlack, Van Rysel D500, Magene, ThinkRider, and most trainers sold since ~2020. Check that
  the spec sheet says "Bluetooth FTMS". A trainer with only ANT+ FE-C works through an
  [ANT+ USB stick](#ant).
- **Any Bluetooth power meter or classic trainer** that broadcasts the Cycling Power Service
  (read-only: you get power and speed in the game, but the resistance isn't controlled).
- **Heart rate:** any Bluetooth LE strap (Polar H9/H10, Garmin HRM-Dual/Pro, Wahoo TICKR, Coospo…)
  or a watch with HR broadcast turned on. An optional separate
  **power meter** (Cycling Power Service) is supported too.
- Smart bikes that speak FTMS (Wahoo KICKR Bike, Zwift Ride with Hub One, Stages, Wattbike Atom)
  work the same way.

**Smart trainer control (FTMS)**: simulation mode sends the real gradient, scaled by a
difficulty slider like Zwift's, plus **24 virtual gears** (`+`/`−`) with the same ratios as
Zwift's virtual shifting (0.75 to 5.49). ERG mode holds a target wattage, and eases off
when your cadence drops so you don't stall against the trainer (see [ERG mode](#erg-mode)).
A trainer can only be controlled by **one app at a time**: quit Zwift, TrainerRoad and the
Companion app while you ride.

### ANT+

ANT+ is optional: Bluetooth needs nothing extra, and without ANT+ installed the Devices tab
simply says so. To use ANT+ devices you need a **USB ANT+ stick** (Garmin USB-m / USB2 ANT stick,
CYCPLUS, Anself, any stick with USB id `0fcf:1008` or `0fcf:1009`) and the `ant` extra:

```sh
pip install "simbici[ant]"          # or, in a checkout: .venv/bin/pip install -e ".[ant]"
```

FE-C smart trainers, power meters, heart-rate straps and speed / cadence sensors work, mixed
freely with Bluetooth ones. Pair them in **Devices → Scan**, like Bluetooth ones. The stick
needs libusb, and on Linux a udev rule and on Windows the WinUSB driver: see
[ANT+ setup per system](docs/troubleshooting.md#ant-setup-per-system). The supported devices,
pairing by number and the power source are in [docs/hardware.md](docs/hardware.md#ant-devices).

### Zwift hardware and virtual gears

- **Zwift Hub (Classic / One)** speaks standard FTMS, so simbici gets power and cadence and sets
  the resistance. Update its firmware in the Zwift Companion app first.
- **Zwift Cog / Zwift Hub One** with no derailleur: use simbici's **virtual gears**
  (`+`/`−` keys, or the Zwift Ride / Play / Click shifters).

simbici has 24 virtual gears with Zwift's ratios (gear 1 = 0.75, like 34×45, up to gear 24 = 5.49),
shifted with `+`/`−` (or `↑`/`↓`) or the Zwift Ride / Play / Click shifters. **Set your real
gear**: leave the chain in one real gear and enter it under **Rider → Real gear for virtual
shifting** (default 36×15); if it is wrong, every virtual gear feels off by the same factor.
Why it matters and how a gear feels on the trainer are in
[docs/hardware.md](docs/hardware.md#virtual-gears).

### Handlebar controllers (Zwift Ride / Play / Click)

With a **Zwift Ride** or a **Zwift Play** pair you can run simbici from the handlebar, with no
keyboard or mouse; a **Zwift Click** shifts gears. Pair them in **Devices → Scan → Use as
controller**. A Zwift Play has two pads, so pair both: simbici has two controller slots.

- **In menus and dialogs:** the d-pad moves an orange ring, **A** presses, **B** goes back, **Y**
  jumps to the main button (**Ride**) and the shifters change tab.
- **While you ride:** the shifters change the virtual gear, **A** starts and pauses, **B** turns ERG
  on and off, and **Z** puts the ring on the ride screen's controls: end the ride, pacers, sound...

The full button map, what still needs a keyboard, remapping buttons and
`simbici controller` for testing are in [docs/hardware.md](docs/hardware.md#handlebar-controllers).
Zwift locks the **Zwift Ride V2** (firmware 1.3 and later) and the **Zwift Click v2** to its
own app, and simbici can't unlock them.

### A tablet as the screen (Amazon Fire, iPad, Android)

Bluetooth stays on the computer (or a Raspberry Pi) that runs simbici; the tablet just shows
the ride. Start it with

```
simbici serve --lan
```

It prints the address to open on the tablet and a 6-digit PIN. The tablet asks for the PIN once;
this computer never does. Touch screens get bigger buttons and on-screen versions of every
keyboard shortcut. Touch-only devices start on the **tablet** graphics preset, the lightest one,
meant for Amazon Fire and other budget tablets. Connect Strava from the computer, not the tablet.
Wrong PINs are limited (see [docs/security.md](docs/security.md#a-tablet-as-the-screen)).

### Phone companion

Use your phone as a remote and a second screen while you ride. In **Rider → Phone companion**
press **Turn on**, then **Pair a phone** and scan the QR code with the phone's camera (or open
the address shown on the phone and type the 6-digit code). The phone shows your numbers and the
workout step, has big buttons to shift, pause and end the ride, and a **Screen** tab with the
elevation profile, a map and the standings. It uses **your local network only**, over plain
HTTP, so use it at home or on a network you trust. What the phone page does is in
[docs/riding.md](docs/riding.md#phone-companion), the security model in
[docs/security.md](docs/security.md#phone-companion), and what to do when the phone can't
connect in [docs/troubleshooting.md](docs/troubleshooting.md#phone-companion).

## Riding

### Routes

- **Any GPX / TCX route**: tracks, routes or waypoints, with or without elevation. Missing or
  noisy elevation is rebuilt from a terrain model and smoothed to realistic road gradients.
- **Routes grouped by area**: the route list is organised by country (Australia, Spain, United
  States…), with the state or region on each route, worked out from where the route starts.
- **Repeat**: beside the Ride button, choose how many times to ride the route: out and back,
  several times, or laps of a loop, until you stop.
- **Climbs** are found automatically on any route and categorised (Cat 4 to HC). The climb
  panel shows the climb you're on, the distance to the top, and your time against your best;
  a roadside sign every km gives the distance to the top and the grade of the next km.
- **Road surface**: gravel and cobbles (from OpenStreetMap) roll slower. **Braking for bends**:
  on descents the rider brakes before tight bends (off in the Rider tab for free speed).

Repeats, climb signs and braking in full are in
[docs/riding.md](docs/riding.md#repeats-climbs-and-descents).

![Climbing Mt Hamilton: the ride screen with the climb panel, and a km sign by the road](docs/readme/climb.jpg)

![The route list, grouped by country with the region on each route](docs/readme/routes.jpg)

### The 3D world

The terrain comes from the [AWS Terrain Tiles](https://registry.opendata.aws/terrain-tiles/),
draped with satellite imagery, with the road carved into the hillside, trees where the imagery
shows forest, sun shadows and the distant ranges fading into the haze. From OpenStreetMap: the
**buildings** along the route (heights, roof shapes, colours and materials, windows and doors),
the road at its **real width**, **bridges** and **guardrails**. A modelled road cyclist pedals
at your real cadence and rides like one: out of the saddle on steep pitches, in the drops when
fast, tucked on descents. Four camera views, and three graphics quality levels. Everything it
draws, and where it comes from, is in [docs/routes.md](docs/routes.md#the-3d-world).

![Mill Valley at the foot of Mt Tamalpais: buildings from OpenStreetMap along the road](docs/readme/town.jpg)

### Route builder, links and famous climbs

In the Routes tab:

- **Build a route** on a map: click to add points and the route follows the roads between them.
  Distance, climbing and the elevation profile update as you go; *Save route* imports it like a
  GPX file.
- **Import from link**: paste a RideWithGPS route or ride, a Strava route or activity (needs
  *Connect Strava*), a public Komoot tour, or any link to a GPX / TCX file.
- **Famous climbs**: 44 climbs (Alpe d'Huez, Ventoux from all three sides, Stelvio, Tourmalet,
  Angliru, Mortirolo, Zoncolan, Sa Calobra, Rocacorba, the Flemish and Ardennes walls, Hardknott,
  Haleakalā, Mt Washington, the Victorian Alps…), searchable and filtered by country, with their
  published length, climbing and average grade. *Add* routes the climb from its start to the
  summit and imports it.

How to edit a route on the map, which links work, how the climbs were checked, and which
services are contacted (and what is sent to them) are in
[docs/routes.md](docs/routes.md#route-builder-links-and-famous-climbs).

### Workouts

**Workouts**: 27 built-in sessions, from a 30-minute recovery spin and 2 hours of zone 2 to
tempo, sweet spot, threshold, VO2max (30/15, 40/20, 5×3, 6×2), anaerobic, sprints, cadence
drills, a ramp test and a 20-minute FTP test. They can be filtered by category and show their
length and estimated TSS. Make your own in the **workout editor**, or import any `.zwo`,
`.erg`, `.mrc` or FIT workout file, or the custom workouts in your Zwift folder in one click. Intensity `[` `]`, skip segment `S`,
ERG on/off `E`.

- **Your Zwift custom workouts**: Workouts → *Import from my Zwift folder* (it looks in
  `Documents/Zwift/Workouts`), or `simbici workout import-zwift [FOLDER]`.
- **Any workout file**: drag and drop it into the app, or `simbici workout add file.zwo`.
- **Workout editor**: Workouts → **New workout**, or **Edit** / **Duplicate** on a workout card.
  Blocks (warm-up, steady, ramp, intervals, free ride, max effort) with a duration and a target
  in % FTP; the chart, time and TSS update as you type. **Save** and it is ready to ride, or
  export it as `.zwo`, `.erg` or `.mrc`.

#### ERG mode

In ERG the trainer holds the watts whatever your cadence, so it brakes harder as your legs slow
down: at 40 rpm a 250 W target takes twice the torque it does at 80 rpm, the legs slow further and
you grind to a halt (the "spiral of death"; some trainers also drop out of ERG then). simbici
watches the cadence and eases the target before that happens (Settings, the *ERG* fields next to
the trainer ones), then ramps it back once you spin up.

The file formats, every ERG easing rule and the workout editor in full are in
[docs/workouts.md](docs/workouts.md).

### Track mode

The **Track** tab puts you on a 250 m indoor velodrome: two straights, two bends banked at 42°
easing to 12° on the straights through transition curves, 7 m of boards and the côte d'azur
below them. You ride a track bike with a fixed gear you choose (no shifting, no coasting), in
your track look, and the trainer resists as on a flat track.

- **Timed events**: the flying 200 m, 500 m, kilo, 3 and 4 km pursuits and the hour against
  the clock and your best (shown as a ghost), with lap times and splits.
- **Derny pacing**: a derny paces you round, by speed, at your zone 2 or following a workout;
  on its wheel you save up to about 60% of your air drag.
- **Free laps** with any workout, ERG or by feel.
- **Bunch races** against 2 to 20 computer riders: scratch, elimination, tempo, points race and
  keirin, with drafting in the bunch, laps gained and lost, and your record per race.

Everything about the track, the bike, the trainer and each event is in
[docs/track.md](docs/track.md).

<p>
  <img src="docs/readme/velodrome.jpg" alt="The velodrome: a pursuit on the aero bars, in the track kit" width="49%">
  <img src="docs/readme/derny.jpg" alt="Derny pacing on the velodrome" width="49%">
</p>

### Pacers and ghosts

**Race your ghost**: pick an earlier ride on the same route (your best time is preselected)
and it rides beside you as a translucent cyclist. The ride screen shows the gap in seconds
(+0:12 behind, −0:05 ahead) and how far ahead or behind the ghost is. From the terminal:
`simbici ride ROUTE --ghost best`.

**Race someone else's ride**: import a recorded ride, a GPX, TCX or FIT file with times
(a friend's outdoor ride, a pro's stage or KOM a rider or team shared, your own ride from
Garmin, or one of your own Strava rides by link), and the route keeps that ride as a ghost:
pick it under *Ghost* (*Stage 15: 32:10*). It rides its moving time, stops left out; when
the ride stood still, a second choice keeps its stops. Next to the ghost choice, *At 80%*
(down to 50%) slows any ghost down, so a pro's ride is one you can chase. From the
terminal: `simbici ride ROUTE --ghost imported --ghost-pace 80`. The imported ghost rides
the route once, the way it was recorded (not out and back or laps), and stays on your
computer: routes shared for group rides and races go without it. Strava only lets simbici
read your own activities, so someone else's ride has to come as a file. Expect a pro's time
to include drafting in the bunch: climbs compare fairly, flat roads less so.

**Pacers** are optional and off by default: press **Pacers** beside *Ride* to add up to three, or **Pacer**
(`P`) during a ride. Each one is a rider on the road beside you holding a target for you to
follow: a power, % FTP, W/kg, a speed, a finish time, your workout, a rider profile or your
best ride on the route, on your own bike's physics. `,` / `.` make the selected one 5% easier
or harder on the fly. The targets, *strict* and *waits for me* pacers and drafting are in
[docs/riding.md](docs/riding.md#pacers).

### Your look

**Rider → Your look** sets how your cyclist looks, with a turning preview: the jersey's
pattern and colours, a number and a name on the back, shorts, helmet, glasses, socks, shoes,
skin tone, height and build, and the bike's frame, wheels and bar tape. In a group ride the
others see you as you set yourself up.

The **Road / Track** switch at the top of *Your look* shows your track look, which is kept
separately: a one-piece skinsuit in your jersey's colours and design, track helmets and
overshoes, with the helmet and wheels chosen per kind of event (timed or bunch).

You can also ride your own rigged 3D model (`~/.simbici/models/rider.glb`). Every option, and
what the model needs, are in [docs/riding.md](docs/riding.md#your-look).

![Your look: the editor with its turning preview](docs/readme/look.jpg)

### Street-level photos (optional)

Mapillary or Google Street View pictures that follow your
position beside the 3D view, or full screen. Rider tab → *Street-level photos*:

- **Mapillary**: open, crowd-sourced street imagery. Create a free app at
  <https://www.mapillary.com/dashboard/developers> and paste the **client token**.
- **Google Street View**: needs a Google Cloud API key with the *Maps JavaScript API* enabled.
  It uses Google's official viewer, so it follows Google's terms. Google bills Street View loads
  beyond the free monthly quota; simbici only refreshes every ~30 m to keep usage low.

Coverage on remote mountain roads varies. The panel says when there's no imagery nearby.

### Languages

simbici speaks **English** and **Spanish** (Español). It follows your browser's language; pick
another one in **Rider → Language** (Automatic, English, Español), and the app switches at once,
without reloading. Numbers and dates follow the language too (a decimal comma in Spanish). The
phone companion follows the phone's language, and the accounts site and race server pages follow
the browser's (or `?lang=es` in their address).

Route, workout and rider names are yours and are never translated. Messages from a server that
predates translations show in English.

Adding a language, or keeping translations complete when you change the app, is described in
[CONTRIBUTING.md](CONTRIBUTING.md#translations).

## Riding with others

### Group rides on your network

Ride the same road with friends in the same house or office. Each rider runs simbici on their
own computer, with their own trainer.

1. The host starts `simbici serve --lan`. It prints an address and a 4-digit **group code**;
   the **Group ride** tab shows them too.
2. Everyone else opens the **Group ride** tab, sets the name others will see, enters the host's
   address and code, and presses **Join**.
3. Riders who are riding show up in the list with **Ride with …**. That copies their route from
   the host and selects it; press **Ride**. If your route of that name differs from theirs, the
   copy is kept beside it as "*name* (group copy)", so you ride the same road.

On the road you see the others (each in their own kit, name over their head), and a list of the
riders around you with the gap in metres and their W/kg. **Drafting** works as outside: tuck in
behind someone and you save air drag, about 30% on their wheel, a fifth at 3 m, next to nothing
past 15 m. Your speed goes up and the trainer gets lighter; the ride screen shows how sheltered you are.
Press the **thumbs-up** beside a rider in the list to give them a thumbs-up: they see "*you* gave you a
thumbs-up!" for a moment. Only positions, those numbers and thumbs-ups are
shared. The group code opens nothing else on the host: not its settings, rides or Strava
connection (that needs the PIN, which is for your own tablet).

### Group rides over the internet

For friends in different places the riders meet on a **relay**: a small server that passes the
positions (and the route being ridden) between them. simbici doesn't run a public relay;
anyone can run one (see [docs/race-server.md](docs/race-server.md#running-a-relay)) and share its address.

1. One rider opens the **Group ride** tab, enters the relay's address under *Ride over the
   internet* and presses **Start online ride**. That makes a 10-character **room code**
   (like `K7QF2-M9XWB`).
2. The others enter the relay's address and that code under *Join a group ride*.
3. Then as on a network: **Ride with …** copies the route (through the relay) and selects it.

Everything works as on a network, drafting included; positions are extrapolated to hide the
internet's delay. A relay keeps rooms in memory only and forgets them 15 minutes after the last
rider leaves. A wrong code finds an empty room, never someone else's ride.

### Competitions

**Competitions**: create an event (road race or individual time trial, on any route, with
laps, categories, sprint and KOM points), sign up, and race a field of computer riders that
ride with the same physics as you, draft, attack on climbs and sprint for the line. Live
leaderboard per category, every competitor drawn on the road (about 100 riders stay
smooth), follow any rider with the camera, or just watch. Results with points and mountains
classifications. On your own computer with bots, or with other riders on a shared
**race server** (`simbici race-server`).

The **Events** tab is a calendar of races: *Live*, *Upcoming* and *Finished*.

![A road race: the field on the road and the live leaderboard](docs/readme/race.jpg)

**Creating an event.** *Create event*: a name, one of your routes, the format (**road race**:
mass start per category, drafting, packs; or **time trial**: one at a time, no drafting), the
start time, bot difficulty and the categories (by W/kg by default). Sprints and KOMs are placed
automatically or by you. Everyone rides the same road: if your copy of the route differs from
the race's, the race's copy is downloaded beside yours. The formats, scoring and categories are
in [docs/competitions.md](docs/competitions.md).

#### Racing

*Sign up* (you can race your category or a harder one), then *Ride* when the
waiting room opens, 10 minutes before the start: the field by category and a countdown. Your
ride starts by itself on the race clock (in a time trial, at your own start time). The
leaderboard shows the overall and each category; click a rider to follow them with the
camera (*Back to me* or `Esc` to return). The elevation profile and the map show every rider.
*End ride* abandons (DNF); your ride is saved either way, with your place, which is updated
when the results are final.

**Racing bots on your own computer.** Nothing to set up: with no race server configured,
simbici runs one inside the app. Create an event a few minutes ahead with some bots per
category, sign up, and ride. Everything stays on this computer (`~/.simbici/race/`).

**Racing other people.** Everyone points simbici at the same race server: Events → *Race
server…* → its address. Anyone can create a **private ride** there, joined with its invite
code (Events → *Invite code* → *Join ride*). Riders' names, categories, W/kg, kit colours and
race positions are public on the server; weights and FTPs are not. Running a race server, its
limits, moderation and admin pages are in [docs/race-server.md](docs/race-server.md); the
design is in [docs/racing.md](docs/racing.md).

#### Watching a race

Anyone can watch, with nothing to do: no sign-up, no account and no
trainer or sensors. Open *Events*, pick the race and press *Watch*.
- Every competitor is drawn on the road, with the live leaderboard by category and the
  elevation profile and map showing the whole field.
- `←` / `→` switch the rider the camera follows; click a name on the leaderboard to follow
  that rider.
- The screen stays awake while you watch.
- After the finish, *Results* shows the overall, category, points, mountains and
  timing-point classifications.

To watch a race on a shared race server, point simbici at the same server first (Events →
*Race server…*). A race server takes up to 2,000 spectators per race, and riders who
signed up always get in.

#### Results

*Results* shows the overall, category, points, mountains and timing-point classifications:
for the road race, points for the finish and intermediate sprints and mountain points by climb
category; implausible numbers are capped and the result is marked *under review*. Your own ride
is saved with your place, updated when the results are final.

### Online accounts (in development)

`simbici accounts` is the start of a hosted service where riders keep a profile. So far a
rider can sign up with a name, an email address and a password, confirm the address through
a link sent by email, log in and out (on one device or all of them), change the password,
and reset a forgotten one by email. They can also sign in with Google or Microsoft, turn on
two-step login with an authenticator app, and see their devices and recent activity on a
security page. Online accounts are optional. Subscriptions are still planned.

- **Connect simbici**: save the accounts address under *Settings → simbici accounts address*
  and choose *Sign in*; the accounts site opens to approve this computer.
- **Rider profile** and **sync** (manual and optional): edit your profile on the accounts
  site, then *Compare profiles* and keep the online or the local values, field by field.
- **Passwords** need at least 15 characters; passwords that appear in a known data breach are
  refused.

The account site links to the Terms and Privacy policy at `/terms` and `/privacy`.
Private uploads do not enter community rankings. Use *Check online rides* in Rider
settings to find deleted copies and *Retry now* to resume a waiting upload.

Every step, the two-step login, the security page and your account data are in
[docs/accounts.md](docs/accounts.md). Running the service is in
[docs/accounts-server.md](docs/accounts-server.md).

## Training

Training works offline. Optional [progress sync](docs/accounts.md#sync-training-progress) shares
ride summaries, goals, awards and FTP history with your private account.
Add a [local rider for each person](#several-riders-on-one-computer) or a separate SIMBICI_HOME per rider. You can erase online progress from your account dashboard.
How FTP is estimated, how plans adapt and every achievement's rule
are in [docs/training.md](docs/training.md).

### Zones

Rider tab → **Training zones**: power zones as % of FTP (Coggan's 7 by default) and heart-rate
zones from your max or threshold HR. Each zone has one colour everywhere, and time in zone is
shown after each ride. See [docs/training.md](docs/training.md#zones).

### W′ balance and training numbers

The ride screen shows **W′bal**, how much of your anaerobic reserve is left. It also shows how
long it lasts at your current power and how many "matches" you've burned, and **TSS / IF / NP
so far**. After the ride you also get the variability index, efficiency factor and Pw:HR
decoupling. Set critical power and W′ in the Rider tab, or take them from the Progress tab's
critical-power fit. See [docs/training.md](docs/training.md#w-balance-and-training-numbers).

### Training & progress (optional)

Power curve, FTP estimates from hard efforts (you
accept them, or not), fitness / fatigue / form and weekly totals, and adaptive multi-week
training plans with today's workout one click away. Off by default: tick *Training & progress* in the Rider tab. While it is off nothing of it
shows and nothing extra is computed or stored. See
[docs/training.md](docs/training.md#training--progress-optional).

### Goals & achievements

On by default, in a box at the top of the Rider tab: weekly and monthly goals with a streak
that forgives one missed week a month, and 52 achievements, some of which unlock extras for
*Your look*. Untick *Goals & achievements* in the Rider tab to turn it off. See
[docs/training.md](docs/training.md#goals--achievements).

## Your data

**Ride history**: power, target, HR, cadence, speed and elevation every second. Per-interval
results (target vs. actual, % compliance, HR, cadence), NP / IF / TSS, charts. **TCX export with
one lap per interval.** Delete rides one at a time or several at once, in the app or with
`simbici activities rm ID...`.

**Test rides**: tick *Test ride* next to *Ride* and nothing is saved. The ride screen shows
*Not saved* the whole time. Nothing is uploaded, and the ride doesn't count towards progress,
plans or goals. Any ride can also be thrown away when you end it: *End ride* → *Discard*
deletes what was saved so far. In the terminal, use `simbici ride ROUTE --no-save`.

### Strava and intervals.icu

Every ride can go to Strava (as a *Virtual Ride*) and/or intervals.icu, by hand from the ride
summary or the activity view, or automatically after each ride (Rider tab). Climb times and PRs go
in the description.

- **intervals.icu**: copy your API key from intervals.icu → Settings → Developer into the Rider tab.
- **Strava**: Strava only lets apps upload through an API application, so create your own (free)
  at [strava.com/settings/api](https://www.strava.com/settings/api). Any name and website will do;
  set *Authorization Callback Domain* to `localhost`. Paste its client ID and secret into the
  Rider tab, save, then press **Connect Strava** and approve. The sign-in is stored in
  `strava_token.json` in simbici's folder and refreshed automatically.
- From the terminal: `simbici upload ACTIVITY_ID [--to strava|intervals]`.

### Backup & restore

Rider tab → *Backup & restore* → **Download backup** saves one `.zip` with your settings,
rides, routes, workouts, training plan and FTP history, goals & achievements, rider profiles,
your look and your own rider model. It holds a `manifest.json` (format version, simbici
version, date, and every file with its size and SHA-256). Map tiles, terrain, OpenStreetMap
and routing caches are left out (simbici downloads them again), and so is the training index
(rebuilt from the rides).

**API keys and tokens are left out** unless you tick *Include API keys and tokens*; anyone
with such a file can use them, so keep it private. To restore, choose the `.zip` under
*Restore*: simbici checks it and shows what it holds, then **Merge** adds what is new and
**Replace** moves your current data aside first (nothing is deleted). **Automatic backups**
(off by default) make one a week into a folder you choose. What is in a backup, how merging
works and the command line are in [docs/backup.md](docs/backup.md).

### Where things are stored

Everything lives in `~/.simbici` (`%USERPROFILE%\.simbici` on Windows). Set the
`SIMBICI_HOME` environment variable to move it.

| Path | What |
| --- | --- |
| `settings.json` | rider, trainer, devices, street-view and map-tile settings, API keys (readable by you only) |
| `routes/` | imported routes, shared by every local rider |
| `riders/rider-NAME/` | [another rider on this computer](#several-riders-on-one-computer): the same files as here, except the routes and `cache/` |
| `workouts/` | your workouts: imported or made in the editor (`.zwo` plus the parsed `.json`) |
| `activities/` | each ride as `.json` (every second + intervals) and `.tcx` |
| `cache/tiles/` | elevation and imagery cache: a route ridden once works offline |
| `cache/routing/` | road routing answers for the route builder and climb library |
| `profiles.json` | rider profiles (the JSON `profile_store`), including roster bots |
| `race/` | the in-process race server: events, results and their routes |
| `race_tokens.json` | your rider key, sign-up and event admin tokens and invite codes, per race server |
| `training/` | the ride index cache (training & progress, goals & achievements) and your FTP history (`ftp.json`) |
| `plan.json` | your training plan and how it has adapted |
| `motivation.json` | goals & achievements: your goals, the achievements you earned (date and ride) and the goal streak |
| `account.json` | your simbici accounts app token, if you signed in (Settings) |
| `companion.json` | phone companion: on / off, its port, paired phones (token hashes only) |
| `race-server/` | `simbici race-server`'s data (events, results, routes) |
| `models/` | optional: your own rider model, `rider.glb` (see *Your look*) |
| `before-restore-<date>/` | your data as it was before a *Replace* restore (see *Backup & restore*) |

`settings.json` holds your API keys, so it is readable by you only. How the local server keeps
other web sites out is in [docs/security.md](docs/security.md).

### Command line

```text
simbici                          start the app (same as `simbici serve`)
simbici serve [--sim] [--port N] [--host 0.0.0.0] [--no-browser]
simbici serve --lan              let a tablet or phone on your network open it (asks for a PIN)
simbici serve --rider NAME       start as this local rider, without being asked who is riding
simbici scan                     list nearby trainers / power meters / HR straps / controllers
simbici pair trainer ADDRESS     remember a device (roles: trainer, hr, power, controls, controls2)
simbici controller [ADDRESS]     test a Zwift Ride / Play / Click: print every button message
simbici route add FILE.gpx ...   import routes   (route list | route rm ID)
simbici workout list             (workout add FILE.zwo|.erg|.mrc|.fit | rm ID | import-zwift [DIR])
simbici ride ROUTE_ID [--sim] [--workout ID] [--erg WATTS] [--back] [--ghost best|ACTIVITY_ID|imported|imported-stops] [--ghost-pace PCT] [--no-save]
                                  ride headless with a live terminal dashboard
simbici activities               list saved rides   (activities rm ID... deletes them)
simbici upload ID... [--to strava|intervals]
simbici backup [PATH] [--include-secrets]
                                  everything in one .zip (see *Backup & restore*)
simbici restore PATH [--mode merge|replace] [--conflicts newer|both] [--yes]
simbici relay [--port 8766] [--behind-proxy]
                                  run a relay for group rides over the internet (on a server)
simbici race-server ...          host competitions for many riders (on a server; admin pages at /admin)
simbici accounts ...             run the online accounts service (on a server; in development)
```

The servers, with all their options, are described in [docs/race-server.md](docs/race-server.md) and
[docs/accounts-server.md](docs/accounts-server.md); developing and testing simbici in
[docs/development.md](docs/development.md).

## Map data and terms

- Elevation: [Terrain Tiles on AWS](https://registry.opendata.aws/terrain-tiles/) (SRTM, USGS,
  GMTED, ETOPO1, and others).
- Imagery: [Esri World Imagery](https://www.arcgis.com/home/item.html?id=10df2279f9684e4a9f6a7f08febac2a9)
  by default. Esri's terms allow it for personal, non-commercial use with attribution. To use a
  different provider (e.g. your own MapTiler key or EOX Sentinel-2 cloudless), edit
  `tile_sources.imagery.url` in `settings.json`; any `{z}/{x}/{y}` XYZ source works.
- Bing aerial imagery (optional): Rider tab → *Aerial imagery on the terrain* → `bing`, with a
  free [Cesium ion](https://ion.cesium.com) access token (Community plan, non-commercial use).
  Often sharper than Esri, though some areas were photographed in low sun with long shadows.
  Bing tiles are cached for 30 days, then fetched again.
- Buildings, road widths, bridges, guardrails and road surfaces: © OpenStreetMap contributors
  (ODbL), downloaded once per route from a public [Overpass API](https://wiki.openstreetmap.org/wiki/Overpass_API)
  server and cached. Turn it off under Rider (*Buildings, guardrails, bridges and road widths*).
- Buildings and building heights OpenStreetMap doesn't have: © [Overture Maps Foundation](https://overturemaps.org)
  (CDLA Permissive 2.0 / ODbL; national cadastres such as Spain's, footprints traced from imagery
  by Microsoft and Google, Microsoft and Esri building heights), read once per route from
  Overture's public buildings PMTiles archive (only the few tiles under the route) and cached;
  beyond 250 m, every building out to 1.5 km is drawn as a plain block and the streets go on
  past the side roads, so the towns around look built up.
  Turn it off under Rider (*Buildings and heights that OpenStreetMap lacks, from Overture Maps*);
  offline, the route shows OpenStreetMap's buildings with their mapped or typical heights.
- Route areas (country and region): © OpenStreetMap contributors, from
  [Nominatim](https://nominatim.org/), asked once per route when it is imported. Only the
  route's start, rounded to about a kilometre, is sent. Routes imported offline are listed
  under *Other* until the next time the list loads with a connection.
- The sample routes' road geometry comes from OpenStreetMap (© OpenStreetMap contributors, ODbL).
- Route builder: roads routed by [BRouter](https://brouter.de) from OpenStreetMap data
  (© OpenStreetMap contributors, ODbL); the road map is Esri's World Topographic Map (same terms
  as Esri's imagery). See [Services contacted, and when](docs/routes.md#services-contacted-and-when)
  for what is sent when.

## Trademarks

simbici is an independent project. It is not affiliated with, endorsed by or sponsored by
Zwift, Inc. or any other company named here. Zwift, Zwift Hub, Zwift Cog, Zwift Ride, Zwift
Play and Zwift Click are trademarks of Zwift, Inc. Wahoo and KICKR are trademarks of Wahoo
Fitness. Tacx and Garmin are trademarks of Garmin Ltd. or its subsidiaries. Elite, Saris,
Stages, Wattbike, TrainerRoad, Strava, intervals.icu, Mapillary, Google Street View, Bing,
Esri, Cesium and ANT+ belong to their respective owners. These names appear only to say
which hardware, file formats and services simbici works with. simbici uses no Zwift code,
artwork, worlds or routes. The `.zwo` workout format is read for compatibility, and none of
Zwift's own workouts are bundled. simbici doesn't get around the locks some devices put on
other apps.

## License

simbici is **source-available** under the [PolyForm Noncommercial License 1.0.0](LICENSE)
(`PolyForm-Noncommercial-1.0.0`). Copyright (c) 2026 Antonio Jimeno Yepes and Maika Vicente Navarro.

- **Free for non-commercial use:** personal riding, hobby projects, research, teaching, and use by
  charities, schools, public bodies and other non-profit organisations. You may read, change and
  share the code under the license's terms; keep the `Required Notice:` line and the license with
  every copy.
- **Commercial use needs a separate license.** See [COMMERCIAL.md](COMMERCIAL.md).
- **Contributing:** pull requests are welcome; contributors sign the
  [Contributor License Agreement](CONTRIBUTING.md) first, so the project can keep offering
  commercial licenses.

Because commercial use is restricted, this is not an OSI "open source" license.

Third-party code keeps its own license: Three.js (vendored in `simbici/web/vendor`: the r170 build,
Sky.js, and from the same release's examples `GLTFLoader.js` and `BufferGeometryUtils.js`) is MIT
licensed; Leaflet 1.9.4 (vendored in `simbici/web/vendor/leaflet`, for the route builder's map) is
BSD-2-Clause licensed; qrcode-generator (`simbici/web/vendor/qrcode.js`) is MIT licensed. The optional ANT+
support (`simbici[ant]`) uses openant (MIT) and pyusb (BSD-3-Clause), installed separately, not
bundled. Map
imagery, elevation data and routing services have their own terms of use (see the sections above);
a commercial license for simbici does not cover them.
