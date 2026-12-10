/* featureos:page-performance@1.2.0 */
import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { APP_NAME } from "@/components/Brand";
import { CONTACT_PHONES } from "@/lib/contact";

/*
 * The wording of the privacy policy, the terms and conditions and the cookie policy (shown by pages/LegalPage.tsx).
 *
 * Every factual statement here describes what the code does today (page speed: backend/app/api/performance.py): the two cookies (backend/app/security.py,
 * backend/app/api/pipeline.py), the browser storage keys (lib/display.ts), what is sent to the AI service
 * (backend/app/ai, backend/app/processing), what the Gmail connection reads (backend/app/mail), what is logged
 * (audit_logs, rate_limit_hits) and how long things are kept (retention, exports, sign-in codes). When that
 * behaviour changes, change the text here and LEGAL_UPDATED with it.
 *
 * These are drafts written from the product, not legal advice: have them reviewed before relying on them.
 */

/**
 * The organisation that runs this site. Fill these in before going live. While a value is missing, the text falls
 * back to neutral wording and any line that needs it is left out, so nothing on the page reads as a blank.
 */
export const LEGAL_OPERATOR: { name: string | null; address: string | null; email: string | null; law: string | null } = {
  name: null, // the legal name, for example "Example Ltd"
  address: null, // the registered address, on one line
  email: null, // where privacy and legal questions go
  law: null, // the law that governs the terms, for example "England and Wales"
};

export const LEGAL_UPDATED = "8 December 2026";

export type LegalDoc = "privacy" | "terms" | "cookies";
export const LEGAL_ORDER: LegalDoc[] = ["privacy", "terms", "cookies"];

interface LegalSection {
  id: string;
  title: string;
  body: ReactNode;
}
interface LegalPageContent {
  path: string;
  title: string;
  lede: string;
  short: ReactNode[];
  sections: LegalSection[];
}

const OP = LEGAL_OPERATOR;
const WHO = OP.name ?? "the organisation that runs this site";

