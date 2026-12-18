# Native Android capture

The Android recorder now has a native microphone foreground service. It owns
MediaRecorder, a partial CPU wake lock, and segment rotation on a HandlerThread.
React timers are used only to refresh the screen and attempt uploads. The screen
does not need a keep-awake lock on this path.

The service and its permissions live in the existing local `wake-lock` Expo
module. Its library manifest is merged into the app; no prebuild-generated app
files need hand edits. A new development build is required. Older installed
builds and iOS retain the previous Expo recorder and its screen-on warning.

## Capture and recovery

- Recording starts only after the user taps Start with the app foregrounded and
  microphone permission granted. Opening an existing backend session is still
  required; starting completely offline is not implemented.
- A microphone foreground notification has a Stop action that works without JS.
- AAC/M4A files are saved under the app's private `files/capture` directory, not
  an evictable cache. Each completed segment has a stable ID, sequence number,
  wall-clock timestamp and monotonic measured duration.
- An AtomicFile journal keeps completed segment receipts and sessions awaiting
  closure. JS commits a receipt into the existing SQLite upload queue before
  acknowledging it. A crash between those operations replays the same ID.
- A UI reload/unmount leaves recording running. On resume the UI reconstructs
  status from native state and imports/uploads receipts. Uploading itself is
  still JS-based, so queued audio may wait until the app resumes.
- Stopping saves the final segment before adding a durable close receipt. A
  session closes only after native receipts have been imported and all SQLite
  rows for it are uploaded. Rejected uploads block automatic closure instead
  of silently analyzing a partial conversation.
- If Android kills the process, the next launch reports the interruption and
  preserves completed receipts. It does not restart the microphone. An
  unfinished M4A tail can be lost; the interruption message discloses that.

Native capture currently retains all chunks without the legacy JS silence
gate, and does not sample location. New native receipts therefore have unknown
place rather than assigning a location sampled later. Previously queued place
metadata is still uploaded. Battery/storage consumption and short gaps between
stop/start rotations must be measured before an all-day reliability claim.

## Checks and device acceptance

Automated handoff checks:

```powershell
cd M:\Hello\mobile
node --test tests/capture-handoff.test.cjs
.\node_modules\.bin\tsc.cmd --noEmit
```

Native compile on this machine (quoted Gradle properties matter in PowerShell):

```powershell
cd M:\Hello\mobile\android
$env:JAVA_HOME = 'M:/Hello/.jdks/jdk-17.0.21+9'
$env:GRADLE_USER_HOME = 'D:/gradle'
.\gradlew.bat :wake-lock:compileDebugKotlin --max-workers=1 --no-daemon '-Dorg.gradle.jvmargs=-Xmx640m -XX:MaxMetaspaceSize=384m -XX:+UseSerialGC' '-Pkotlin.compiler.execution.strategy=in-process' '-PreactNativeArchitectures=arm64-v8a'
```

After building/installing the updated app and loading the updated JS bundle:

1. The user starts a test recording. Verify the foreground notification and
   that the phone can lock without the app holding the display awake.
2. Leave locked for at least five segment periods; verify several valid M4A
   files/receipts were completed before unlocking, rather than one long file.
3. Reopen the app. Check counts, timestamp order, upload catch-up and that the
   transcript covers speech before and after locking.
4. While locked, stop from the notification. Verify mic indicator and service
   disappear, the final segment is imported, and closure follows upload.
5. Repeat offline after starting: capture continues locally, stop works, then
   reconnect and verify one backend segment per stable ID and one closed session.
6. Reload JS while recording: service continues and UI reconnects. Kill the
   process in a separate test: no automatic restart, interruption disclosed,
   completed chunks preserved. Force-stop is expected to stop recording.
7. Test permission denial, microphone interruption, low storage, reboot, phone
   calls and longer screen-off runs with battery measurements. These are
   acceptance gates, not behavior proven by type checking or unit tests.

No microphone recording is started automatically by the build or test scripts.

## Implementation checks (14 December 2026)

- Native `:wake-lock:compileDebugKotlin` passes.
- Full `:app:assembleDebug` passes and the updated development APK is installed
  on the connected CPH2643 without clearing application data. The merged
  manifest contains `CaptureService` and its microphone service permission.
- TypeScript checking and lint for the changed recording files pass.
- The two handoff regression tests pass (failed commit and crash/replay).
- Full app lint still reports the same five existing errors and two warnings
  in push notifications, auth/settings stores and Settings UI.
- Device recording, locked-screen endurance, battery and interruption tests
  remain required; compilation is not proof of background recording reliability.
