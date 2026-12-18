/**
 * What the audio is costing, and getting some of it back.
 *
 * ## Why this is shown at all
 *
 * 38 minutes of real recording is 36 MB. Worn for a working day that is
 * hundreds of megabytes a week, forever, and the user has no way of
 * knowing until the phone or the server runs out. A number they can see
 * is the difference between a decision and a surprise.
 *
 * ## Why nothing is deleted for them
 *
 * Audio is the only primary record here — the transcript, the utterances
 * and the day are all derived FROM it and can be rebuilt, while it
 * cannot. So this shows the cost and offers the action; it does not quietly
 * take it. The one thing actually lost by purging is the ability to
 * transcribe again with a better model later, and that is said in those
 * words rather than hidden behind "free up space".
 */

import { useState } from 'react';
import { Pressable, View } from 'react-native';
import { Text } from './Text';

import { usePurgeAudio, useStorageReport } from '@/api/hooks';
import { Badge, Button, Card, Row } from '@/ui/components';
import { colors, formatDate, radius, space, type, themed } from '@/ui/theme';

/** Cutoffs offered. Matches the buckets the server reports. */
const CUTOFFS = [7, 30, 90] as const;

export function formatBytes(bytes: number): string {
  if (bytes <= 0) return '0 MB';
  const mb = bytes / (1024 * 1024);
  if (mb < 1) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  if (mb < 1024) return `${mb < 10 ? mb.toFixed(1) : Math.round(mb)} MB`;
  return `${(mb / 1024).toFixed(1)} GB`;
}

export function StorageCard() {
  const report = useStorageReport();
  const purge = usePurgeAudio();
  const [confirming, setConfirming] = useState<number | null>(null);

  const data = report.data;
  const freeable = (days: number) =>
    data?.freeable_bytes?.[String(days)] ?? 0;

  return (
    <Card>
      <Row style={{ justifyContent: 'space-between' }}>
        <Text style={type.heading}>Audio stored</Text>
        {data ? <Badge label={formatBytes(data.audio_bytes)} /> : null}
      </Row>

      {report.isLoading ? (
        <Text style={[type.dim, { marginTop: space.sm }]}>Checking…</Text>
      ) : null}

      {data && data.audio_files === 0 ? (
        <Text style={[type.dim, { marginTop: space.sm }]}>
          No audio is being held. Recordings you make from now on are kept
          until you remove them.
        </Text>
      ) : null}

      {data && data.audio_files > 0 ? (
        <>
          <Text style={[type.dim, { marginTop: space.sm }]}>
            {data.audio_files} recording
            {data.audio_files === 1 ? '' : 's'}
            {data.oldest_recording
              ? `, oldest from ${formatDate(data.oldest_recording)}`
              : ''}
            .
          </Text>

          {/* Said before the buttons, because it is the thing that
              actually decides whether to press one. */}
          <Text style={[type.tiny, { marginTop: space.sm }]}>
            Removing audio keeps everything made from it — the transcript,
            what was decided, your day. What goes is the ability to
            transcribe it again later with a better model.
          </Text>

          <View style={{ marginTop: space.md, gap: space.sm }}>
            {CUTOFFS.map((days) => {
              const bytes = freeable(days);
              const armed = confirming === days;
              return (
                <Pressable
                  key={days}
                  disabled={bytes === 0 || purge.isPending}
                  onPress={() => {
                    if (armed) {
                      purge.mutate(days);
                      setConfirming(null);
                    } else {
                      setConfirming(days);
                    }
                  }}
                  style={[
                    styles.row,
                    armed && { borderColor: colors.danger },
                    bytes === 0 && { opacity: 0.4 },
                  ]}
                >
                  <Text
                    style={[
                      type.body,
                      { flex: 1, color: armed ? colors.danger : colors.text },
                    ]}
                  >
                    {armed
                      ? `Delete ${formatBytes(bytes)}? Tap again`
                      : `Older than ${days} days`}
                  </Text>
                  <Text style={type.dim}>
                    {bytes === 0 ? 'nothing' : formatBytes(bytes)}
                  </Text>
                </Pressable>
              );
            })}
          </View>

          {confirming !== null ? (
            <Button
              title="Cancel"
              variant="ghost"
              onPress={() => setConfirming(null)}
              style={{ marginTop: space.sm }}
            />
          ) : null}
        </>
      ) : null}

      {purge.isSuccess && purge.data ? (
        <Text
          style={[type.tiny, { marginTop: space.sm, color: colors.success }]}
        >
          Removed the audio from {purge.data.segments_affected} recording
          {purge.data.segments_affected === 1 ? '' : 's'},{' '}
          {formatBytes(purge.data.bytes_freed)}. Everything they produced is
          still here.
        </Text>
      ) : null}

      {purge.isError ? (
        <Text style={[type.tiny, { marginTop: space.sm, color: colors.danger }]}>
          {purge.error instanceof Error
            ? purge.error.message
            : 'Could not remove it'}
        </Text>
      ) : null}
    </Card>
  );
}

const styles = themed(() => ({
  row: {
    flexDirection: 'row' as const,
    alignItems: 'center' as const,
    gap: space.sm,
    paddingVertical: space.md,
    paddingHorizontal: space.md,
    borderRadius: radius.sm,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.surfaceAlt,
  },
}));
