/**
 * Sending the profile card to another app, as a picture of what is on screen.
 *
 * It is drawn from the very view the person is looking at, so nothing can be
 * on the picture that they did not see first.
 */

import { Directory, File, Paths } from 'expo-file-system';
import { Share } from 'react-native';

import { phone } from '@/../modules/phone-actions';

/** False on the web and on older installed builds. */
export const canSharePicture = Boolean(phone?.savePicture && phone.shareFile);

/** `id` is the view's `nativeID`; `words` is sent where a picture cannot be. */
export async function shareCard(id: string, words: string): Promise<void> {
  if (!phone || !canSharePicture) {
    await Share.share({ message: words });
    return;
  }
  const folder = new Directory(Paths.cache, 'shared-card');
  if (folder.exists) folder.delete();
  folder.create();
  const file = new File(folder, 'Audaxity card.png');
  await phone.savePicture(id, decodeURIComponent(file.uri.replace(/^file:\/\//, '')));
  if (!phone.shareFile(file.contentUri, 'image/png', 'My Audaxity card')) {
    throw new Error('No app on this phone can take a picture.');
  }
}
