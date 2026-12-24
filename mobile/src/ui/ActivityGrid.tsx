/** Weeks as columns, Monday at the top, darker for a fuller day. */

import { useMemo } from 'react';
import { Pressable, View } from 'react-native';

import type { Standing } from '@/api/types';
import { weeksOf } from '@/profile/standing';
import { Text } from './Text';
import { alpha, colors, font } from './theme';

const GAP = 3;
const MONTH_HEIGHT = 16;

export function ActivityGrid({
  standing,
  weeks,
  cell,
  empty,
  ink,
  label,
  picked,
  onPick,
}: {
  standing: Standing;
  weeks: number;
  cell: number;
  /** A day with nothing, the darkest day, and the month names. */
  empty: string;
  ink: string;
  label: string;
  picked?: string | null;
  onPick?: (date: string) => void;
}) {
  const columns = useMemo(() => weeksOf(standing, weeks), [standing, weeks]);
  const shades = [empty, alpha(ink, 0.32), alpha(ink, 0.55), alpha(ink, 0.78), ink];
  const step = cell + GAP;

  return (
    <Pressable
      disabled={!onPick}
      accessibilityLabel={`Activity over the last ${columns.length} weeks`}
      // One target for the whole grid: 371 buttons would be slow to draw, and
      // a square is smaller than a finger anyway.
      onPress={(event) => {
        // A browser's click has offsetX where a phone's touch has locationX.
        const at = event.nativeEvent as unknown as Record<string, number | undefined>;
        const x = at.locationX ?? at.offsetX ?? -1;
        const y = at.locationY ?? at.offsetY ?? -1;
        const day = columns[Math.floor(x / step)]?.days[Math.floor((y - MONTH_HEIGHT) / step)];
        if (day) onPick?.(day.date);
      }}
    >
      <View style={{ flexDirection: 'row', gap: GAP, pointerEvents: 'none' }}>
        {columns.map((week, i) => (
          <View key={i} style={{ width: cell, gap: GAP }}>
            <View style={{ height: MONTH_HEIGHT - GAP }}>
              {week.month ? (
                <Text
                  style={{
                    position: 'absolute', width: 40, fontSize: 10, lineHeight: 12,
                    fontFamily: font.bodyMedium, color: label,
                  }}
                >
                  {week.month}
                </Text>
              ) : null}
            </View>
            {week.days.map((day, d) => (
              <View
                key={d}
                style={{
                  width: cell,
                  height: cell,
                  borderRadius: cell / 4,
                  backgroundColor: day ? shades[day.level] : 'transparent',
                  borderWidth: day && day.date === picked ? 2 : 0,
                  borderColor: colors.text,
                }}
              />
            ))}
          </View>
        ))}
      </View>
    </Pressable>
  );
}
