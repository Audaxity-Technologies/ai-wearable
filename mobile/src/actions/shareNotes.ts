/**
 * Sending notes to another app, whole.
 *
 * Shared as text, a 2 h 40 min talk (7,000 characters) arrived cut in half:
 * our side sends all of it, and the receiving app shortens long text. So long
 * notes go as a PDF, which no app shortens. Short ones stay text, which is
 * nicer to read in a chat.
 */

import { File, Paths } from 'expo-file-system';
import { Share } from 'react-native';

import { phone } from '@/../modules/phone-actions';

/** Characters. Well under the length that was seen to be cut. */
const LONGEST_TEXT = 1500;

/** A file name every app accepts. Letters of any script are kept. */
export function fileName(title: string): string {
  const clean = title.replace(/[^\p{L}\p{M}\p{N} -]+/gu, ' ').replace(/\s+/g, ' ').trim();
  return `${[...clean].slice(0, 60).join('').trim() || 'Notes'}.pdf`;
}

export async function shareNotes(title: string, body: string): Promise<void> {
  const message = `${title}\n${body}`;
  // An older installed build has the module but not these functions.
  if (message.length > LONGEST_TEXT && phone?.writePdf && phone.shareFile) {
    const file = new File(Paths.cache, fileName(title));
    if (file.exists) file.delete();
    await phone.writePdf(decodeURIComponent(file.uri.replace(/^file:\/\//, '')), title, body);
    if (phone.shareFile(file.contentUri, 'application/pdf', title)) return;
  }
  await Share.share({ message });
}

/** False where the phone cannot copy (web, older builds). */
export function copyNotes(title: string, body: string): boolean {
  if (!phone?.copyText) return false;
  phone.copyText(`${title}\n${body}`);
  return true;
}
