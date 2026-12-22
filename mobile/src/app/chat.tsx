/**
 * The old Chat page. Chat now lives on the Ask tab as Recall mode: the same
 * threads, the same carried-over filters. This route stays so older links
 * (and a window dragged on the day ring) still land in the right place.
 */

import { Redirect, useLocalSearchParams } from 'expo-router';

export default function ChatRedirect() {
  const { since, until, label } = useLocalSearchParams<{
    since?: string;
    until?: string;
    label?: string;
  }>();
  return (
    <Redirect
      href={{
        pathname: '/ask',
        params: { mode: 'recall', open: '1', since, until, label },
      }}
    />
  );
}
