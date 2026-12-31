/**
 * What a conversation with Audaxity is made of.
 *
 * Two kinds of answer, drawn so they cannot be confused:
 *
 * - An **Ask** answer is written by the model from what it retrieved. Its
 *   sources sit under it as small references; opening one shows the words
 *   it rests on.
 * - A **Recall** answer is a short summary over sentences that were found
 *   by an exact search. The sentences are the product: one tap shows them,
 *   with when, where and who, and another shows what was searched for.
 *
 * Written text is plain type on the page. Recorded words are always in the
 * quote style (serif italic behind a rule), so "what Audaxity says" and
 * "what was actually said" never look alike.
 */

import { useRouter } from 'expo-router';
import { useState, type ReactNode, type RefObject } from 'react';
import { StyleSheet, View } from 'react-native';
import Animated, { FadeIn, ReduceMotion } from 'react-native-reanimated';

import type {
  AskResult,
  AskSource,
  ChatTurn,
  ClarificationOption,
  ResolvedQuestion,
  UtteranceRow,
} from '@/api/types';
import type { SpeakingState } from '@/recording/useSpokenAnswer';
import type { Levels } from '@/talk/levels';

import { ActBadge, Badge } from './components';
import { FeedbackRow } from './FeedbackRow';
import { Icon } from './Icon';
import { Logo } from './Logo';
import { Tap } from './motion';
import { PlasmaOrb } from './PlasmaOrb';
import { Text } from './Text';
import { alpha, colors, font, formatDate, radius, space, type, themed } from './theme';

/** A message arriving: a short rise, once. */
export function Arrive({ children }: { children: ReactNode }) {
  return (
    <Animated.View entering={FadeIn.duration(180).reduceMotion(ReduceMotion.System)}>
      {children}
    </Animated.View>
  );
}

// --- written text ---------------------------------------------------------

function inline(text: string, key: string): ReactNode {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return parts.map((part, i) => {
    if (part.startsWith('**') && part.endsWith('**')) {
      return (
        <Text key={`${key}-${i}`} style={{ fontFamily: font.bodySemi }}>
          {part.slice(2, -2)}
        </Text>
      );
    }
    if (part.startsWith('`') && part.endsWith('`')) {
      return (
        <Text key={`${key}-${i}`} style={styles.code}>
          {part.slice(1, -1)}
        </Text>
      );
    }
    return part;
  });
}

/** Paragraphs, headings, lists and simple tables. Enough Markdown to read. */
export function Prose({ text }: { text: string }) {
  const lines = text.replace(/\r/g, '').split('\n');
  const blocks: ReactNode[] = [];
  let para: string[] = [];
  let table: string[][] = [];
  const flushPara = () => {
    if (para.length === 0) return;
    blocks.push(
      <Text key={`p${blocks.length}`} selectable style={styles.prose}>
        {inline(para.join(' '), `p${blocks.length}`)}
      </Text>,
    );
    para = [];
  };
  const flushTable = () => {
    if (table.length === 0) return;
    const rows = table;
    blocks.push(
      <View key={`t${blocks.length}`} style={styles.table}>
        {rows.map((cells, r) => (
          <View key={r} style={[styles.tableRow, r === 0 && { backgroundColor: colors.surfaceAlt }]}>
            {cells.map((cell, c) => (
              <Text key={c} style={[styles.cell, r === 0 && { fontFamily: font.bodySemi }]}>
                {inline(cell, `t${r}-${c}`)}
              </Text>
            ))}
          </View>
        ))}
      </View>,
    );
    table = [];
  };

  for (const raw of lines) {
    const line = raw.trim();
    if (line.startsWith('|') && line.endsWith('|')) {
      flushPara();
      const cells = line.slice(1, -1).split('|').map((c) => c.trim());
      if (!cells.every((c) => /^:?-{2,}:?$/.test(c))) table.push(cells);
      continue;
    }
    flushTable();
    if (!line) {
      flushPara();
      continue;
    }
    const heading = /^(#{1,3})\s+(.*)$/.exec(line);
    const item = /^(?:[-*•]|(\d+)[.)])\s+(.*)$/.exec(line);
    if (heading) {
      flushPara();
      blocks.push(
        <Text key={`h${blocks.length}`} style={styles.heading}>
          {inline(heading[2], `h${blocks.length}`)}
        </Text>,
      );
    } else if (item) {
      flushPara();
      blocks.push(
        <View key={`l${blocks.length}`} style={styles.item}>
          <Text style={[styles.prose, styles.marker]}>{item[1] ? `${item[1]}.` : '•'}</Text>
          <Text selectable style={[styles.prose, { flex: 1 }]}>
            {inline(item[2], `l${blocks.length}`)}
          </Text>
        </View>,
      );
    } else {
      para.push(line);
    }
  }
  flushPara();
  flushTable();
  return <View style={{ gap: space.sm }}>{blocks}</View>;
}

