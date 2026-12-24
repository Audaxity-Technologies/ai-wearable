/**
 * Sending notes to another app, whole.
 *
 * Shared as text, a 2 h 40 min talk (7,000 characters) arrived cut in half:
 * our side sends all of it, and the receiving app shortens long text. A PDF
 * is never shortened, so it is always offered, and text only when it is short
 * enough to arrive.
 */

import { Directory, File, Paths } from 'expo-file-system';
import { Share } from 'react-native';

import { phone } from '@/../modules/phone-actions';

/** Characters. Well under the length that was seen to be cut. */
const LONGEST_TEXT = 1500;

export interface NoteLine {
  kind: 'heading' | 'text' | 'point' | 'small';
  text: string;
}

export interface SharedNotes {
  title: string;
  lines: NoteLine[];
}

/** A file name every app accepts. Letters of any script are kept. */
export function fileName(title: string): string {
  const clean = title.replace(/[^\p{L}\p{M}\p{N} -]+/gu, ' ').replace(/\s+/g, ' ').trim();
  return `${[...clean].slice(0, 60).join('').trim() || 'Notes'}.pdf`;
}

export function asText({ title, lines }: SharedNotes): string {
  const out = [title];
  let before: NoteLine['kind'] | null = null;
  for (const { kind, text } of lines) {
    if (before !== null && !(kind === 'point' && before !== 'text' && before !== 'small')) out.push('');
    out.push(kind === 'point' ? `• ${text}` : text);
    before = kind;
  }
  return [...out, '', 'Shared from Audaxity'].join('\n');
}

/** The first letter says what a line is; NotesPdf.kt reads it. */
export function forPdf(lines: NoteLine[]): string[] {
  return lines.map(({ kind, text }) => kind[0] + text);
}

/** False on the web and on older installed builds. */
export const canSharePdf = Boolean(phone?.writeNotes && phone.shareFile);

/** Whether text would arrive whole, or is the only way there is. */
export function canShareText(notes: SharedNotes): boolean {
  return !canSharePdf || asText(notes).length <= LONGEST_TEXT;
}

export async function shareText(notes: SharedNotes): Promise<void> {
  await Share.share({ message: asText(notes) });
}

export async function sharePdf({ title, lines }: SharedNotes): Promise<void> {
  if (!phone) return;
  // Only the newest is kept: these are somebody's notes in the clear.
  const folder = new Directory(Paths.cache, 'shared-notes');
  if (folder.exists) folder.delete();
  folder.create();
  const file = new File(folder, fileName(title));
  await phone.writeNotes(decodeURIComponent(file.uri.replace(/^file:\/\//, '')), title, forPdf(lines));
  if (!phone.shareFile(file.contentUri, 'application/pdf', title)) {
    throw new Error('No app on this phone can take a PDF.');
  }
}

/** False where the phone cannot copy (web, older builds). */
export function copyNotes(notes: SharedNotes): boolean {
  if (!phone?.copyText) return false;
  phone.copyText(asText(notes));
  return true;
}
