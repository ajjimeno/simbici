# Changelog

All notable changes to simbici. "Unreleased" lists what has changed since the last release,
compiled from the notes in `changes/` (see `changes/README.md`) whenever one is added; at each
release it becomes that version's section. Don't edit this file by hand.

## [Unreleased]

### Security
- Accounts service, race server and relay: the per-address limits (wrong passwords, sign-ups, reset mails, new rooms...) count an IPv6 visitor by their /64 network, not by the single address, which one connection can change at will. Behind a proxy that adds its `X-Forwarded-For` as a separate header line (HAProxy), the address is the proxy's entry, no longer one the visitor can make up, which also got past address bans.
- The app's page now tells the browser to run only simbici's own script files (Content-Security-Policy), a second line of defence behind the escaping of names from other riders and shared routes. Google's scripts are allowed only if you set your own Street View key; adding or removing it reloads the page.

### Added
- Bushes along the road: low shrubs 3–50 m off the road wherever the aerial photo shows scrub or a forest's edge, in the region's own colours (dark maquis, grey-green chaparral, fresher hedges). Up to 300 a tile on low, 800 on medium and 1500 on high; none on the tablet preset.
- Cliffs mapped in OpenStreetMap stand out as steep rock faces instead of the gentle slopes the elevation data smooths them into, and bare rock and scree areas look like stone.
- Rocky coasts: where the sea meets land with no beach and no town, the shore is dark wet rock with boulders along the waterline.
- The long bridges within 25 km of the route stand across the water like the skyline: the Golden Gate in its orange, hung from its cables between its towers, the Bay Bridge's two spans, San Mateo, West Gate. Decks are on piers at heights worked out from OpenStreetMap (bridge outlines' heights, the towers'), since it maps no deck heights.
- The towns around the route look built up: beyond the route's own buildings, every building out to 1.5 km is drawn as a plain block, with its height or floors where known and its roof coloured from the aerial picture, and the streets go on past the side roads to 1.5 km too (medium quality and up; from Overture Maps).
- Two flat sample routes by the sea, for easy and recovery rides: Melbourne's Beach Road (St Kilda – Mordialloc, 22.6 km, 45 m of climbing) and Castelló – Benicàssim by the beaches and the Vía Verde del Mar (16.2 km, 33 m). Ride them *Out and back* for about an hour and a half. Add them from the Routes tab (**Add sample routes**).
- The project website is verified with Google Search Console, so it can be submitted to Google.
- Summer-dry grass: in dry-summer climates (California, the Mediterranean, southern Australia, central Chile) open grassland turns straw-gold from late spring to the autumn rains, whatever season the aerial picture was taken in; tree canopy and scrub stay green.
- simbici from the handlebar: with a Zwift Ride or Zwift Play you can pick a route, ride, change anything on the ride screen, end and save without a keyboard or mouse. In menus and dialogs the d-pad moves a ring, A presses, B goes back, Y jumps to the main button and the shifters change tab. During a ride Z, which changed the camera like the d-pad's right, now opens the ride screen's controls (`"controller_buttons": {"z": "camera"}` brings the old one back). See docs/hardware.md, "Handlebar controllers".
- "Are you sure?" questions are part of the page instead of browser pop-ups, so the handlebar can answer them.
- Land cover from Overture Maps in the 3D view: orchards and vineyards near the road are planted in rows, mapped woods have trees whatever the aerial picture's colour, and fields, meadows, lawns and pitches get no trees or scrub guessed from the picture.
- Street furniture from Mapillary: with a Mapillary token set (Settings, street view), the street lamps, traffic lights, utility poles, road and warning signs, hydrants, bins, benches, street cabinets and zebra crossings that Mapillary's photos show, and OpenStreetMap doesn't map, stand by the road too. A setting turns it off; the data is cached per route and credited.
- Four new sample routes: Rocacorba (Girona's benchmark climb), Sa Calobra, Cap de Formentor along the cliffs to the lighthouse, and the Great Ocean Road from Lorne to Apollo Bay. Rocacorba is also in the famous-climb library.
- Choose a local rider with `python -m simbici.riders` to keep accounts, uploads and training separate on a shared computer, or start a temporary guest session.
- Many more buildings along the routes: the ones OpenStreetMap doesn't map are added from Overture Maps (national cadastres such as Spain's, and footprints traced from aerial imagery), with their height or number of floors where known. Along Castellón's coast this is about four times as many buildings as before, and twice as many on Melbourne's Beach Road.
- Piers, jetties and marina pontoons (a deck on posts) and breakwaters and groynes (big rocks) in the 3D view, from Overture Maps; crop fields get furrows along their rows, and orchards and vineyards bare soil between the rows.
- The sky has the weather of the route's place now (Open-Meteo, free, no key): as much cloud as there is there, grey and closed when it's overcast, a weaker sun and softer shadows under it, haze as far as one sees. Only the start's position, rounded to about 10 km, goes out; Settings can turn it off.
- Overhead power lines from OpenStreetMap within 600 m of the route: steel lattice pylons (taller for higher voltages) or wooden poles, with cross-arms square to the line and the wires sagging between them.
- Railways near the route: main lines, light rail, and metro above ground (BART at Rockridge, for example), from OpenStreetMap. They have rails on sleepers on a ballast bed, sit flush with the road at level crossings, run on viaducts on piers, and get masts where the line has overhead wires. Trees keep off the tracks. Sleepers are left out on the low quality setting.
- Snow where there is snow now: with the weather from the place on, the ground is white above the snow line Open-Meteo's snow depth gives at the start and at the top of the climb (Carson Pass all the way; Col de la Faucille from about 880 m today), thinner on steep ground, none on cliffs, and the verge is a ploughed bank of grey snow.
- Ride screen: a Devices button (`D`, or a click on a sensor warning) with a coloured dot per device, opening a panel with each device's state, its latest number, how long since it last sent data, and Reconnect, while the ride goes on.
- Amusement parks have their rides: roller coasters on wooden trestles or steel columns, spinning and umbrella rides, swing and drop towers, big wheels, carousels and swinging ships, from OpenStreetMap (Luna Park at the start of Beach Road, for one).
- Steep ground (road cuttings, crags) is drawn as rock, with ledges and fissures on the face itself, instead of the aerial photo smeared down it.
- A fresh install starts with six sample routes, so there is something to ride straight away: the Vilafamés loop, the Berkeley Hills loop, Old La Honda, Half Moon Bay – Pescadero, the Col de la Faucille from Gex and Falls Creek.
- Routes tab → Add sample routes: adds the other sample routes simbici comes with (34 in all) that aren't in your list yet.
- The sea, lakes, rivers and beaches in the 3D view, from Overture Maps' base map: the water is blue (the sea laid flat at sea level, with a pale line of surf on the shore), beaches are sand, and no trees or bushes grow on either. Offline, the sea is where the elevation tiles read 0 m. New setting: "Sea, lakes, rivers and beaches (Overture Maps)".
- A project website at https://ajjimeno.github.io/simbici/, built by GitHub Pages from the README and the guides in `docs/`, with a sitemap, so search engines can find simbici.
- A **Side** button on the ride screen swaps the side of the road, like the `L` key: for touch screens and the handlebar.
- Local riders share the downloaded terrain, imagery and buildings: a route is downloaded once per computer, not once per rider.
- Website: a 30-second video of simbici on the landing page (a road race, real roads in 3D, the route builder drawing a route, the velodrome, workouts), and "free cycling simulator" in place of "free bike simulator".
- A city's towers stand on the horizon: every building of 60 m or 20 storeys and more within 25 km of the route is drawn as a plain tower in the haze (Melbourne's from Beach Road), from OpenStreetMap.
- Theatres and cinemas have a front: glass doors under a lit marquee, a vertical blade sign and pilasters, in cream render unless their colour is mapped; a big theatre gets a domed tower at each end of its front (the Palais at St Kilda, for one).
- Towns in the 3D view: pavements with a kerb along the road where it runs between buildings, the ground between closely set buildings paved (squares and pedestrian streets always; parks, gardens and pitches stay green, from Overture Maps), and no trees guessed from the aerial picture in built-up blocks, where they were mostly building shadows.
- Wall colours from street photos: with a Mapillary token set, buildings that OpenStreetMap gives no colour take the colour their walls show in Mapillary's photos along the route. Shaded walls are corrected for the blue skylight, and blue reflections are ignored. The colours arrive in the background the first time a route is opened, are cached, and can be turned off in Settings.
- "Who's riding?": several people can share one computer without the command line. The button with your jersey at the top of the menu switches rider or adds one, and simbici asks when it starts once there are two. Each rider has their own settings, rides, goals and accounts; routes are shared. `simbici serve --rider NAME` starts as one directly.

