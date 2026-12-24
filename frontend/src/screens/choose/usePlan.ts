import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import type { Plan, PlanRequest } from "../../api/client";
import { saveFirst } from "../../api/saving";
import { newPlanner } from "./planner";

/** Saves every choice, and keeps the newest plan until the next one is there. */
export function usePlan(choice: PlanRequest) {
  const client = useQueryClient();
  const [plan, setPlan] = useState<Plan>();
  const [problem, setProblem] = useState<string>();
  const [planner] = useState(() =>
    newPlanner(
      (next, { lists }) => {
        if (lists.length > 0) setPlan(next); // "already done" is no answer to an empty choice
      },
      setProblem,
      (save) => {
        saveFirst(client, save);
      },
    ),
  );

  useEffect(() => {
    planner.save(choice);
  }, [planner, choice]);

  return { plan, problem, settled: planner.settled };
}
