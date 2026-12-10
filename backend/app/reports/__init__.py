# featureos:scheduled-reports-module@1.0.10
"""Scheduled reports: reports of counts e-mailed on a schedule (as an e-mail, a PDF and/or an Excel workbook), with a
signed link to a public page that shows the send as it was sent.

* model.py     the shared types: the builder's form (ReportDefinition) and the report model every output is drawn
               from (ReportModel). Foundation; changes go through the contract.
* catalogue.py the sections offered in step 1, derived from Candihub's own data, with their five facts (B1).
* builder.py   build_report(): the one function that turns a definition into a ReportModel (B1); data.py and
               login_history.py hold its read-only queries.
* pdf.py, xlsx.py, email.py, page.py, charts.py, words.py: the outputs, each drawn from a ReportModel (B2).
* schedule.py, validate.py, service.py, links.py, send.py, job.py: periods, rules, storage, signed links, sending
               and the every-minute sweep (B3). The routes are app/api/reports.py.

Privacy: a report carries counts. No candidate's name, e-mail, phone, address or document text is ever read into a
ReportModel. Staff appear by full name only (never their e-mail address).
"""
