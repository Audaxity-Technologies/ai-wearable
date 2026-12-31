/**
 * About you: your rhythms, and who you are, every line traceable.
 *
 * Two kinds of thing, shown apart because they are known differently:
 *
 * - **Rhythms** are counted from when, where and with whom you talk. No
 *   model is involved; tap one to see the conversations it counts.
 * - **Profile lines** are written by a model, but only from what it was
 *   shown, and each carries the lines it rests on. Tap to see them.
 *
 * The person can also just say it (`TellIt`): asking beats guessing, and it
 * is kept in their words. Feelings are their own case: only what was said,
 * gone after a few weeks, and there is a switch for not keeping them at all.
 *
 * "Remove" is the person's veto, and it is final: the line is kept on the
 * server only so the nightly refresh never writes the same thing again.
 */

import { router } from 'expo-router';
import { useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Switch, TextInput, View } from 'react-native';
import { Text } from '@/ui/Text';

import {
  useForgetPreference,
  useKeepFeelings,
  usePreferences,
  useProfile,
  useProfileAction,
  useTellProfile,
  useVoiceStatus,
} from '../api/hooks';
import type { ProfileLine, ProfileSection, Routine } from '../api/types';
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorBanner,
  Loading,
  LinkButton,
  Quote,
  Row,
  Screen,
} from '../ui/components';
import { Tap } from '../ui/motion';
import { colors, radius, space, themed, type } from '../ui/theme';

const SECTIONS: { section: ProfileSection; title: string }[] = [
  { section: 'how you have been', title: 'How you have been' },
  { section: 'on your mind', title: 'On your mind' },
  { section: 'decisions', title: 'What you decided' },
  { section: 'how you decide', title: 'How you decide' },
  { section: 'what matters to you', title: 'What matters to you' },
  { section: 'what you want', title: 'What you want' },
  { section: 'what you like', title: 'What you like' },
  { section: "what you don't like", title: 'What you don’t like' },
  { section: 'habits', title: 'Habits' },
  { section: 'preferences', title: 'Preferences' },
  { section: 'people', title: 'People' },
  { section: 'work', title: 'Work' },
  { section: 'rhythms', title: 'Rhythms' },
  { section: 'good to know', title: 'Good to know' },
];

/** True on one day: what they are is when, not how often. */
const OF_A_DAY: ProfileSection[] = ['decisions', 'on your mind', 'how you have been'];

/** What to ask someone about themselves, and an answer to show how short. */
const ASKS: { section: ProfileSection; chip: string; example: string }[] = [
  { section: 'what you like', chip: 'I like', example: 'Filter coffee and early mornings' },
  { section: "what you don't like", chip: 'I don’t like', example: 'Calls without a warning' },
  { section: 'what you want', chip: 'I want', example: 'To launch before summer' },
  { section: 'habits', chip: 'My habit', example: 'I plan the week on Sunday evening' },
  { section: 'what matters to you', chip: 'Matters to me', example: 'Being on time' },
  { section: 'decisions', chip: 'I decided', example: 'No meetings on Fridays, to get real work done' },
  { section: 'good to know', chip: 'Good to know', example: 'I am allergic to peanuts' },
  { section: 'how you have been', chip: 'I feel', example: 'Tired, but proud of this week' },
];

function dayOf(line: ProfileLine): string | null {
  const last = line.evidence.map((e) => e.said_at).sort().at(-1);
  return last
    ? new Date(last).toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
    : null;
}

