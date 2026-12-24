/**
 * Your profile: the card, your year, what you have reached.
 *
 * Meant to feel good and never to nag. There is no streak and nothing here
 * goes down after a quiet week (docs/STAGES.md, "Lines we do not cross").
 */

import { router } from 'expo-router';
import { useRef, useState } from 'react';
import { ScrollView, StyleSheet, TextInput, View } from 'react-native';

import { shareCard } from '@/actions/shareCard';
import { useStanding, useUpdateProfile } from '@/api/hooks';
import type { CardColor, Milestone, Standing } from '@/api/types';
import { asWords, dayLine, total } from '@/profile/standing';
import { ActivityGrid } from '@/ui/ActivityGrid';
import { Button, Card, ErrorBanner, Loading, NavRow, Row, Screen } from '@/ui/components';
import { Icon } from '@/ui/Icon';
import { Tap } from '@/ui/motion';
import { ProfileCard } from '@/ui/ProfileCard';
import { Text } from '@/ui/Text';
import { alpha, colors, font, formatDay, radius, space, type, themed } from '@/ui/theme';

const CARD = 'profile-card';
const COLORS: CardColor[] = ['lilac', 'mint', 'butter', 'pink', 'sky', 'peach'];
const CELL = 14;

function Year({ standing }: { standing: Standing }) {
  const [picked, setPicked] = useState(standing.today);
  const scroller = useRef<React.ComponentRef<typeof ScrollView>>(null);
  const day = standing.days.find((d) => d.date === picked);
  const busy = standing.days.reduce((sum, d) => sum + total(d), 0);
  const when = formatDay(picked);
  return (
    <Card>
      <Text style={type.heading}>Your year</Text>
      <Text style={[type.dim, { marginTop: space.xs }]}>
        {busy
          ? `${busy.toLocaleString('en-IN')} moments: talks, things done, approvals and questions`
          : 'Each square is a day. It fills in as you talk, finish things and ask.'}
      </Text>
      <ScrollView
        ref={scroller}
        horizontal
        showsHorizontalScrollIndicator={false}
        // Opens on now; the year before it is a swipe away.
        onContentSizeChange={() => scroller.current?.scrollToEnd({ animated: false })}
        style={{ marginTop: space.md }}
      >
        <ActivityGrid
          standing={standing}
          weeks={53}
          cell={CELL}
          empty={colors.surfaceAlt}
          ink={colors.accent}
          label={colors.textDim}
          picked={picked}
          onPick={setPicked}
        />
      </ScrollView>
      <Tap
        accessibilityLabel={`${when}: ${dayLine(day)}`}
        disabled={!day?.talks}
        onPress={() => router.push(`/lifeline?date=${picked}&at=${Date.now()}`)}
        style={styles.day}
      >
        <View style={{ flex: 1 }}>
          <Text style={[type.body, { fontWeight: '600' }]}>{when[0].toUpperCase() + when.slice(1)}</Text>
          <Text style={type.dim}>{dayLine(day)}</Text>
        </View>
        {day?.talks ? <Icon name="chevron_right" size={20} color={colors.textFaint} /> : null}
      </Tap>
    </Card>
  );
}

function Totals({ standing }: { standing: Standing }) {
  const rows: [number, string][] = [
    [standing.words, 'words remembered'],
    [standing.people, standing.people === 1 ? 'person known' : 'people known'],
    [standing.approved, standing.approved === 1 ? 'suggestion approved' : 'suggestions approved'],
    [standing.asked, standing.asked === 1 ? 'question asked' : 'questions asked'],
  ];
  return (
    <View style={styles.totals}>
      {rows.map(([value, label]) => (
        <View key={label} style={styles.total}>
          <Text style={styles.value} numberOfLines={1} adjustsFontSizeToFit>
            {value.toLocaleString('en-IN')}
          </Text>
          <Text style={type.dim}>{label}</Text>
        </View>
      ))}
    </View>
  );
}

function Milestones({ milestones }: { milestones: Milestone[] }) {
  // 50 talks says 10 talks too, so only the furthest of each kind is shown.
  const reached = milestones.filter(
    (m, i) => m.reached && !milestones.some((n, j) => j > i && n.reached && n.of === m.of),
  );
  // Only the nearest few: a long list of things not done is not a kindness.
  const next = milestones
    .filter((m) => !m.reached)
    .sort((a, b) => b.have / b.need - a.have / a.need)
    .slice(0, 3);
  return (
    <Card>
      <Text style={type.heading}>Milestones</Text>
      {reached.length ? (
        <View style={styles.reached}>
          {reached.map((m) => (
            <Row key={m.key} style={styles.badge}>
              <Icon name="check_circle" size={16} color={colors.onPastel} />
              <Text style={styles.badgeText}>{m.title}</Text>
            </Row>
          ))}
        </View>
      ) : null}
      {next.map((m) => (
        <View key={m.key} style={{ marginTop: space.md }}>
          <Row style={{ justifyContent: 'space-between' }}>
            <Text style={type.body}>{m.title}</Text>
            {m.need > 1 ? (
              <Text style={type.tiny}>
                {m.have.toLocaleString('en-IN')} of {m.need.toLocaleString('en-IN')}
              </Text>
            ) : null}
          </Row>
          <View style={styles.track}>
            <View style={[styles.fill, { width: `${(100 * m.have) / m.need}%` }]} />
          </View>
        </View>
      ))}
    </Card>
  );
}

