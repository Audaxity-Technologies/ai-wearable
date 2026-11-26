// Metro configuration.
//
// `expo-sqlite`'s web worker imports a .wasm binary, which Metro will not
// resolve unless wasm is registered as an asset extension. Without this the
// web bundle fails outright. Native builds are unaffected; this exists so the
// app can also be previewed in a browser.
const { getDefaultConfig } = require('expo/metro-config');

const config = getDefaultConfig(__dirname);

config.resolver.assetExts.push('wasm');

// Do not watch the native build output.
//
// A gradle build writes paths Metro cannot stat on Windows - the Android
// resource merger produces names containing "?", e.g.
//   android/app/build/.../mergeDebugResources/merged.dir/values-tr/?/...
// and Metro's watcher dies on them:
//   Error: UNKNOWN: unknown error, lstat '...values-tr\?\...'
//
// It takes the bundler down with it, so the app shows a white screen for
// no visible reason and the only clue is in the Metro log. Nothing in
// these directories is ever bundled, so excluding them costs nothing and
// stops every future `gradlew assemble` from killing the dev server.
config.resolver.blockList = [
  ...(Array.isArray(config.resolver.blockList)
    ? config.resolver.blockList
    : config.resolver.blockList
      ? [config.resolver.blockList]
      : []),
  /\/android\/app\/build\/.*/,
  /\/android\/build\/.*/,
  /\/android\/\.cxx\/.*/,
  /\/android\/.*\/build\/intermediates\/.*/,
  /\/ios\/build\/.*/,
];

// wa-sqlite uses SharedArrayBuffer on web, which browsers only expose to
// cross-origin-isolated pages.
config.server = config.server ?? {};
const previousEnhance = config.server.enhanceMiddleware;
config.server.enhanceMiddleware = (middleware, server) => {
  const base = previousEnhance ? previousEnhance(middleware, server) : middleware;
  return (req, res, next) => {
    res.setHeader('Cross-Origin-Opener-Policy', 'same-origin');
    res.setHeader('Cross-Origin-Embedder-Policy', 'credentialless');
    return base(req, res, next);
  };
};

module.exports = config;
