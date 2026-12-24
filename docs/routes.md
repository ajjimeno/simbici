# Routes and the 3D world in detail

The README has the short version, [Routes](../README.md#routes). This page has the details:
how the 3D world is built from a route, the route builder, importing from a link and the
famous-climb library, and which services simbici contacts.

- [The 3D world](#the-3d-world)
- [Route builder, links and famous climbs](#route-builder-links-and-famous-climbs)
- [Services contacted, and when](#services-contacted-and-when)

## The 3D world

The 3D world is built from the route: terrain mesh from the
[AWS Terrain Tiles](https://registry.opendata.aws/terrain-tiles/), draped with satellite imagery,
the road carved into the hillside, trees placed where the imagery shows forest, sun shadows,
roadside guide posts and alpine snow poles. From OpenStreetMap: the **buildings** along the
route, built from what is mapped: heights and storeys (filled from Overture Maps where
OpenStreetMap has none), roof shapes (flat, gabled, hipped, half-hipped, pyramidal,
skillion, gambrel, mansard, round, dome, onion; guessed from the footprint and the kind of
building when unmapped), roof and wall colours and materials, building parts, and church
bell towers. Facades have a row of windows per storey and a door facing the road (shops get shop windows
and a sign, cafés an awning, theatres and cinemas a marquee over glass doors and a blade sign), in brick,
stone, plaster, timber, concrete, glass or metal (plain colours at low quality), the road at its **real
width**, **bridges** with parapets and piers over open valleys, and **guardrails** where they
are mapped or wherever the mountainside drops away. In amusement parks, the **rides** OpenStreetMap
maps: roller coasters on their wooden trestles or steel columns, spinning and umbrella rides,
swing and drop towers, big wheels, carousels and swinging ships. Overhead **power lines** within 600 m:
steel lattice pylons (taller for a higher voltage) or wooden poles, with the wires sagging between them. **Railways** within 400 m (main lines, light rail and metro above ground, such as BART): rails on sleepers on a ballast bed, flush with the road at a level crossing, viaducts on piers, masts where the line has overhead wires. Beyond everything, the **skyline**:
every building of 60 m or 20 storeys and more within 25 km, as plain towers in the haze, and the long bridges in the same 25 km (a motorway, trunk or primary road named as a bridge, 400 m and longer): their decks on piers, a bridge's towers in their own colour, and a suspension bridge's cables and hangers. OpenStreetMap has no deck heights, so a deck rises at 5% from its ends to a bridge outline's height where one is mapped (West Gate's 60 m), to a third of its towers' height between them (the Golden Gate's 67 m), or to 12 m. The sun sits where it would at mid-morning
on that day at that latitude. Distant ranges 60–80 km away fade into the
horizon haze, following the Earth's curvature, under a drifting cloud deck. A modelled road
cyclist pedals at your real cadence, with feet that stay on the pedals, in jersey colours you
choose. It rides like one too: out of the saddle for a few strokes now and then on steep
pitches (more often the steeper it gets) and to sprint, hands on the tops on steady climbs,
in the drops when riding hard and fast, and tucked with level pedals on fast descents. The
shoulders rock under big efforts, the bike sways when standing, the ankles move through the
pedal stroke, the head turns now and then (and looks back when freewheeling), and the chain
runs with the cranks. You set up **your look** in the Rider tab (see the README, [Your look](../README.md#your-look)). Four camera views, and three graphics quality levels.

## Route builder, links and famous climbs

Routes tab:

- **Build a route**: a map (road map or aerial imagery). Click to add points; the route follows
  the roads between them (untick *Follow roads* for straight lines). Drag a point to move it,
  click the line to add a point there, right-click (long-press) a point to remove it. Undo / redo
  (Ctrl+Z / Ctrl+Shift+Z), *Reverse*, *Out and back*, *Close loop*. Distance, climbing, the
  steepest grade and the elevation profile update as you go, and the line is coloured by
  gradient (hover the profile to find a spot on the map). *Save route* imports it exactly like a
  GPX file: it rides in 3D, appears in the route list and has a route fingerprint like any other.
- **Import from link**: paste a RideWithGPS route or ride (public, or with its privacy link), a
  Strava route or activity (needs *Connect Strava*; reconnect once if you connected before this
  version, so Strava asks to let simbici read your routes and activities), a public Komoot tour,
  or any link to a GPX / TCX file. Komoot tours that need a sign-in can't be fetched: on
  komoot.com choose *Download → GPX file* and import the file.
- **Famous climbs**: 44 climbs (Alpe d'Huez, Ventoux from all three sides, Stelvio, Tourmalet,
  Angliru, Mortirolo, Zoncolan, Sa Calobra, Rocacorba, the Flemish and Ardennes walls, Hardknott,
  Haleakalā, Mt Washington, the Victorian Alps…), searchable and filtered by country, with their
  published length, climbing and average grade. *Add* routes the climb from its start to the
  summit and imports it. Each entry was checked against the road (`scripts/check_climbs.py`: the
  routed length is within 15 % of the published one). Short, steep walls (Koppenberg, Mur de Huy)
  ride a little gentler than published, because terrain elevation is smoothed over ~200 m.

## Services contacted, and when

Always by simbici on this computer, never by the browser:

| When | Who | What is sent |
| --- | --- | --- |
| a leg is drawn with *Follow roads*, or a climb is added | the routing service in settings, by default [BRouter](https://brouter.de) (`routing_url`, `routing_profile`; any BRouter server or OSRM API works, or empty for straight lines only) | the two ends of that leg, nothing else. At most one request a second; every answer is cached in `cache/routing/`, so a leg is asked for once |
| the builder map is open | Esri (road map and imagery tiles), as for the 3D view | tile coordinates; cached in `cache/tiles/` |
| a route is saved / imported | the elevation tile server and Nominatim, as for any GPX import | tile coordinates; the start rounded to ~1 km |
| *Import from link* | the site in the link (RideWithGPS, Komoot, the file's host), or Strava's API | the link. Your Strava token goes to `www.strava.com` only; no token or header is ever sent to any other site, including after a redirect |

Link imports only fetch `http(s)` links, at most 10 MB in 30 s, and refuse addresses on this
computer or your local network (also after redirects and DNS lookups), so a pasted link can't
reach your router or a service on localhost. A user agent naming simbici, with nothing about
you, is sent to every service. Routes keep where they came from only as the site's name (no
link, share token or privacy code is stored).
