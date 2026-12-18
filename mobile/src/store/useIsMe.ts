/**
 * Whether a name in a conversation is the account holder.
 *
 * The server decides (`is_self`: what they said on the People screen, or
 * their own account name when it belongs to exactly one person); this only
 * lets a screen say "you" instead of your own name.
 */

import { useCallback } from 'react';

import { usePeople } from '@/api/hooks';

export function useIsMe(): (name: string) => boolean {
  const { data } = usePeople();
  const me = data?.people.find((p) => p.is_self);
  return useCallback(
    (name: string) => {
      const said = name.trim().toLowerCase();
      return (
        !!me && (me.canonical_name.toLowerCase() === said || me.aliases.includes(said))
      );
    },
    [me],
  );
}
