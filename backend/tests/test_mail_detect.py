"""Rule-based CV detection for e-mail attachments: realistic CVs must pass, other documents must not."""

import pytest

from app.mail.detect import LIKELY, POSSIBLE, detect_cv, heading_groups, precheck, sender_skip_reason

# ---------------------------------------------------------------- CVs (must be imported)
SENIOR_ENGINEER = """PRIYA NAIR
Senior Software Engineer | priya.nair@example.com | +91 98765 43210 | linkedin.com/in/priyanair

PROFESSIONAL SUMMARY
Backend engineer with 8 years of experience building payment platforms in Java and Go.

WORK EXPERIENCE
Senior Software Engineer \u2014 FinPay Technologies, Bengaluru          Jan 2021 – Present
• Designed event-driven settlement services processing 4M transactions per day
• Led migration from monolith to microservices on Kubernetes
Software Engineer \u2014 CodeWorks Pvt Ltd                               Jul 2016 – Dec 2020
• Built REST APIs in Java Spring Boot and PostgreSQL

EDUCATION
B.Tech, Computer Science \u2014 NIT Calicut                              2012 – 2016

TECHNICAL SKILLS
Java, Go, Spring Boot, Kafka, PostgreSQL, Redis, Kubernetes, AWS

CERTIFICATIONS
AWS Certified Solutions Architect – Associate (2022)
""" + "Delivered measurable improvements in reliability and latency across services. " * 10

FRESHER = """Rahul Verma
Email: rahul.verma@example.com   Mobile: 9876543210
Career Objective
To obtain an entry-level position as a data analyst where I can apply my analytical skills.
Academic Qualifications
B.Sc. Statistics, Pune University, 2021 - 2024, 8.1 CGPA
HSC, Maharashtra Board, 2021
Skills
Excel, SQL, Python (pandas), Power BI
Projects
Sales dashboard for a retail store using Power BI
Internship
Data Analyst Intern, ABC Analytics (Jun 2023 - Aug 2023)
Hobbies
Chess, cricket
Declaration
I hereby declare that the above information is true to the best of my knowledge.
Place: Pune
""" + "Worked with data cleaning, visualisation and reporting tasks. " * 5

# An HR professional: mentions offer letters, appointment letters and onboarding.
HR_CV = """Anita Desai
anita.desai@example.com | +44 7700 900123
Profile
HR generalist with 6 years of experience in recruitment and employee relations.
Employment History
HR Executive, Northwind Retail \u2014 March 2020 to Present
- Drafted offer letters and appointment letters for 300+ hires
- Managed onboarding, payroll inputs and statutory compliance
HR Assistant, Contoso Ltd \u2014 June 2018 to February 2020
- Coordinated interviews and maintained employee records
Education
MBA (Human Resources), 2016 - 2018
Key Skills
Recruitment, onboarding, HRIS, payroll, employee engagement
""" + "Partnered with managers on workforce planning and policy rollout. " * 6

# An accountant: mentions invoices, GST and reconciliations.
ACCOUNTANT_CV = """Mohammed Iqbal
iqbal.accounts@example.com  +971 50 123 4567
Summary
Chartered accountant experienced in accounts payable and GST compliance.
Experience
Senior Accountant, Gulf Trading LLC (2019 - Present)
• Processed 500+ vendor invoices per month and reconciled bank statements
• Filed monthly GST and VAT returns
Accountant, Alpha Traders (2016 - 2019)
Education
B.Com, Osmania University, 2013 - 2016
Skills
Tally, SAP FICO, Excel, GST, VAT
""" + "Improved month-end close timelines and audit readiness. " * 6

# A designer CV: few recognisable headings, contact details in an image, many date ranges.
DESIGNER_CV = """SANA KAPOOR
Brand & Visual Designer
I design identities, campaigns and packaging for consumer brands.
Experience
Senior Designer \u2014 Studio North | Mumbai
March 2021 - Present
Designer \u2014 Pixel & Co | Pune
August 2018 - February 2021
Junior Designer \u2014 Hue Labs
June 2016 - July 2018
Tools: Figma, Illustrator, Photoshop, After Effects
""" + "Led brand refresh projects and mentored junior designers on typography and layout. " * 6

NO_HEADINGS_CV = """John Smith  john.smith@example.com  (555) 123-4567
Operations manager with 10 years in logistics. 2015 - 2020 Fleet Supervisor at TransCo, managed 40 drivers.
2020 - present Operations Manager at QuickShip, responsible for warehouse operations and vendor management.
Holds a bachelor's degree in business administration. Skills include SAP, Excel, lean operations.
""" + "Improved delivery times and reduced costs through process redesign. " * 8

