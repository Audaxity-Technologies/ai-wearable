# The Android dev build

Expo Go cannot record in the background. It has no microphone foreground
service, so Android suspends the recorder the moment the screen locks — which
makes a wearable test meaningless. A native build is the only way to capture
continuously, and this is what it takes on this machine.

Written 2026-11-26, after getting it working.

---

## Why Expo Go cannot do it, specifically

`app.json` asks for it:

```json
["expo-audio", { "enableBackgroundRecording": true }]
```

That config only becomes real when the native project is generated — it emits
a manifest permission and a service declaration:

```xml
<uses-permission android:name="android.permission.FOREGROUND_SERVICE_MICROPHONE"/>
<service android:name="expo.modules.audio.service.AudioRecordingService"
         android:exported="false"
         android:foregroundServiceType="microphone"/>
```

Expo Go is a pre-built app. It has neither, so `prepareToRecordAsync()`
rejects when asked for background recording. `useRecorder` catches that and
falls back, holding the screen awake instead — a workaround, not the product.

---

## Toolchain

| Piece | Where | Note |
|---|---|---|
| JDK 17 | `M:/Hello/.jdks/jdk-17.0.21+9` | pinned in `gradle.properties` |
| SDK | `C:/Users/manan/AppData/Local/Android/Sdk` | |
| NDK | 27.1.12297006 | |
| CMake | `<sdk>/cmake/4.5.1` | |
| ninja | **1.12.1, installed by hand** | see below |

### ninja had to be installed manually

The SDK shipped two CMake installs and neither was usable:

- `cmake/3.22.1` — bundles ninja **1.10.2**, too old.
- `cmake/4.5.1` — has `cmake.exe` but **no `ninja.exe` at all**.

So ninja 1.12.1 was downloaded from the ninja-build releases and dropped into
`<sdk>/cmake/4.5.1/bin/`, beside the cmake binary, which is where the Android
Gradle plugin expects to find it.

### local.properties must be rewritten after every `prebuild --clean`

`expo prebuild --clean` deletes the whole `android/` directory, this file
included. Without it the build picks cmake 3.22.1 and fails on old ninja.

```properties
sdk.dir=C:/Users/manan/AppData/Local/Android/Sdk
cmake.dir=C:/Users/manan/AppData/Local/Android/Sdk/cmake/4.5.1
```

Forward slashes. A properties file treats backslash as an escape, so
`C:\Users` silently becomes `C:Users`.

---

## Building

```powershell
cd M:\Hello\mobile\android
$env:JAVA_HOME = "M:/Hello/.jdks/jdk-17.0.21+9"
$env:GRADLE_USER_HOME = "D:/gradle"
./gradlew assembleDebug -PreactNativeArchitectures=arm64-v8a --max-workers=1
```

Both flags matter.

**`-PreactNativeArchitectures=arm64-v8a`.** `gradle.properties` lists all four
architectures, which quadruples the build for three ABIs no physical phone
here will ever load. It also multiplies how deep the generated object paths
go, which is what brings Windows' 260-character path limit into play.

**`--max-workers=1`.** Without it the build dies:

```
[CXX1429] error when building with cmake ...
# There is insufficient memory for the Java Runtime Environment to continue.
# Native memory allocation (mmap) failed to map 255852544 bytes. G1 virtual space
```

That reads like a machine too small for the job, and it is not. `prefab`
launches a **separate JVM per CMake configure task**, each reserving a G1 heap
sized from total RAM. `react-native-worklets` and `react-native-screens`
configured concurrently and reserved twice. `org.gradle.parallel=false` does
not prevent it, because those run through the worker API rather than as
parallel projects — only `--max-workers` serialises them.

Worth knowing before trusting the error message: a stale Gradle daemon was
holding 2 GB. `./gradlew --stop` reclaimed it.

---

## The Gradle cache lives on D:, deliberately

```
GRADLE_USER_HOME=D:\gradle
```

Set as a user environment variable, so terminals and Android Studio both
honour it. If a build suddenly re-downloads every dependency, that variable
has gone missing.

It was moved there because `C:` reached **61,440 bytes free of 222 GB** and
the build failed at dexing:

```
> Failed to transform expo.modules.ui-58.0.29.aar ... to match attributes
      > Execution failed for AsmClassesTransform: ...	ransformed\...jar
         > There is not enough space on the disk
```

Worth recognising that shape. The error names twenty-odd unrelated jars and
an ASM transform, which reads like a dependency or tooling conflict. It is
neither — every one of them is the same `IOException` underneath, because
Gradle writes artifact transforms into `GRADLE_USER_HOME/caches` and there
was nowhere to put them. Nothing earlier in the build noticed, because the
native stages write to the project directory on `M:` instead.

The cache was moved rather than deleted, with `robocopy /E /MOVE`, which
copies each file before removing the source so an interruption cannot lose
anything. It reclaimed 7.4 GB on `C:` and keeps a cache that grows with
every build off the drive that filled up.

