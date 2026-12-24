import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Plan, PlanRequest } from "../../api/client";
import { aPlan, fakeApi, refuse } from "../../test/fakeApi";
import { newPlanner } from "./planner";

const choice = (...ids: number[]): PlanRequest => ({
  lists: ids.map((id) => ({ id, mode: "new" })),
  first: [],
  country: null,
});

/** A server that takes so many milliseconds, and notes when it was asked and how often at once. */
function start(takes = 0, answer: (request: PlanRequest) => unknown = () => aPlan()) {
  const sent: { ids: number[]; at: number }[] = [];
  let running = 0;
  let mostAtOnce = 0;
  fakeApi({
    "POST /plan": async (request: PlanRequest) => {
      sent.push({ ids: request.lists.map((one) => one.id), at: Date.now() });
      running += 1;
      mostAtOnce = Math.max(mostAtOnce, running);
      await new Promise((resolve) => setTimeout(resolve, takes));
      running -= 1;
      return answer(request);
    },
  });
  const plans: Plan[] = [];
  const problems: (string | undefined)[] = [];
  const planner = newPlanner(
    (plan) => plans.push(plan),
    (problem) => problems.push(problem),
  );
  return { planner, sent, plans, problems, mostAtOnce: () => mostAtOnce };
}

beforeEach(() => {
  vi.useFakeTimers({ now: 0 });
});
afterEach(() => {
  vi.useRealTimers();
});

test("the first choice is sent at once, and later ones at most every 300 ms", async () => {
  const { planner, sent } = start();
  for (let id = 1; id <= 10; id += 1) {
    planner.save(choice(id));
    await vi.advanceTimersByTimeAsync(100);
  }
  await vi.runAllTimersAsync();
  // The one that was the last when its turn came.
  expect(sent.map((one) => one.ids[0])).toEqual([1, 3, 6, 9, 10]);
  expect(sent.map((one) => one.at)).toEqual([0, 300, 600, 900, 1200]);
});

test("one request at a time, and the last choice wins", async () => {
  const { planner, sent, mostAtOnce, plans } = start(1000, (request) =>
    aPlan({ songs: request.lists[0]?.id }),
  );
  planner.save(choice(1));
  await vi.advanceTimersByTimeAsync(10);
  planner.save(choice(2));
  planner.save(choice(3));
  await vi.runAllTimersAsync();
  expect(sent.map((one) => one.ids[0])).toEqual([1, 3]);
  expect(mostAtOnce()).toBe(1);
  // The answer for a choice that is over is not shown.
  expect(plans.map((plan) => plan.songs)).toEqual([3]);
});

test("settled waits for the last choice", async () => {
  const { planner, sent } = start(200);
  planner.save(choice(1));
  await vi.advanceTimersByTimeAsync(10);
  planner.save(choice(2));
  let result: boolean | undefined;
  void planner.settled().then((isSaved) => (result = isSaved));
  await vi.advanceTimersByTimeAsync(400);
  expect(result).toBeUndefined();
  await vi.advanceTimersByTimeAsync(100);
  expect(result).toBe(true);
  expect(sent.map((one) => one.ids[0])).toEqual([1, 2]);
  await expect(planner.settled()).resolves.toBe(true);
  expect(sent).toHaveLength(2);
});

test("a choice that could not be saved is sent once more before going on", async () => {
  let isBroken = true;
  const { planner, sent, problems, plans } = start(0, () =>
    isBroken ? refuse(503, "YouTube is busy.") : aPlan(),
  );
  planner.save(choice(1));
  await vi.runAllTimersAsync();
  expect(problems).toEqual(["YouTube is busy."]);
  const refused = planner.settled();
  await vi.runAllTimersAsync();
  await expect(refused).resolves.toBe(false);
  isBroken = false;
  const taken = planner.settled();
  await vi.runAllTimersAsync();
  await expect(taken).resolves.toBe(true);
  expect(sent.map((one) => one.ids[0])).toEqual([1, 1, 1]);
  expect(problems.at(-1)).toBeUndefined();
  expect(plans).toHaveLength(1);
});

test("the same choice is not sent twice", async () => {
  const { planner, sent } = start();
  const same = choice(1);
  planner.save(same);
  planner.save(same);
  await vi.runAllTimersAsync();
  planner.save(same);
  await vi.runAllTimersAsync();
  expect(sent).toHaveLength(1);
  planner.save(choice(2));
  await vi.runAllTimersAsync();
  expect(sent.map((one) => one.ids[0])).toEqual([1, 2]);
});