# ---------------------------------------------------------------- not CVs (must be ignored)
INVOICE = """TAX INVOICE
Invoice No: INV-2026-0142          Invoice Date: 12/11/2026
Bill To: Northwind Retail Pvt Ltd, Pune
GSTIN: 27AABCN1234F1Z5
Description                    Qty    Rate      Amount
Laptop rental (Nov)            10     1,500     15,000
Sub Total                                       15,000
GST 18%                                          2,700
Total Amount Due                               17,700
Payment terms: 15 days. Contact accounts@vendor.example.com or +91 20 4000 1234.
"""

OFFER_LETTER = """Date: 3 November 2026
Dear Ms. Anita Desai,
Letter of Offer
We are pleased to offer you the position of HR Manager at Northwind Retail.
Your annual CTC will be INR 18,00,000. Your date of joining will be 1 December 2026.
Please sign and return a copy of this letter as your acceptance of the terms and conditions.
Yours sincerely,
HR Department, Northwind Retail | hr@northwind.example.com | +91 20 1234 5678
"""

JOB_DESCRIPTION = """AI Engineer
About the role
We are looking for an AI Engineer to build LLM-powered products.
What you'll do
• Build RAG pipelines and evaluation harnesses
• Deploy models to production
Requirements
• 2+ years of experience with Python
• Experience with vector databases
Skills
Python, LangChain, PyTorch
Education
Bachelor's degree in computer science
What we offer
Competitive salary, hybrid work. Equal opportunity employer. Apply now: careers@company.example.com
"""

COVER_LETTER = """Dear Hiring Manager,
I am writing to apply for the Data Analyst position advertised on your website. With a degree in statistics
and an internship at ABC Analytics, I have developed strong skills in SQL, Excel and Power BI. I am excited
about the opportunity to contribute to your team and to grow as an analyst. My CV is attached for your review.
I would welcome the chance to discuss how my background fits your needs. Thank you for your time and consideration.
Sincerely,
Rahul Verma
rahul.verma@example.com | 9876543210
"""

BROCHURE = """Northwind Facility Services \u2014 Company Profile
About Us
Founded in 2005, we provide housekeeping and security services across India.
Our Services
Housekeeping, security, pest control, landscaping
Our Clients
Leading malls, hospitals and IT parks
Why Choose Us
24x7 support, trained staff, ISO certified. Contact: sales@northwind.example.com, +91 22 5555 0000
Projects
Phoenix Mall (2019 - 2024), City Hospital (2021 - Present)
"""

BANK_STATEMENT = """Account Statement for the period 01/10/2026 to 31/10/2026
Account holder: Northwind Retail   IFSC: HDFC0001234
Opening Balance 1,20,000.00
Transaction Date   Details                 Debit     Credit
02/10/2026         Salary credit                     85,000
15/10/2026         Rent                    25,000
Closing Balance 1,80,000.00
"""

NDA = """MUTUAL NON-DISCLOSURE AGREEMENT
This Agreement is made between Northwind Retail (hereinafter "the Company") and Contoso Ltd.
WHEREAS the parties wish to exchange confidential information;
NOW THEREFORE the parties hereto agree to the following terms and conditions.
1. Confidential Information ... 2. Obligations ... 3. Governing law: India.
IN WITNESS WHEREOF the parties have signed this agreement.
"""

NEWSLETTER = """Northwind Monthly \u2014 November 2026
Welcome to our monthly newsletter! This month we opened two new stores, celebrated Diwali with our teams,
and launched a new loyalty programme. Read on for store openings, employee spotlights and upcoming events.
Store openings: Baner and Wakad. Employee spotlight: our Baner store team. Upcoming events: winter sale.
""" * 3

MEETING_MINUTES = """Minutes of the Weekly Operations Meeting
Date: 18 November 2026   Attendees: Ops team, Finance, HR
Agenda: 1. Q4 targets 2. Warehouse staffing 3. Vendor payments
Discussion: The team reviewed Q4 sales targets and agreed to hire seasonal staff.
Action items: Finance to clear pending vendor payments by Friday. HR to publish the staffing plan.
""" * 2


@pytest.mark.parametrize("name,text", [
    ("senior", SENIOR_ENGINEER), ("fresher", FRESHER), ("hr", HR_CV), ("accountant", ACCOUNTANT_CV),
    ("designer", DESIGNER_CV), ("no-headings", NO_HEADINGS_CV),
])
def test_cvs_are_detected_with_neutral_file_names(name, text):
    d = detect_cv("document.pdf", text, 2)
    assert d.is_cv, (name, d)


