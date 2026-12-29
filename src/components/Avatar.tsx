import React from 'react';
import { Image } from 'react-native';

const AVATAR = require('../../assets/avatar.jpg');

/** Sample profile photo (256x256 JPEG, about 9 KB). */
export function Avatar({ size }: { size: number }) {
  return (
    <Image
      source={AVATAR}
      style={{ width: size, height: size, borderRadius: size / 2, backgroundColor: '#0A2150' }}
      resizeMode="cover"
      accessibilityIgnoresInvertColors
      accessibilityLabel="Deizzen User avatar"
    />
  );
}
