import { Link } from "react-router";
import { OutsideLink } from "./OutsideLink";

export function Footer() {
  return (
    <footer>
      <Link to="/privacy">Privacy</Link>
      <OutsideLink href="https://www.youtube.com/t/terms">YouTube Terms of Service</OutsideLink>
      <span>Not affiliated with Spotify or YouTube.</span>
    </footer>
  );
}
