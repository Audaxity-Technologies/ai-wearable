/**
 * A file inside a form, the way this app's `fetch` accepts it.
 *
 * Expo replaces React Native's `fetch`, and its version refuses the usual
 * `{ uri, name, type }`: it throws before anything is sent, which read as
 * "can't reach the server" (found 2026-12-31; no voice had ever arrived). It
 * takes anything that has `bytes`, so that is what this is.
 */
export interface FilePart {
  name: string;
  type: string;
  bytes: () => Promise<Uint8Array>;
}

export function filePart(bytes: Uint8Array, name: string, type: string): FilePart {
  return { name, type, bytes: async () => bytes };
}
