import type { DailyLimits, Plan } from "../../api/client";
import { additions, firstSentence, lengthOf } from "../../copy/move";
import { Button } from "../../ui/Button";
import { Notice } from "../../ui/Notice";
import { useSpoken } from "../../ui/useSpoken";

interface Props {
  plan: Plan | undefined;
  limits: DailyLimits | undefined;
  /** Why it is not possible to go on with this choice. */
  missing: string | undefined;
  problem: string | undefined;
  /** What the button says. */
  next: string;
  onNext: () => void;
}

/** What the choice means. It stays at the bottom of the window while the lists scroll by. */
export function Estimate({ plan, limits, missing, problem, next, onNext }: Props) {
  const [length, why] = plan && limits ? firstSentence(lengthOf(plan, limits)) : ["", ""];
  const amounts = plan ? additions(plan) : "";
  const spoken = useSpoken(missing ?? `${length} ${amounts}`.trim());
  return (
    <>
      <div className="unseen" role="status">
        {spoken}
      </div>
      <section className="estimate" aria-label="What this choice means">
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
        <Button kind="main" disabled={missing !== undefined} onClick={onNext}>
          {next}
        </Button>
      </section>
    </>
  );
}