function RoutineRow({ routine }: { routine: Routine }) {
  const [open, setOpen] = useState(false);
  const lapsed = routine.status === 'lapsed';
  return (
    <Pressable
      onPress={() => setOpen(!open)}
      style={{
        paddingVertical: space.md,
        borderTopWidth: 1,
        borderTopColor: colors.border,
      }}
    >
      <Text style={[type.body, lapsed ? { color: colors.textDim } : null]}>
        {routine.description}
      </Text>
      <Row style={{ marginTop: space.xs, gap: space.sm }}>
        {lapsed ? (
          <Badge label="stopped" color={colors.textFaint} />
        ) : (
          <Badge label="current" color={colors.accent} />
        )}
        <Text style={type.tiny}>
          {open ? 'hide' : `${routine.session_ids.length} conversations`}
        </Text>
      </Row>
      {open
        ? routine.session_ids
            .slice()
            .reverse()
            .map((id) => (
              <View key={id} style={{ alignSelf: 'flex-start', marginTop: space.xs }}>
                  <LinkButton
                    title="Open conversation"
                    icon="arrow_forward"
                    onPress={() => router.push(`/conversation/${id}`)}
                  />
              </View>
            ))
        : null}
    </Pressable>
  );
}

function LineRow({ line }: { line: ProfileLine }) {
  const [open, setOpen] = useState(false);
  const action = useProfileAction();
  const confirmed = line.basis === 'decided';
  const ofADay = OF_A_DAY.includes(line.section);
  const tentative = line.support < 2 && !ofADay;
  const day = ofADay ? dayOf(line) : null;
  const sessions = [...new Set(line.evidence.filter((e) => !e.typed).map((e) => e.session_id))];

  return (
    <View
      style={{
        paddingVertical: space.md,
        borderTopWidth: 1,
        borderTopColor: colors.border,
      }}
    >
      <Pressable onPress={() => setOpen(!open)}>
        <Text style={type.body}>{line.text}</Text>
        <Row style={{ marginTop: space.xs, gap: space.sm, flexWrap: 'wrap' }}>
          {line.told ? (
            <Badge label="you told it" color={colors.accent} />
          ) : confirmed ? (
            <Badge label="you confirmed" color={colors.accent} />
          ) : line.unsure ? (
            <Badge label="was this you?" color={colors.warning} />
          ) : tentative ? (
            <Badge label="said once" color={colors.warning} />
          ) : null}
          {day ? <Text style={type.tiny}>{day}</Text> : null}
          <Text style={type.tiny}>
            {open
              ? 'hide'
              : line.told
                ? 'change'
                : `why: ${line.support} conversation${line.support === 1 ? '' : 's'}`}
          </Text>
        </Row>
      </Pressable>

      {open ? (
        <View style={{ marginTop: space.sm }}>
          {line.quote ? <Quote text={line.quote} /> : null}
          {line.evidence
            .filter((e) => e.text !== line.quote)
            .slice(0, 4)
            .map((e) => (
              <Quote key={e.utterance_id} text={e.text} />
            ))}
          {line.unsure && !confirmed ? (
            <Text style={type.dim}>
              Your voice was not known then. Nobody else spoke, so it was probably you.
            </Text>
          ) : null}
          {line.told ? (
            <Text style={type.dim}>Your own words. To change it, remove it and add it again.</Text>
          ) : line.evidence.length === 0 ? (
            <Text style={type.dim}>
              Counted from your conversations rather than quoted from one.
            </Text>
          ) : null}
          {sessions.slice(0, 3).map((id) => (
            <View key={id} style={{ alignSelf: 'flex-start', marginTop: space.xs }}>
                <LinkButton
                  title="Open the conversation"
                  icon="arrow_forward"
                  onPress={() => router.push(`/conversation/${id}`)}
                />
            </View>
          ))}
          <Row style={{ marginTop: space.sm, gap: space.sm }}>
            {!confirmed ? (
              <Button
                title="That's right"
                variant="secondary"
                loading={action.isPending}
                onPress={() => action.mutate({ kind: 'confirm', lineId: line.id })}
              />
            ) : null}
            <Button
              title="Remove"
              variant="danger"
              loading={action.isPending}
              onPress={() => action.mutate({ kind: 'remove', lineId: line.id })}
            />
          </Row>
        </View>
      ) : null}
    </View>
  );
}