function Edit({ standing }: { standing: Standing }) {
  const [name, setName] = useState(standing.display_name);
  const update = useUpdateProfile();
  const changed = name.trim() !== '' && name.trim() !== standing.display_name;
  return (
    <Card>
      <Text style={type.heading}>Make it yours</Text>
      <TextInput
        value={name}
        onChangeText={setName}
        maxLength={60}
        accessibilityLabel="Your name"
        placeholder="Your name"
        placeholderTextColor={colors.textFaint}
        style={styles.input}
      />
      <Text style={[type.tiny, { marginTop: space.xs }]}>
        Use the name people call you: Audaxity also uses it to tell which promises are yours.
      </Text>
      {changed ? (
        <Button
          title="Save name"
          loading={update.isPending}
          onPress={() => update.mutate({ display_name: name.trim() })}
          style={{ marginTop: space.md }}
        />
      ) : null}
      <View style={styles.swatches}>
        {COLORS.map((color) => {
          const on = color === standing.card_color;
          return (
            <Tap
              key={color}
              accessibilityRole="radio"
              accessibilityLabel={`${color} card`}
              accessibilityState={{ selected: on }}
              onPress={() => update.mutate({ card_color: color })}
              style={[styles.swatch, { backgroundColor: colors[color] }]}
            >
              {on ? <Icon name="check" size={20} color={colors.onPastel} /> : null}
            </Tap>
          );
        })}
      </View>
      {update.isError ? <ErrorBanner message={(update.error as Error).message} /> : null}
    </Card>
  );
}

export default function YouScreen() {
  const { data, isLoading, error, refetch } = useStanding(true);
  const [sharing, setSharing] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  if (isLoading) return <Loading label="Counting" />;
  if (!data) {
    return (
      <Screen>
        <View style={{ padding: space.lg, gap: space.md }}>
          <ErrorBanner message={(error as Error | null)?.message ?? 'Could not open your profile.'} />
          <Button title="Try again" variant="secondary" onPress={() => void refetch()} />
        </View>
      </Screen>
    );
  }

  async function share() {
    if (!data) return;
    setSharing(true);
    setProblem(null);
    try {
      await shareCard(CARD, asWords(data));
    } catch (failed) {
      // Closing the share sheet is a choice, not a problem.
      if (!/cancel|abort/i.test(String(failed))) {
        setProblem('The card could not be shared. Please try again.');
      }
    } finally {
      setSharing(false);
    }
  }

  return (
    <Screen>
      <ScrollView contentContainerStyle={{ paddingBottom: space.xxl }} keyboardShouldPersistTaps="handled">
        <ProfileCard standing={data} id={CARD} />
        <View style={{ paddingHorizontal: space.lg }}>
          {data.talks ? (
            <Button title="Share my card" loading={sharing} onPress={() => void share()} />
          ) : null}
          <Text style={[type.dim, { textAlign: 'center', marginVertical: space.md }]}>
            {data.talks
              ? 'Only what you see on the card is shared. Nothing you said, and nobody you talked to.'
              : 'Your card fills in after your first talk. Then you can share it.'}
          </Text>
          {problem ? <ErrorBanner message={problem} /> : null}
          <Year standing={data} />
          <Totals standing={data} />
          <Milestones milestones={data.milestones} />
          <Edit standing={data} />
          <Card>
            <NavRow
              title="What Audaxity has learnt about you"
              detail="Your rhythms and preferences, each with the reason"
              icon="psychology"
              tint={colors.butter}
              onPress={() => router.push('/profile')}
            />
          </Card>
        </View>
      </ScrollView>
    </Screen>
  );
}

const styles = themed(() => StyleSheet.create({
  day: {
    flexDirection: 'row',
    alignItems: 'center',
    marginTop: space.md,
    padding: space.md,
    borderRadius: radius.md,
    backgroundColor: colors.surfaceAlt,
  },
  totals: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, marginBottom: space.md },
  total: {
    flexGrow: 1,
    flexBasis: '46%',
    padding: space.lg,
    borderRadius: radius.lg,
    backgroundColor: colors.surface,
  },
  value: { fontFamily: font.display, fontSize: 24, lineHeight: 30, color: colors.text },
  reached: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, marginTop: space.md },
  badge: {
    gap: 6,
    paddingVertical: 7,
    paddingHorizontal: space.md,
    borderRadius: radius.pill,
    backgroundColor: colors.mint,
  },
  badgeText: { fontSize: 13, fontWeight: '600', color: colors.onPastel },
  track: { height: 6, borderRadius: 3, marginTop: 6, backgroundColor: alpha(colors.accent, 0.16) },
  fill: { height: 6, borderRadius: 3, backgroundColor: colors.accent },
  input: {
    marginTop: space.md,
    color: colors.text,
    backgroundColor: colors.surfaceAlt,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radius.md,
    paddingHorizontal: space.md,
    paddingVertical: space.md,
    fontSize: 15,
  },
  swatches: { flexDirection: 'row', justifyContent: 'space-between', marginTop: space.lg },
  swatch: { width: 44, height: 44, borderRadius: 22, alignItems: 'center', justifyContent: 'center' },
}));
