# Recording with the screen off

What it takes for a phone in a pocket to keep producing usable segments,
and the two separate mechanisms it needs. Measured on a CPH2643 (ColorOS,
Android 16) on 2026-11-26, not reasoned from documentation.

---

## It needs two things, and having one is worse than it looks

| Need | Mechanism | Without it |
|---|---|---|
| audio keeps being captured | microphone **foreground service** | recording stops at the lock |
| segments keep rotating and uploading | **partial wake lock** | one unbounded file, uploaded on wake |

The first is what Expo Go cannot do, and it is the one everybody talks
about. The second is invisible until you actually lock a phone and look.

---

## The measurement

Dev build, foreground service confirmed running
(`isForeground=true types=0x00000080`), screen locked for 150 seconds with
a 45-second segment length. Expected four segments. Got:

```
1 segment captured   ← on screen after unlocking
[recorder] rotate: next segment recording   ← logged ONCE, at wake
```

The one segment that uploaded was **3,467,657 bytes for ~216 seconds** —
about 16 KB/s, roughly seven times a normal segment. Nothing was lost; the
service kept capturing the whole time. But the JavaScript interval that
closes a segment and hands it to the uploader had stopped running.

Extrapolated, that is the whole feature failing:

| | |
|---|---|
| Groq free tier, 25 MB per request | first upload fails after **~26 minutes** locked |
| Groq dev tier, 100 MB per request | fails after ~104 minutes |
| eight hours in a pocket | **462 MB in a single request** |

It also disables the energy gate completely, since the gate samples from
the same interval. Precisely during the hours nobody is looking at the
phone, everything would be uploaded unfiltered.

---

## It is not Doze, and the wrong diagnosis costs a rebuild

The obvious suspect is Doze, and it was wrong. During the failing test:

```
mState=ACTIVE  mLightState=ACTIVE  mCharging=true
```

The phone was on USB power, so Doze never engaged at all. Adding the app to
the device-idle whitelist and repeating the test changed nothing — zero
rotations in another 100 locked seconds.

The actual cause is plainer. With the screen off and no wake lock held, the
SoC suspends. A foreground service keeps the process from being killed and
keeps `AudioRecord` fed; it does not keep the CPU scheduled. And
expo-audio's own `AudioRecordingService` takes no wake lock — there is not
one reference to `PowerManager` anywhere in it:

```
grep -c "WakeLock\|PowerManager" node_modules/expo-audio/android/src/main/java/
  expo/modules/audio/service/AudioRecordingService.kt
0
```

So the native capture thread survives the screen going off and the
JavaScript thread does not.

---

## The fix: `modules/wake-lock`

A local Expo module holding a `PARTIAL_WAKE_LOCK` — the one that keeps the
CPU running while allowing the display to sleep, which is exactly what a
pocket is. `expo-keep-awake` cannot substitute: it holds a *screen* lock, so
the display stays lit for the whole recording.

Being a local module under `modules/`, autolinking finds it with no config
change and **no prebuild**, which matters because a prebuild destroys both
`local.properties` and the CMake job-pool block (see
[DEV_BUILD.md](DEV_BUILD.md)).

A leaked wake lock drains a phone until it is rebooted, so three things are
deliberate:

- **not reference counted** — one release always clears it, however many
  times acquire was called
- **released on module destroy** as well as on stop, so a Metro reload in
  development cannot strand it
- **namespaced tag** (`Audaxity::Recording`), so it is identifiable in
  `dumpsys power`

### Checking it is actually held

```powershell
$adb = "C:\Users\manan\AppData\Local\Android\Sdk\platform-tools\adb.exe"
& $adb shell dumpsys power | Select-String "Audaxity::Recording"
```

A `WindowManager/displayId:0` entry is **not** this. That is the ordinary
screen-on lock every foreground app takes, and seeing it is what makes a
broken build look like a working one.

---

## The fallback, and why the UI names it

When the CPU lock cannot be taken — Expo Go, or a refusal — the recorder
falls back to holding the *screen* awake. That works, and costs the battery
dearly.

The home screen says which of the two is in force rather than claiming
background capture generally:

