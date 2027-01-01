import React from 'react';
import { Image } from 'react-native';

const AVATAR = require('../../assets/avatar.jpg');

/** Profile photo. Uses the chosen photo when present, else the default image. */
export function Avatar({ size, uri }: { size: number; uri?: string | null }) {
  return (
    <Image
      source={uri ? { uri } : AVATAR}
      style={{ width: size, height: size, borderRadius: size / 2, backgroundColor: '#0A2150' }}
      resizeMode="cover"
      accessibilityIgnoresInvertColors
      accessibilityLabel="Deizzen profile photo"
    />
  );
}