/** Asking beats guessing. Kept as written; no AI reads it first. */
function TellIt({ feelings }: { feelings: boolean }) {
  const [asked, setAsked] = useState(ASKS[0]);
  const [text, setText] = useState('');
  const tell = useTellProfile();
  const ready = text.trim().length >= 3;

  function save() {
    if (!ready || tell.isPending) return;
    tell.mutate({ section: asked.section, text }, { onSuccess: () => setText('') });
  }

  return (
    <Card>
      <Text style={type.heading}>Tell it about you</Text>
      <Text style={[type.dim, { marginTop: space.xs }]}>
        It learns from your talks. This is quicker, and it is never overruled.
      </Text>
      <View style={styles.chips} accessibilityRole="radiogroup">
        {ASKS.filter((ask) => feelings || ask.section !== 'how you have been').map((ask) => {
          const on = ask.section === asked.section;
          return (
            <Tap
              key={ask.section}
              onPress={() => setAsked(ask)}
              accessibilityRole="radio"
              accessibilityState={{ checked: on }}
              style={[styles.chip, on && styles.chipOn]}
            >
              <Text style={[styles.chipText, on && { color: colors.onPastel }]}>{ask.chip}</Text>
            </Tap>
          );
        })}
      </View>
      <TextInput
        value={text}
        onChangeText={setText}
        onSubmitEditing={save}
        returnKeyType="done"
        maxLength={240}
        accessibilityLabel={asked.chip}
        placeholder={asked.example}
        placeholderTextColor={colors.textFaint}
        style={styles.input}
      />
      <Button title="Remember this" onPress={save} disabled={!ready} loading={tell.isPending} />
      {tell.isError ? <ErrorBanner message={(tell.error as Error).message} /> : null}
    </Card>
  );
}

function FeelingsCard({ keep }: { keep: boolean }) {
  const change = useKeepFeelings();
  const on = change.isPending ? change.variables : keep;
  return (
    <Card>
      <Row style={{ justifyContent: 'space-between' }}>
        <Text style={[type.heading, { flex: 1 }]}>Remember how I feel</Text>
        <Switch
          value={on}
          onValueChange={(next) => change.mutate(next)}
          disabled={change.isPending}
          accessibilityLabel="Remember how I feel"
          trackColor={{ false: colors.line, true: colors.mint }}
          thumbColor={on ? colors.ink : colors.surface}
        />
      </Row>
      <Text style={[type.dim, { marginTop: space.xs }]}>
        Only what you say in words, like “I’m worn out”. It never guesses from your tone. Moods are
        deleted after 3 weeks and worries after 45 days, unless you say them again. Turning this off
        deletes them now.
      </Text>
      {change.isError ? <ErrorBanner message={(change.error as Error).message} /> : null}
    </Card>
  );
}

/** What your feedback taught it, each one removable. */
function PreferencesCard() {
  const { data } = usePreferences();
  const forget = useForgetPreference();
  const rows = data?.preferences ?? [];
  if (rows.length === 0) return null;
  return (
    <Card>
      <Text style={type.heading}>How you like things done</Text>
      <Text style={[type.dim, { marginTop: space.xs }]}>
        Learnt from your thumbs down. Remove one and it stops at once.
      </Text>
      {rows.map((row) => (
        <View
          key={row.id}
          style={{
            paddingVertical: space.md,
            borderTopWidth: 1,
            borderTopColor: colors.border,
            gap: space.sm,
          }}
        >
          <Text style={type.body}>{row.text}</Text>
          <Row style={{ justifyContent: 'space-between' }}>
            <Badge label={row.scope === 'draft' ? 'messages' : 'answers'} />
            <Button
              title="Remove"
              variant="danger"
              loading={forget.isPending && forget.variables === row.id}
              onPress={() => forget.mutate(row.id)}
            />
          </Row>
        </View>
      ))}
      {forget.isError ? <ErrorBanner message={String(forget.error)} /> : null}
    </Card>
  );
}

