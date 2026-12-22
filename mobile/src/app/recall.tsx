/**
 * The old Recall page. Recall is now a mode of the Ask conversation, where
 * the same search also takes follow-ups. This route stays for older links.
 */

import { Redirect } from 'expo-router';

export default function RecallRedirect() {
  return (
    <Redirect href={{ pathname: '/ask', params: { mode: 'recall', open: '1' } }} />
  );
}
