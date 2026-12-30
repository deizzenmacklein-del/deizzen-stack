// Expo config plugin for the Android build settings.
// It changes the generated android/gradle.properties at prebuild time, so the
// android folder stays generated (not committed).

const { withGradleProperties } = require('expo/config-plugins');

// DEIZZEN_ABIS is set in eas.json per build profile. Default: arm64-v8a, the
// CPU type of almost all Android phones. The emulator profile uses x86_64 so
// the same code can be tested on the Android emulator.
const ABIS = process.env.DEIZZEN_ABIS || 'arm64-v8a';

const SETTINGS = {
  // Build only one CPU type. The other 3 types added about 51 MB to the APK.
  reactNativeArchitectures: ABIS,
  // Sign with v1 + v2. The first APK had v2 only, so Android 6 and older
  // could not read its signature. v2 is still used on Android 7 and newer.
  'android.injected.signing.v1-enabled': 'true',
  'android.injected.signing.v2-enabled': 'true',
  // The app does not show GIF or WebP images: do not add those libraries.
  'expo.gif.enabled': 'false',
  'expo.webp.enabled': 'false',
  // Compress the native libraries in the APK. This makes the download about
  // 12 MB smaller. Android unpacks them when the app is installed.
  'expo.useLegacyPackaging': 'true',
  // Remove resources that the app does not use.
  'android.enableShrinkResourcesInReleaseBuilds': 'true',
};

module.exports = function withAndroidBuild(config) {
  return withGradleProperties(config, (cfg) => {
    for (const [key, value] of Object.entries(SETTINGS)) {
      const prop = { type: 'property', key, value };
      const index = cfg.modResults.findIndex((item) => item.type === 'property' && item.key === key);
      if (index >= 0) {
        cfg.modResults[index] = prop;
      } else {
        cfg.modResults.push(prop);
      }
    }
    return cfg;
  });
};
