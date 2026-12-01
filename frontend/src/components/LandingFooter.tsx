import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import iconUrl from "@/assets/brand/candihub-icon.png";
import logoUrl from "@/assets/brand/candihub-logo-dark.svg";
import { APP_NAME } from "@/components/Brand";
import { useAuth } from "@/lib/auth";
import { CONTACT_PHONES } from "@/lib/contact";

/**
 * The footer of the public pages: the landing page and the three legal pages. On the landing page the product
 * links are plain anchors to its sections; from a legal page they lead back to the landing page at that section.
 * It needs the landing styles (landing.css), which both pages load.
 */
export function LandingFooter({ onLanding = false }: { onLanding?: boolean }) {
  const { user } = useAuth();
  // "/" sends signed-in people to the dashboard, so they get the address that always shows the landing page
  const home = user ? "/welcome" : "/";
  const enter = user ? { to: "/dashboard", label: "Open dashboard" } : { to: "/login", label: "Sign in" };
  const section = (id: string, label: string): ReactNode =>
    onLanding ? <a href={`#${id}`}>{label}</a> : <Link to={`${home}#${id}`}>{label}</Link>;

  return (
    <footer className="lp-footer">
      <div className="lp-wrap">
        <div className="lp-footer-top">
          <div className="lp-footer-brand">
            {onLanding ? (
              <a href="#top" className="lp-brand" aria-label={`${APP_NAME}, back to the top`}>
                <img className="lp-brand-mark" src={iconUrl} alt="" width={28} height={28} />
                <img className="lp-brand-word" src={logoUrl} alt="" />
              </a>
            ) : (
              <Link to={home} className="lp-brand" aria-label={`${APP_NAME} home`}>
                <img className="lp-brand-mark" src={iconUrl} alt="" width={28} height={28} />
                <img className="lp-brand-word" src={logoUrl} alt="" />
              </Link>
            )}
            <p>
              {APP_NAME} reads each CV once, scores it against every open job with one fixed formula and shows the
              lines from the CV behind every number.
            </p>
            <p className="lp-footer-note">
              <i aria-hidden />
              Candidate data is confidential. Access is logged
            </p>
          </div>

          <nav aria-labelledby="lp-footer-product">
            <h2 id="lp-footer-product">Product</h2>
            <ul>
              <li>{section("how", "How it works")}</li>
              <li>{section("features", "Features")}</li>
              <li>{section("scoring", "Scoring")}</li>
            </ul>
          </nav>

          <nav aria-labelledby="lp-footer-legal">
            <h2 id="lp-footer-legal">Legal</h2>
            <ul>
              <li>
                <Link to="/privacy">Privacy policy</Link>
              </li>
              <li>
                <Link to="/terms">Terms and conditions</Link>
              </li>
              <li>
                <Link to="/cookies">Cookie policy</Link>
              </li>
            </ul>
          </nav>

          <nav aria-labelledby="lp-footer-account">
            <h2 id="lp-footer-account">Account</h2>
            <ul>
              <li>
                <Link to={enter.to}>{enter.label}</Link>
              </li>
            </ul>
          </nav>

          <div>
            <h2>Contact</h2>
            <ul className="lp-footer-phones">
              {CONTACT_PHONES.map((p) => (
                <li key={p.href}>
                  <a href={p.href} className="lp-mono">
                    {p.shown}
                  </a>
                  <span>{p.kind}</span>
                </li>
              ))}
            </ul>
          </div>
        </div>

        <div className="lp-footer-bottom">
          <p>
            © {new Date().getFullYear()} {APP_NAME}
          </p>
          <p>
            Essential cookies only, no tracking. <Link to="/cookies">How we use cookies</Link>
          </p>
        </div>
      </div>
    </footer>
  );
}
