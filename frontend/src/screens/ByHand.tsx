import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type ByHandItem, api } from "../api/client";
import { queries } from "../api/queries";
import { GROUPS, NOT_MOVED, byHandTitle, groupOf } from "../copy/byHand";
import { Notice } from "../ui/Notice";
import { OutsideLink } from "../ui/OutsideLink";
import { Page } from "../ui/Page";
import { SpotifyLogo } from "../ui/SpotifyLogo";
import { useAction } from "../ui/useAction";
import "./by-hand/by-hand.css";

export function ByHand() {
  const items = useQuery(queries.byHand);
  const move = useQuery(queries.move);

  const error = items.error ?? move.error;
  if (error) {
    return (
      <Page title="The list can’t be shown">
        <Notice>{error.message}</Notice>
      </Page>
    );
  }
  if (!items.data || !move.data) return null;

  const isCleanedUp = move.data.cleaned_up;
  const groups = GROUPS.map((group) => ({
    ...group,
    why: group.id === "song" && isCleanedUp ? NOT_MOVED : group.why,
    items: items.data.filter((item) => groupOf(item) === group.id),
  })).filter((group) => group.items.length > 0);

  return (
    <Page
      title={byHandTitle(items.data)}
      lead={
        groups.some(({ id }) => id !== "problem")
          ? "Each link opens a search on YouTube Music. Tick off what you have added, because Segue can’t see it."
          : undefined
      }
    >
      {groups.length > 0 && <SpotifyLogo />}
      {groups.map(({ id, title, why, items }) => (
        <section key={id} className="by-hand" aria-labelledby={id}>
          <h2 id={id}>{title}</h2>
          <p>{why}</p>
          <ul className="rows">
            {items.map((item) => (
              <Item key={item.id} item={item} />
            ))}
          </ul>
        </section>
      ))}
    </Page>
  );
}

function Item({ item }: { item: ByHandItem }) {
  const client = useQueryClient();
  const { problem, run } = useAction();

  const show = (shown: ByHandItem) => {
    client.setQueryData(queries.byHand.queryKey, (items) =>
      items?.map((one) => (one.id === item.id ? shown : one)),
    );
  };
  const tick = (done: boolean) => {
    run(async () => {
      await client.cancelQueries({ queryKey: queries.byHand.queryKey });
      show({ ...item, done }); // at once, and once more when it is saved
      try {
        show(await api.tickOff(item.id, done));
      } catch (refusal) {
        show(item);
        throw refusal;
      }
    });
  };

  return (
    <li className={item.done ? "done" : undefined}>
      <label>
        <input
          type="checkbox"
          checked={item.done}
          onChange={(event) => {
            tick(event.target.checked);
          }}
        />{" "}
        <bdi className="title">{item.name}</bdi>{" "}
        <span className="detail">
          {factsOf(item).map((fact) => (
            <bdi key={fact}>{fact}</bdi>
          ))}
        </span>
      </label>
      {item.url !== null && (
        <OutsideLink href={item.url}>
          Search <span className="unseen">for {item.name} on YouTube Music</span>
        </OutsideLink>
      )}
      {problem !== undefined && <Notice>{problem}</Notice>}
    </li>
  );
}

/** Most have one. A song that was not moved has its artist and the reason. */
function factsOf({ kind, detail }: ByHandItem): string[] {
  if (kind === "artist") return []; // "Followed artist", which the title of the group says
  return detail.split(" · ").filter(Boolean);
}