// --- recorded words -------------------------------------------------------

/** Words actually said. `terms` are highlighted where they occur. */
function Said({ text, terms = [] }: { text: string; terms?: string[] }) {
  const wanted = terms.map((t) => t.trim()).filter((t) => t.length > 1);
  let body: ReactNode = text;
  if (wanted.length > 0) {
    const escaped = wanted.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
    const parts = text.split(new RegExp(`(${escaped.join('|')})`, 'gi'));
    body = parts.map((part, i) =>
      wanted.some((t) => t.toLowerCase() === part.toLowerCase()) ? (
        <Text key={i} style={styles.hit}>
          {part}
        </Text>
      ) : (
        part
      ),
    );
  }
  return (
    <View style={styles.said}>
      <Text selectable style={styles.saidText}>
        “{body}”
      </Text>
    </View>
  );
}

function when(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const day = d.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' });
  const time = d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
  return `${day} · ${time}`;
}

function Evidence({ row, terms }: { row: UtteranceRow; terms: string[] }) {
  const router = useRouter();
  const meta = [row.speaker_name, when(row.started_at), row.place_name].filter(Boolean).join(' · ');
  return (
    <Tap
     
      accessibilityRole="button"
      accessibilityLabel="Open the conversation this was said in"
      disabled={!row.session_id}
      onPress={() => row.session_id && router.push(`/conversation/${row.session_id}`)}
      style={styles.evidence}
    >
      <Said text={row.text} terms={terms} />
      <View style={styles.evidenceMeta}>
        <Text style={[type.tiny, { flex: 1 }]}>{meta}</Text>
        {row.act ? <ActBadge act={row.act} /> : null}
        <Icon name="chevron_right" size={16} color={colors.textFaint} />
      </View>
    </Tap>
  );
}

function searchedFor(resolved: ResolvedQuestion): string[] {
  const chips: string[] = [];
  for (const act of resolved.acts) chips.push(act);
  if (resolved.actionable_only && resolved.acts.length === 0) chips.push('anything owed');
  if (resolved.about_self) chips.push('by you');
  for (const name of resolved.person_names) chips.push(`with ${name}`);
  if (resolved.time_range) chips.push(resolved.time_range.label);
  if (resolved.place) chips.push(`at ${resolved.place}`);
  for (const term of resolved.terms) chips.push(`“${term}”`);
  return chips;
}

// --- messages -------------------------------------------------------------

export function UserMessage({ text, heard }: { text: string; heard?: boolean }) {
  return (
    <View style={styles.mine}>
      {heard ? <Text style={type.tiny}>Heard</Text> : null}
      <Text selectable style={styles.mineText}>
        {text}
      </Text>
    </View>
  );
}

function Identity({ children }: { children?: ReactNode }) {
  return (
    <View style={styles.identity}>
      <Logo size={18} />
      <Text style={styles.identityText}>Audaxity</Text>
      <View style={{ flex: 1 }} />
      {children}
    </View>
  );
}

function Disclosure({
  open,
  label,
  onPress,
}: {
  open: boolean;
  label: string;
  onPress: () => void;
}) {
  return (
    <Tap
     
      accessibilityRole="button"
      accessibilityState={{ expanded: open }}
      accessibilityLabel={label}
      onPress={onPress}
      style={styles.disclosure}
    >
      <Text style={styles.disclosureText}>{label}</Text>
      <Icon name={open ? 'expand_less' : 'expand_more'} size={18} color={colors.accent} />
    </Tap>
  );
}

