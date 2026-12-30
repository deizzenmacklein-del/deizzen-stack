# Deizzen Stack — Android app

React Native (Expo) client for Deizzen Stack.

**Stage 1 (this version): design only.** The home screen matches `design/home.png` with sample data. There is no server connection. Other tabs show "Coming soon". Profile has **Check for updates** and the current version number.

## What is in the app

- `App.tsx` — fonts (Poppins), splash screen, tab state, hidden status bar (no phone frame, no status bar).
- `src/components/Background.tsx` — space background: navy gradient, planet with glowing limb, bottom horizon glow, stars. Pure vector, no bitmaps.
- `src/components/ProfileCard.tsx` — Deizzen User card, Premium pill, "Days Left: 24", camera badge.
- `src/components/StatRow.tsx` — Server (1) and Online Users (248) cards.
- `src/components/ServerHealthCard.tsx` — 98% ring, glowing line chart, CPU / RAM / Speed row.
- `src/components/TileRow.tsx` — Protocols and Quick Actions tiles.
- `src/components/Header.tsx`, `Logo.tsx`, `GlowCard.tsx`, `Avatar.tsx` — header, brand mark, glass cards, sample photo avatar.
- `src/components/BottomBar.tsx` — Home, Users, center +, Servers, Profile.
- `src/screens/HomeScreen.tsx` — the home screen (design match).
- `src/screens/ComingSoonScreen.tsx` — Users, Servers and the center + tab.
- `src/screens/ProfileScreen.tsx` — profile, version, **Check for updates**.
- `src/updates.ts` — over-the-air update logic (Expo Update / `expo-updates`).
- `assets/` — app icon, adaptive icon, splash icon (generated from the brand mark) and `avatar.jpg` (sample photo, 256x256, about 9 KB).

All data on the home screen is sample data (1 server, 248 users, 98%, 32%, 48%, 145 Mbps, 3 notifications, 24 days left).

## Run locally

```sh
npm install
npx expo start
```

Type check: `npx tsc --noEmit`. Web preview (for layout checks only): `npx expo export --platform web --output-dir dist-web`.

## Version and native runtime

- `expo.version` in `app.json` — displayed in Profile (currently `1.0.0`).
- `expo.runtimeVersion` in `app.json` — tells which APK can run which over-the-air update (currently `1.0.0`).
- Update channel: `preview` (set in `eas.json` build profile and used by the OTA workflow).

**Bump `runtimeVersion` when native parts change:** add or remove a native module in `package.json`, upgrade Expo SDK or React Native, change `app.json` native settings (icon, splash, permissions, package name, plugins), or change files in `assets/` used by native code. After a bump, the Build APK workflow makes a new APK. JS/TS-only changes need no bump and go out over the air.

## Add EXPO_TOKEN to GitHub Secrets (step by step)

The workflows need an Expo access token. Never put it in a file in this repo.

1. Sign in at https://expo.dev with the account that should own the project.
2. Open https://expo.dev/settings/access-tokens (Account settings > Access tokens).
3. Click **Create token**. Give it a name such as `deizzen-stack-android-github` and copy the token. You see it only once.
4. Open https://github.com/deizzenmacklein-del/deizzen-stack-android in a browser.
5. Click **Settings** > **Secrets and variables** > **Actions**.
6. Under **Repository secrets**, click **New repository secret**.
7. Name it exactly `EXPO_TOKEN`. Paste the token in **Secret**. Click **Add secret**.
8. Make sure the repository has the `preview` branch. Push or open a pull request to `preview` to start the workflows.

The workflows read the token as `${{ secrets.EXPO_TOKEN }}`. No token, key or password is stored in the code.

## GitHub Actions

### 1. `Build APK` (`.github/workflows/build-apk.yml`)

