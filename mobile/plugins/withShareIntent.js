/**
 * Make Audaxity appear in the Android share sheet.
 *
 * ## Why a plugin and not app.json
 *
 * `android/` is a prebuild output and gitignored, so a hand-edited
 * AndroidManifest.xml is erased by the next `expo prebuild`. `app.json`'s
 * own `intentFilters` is shaped for deep links — it assumes a VIEW action
 * with a data scheme and adds BROWSABLE — which is the wrong shape for a
 * share and would leave the filter subtly wrong rather than obviously
 * broken. Writing the filter here says exactly what is meant and survives.
 *
 * ## What the filter claims, and what it does not
 *
 * `ACTION_SEND` with `text/plain` only. That is the share every browser,
 * messaging app and notes app produces for a link or a quote.
 *
 * Deliberately NOT claimed: `image/*`, `application/pdf`, `*` /* or
 * ACTION_SEND_MULTIPLE. Appearing in the share sheet for a photo and then
 * saying "not supported" is worse than not appearing — the share sheet is
 * a list of apps that can handle a thing, and being in it is a promise.
 * The native module reports an unsupported type anyway, because a filter
 * can still be matched by an app that lies about its mime type.
 */

const { withAndroidManifest, AndroidConfig } = require('expo/config-plugins');

const SEND_FILTER = {
  action: [{ $: { 'android:name': 'android.intent.action.SEND' } }],
  category: [{ $: { 'android:name': 'android.intent.category.DEFAULT' } }],
  data: [{ $: { 'android:mimeType': 'text/plain' } }],
};

function alreadyThere(activity) {
  return (activity['intent-filter'] ?? []).some((filter) =>
    (filter.action ?? []).some(
      (action) =>
        action.$?.['android:name'] === 'android.intent.action.SEND',
    ),
  );
}

module.exports = function withShareIntent(config) {
  return withAndroidManifest(config, (mod) => {
    const application = AndroidConfig.Manifest.getMainApplicationOrThrow(
      mod.modResults,
    );
    const activity = (application.activity ?? []).find(
      (entry) => entry.$?.['android:name'] === '.MainActivity',
    );
    if (!activity) {
      throw new Error(
        'withShareIntent: no .MainActivity to attach the share filter to',
      );
    }

    // Idempotent: a plugin runs again on every prebuild, and a duplicate
    // filter would register the app twice in the share sheet.
    if (alreadyThere(activity)) return mod;

    activity['intent-filter'] = [
      ...(activity['intent-filter'] ?? []),
      SEND_FILTER,
    ];
    return mod;
  });
};
