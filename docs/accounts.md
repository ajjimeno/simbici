# Online accounts: the rider's guide

The README has the short version, [Online accounts](../README.md#online-accounts-in-development).
This page has the details of everything a rider can do with an account. Running the service
is in [accounts-server.md](accounts-server.md).

- [Rider profile](#rider-profile)
- [Sync rider settings](#sync-rider-settings)
- [Private ride storage](#private-ride-storage)
- [Sync training progress](#sync-training-progress)
- [Account settings](#account-settings)
- [Email confirmation](#email-confirmation)
- [Two-step login](#two-step-login)
- [Security page](#security-page)
- [Connecting simbici](#connecting-simbici)

## Rider profile

After login, choose *Edit rider profile* to change your display name,
age, weight, height, functional threshold power (FTP), maximum heart rate, country, region,
preferred units, avatar and primary jersey colour. Only the display name is required. Clear an optional measurement
to remove it. Age is entered in years and does not update automatically. Enter weight in kg
and height in cm. The overview shows weight in your preferred units and calculates W/kg
when both FTP and weight are present. The dashboard also shows your jersey, the number of
connected apps and the most recent profile sync among active connections.

## Sync rider settings

Sync is manual and optional. You can still ride offline.

1. On the computer running simbici, save the accounts address in the Rider settings and
   choose *Sign in*. If already connected without sync permission, sign out and reconnect.
   Tick the optional profile access box on the approval page. Only approve a trusted computer.
2. Save your local edits before choosing *Compare profiles*. The comparison reads your
   online profile and shows differences from the last saved settings on this computer.
3. Select fields, then choose *Use online values* to import or *Use local values* to upload.
   Confirm the replacement. If either side changed, compare again before retrying.
   Weight is compared in kg to one decimal place. Height is in cm. Missing values, automatic
   units and values outside the supported range cannot replace a setting.
4. Revoke a connection under *Security → Apps* or sign out locally to end access.
   Revocation does not erase values already copied to a device.

The permission covers display name, weight, height, FTP, maximum heart rate, units, avatar
and primary jersey colour. Display name is also used for local group rides. To include
country and region, enable their sync in *Edit rider profile*. Age, credentials, hardware
settings and activities are excluded from profile sync. The account does not create a public profile.

The selected fields control each copy. A computer with permission can read and update
all allowed fields until revoked or expired.

## Private ride storage

When connecting a computer, you can separately allow
it to upload and read rides, including route names, power, weight and heart rate. Existing
connections have no activity access. GPS access requires a second checkbox and is off by
default. Without it, the service strips sample coordinates on upload and download. Route
names may still reveal a place. Review or revoke the connection under *Security → Apps*.
Granting permission alone uploads nothing. Sign out and reconnect to add permissions.

**Upload a ride.** On the computer running simbici, open a saved ride under *Activities*
or use the end-of-ride summary. Choose *Upload to simbici* and confirm. Under *Rider*,
enable automatic uploads for future rides if desired. GPS sharing also needs a local
checkbox. Changing these switches takes effect immediately. Upload controls require
HTTPS for remote services and allow HTTP on localhost for testing.

**Offline queue.** The local browser app saves pending ride IDs and retry status in
`ride-uploads.json` alongside your settings. It reads the original recording for each
attempt. Keep that file until the upload succeeds. Network and temporary service failures
retry after 15 seconds, then progressively less often, up to once per hour. Retries resume
when you restart the app. Review or cancel outstanding uploads under *Rider*. Turning off
automatic uploads cancels pending automatic jobs. Signing out clears the queue. A request
already sent may still complete. A new connection never inherits another rider’s queue.
Uploads are independent of Strava and intervals.icu. The headless ride command does not
run this queue.

**Check online rides** compares completed uploads on this computer with the current
account, using recording IDs and start times. The check does not download GPS or
sensor samples. If an online copy is missing, open the saved ride and confirm *Upload
again* to restore it within the 30-day window. Checking never restores deleted rides
automatically. A failed check leaves the last known results intact.

**Retry now** brings a waiting upload forward without changing the GPS permission
on the original job. The Rider tab shows the next retry time and the last successful
progress sync in your local time.

**Online history.** Choose *Activities* on the account dashboard. Review 7-day and
30-day totals, search by route or workout, filter by UTC date or sort by ride statistics.
Open a ride to inspect charts, time in zones, workout intervals and the route trace if
coordinates were shared. The slider follows the same sample across the graphics.
Download a TCX file or delete just the online copy. GPS-free exports omit positions.

The service accepts rides started within the past 30 days and hides them as soon as that
window ends. Scheduled cleanup removes expired rows. Account downloads include retained
rides and deleting the account removes its online activities. Local copies are unaffected.
Initial limits per rider are 300 recordings, 32 MiB of stored JSON and 60 upload attempts
per hour. Each request is limited to 8 MiB and 43,200 samples.

## Sync training progress

1. Enable *Goals & achievements* in the Rider tab. Connect your account and tick both
   activity access and long-term progress access. Sign out and reconnect to add permissions.
2. In Rider settings, enable *Sync achievements, goals and training history* and confirm.
   Only enable this in a data folder whose entire history belongs to you. The first
   progress sync binds that folder to the service URL and rider ID. Signing out does
   not release the binding. On a shared computer, add a [local rider for each person](../README.md#several-riders-on-one-computer).
   This guard applies to progress sync. Anyone with access to that folder can still
   open local files and manually upload individual rides.
3. Open *Achievements & training* from your private account dashboard. Use *Sync now*
   after a ride or a goal change, or leave the browser app running. It checks every ten
   minutes, retries connection failures after a minute and syncs on restart.

This works independently of automatic ride uploads. It includes **all** local ride
summaries, even old rides, with dates, route IDs and names, distance, time, elevation,
weight, power bests, training stress, race results, workout completion and pacer results.
The progress archive excludes coordinates and raw sensor samples. Detailed rides still
expire after 30 days. Summary records, goals, earned awards and FTP history stay until
you erase progress or delete the account, even after deleting individual rides. They are included in the account
download. The progress archive and each sync request are limited to 8 MiB.

After the first sync, the running app sends only new or changed ride summaries alongside
goals, awards and FTP history. When the server confirms the cached history still matches,
it skips returning those rides. A restart or reconnect starts with a full exchange.
Changes from another device trigger a full response. If an update exceeds the limit,
the existing archive stays intact. Download your data before considering erasure.
Smaller transfers do not raise the archive limit.

New recordings carry a unique ID that stays with the file across copies. Legacy summaries
use the local ride ID and performance data. Identical legacy recordings cannot be distinguished.
The earliest award date is kept. On first connection the online goals win. Later edits to
different targets merge. When both computers change the same target, choose which values
to keep in Rider settings. FTP changes merge
by timestamp and never change your current FTP setting. The weekly view uses Mondays
and the account page uses the current UTC date. Route records compare completed rides
with a known finish and the same route ID and planned distance.

Turn off the sync switch to stop exchanging progress. Turning off goals pauses sync.
Signing out clears the local sync preference. Imported awards, goals and FTP history
remain on the computer. Revoking the connected app stops its access.

Choose *Erase online progress* on the account dashboard to remove the entire progress
archive, including awards, goals, FTP history and summaries. Confirm your identity and
type DELETE. This disables progress access for connected apps and pending connections.
Detailed rides, profile settings and local files stay intact. Reconnecting and enabling
progress sync can restore the local history.

## Account settings

Confirm your password before changing your email, downloading your
account data or deleting your account. With provider-only login, confirm your identity on
the Security page first, then return to the action within five minutes. Each confirmation
allows one action.

- To change email, open the newest link in the same logged-in browser within one hour and
  confirm. The old address receives a notice. Other sessions and outstanding reset links end.
- *Download account data* saves a private JSON file with your profile, connected identities,
  devices, sessions and retained security activity. Times are Unix seconds.
- *Delete account* requires typing `DELETE`. It permanently removes the online account and
  associated records from the live database. Local rides and settings remain on your computer.
  Hashed rate-limit counters expire separately.

## Email confirmation

Open the confirmation link in the same browser profile that
requested it. Each link needs a matching one-hour cookie. A later request invalidates
the previous link. Existing pending links from before this update require a new sign-up.

## Two-step login

On the security page a rider can add an authenticator app (any TOTP app:
enter the setup key by hand; there is no QR code yet). Finish in the same session within
five minutes of starting setup or authenticate again to restart. Logging in then also takes the app's
six-digit code, however they log in, including after a password reset and through Google or
Microsoft. Ten single-use recovery codes are shown once for a lost phone. Turning it off takes
the password and a code. There is no other way back in if the app and the codes are both lost.

## Security page

Devices that are logged in (each can be logged out), and the last 25 things
that happened to the account: logins, wrong passwords, password and two-step changes. A login
from a browser the account hasn't seen before is reported by email. The log keeps the network
address and browser of each event for 180 days.

## Connecting simbici

In simbici, *Settings → Sign in* (with `accounts_url` set) opens
`/connect/simbici` in the browser. The rider logs in if needed and approves simbici on this
computer; the browser goes back to simbici with a one-time code (valid two minutes, once),
only ever to `http://127.0.0.1:PORT/api/account/callback` (or `localhost`, `[::1]`), and
simbici trades the code for an *app token* that it keeps in `~/.simbici`, never in the page.
An app token lasts 180 days and is listed on the security page under *Apps*, with when it was
last used and a *Revoke* button. Logging out on every device does not disconnect apps;
changing or resetting the password does. Signing out in simbici revokes its token.
What apps and race servers can call is in
[accounts-server.md](accounts-server.md#what-apps-and-race-servers-can-call).
