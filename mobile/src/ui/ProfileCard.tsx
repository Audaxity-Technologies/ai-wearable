/**
 * The card people share: a name, what has been remembered, recent weeks.
 *
 * Counts only, on purpose. No title, person, place or word from a talk is
 * ever on it, so showing it off cannot give anybody else away.
 *
 * It is photographed as it stands (`shareCard`), so it is made of plain views
 * and React Native's own Image: a picture the graphics chip holds, which is
 * what expo-image and icon views may use, cannot be drawn into a file.
 */

import { useState } from 'react';
import { Image, StyleSheet, useWindowDimensions, View } from 'react-native';

import type { Standing } from '@/api/types';
import { knownAs, spoken } from '@/profile/standing';
import { ActivityGrid } from './ActivityGrid';
import { Text } from './Text';
import { alpha, colors, font, radius, space, themed } from './theme';

const MARK = require('../../assets/images/audaxity-mark-small.png');
const WEEKS = 18;

export function Avatar({ name, color, size }: { name: string; color: string; size: number }) {
  return (
    <View
      style={{
        width: size, height: size, borderRadius: size / 2,
        backgroundColor: color, alignItems: 'center', justifyContent: 'center',
      }}
    >
      <Text style={{ fontFamily: font.display, fontSize: size * 0.46, lineHeight: size * 0.62, color: colors.onPastel }}>
        {([...name.trim()][0] ?? 'A').toUpperCase()}
      </Text>
    </View>
  );
}

function Stat({ value, label }: { value: number; label: string }) {
  return (
    <View style={{ flex: 1 }}>
      <Text style={styles.value} numberOfLines={1} adjustsFontSizeToFit>
        {value.toLocaleString('en-IN')}
      </Text>
      <Text style={styles.label}>{label}</Text>
    </View>
  );
}

export function ProfileCard({ standing, id }: { standing: Standing; id: string }) {
  // A good first guess, so the card does not grow a moment after it opens.
  const [width, setWidth] = useState(useWindowDimensions().width - 2 * (space.lg + space.xl));
  // As large as fits: the weeks, and a gap of 3 between them.
  const cell = Math.max(6, Math.floor((width - (WEEKS - 1) * 3) / WEEKS));
  return (
    // The margin is part of the picture: round corners on nothing turn black
    // in apps that send pictures without transparency.
    <View nativeID={id} collapsable={false} style={styles.frame}>
      <View style={[styles.card, { backgroundColor: colors[standing.card_color] }]}>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: space.md }}>
          <Avatar name={standing.display_name} color="rgba(255,255,255,0.65)" size={52} />
          <View style={{ flex: 1 }}>
            <Text style={styles.name} numberOfLines={1}>
              {standing.display_name}
            </Text>
            <Text style={styles.small}>{knownAs(standing)}</Text>
          </View>
        </View>

        <Text style={styles.headline}>
          {standing.talks ? `${spoken(standing.talk_s)} remembered` : 'Just getting started'}
        </Text>

        <View style={{ flexDirection: 'row', gap: space.md }}>
          <Stat value={standing.talks} label={standing.talks === 1 ? 'talk' : 'talks'} />
          <Stat value={standing.done} label="done" />
          <Stat value={standing.active_days} label={standing.active_days === 1 ? 'day active' : 'days active'} />
        </View>

        <View onLayout={(event) => setWidth(event.nativeEvent.layout.width)}>
          <ActivityGrid
            standing={standing}
            weeks={WEEKS}
            cell={cell}
            empty={alpha(colors.onPastel, 0.09)}
            ink={colors.onPastel}
            label={alpha(colors.onPastel, 0.65)}
          />
        </View>

        <View style={styles.foot}>
          <Image source={MARK} style={{ width: 22, height: 22 }} fadeDuration={0} />
          <Text style={styles.brand}>Audaxity</Text>
        </View>
      </View>
    </View>
  );
}

const styles = themed(() => StyleSheet.create({
  frame: { backgroundColor: colors.bg, padding: space.lg },
  card: { borderRadius: radius.xl, padding: space.xl, gap: space.lg },
  name: { fontFamily: font.display, fontSize: 24, lineHeight: 30, letterSpacing: -0.4, color: colors.onPastel },
  small: { fontSize: 13, lineHeight: 18, color: alpha(colors.onPastel, 0.72) },
  headline: { fontFamily: font.serif, fontSize: 36, lineHeight: 40, color: colors.onPastel },
  value: { fontFamily: font.display, fontSize: 26, lineHeight: 32, color: colors.onPastel },
  label: { fontSize: 12.5, lineHeight: 17, color: alpha(colors.onPastel, 0.72) },
  foot: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  brand: { fontFamily: font.displayMedium, fontSize: 14, color: colors.onPastel },
}));
