// Addresses on YouTube that the user can open. Segue itself never opens them.

export const videoAddress = (id: string) => `https://www.youtube.com/watch?v=${id}`;

export const YOUTUBE_MUSIC = "https://music.youtube.com/";

export const searchAddress = (words: string) =>
  `https://music.youtube.com/search?q=${encodeURIComponent(words)}`;
