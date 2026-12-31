/**
 * Pick a day and a time, without typing.
 *
 * Days are chips for the coming two months. The time is a clock face: tap the
 * hour, then the minute, then am or pm. When the words named an hour but not
 * which half of the day, both readings sit at the top as one tap.
 */

import { useState } from 'react';
import { ScrollView, StyleSheet, View } from 'react-native';

import { addDays, asSaid, asStored, readings, type ClockTime } from '@/actions/when';
import { Button, Row } from './components';
import { Tap } from './motion';
import { Text } from './Text';
import { colors, radius, space, type, themed } from './theme';

const DIAL = 248;
const SPOT = 44;

function dayName(days: number): string {
  if (days === 0) return 'Today';
  if (days === 1) return 'Tomorrow';
  const at = new Date();
  at.setDate(at.getDate() + days);
  // Past this week a bare number could be either month.
  return at.toLocaleDateString('en-IN', {
    weekday: 'short', day: 'numeric', ...(days > 6 ? { month: 'short' } : {}),
  });
}

function Chip({ label, on, onPress }: { label: string; on: boolean; onPress: () => void }) {
  return (
    <Tap
      accessibilityLabel={on ? `${label}, chosen` : label}
      onPress={onPress}
      style={[styles.chip, on ? { backgroundColor: colors.ink } : null]}
    >
      <Text style={[type.dim, { color: on ? colors.onInk : colors.text }]}>{label}</Text>
    </Tap>
  );
}

function ClockFace({
  time,
  onChange,
}: {
  time: ClockTime | null;
  onChange: (next: ClockTime) => void;
}) {
  const [part, setPart] = useState<'hour' | 'minute'>('hour');
  const shown = time ?? { hour: 12, minute: 0 };
  const afternoon = shown.hour >= 12;
  const spots = Array.from({ length: 12 }, (_, i) =>
    part === 'hour' ? i || 12 : i * 5,
  );
  const chosen = time ? (part === 'hour' ? shown.hour % 12 || 12 : shown.minute) : null;
  // Where the hand points: hours by twelfths, minutes by sixtieths.
  const turn = part === 'hour' ? ((shown.hour % 12) / 12) * 360 : (shown.minute / 60) * 360;

  function pick(value: number) {
    if (part === 'hour') {
      onChange({ hour: (value % 12) + (afternoon ? 12 : 0), minute: shown.minute });
      setPart('minute');
    } else {
      onChange({ ...shown, minute: value });
    }
  }

  const half = (pm: boolean) =>
    onChange({ ...shown, hour: (shown.hour % 12) + (pm ? 12 : 0) });

  return (
    <View style={{ alignItems: 'center', marginTop: space.md }}>
      <Row style={{ gap: space.xs }}>
        <Tap accessibilityLabel="Choose the hour" onPress={() => setPart('hour')}>
          <Text style={[styles.digits, part === 'hour' ? null : { color: colors.textFaint }]}>
            {time ? shown.hour % 12 || 12 : '--'}
          </Text>
        </Tap>
        <Text style={styles.digits}>:</Text>
        <Tap accessibilityLabel="Choose the minute" onPress={() => setPart('minute')}>
          <Text style={[styles.digits, part === 'minute' ? null : { color: colors.textFaint }]}>
            {time ? String(shown.minute).padStart(2, '0') : '--'}
          </Text>
        </Tap>
        <View style={{ width: space.sm }} />
        <Chip label="am" on={!!time && !afternoon} onPress={() => half(false)} />
        <Chip label="pm" on={!!time && afternoon} onPress={() => half(true)} />
      </Row>

      <View style={styles.dial}>
        {time ? (
          <View style={[styles.arm, { transform: [{ rotate: `${turn}deg` }] }]}>
            <View style={styles.hand} />
          </View>
        ) : null}
        {spots.map((value, i) => {
          const angle = (i / 12) * 2 * Math.PI - Math.PI / 2;
          const reach = (DIAL - SPOT) / 2 - 6;
          const on = chosen === value;
          return (
            <Tap
              key={value}
              accessibilityLabel={part === 'hour' ? `${value} o'clock` : `${value} minutes`}
              onPress={() => pick(value)}
              style={[
                styles.spot,
                {
                  left: (DIAL - SPOT) / 2 + reach * Math.cos(angle),
                  top: (DIAL - SPOT) / 2 + reach * Math.sin(angle),
                },
                on ? { backgroundColor: colors.ink } : null,
              ]}
            >
              <Text style={{ fontSize: 16, color: on ? colors.onInk : colors.text }}>
                {part === 'hour' ? value : String(value).padStart(2, '0')}
              </Text>
            </Tap>
          );
        })}
      </View>
    </View>
  );
}

