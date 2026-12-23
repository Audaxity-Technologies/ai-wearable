/**
 * Setting up "remember every call".
 *
 * Android lets only the phone's own dialer record a call, so this screen
 * says that plainly and sets up the two halves: the dialer records, and
 * Audaxity is allowed to find those recordings and import them.
 */

import { useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'expo-router';
import { useState } from 'react';
import { Platform, ScrollView, StyleSheet, Switch, View } from 'react-native';

import { useApi } from '@/api/hooks';
import { hasCallAccess, importNewCalls, requestCallAccess } from '@/recording/calls';
import { useSettings } from '@/store/settings';
import { Button, Card, LinkButton, Row, Screen } from '@/ui/components';
import { Icon } from '@/ui/Icon';
import { Text } from '@/ui/Text';
import { colors, radius, space, themed, type } from '@/ui/theme';

function Step({ n, title, children }: { n: number; title: string; children: React.ReactNode }) {
  return (
    <View style={styles.step}>
      <View style={styles.number}>
        <Text style={[type.body, { color: colors.onPastel, fontWeight: '700' }]}>{n}</Text>
      </View>
      <View style={{ flex: 1, gap: space.xs }}>
        <Text style={[type.body, { fontWeight: '600' }]}>{title}</Text>
        {children}
      </View>
    </View>
  );
}

export default function CallsScreen() {
  const router = useRouter();
  const api = useApi();
  const queries = useQueryClient();
  const tz = useSettings((s) => s.tz);
  const on = useSettings((s) => s.importCalls);
  const set = useSettings((s) => s.set);
  const [note, setNote] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);

  async function toggle(next: boolean) {
    setNote(null);
    if (!next) {
      await set({ importCalls: false });
      return;
    }
    const allowed = (await hasCallAccess()) || (await requestCallAccess());
    if (!allowed) {
      setNote('Audaxity needs to read audio files to find your call recordings. Allow it in your phone’s settings for Audaxity, under Permissions → Music and audio.');
      return;
    }
    await set({ importCalls: true });
    void check();
  }

  async function check() {
    if (!api) return;
    setChecking(true);
    setNote(null);
    try {
      const sent = await importNewCalls(api, tz);
      if (sent > 0) {
        await queries.invalidateQueries({ queryKey: ['sessions'] });
        setNote(`${sent} ${sent === 1 ? 'call' : 'calls'} added. They appear in Conversations once processed.`);
      } else {
        setNote('No new call recordings found. Make a short test call with recording on, then check again.');
      }
    } finally {
      setChecking(false);
    }
  }

  if (Platform.OS !== 'android') {
    return (
      <Screen>
        <View style={styles.container}>
          <Card>
            <Text style={type.heading}>Only on Android</Text>
            <Text style={[type.dim, { marginTop: space.sm }]}>
              Calls are imported by the Audaxity app on an Android phone.
            </Text>
          </Card>
        </View>
      </Screen>
    );
  }

  return (
    <Screen>
      <ScrollView contentContainerStyle={styles.container}>
        <View style={styles.intro}>
          <View style={styles.badge}>
            <Icon name="call" size={22} color={colors.onPastel} />
          </View>
          <Text style={[type.heading, { flex: 1 }]}>Remember every call</Text>
        </View>
        <Text style={type.dim}>
          Each call becomes a conversation: a summary, the promises made, and reminders. Android
          lets only your Phone app record calls, so your phone records them and Audaxity picks each
          one up by itself.
        </Text>

        <Card>
          <Step n={1} title="Turn on call recording in your Phone app">
            <Text style={type.dim}>
              Phone → ⋮ (top right) → Settings → Call recording → Always record, or “Record calls
              automatically”. On some phones it is under Settings → Calls.
            </Text>
            <Text style={type.tiny}>
              Many places require telling the other person. Your phone may announce it for you.
            </Text>
          </Step>

          <Step n={2} title="Let Audaxity import them">
            <Row style={{ justifyContent: 'space-between' }}>
              <Text style={[type.dim, { flex: 1 }]}>
                {on ? 'On. New calls are added when Audaxity is open.' : 'Off'}
              </Text>
              <Switch
                value={on}
                onValueChange={(next) => void toggle(next)}
                trackColor={{ false: colors.line, true: colors.mint }}
                thumbColor={on ? colors.ink : colors.surface}
              />
            </Row>
          </Step>

          {on ? (
            <Button
              title={checking ? 'Checking…' : 'Check for new calls now'}
              onPress={() => void check()}
              loading={checking}
              variant="secondary"
              style={{ marginTop: space.md }}
            />
          ) : null}
          {note ? <Text style={[type.dim, { marginTop: space.md }]}>{note}</Text> : null}
        </Card>

        <Text style={type.tiny}>
          Audaxity reads only audio in folders your phone uses for call recordings, and only calls
          saved after you switch this on (plus the day before). Calls under 10 seconds are skipped.
          Some Phone apps keep recordings inside themselves; if a test call never appears here,
          share it from the Phone app to Audaxity instead.
        </Text>

        <LinkButton
          title="Add one recording by hand"
          icon="upload_file"
          tone="dim"
          onPress={() => router.push('/import')}
        />
      </ScrollView>
    </Screen>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    container: { padding: space.lg, gap: space.md },
    intro: { flexDirection: 'row', alignItems: 'center', gap: space.md },
    badge: {
      width: 44,
      height: 44,
      borderRadius: 22,
      backgroundColor: colors.mint,
      alignItems: 'center',
      justifyContent: 'center',
    },
    step: { flexDirection: 'row', gap: space.md, paddingVertical: space.sm },
    number: {
      width: 28,
      height: 28,
      borderRadius: radius.pill,
      backgroundColor: colors.butter,
      alignItems: 'center',
      justifyContent: 'center',
    },
  }),
);