### Changed
- The haze thins with height, as the air does: from high on a long climb the distant mountains are clearer, and looking down the valleys keep more of their haze. At the route's start, where the weather's visibility is measured, it is as before.
- The ground within 50 m of the rider is sharper: grass gets tufts (dark clumps, lighter yellow-green tips) and bare ground a fine grit, where the aerial photo was a smooth smear.
- The clouds cast shadows: patches of shade drift over the hills, roads, trees and buildings with the wind, sharp in sunshine and gone under a closed grey sky.
- California's coast ranges (the Santa Cruz Mountains west of the bay, Marin, Big Sur, the north coast) are drawn as redwood and Douglas fir forest with tanoak and madrone, not oak woodland. Redwoods are 35 to 60 m tall, with a narrow crown high on a bare trunk. Inland hills such as Diablo and Hamilton keep their oaks.
- Where the ground falls away beside the road (a road built out from a mountainside, the outside of a hairpin), an embankment now runs from the road's edge down to the ground, so the road no longer hangs over the hillside (Sa Calobra, Cap de Formentor, Mt Buller).
- Rain and snow now fall around you when the weather at the route's place has them (from Open-Meteo): rain in streaks, snow in slow, drifting flakes, more of them the heavier it falls.
- Race server: when closing a rider's old, refused or banned connection fails, the reason is in the log (it was dropped silently).
- Ride screen and phone companion: each number (power, heart rate, cadence, speed, distance, time, incline, W′bal, TSS, ghost) has an icon in its own colour; on narrow screens the icons stay when the labels go.
- The incline number and its % are larger.
- The power zone is clearer: a badge in the zone's colour with its name ("Z3 Tempo") and, under the watts, every zone's colour with the current one lit. A workout's target shows its zone badge and colours the workout panel's edge.
- Country lanes and residential streets have no painted edge lines or centre dashes, as on the real roads; a road whose OpenStreetMap `lane_markings` says otherwise keeps or loses them accordingly.
- Real wind (a setting, off by default): the place's wind now slows you into a headwind and pushes you with a tailwind, depending on which way the road points; the trainer feels it, and the label under your speed shows it. Never in races or group rides.
- The sea, lakes and rivers near the rider move: two ripple layers drift across each other with the wind, and the light glints here and there off their crests.
- Cars now come the other way on the road you ride, in the other lane: about one every 160 m at 40 km/h in towns, one every 600 m at 70 km/h on open roads, and rarely on narrow lanes. Only when riding alone (a group or race spreads across the road).
- A setting turns the cars off (Settings: "Cars: parked in towns and coming the other way"); on by default.
- Towns have parked cars: along the kerbs of the side streets, and of the road you ride where it is wide enough to leave the riders' lanes clear. Not at junctions, marked crossings, bridges, tunnels or the start and finish, and not on wide through roads.
- Steel pylons are latticed all the way up, with crosses on every face, their cross-arms braced up to the body, and insulator strings the wires hang from. Before, they had only legs and three frames, and from the road they looked like two bare poles.
- Facades look like the region the route is in: tall windows with roller blinds half down, iron rails and wooden double doors around the Mediterranean; timber siding, white-trimmed sash windows, shutters and panelled doors in North America; wide aluminium windows in Australia.
- Rider type on the Progress tab: sprinter, puncheur, pursuiter, time-trialist or all-rounder, from your best 5 s, 1 min and 5 min and your FTP, each shown in W/kg on Coggan's power profile scale.
- The road no longer stops dead at the ends of a route: the 3D view draws it on for 250 m past the top of a climb (and before the start). It follows the real road where OpenStreetMap maps one going on, otherwise it runs straight on, and it lies on the terrain. The U-turn at the top of an out-and-back (and back at the start when it repeats) is now a smooth half circle across the road, as wide as the road allows, instead of a spin on the spot.
- The road's edge crumbles, with the verge's dirt over it, ragged along the road: wider on a country lane with no paint, short of the edge line where there is one. Now and then a few metres of one lane are relaid, darker or paler than the rest.
- Scrub, heath and maquis grow low shrubs instead of tall trees, and trees near the sea stay low: mostly shrubs within 100 m of the shore, shorter wind-bent trees out to 200 m. Pines and firs still stand tall by the shore.
- Open coasts are no longer wooded to the shore: within 250 m of the sea, where the map marks no wood, most of the dark-green patches in the aerial picture are now scrub or open ground, as the wind and salt keep them. Mapped woods by the sea (pinewoods, cypress) stay.
- Cycle paths and pedestrian streets beside the route are drawn as pale paving, not as black asphalt roads: a greenway beside the road no longer looks like a wide black band (Castelló–Benicàssim).
- The project website has a new landing page: a full-screen hero, the road, race and track screenshots, the features, and how to get it in two minutes. The guide pages share its dark look.
- Trees follow the season and the snow: deciduous trees (beech, maple, and the street and park trees where those are deciduous) are bare between leaf fall and leaf-out, by the date and the hemisphere; the evergreens carry snow above the snow line only after a fresh fall (Open-Meteo's snowfall over the last two days), since branches shed it within a day or two.
- Towns have people on the pavements beside the road you ride: most walking up and down, legs swinging, the rest standing facing the road, in all sorts of clothes. A setting turns them off ("People on the pavements in towns"); on by default.
- Forests have the region's trees, mixed by altitude: Aleppo-style pines and oaks around the Mediterranean, oak woodland and grey pines in California, beech below spruce and fir in the Alps and the Jura, conifers in the Pacific Northwest and the north, eucalypts in Australia. Before, everywhere but Australia had firs. Same number of trees, so no slower.
- Trees sway in the wind: the crowns lean downwind and rock in slow gusts, each tree in its own rhythm, more in a strong wind. The wind is the place's own (Open-Meteo), and the clouds now drift with it too.
- When it rains at the route's place (the weather from Open-Meteo), the roads are wet: the asphalt darker, the grey sky shining on it looking along the road, and puddles off the wheel tracks.
- Workout execution score: after a workout, a score of 0-100 for how well you rode it, and one for each interval — time within 10 % of the target, and how close each interval's average came. The hard intervals count most.
- Progression levels on the Progress tab: a level of 1-10 for endurance, tempo, sweet spot, threshold, VO2max and anaerobic, from the workout intervals you rode well over the last 90 days; longer and more time in a zone raise it. Old rides count too.

### Fixed
- The START and FINISH arches now stand square across a straight stretch of road, as wide as the road. They used to sit askew over a junction where a route begins or ends with a turn or a short spur, as on Mt Donna Buang.
- Motorways and trunk roads are drawn up to 400 m from the route, not only 150 m: Hwy 24 now runs beside the BART line at Rockridge instead of leaving grass where the freeway should be.
- Climbs take as long as their slope says. Route distances are measured on the map, but the road speed was added to them as if the road were flat, so steep climbs went by too quickly (0.8 % at 13 %, 3 % at 25 %). You, pacers, race bots, pacer finish-time plans, the race speed check, race finish times and the wait-for-me lead now move along the map at the road speed times cos(slope); the speed shown is still the road speed.
- Ground under dense forest, where the aerial photo has its shadow baked in, is drawn as a dark forest floor instead of black (the bank beside the Great Ocean Road).
- Derny pacing: the derny picks you up on its wheel. It measured the gap to you a tick late, seeing you about 2.5 m closer than you were at 36 km/h, so it wound up with you still 4-5 m back: a rider holding a steady power (the simulator's rider, or riding steadily at the zone 2 target) never got on and had almost no shelter. It now winds up once you are within 1.8 m, where the shelter is.
- Devices show their name with their address: the name is kept when you pair a device, so after a restart it no longer shows only the Bluetooth address, and a device known by its address alone reads its name from the device when it connects.
- The ground near the rider was snow-white on every route since the snow came in: it now has snow only above the day's snow line, as the far ground had.
- Forests reach the road: a tile with more forest than its tree budget no longer fills only its northern part and leaves the rest bare. The trees within sight of the road come first, and the rest spread over the whole tile.
- Trees line the road on winding climbs through dense forest: a tile's trees go to the forest nearest the road first, band by band, instead of a thin scatter over everything in sight of it. Roads lined with houses (Old La Honda) no longer lose their roadside trees: a town's trees are chosen the same way, and those past its share stand with the forest instead of being dropped.
- Street furniture from Mapillary's photos comes once per thing: Mapillary places the same utility pole, lamp or bin a few metres differently from different photos, so streets like Berkeley's had a pole every few metres and signs in pairs. Each kind is now counted once within the distance such things really stand apart (poles 20 m, lamps 15 m, bins 20 m, hydrants 30 m, signs 8 m); routes already downloaded fetch it again once.
- A place the route passes twice is drawn at one height. The elevation is smoothed along the ride, so the end of a loop could come out metres above its start (the Vilafamés loop: 5.5 m), and its road was drawn as a slab over the rider at the start. The two passes now meet, eased in over 300 m; the riding grades are unchanged.
- Races: A on the handlebar in the waiting room no longer starts your ride before the gun (the keyboard and the Start button already waited).
- Pacers: a quick double click on a pacer's ✕ removes that pacer only, no longer the next one too.
- A side road's edge lines and centre dashes stop at a junction instead of running across the road they meet (the cross street at the Berkeley Hills loop's start).
- Turning around from the handlebars (↓ twice): the U-turn now begins where the rider is, as a half circle across the road, instead of first riding on and swinging out. The rider no longer looks up to 20 % faster than the ride for the next 80 m; the turn adds about 5 % over the next 150 m.
- One Ctrl+C quits `simbici serve` at once: it no longer waits for a map or scenery download still running in the background (which could take minutes and needed several Ctrl+C).
- Races on the road: the riders' name tags are sized for the camera of the frame they are drawn in. When the camera jumped (a new camera mode, following another rider), one frame showed them at the wrong size, a near one filling the screen.
- Race servers with simbici accounts: a rider who signed in again while the server was checking sign-ins at the start is no longer withdrawn because of the old sign-in, and a race cancelled or ended during that check no longer disconnects riders with an error.
- README pictures: the routes, look and activity screenshots show the simbici name (they still showed the old name). The screenshot script's saved ride is whole again: it was ridden on the script's event loop, where a checkpoint written after the final save replaced it with its first minute.
- No redwoods on the ocean bluffs: within 300 m of the sea they give way to coastal scrub and smaller conifers, as along CA 1 south of Half Moon Bay.
- Local riders: the route builder remembers each rider's last map view separately, and never a guest's.
- Remove copies removes nothing when a rider's race list can't be read, instead of risking a route copy a race still needs.
- Roads and pavements in towns no longer stand on walls above the ground. Where the elevation data is lower than the road, the ground beside it now comes up to the road, and out to a pavement's outer edge, by up to 2.5 m (Mt Hamilton's start, Rockridge). Bridges still span open ground.
- One zebra crossing is no longer drawn two or three times in a row. Mapillary detections of the same crossing a few metres apart count as one, and crossings stay at least 12 m apart.
- The 3D road sits on the terrain. The ridden elevation profile is smoothed over hundreds of metres to get realistic gradients, which lifted the foot of a climb several metres above its valley, so the road stood on walls (Mt Hamilton's start stood 7 m up). The drawn road now follows the elevation model under it, lightly smoothed, and keeps its height across bridges and tunnels. Distance, gradients and climbs as ridden don't change.
- The road is no longer buried under the ground: over the 41 sample routes 32 km of it lay under a raised hillside or embankment (up to 14 m at Sa Calobra; the start of Kings Mountain from Woodside, where the rider stood on grass). The ground is now cleared from edge to edge just under the road after the embankments are built.
- Riding a cycle path beside a road, the road is drawn again: a road running alongside the route was taken for the road being ridden and left out, showing only the aerial photo there.
- When OpenStreetMap's servers were busy the first time a route was opened, the ride had no buildings for the rest of the session; the 3D view now asks again a few minutes later.
- The project website shows its share picture when a link to it is posted.
- A building whose ground falls away behind it stands on the ground at its street side: shop fronts and doors are no longer sunk below the street (the walls reach down to the lowest corner).
- Side roads lie on the ground where it folds (the edge of a cutting, a crest): the terrain no longer pokes through them in jagged patches, and beside a road in a cutting they no longer run under the bank.
- Road signs seen in Mapillary's photos look like the region's: in North America a regulatory sign (a speed limit, no parking...) is a white plate and a warning a yellow diamond, instead of Europe's red-rimmed disc and triangle everywhere. No-entry signs (a red disc with a white bar) and one-way signs (a black plate with an arrow in North America, a blue square elsewhere) are drawn as such. Routes already downloaded fetch their street furniture again once.
- The website's guide page (the README) is published at README.html, with its links pointing at the site's pages.
- The website's guide page (the README) is published again next to the landing page.
- A ride started straight after picking its route no longer begins on blank ground. Ride waits up to 15 s ("Loading the road…") until the ground under the first 300 m has loaded.
- The street a route starts or ends in runs right up to the start and the finish, instead of stopping 10 to 14 m short and leaving bare ground behind the start line (College Avenue at the Berkeley Hills loop's start).
- Very steep climbs: modest watts no longer stall the bike at 0 km/h. The force the pedals push with was capped below 3.6 km/h, so 150 W up 20 % (3.2 km/h) or 200 W up 25 % (3.4 km/h) slowed to a standstill. The speed now comes from the energy the pedals add each step, exact from a standstill with no cap, so every climb rides at its steady speed. Pacers and race bots ride the same physics.
- The handlebar d-pad couldn't reach Repeat, Pacers, Test ride and Ride under a long route list.
- Tunnels are no longer ridden as climbs over the hill above them: on routes whose heights come from the elevation model, the road now runs level from one portal to the other (OpenStreetMap tunnels), and the 3D view draws the tunnel with its lights instead of cutting the hill open.
- Stopping simbici (Ctrl+C) with a page open no longer waits up to a minute.

## [0.3.0] - 2026-12-18

### Security
- Accounts service: the mail server settings (server, login and From address) refuse line breaks and other control characters on every Python version, and the From address must be exactly one address, so an administrator's form can't add mail headers or SMTP commands. Mail with a line break in its recipient or subject is never sent.
- Race servers ignore a category sent in a rider's own profile, so riders can no longer enter an easier category than their W/kg allows.
- A rider who joins a road race late now starts at the line instead of appearing kilometres down the road on their first report.
- Race servers flag riders who go further than their reported power can take them (with room for drafting and descents) and put their results under review; operators can also hold such riders to that distance (`speed_power_action: clamp`).
- On race servers that use simbici accounts, a rider must send their sign-in to join a race, so a disabled account can't race by leaving it out; sign-ins are only checked for real entries and are rate-limited per address.
- The group ride relay limits the routes it keeps in memory and the new rides one address can open, and makes room by dropping the longest-empty ride instead of turning everyone away.
- Spectators can no longer fill a race and lock its riders out: they have their own limit and entrants always get in.
- Other web sites open in your browser can no longer control simbici: the ride connection and every request that changes something must come from simbici's own page, opened as 127.0.0.1 or localhost.
- simbici only answers to 127.0.0.1, localhost and this computer's own name (and its network addresses with `--lan`), so a site can't reach it by pointing its own name at your computer and read your API keys.
- Requests that change something must send JSON or a file upload, so another site can't slip them in as plain-text form posts.
- Profile store, network PIN and network secret can now only be changed in settings.json, and the settings page no longer gets the network secret.
- With `--lan`, wrong PINs and group codes are limited even when many are sent at once: 5 per device and 30 overall every five minutes.
- settings.json, which holds your API keys, is now readable only by you, and so is the simbici folder; simbici fixes older files when it starts.

### Added
- Accounts service: owners can set the mail server (host, port, encryption, login, password, sender) at /admin/mail without a restart, and send themselves a test email. Saved settings win over the environment's, field by field, and the page shows where each value comes from. The password is stored encrypted and never shown again.
- Accounts service: /admin warns when mail still goes to the local test inbox, so confirmation emails aren't really going out.
- Accounts service: /admin lists every account, 50 a page, with filters (email not confirmed, disabled, administrators, two-step login on or off) and sorting by creation or last login.
- Accounts service: administrators can invite someone by email (they choose their password from the link), send a new confirmation link, mark an address confirmed, move an account to a new address (it moves once the new inbox confirms), and delete an account after typing its email address.
- Accounts service: administrators can make other accounts administrators from the admin pages, and take the role back. The owners named in SIMBICI_ACCOUNTS_ADMINS keep their role whatever the pages say, only an owner can change an owner's account, and every administrator still needs two-step login.
- ANT+ support through a USB ANT stick: FE-C smart trainers (with control), power meters, heart-rate straps and speed/cadence sensors. Install with `pip install "simbici[ant]"`; see the README for setup on each system.
- Choose which device records your power (power meter or trainer), and pair a separate speed/cadence sensor.
- Backup & restore (Rider tab): download one file with your rides, routes, workouts, plans, goals, achievements and look. Restore it on any computer with a preview, choosing to merge or replace (your current data is kept in a dated folder first).
- API keys and sign-in tokens are left out of backups unless you tick "include API keys and tokens".
- Optional weekly automatic backups to a folder you choose, plus `simbici backup` and `simbici restore` commands.
- Nine San Francisco Bay Area sample climbs: Mt Diablo from the south (South Gate) and the north (North Gate), Mt Hamilton to Lick Observatory, Mt Tamalpais East Peak, Old La Honda, Kings Mountain, Tunitas Creek, Montebello and Mt Umunhum.
- A Berkeley Hills sample loop: Rockridge, Claremont Ave and Tunnel Rd up to Skyline Blvd and Grizzly Peak Blvd, then down Centennial Dr into Berkeley and back along College Ave (23.1 km, 486 m of climbing).
- Buildings closer to the real ones: roofs follow OpenStreetMap's roof:shape (flat, gabled, hipped, half-hipped, pyramidal, skillion, gambrel, mansard, round, dome, onion), roof:height / roof:levels, roof:orientation and roof:direction, over any footprint, not only four-cornered houses. Unmapped roofs are guessed from the footprint, the kind of building and the region (pitched houses and barns, flat blocks, shops and big buildings).
- Facades have a row of windows on every storey and a door on the side facing the road, in brick, stone, plaster, timber, concrete, glass or metal from building:material (or what is usual for the kind of building and the region), tinted by building:colour; roofs in tiles, slate, metal, shingles, thatch or copper from roof:material and roof:colour. Everything is still one draw call; at low and tablet quality buildings stay plain colours.
- Building parts (min_height, building:min_level, building:part) are drawn instead of the outline where mapped, churches get a bell tower (a spire when tagged) unless their tower is mapped, and barns, sheds, garages, greenhouses, apartments, offices and industrial buildings each look like what they are.
- Building heights OpenStreetMap doesn't have come from Overture Maps (Microsoft and Esri heights, national cadastres' storeys), downloaded once per route and cached. Turn it off in the Rider tab ("Fill missing building heights from Overture Maps").
- A changelog: every update now lists what changed for riders, collected into CHANGELOG.md at each release.
- Climb signs: on every categorised climb a roadside plate every kilometre (every mile in imperial units) shows the distance to the top and the average grade of the next kilometre, with the coloured band of the French and Spanish mountain passes (green, blue, red, black). At the top a summit sign gives the climb's name and altitude, and a chequered line with "KOM" ("GPM" in Spanish) is painted across the road. Out and back and repeated rides show the signs of each way up; on the way down you see their backs.
- Braking for bends: on descents the rider now slows down before tight bends instead of flying through hairpins at 80 km/h (a 20 m hairpin is taken at about 33 km/h). The speed shown, recorded and used for distance follows it, and pacers brake for the same bends. Your power and the trainer's resistance don't change. Turn it off in the Rider tab ("Brake for corners on descents") for free speed. Races are unchanged: every racer and bot keeps free speed.
- The rider leans into bends in proportion to speed, the chase camera banks slightly with it, the hands go to the drops while braking, and a soft brake sound plays.
- Climb milestones: on categorised climbs, the climb panel's bar has a tick every 10 % (lit once passed), and each time you pass one a short badge shows how much of the climb is left and, when you have a best time, how you stand against it ("30% · 2.1 km to go −0:15 vs best"). At the top: "Summit! 12:34 (PB −0:15)".
- Rider tab → Climb milestones: Off, On (visual) or On with voice (spoken in your language and units while Sound is on, never in races), every 10 % or every 25 %. The phone companion shows them too.
- Each milestone shows once per climb: riding back down or wobbling around a mark does not repeat it.
- Col de la Faucille sample climbs (Ain, France), both sides: from Gex on the D1005 (11.0 km, 690 m, Cat 1, to 1,322 m) and from Mijoux on the D936 (8.3 km, 332 m, Cat 2).
- New sample route `desierto-de-las-palmas-loop.gpx`: both sides of the Desierto de las Palmas in one ride, up from Castelló, down to Benicàssim, back up and down to the start (32 km, 746 m, two Cat 2 climbs).
- The race server guide has a step-by-step HTTPS setup for race servers, relays and the accounts service: Caddy or nginx, systemd units and how to check it works. HTTPS is recommended, not required.
- ERG mode eases the target when your cadence drops, so you no longer stall against the trainer, then ramps back smoothly once you spin up again.
- Stopping dead in ERG releases the resistance so you can get going again, and the HUD tells you to spin up.
- Big step-ups in a workout are spread over a few seconds instead of hitting all at once.
- Settings: turn ERG easing on or off and choose the low-cadence threshold, the ramp-back time and the step-up ramp.
- Rides record when ERG was eased, so a missed interval shows up as eased rather than as a weak effort.
- The simulated trainer now stalls in ERG at low cadence like a real one, so you can try the easing without hardware.
- simbici now speaks Spanish as well as English. Rider → Language picks Automatic (your browser's language), English or Español, and the app switches at once without reloading.
- Everything is translated: the menus, the ride screen, workouts and the workout editor, the route builder, Progress, goals and achievements, devices, group rides, events and races, and the phone companion, which follows the phone's language.
- Numbers and dates follow the language, so Spanish uses a decimal comma.
- Error messages from simbici, such as a failed import, upload or race sign-up, appear in your language.
- The accounts site and its emails come in Spanish for Spanish browsers. Add `?lang=es` or `?lang=en` to an address to choose the language yourself.
- Translators: CONTRIBUTING.md explains how to add a language, and a check stops a change from leaving a language incomplete.
- Imperial units: Settings → Units shows distances in miles, heights and climbing in feet, speed in mph, weights in pounds and temperatures in °F. It starts from your browser's language and region (US English gets imperial, everyone else metric), and your own choice wins.
- The whole app follows it at once without reloading: the ride screen and its elevation profile, the route list and route builder, ride summaries and history, Progress, races and leaderboards, pacers, goals and achievements, and the phone companion.
- Weights, goals, pacer speeds and race timing points are typed in the units you chose. Everything is still saved metric, so rides, routes, exported files and backups are unchanged, and saving a form without touching a value never changes it.
- W/kg, power, heart rate and gradients (%) stay as they are.
- Race someone else's ride as a ghost: import a GPX, TCX or FIT file with times (a friend's ride, a pro's stage, your own Garmin or Strava ride) and pick it under *Ghost*. It rides its moving time, or with its stops as a second choice.
- Slow any ghost down to 50–95% of its speed beside the ghost choice, or with `simbici ride --ghost-pace`.
- Routes can be imported from FIT activity files.
- The screen and the computer stay awake while you ride: no screensaver or display sleep in the middle of a long ERG workout with no keyboard or mouse input. This covers riding, pausing, a race's waiting room and watching a race, and ends when the ride does or simbici quits.
- Rider tab → "Keep the screen awake while riding", on by default, turns it off.
- A browser on another device that opens simbici over the network by IP can't keep its own screen on; the Rider tab says so there. The computer running simbici still stays awake.
- Four more sample routes: Mt Baw Baw (from the Gantry), Mt Buller (from Mirimbah) and Lake Mountain (from Marysville) in Victoria, and a 49 km loop from Castelló through Sant Joan de Moró, Vilafamés, la Pobla Tornesa and Borriol on cycling-legal roads.
- The rider dashboard shows cycling metrics, a jersey preview, connected apps and the last profile sync.
- Riders can grant a computer profile access, compare saved settings and copy selected fields in either direction. Country and region stay private unless enabled.
- Profile sync uses the rider's body height from the look editor, so the 3D rider and the online profile agree. That height is typed in inches when imperial units are on. Names copied from the account are cut to the 24 characters shown on the road.
- Riders can grant a connected app separate access to private ride history for the last 30 days. Sharing route coordinates requires an additional choice.
- Account data downloads include stored activities. Deleting the account removes its online rides.
- Upload a saved ride to your simbici account or opt in to automatic uploads. Temporary failures retry after a restart.
- Review the last 30 days of private rides, charts and workout intervals on the accounts site.
- Opt in to private progress sync across computers for goals, achievements, streaks and FTP history.
- Review earned looks, long-term training totals, power bests and completed route records on the accounts site.
- The HUD warns, naming the sensor, when power, cadence, heart rate or the trainer stop sending data or disconnect, and the warning clears when the data comes back.
- Sensor dropouts are kept with the saved ride and listed in the ride summary, and the missing stretches no longer drag down normalized power.
- Auto-pause (on by default, Settings): the ride clock, the workout timer and the recording stop when you stop pedalling and start again when you pedal; races and group rides never auto-pause.
- Average power is now over moving time, and the ride summary shows moving time and time auto-paused.
- Optional spoken workout cues: the next interval ten seconds ahead, a 3-2-1 countdown, halfway, the last interval and the end of the workout, with a voice and volume of your choice or beeps instead.
- The ride screen shows the route's name at the top left of the elevation profile, and how much climbing is left beside the distance to go ("47.2 km to go · 820 m ↑ left"). With laps until you stop, it counts to the end of this lap; out and back, to the end of the way back. It is worked out the same way as the route's total climbing, so at the start it matches the route list.
- Things by the road from OpenStreetMap: street lamps, traffic lights, stop and give-way signs, benches, bus stops and shelters, fences, walls and hedges, and zebra crossings painted on the road. A lamp or sign mapped in the middle of the road stands at its edge. Each route's map data downloads again once to get them.
- Repeat a solo ride: the "Ride back down" tickbox is now a Repeat choice beside the Ride button. A point-to-point route can be ridden once, out and back, out and back 2 to 5 times, or until you stop; with two or more, "End at the top" leaves out the last way down for hill repeats.
- Loop routes can be ridden for 1 to 5 laps or until you stop. A loop now ends after one lap unless you choose more (a workout on a loop keeps going until you stop, as before). Your choices are remembered, and "Ride back down" carries over as "Out and back".
- The line above the Ride button shows the total distance of what you picked. While riding, the HUD shows the lap ("Lap 2/3") and the distance to the finish; the ride ends, saves and shows its summary at the finish, which records the laps ridden.
- Every repeat of a climb counts: climb milestones and the climb panel come round again, the best time is kept and the ride's climb table shows how many times you rode it. Ghosts, pacers, the elevation profile, the map and the 3D view follow each repeat, and a longer earlier ride can be raced as a ghost, timed at this ride's finish.
- Shops, cafés, bars, bakeries, banks and pharmacies mapped in OpenStreetMap get a shop front on their building's street side: big windows with the door in the middle and a coloured sign band. Cafés and food shops also get a striped awning, and some other shops do too. Each route's map data downloads again once to get them.
- The roads around you are drawn in 3D: side streets, junctions and nearby roads within about 150 m of the route, at their mapped width and on the ground. Main roads have lane lines, gravel tracks look like gravel, and a road meeting yours joins it at a filled junction. Trees no longer stand on them. Each route's map data downloads again once to get them.
- The name (or number) of the street or road you're riding, from OpenStreetMap, on a street sign above the profile.
- Test rides: tick *Test ride* before riding and nothing is saved, uploaded or counted towards progress and goals. The ride screen shows *Not saved* throughout. `simbici ride --no-save` does the same in the terminal.
- *End ride* now asks whether to save the ride or discard it. Discarding deletes what was saved during the ride. The ride summary also has a *Delete* button.
- Trees mapped in OpenStreetMap (street trees, park trees, tree rows) stand where they are mapped, broadleaf unless mapped needle-leaved, at their mapped height.
- Towns get broadleaf trees instead of the hills' pines and firs, and no countryside marker posts by the road.
- On the velodrome you now ride a track bike: no brakes and no gears, one chainring and one sprocket sized from the gear you picked with the chain running straight, a steep frame with a short rear triangle and horizontal track ends.
- The bars and your position come with the event: on aero extensions with your forearms on the pads, low and narrow, for the pursuits, the kilo and the hour; in the sprint drops for the flying 200 and the 500 m; behind the derny and on free rides in the drops or on the tops.
- Track kit: a one-piece skinsuit in your jersey's colours and design, with short or long sleeves, a long-tailed aero helmet for timed events with an optional visor, your road helmet for derny and free rides, and optional overshoes.
- Your look has a Road / Track switch in the Rider tab. The track look is kept separately and chooses the helmet and wheels for timed events (rear disc and tri-spoke front by default) and for bunch rides (a spoked pair by default); you can change both. Looks saved before this get a track look from their road colours, and older versions of simbici in a group ride simply see your road look.
- The derny is now a proper derny: a small motorbike with a long, low frame, a little engine, the roller behind the back wheel and wide swept-back bars, ridden by a driver sitting bolt upright in black leathers and an open helmet, who now and then looks back at you.
- Track mode: a new Track tab puts you on a 250 m indoor velodrome, with banked bends up to 42°, the black, red and blue lines, the 200 m and pursuit lines, the côte d'azur and an empty, brightly lit arena. Your rider leans with the banking; the camera switches between chase, trackside, infield and a view from the stands.
- Fixed gear: before each ride you pick a chainring and sprocket (44 to 66 × 12 to 18), shown with its development, gear inches and the speed it gives at 100, 120 and 140 rpm. There is no shifting and no coasting: the trainer resists as if the chain were on that gear, the cadence follows the speed, and if your legs slow while the bike is still rolling, the bike slows with them.
- The trainer always feels a flat track: the banking is never sent as a slope. A track bike on wooden boards in still indoor air has less drag and rolling resistance than a road bike, and in a standing start part of the effort of getting the bike moving is added to the resistance. You can change all of this in the Track tab under "Track bike".
- Timed events: the flying 200 m (with 1.5 to 3.5 wind-up laps, timed from the 200 m line), the 500 m and the kilo from a standing start with a countdown, the 3 km and 4 km individual pursuits from the pursuit line, and the hour (or 10, 20 or 30 minutes). The panel shows your lap, laps to go, the lap time, your splits and your gap to your best, live, with your best ride as a ghost. Results show your time, average speed, splits, power and whether you set a new best. The Track tab lists your bests for each event.
- Derny pacing (tras moto): ride behind a derny that holds a set speed and winds up every few laps. On its wheel you save up to about 60% of your air drag, and the shelter fades as you drop back. Every few laps it pulls up the track for a sprint lap, then comes round and paces you back on. The gain-a-lap drill lets you attack off the derny and try to gain half a lap or a full lap on a bunch, which is shown as a marker on the track.
- The derny can also pace you by power instead of speed: at your zone 2, at a % of your FTP, or step by step through any workout in your library. It warns you a few seconds before each step. With cruise control on, it adjusts its speed slowly to your real power, by at most 0.5 km/h a lap. ERG is off, because your power comes from following the wheel. Session presets of 45, 60, 90 and 120 minutes are included.
- Free ride / workout: ride laps of the velodrome with no clock, alone or with any workout, with ERG or by feel just as on the road. In ERG the trainer holds the power whatever your legs do, so the cadence shown is your real cadence, not one worked out from the gear.
- Track rides are saved in your history as track activities, with their result, lap times and gear.
- Track mode: bunch races against computer riders on the velodrome: a scratch race, an elimination (the Devil), a tempo race, a points race and the keirin. Choose 2 to 20 riders and how strong they are against your FTP; the race is saved with your activities with the result, and the Track tab counts your races, wins and podiums per event.
- Track races: the bunch drafts on the track by gap and lane (you too, behind any rider), rides in a line, comes past up the track and swoops down into the sprints, and holds its line in the last 200 m. Riders attack to gain a lap and the bunch chases them or lets them go; a rider who catches the back of the bunch from behind has gained a lap, and one caught by it has lost one.
- Track races: a live standings panel with points, laps gained or lost, who is out and laps to go, the bell, a sprint indicator, and the full result after the race. In the keirin the derny leads for 3 laps from 30 to 50 km/h and pulls off with 2.5 laps to go; passing it before then gets you relegated.
- Track races: as you move in and out of wheels the trainer's resistance eases in and out over a couple of seconds instead of jumping.
- Road races and track races: riders' name labels no longer fill the screen when a rider is right in front of the camera. They sit just over the rider's head (no longer drifting up to the horizon), their size on screen is limited, labels fade out within a few metres of the camera, and where labels would overlap only the nearest (or the rider you follow) is shown.
- Turn around from the handlebars: on a one-way ride without a workout or ERG, press the controller's ↓ twice to ride the same road back to the start, for when you stop short of the top and still want the descent. The ride then ends at the start, and the profile and climb signs show the way back. With a workout or ERG on, ↓ still makes it easier. Turning around isn't offered in races, group rides, on loops or with pacers.
- W′ balance on the ride screen: what is left of the work you can do above critical power, how long it lasts at your current power, and how many "matches" you have burned. The Progress tab can fill in critical power and W′ from your rides.
- Live TSS, IF and NP while you ride. The ride summary adds the lowest W′bal, matches burned, variability index, efficiency factor and Pw:HR decoupling, and the ride chart shows W′bal. A tap on "ⓘ What these numbers mean" explains each one.
- Power and heart-rate zones under Rider: Coggan's 7 power zones by default, 5 heart-rate zones from your max HR or threshold HR, and you can move every boundary.
- Time in zone (power and heart rate) after every ride, on each ride in Activities and, with Training & progress on, week by week on the Progress tab. Older rides get theirs the first time you open Activities.
- Zone colours are the same everywhere (power on the HUD, workout charts, activity charts) and chosen to stay distinguishable with colour-blindness.
- Import workouts from .erg and .mrc files and from Garmin FIT workout files, and export any workout from the editor as .erg or .mrc as well as .zwo.

### Changed
- Read the Terms and Privacy policy from any account page. Account administrators no longer see rider weight in profile summaries.
- Buildings look more solid. Facades have windows and doors on every quality setting, including low and tablet. The foot of each wall and the band under the eaves are shaded, and on low and higher settings the windows reflect the sky and catch the sun.
- The unit tests run on GitHub for every pull request and every push to main again, now that the repository is public.
- The unit tests now pass on Windows and on Python 3.10, and a test fails whenever code reads or writes text without saying it is UTF-8.
- The ride screen is easier to read from the bike: the labels and units in the top bar, the buttons and gear in the bottom bar and the elevation profile's text are larger, and the labels are a lighter grey. On laptop screens the labels no longer shrink to a tiny size.
- Rider tab: "Ride screen text size" makes all the ride screen's text Normal, Large (125%) or Extra large (150%): the top bar, the controls, the workout, group, pacer and race panels, the climb panel, the street-view caption and the elevation profile. It applies at once, without reloading. When the top bar no longer fits on one line it wraps onto two, and the panels move down under it.
- Phone companion: the labels under the numbers and on the gear buttons are larger.
- Check online ride copies, retry pending uploads and see the last successful progress sync and next retry in Rider settings.
- Transfer only changed ride summaries during repeat progress syncs and keep archive calculations outside the shared database lock.
- Added `SECURITY.md`, which explains how to report a vulnerability privately.
- Outside contributors now agree to the Contributor License Agreement by replying to a bot on their first pull request.
- The five California Alps sample routes are named after their passes (`monitor-pass-west.gpx`, `ebbetts-pass-east.gpx` and so on) instead of after an event.
- The README is shorter and organised by what you want to do (install, hardware, riding, riding with others, training, your data), with a table of contents and new screenshots. The details moved to pages under docs/: troubleshooting, hardware, routes, workouts, track mode, training, competitions, backup, online accounts, running a race server or relay, running the accounts service, security and development.
- The ride screen's zone colour hint in the Rider tab now says "ride screen" instead of "HUD", in English and Spanish.
- The ANT+ error messages and the relay and race server start-up messages point at the new pages under docs/.
- Street-level photos from Mapillary now credit their licence (© Mapillary, CC BY-SA 4.0) under the picture.
- openride is now called **simbici**: the command, the app's title and texts in English and Spanish, the accounts pages and emails, and the project's address (github.com/ajjimeno/simbici).
- Your data moves by itself: at the first start, `~/.openride` is renamed to `~/.simbici`, and a link is left at the old place where the system allows it. If both folders exist, `~/.simbici` is used and the old one is left as it is, with a warning. If the move fails, simbici keeps using `~/.openride`. Nothing is deleted.
- Every `OPENRIDE_*` environment variable still works (`OPENRIDE_HOME`, `OPENRIDE_KEEP_AWAKE`, `OPENRIDE_ACCOUNTS_INTROSPECT_KEY`, `OPENRIDE_RACE_CREATE_KEY`, ...). The new `SIMBICI_*` name wins when both are set.
- Backups made as `openride-backup-*.zip` restore as before; new backups are named `simbici-backup-*.zip` and older versions can still restore them.
- Browser settings (graphics quality, sound, language, pacers, ...) are copied to their new names; the old ones are kept for one more version.
- simbici and older openride versions still ride together: group rides, relays, races and race servers work across the rename, and route fingerprints are unchanged.
- Accounts services and race servers keep their logins: the old cookies and the old approval address (`/connect/openride`) are still accepted, and the app tokens, database and data folder layout are unchanged. What operators can update is in the accounts and race server guides.
- More realistic roads: asphalt with grain, tone changes, patches and cracks; lane paint drawn to real widths (12 cm lines, 20 cm in from the edge) and lightly worn; a dashed centre line only on roads wide enough for two lanes; dusty edges and darker wheel tracks.
- The verge beside the road varies in width and fades into the ground, instead of a uniform grey strip.
- Riders cast a soft shadow with darker tyre contact patches on every quality setting, instead of a hard-edged disc.
- Sun shadows (medium and high) are about three times sharper, sit closer to what casts them, and no longer shimmer as you ride.
- Distant hills fade into the haze more, and the light's colour follows the sun's height.
- Other riders in races, group rides, pacers and the ghost now switch between full, medium and low detail by their distance from the camera. Crowded races run noticeably smoother, and the change is hard to spot from the chase camera.
- The graphics quality setting now also sets how far away other riders keep full detail, how many of them do, and which ones cast shadows. Distant riders animate at a lower rate, and riders out of view barely animate.
- Races show more competitors as real riders instead of simple figures on the high setting (32 instead of 24). On the low and tablet settings they show fewer (16 and 10).
- Distant riders still show their look: unlockable jersey patterns appear as their overall colour, and chrome or gold frames and the gold helmet keep their colour.
- Roofs take their real colour from the satellite photo under each building: red tiles show red, grey metal grey, a dark slate roof dark. Roofs whose colour is mapped in OpenStreetMap keep it, and ones the photo can't show (under trees or in shadow) keep a colour typical of the region.
- The profile comparison panel shows which way each detail can go with an arrow. Its buttons now say "Copy N values to this computer" and "Upload N values to my profile", and are off when nothing ticked can go that way. Ticking a value that can only go the other way no longer blocks the whole copy: the panel says it will be left as it is.

### Fixed
- Ending a ride takes the resistance off the trainer at once, even while a minute checkpoint is still being written to a slow disk.
- Ending a ride just as a checkpoint finished could, rarely, save the ride twice under two ids. It is now always one ride.
- The Rider tab no longer reports an error when the Strava or account status can't be fetched, for example when the page reloads right after restoring a backup.
- On Windows, settings, routes, workouts, activities, race data and backups are always saved and read as UTF-8, so names with accents, other scripts or emoji no longer fail to save, fail to load or come back garbled. Activity files exported for upload carry such names correctly too.
- On Windows, command-line output with a name the console can't show prints a stand-in character instead of stopping with an error.
- Restoring a backup refuses Windows-style paths (C:\…, \\server\share, ..\…, NTFS streams) and file names Windows treats as devices (NUL, COM1) or silently changes (a trailing dot or space), on every system.
- ANT+: a device that takes the channel another just left no longer gets stuck searching, and closing simbici releases the ANT+ stick before it exits.
- A ride that couldn't be saved (a full disk, for example) is no longer lost when you start another ride, a track ride or a race, or leave a race. The ride is kept paused with the error shown, and ending it again retries the save. A bad choice for the next ride, such as an unknown route, is now an error and the current ride carries on.
- Pressing *End ride* just as a ride reaches its finish no longer cuts its final save short.
- Resuming a ride after a failed automatic save starts the ride clock again.
- The ride's TCX export is written in full or not at all, so a failed write never replaces a good file.
- Starting and ending rides from two tabs at once is handled one command at a time.
- A page that stops reading updates, such as a tablet gone to sleep, is disconnected after 3 seconds instead of holding up the other pages. It reconnects when it wakes.
- Group rides and race servers ignore malformed numbers and states from the network instead of failing on them.
- `simbici race-server hide` followed quickly by `unhide` no longer leaves the event hidden.
- Removing a paired phone in Settings answers at once instead of waiting for the phone to acknowledge, and the phone is reliably told it was signed out.
- The ERG target is sent again after the trainer reconnects, is replaced, or refuses a command, and is refreshed every few seconds, so the trainer no longer drops out of ERG for the rest of an interval.
- Pausing, ending or finishing a ride takes the resistance off the trainer instead of leaving it at the last ERG target or climb.
- Keep separate recordings started in the same second and merge independent training goal edits across computers.
- Bind progress sync to one rider per local data folder and allow riders to erase their online progress separately.
- Building and road scenery no longer goes missing when an Overpass server refuses the request or cuts its answer short: simbici now tries the next server instead of keeping an empty or partial result.
- In races everyone rolls at the same rolling resistance, whatever their settings or downloaded road surfaces say, so riders on the same road ride the same physics.
- After a disqualification, race results show the right gaps and category places for everyone else.
- Race servers with a long event history answer calendar requests quickly instead of slowing live races down.
- A ride is no longer lost when saving it at the end fails: it stays paused, you are told why, and ending it again retries the save.
- A ride is always saved with all its data, even if its summary can't be worked out.
- Two rides that start at the same local time on the night the clocks go back no longer overwrite each other.
- Rider settings reject empty, missing or out-of-range numbers (weight and FTP must be above zero) with a clear error, instead of failing halfway and saving only part of the form.
- A bad or empty value in settings.json no longer stops the app from starting or resets the settings after it.
- Automatic uploads still go to intervals.icu and report the problem when Strava answers with an error page or is rate limited.
- On loop routes, gravel and cobbles keep their rolling resistance after the first lap, and climbs are shown and timed on every lap.
- Cadence from power meters that send updates several times a second no longer drops to 0 between pedal strokes.
- On trainers that report cadence themselves, cadence no longer jumps between the trainer's value and the power-meter value.
- Training plans: an FTP test ridden as a plan session counts as a test, and stopping a plan workout after a minute no longer marks it done.
- Training plans: another ride the same morning no longer takes over today's session, and the real plan workout replaces a stand-in ride when it is ridden later.
- Training plans: repeating a missed week no longer moves sessions you have already ridden into the future.
- A ramp test ridden until you can't hold the target now completes it and earns "Know your numbers".
- An older FTP test no longer hides a higher estimate from newer rides, and no longer suggests lowering FTP after you raised it.
- Opening progress and achievements at the same time no longer fails now and then.
- One Zwift workout with impossible numbers no longer stops the whole Zwift folder import, and uploading it gives an error message instead of a server error.
- TCX files with empty altitude or coordinate values import, and a GPX with a few points missing elevation keeps its elevation profile.
- The minute-by-minute save of a ride in progress is written in the background, so a long ride no longer makes the ride screen stutter once a minute on a slow disk.
- Commands from the ride page are checked before anything is done with them. A malformed one (a wrong type, a number out of range, an unknown command) gets a clear error and changes nothing.
- The logo on the main page, the phone companion, the network sign-in page and the race server's admin pages now reads simbici.
- Race competitors on the low and tablet graphics settings no longer use the heaviest full-detail rider.
- Group-ride riders at the edge of the 2 km view no longer get rebuilt on every update, and riders who leave a group ride or a pacer that is removed no longer leave graphics memory behind.
- In loop races, riders a lap ahead or behind are now drawn when they are physically next to you.
- Terrain that failed to download during a short network outage is downloaded again, so the ground and distant mountains come back once the connection does.
- Aerial imagery from a provider whose maximum zoom is below 17 now shows around the rider instead of plain green tiles.
- Without WebGL the app still works (routes, settings, devices, activities and riding with the HUD) and says the 3D view is unavailable.
- Forests are much lighter to draw: distant trees use simpler shapes and the farthest are thinned, about six times fewer triangles on the medium preset.
- Trees near the road stand on the ground instead of floating over cuttings or sinking into embankments.
- Changing route or loading OpenStreetMap scenery no longer leaks graphics memory.
- On loop routes the HUD's elevation profile and minimap follow the current lap.
- The Rider tab refuses empty or impossible numbers (such as a weight of 0) with a message, and shows the server's reason when a save is refused.
- After riding today's plan workout, the next ride is the one the menu shows, not the plan workout again.
- Keys pressed in a dialog or form field during a ride no longer shift gears, pause or skip.
- End ride and the HUD no longer hang when simbici was restarted mid-ride or could not end the ride.
- Editing an event whose route is not on this computer keeps the event's route.
- Importing several files where one fails (for example one over 25 MB) shows that file's error and imports the rest.
- Clicking a route deleted from another device says it no longer exists instead of leaving Ride unresponsive.
- The phone companion's two-tap Skip can no longer skip on a single tap.
- Deleting your last own workout shows all workouts again instead of an empty list.
- Escape closes dialogs, keyboard focus stays inside them, and in a race Escape over a dialog no longer moves the camera.
- The HUD status line shows device states instead of old readings, and starting a ride with no trainer warns you.
- On 1024×600 tablets the control bar no longer covers the elevation profile.
- Backup & restore: the file picker no longer resets while the panel refreshes, so a picked backup file is never lost.

### Removed
- The old `openride` command and `python -m openride` are gone; use `simbici`. The Windows launcher now starts `simbici`.

## [0.2.0] - 2026-12-12

### Security
- **Online accounts:**
  - two-step login;
  - a fresh sign-in before sensitive changes;
  - encrypted TOTP secrets;
  - limits against abuse;
  - disabled accounts are refused on race servers.
- **Race server access:** rider keys or accounts, rate limits and abuse protection.
- **Phone companion:**
  - pairing codes are one-time and short-lived;
  - devices use revocable tokens;
  - the desktop app stays reachable from this computer only.

### Added
- **Competitions:** time trials and road races with categories and scheduled events on a central race server. You see every rider, and spectating is supported.
- **Local pacers:** ride with steady, effort-based or profile pacers that can wait for you.
- **Online accounts:** rider profiles and account management, used for hosted races and group rides.
- **Admin pages** for the race server and the accounts service.
- **Route fingerprints:** everyone in a race or group ride rides exactly the same road.
- **Virtual gears:** harder gears mean more watts on any trainer, and the Sim rider has a visible effort level.
- **Training & progress (optional):** power curve, FTP suggestions, fitness/fatigue/form, weekly totals, and adaptive training plans with today's workout.
- **Workout editor:** create, edit and duplicate workouts as blocks; saved as standard `.zwo` files.
- **Route builder:**
  - draw a route on a map following roads;
  - import from a RideWithGPS, Strava, Komoot or GPX link;
  - a library of 43 famous climbs.
- **Goals and achievements:** 52 achievements and weekly/monthly goals, with kit designs, frame finishes, wheels and badges to unlock.
- **Phone companion:** a controller and second screen on your phone over the local network.
- **Aerial imagery:** optional Bing imagery through Cesium ion.
- **Routes tab:** routes are grouped by country.

### Changed
- **Rider:** a smooth, realistic body with a face, hands on the bars, a riding posture and natural motion. Levels of detail and a "Your look" editor.
- **Licence:** PolyForm Noncommercial 1.0.0. Commercial licences are available by agreement; see COMMERCIAL.md.
- **Python:** 3.10 or newer is required.
- **Ride bar:** only shown on the tabs where you set up a ride.

### Fixed
- Terrain no longer covers the road (for example at the start of Mt Macedon).
- Trainer commands never hold up the ride.
- "Loading terrain…" no longer covers the menu.

## [0.1.0]

- First version: ride any GPX route in 3D on an FTMS smart trainer with heart rate, plus workouts, activities, and Strava and intervals.icu uploads.
