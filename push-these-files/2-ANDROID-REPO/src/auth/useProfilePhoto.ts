import { useCallback, useEffect, useRef, useState } from 'react';
import * as ImagePicker from 'expo-image-picker';
import { clearProfilePhoto, loadProfilePhoto, saveProfilePhoto } from './profilePhoto';

/**
 * Profile photo for this phone. It is saved in the app documents folder, so it
 * stays after the app restarts. Sign-out clears it.
 */
export function useProfilePhoto() {
  const [photoUri, setPhotoUri] = useState<string | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    loadProfilePhoto()
      .then((uri) => {
        if (mounted.current) setPhotoUri(uri);
      })
      .catch(() => {
        // no saved photo
      });
    return () => {
      mounted.current = false;
    };
  }, []);

  /** Opens the photo picker and saves the result. Returns an error text, or null. */
  const pickPhoto = useCallback(async (): Promise<string | null> => {
    try {
      const perm = await ImagePicker.requestMediaLibraryPermissionsAsync();
      if (!perm.granted) return 'Photo permission is needed to choose a photo.';
      const res = await ImagePicker.launchImageLibraryAsync({
        mediaTypes: ['images'],
        allowsEditing: true,
        aspect: [1, 1],
        quality: 0.8,
      });
      if (res.canceled || !res.assets[0]?.uri) return null;
      const saved = await saveProfilePhoto(res.assets[0].uri);
      if (mounted.current) setPhotoUri(saved);
      return null;
    } catch {
      return 'Could not save the photo. Try again.';
    }
  }, []);

  const clearPhoto = useCallback(async () => {
    if (mounted.current) setPhotoUri(null);
    await clearProfilePhoto();
  }, []);

  return { photoUri, pickPhoto, clearPhoto };
}
