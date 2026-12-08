// xnewsbot/genres.py のうち webhook が使う分。中身は scripts/build-genres.mjs が genres.toml から作る。
import data from "./genres.generated.json";

export const GENRE_KEYS: string[] = data.keys;
export const ENABLED_KEYS: string[] = data.enabled;
export const GENRE_LABELS: Record<string, string> = data.labels;
export const SELECTABLE_KEYS: string[] = data.selectable;
export const ALIASES: Record<string, string> = data.aliases;

export function isGenre(key: string): boolean {
  return Object.hasOwn(GENRE_LABELS, key);
}

export function genreLabel(key: string): string {
  return isGenre(key) ? GENRE_LABELS[key] : key;
}

export function canonicalGenre(key: string): string {
  return Object.hasOwn(ALIASES, key) ? ALIASES[key] : key;
}

export function resolveEnabledGenres(enabled: string[]): string[] {
  const chosen = new Set(enabled.map(canonicalGenre));
  return ENABLED_KEYS.filter((g) => chosen.has(g));
}
