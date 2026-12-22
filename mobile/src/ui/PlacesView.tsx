/**
 * Memory by place: every place a conversation was recorded, busiest first,
 * and the conversations recorded there.
 *
 * Built from the conversation list the app already has; each conversation
 * carries its places (named, ~110 m). A conversation that moved counts at
 * each place it was heard. Recordings made without location simply do not
 * appear here, and the screen says so instead of pretending.
 */

import { useRouter } from 'expo-router';
import { useEffect, useMemo, useState } from 'react';
import { StyleSheet, View } from 'react-native';

import { useSessions } from '@/api/hooks';
import { placeName, type SessionSummary } from '@/api/types';
import { hasPlacePermission, requestPlacePermission } from '@/recording/place';
import { useSettings } from '@/store/settings';
import { Button, EmptyState, ErrorBanner, LinkButton, Loading } from './components';
import { Icon } from './Icon';
import { Tap } from './motion';
import { Text } from './Text';
import { colors, font, formatDate, formatDuration, radius, space, themed, type } from './theme';

interface Place {
  name: string;
  seconds: number;
  last: string;
  sessions: SessionSummary[];
}

function byPlace(sessions: SessionSummary[]): { places: Place[]; unplaced: number } {
  const map = new Map<string, Place>();
  let unplaced = 0;
  for (const session of sessions) {
    const entries = session.places ?? [];
    if (entries.length === 0) {
      unplaced += 1;
      continue;
    }
    const seen = new Set<string>();
    for (const entry of entries) {
      const name = placeName(entry.place);
      if (seen.has(name)) continue;
      seen.add(name);
      const place = map.get(name) ?? { name, seconds: 0, last: session.started_at, sessions: [] };
      place.seconds += entry.seconds;
      if (session.started_at > place.last) place.last = session.started_at;
      place.sessions.push(session);
      map.set(name, place);
    }
  }
  const places = [...map.values()].sort(
    (a, b) => b.sessions.length - a.sessions.length || (a.last < b.last ? 1 : -1),
  );
  for (const place of places) place.sessions.sort((a, b) => (a.started_at < b.started_at ? 1 : -1));
  return { places, unplaced };
}

export function PlacesView() {
  const sessions = useSessions();
  const { places, unplaced } = useMemo(() => byPlace(sessions.data ?? []), [sessions.data]);

  if (sessions.isLoading) return <Loading />;
  if (sessions.isError) {
    return <ErrorBanner message={String(sessions.error)} onRetry={() => void sessions.refetch()} />;
  }
  return (
    <View style={{ gap: space.md }}>
      <LocationPrompt />
      {places.length === 0 ? (
        <EmptyState
          icon="location_on"
          tint={colors.mint}
          title="No places yet"
          detail="Each new recording remembers roughly where it happened (about a building's width, never your exact spot). Places show up here, and you can ask what was said at each one."
        />
      ) : (
        <>
          {places.map((place) => (
            <PlaceCard key={place.name} place={place} />
          ))}
          {unplaced > 0 ? (
            <Text style={[type.tiny, { textAlign: 'center' }]}>
              {unplaced} {unplaced === 1 ? 'conversation has' : 'conversations have'} no place:
              recorded before places were on, or without a location fix.
            </Text>
          ) : null}
        </>
      )}
    </View>
  );
}

/** Shown only while recordings cannot get a place. */
function LocationPrompt() {
  const remember = useSettings((s) => s.capturePlace);
  const set = useSettings((s) => s.set);
  const [allowed, setAllowed] = useState<boolean | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    void hasPlacePermission().then((granted) => {
      if (live) setAllowed(granted);
    });
    return () => {
      live = false;
    };
  }, []);

  if (allowed === null || (allowed && remember)) return null;

  async function allow() {
    setBusy(true);
    const result = await requestPlacePermission();
    setAllowed(result.granted);
    if (result.granted) await set({ capturePlace: true });
    else setNote(result.detail);
    setBusy(false);
  }

  return (
    <View style={styles.prompt}>
      <View style={styles.promptHead}>
        <Icon name="location_on" size={20} color={colors.onPastel} />
        <Text style={[type.body, { flex: 1, fontWeight: '600', color: colors.onPastel }]}>
          Remember where things were said
        </Text>
      </View>
      <Text style={[type.dim, { color: colors.onPastel }]}>
        Audaxity notes roughly where each recording happens, about a 110 m area, and only while
        recording. Turn it off any time in Settings.
      </Text>
      <Button title="Allow location" onPress={() => void allow()} loading={busy} />
      {note ? <Text style={[type.tiny, { color: colors.onPastel }]}>{note}</Text> : null}
    </View>
  );
}

function PlaceCard({ place }: { place: Place }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const count = place.sessions.length;
  return (
    <View style={styles.card}>
      <Tap
        onPress={() => setOpen(!open)}
        style={styles.head}
        accessibilityLabel={`${place.name}, ${count} ${count === 1 ? 'conversation' : 'conversations'}`}
      >
        <View style={styles.pin}>
          <Icon name="location_on" size={18} color={colors.onPastel} />
        </View>
        <View style={{ flex: 1 }}>
          <Text style={styles.name} numberOfLines={2}>
            {place.name}
          </Text>
          <Text style={type.tiny}>
            {count} {count === 1 ? 'conversation' : 'conversations'} · {formatDuration(place.seconds)}{' '}
            · last {formatDate(place.last)}
          </Text>
        </View>
        <Icon name={open ? 'expand_less' : 'expand_more'} size={22} color={colors.textDim} />
      </Tap>
      {open ? (
        <View style={styles.list}>
          {place.sessions.slice(0, 20).map((session) => (
            <Tap
              key={session.id}
              onPress={() => router.push(`/conversation/${session.id}`)}
              style={styles.row}
            >
              <View style={{ flex: 1 }}>
                <Text style={type.body} numberOfLines={1}>
                  {session.title || 'Untitled conversation'}
                </Text>
                <Text style={type.tiny}>
                  {formatDate(session.started_at)} · {formatDuration(session.duration_s)}
                </Text>
              </View>
              <Icon name="chevron_right" size={20} color={colors.textFaint} />
            </Tap>
          ))}
          <LinkButton
            title="Ask what was said here"
            icon="manage_search"
            onPress={() =>
              router.push({
                pathname: '/ask',
                params: { mode: 'recall', open: '1', q: `What was said at ${place.name}?` },
              })
            }
          />
        </View>
      ) : null}
    </View>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    prompt: {
      backgroundColor: colors.mint,
      borderRadius: radius.lg,
      padding: space.lg,
      gap: space.sm,
    },
    promptHead: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
    card: {
      backgroundColor: colors.surface,
      borderRadius: radius.lg,
      borderWidth: StyleSheet.hairlineWidth,
      borderColor: colors.border,
      overflow: 'hidden',
    },
    head: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: space.md,
      padding: space.lg,
      minHeight: 64,
    },
    pin: {
      width: 36,
      height: 36,
      borderRadius: 18,
      backgroundColor: colors.mint,
      alignItems: 'center',
      justifyContent: 'center',
    },
    name: { fontFamily: font.bodySemi, fontSize: 16, lineHeight: 22, color: colors.text },
    list: {
      borderTopWidth: StyleSheet.hairlineWidth,
      borderTopColor: colors.border,
      paddingHorizontal: space.lg,
      paddingBottom: space.md,
    },
    row: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: space.sm,
      minHeight: 56,
      borderBottomWidth: StyleSheet.hairlineWidth,
      borderBottomColor: colors.border,
    },
  }),
);