function SourceRef({ source }: { source: AskSource }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const can = source.quotes.length > 0 || !!source.session_id;
  return (
    <View>
      <Tap
       
        accessibilityRole="button"
        accessibilityState={{ expanded: open }}
        accessibilityLabel={`Source ${source.label}: ${source.title}`}
        disabled={!can}
        onPress={() => setOpen(!open)}
        style={[styles.source, open && { borderColor: alpha(colors.accent, 0.5) }]}
      >
        <Text style={styles.sourceNumber}>{source.label}</Text>
        <Text style={[type.dim, { flex: 1, color: colors.text }]} numberOfLines={1}>
          {source.title}
        </Text>
        <Text style={type.tiny}>
          {source.occurred_at ? formatDate(source.occurred_at) : source.kind}
        </Text>
        {can ? <Icon name={open ? 'expand_less' : 'expand_more'} size={16} color={colors.textFaint} /> : null}
      </Tap>
      {open ? (
        <Animated.View entering={FadeIn.duration(240)} style={styles.sourceBody}>
          {source.quotes.slice(0, 3).map((quote, i) => (
            <Said key={i} text={quote} />
          ))}
          {source.session_id ? (
            <Tap
              accessibilityRole="link"
              accessibilityLabel="Open the conversation"
              onPress={() => router.push(`/conversation/${source.session_id}`)}
              style={styles.openLink}
            >
              <Text style={styles.disclosureText}>Open the conversation</Text>
              <Icon name="arrow_forward" size={16} color={colors.accent} />
            </Tap>
          ) : null}
        </Animated.View>
      ) : null}
    </View>
  );
}

export function AskAnswer({
  result,
  speaking,
  onListen,
  onStop,
}: {
  result: AskResult;
  speaking: SpeakingState;
  onListen: () => void;
  onStop: () => void;
}) {
  const canSpeak = (result.speech_parts?.length ?? 0) > 0;
  const playing = speaking === 'speaking' || speaking === 'preparing';
  const router = useRouter();
  const nothing = !result.grounded && result.retrieved_count === 0;
  return (
    <View style={styles.answer}>
      <Identity>
        {result.no_precedent ? (
          <Badge label="no precedent" color={colors.warning} />
        ) : !result.grounded ? (
          <Badge label="nothing found" color={colors.warning} />
        ) : !result.confident ? (
          <Badge label="uncertain" color={colors.warning} />
        ) : result.mode === 'advice' ? (
          <Badge label="from your experience" color={colors.success} />
        ) : null}
        {result.degraded ? <Badge label="partial" color={colors.danger} /> : null}
      </Identity>

      <Prose text={result.answer} />

      {nothing ? (
        <Text style={type.tiny}>
          Nothing in your recordings matched, so no answer was written.
        </Text>
      ) : null}

      {result.sources.length > 0 ? (
        <View style={{ gap: space.xs, marginTop: space.xs }}>
          <Text style={type.label}>
            {result.sources.length} source{result.sources.length === 1 ? '' : 's'}
          </Text>
          {result.sources.map((source) => (
            <SourceRef key={`${source.kind}-${source.id}`} source={source} />
          ))}
        </View>
      ) : null}

      {result.plan ? (
        <Tap
          accessibilityRole="link"
          accessibilityLabel="Open the plan"
          onPress={() => router.push(`/tasks?view=plan&date=${result.plan!.date}`)}
          style={styles.openLink}
        >
          <Text style={styles.disclosureText}>Open the plan</Text>
          <Icon name="arrow_forward" size={16} color={colors.accent} />
        </Tap>
      ) : null}

      <View style={styles.actions}>
        {canSpeak ? (
          <Tap
            accessibilityRole="button"
            accessibilityLabel={playing ? 'Stop reading' : 'Read the answer aloud'}
            onPress={playing ? onStop : onListen}
            style={styles.listen}
          >
            <Icon name={playing ? 'stop_circle' : 'volume_up'} size={18} color={colors.text} />
            <Text style={type.dim}>
              {speaking === 'preparing' ? 'Preparing…' : playing ? 'Stop' : 'Listen'}
            </Text>
          </Tap>
        ) : null}
        {speaking === 'unavailable' ? <Text style={type.tiny}>The voice is unavailable just now.</Text> : null}
      </View>
      {nothing || result.plan ? null : <FeedbackRow target="answer" />}
    </View>
  );
}

