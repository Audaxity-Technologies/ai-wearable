/**
 * The content of a recording as topics and short points, so a two-hour
 * lecture can be gone through again in a minute.
 *
 * Every point is shown at once: skimming is the point, and a list of closed
 * headings would make the user open each one. The words a topic rests on
 * stay one tap away, under each topic.
 */

import { useState } from 'react';
import { StyleSheet, View } from 'react-native';

import type { Note } from '@/api/types';
import { Quote } from './components';
import { Icon } from './Icon';
import { Tap } from './motion';
import { Text } from './Text';
import { alpha, colors, font, radius, space, themed, type } from './theme';

export function NotesCard({ notes, learning }: { notes: Note[]; learning: boolean }) {
  return (
    <View style={styles.card}>
      <View style={styles.head}>
        <View style={styles.headIcon}>
          <Icon name={learning ? 'school' : 'notes'} size={18} color={colors.onPastel} />
        </View>
        <View style={{ flex: 1 }}>
          <Text style={type.heading}>{learning ? 'What you learned' : 'Notes'}</Text>
          <Text style={type.tiny}>
            {notes.length} {notes.length === 1 ? 'topic' : 'topics'} · in the order they came up
          </Text>
        </View>
      </View>
      {notes.map((note, index) => (
        <Topic key={`${note.heading}-${index}`} note={note} number={index + 1} />
      ))}
    </View>
  );
}

function Topic({ note, number }: { note: Note; number: number }) {
  const [open, setOpen] = useState(false);
  return (
    <View style={styles.topic}>
      <View style={styles.topicHead}>
        <Text style={styles.number}>{number}</Text>
        <Text style={styles.heading}>{note.heading}</Text>
      </View>
      {note.points.map((point, index) => (
        <View key={index} style={styles.point}>
          <View style={styles.dot} />
          <Text style={styles.pointText}>{point}</Text>
        </View>
      ))}
      {note.quote ? (
        <>
          <Tap
            onPress={() => setOpen(!open)}
            style={styles.words}
            accessibilityLabel={open ? 'Hide the words it came from' : 'Show the words it came from'}
          >
            <Icon name={open ? 'expand_less' : 'format_quote'} size={16} color={colors.textDim} />
            <Text style={styles.wordsText}>{open ? 'Hide the words' : 'The words it came from'}</Text>
          </Tap>
          {open ? <Quote text={note.quote} /> : null}
        </>
      ) : null}
    </View>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    card: {
      backgroundColor: colors.surface,
      borderRadius: radius.lg,
      borderWidth: StyleSheet.hairlineWidth,
      borderColor: colors.border,
      padding: space.lg,
      gap: space.md,
    },
    head: { flexDirection: 'row', alignItems: 'center', gap: space.md },
    headIcon: {
      width: 36,
      height: 36,
      borderRadius: 18,
      backgroundColor: colors.lilac,
      alignItems: 'center',
      justifyContent: 'center',
    },
    topic: {
      paddingTop: space.md,
      borderTopWidth: StyleSheet.hairlineWidth,
      borderTopColor: colors.border,
      gap: space.sm,
    },
    topicHead: { flexDirection: 'row', alignItems: 'baseline', gap: space.sm },
    number: { fontFamily: font.bodySemi, fontSize: 13, color: colors.textFaint, minWidth: 16 },
    heading: { flex: 1, fontFamily: font.bodySemi, fontSize: 16, lineHeight: 22, color: colors.text },
    point: { flexDirection: 'row', gap: space.sm, paddingLeft: 24 },
    dot: {
      width: 5,
      height: 5,
      borderRadius: 3,
      backgroundColor: alpha(colors.text, 0.45),
      marginTop: 9,
    },
    pointText: { flex: 1, fontFamily: font.body, fontSize: 15, lineHeight: 22, color: colors.text },
    words: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: 6,
      alignSelf: 'flex-start',
      marginLeft: 24,
      minHeight: 36,
    },
    wordsText: { fontFamily: font.bodyMedium, fontSize: 13, color: colors.textDim },
  }),
);
