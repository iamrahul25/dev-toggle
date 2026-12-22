# DevToggle

Turn Android developer options, USB debugging and wireless debugging on or off with one tap, and
connect to this PC over Wi-Fi without a cable.

- **Phone app** (`DevToggle.apk`, source in `android/`): a power button, a Quick Settings tile and a
  switch for each setting. Android 8 or newer; wireless needs Android 11 or newer.
- **Windows app** (`app.py` + `ui.html`): sets up the phone, shows the pairing QR code, connects by
  itself, installs APKs and takes screenshots.

## Start the Windows app

Double-click `DevToggle.bat`, or run `python app.py`.

It needs Python 3.10+ and adb (Android Studio includes it). There is nothing to pip install. The
window opens in Edge or Chrome, and the program quits when you close it.

## Set up a phone (once, with the cable)

Android gives no pop-up for the permission this app needs, so a computer has to grant it once.

1. Turn on USB debugging by hand: Settings > About phone, tap "Build number" 7 times, then
   Developer options > USB debugging.
2. Plug the phone in, tick "Always allow from this computer" and tap Allow.
3. Press **Install DevToggle** in the Windows app.
4. On the phone, tap **Add Quick Settings tile** if you want the tile.

The first time you turn on wireless debugging on a Wi-Fi network, Android asks for permission. Tick
"Always allow on this network".

Uninstalling the app removes the permission, so you would need to repeat this. Updating it does not.

## Every day

Tap the tile or the power button. The phone connects to this PC over Wi-Fi within a few seconds, and
shows up in Android Studio. Tap again when you're done.

## Add another computer

A computer that set the phone up over USB is already trusted. For any other one, start the Windows
app there, press **Pair with a QR code**, and on the phone tap **Scan QR from computer**, then
**Pair device with QR code**. Android only lets its own scanner pair, which is why the app opens
that page instead of scanning by itself.

## If something doesn't work

| Problem | Try |
|---|---|
| The phone isn't found over Wi-Fi | Put both on the same Wi-Fi, turn off any VPN, allow adb in Windows Firewall. Guest and office networks often block this. |
| Still not found | More options > Connect by address, using the address shown in the phone app. |
| Setup says the permission was blocked | In Developer options turn on "USB debugging (Security settings)" or "Disable permission monitoring". Common on Xiaomi, Oppo and Realme. |
| The install is refused | Unlock the phone and accept the prompt, or turn on "Install via USB". |

## Build the APK

```powershell
cd android
.\gradlew.bat assembleRelease
Copy-Item app\build\outputs\apk\release\app-release.apk ..\DevToggle.apk
```

The APK is signed with this PC's Android debug key. One built on another PC can't update it: uninstall
the old one first.

`phones.json` lists the phones this PC connects to automatically. It stays out of git because it
holds their serial numbers.