export function RecallAnswer({
  turn,
  onClarify,
}: {
  turn: ChatTurn;
  /** The user picked what they meant; the caller re-asks with it. */
  onClarify?: (phrase: string, option: ClarificationOption) => void;
}) {
  const [showWords, setShowWords] = useState(false);
  const [showSearch, setShowSearch] = useState(false);
  const terms = turn.resolved?.terms ?? [];
  const searched = turn.resolved ? searchedFor(turn.resolved) : [];
  const shown = turn.utterances.length;

  return (
    <View style={styles.answer}>
      <Identity>
        {shown > 0 ? <Badge label="exact words" color={colors.accent} /> : null}
      </Identity>

      <Prose text={turn.text} />

      {turn.clarification ? (
        <View style={{ gap: space.sm }}>
          <View style={styles.chips}>
            {turn.clarification.options.map((option) => (
              <Tap
                key={option.value}
                accessibilityRole="button"
                accessibilityLabel={option.label}
                onPress={() => onClarify?.(turn.clarification?.phrase ?? '', option)}
                style={styles.choice}
              >
                <Text style={styles.choiceText}>{option.label}</Text>
              </Tap>
            ))}
          </View>
          <Text style={type.tiny}>
            {turn.clarification.options.length > 0
              ? 'I would rather ask than guess: a guess would show you real sentences from the wrong one.'
              : 'Say which one you mean in the question itself: a date, or a full name.'}
          </Text>
        </View>
      ) : null}

      {shown > 0 ? (
        <Disclosure
          open={showWords}
          label={`${showWords ? 'Hide' : 'Show'} the ${turn.total} sentence${turn.total === 1 ? '' : 's'} this came from`}
          onPress={() => setShowWords(!showWords)}
        />
      ) : null}
      {showWords ? (
        <Animated.View entering={FadeIn.duration(240)} style={{ gap: space.sm }}>
          {turn.utterances.map((row, i) => (
            <Evidence key={`${row.id}-${i}`} row={row} terms={terms} />
          ))}
          {turn.total > shown ? (
            <Text style={type.tiny}>
              Showing {shown} of {turn.total}. Add a day, a place or a person to narrow it.
            </Text>
          ) : null}
        </Animated.View>
      ) : null}

      {turn.resolved ? (
        <Disclosure
          open={showSearch}
          label="Search details"
          onPress={() => setShowSearch(!showSearch)}
        />
      ) : null}
      {showSearch && turn.resolved ? (
        <Animated.View entering={FadeIn.duration(240)} style={{ gap: space.xs }}>
          <Text style={type.tiny}>
            What I searched for ({turn.resolved.kind.replace(/_/g, ' ')})
          </Text>
          {searched.length > 0 ? (
            <View style={styles.chips}>
              {searched.map((chip) => (
                <View key={chip} style={styles.term}>
                  <Text style={type.dim}>{chip}</Text>
                </View>
              ))}
            </View>
          ) : (
            <Text style={type.tiny}>
              Nothing to search on. Try naming a person, a day, a place, or what was decided.
            </Text>
          )}
        </Animated.View>
      ) : null}

      {turn.dropped_citations.length > 0 ? (
        <Text style={[type.tiny, { color: colors.warning }]}>
          {turn.dropped_citations.length} citation
          {turn.dropped_citations.length === 1 ? '' : 's'} pointed at nothing and{' '}
          {turn.dropped_citations.length === 1 ? 'was' : 'were'} dropped.
        </Text>
      ) : null}

      {turn.total > 0 ? <FeedbackRow target="answer" /> : null}
    </View>
  );
}

/** Waiting for an answer: a small live orb and what is really happening. */
export function Working({
  label,
  mode = 'thinking',
  levels,
  paused,
}: {
  label: string;
  mode?: 'thinking' | 'listening';
  levels?: RefObject<Levels>;
  paused?: boolean;
}) {
  return (
    <Animated.View entering={FadeIn.duration(200)} style={styles.working} accessibilityLiveRegion="polite">
      <PlasmaOrb size={48} mode={mode} levels={levels} compact paused={paused} />
      <Text style={type.dim}>{label}</Text>
    </Animated.View>
  );
}

