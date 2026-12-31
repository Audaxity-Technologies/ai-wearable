/**
 * Every phone call, remembered without lifting a finger.
 *
 * Android has not let ordinary apps record call audio since Android 10:
 * the call's sound is only open to the phone's own dialer. So the phone
 * records (its own "record calls automatically" setting) and Audaxity picks
 * each new recording up from the phone's storage and imports it, like a
 * conversation recorded in the room.
 *
 * Runs while the app is open: on start, when it comes back to the front,
 * and every few minutes. A call is imported once; the ids already sent are
 * kept on the phone. Calls shorter than 10 seconds (missed, voicemail
 * greetings) are skipped.
 */

import AsyncStorage from '@react-native-async-storage/async-storage';
import { PermissionsAndroid, Platform } from 'react-native';

import type { AudaxityApi } from '../api/client';
import { copyAudio, findCallRecordings, type CallRecording } from '../../modules/share-intent';

const STATE_KEY = 'audaxity.calls.v1';
const MIN_CALL_MS = 10_000;
/** On first switch-on, calls from the last day are brought in too. */
const FIRST_LOOKBACK_MS = 24 * 60 * 60 * 1000;
const KEEP_IDS = 300;

interface CallState {
  /** Only calls saved after this are looked at. */
  since: number;
  imported: string[];
}

async function readState(): Promise<CallState> {
  try {
    const raw = await AsyncStorage.getItem(STATE_KEY);
    if (raw) return JSON.parse(raw) as CallState;
  } catch {
    // fall through to a fresh start
  }
  return { since: Date.now() - FIRST_LOOKBACK_MS, imported: [] };
}

async function writeState(state: CallState): Promise<void> {
  await AsyncStorage.setItem(
    STATE_KEY,
    JSON.stringify({ since: state.since, imported: state.imported.slice(-KEEP_IDS) }),
  );
}

function audioPermission() {
  return Number(Platform.Version) >= 33
    ? PermissionsAndroid.PERMISSIONS.READ_MEDIA_AUDIO
    : PermissionsAndroid.PERMISSIONS.READ_EXTERNAL_STORAGE;
}

export async function hasCallAccess(): Promise<boolean> {
  if (Platform.OS !== 'android') return false;
  try {
    return await PermissionsAndroid.check(audioPermission());
  } catch {
    return false;
  }
}

/** Ask to read audio files. Call from a tap, never from a background pass. */
export async function requestCallAccess(): Promise<boolean> {
  if (Platform.OS !== 'android') return false;
  try {
    const result = await PermissionsAndroid.request(audioPermission(), {
      title: 'Let Audaxity find your call recordings',
      message:
        'Audaxity reads only the audio your phone saves in its call recordings folder, to turn each call into notes and reminders.',
      buttonPositive: 'Allow',
      buttonNegative: 'Not now',
    });
    return result === PermissionsAndroid.RESULTS.GRANTED;
  } catch {
    return false;
  }
}

/**
 * "Call with Pulkit" from "Pulkit_20261222_103012.m4a" or "Call recording Pulkit
 * 2026-12-22 10-30.mp3". The dialers put the contact name or number first;
 * the dates and words around it are dropped.
 */
export function callTitle(fileName: string): string {
  const who = fileName
    .replace(/\.[a-z0-9]+$/i, '')
    .replace(/[_]+/g, ' ')
    .replace(/call\s*recording/gi, ' ')
    .replace(/\b(19|20)\d{2}[-_.]?\d{2}[-_.]?\d{2}\b/g, ' ')
    .replace(/\b\d{1,2}[-_.]\d{1,2}[-_.](19|20)\d{2}\b/g, ' ')
    .replace(/\b\d{1,2}[-_.:]\d{2}([-_.:]\d{2})?\b/g, ' ')
    .replace(/\b\d{6,}\b(?=\s*$)/g, ' ')
    .replace(/\s+/g, ' ')
    .replace(/^[\s\-.,@]+|[\s\-.,@]+$/g, '')
    .trim();
  return who ? `Call with ${who}` : 'Phone call';
}

let running: Promise<number> | null = null;

/** Import any new call recordings. Returns how many were sent. */
export function importNewCalls(api: AudaxityApi, tz: string): Promise<number> {
  if (running) return running;
  running = (async () => {
    if (!(await hasCallAccess())) return 0;
    const state = await readState();
    const seen = new Set(state.imported);
    const found = await findCallRecordings(state.since);
    let sent = 0;
    for (const call of found) {
      if (seen.has(call.id)) continue;
      if (call.durationMs > 0 && call.durationMs < MIN_CALL_MS) {
        state.imported.push(call.id);
        continue;
      }
      try {
        await importOne(api, tz, call);
      } catch {
        // Offline or the server is waking: stop here and try next time.
        break;
      }
      state.imported.push(call.id);
      state.since = Math.max(state.since, call.modifiedAt - 1000);
      sent += 1;
      await writeState(state);
    }
    await writeState(state);
    return sent;
  })().finally(() => {
    running = null;
  });
  return running;
}

async function importOne(api: AudaxityApi, tz: string, call: CallRecording): Promise<void> {
  const copied = await copyAudio(call.uri);
  await api.importRecording({
    uri: copied.uri,
    mimeType: copied.mimeType || call.mimeType,
    tz,
    endedAt: new Date(call.modifiedAt).toISOString(),
    title: callTitle(call.name),
    isCall: true,
  });
}