@pytest.mark.parametrize("text", [SENIOR_ENGINEER, FRESHER, HR_CV, ACCOUNTANT_CV])
def test_typical_cvs_are_likely(text):
    assert detect_cv("attachment.pdf", text, 2).band == "likely"


@pytest.mark.parametrize("name,text,filename", [
    ("invoice", INVOICE, "INV-2026-0142.pdf"),
    ("offer", OFFER_LETTER, "Offer_Letter_Anita.pdf"),
    ("offer-neutral-name", OFFER_LETTER, "document.pdf"),
    ("jd", JOB_DESCRIPTION, "AI_Engineer_JD.pdf"),
    ("jd-neutral-name", JOB_DESCRIPTION, "role.pdf"),
    ("cover-letter", COVER_LETTER, "Cover_Letter.pdf"),
    ("cover-letter-neutral-name", COVER_LETTER, "letter.pdf"),
    ("brochure", BROCHURE, "company-profile.pdf"),
    ("bank", BANK_STATEMENT, "statement_oct.pdf"),
    ("nda", NDA, "NDA_signed.pdf"),
    ("newsletter", NEWSLETTER, "newsletter.pdf"),
    ("minutes", MEETING_MINUTES, "minutes.docx"),
])
def test_other_documents_are_ignored(name, text, filename):
    d = detect_cv(filename, text, 1)
    assert not d.is_cv, (name, d)


def test_application_email_subject_and_cv_file_name_raise_the_score():
    base = detect_cv("document.pdf", DESIGNER_CV, 2)
    boosted = detect_cv("Sana_Kapoor_Resume.pdf", DESIGNER_CV, 2, subject="Application for Brand Designer")
    assert boosted.score >= base.score + 30
    assert boosted.band == "likely"


def test_cover_letter_is_ignored_even_in_an_application_email():
    d = detect_cv("cover.pdf", COVER_LETTER, 1, subject="Application for Data Analyst")
    assert not d.is_cv


def test_scanned_documents_use_file_name_and_subject():
    assert detect_cv("Resume_Rahul.pdf", "", 1).is_cv
    assert detect_cv("scan001.pdf", "", 1, subject="Job application - Data Analyst").is_cv
    assert not detect_cv("scan001.pdf", "", 1).is_cv
    assert not detect_cv("invoice_scan.pdf", "", 1, subject="Invoice for November").is_cv


def test_very_long_documents_are_penalised():
    assert detect_cv("document.pdf", SENIOR_ENGINEER, 30).score < detect_cv("document.pdf", SENIOR_ENGINEER, 2).score


def test_detection_is_deterministic_and_bounded():
    for text in (SENIOR_ENGINEER, INVOICE, ""):
        a = detect_cv("x.pdf", text, 1, "subject", "body")
        b = detect_cv("x.pdf", text, 1, "subject", "body")
        assert a == b
        assert 0 <= a.score <= 100
        assert a.band == ("likely" if a.score >= LIKELY else "possible" if a.score >= POSSIBLE else "unlikely")


def test_heading_detection():
    assert {"Experience", "Education", "Skills", "Summary", "Certifications"} <= set(heading_groups(SENIOR_ENGINEER))
    assert heading_groups("We have experience in many projects and skills.") == []  # prose is not a heading


def test_precheck():
    mb = 10 * 1024 * 1024
    assert precheck("cv.pdf", 50_000, mb) is None
    assert precheck("cv.DOCX", 50_000, mb) is None
    assert "doc" in precheck("cv.doc", 50_000, mb)
    assert precheck("logo.png", 50_000, mb)
    assert precheck("invite.ics", 2_000, mb)
    assert precheck("archive.zip", 50_000, mb)
    assert precheck("tiny.pdf", 200, mb)
    assert precheck("huge.pdf", mb + 1, mb)


def test_sender_rules():
    assert sender_skip_reason("hr@company.com", "HR@company.com")
    assert sender_skip_reason("MAILER-DAEMON@googlemail.com", "hr@company.com")
    assert sender_skip_reason("postmaster@company.com", None)
    # Job portals often send applications from no-reply addresses: those are NOT skipped.
    assert sender_skip_reason("noreply@jobportal.example.com", "hr@company.com") is None
    assert sender_skip_reason("candidate@gmail.com", "hr@company.com") is None
