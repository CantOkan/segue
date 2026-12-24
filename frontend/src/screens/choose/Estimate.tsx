import { useRef } from "react";
import type { DailyLimits, Plan } from "../../api/client";
import { additions, firstSentence, lengthOf } from "../../copy/move";
import { Button } from "../../ui/Button";
import { Notice } from "../../ui/Notice";
import { useSettled } from "../../ui/useSettled";
import { useBarHeight } from "./useBarHeight";

interface Props {
  plan: Plan | undefined;
  limits: DailyLimits | undefined;
  /** Why it is not possible to go on with this choice. */
  missing: string | undefined;
  problem: string | undefined;
  /** What the button says. */
  next: string;
  /** Whether the button was clicked, and the last change is still on its way. */
  isSaving: boolean;
  onNext: () => void;
}

const SAVING = "Saving your choice";

/** What the choice means. It stays at the bottom of the window while the lists scroll by. */
export function Estimate({ plan, limits, missing, problem, next, isSaving, onNext }: Props) {
  const [length, why] = plan && limits ? firstSentence(lengthOf(plan, limits)) : ["", ""];
  const amounts = plan ? additions(plan) : "";
  const spoken = useSettled(missing ?? `${length} ${amounts}`.trim());
  const bar = useRef<HTMLElement>(null);
  useBarHeight(bar);
  const isPlan = problem === undefined && missing === undefined;
  return (
    <>
      <div className="unseen" role="status">
        {isSaving ? SAVING : spoken}
      </div>
      {isPlan && why !== "" && <p className="why above">{why}</p>}
      <section className="estimate" aria-label="What this choice means" ref={bar}>
        <div>
          {problem !== undefined ? (
            <Notice>{problem}</Notice>
          ) : missing !== undefined ? (
            <p>{missing}</p>
          ) : (
            <p>
              <strong>{length}</strong> <span>{amounts}</span> <span className="why">{why}</span>
            </p>
          )}
        </div>
        <Button kind="main" disabled={missing !== undefined} isWaiting={isSaving} onClick={onNext}>
          {isSaving ? SAVING : next}
        </Button>
      </section>
    </>
  );
}
