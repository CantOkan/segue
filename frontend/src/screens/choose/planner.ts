import { type Plan, type PlanRequest, api } from "../../api/client";

const EVERY = 300;

export interface Planner {
  /** Saves this choice, unless another one follows before its turn. */
  save: (choice: PlanRequest) => void;
  /** Whether the last choice is saved, once that is known. One that failed is sent once more. */
  settled: () => Promise<boolean>;
}

/** Saves every choice and tells what it means: one request at a time, and at most one every
 * 300 ms. In between only the last choice counts. */
export function newPlanner(
  onPlan: (plan: Plan, choice: PlanRequest) => void,
  /** Also called when the problem is over. */
  onProblem: (message: string | undefined) => void,
  /** Gets a promise that ends when everything is saved, or could not be. */
  onSave: (save: Promise<void>) => void = () => undefined,
): Planner {
  let last: PlanRequest | undefined;
  let answered: PlanRequest | undefined; // the choice that the server has answered to last
  let isSaved = true;
  let askedAt = -Infinity;
  let work: Promise<void> | undefined;

  async function ask(choice: PlanRequest) {
    askedAt = Date.now();
    try {
      const plan = await api.plan(choice);
      isSaved = true;
      if (choice !== last) return;
      onProblem(undefined);
      onPlan(plan, choice);
    } catch (error) {
      isSaved = false;
      if (choice === last) onProblem((error as Error).message);
    } finally {
      answered = choice;
    }
  }

  async function catchUp() {
    while (last !== undefined && last !== answered) {
      const wait = askedAt + EVERY - Date.now();
      if (wait > 0) await new Promise((resolve) => setTimeout(resolve, wait));
      await ask(last);
    }
    work = undefined;
  }

  function startWork() {
    if (work !== undefined || last === answered) return;
    work = catchUp();
    onSave(work);
  }

  return {
    save(choice) {
      last = choice;
      startWork();
    },
    async settled() {
      await work;
      if (isSaved) return true;
      onProblem(undefined);
      answered = undefined;
      startWork();
      await work;
      return isSaved;
    },
  };
}