export function Failed({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <View style={styles.failed}>
      <Icon name="error" size={18} color={colors.danger} />
      <Text style={[type.dim, { flex: 1, color: colors.text }]}>{message}</Text>
      <Tap accessibilityRole="button" accessibilityLabel="Try again" onPress={onRetry} style={styles.retry}>
        <Text style={styles.choiceText}>Try again</Text>
      </Tap>
    </View>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    prose: { fontFamily: font.body, fontSize: 16, lineHeight: 25, color: colors.text },
    heading: { fontFamily: font.displayMedium, fontSize: 18, lineHeight: 24, color: colors.text, marginTop: space.xs },
    item: { flexDirection: 'row', gap: space.sm },
    marker: { color: colors.textDim, minWidth: 16 },
    code: { fontFamily: 'monospace', fontSize: 14, backgroundColor: colors.surfaceAlt },
    table: { borderWidth: 1, borderColor: colors.border, borderRadius: radius.sm, overflow: 'hidden' },
    tableRow: { flexDirection: 'row', borderBottomWidth: 1, borderBottomColor: colors.border },
    cell: { flex: 1, padding: space.sm, fontFamily: font.body, fontSize: 14, lineHeight: 20, color: colors.text },

    said: { borderLeftWidth: 2, borderLeftColor: colors.lilac, paddingLeft: space.md },
    saidText: { fontFamily: font.serifItalic, fontSize: 17, lineHeight: 23, color: colors.text },
    hit: { backgroundColor: colors.accentSoft, color: colors.text },
    evidence: {
      gap: space.sm,
      padding: space.md,
      borderRadius: radius.md,
      backgroundColor: alpha(colors.surface, 0.7),
      borderWidth: 1,
      borderColor: alpha(colors.border, 0.8),
    },
    evidenceMeta: { flexDirection: 'row', alignItems: 'center', gap: space.sm },

    mine: {
      alignSelf: 'flex-end',
      maxWidth: '86%',
      backgroundColor: colors.accentSoft,
      borderRadius: radius.lg,
      borderBottomRightRadius: 6,
      paddingHorizontal: space.md,
      paddingVertical: 10,
      gap: 2,
    },
    mineText: { fontFamily: font.body, fontSize: 16, lineHeight: 23, color: colors.text },

    answer: { gap: space.md },
    identity: { flexDirection: 'row', alignItems: 'center', gap: space.sm, minHeight: 24 },
    identityText: { fontFamily: font.bodySemi, fontSize: 13, color: colors.textDim },

    disclosure: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: space.xs,
      alignSelf: 'flex-start',
      minHeight: 44,
    },
    disclosureText: { fontFamily: font.bodySemi, fontSize: 14, color: colors.accent },
    source: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: space.sm,
      minHeight: 44,
      paddingHorizontal: space.md,
      borderRadius: radius.md,
      borderWidth: 1,
      borderColor: alpha(colors.border, 0.9),
    },
    sourceNumber: {
      fontFamily: font.bodySemi,
      fontSize: 12,
      color: colors.accent,
      minWidth: 20,
      height: 20,
      lineHeight: 20,
      textAlign: 'center',
      borderRadius: 10,
      backgroundColor: colors.accentSoft,
      overflow: 'hidden',
    },
    sourceBody: { gap: space.sm, paddingVertical: space.sm, paddingLeft: space.md },
    openLink: { flexDirection: 'row', alignItems: 'center', gap: space.xs, minHeight: 44, alignSelf: 'flex-start' },

    actions: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
    listen: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: space.xs,
      height: 44,
      paddingHorizontal: space.md,
      borderRadius: radius.pill,
      backgroundColor: colors.surfaceAlt,
    },
    chips: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm },
    choice: {
      minHeight: 44,
      justifyContent: 'center',
      paddingHorizontal: space.md,
      borderRadius: radius.pill,
      borderWidth: 1,
      borderColor: alpha(colors.accent, 0.5),
    },
    choiceText: { fontFamily: font.bodySemi, fontSize: 14, color: colors.accent },
    term: {
      paddingHorizontal: space.md,
      paddingVertical: 6,
      borderRadius: radius.pill,
      backgroundColor: colors.surfaceAlt,
    },
    working: { flexDirection: 'row', alignItems: 'center', gap: space.xs, marginLeft: -space.sm },
    failed: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: space.sm,
      padding: space.md,
      borderRadius: radius.md,
      backgroundColor: colors.dangerSoft,
    },
    retry: { minHeight: 44, justifyContent: 'center', paddingHorizontal: space.sm },
  }),
);
