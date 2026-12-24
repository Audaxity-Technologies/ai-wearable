/**
 * Something you are putting into memory rather than saying into it.
 *
 * Reached two ways: from the Android share sheet, and by hand from the
 * saved list. Both land here because a share should be reviewable before
 * it is kept — the share sheet is one tap and plenty of them are taps you
 * did not mean.
 *
 * ## It is shown before it is saved, on purpose
 *
 * The tempting version saves instantly and shows a toast. That is worse
 * for two reasons: a mis-tapped share goes into your memory with nothing
 * to stop it, and the one moment the user has context — right now, having
 * just shared it — is the only moment they will ever bother to write why.
 * The note box is the point of this screen.
 *
 * ## What it refuses to pretend
 *
 * A file or image share says so plainly rather than saving an empty row.
 * The native module reports the type it could not handle, because a share
 * sheet entry is a promise and a silent failure breaks it.
 */

import { Redirect, useLocalSearchParams, useRouter } from 'expo-router';
import { useCallback, useMemo, useState } from 'react';
import {
  KeyboardAvoidingView,
  Platform,
  ScrollView,
  StyleSheet,
  TextInput,
} from 'react-native';
import { Text } from '@/ui/Text';

import { useSaveItem } from '@/api/hooks';
import {
  clearTakenShare,
  shareIntentAvailable,
  takePendingShare,
} from '@/../modules/share-intent';
import {
  Badge,
  Button,
  Card,
  ErrorBanner,
  Quote,
  Row,
  Screen,
} from '@/ui/components';
import { colors, radius, space, type, themed } from '@/ui/theme';

const URL_PATTERN = /https?:\/\/[^\s<>"']+/i;

export default function SaveScreen() {
  const router = useRouter();
  const save = useSaveItem();
  const params = useLocalSearchParams<{ text?: string; title?: string }>();

  // A share handed over by the native module, taken once. Params are the
  // fallback for anything that routed here with text already in hand.
  // Read, not awaited in an effect: `takePendingShare` is idempotent, so
  // this is safe during render and avoids a setState-in-effect cascade.
  const payload = takePendingShare();
  const [text, setText] = useState(payload?.text ?? params.text ?? '');
  const [note, setNote] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const title = payload?.title ?? params.title ?? null;
  const url = useMemo(() => URL_PATTERN.exec(text)?.[0] ?? null, [text]);
  const unsupported = payload?.unsupported ?? false;

  const onSave = useCallback(async () => {
    const body = text.trim();
    if (!body) return;
    setError(null);
    try {
      await save.mutateAsync({
        text: body,
        title,
        source_app: payload?.sourceApp ?? null,
        note: note.trim(),
        saved_at: new Date().toISOString(),
      });
      clearTakenShare();
      setSaved(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, [save, text, title, note, payload]);

  // A call recording or other audio: imported as a conversation instead.
  if (payload?.audioUri) return <Redirect href="/import" />;

  if (unsupported) {
    return (
      <Screen>
        <ScrollView contentContainerStyle={styles.container}>
          <Card style={{ borderColor: colors.warning }}>
            <Text style={type.heading}>That is not text</Text>
            <Text style={[type.dim, { marginTop: space.sm }]}>
              Audaxity can save links and text. {payload?.mimeType || 'This'}{' '}
              needs file handling, which it does not do yet — so it is
              saying so rather than keeping an empty row.
            </Text>
            <Button
              title="Close"
              variant="secondary"
              onPress={() => {
                clearTakenShare();
                router.back();
              }}
              style={{ marginTop: space.lg }}
            />
          </Card>
        </ScrollView>
      </Screen>
    );
  }

  if (saved) {
    return (
      <Screen>
        <ScrollView contentContainerStyle={styles.container}>
          <Card>
            <Row>
              <Badge label="saved" color={colors.success} />
            </Row>
            <Text style={[type.body, { marginTop: space.sm }]}>
              It is in your memory, filed under today.
            </Text>
            <Text style={[type.tiny, { marginTop: space.xs }]}>
              Saved material is kept apart from what you said, and labelled
              that way wherever it appears.
            </Text>
            <Row style={{ gap: space.sm, marginTop: space.lg }}>
              <Button title="Done" onPress={() => router.back()} />
              <Button
                title="See saved"
                variant="secondary"
                onPress={() => router.replace('/saved')}
              />
            </Row>
          </Card>
        </ScrollView>
      </Screen>
    );
  }

  return (
    <Screen>
      <KeyboardAvoidingView
        style={{ flex: 1 }}
        behavior={Platform.OS === 'ios' ? 'padding' : 'height'}
      >
        <ScrollView contentContainerStyle={styles.container}>
          {error ? <ErrorBanner message={error} /> : null}

          <Card>
            <Row style={{ gap: space.xs, flexWrap: 'wrap' }}>
              <Badge
                label={url ? 'link' : 'note'}
                color={url ? colors.accent : colors.textDim}
              />
              {payload?.sourceApp ? (
                <Badge label={payload.sourceApp} color={colors.textFaint} />
              ) : null}
            </Row>

            {title ? (
              <Text style={[type.heading, { marginTop: space.sm }]}>
                {title}
              </Text>
            ) : null}

            {/* Editable, because a share often carries more than you want
                and trimming it now is easier than ever finding it again. */}
            <TextInput
              value={text}
              onChangeText={setText}
              multiline
              placeholder="Paste a link, or anything worth keeping"
              placeholderTextColor={colors.textFaint}
              style={[styles.input, { minHeight: 90, marginTop: space.md }]}
            />

            {url ? <Quote text={url} /> : null}
          </Card>

          <Card>
            <Text style={type.heading}>Why are you keeping it?</Text>
            <Text style={[type.dim, { marginTop: space.xs }]}>
              One line now is worth more than the link itself later. This is
              the only moment you still know.
            </Text>
            <TextInput
              value={note}
              onChangeText={setNote}
              multiline
              placeholder="For the lease conversation with the landlord…"
              placeholderTextColor={colors.textFaint}
              style={[styles.input, { minHeight: 64, marginTop: space.md }]}
            />
          </Card>

          <Row style={{ gap: space.sm }}>
            <Button
              title={save.isPending ? 'Saving…' : 'Save'}
              onPress={() => void onSave()}
              disabled={save.isPending || !text.trim()}
            />
            <Button
              title="Discard"
              variant="ghost"
              onPress={() => {
                // Explicitly handled, so it does not reopen next time.
                clearTakenShare();
                router.back();
              }}
            />
          </Row>

          {!shareIntentAvailable ? (
            <Text style={[type.tiny, { textAlign: 'center' }]}>
              This build cannot receive shares from other apps — paste here
              instead. Sharing needs the app rebuilt.
            </Text>
          ) : null}
        </ScrollView>
      </KeyboardAvoidingView>
    </Screen>
  );
}

const styles = themed(() => StyleSheet.create({
  container: { padding: space.lg, gap: space.md, paddingBottom: space.xxl },
  input: {
    color: colors.text,
    fontSize: 15,
    lineHeight: 21,
    padding: space.md,
    borderRadius: radius.sm,
    backgroundColor: colors.surfaceAlt,
    textAlignVertical: 'top',
  },
}));
