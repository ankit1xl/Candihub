import { useEffect } from "react";
import { Link } from "react-router-dom";
import iconUrl from "@/assets/brand/candihub-icon.png";
import logoUrl from "@/assets/brand/candihub-logo-dark.svg";
import { APP_NAME } from "@/components/Brand";
import { LandingFooter } from "@/components/LandingFooter";
import { useAuth } from "@/lib/auth";
import { LEGAL_DOCS, LEGAL_ORDER, LEGAL_UPDATED, type LegalDoc } from "@/lib/legalContent";
import "@/landing.css";

/*
 * The privacy policy, the terms and conditions and the cookie policy: one page that shows the document it is
 * given. Open to everyone. A dark title block with the way to the other two documents, then the text on paper
 * with its contents list beside it. The wording lives in lib/legalContent.tsx.
 */
export default function LegalPage({ doc }: { doc: LegalDoc }) {
  const { user } = useAuth();
  const page = LEGAL_DOCS[doc];
  // "/" sends signed-in people to the dashboard, so they get the address that always shows the landing page
  const home = user ? "/welcome" : "/";
  const enter = user ? { to: "/dashboard", label: "Open dashboard" } : { to: "/login", label: "Sign in" };

  useEffect(() => {
    const before = document.title;
    document.title = `${page.title} · ${APP_NAME}`;
    return () => {
      document.title = before;
    };
  }, [page.title]);

  // A new document starts at its top, or at the section the address names
  useEffect(() => {
    const target = window.location.hash ? document.getElementById(window.location.hash.slice(1)) : null;
    if (target) target.scrollIntoView({ behavior: "instant" });
    else window.scrollTo({ top: 0, behavior: "instant" });
  }, [doc]);

  return (
    <div className="lp-root">
      <header className="lp-nav" data-solid>
        <div className="lp-wrap lp-nav-in" data-plain>
          <Link to={home} className="lp-brand" aria-label={`${APP_NAME} home`}>
            <img className="lp-brand-mark" src={iconUrl} alt="" width={28} height={28} />
            <img className="lp-brand-word" src={logoUrl} alt="" />
          </Link>
          <Link to={enter.to} className="lp-btn" data-size="sm">
            {enter.label}
          </Link>
        </div>
      </header>

      <main>
        <div className="lp-legal-head">
          <div className="lp-wrap">
            <p className="lp-legal-kicker">Legal</p>
            <h1 className="lp-legal-title">{page.title}</h1>
            <p className="lp-legal-meta">{page.lede}</p>
            <p className="lp-legal-date lp-mono">Last updated {LEGAL_UPDATED}</p>
            <nav className="lp-legal-tabs" aria-label="Legal documents">
              {LEGAL_ORDER.map((key) => (
                <Link key={key} to={LEGAL_DOCS[key].path} aria-current={key === doc ? "page" : undefined}>
                  {LEGAL_DOCS[key].title}
                </Link>
              ))}
            </nav>
          </div>
        </div>

        <div className="lp-legal-body">
          <div className="lp-wrap lp-legal-grid">
            <nav className="lp-legal-toc" aria-labelledby="lp-legal-toc">
              <h2 id="lp-legal-toc">On this page</h2>
              <ol>
                {page.sections.map((s) => (
                  <li key={s.id}>
                    <a href={`#${s.id}`}>{s.title}</a>
                  </li>
                ))}
              </ol>
            </nav>

            <article className="lp-legal-doc">
              <div className="lp-legal-short">
                <h2>In short</h2>
                <ul>
                  {page.short.map((line, i) => (
                    <li key={i}>{line}</li>
                  ))}
                </ul>
              </div>
              {page.sections.map((s) => (
                <section key={s.id} id={s.id}>
                  <h2>{s.title}</h2>
                  {s.body}
                </section>
              ))}
            </article>
          </div>
        </div>
      </main>

      <LandingFooter />
    </div>
  );
}
