/**
 * What you put into memory, as opposed to said into it.
 *
 * A separate list rather than a section of the conversation list, because
 * the distinction is the point: everything the app can quote back to you
 * comes from what was recorded, and this did not. Mixing them would make
 * "you said" and "you saved" look like the same kind of evidence.
 */

import { useRouter } from 'expo-router';
import {
  Linking,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  View,
} from 'react-native';
import { Text } from '@/ui/Text';

import { useDeleteSavedItem, useSavedItems } from '@/api/hooks';
import type { SavedItemResponse } from '@/api/types';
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
} from '@/ui/components';
import { colors, formatDate, space, type, themed } from '@/ui/theme';

export default function SavedScreen() {
  const router = useRouter();
  const saved = useSavedItems();
  const remove = useDeleteSavedItem();
  const items = saved.data?.items ?? [];

  return (
    <Screen>
      <ScrollView
        contentContainerStyle={styles.container}
        refreshControl={
          <RefreshControl
            refreshing={saved.isFetching}
            onRefresh={() => void saved.refetch()}
            tintColor={colors.textDim}
          />
        }
      >
        {saved.isLoading ? <Loading /> : null}
        {saved.isError ? (
          <ErrorBanner
            message={
              saved.error instanceof Error
                ? saved.error.message
                : 'Could not load'
            }
          />
        ) : null}

        <Button title="Save something" onPress={() => router.push('/save')} />

        {!saved.isLoading && items.length === 0 ? (
          <EmptyState
            title="Nothing saved yet"
            detail="Share a link or some text into Audaxity from any app, or paste it here. It is kept apart from what you said, and labelled that way."
          />
        ) : null}

        {items.map((item) => (
          <SavedCard
            key={item.id}
            item={item}
            onDelete={() => remove.mutate(item.id)}
          />
        ))}
      </ScrollView>
    </Screen>
  );
}

function SavedCard({
  item,
  onDelete,
}: {
  item: SavedItemResponse;
  onDelete: () => void;
}) {
  return (
    <Card>
      <Row style={{ justifyContent: 'space-between' }}>
        <Row style={{ gap: space.xs, flexWrap: 'wrap' }}>
          <Badge
            label={item.kind}
            color={item.kind === 'link' ? colors.accent : colors.textDim}
          />
          {item.source_app ? (
            <Badge label={item.source_app} color={colors.textFaint} />
          ) : null}
        </Row>
        <Text style={type.tiny}>{formatDate(item.saved_at)}</Text>
      </Row>

      <Text style={[type.body, { fontWeight: '600', marginTop: space.sm }]}>
        {item.headline}
      </Text>

      {/* The note is the part the user wrote, so it reads above the part
          they forwarded. */}
      {item.note ? (
        <Text style={[type.dim, { marginTop: space.xs }]}>{item.note}</Text>
      ) : null}

      {item.text !== item.headline ? (
        <View style={{ marginTop: space.sm }}>
          <Quote text={item.text} />
        </View>
      ) : null}

      <Row style={{ gap: space.sm, marginTop: space.md }}>
        {item.url ? (
          <Pressable onPress={() => void Linking.openURL(item.url as string)}>
            <Text style={[type.tiny, { color: colors.accent }]}>Open link</Text>
          </Pressable>
        ) : null}
        <Pressable onPress={onDelete}>
          <Text style={[type.tiny, { color: colors.danger }]}>Remove</Text>
        </Pressable>
      </Row>
    </Card>
  );
}

const styles = themed(() => StyleSheet.create({
  container: { padding: space.lg, gap: space.md, paddingBottom: space.xxl },
}));