function Table({ head, rows }: { head: string[]; rows: ReactNode[][] }) {
  return (
    <div className="lp-legal-table">
      <table>
        <thead>
          <tr>
            {head.map((h) => (
              <th key={h} scope="col">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {row.map((cell, j) => (
                <td key={j}>{cell}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** How to reach the operator; the same wording closes all three documents. */
const contact: ReactNode = (
  <>
    {OP.email ? (
      <p>
        Write to <a href={`mailto:${OP.email}`}>{OP.email}</a>.
      </p>
    ) : (
      <p>
        If you have an account, ask the person who gave it to you: your company's developer, or the super admin of
        this site. If you sent a CV, contact the organisation you applied to.
      </p>
    )}
    {CONTACT_PHONES.length > 0 && (
      <>
        <p>You can also call:</p>
        <ul>
          {CONTACT_PHONES.map((p) => (
            <li key={p.href}>
              <a href={p.href}>{p.shown}</a> ({p.kind.toLowerCase()})
            </li>
          ))}
        </ul>
      </>
    )}
    {OP.name && (
      <p>
        {OP.name}
        {OP.address ? `, ${OP.address}` : ""}
      </p>
    )}
  </>
);

const privacy: LegalPageContent = {
  path: "/privacy",
  title: "Privacy policy",
  lede: `What ${APP_NAME} holds about the people who use it and the people whose CVs are in it, where that data goes and how long it stays.`,
  short: [
    <>
      {APP_NAME} holds CVs and the details in them so that recruiters can compare candidates with open jobs.
    </>,
    <>
      The text of each CV is sent once to an AI service to be turned into structured data. <mark>Scoring and ranking do not use AI</mark>,
      and the software never rejects anyone on its own.
    </>,
    <>
      There is no advertising, no marketing analytics and no selling of data. {APP_NAME} measures how fast its own pages
      open, without names, e-mail addresses or IP addresses, to find and fix slow pages.
    </>,
    <>Who opens, downloads or exports candidate data is recorded in an audit log.</>,
  ],
  sections: [
    {
      id: "who",
      title: "Who is responsible",
      body: (
        <>
          <p>
            This site is run by {WHO} ("we", "us"). We decide which CVs are loaded into {APP_NAME}, who gets an account
            and how long data is kept, and we are responsible for the personal data described here.
          </p>
          <p>This policy covers two groups of people:</p>
          <ul>
            <li>
              <strong>Candidates</strong>: people whose CV was uploaded by a recruiter or e-mailed to the HR inbox
              connected to this site.
            </li>
            <li>
              <strong>Account holders</strong>: recruiters and other staff who sign in.
            </li>
          </ul>
        </>
      ),
    },
    {
      id: "candidates",
      title: "What we hold about candidates",
      body: (
        <>
          <ul>
            <li>The CV file as it was received, and the text extracted from it.</li>
            <li>
              A structured profile built from that text: name, e-mail address, phone number, location, job titles,
              work experience, skills, projects, education and certificates.
            </li>
            <li>
              Numeric representations ("embeddings") of the sections of the CV, used to compare it with a job. They
              are made from text with names, e-mail addresses, phone numbers, links and company names left out.
            </li>
            <li>Scores against open jobs, the CV lines each score is based on, and shortlists made by recruiters.</li>
            <li>Where the CV came from (an upload or an e-mail) and who uploaded it.</li>
          </ul>
          <h3>CVs that arrive by e-mail</h3>
          <p>
            If an HR Gmail inbox is connected, {APP_NAME} checks it every 2 minutes and looks only at messages that
            carry a PDF, Word or e-mail file. It never changes, moves or deletes messages in the inbox. For those messages it stores the sender's name
            and address, the subject, the time received and details of each attachment. The body of the e-mail is
            not stored.
          </p>
          <p>
            A recruiter can also ask {APP_NAME} to check a number of older messages, received before the inbox was
            connected. Those are read in the same way, and each message is only ever read once.
          </p>
          <p>
            Attachments that are CVs are imported. For messages that turn out not to contain a CV, the sender and
            subject are removed after 90 days.
          </p>
          <h3>Rejection e-mails</h3>
          <p>
            If a recruiter switches rejection e-mails on, a candidate whose CV scored low for the role they applied
            for gets one short e-mail, a set number of days after their CV arrived. It is sent from the inbox that
            received the CV to the address the CV came from, and says that they were not selected for that role.
            {APP_NAME} records when it was sent, to which address and for which role, so nobody gets it twice.
            Shortlisted candidates do not get one, and a recruiter can stop any of them before it is sent.
          </p>
        </>
      ),
    },
    {
      id: "accounts",
      title: "What we hold about account holders",
      body: (
        <>
          <ul>
            <li>Your name, e-mail address, role, and when your account was created and last signed in.</li>
            <li>Your password, stored only as a one-way hash (bcrypt). Nobody can read it back.</li>
            <li>
              If you sign in with an e-mail code: a hash of the code for up to 10 minutes. It is deleted when used or
              expired. After a sign-in with a code you get an e-mail that states the time and the IP address used.
            </li>
            <li>
              Sign-in attempts with the IP address they came from, kept for 24 hours to slow down password guessing.
            </li>
            <li>
              An audit log of what you do: signing in, viewing, changing, downloading, exporting and deleting
              records, and changes to settings. Sign-ins, views, uploads, downloads and exports are stored with your
              IP address.
            </li>
          </ul>
          <h3>Page speed measurements</h3>
          <p>
            When a company member opens a page, the browser reports how long it took: the page's address with every
            record number removed (for example <code>/candidates/:id</code>), load and server times, how many requests
            the page made and whether any failed, the browser family and the device type. Each person is counted with a
            code that changes every day and cannot be turned back into who they are. No name, e-mail address, IP
            address, search text or candidate data is stored with a measurement. Only the super admin sees them, to
            find slow pages and fix them.
          </p>
          <p>
            Your display choices and recent searches are kept in your own browser, not on the server. See the{" "}
            <Link to="/cookies">cookie policy</Link>.
          </p>
        </>
      ),
    },
    {
      id: "use",
      title: "What the data is used for",
      body: (
        <>
          <ul>
            <li>To read each CV and compare it with the jobs that are open.</li>
            <li>To show recruiters a ranked list with the evidence for each score, and to let them search.</li>
            <li>To keep accounts secure and to keep a record of who accessed candidate data.</li>
            <li>To find pages that open slowly and alert the people who fix them.</li>
            <li>To send the e-mails the service needs: sign-in codes, sign-in notices and "export ready" messages.</li>
            <li>When a recruiter has switched them on: to tell candidates who were not selected for a role.</li>
          </ul>
          <h3>Scores are an aid, not a decision</h3>
          <p>
            A score is worked out by one fixed formula that is the same for every candidate and every job. No AI is
            involved at that step. {APP_NAME} does not reject, shortlist or contact anyone by
            itself: people do that.
          </p>
        </>
      ),
    },
    {
      id: "sharing",
      title: "Who receives data",
      body: (
        <>
          <p>We do not sell personal data and do not share it for advertising. It goes to these services only:</p>
          <Table
            head={["Service", "What it receives", "Why"]}
            rows={[
              [
                "AI service",
                <>
                  The full text of each CV, including contact details. Images of the pages, when a scanned CV has to
                  be read by the AI service. The text of job descriptions. For summaries and embeddings, text with names and contact
                  details left out.
                </>,
                "To turn a CV or a job description into structured data, once per document",
              ],
              ["Google (Gmail)", "Messages are read from the company's connected HR inboxes. When rejection e-mails are on: the candidate's name, address and the role, in the rejection e-mail sent from that inbox.", "To import CVs that arrive by e-mail, and to send rejection e-mails"],
              ["E-mail delivery", "The account holder's e-mail address and the message", "To send sign-in codes and notices"],
              ["Hosting", "Everything stored by the site", "To run the database and keep the files"],
            ]}
          />
          <p>
            The AI service is OpenAI unless the super admin has pointed {APP_NAME} at another compatible provider in
            Settings. The e-mail delivery service is the mail server the super admin has set up. These providers may
            process data in other countries. Each company that uses {APP_NAME} decides why its candidates' data is
            processed; the platform only stores and processes it for that company.
          </p>
        </>
      ),
    },
    {
      id: "keeping",
      title: "How long data is kept",
      body: (
        <>
          <Table
            head={["Data", "Kept for"]}
            rows={[
              [
                "Candidate profiles and CV files",
                <>
                  Until a recruiter deletes them, or until the retention period ends if the super admin has switched
                  retention on. The period can be set from 30 days to 10 years of inactivity.
                </>,
              ],
              ["E-mail details for messages without a CV", "90 days, then the sender and subject are removed"],
              ["Exports prepared in the background", "24 hours, then deleted"],
              ["Sign-in codes", "10 minutes at most"],
              ["Sign-in attempts used for rate limiting", "24 hours"],
              ["Accounts", "Until the company's developer or the super admin deactivates them, or the company is deleted"],
              ["A company's data", "Until the company deletes it, or the super admin deletes the company; then all of it is erased"],
              ["Page speed measurements", "90 days, then deleted"],
              ["Slow-page incidents and the alerts about them", "400 days, then deleted"],
              ["Audit log", "Not deleted automatically"],
            ]}
          />
          <p>
            Deleting a candidate removes the profile, the CV files, the extracted text, the embeddings, the scores,
            the shortlist entries and the record of any rejection e-mail. A record that a deletion happened stays in the audit log, and the identifier
            of the original e-mail is kept so the same message is not imported again.
          </p>
        </>
      ),
    },
    {
      id: "security",
      title: "How data is protected",
      body: (
        <>
          <ul>
            <li>Access needs an account, created by the company's developer or by the super admin.</li>
            <li>
              Each company's data is kept apart from every other company's, by the database itself, not only by the
              application. People see only their own company's candidates, CVs and jobs. The super admin, who runs
              the platform, sees totals for each company but never its candidates or CVs.
            </li>
            <li>Roles limit what each person can see and change inside their company. Employees cannot change data or download CV files.</li>
            <li>Passwords are hashed, and repeated failed sign-ins are slowed down.</li>
            <li>
              The credentials the site stores (the AI key, the mail password and the Gmail tokens) are encrypted.
            </li>
            <li>The session cookie cannot be read by scripts and is sent only over HTTPS.</li>
            <li>Access to candidate data is written to the audit log.</li>
          </ul>
          <p>CV files and the database are kept on the server that hosts this site. Encryption of that storage depends on the hosting.</p>
        </>
      ),
    },
    {
      id: "rights",
      title: "Your choices and rights",
      body: (
        <>
          <p>
            Depending on the law that applies to you, you may have the right to see the data held about you, to have
            it corrected or deleted, to object to its use or to receive a copy. You may also have the right to
            complain to your data protection authority.
          </p>
          <p>
            Recruiters can correct or delete a candidate's record in {APP_NAME}, so a request can be acted on
            directly. To make one, use the contact below.
          </p>
        </>
      ),
    },
    {
      id: "changes",
      title: "Changes to this policy",
      body: <p>When what the site does with data changes, this page is updated and the date at the top changes with it.</p>,
    },
    { id: "contact", title: "Contact", body: contact },
  ],
};

const terms: LegalPageContent = {
  path: "/terms",
  title: "Terms and conditions",
  lede: `The rules for using ${APP_NAME}: who may use it, what you are responsible for and what the scores do and do not mean.`,
  short: [
    <>Accounts are given by your company's developer or the super admin and are personal. Keep your sign-in details to yourself.</>,
    <>
      Candidate data is confidential. Use it <mark>only for recruitment</mark>, and only as your role allows.
    </>,
    <>A score helps you compare candidates. The decision about a person is yours.</>,
    <>What you do with candidate data is recorded.</>,
  ],
  sections: [
    {
      id: "about",
      title: "About these terms",
      body: (
        <>
          <p>
            {APP_NAME} is software for reading CVs, scoring them against open jobs and ranking candidates. This site
            is run by {WHO}. By signing in you agree to these terms. If you do not agree, do not use the site.
          </p>
          <p>
            How personal data is handled is described in the <Link to="/privacy">privacy policy</Link>.
          </p>
        </>
      ),
    },
    {
      id: "accounts",
      title: "Your account",
      body: (
        <ul>
          <li>You cannot sign up yourself. Your company's developer, or the super admin of this site, creates accounts and sets each person's role. An account belongs to one company.</li>
          <li>Your account is for you alone. Do not share your password or sign-in codes.</li>
          <li>Choose a password of at least 10 characters that you do not use anywhere else.</li>
          <li>Tell your company's developer at once if you think someone else has used your account.</li>
          <li>Your company's developer and the super admin can change your role, reset your password or deactivate your account at any time.</li>
        </ul>
      ),
    },
    {
      id: "roles",
      title: "Roles",
      body: (
        <Table
          head={["Role", "May"]}
          rows={[
            ["Employee", "Read their company's candidates, jobs and scores. Cannot change data or download CV files."],
            ["Recruiter", "Upload CVs, create and edit jobs, shortlist, edit, merge and delete candidates, download CV files and export lists, in their company."],
            ["Developer", "Everything a recruiter may do, and manage their company's accounts, Gmail inboxes, rejection e-mails and audit log."],
            ["Super admin", "Create and manage companies and their accounts, and the platform's settings. Sees each company's totals, never its candidates or CVs. There is one per site."],
          ]}
        />
      ),
    },
    {
      id: "use",
      title: "Acceptable use",
      body: (
        <>
          <p>You agree to:</p>
          <ul>
            <li>Use candidate data only to recruit for the organisation you work for.</li>
            <li>Upload only CVs and job descriptions that you are allowed to process.</li>
            <li>Keep exported files as safe as the data on the site, and delete them when they are no longer needed.</li>
          </ul>
          <p>You agree not to:</p>
          <ul>
            <li>Access records or functions your role does not include, or try to get around the limits on requests.</li>
            <li>Upload files that are harmful, or that you know to be unlawful.</li>
            <li>Copy candidate data out of the site for any purpose other than recruitment.</li>
            <li>Interfere with the site or try to read data that belongs to other installations or services.</li>
          </ul>
        </>
      ),
    },
    {
      id: "candidate-data",
      title: "Candidate data",
      body: (
        <>
          <p>
            CVs contain personal data. The organisation that uses {APP_NAME} is responsible for having a lawful
            reason to hold each CV, for telling candidates how their data is used and for answering their requests.
          </p>
          <p>
            Opening a candidate, downloading a CV, exporting a list and deleting a record are written to the audit
            log together with your account.
          </p>
        </>
      ),
    },
    {
      id: "scores",
      title: "Scores and AI",
      body: (
        <>
          <p>
            An AI service reads each CV and each job description once and turns it into structured data. That step
            can make mistakes: a skill can be missed or a date misread. Each score therefore shows the lines of the
            CV it is based on, so that you can check it.
          </p>
          <p>
            Scoring uses one fixed formula and no AI. A score is information to help you compare candidates. It is
            not a recommendation to hire or to reject, and {APP_NAME} never rejects anyone automatically. Decisions
            about candidates are made by you and your organisation, and you remain responsible for them.
          </p>
        </>
      ),
    },
    {
      id: "services",
      title: "Connected services",
      body: (
        <p>
          The site relies on services chosen by the super admin: an AI provider, a mail server and, if connected, a
          Gmail inbox. When one of them is unavailable, the parts of {APP_NAME} that depend on it will not work until
          it returns. Those services have their own terms.
        </p>
      ),
    },
    {
      id: "ownership",
      title: "Ownership",
      body: (
        <p>
          The CVs, job descriptions and other content loaded into the site stay with the organisation that loaded
          them. The {APP_NAME} software, name and logo belong to their owner. These terms give you the right to use
          the site, and nothing more.
        </p>
      ),
    },
    {
      id: "availability",
      title: "Availability and changes",
      body: (
        <p>
          We aim to keep the site working, but it may be unavailable for maintenance or because of faults. Features
          may be added, changed or removed. Keep your own copies of anything you cannot afford to lose.
        </p>
      ),
    },
    {
      id: "liability",
      title: "Liability",
      body: (
        <>
          <p>
            The site is provided as it is. To the extent the law allows, we give no guarantee that scores or
            extracted data are complete or correct, or that the site will be free of interruptions or errors.
          </p>
          <p>Nothing in these terms limits any liability that cannot be limited by law.</p>
        </>
      ),
    },
    {
      id: "ending",
      title: "Ending your access",
      body: (
        <p>
          You can stop using the site at any time and ask your company's developer to remove your account. We may suspend or
          remove an account that breaks these terms or puts candidate data at risk.
        </p>
      ),
    },
    ...(OP.law
      ? [
          {
            id: "law",
            title: "Governing law",
            body: <p>These terms are governed by the law of {OP.law}.</p>,
          },
        ]
      : []),
    {
      id: "changes",
      title: "Changes to these terms",
      body: (
        <p>
          When these terms change, this page is updated and the date at the top changes with it. Using the site
          after a change means you accept the new terms.
        </p>
      ),
    },
    { id: "contact", title: "Contact", body: contact },
  ],
};

const cookies: LegalPageContent = {
  path: "/cookies",
  title: "Cookie policy",
  lede: `The two cookies ${APP_NAME} sets, what it keeps in your browser and what it does not use at all.`,
  short: [
    <>
      {APP_NAME} sets <mark>two cookies, both needed for the site to work</mark>: one keeps you signed in, one protects a setup
      step used only when an inbox is connected.
    </>,
    <>There are no analytics, advertising or third-party cookies, so there is nothing optional to accept or refuse.</>,
    <>Your display choices and recent searches are saved in your browser and never sent to the server.</>,
  ],
  sections: [
    {
      id: "what",
      title: "What cookies are",
      body: (
        <p>
          A cookie is a small piece of text a website asks your browser to keep and send back with later requests.
          Browser storage is similar, but what is kept there stays on your device unless a page chooses to send it.
        </p>
      ),
    },
    {
      id: "cookies",
      title: "The cookies we set",
      body: (
        <>
          <Table
            head={["Name", "What it is for", "When it is set", "How long it lasts"]}
            rows={[
              [
                <code>ats_session</code>,
                "Keeps you signed in. It holds a signed token with your account number, your role and the time it expires.",
                "When you sign in",
                "10 hours by default, or until you sign out",
              ],
              [
                <code>ats_gmail_oauth</code>,
                "Makes sure the answer from Google belongs to the request that started it, while an HR Gmail inbox is being connected.",
                "Only for a developer or the super admin, when connecting an inbox",
                "10 minutes, or until the connection finishes",
              ],
            ]}
          />
          <p>
            Both are first-party cookies set by this site. Neither can be read by scripts on the page, and both are
            sent only over HTTPS. Both are marked <code>SameSite=Lax</code>, which stops other websites from using
            them in requests they make in the background.
          </p>
          <p>Visiting this site without signing in sets no cookies at all.</p>
        </>
      ),
    },
    {
      id: "storage",
      title: "What is kept in your browser",
      body: (
        <>
          <p>
            {APP_NAME} saves a few choices in your browser's local storage so the app looks the same on your next
            visit. They are not cookies and they are not sent to the server.
          </p>
          <Table
            head={["Key", "What it holds"]}
            rows={[
              [<code>candihub.display</code>, "Your theme, accent colour, text size and spacing"],
              [<code>candihub.recentColours</code>, "Up to 8 colours you picked recently"],
              [<code>candihub.recentSearches</code>, "Your last 5 searches"],
              [<code>candihub.sidebarCollapsed</code>, "Whether the sidebar is folded"],
              [<code>candihub.sidebarWidth</code>, "The width you gave the sidebar"],
              [<code>candihub:perf-guide</code>, "Super admin only: whether the Page performance guide is open, folded or closed"],
              [<code>candihub:perf-page-columns</code>, "Super admin only: the columns chosen for the Page performance table"],
            ]}
          />
          <p>
            Recent searches can contain candidate names. On a shared computer, clear this site's data in the browser
            when you have finished.
          </p>
        </>
      ),
    },
    {
      id: "not-used",
      title: "What we do not use",
      body: (
        <ul>
          <li>
            No marketing analytics or visitor statistics. Page speed is measured by {APP_NAME} itself, without cookies, as
            described in the <Link to="/privacy">privacy policy</Link>.
          </li>
          <li>No advertising or tracking cookies.</li>
          <li>No cookies from other companies, and no scripts or fonts loaded from other sites.</li>
        </ul>
      ),
    },
    {
      id: "control",
      title: "Your control",
      body: (
        <>
          <p>
            Signing out deletes the session cookie. You can also delete cookies and site data in your browser's
            settings at any time, which signs you out and resets your display choices.
          </p>
          <p>If you block cookies for this site, you will not be able to sign in.</p>
        </>
      ),
    },
    {
      id: "changes",
      title: "Changes to this policy",
      body: <p>If the site starts to use a new cookie or storage key, this page is updated first and the date at the top changes with it.</p>,
    },
    { id: "contact", title: "Contact", body: contact },
  ],
};

export const LEGAL_DOCS: Record<LegalDoc, LegalPageContent> = { privacy, terms, cookies };