export default function ProfileScreen() {
  const { data, isLoading, error } = useProfile();
  const refresh = useProfileAction();
  const voice = useVoiceStatus();

  if (isLoading) return <Loading label="Reading what you have said" />;
  if (error) {
    return (
      <Screen>
        <ErrorBanner message={(error as Error).message} />
      </Screen>
    );
  }

  const lines = data?.lines ?? [];
  const routines = data?.routines ?? [];
  const report = refresh.data && 'called_model' in refresh.data ? refresh.data : null;
  const refreshError = report?.error ?? null;
  // Without a voiceprint no line is known to be theirs, and nothing said by
  // an unknown voice is written down as who they are.
  const strange = voice.data?.enrolled === false && voice.data.provider_ready;

  return (
    <Screen>
      <ScrollView contentContainerStyle={{ padding: space.lg }}>
        <Text style={type.dim}>
          What your conversations show. Every line says why; remove one and it
          is never written again.
        </Text>
        <Button
          title="Refresh now"
          variant="secondary"
          loading={refresh.isPending}
          onPress={() => refresh.mutate({ kind: 'refresh' })}
          style={{ marginTop: space.md, alignSelf: 'flex-start' }}
        />
        {refreshError ? (
          <Text style={[type.dim, { marginTop: space.sm }]}>
            Your rhythms are up to date; the rest could not be refreshed just
            now and will be tonight.
          </Text>
        ) : report && report.added + report.updated === 0 ? (
          <Text style={[type.dim, { marginTop: space.sm }]}>
            {report.unchanged
              ? 'Nothing new since last time.'
              : report.own_lines === 0
                ? 'It read your conversations, but could not tell which words were yours.'
                : 'It read your conversations and found nothing new about you yet.'}
          </Text>
        ) : null}

        {strange ? (
          <Card style={{ marginTop: space.lg, marginBottom: 0 }}>
            <Text style={type.heading}>It does not know your voice yet</Text>
            <Text style={[type.dim, { marginTop: space.xs }]}>
              So it cannot tell what you said from what others said, and learns
              very little about you. Teaching it takes half a minute, and works
              for talks you record after that.
            </Text>
            <Button
              title="Teach it my voice"
              onPress={() => router.push('/voice')}
              style={{ marginTop: space.md }}
            />
          </Card>
        ) : null}

        <View style={{ height: space.lg }} />

        {lines.length === 0 && routines.length === 0 ? (
          <EmptyState
            icon="person"
            tint={colors.butter}
            title="Nothing yet"
            detail="This fills in every night from what you say. A rhythm needs three meetings in three different weeks."
          />
        ) : null}

        {data?.feelings === undefined ? null : <TellIt feelings={data.feelings} />}

        <PreferencesCard />

        {routines.length > 0 ? (
          <Card>
            <Text style={type.heading}>Your rhythms</Text>
            <Text style={[type.dim, { marginTop: space.xs }]}>
              Counted from when, where and with whom you talk.
            </Text>
            {routines.map((routine) => (
              <RoutineRow key={routine.id} routine={routine} />
            ))}
          </Card>
        ) : null}

        {SECTIONS.map(({ section, title }) => {
          const rows = lines.filter((line) => line.section === section);
          if (rows.length === 0) return null;
          return (
            <Card key={section}>
              <Text style={type.heading}>{title}</Text>
              {rows.map((line) => (
                <LineRow key={line.id} line={line} />
              ))}
            </Card>
          );
        })}

        {data?.feelings === undefined ? null : <FeelingsCard keep={data.feelings} />}
      </ScrollView>
    </Screen>
  );
}

const styles = themed(() => StyleSheet.create({
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, marginTop: space.md },
  chip: {
    minHeight: 40,
    justifyContent: 'center',
    paddingHorizontal: space.lg,
    borderRadius: radius.pill,
    backgroundColor: colors.surfaceAlt,
  },
  chipOn: { backgroundColor: colors.butter },
  chipText: { ...type.dim, color: colors.text },
  input: {
    ...type.body,
    backgroundColor: colors.surfaceAlt,
    borderRadius: radius.md,
    paddingHorizontal: space.lg,
    minHeight: 48,
    marginVertical: space.md,
  },
}));