A note on reading robocopy: **exit code 1 means success** ("one or more
files were copied"). Anything under 8 is fine; 8 and above are real
failures. A shell that treats non-zero as failure will call a good move a
bad one.

---

## Two separate memory failures, two different levers

They look alike and nothing about either error says which one you have.

### `--max-workers=1` for prefab's JVMs

```
[CXX1429] ... Native memory allocation (mmap) failed to map 255852544 bytes
```

`prefab` runs a JVM per CMake *configure* task. Those are Gradle tasks, so
`--max-workers` serialises them.

### CMake job pools for ninja's compilers

```
ninja: error: exception: 0xE06D7363
ninja: error: failed to create minidump: LoadLibrary('dbghelp.dll'):
  The paging file is too small for this operation to complete.
```

This one is ninja compiling C++ *inside* a single Gradle task. ninja runs one
clang++ per logical core — twelve here — and `--max-workers` has no effect on
it, because there is only one Gradle task running. The cap has to be set at
CMake configure time, in `android/app/build.gradle`:

```gradle
externalNativeBuild {
    cmake {
        arguments "-DCMAKE_JOB_POOLS=compile=3;link=1",
                  "-DCMAKE_JOB_POOL_COMPILE=compile",
                  "-DCMAKE_JOB_POOL_LINK=link"
    }
}
```

**`expo prebuild` regenerates `app/build.gradle`, so this block has to be put
back afterwards**, exactly like `local.properties`. If a build starts dying
on the paging file again, check that it is still there.

Do not read "the paging file is too small" as a Windows setting to change.
The page file here is system-managed and 28 GB; the build simply asked for
more commit than a 15 GB machine had left. Shaving the job count is the fix,
not growing the page file.

### Checking headroom before a build

```powershell
$p = Get-CimInstance Win32_PerfRawData_PerfOS_Memory
[Math]::Round(($p.CommitLimit - $p.CommittedBytes)/1GB, 2)
```

Under about 4 GB, the native build is at risk. `./gradlew --stop` reliably
returns 2 GB or so, because an idle daemon from the previous build keeps its
heap committed. A running Metro costs about 1 GB per instance.

---

## Getting it onto the phone

```powershell
$adb = "C:\Users\manan\AppData\Local\Android\Sdk\platform-tools\adb.exe"
& $adb install -r M:\Hello\mobile\android\app\build\outputs\apk\debug\app-debug.apk
```

A debug build loads its JavaScript from Metro, so Metro has to be reachable.

### Tethered, for verifying a change

`adb reverse` maps the phone's own localhost back to this laptop, which skips
every Wi-Fi question:

```powershell
& $adb reverse tcp:8081 tcp:8081
& $adb reverse tcp:8012 tcp:8012
```

The app can then use `http://localhost:8012` as its backend. The mapping dies
with the cable.

### Untethered, for a day of wear

The cable is gone, so the phone needs a real address for this laptop. There
are two, and which one is right depends on how the phone is connected:

| Phone is on | Use | Why |
|---|---|---|
| this laptop's Mobile Hotspot | `http://192.168.137.1:8012` | `192.168.137.1` is the Windows hotspot's own address |
| the same Wi-Fi as the laptop | `http://172.20.189.15:8012` | the laptop's address on that network |

Prefer the hotspot. The address is fixed, and it cannot be broken by client
isolation — which many shared and institutional networks turn on, and which
silently blocks phone-to-laptop traffic while leaving the internet working.

The backend must be bound to `0.0.0.0`, not `127.0.0.1`, or nothing off the
laptop can reach it. `scripts/serve.ps1` already does.

---

## Things that bit, worth not re-learning

**The generated project goes stale and says nothing.** The manifest was
generated 19 Nov; `expo-location` was added to `app.json` on 21 Nov. The APK
would have had **no location permission at all**, so every conversation would
have come back "no place captured" and it would have looked like a bug in the
capture code rather than a missing permission. Re-run prebuild after touching
`app.json`.

**`expo-location` adds fine location whether you asked for it or not.** Place
capture rounds every coordinate to three decimal places on purpose, and
`Accuracy.Balanced` needs only the coarse permission, so fine is now blocked
explicitly:

```json
"blockedPermissions": ["android.permission.ACCESS_FINE_LOCATION"]
```

Verify it after a prebuild — `tools:node="remove"` on the fine-location line
means the manifest merger strips it from the APK:

```powershell
Select-String ACCESS_FINE_LOCATION M:\Hello\mobile\android\app\src\main\AndroidManifest.xml
```

**A directory handle can block prebuild.** `EBUSY: resource busy or locked,
rmdir 'android'` means a Gradle daemon still has it open. `./gradlew --stop`
first.

---

## What a dev build still is not

It loads JavaScript from Metro, so the laptop has to be awake and serving for
the whole test. A genuinely standalone app needs a release build
(`assembleRelease` with a signing key), which bundles the JS into the APK.

For "phone in pocket, laptop on the desk" the dev build is enough. For "phone
in pocket, laptop shut" it is not.
