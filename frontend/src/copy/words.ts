// The interface is in English, so numbers and lists are too, whatever language the browser has.

const numbers = new Intl.NumberFormat("en");
const lists = new Intl.ListFormat("en-GB", { type: "conjunction" });

export function number(n: number): string {
  return numbers.format(n);
}

/** "1 song", "1,000 songs" */
export function count(n: number, one: string, many = `${one}s`): string {
  return `${number(n)} ${n === 1 ? one : many}`;
}

/** "a, b and c" */
export function list(parts: string[]): string {
  return lists.format(parts);
}
