import * as SecureStore from 'expo-secure-store';
import { File, Paths } from 'expo-file-system';

const KEY = 'deizzen_profile_photo';

/** Returns the saved photo path if the file is still on this phone. */
export async function loadProfilePhoto(): Promise<string | null> {
  try {
    const uri = await SecureStore.getItemAsync(KEY);
    if (!uri) return null;
    if (new File(uri).exists) return uri;
    await SecureStore.deleteItemAsync(KEY);
    return null;
  } catch {
    return null;
  }
}

/**
 * Copies the chosen photo into the app documents folder and remembers its
 * path. The picker cache can be cleared by the system; the documents folder
 * stays until the user signs out.
 */
export async function saveProfilePhoto(sourceUri: string): Promise<string> {
  const oldUri = await SecureStore.getItemAsync(KEY).catch(() => null);
  const dest = new File(Paths.document, `profile-photo-${Date.now()}.jpg`);
  try {
    await new File(sourceUri).copy(dest);
    await SecureStore.setItemAsync(KEY, dest.uri);
  } catch (err) {
    try {
      if (dest.exists) dest.delete();
    } catch {
      // nothing to clean
    }
    throw err;
  }
  if (oldUri && oldUri !== dest.uri) {
    try {
      const old = new File(oldUri);
      if (old.exists) old.delete();
    } catch {
      // old file is already gone
    }
  }
  return dest.uri;
}

/** Removes the saved photo from this phone. Used on sign-out. */
export async function clearProfilePhoto(): Promise<void> {
  try {
    const uri = await SecureStore.getItemAsync(KEY);
    if (uri) {
      const file = new File(uri);
      if (file.exists) file.delete();
    }
  } catch {
    // file is already gone
  }
  try {
    await SecureStore.deleteItemAsync(KEY);
  } catch {
    // key is already gone
  }
}
