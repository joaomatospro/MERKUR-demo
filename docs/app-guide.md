# MERKUR

Personal dashboard that runs only on this Mac. Your data is never stored online:
the only things it fetches are book details by ISBN, cocktail photos and the shop page
you paste for an item. Nothing to install beyond the Python 3 that macOS provides.

## Start
Double-click `start.command` (first time: right-click, Open, then Open again).
The Budget page opens at http://localhost:8765.
Or in Terminal: `cd ~/Documents/MERKUR && python3 -m merkur.reloader`

While it runs, saving any file in `merkur/` restarts the app by itself, and open pages
refresh on their own a moment later (not while you are typing in a form).
If a change has an error, the window says so; fix and save, and it starts again.

## Dock app
`MERKUR.app` (in this folder) opens MERKUR, starting it first if it isn't running. Drag it into the Dock.
By default it starts MERKUR through `start.command`, so a Terminal window opens like before.
Clicking it while MERKUR is already running only opens the page. Close the Terminal window to stop MERKUR.
(macOS blocks apps from reading Documents, so the app can't start MERKUR without Terminal while it lives here.)

## From your phone
With Tailscale on, the start window prints a phone address like `https://your-mac.tailXXXX.ts.net:8765` (see "Face ID on the phone" first).
Open it in Safari, then Share, Add to Home Screen. Only your own Tailscale devices can reach it;
the app is not opened to your home Wi-Fi or the internet.

Keep the Mac awake on power: System Settings, Battery, Options,
"Prevent automatic sleeping on power adapter when the display is off".

## Login
The first time, open MERKUR on the Mac and create a username and password (this only works
on the Mac itself). After that every device, the Mac included, has to log in.
- "Remember this device" keeps a device logged in for 30 days; unticked, 12 hours.
- 5 wrong passwords lock that device out for 15 minutes.
- The Account page (top right) lists every logged-in device: log out one, all others, or everything.
- Face ID / Touch ID: on the Account page, "Set up Face ID / Touch ID here". Do it once per device.
  On the Mac this works at http://localhost:8765 (not 127.0.0.1).
- More people: the owner (the first login) can add a person on the Account page, under People.
  They see and edit all the same data, with their own password, devices, Face ID and recovery codes.
  The owner can also set a new password for them or remove their login (the data stays).
- Your details (name, email, phone, birthday, address, emergency contact) are on the Account page.
- Forgot the password: "Forgot your password?" on the login page takes one of the recovery codes
  made on the Account page (each works once). No codes left:
  `cd ~/Documents/MERKUR && python3 -m merkur.auth reset` (logs out every device).

## Face ID on the phone
The phone address is https with MERKUR's own private certificate (nothing registered online).
One-time setup on the iPhone:
1. On the Mac, AirDrop `data/tls/merkur-ca.crt` to the iPhone. Never share `merkur-ca.key`.
2. iPhone: Settings, General, VPN & Device Management, MERKUR Private CA, Install.
3. iPhone: Settings, General, About, Certificate Trust Settings, turn on MERKUR Private CA.
4. Open the https address the start window prints (like `https://your-mac.tailXXXX.ts.net:8765`),
   log in, then Account, "Set up Face ID / Touch ID here". Add it to the Home Screen again from there.
The certificate renews itself every year; the iPhone setup is needed only once.
Turn https off with `MERKUR_HTTPS=0` if ever needed.

## Data
Everything is in `data/merkur.db` (one SQLite file). Back up or move the app by copying this folder.

## Budget rule
allowance today = (budget - fixed costs - spent before today) / days left in the month, today included.
