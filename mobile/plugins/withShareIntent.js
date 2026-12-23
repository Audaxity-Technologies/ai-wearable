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
 * `ACTION_SEND` with `text/plain`, and `audio/*` for call recordings. That is the share every browser,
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

function sendFilter(mimeType) {
  return {
    action: [{ $: { 'android:name': 'android.intent.action.SEND' } }],
    category: [{ $: { 'android:name': 'android.intent.category.DEFAULT' } }],
    data: [{ $: { 'android:mimeType': mimeType } }],
  };
}

// Text (links, quotes) and, since 2026-12-22, audio: a call recording shared
// from the phone's recorder becomes a conversation.
const MIME_TYPES = ['text/plain', 'audio/*'];

function alreadyThere(activity, mimeType) {
  return (activity['intent-filter'] ?? []).some(
    (filter) =>
      (filter.action ?? []).some(
        (action) => action.$?.['android:name'] === 'android.intent.action.SEND',
      ) && (filter.data ?? []).some((data) => data.$?.['android:mimeType'] === mimeType),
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
    for (const mimeType of MIME_TYPES) {
      if (alreadyThere(activity, mimeType)) continue;
      activity['intent-filter'] = [...(activity['intent-filter'] ?? []), sendFilter(mimeType)];
    }
    return mod;
  });
};