export function DatePrompt({
  raw,
  date: startDate,
  time: startTime,
  onCancel,
  onConfirm,
  busy,
}: {
  /** The phrase that could not be resolved, e.g. "next week". */
  raw?: string | null;
  date?: string;
  time?: string;
  onCancel: () => void;
  onConfirm: (date: string, time?: string) => void;
  busy?: boolean;
}) {
  const guesses = readings(raw ?? undefined, startTime);
  const [date, setDate] = useState(startDate ?? addDays(1));
  const [time, setTime] = useState<ClockTime | null>(() => {
    if (guesses.length > 0) return guesses[0];
    const match = /^(\d{1,2}):(\d{2})/.exec(startTime ?? '');
    return match ? { hour: Number(match[1]), minute: Number(match[2]) } : null;
  });

  const days = Array.from({ length: 60 }, (_, i) => ({ label: dayName(i), value: addDays(i) }));

  return (
    <View style={styles.sheet}>
      <Text style={type.heading}>When?</Text>
      {raw ? (
        <Text style={[type.dim, { marginTop: space.xs }]}>You said “{raw}”.</Text>
      ) : null}

      <ScrollView
        horizontal
        showsHorizontalScrollIndicator={false}
        contentContainerStyle={{ gap: space.sm, paddingVertical: space.md }}
      >
        {days.map((day) => (
          <Chip
            key={day.value}
            label={day.label}
            on={date === day.value}
            onPress={() => setDate(day.value)}
          />
        ))}
      </ScrollView>

      {guesses.length > 0 ? (
        <Row>
          {guesses.map((guess) => (
            <Chip
              key={asStored(guess)}
              label={asSaid(guess)}
              on={!!time && asStored(time) === asStored(guess)}
              onPress={() => setTime(guess)}
            />
          ))}
        </Row>
      ) : null}

      <ClockFace time={time} onChange={setTime} />

      <Row style={{ marginTop: space.lg }}>
        <Button
          title={time ? `Set ${asSaid(time)}` : 'Set the day only'}
          onPress={() => onConfirm(date, time ? asStored(time) : undefined)}
          loading={busy}
          style={{ flex: 1 }}
        />
        <Button title="Cancel" variant="secondary" onPress={onCancel} />
      </Row>
    </View>
  );
}

const styles = themed(() => StyleSheet.create({
  sheet: {
    marginTop: space.md,
    padding: space.md,
    backgroundColor: colors.bg,
    borderRadius: radius.lg,
  },
  chip: {
    backgroundColor: colors.surfaceAlt,
    borderRadius: radius.pill,
    paddingHorizontal: space.md,
    paddingVertical: space.sm,
  },
  digits: { fontSize: 40, lineHeight: 48, fontWeight: '700', color: colors.text },
  dial: {
    width: DIAL,
    height: DIAL,
    borderRadius: DIAL / 2,
    backgroundColor: colors.surfaceAlt,
    marginTop: space.md,
  },
  spot: {
    position: 'absolute',
    width: SPOT,
    height: SPOT,
    borderRadius: SPOT / 2,
    alignItems: 'center',
    justifyContent: 'center',
  },
  arm: { position: 'absolute', width: DIAL, height: DIAL, alignItems: 'center' },
  hand: {
    position: 'absolute',
    top: SPOT,
    width: 2,
    height: DIAL / 2 - SPOT,
    backgroundColor: colors.textFaint,
  },
}));
