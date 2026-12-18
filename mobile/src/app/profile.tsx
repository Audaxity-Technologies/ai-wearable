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
 * "Remove" is the person's veto, and it is final: the line is kept on the
 * server only so the nightly refresh never writes the same thing again.
 */

import { router } from 'expo-router';
import { useState } from 'react';
import { Pressable, ScrollView, View } from 'react-native';
import { Text } from '@/ui/Text';

import {
  useForgetPreference,
  usePreferences,
  useProfile,
  useProfileAction,
} from '../api/hooks';
import type { ProfileLine, Routine } from '../api/types';
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorBanner,
  Loading,
  Quote,
  Row,
  Screen,
} from '../ui/components';
import { colors, space, type } from '../ui/theme';

const SECTIONS: ProfileLine['section'][] = [
  'how you decide',
  'what matters to you',
  'preferences',
  'people',
  'work',
  'rhythms',
];

function capital(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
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
              <Pressable
                key={id}
                onPress={() => router.push(`/conversation/${id}`)}
                style={{ paddingVertical: space.xs }}
              >
                <Text style={[type.dim, { color: colors.accent }]}>
                  Open conversation
                </Text>
              </Pressable>
            ))
        : null}
    </Pressable>
  );
}

function LineRow({ line }: { line: ProfileLine }) {
  const [open, setOpen] = useState(false);
  const action = useProfileAction();
  const confirmed = line.basis === 'decided';
  const tentative = line.support < 2;
  const sessions = [...new Set(line.evidence.map((e) => e.session_id))];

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
          {confirmed ? <Badge label="you confirmed" color={colors.accent} /> : null}
          {tentative && !confirmed ? (
            <Badge label="said once" color={colors.warning} />
          ) : null}
          <Text style={type.tiny}>
            {open
              ? 'hide why'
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
          {line.evidence.length === 0 ? (
            <Text style={type.dim}>
              Counted from your conversations rather than quoted from one.
            </Text>
          ) : null}
          {sessions.slice(0, 3).map((id) => (
            <Pressable
              key={id}
              onPress={() => router.push(`/conversation/${id}`)}
              style={{ paddingVertical: space.xs }}
            >
              <Text style={[type.dim, { color: colors.accent }]}>
                Open the conversation
              </Text>
            </Pressable>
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
  const refreshError =
    refresh.data && 'error' in refresh.data ? refresh.data.error : null;

  return (
    <Screen>
      <ScrollView contentContainerStyle={{ padding: space.lg }}>
        <Text style={type.title}>About you</Text>
        <Text style={[type.dim, { marginTop: space.xs }]}>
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
        ) : null}

        <View style={{ height: space.lg }} />

        {lines.length === 0 && routines.length === 0 ? (
          <EmptyState
            title="Nothing yet"
            detail="This fills in from your conversations: it is refreshed every night, after the day's are read. A rhythm needs three meetings in three different weeks."
          />
        ) : null}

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

        {SECTIONS.map((section) => {
          const rows = lines.filter((line) => line.section === section);
          if (rows.length === 0) return null;
          return (
            <Card key={section}>
              <Text style={type.heading}>{capital(section)}</Text>
              {rows.map((line) => (
                <LineRow key={line.id} line={line} />
              ))}
            </Card>
          );
        })}
      </ScrollView>
    </Screen>
  );
}
