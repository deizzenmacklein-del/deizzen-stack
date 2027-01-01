import { useColorScheme } from 'react-native';

export const SP = { xs: 4, sm: 8, md: 16, lg: 24, xl: 32, xxl: 48 };
export const R = { xs: 8, sm: 12, md: 16, lg: 20, xl: 28, pill: 999 };
export const SH = {
  sm: { shadowColor: '#000', shadowOffset: { width: 0, height: 2 }, shadowOpacity: 0.16, shadowRadius: 8, elevation: 3 },
  md: { shadowColor: '#000', shadowOffset: { width: 0, height: 8 }, shadowOpacity: 0.24, shadowRadius: 18, elevation: 6 },
  lg: { shadowColor: '#000', shadowOffset: { width: 0, height: 16 }, shadowOpacity: 0.32, shadowRadius: 30, elevation: 10 },
};

export const F = {
  r: 'Poppins_400Regular',
  m: 'Poppins_500Medium',
  s: 'Poppins_600SemiBold',
  b: 'Poppins_700Bold',
};

export const AURORA = ['#FF765F', '#FFAD72', '#FFE0B8'] as const;

export type Palette = {
  bgDeep: string; bgSurface: string; bgElevated: string;
  primary: string; electric: string; cyan: string;
  white: string; text: string; textDim: string; textMute: string;
  green: string; gold: string; red: string; blue: string;
  coral: string; magenta: string; violet: string; amber: string; lime: string;
  cardFill: readonly [string, string, string];
  cardBorder: readonly [string, string, string];
  isDark: boolean;
};

export const PaletteDark: Palette = {
  bgDeep: '#09080D',
  bgSurface: '#111016',
  bgElevated: '#19171F',
  primary: '#FF765F',
  electric: '#FF9070',
  cyan: '#FFB36F',
  white: '#FBF7F3',
  text: '#EAE3DE',
  textDim: '#AAA19C',
  textMute: '#756D6C',
  green: '#78D7A1',
  gold: '#FFB36F',
  red: '#FF6F68',
  blue: '#9EAAA9',
  coral: '#FF765F',
  magenta: '#FF9070',
  violet: '#C5A89B',
  amber: '#FFB36F',
  lime: '#B6C58B',
  cardFill: ['#1C1921', '#15131A', '#111016'] as const,
  cardBorder: ['#393239', '#28242C', '#1B181F'] as const,
  isDark: true,
};

export const PaletteLight: Palette = {
  bgDeep: '#F6F3F0',
  bgSurface: '#FFFFFF',
  bgElevated: '#EEE9E4',
  primary: '#D95848',
  electric: '#C96550',
  cyan: '#B9784A',
  white: '#201B1A',
  text: '#2C2522',
  textDim: '#6E6560',
  textMute: '#9A918B',
  green: '#2E9761',
  gold: '#B9784A',
  red: '#C9413C',
  blue: '#697D80',
  coral: '#D95848',
  magenta: '#C96550',
  violet: '#8E756B',
  amber: '#B9784A',
  lime: '#66835A',
  cardFill: ['#FFFFFF', '#FAF8F6', '#F1ECE8'] as const,
  cardBorder: ['#E3DCD6', '#EEE8E2', '#F5F1EE'] as const,
  isDark: false,
};

export const C = {
  bgDeep: PaletteDark.bgDeep,
  bgSurface: PaletteDark.bgSurface,
  bgElevated: PaletteDark.bgElevated,
  primary: PaletteDark.primary,
  electric: PaletteDark.electric,
  white: PaletteDark.white,
  textDim: PaletteDark.textDim,
  textMute: PaletteDark.textMute,
  cyan: PaletteDark.cyan,
  green: PaletteDark.green,
  gold: PaletteDark.gold,
  red: PaletteDark.red,
  cardFill: PaletteDark.cardFill,
  cardBorder: PaletteDark.cardBorder,
};

export function useTheme(): Palette {
  return useColorScheme() === 'light' ? PaletteLight : PaletteDark;
}

export function useIsDark(): boolean {
  return useColorScheme() !== 'light';
}
