/**
 * Import a recording made elsewhere: a phone call, a voice note.
 *
 * Arrives two ways. Shared from the phone's call recorder (or any app that
 * shares audio), in which case the share is waiting in the native module;
 * or opened from the app, where the user picks a file. Either way the file
 * is copied into the app's cache, uploaded whole, and the server turns it
 * into a conversation like any other.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'expo-router';
import { useState } from 'react';
import { ScrollView, StyleSheet, Switch, TextInput, View } from 'react-native';

import { useApi } from '@/api/hooks';
import {
  audioImportAvailable,
  clearTakenShare,
  copyAudio,
  pickAudio,
  takePendingShare,
  type CopiedAudio,
} from '@/../modules/share-intent';
import { useSettings } from '@/store/settings';
import { Button, Card, ErrorBanner, Loading, Row, Screen, plainError } from '@/ui/components';
import { Icon } from '@/ui/Icon';
import { Text } from '@/ui/Text';
import { colors, formatDate, radius, space, themed, type } from '@/ui/theme';

function megabytes(bytes: number): string {
  return `${(bytes / (1024 * 1024)).toFixed(bytes < 10 * 1024 * 1024 ? 1 : 0)} MB`;
}

export default function ImportScreen() {
  const router = useRouter();
  const api = useApi();
  const queries = useQueryClient();
  const tz = useSettings((s) => s.tz);

  // A share is taken once; picking another file replaces it.
  const [source, setSource] = useState<string | null>(() => {
    const uri = takePendingShare()?.audioUri ?? null;
    if (uri) clearTakenShare();
    return uri;
  });
  const copy = useQuery({
    queryKey: ['import-copy', source],
    queryFn: () => copyAudio(source!),
    enabled: !!source,
    staleTime: Infinity,
    gcTime: 0,
    retry: false,
  });
  const file: CopiedAudio | null = copy.data ?? null;
  const [callChoice, setIsCall] = useState<boolean | null>(null);
  const isCall = callChoice ?? !(file && /voice|note|memo/i.test(file.name));
  const [title, setTitle] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const copying = copy.isFetching;

  async function choose() {
    setError(null);
    const uri = await pickAudio();
    if (uri) setSource(uri);
  }

  async function send() {
    if (!file || !api) return;
    setBusy(true);
    setError(null);
    try {
      const session = await api.importRecording({
        uri: file.uri,
        mimeType: file.mimeType,
        tz,
        // The recorder last writes the file when the call ends; the server
        // works out the start from the length.
        startedAt: null,
        title: title.trim() || (isCall ? 'Phone call' : null),
        isCall,
        ...(file.modifiedAt ? { endedAt: new Date(file.modifiedAt).toISOString() } : {}),
      });
      await queries.invalidateQueries({ queryKey: ['sessions'] });
      router.replace(`/conversation/${session.id}`);
    } catch (e) {
      setError(plainError(e instanceof Error ? e.message : String(e)));
      setBusy(false);
    }
  }

  if (!audioImportAvailable) {
    return (
      <Screen>
        <View style={styles.container}>
          <Card>
            <Text style={type.heading}>Only in the Android app</Text>
            <Text style={[type.dim, { marginTop: space.sm }]}>
              Importing call recordings needs the Audaxity app on your phone.
            </Text>
          </Card>
        </View>
      </Screen>
    );
  }

  return (
    <Screen>
      <ScrollView contentContainerStyle={styles.container} keyboardShouldPersistTaps="handled">
        <View style={styles.intro}>
          <View style={styles.pin}>
            <Icon name="call" size={22} color={colors.onPastel} />
          </View>
          <Text style={[type.heading, { flex: 1 }]}>Add a call to your memory</Text>
        </View>
        <Text style={type.dim}>
          Audaxity transcribes it, writes the summary, and keeps track of anything promised, just
          like a recording. In your phone’s call recordings, use Share → Audaxity, or choose the
          file here.
        </Text>

        {copying ? (
          <Loading label="Reading the recording…" />
        ) : file ? (
          <Card>
            <Row style={{ gap: space.md }}>
              <Icon name="audio_file" size={22} color={colors.textDim} />
              <View style={{ flex: 1 }}>
                <Text style={type.body} numberOfLines={2}>
                  {file.name}
                </Text>
                <Text style={type.tiny}>
                  {megabytes(file.size)}
                  {file.modifiedAt ? ` · ${formatDate(new Date(file.modifiedAt).toISOString())}` : ''}
                </Text>
              </View>
            </Row>

            <Row style={styles.toggle}>
              <Text style={[type.body, { flex: 1 }]}>This is a phone call</Text>
              <Switch
                value={isCall}
                onValueChange={setIsCall}
                trackColor={{ false: colors.line, true: colors.mint }}
                thumbColor={isCall ? colors.ink : colors.surface}
              />
            </Row>

            <TextInput
              value={title}
              onChangeText={setTitle}
              placeholder={isCall ? 'Who was it with? (optional)' : 'A name for it (optional)'}
              placeholderTextColor={colors.textFaint}
              style={styles.input}
              maxLength={120}
            />

            <Button
              title={busy ? 'Uploading…' : 'Add to my memory'}
              onPress={() => void send()}
              loading={busy}
              style={{ marginTop: space.md }}
            />
            {busy ? (
              <Text style={[type.tiny, { marginTop: space.sm, textAlign: 'center' }]}>
                A long call can take a minute or two to upload. Keep the app open.
              </Text>
            ) : (
              <Button
                title="Choose a different file"
                variant="ghost"
                onPress={() => void choose()}
                style={{ marginTop: space.xs }}
              />
            )}
          </Card>
        ) : (
          <Button title="Choose a recording" onPress={() => void choose()} />
        )}

        {copy.isError ? (
          <ErrorBanner message={plainError(String(copy.error))} />
        ) : null}
        {error ? <ErrorBanner message={error} /> : null}
      </ScrollView>
    </Screen>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    container: { padding: space.lg, gap: space.md },
    intro: { flexDirection: 'row', alignItems: 'center', gap: space.md },
    pin: {
      width: 44,
      height: 44,
      borderRadius: 22,
      backgroundColor: colors.mint,
      alignItems: 'center',
      justifyContent: 'center',
    },
    toggle: { marginTop: space.md, justifyContent: 'space-between' },
    input: {
      color: colors.text,
      fontSize: 15,
      lineHeight: 21,
      padding: space.md,
      borderRadius: radius.sm,
      backgroundColor: colors.surfaceAlt,
      marginTop: space.md,
    },
  }),
);
