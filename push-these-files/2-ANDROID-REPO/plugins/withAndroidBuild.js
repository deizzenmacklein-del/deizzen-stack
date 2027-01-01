// Expo config plugin for the Android build settings.
// It changes the generated android/gradle.properties at prebuild time, so the
// android folder stays generated (not committed).

const fs = require('fs');
const path = require('path');
const { withGradleProperties, withAndroidManifest } = require('expo/config-plugins');

// DEIZZEN_ABIS is set in eas.json per build profile. Default: arm64-v8a, the
// CPU type of almost all Android phones. The emulator profile uses x86_64 so
// the same code can be tested on the Android emulator.
const ABIS = process.env.DEIZZEN_ABIS || 'arm64-v8a';

const SETTINGS = {
  // Build only one CPU type. The other 3 types added about 51 MB to the APK.
  reactNativeArchitectures: ABIS,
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
  config = withGradleProperties(config, (cfg) => {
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
  // Firebase phone alerts: when google-services.json is in the project root,
  // point the Android build at it. Without the file the app still builds and
  // runs; push is simply not available in that build.
  const gsPath = path.resolve(process.cwd(), 'google-services.json');
  if (fs.existsSync(gsPath)) {
    config.android = { ...(config.android || {}), googleServicesFile: './google-services.json' };
  }
  // Test builds that point at a local http backend need cleartext HTTP.
  // Release builds use https and are not changed.
  if ((process.env.EXPO_PUBLIC_API_BASE || '').startsWith('http://')) {
    config = withAndroidManifest(config, (cfg) => {
      const app = cfg.modResults.manifest.application && cfg.modResults.manifest.application[0];
      if (app) app.$['android:usesCleartextTraffic'] = 'true';
      return cfg;
    });
  }
  return config;
};