- **"Pocket ready — the screen can sleep and recording continues."**
- **"Screen is being held awake… keep a charger nearby."**

The distinction is not cosmetic. One of them means the phone can go in a
pocket for eight hours; the other means it must stay awake and plugged in.
Reporting "recording" for both is how someone discovers the difference at
the end of a day they cannot repeat.

---

## After the ColorOS settings: better, still not reliable

With **Allow background activity** set and the app **locked in Recents**,
the process stops being killed. Across every later test the pid stayed at
15809 and `freeze uid: 10194` appeared **zero** times. That part of the
problem is genuinely solved by those two toggles.

The JavaScript timer is still not dependable with the screen off, and the
behaviour is *inconsistent*, which is worse than a clean failure:

| Locked for | Rotations | Expected |
|---|---|---|
| 150 s | 2 (first after a 102 s gap, then on time) | 3 |
| 330 s | **1** (at 23 s, then nothing for five minutes) | 7 |

Throughout the second run the partial wake lock was still held - `dumpsys
power` confirmed `PARTIAL_WAKE_LOCK 'Audaxity::Recording'` during and
after - the process was never killed, and nothing logged a freeze. The
moment the screen came back on, ticking resumed immediately and on time
(603 s then 649 s elapsed, 46 s apart).

So the wake lock is necessary and not sufficient on this device. Something
in ColorOS suspends the JS thread with the screen off by a route that does
not announce itself in logcat, and sometimes releases it again.

Two consolations, both real:

- **Uploads do work while locked.** In the 150-second run, segments reached
  the backend at 03:41:44 and 03:42:29, inside the lock window. Nothing is
  waiting for an unlock to be sent.
- **The wall-clock timing fix contains the damage.** The segment that
  spanned the 102-second gap came out at 1.66 MB and uploaded normally.
  Counting ticks instead of reading the clock would have mis-sized it and
  mis-timed every rotation after it.

### What this means for a full day

Segment rotation with the screen off cannot be relied on here yet. The
mode that is *proven* to work for hours is the screen-awake one, at the
cost of a lit display and the battery. That is a product decision, not a
bug to grind on: a wearable that needs its phone screen lit is a different
product from one that does not.

## Still not solved

**A dev build needs Metro.** The laptop has to be awake and serving for the
whole test. A standalone day needs a release build.

**Battery is unmeasured.** A partial wake lock for sixteen hours, with
continuous recording, has a real cost that has not been quantified here.

**OEM app-killing is now tested, and it is the dominant problem.** On this
CPH2643 the wake lock is held correctly - `dumpsys power` shows
`PARTIAL_WAKE_LOCK 'Audaxity::Recording'` - and the app is still frozen and
then killed:

```
I/OplusHansManager : freeze uid: 10194 com.audaxity.app pids: [10661]
D/IHansComunication: HANS sendMessageToKernel: type = FROZEN_TRANS, targetUid = 10194
I/Athena : EmMem: initAction configName=abnormal_memory_clear_A_series ...
           foreground_service=false ...
```

The app's pid changed from 10661 to 15809 across one test: ColorOS killed
and restarted it. Note `foreground_service=false` in Athena's protection
filter - OPPO's memory cleaner does not treat a foreground service as a
reason to spare a process.

This happens **despite** all three of the things that should prevent it: a
microphone foreground service, a held partial wake lock, and membership of
the AOSP device-idle whitelist. None of them binds OPPO's own layer, which
sits above AOSP and has its own rules.

The remedy is not code. It is two per-app settings that only the owner can
set on the handset:

- **Settings -> Battery -> App battery management -> Audaxity ->
  Allow background activity** (some builds call it "Don't optimise" or
  "Unrestricted")
- **Lock the app in Recents** - open the recents switcher, drag the card
  down or tap its menu, choose Lock. ColorOS honours this more reliably
  than any API.

Until both are set, no amount of correct Android code keeps this app alive
on this phone. That is worth knowing before blaming the recorder.

**One thing that did behave well:** when the process was killed, the wake
lock was released by the kernel - `dumpsys power` showed none held
afterwards. A killed app cannot strand the lock and flatten the battery.
