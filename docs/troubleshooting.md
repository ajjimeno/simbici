# Troubleshooting

Setting up ANT+ on each system, and what to do when a trainer, a sensor, an ANT+ stick or the
phone companion doesn't connect. Installing simbici itself is in the README,
[Install & first ride](../README.md#install--first-ride).

- [Bluetooth](#bluetooth)
- [ANT+ setup per system](#ant-setup-per-system)
- [ANT+ troubleshooting](#ant-troubleshooting)
- [Phone companion](#phone-companion)

## Bluetooth

- **The trainer is *read-only* or the resistance doesn't change.** A trainer can only be
  controlled by **one app at a time**. If simbici shows the trainer as
  *read-only* or doesn't change resistance, quit Zwift, TrainerRoad and the Companion app, then
  reconnect.
- **The trainer isn't found by *Scan*.** Pedal a few strokes to wake the trainer, **close
  Zwift** (and the Zwift Companion app, which can also hold the connection), then scan again.
  On Windows, **don't pair** the trainer or HR strap in Windows settings: simbici connects to
  them directly.
- **Linux: scanning fails with a permissions error.** Add yourself to the `bluetooth` group
  (`sudo usermod -aG bluetooth $USER`, then log out and in). Make sure the adapter is up:
  `bluetoothctl show` should say `Powered: yes`.
- **macOS: nothing is found.** The first time it scans, macOS asks to let **Terminal** (or
  iTerm/VS Code) use Bluetooth. Allow it under System Settings → Privacy & Security → Bluetooth.
- **WSL users:** WSL2 can't see the PC's Bluetooth adapter: run simbici with Windows Python
  (see the README, [Windows 10 / 11](../README.md#windows-10--11)).
- **Dropouts.** A Bluetooth 5 dongle on a USB extension cable near the trainer gives fewer
  dropouts than a built-in adapter on the far side of the room.
- **Zwift Ride V2 or Zwift Click v2 connects but no button works.** Zwift locks them to its own
  app (see [Handlebar controllers](../README.md#handlebar-controllers-zwift-ride--play--click)).
- **The handlebar buttons do nothing in the menu.** They work the simbici page you last touched, and
  only while it can be seen: click it once. The name of each button you press shows in the
  **Devices** tab. **Z** opens the ride screen's controls; if it changes the camera, remove `"z"`
  from `controller_buttons` in `settings.json`.
- **My rides or settings are gone.** Look at the name at the top of the menu: somebody else may be
  riding. Press it and pick yourself (see
  [Several riders on one computer](../README.md#several-riders-on-one-computer)).

## ANT+ setup per system

- **Linux:** install libusb (`sudo apt install libusb-1.0-0`, or your distribution's package)
  and let your user open the stick with a udev rule, then unplug and replug it:

  ```sh
  echo 'SUBSYSTEM=="usb", ATTRS{idVendor}=="0fcf", ATTRS{idProduct}=="100[89]", MODE="0666"' \
    | sudo tee /etc/udev/rules.d/42-ant-usb-stick.rules
  sudo udevadm control --reload-rules
  ```

  If a kernel module (`usb_serial_simple`) grabs the stick, openant detaches it.
- **macOS:** `brew install libusb`. No driver is needed. Quit Garmin Express and other ANT+ apps
  (only one program can use the stick).
- **Windows:** the stick needs the **WinUSB** driver: run [Zadig](https://zadig.akeo.ie/), pick
  *Options → List All Devices*, choose the ANT stick (`ANT USB-m Stick` / `ANT USBStick2`, USB id
  `0FCF 1009`/`1008`), select **WinUSB** and *Replace Driver*. pyusb also needs `libusb-1.0.dll` (from
  [libusb.info](https://libusb.info), the `VS2019/MS64/dll` one for 64-bit Python) next to
  `python.exe` or in `C:\Windows\System32`. Note that Garmin Express, Zwift and
  TrainerRoad on Windows expect Garmin's own driver: with WinUSB on the stick they won't see it
  (Zadig can put the original driver back).

## ANT+ troubleshooting

- **"ANT+ needs the optional extra"**: install `simbici[ant]` (see the README,
  [ANT+](../README.md#ant)) and restart simbici.
- **"ANT+ needs libusb"**: install libusb for your system (see above).
- **"no ANT+ USB stick found"**: plug it in (simbici keeps looking every few seconds); on Windows
  check the WinUSB driver with Zadig.
- **"permission denied"** (Linux): add the udev rule above, then unplug and replug the stick.
- **"in use by another program"**: close Garmin Express, Zwift, TrainerRoad, GoldenCheetah...
- **A device stays at *connecting***: it isn't transmitting (pedal, wet the HR strap's contacts),
  it is too far from the stick (use a USB extension cable to put the stick near the trainer:
  USB 3 ports also disturb the 2.4 GHz radio), or another app on another computer holds the trainer.
- **"all 8 ANT+ channels are in use"**: forget a device you don't use.
- **Two power meters or HR straps in the room:** a scan's wildcard search finds **one device of
  each kind** (the first it hears). Wake only yours, or pair by number (`simbici pair power
  ant:pwr:NUMBER`; the number is on the device's packaging, or in its app).

What has been tested: the page decoding / encoding and the channel management, reconnects and
error paths are covered by automated tests against a simulated ANT node; real-hardware testing of
ANT+ is still to be done, so please report how your stick and devices behave.

## Phone companion

- The phone must be on the **same Wi-Fi** as the computer, not a guest network (those often
  keep devices apart), and not on mobile data. A VPN on either side can also get in the way.
- **macOS** asks once whether Python / simbici may "accept incoming network connections":
  choose *Allow* (System Settings → Network → Firewall → Options if you missed it).
  **Windows** shows a Defender Firewall prompt: allow *Private networks*; if your Wi-Fi is set
  to *Public*, switch it to *Private* or allow the app for public networks.
- "Could not listen on port 8769": another program uses it; set `"port"` in
  `~/.simbici/companion.json` to another number and turn the companion off and on.
- If the address shown starts with an unexpected number (several network adapters), open the
  phone page with the computer's Wi-Fi address instead: `http://<address>:8769/companion/`.
