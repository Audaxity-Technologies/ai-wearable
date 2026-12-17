/**
 * Lets the release build talk to the server over plain http://.
 *
 * Android refuses cleartext in release builds by default; only the debug
 * manifest allowed it, which is why the dev build reached the laptop and a
 * release build would not have. The server is reached over the home Wi-Fi
 * or over Tailscale, whose WireGuard tunnel already encrypts everything,
 * so the app has no HTTPS endpoint to use. If the server ever moves behind
 * a public HTTPS address, delete this plugin from app.json.
 */
const { withAndroidManifest } = require('expo/config-plugins');

module.exports = function withCleartextTraffic(config) {
  return withAndroidManifest(config, (cfg) => {
    const app = cfg.modResults.manifest.application?.[0];
    if (app) app.$['android:usesCleartextTraffic'] = 'true';
    return cfg;
  });
};
