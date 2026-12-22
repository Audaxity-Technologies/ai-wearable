/**
 * Keeps expo-gl's classes in release builds.
 *
 * Its GLView extends TextureView, not ExpoView, so no shipped keep rule
 * covers it. Expo creates the view by reflection through its
 * (Context, AppContext) constructor; R8 removed that constructor, and the
 * release app closed the moment a screen with the orb opened ("Didn't find
 * a correct constructor for class ..."). Debug builds are not shrunk, so
 * only a release build shows it.
 */
const fs = require('fs');
const path = require('path');
const { withDangerousMod } = require('expo/config-plugins');

const RULE = '-keep class expo.modules.gl.** { *; }';

module.exports = function withKeepGLView(config) {
  return withDangerousMod(config, [
    'android',
    (cfg) => {
      const file = path.join(cfg.modRequest.platformProjectRoot, 'app', 'proguard-rules.pro');
      const text = fs.existsSync(file) ? fs.readFileSync(file, 'utf8') : '';
      if (!text.includes(RULE)) {
        fs.writeFileSync(file, `${text.trimEnd()}\n\n# expo-gl GLView, made by reflection (plugins/withKeepGLView.js)\n${RULE}\n`);
      }
      return cfg;
    },
  ]);
};