- Runs on a push to `preview` that changes native files (`app.json`, `eas.json`, `package.json`, `package-lock.json`, `assets/**`, `plugins/**`) or manually from **Actions > Build APK > Run workflow**.
- Builds one installable APK with Expo Build (EAS Build, profile `preview`, `buildType: apk`, internal distribution, channel `preview`).
- Downloads the APK, checks its signature, and attaches it to a GitHub Release tagged `apk-r<runtimeVersion>-<run number>`.
- First run links the Expo project automatically (`eas init`, `eas update:configure`) and commits `projectId` / `updates.url` back to `app.json` (not a secret).
- Manual runs can pick the `armeabi-v7a` profile (32-bit APK, same signing key) or the `emulator` profile. The emulator profile builds an x86_64 test APK for the Android emulator and uploads it as a workflow artifact. It does not create a Release.

## APK size, CPU type and signing

- `plugins/withAndroidBuild.js` sets the Android build options at prebuild time, so the `android` folder stays generated.
- The `preview` profile builds only the `arm64-v8a` CPU type (almost all Android phones since 2016). The `emulator` profile builds `x86_64`. The old 4-type APK was 75,267,361 bytes; the arm64-only APK is about 12 MB.
- Native libraries are compressed in the APK (`expo.useLegacyPackaging=true`), unused resources are removed (`android.enableShrinkResourcesInReleaseBuilds=true`), GIF and WebP support are off, and 3 unused permissions are blocked (`android.blockedPermissions` in `app.json`).
- Minimum Android version: 7.0 (API 24). Expo SDK 58 / React Native 0.88 do not run on Android 6 or older.
- APKs are signed with the v2 scheme (Android 7.0 and newer use it). EAS Build keeps the keystore and signs every build with the same key, so an update installs over the old app.
- The workflow checks the certificate SHA-256 of each new APK (`EXPECTED_CERT_SHA256` in `build-apk.yml`, value `5dfa8847d9c47989cb0605c4fd8858fd1ffae86aa563da69143dde0b27780aa5`) and fails if a build ever uses another key. The value is public and is shown in the Release notes.
- An installed app from a different key cannot be updated in place. Uninstall the old app first in that case.

### 2. `Publish OTA update` (`.github/workflows/update.yml`)

- Runs on every push to `preview`.
- Publishes an Expo Update with `eas update --branch preview --platform android` (JS bundle and assets only).
- Writes `update-manifest.json` (public, no secrets) with the runtime version and update group, and commits it back with `[skip ci]`.
- If `runtimeVersion` differs from the previous manifest, the job summary says that a new APK is needed, and the "Build APK" workflow publishes it.

## "Check for updates" in the app

Profile > **Check for updates**:

1. Reads `update-manifest.json` from the `preview` branch.
2. If the newest update needs a newer native runtime than this APK has, it shows "The newest update needs a newer APK…" and an **Open GitHub Releases** button. It does not download that update.
3. Otherwise it calls `Updates.checkForUpdateAsync()`. If an update exists, it downloads it with `Updates.fetchUpdateAsync()` and restarts the app with `Updates.reloadAsync()`.
4. With no update it shows "You have the latest update. Version 1.0.0."

In Expo Go or a development session, updates are disabled, so the app shows that updates work only in the installed APK.

## Mobile data

- The background, glow, chart and brand mark are vector code, not images. The only bitmap is the sample avatar (about 9 KB) plus the icon, adaptive icon and splash icon (a few KB each).
- Only 4 Poppins font weights (400, 500, 600, 700) are bundled.
- OTA updates contain only the Android JS bundle, the fonts and the icon font. No source maps, no iOS bundle.
- The APK for arm64 phones is about 12 MB (the first APK with 4 CPU types was 72 MB).
- `Runtime` is pinned in `app.json` so Expo Update never sends an incompatible update to an old APK.

## Reference

`deizzenmacklein-del/deizzen-stack` was read only as a reference for naming and protocol names (SSH, Trojan, VLESS, VMess). No code, passwords, tokens, keys or user data were copied from it.
