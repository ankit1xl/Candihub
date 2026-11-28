"""AI summary input and output handling (no database, no AI)."""

import json
from datetime import date
from types import SimpleNamespace as NS

import pytest

from app.ai.provider import AIError
from app.services.ai_summary import SUMMARY_SCHEMA, has_content, input_hash, summary_input, user_prompt, validate_output


def skill(name, status, raw=None):
    return NS(skill=NS(name=name), raw_name=raw or name, evidence_status=status)


def candidate(**over):
    base = dict(
        full_name="Priya Raman", email="priya.raman@example.com", phone="+91 98765 43210",
        current_title="Data Engineer", location="Pune", summary="Priya Raman builds data pipelines. Mail priya.raman@example.com "
        "or call +91-98765-43210. Portfolio https://priya.dev. Worked 2019 - 2023 on Spark.",
        total_experience_months=60, experience_known=True, industries=["Fintech"],
        experiences=[NS(title="Data Engineer", company="Acme", location="Pune", start_date=date(2021, 3, 1), end_date=None,
                        is_current=True, duration_months=44, date_precision="month",
                        responsibilities=["Built Spark pipelines", "Contact: 9876543210"], achievements=[], skills_used=["Spark"])],
        skills=[skill("Apache Spark", "documented", "Spark"), skill("Python", "documented"), skill("AWS", "self_reported")],
        projects=[], education=[NS(degree="B.Tech", field_of_study="Computer Science", institution="COEP", start_year=2014, end_year=2018)],
        certifications=[],
    )
    base.update(over)
    return NS(**base)


def test_input_leaves_out_name_and_contact_details_but_keeps_facts():
    payload = summary_input(candidate())
    blob = json.dumps(payload)
    for secret in ("Priya", "Raman", "priya.raman@example.com", "98765", "43210", "priya.dev"):
        assert secret not in blob, secret
    assert "2019 - 2023" in payload["professional_summary"]  # date ranges are not mistaken for phone numbers
    assert payload["experience"][0]["end"] == "present" and payload["experience"][0]["start"] == "2021-03"
    assert payload["experience"][0]["responsibilities"] == ["Built Spark pipelines", "Contact:"]
    assert payload["skills"] == {"documented": ["Apache Spark", "Python"], "listed": ["AWS"]}
    assert payload["total_experience_months"] == 60
    assert "<candidate_profile>" in user_prompt(payload)


def test_unknown_experience_is_not_sent_as_a_number():
    assert summary_input(candidate(experience_known=False))["total_experience_months"] is None


def test_hash_follows_the_profile_and_the_model():
    a = summary_input(candidate())
    assert input_hash(a, "m1") == input_hash(summary_input(candidate()), "m1")
    assert input_hash(a, "m1") != input_hash(a, "m2")
    assert input_hash(a, "m1") != input_hash(summary_input(candidate(current_title="Lead Data Engineer")), "m1")


def test_empty_profile_has_no_content():
    empty = candidate(summary=None, experiences=[], skills=[], projects=[], education=[])
    assert not has_content(summary_input(empty))
    assert has_content(summary_input(candidate()))


def raw(**over):
    out = {
        "headline": "  Data engineer   with five years of experience  ",
        "overview": "Priya Raman builds pipelines. Reach her at priya.raman@example.com.",
        "strengths": [{"title": "Pipelines", "detail": "Built Spark pipelines at Acme."}, {"title": "", "detail": "x"}],
        "experience_highlights": ["Acme, 44 months", "acme, 44 months", "Call +91 98765 43210"],
        "core_skills": ["spark", "Python", "Kubernetes", "AWS", "Apache Spark"],
        "to_verify": ["AWS is only listed"],
        "interview_questions": [f"Q{i}" for i in range(9)],
    }
    out.update(over)
    return out


def test_output_is_cleaned_bounded_and_grounded():
    c = candidate()
    out = validate_output(raw(), c)
    assert out["headline"] == "Data engineer with five years of experience"
    assert "Priya Raman" not in out["overview"] and "@" not in out["overview"]
    assert out["overview"].startswith("The candidate builds pipelines")
    assert out["strengths"] == [{"title": "Pipelines", "detail": "Built Spark pipelines at Acme."}]
    assert out["experience_highlights"][:1] == ["Acme, 44 months"] and len(out["experience_highlights"]) == 2
    assert "98765" not in " ".join(out["experience_highlights"])
    # Only the candidate's own skills, once each, with the evidence status from the profile (not from the model).
    assert out["core_skills"] == [{"name": "Apache Spark", "evidence": "documented"},
                                  {"name": "Python", "evidence": "documented"},
                                  {"name": "AWS", "evidence": "listed"}]
    assert len(out["interview_questions"]) == 4


@pytest.mark.parametrize("bad", [{"headline": ""}, {"overview": None}, {"strengths": "lots"}, {"headline": "   "}])
def test_unusable_output_is_an_ai_error(bad):
    with pytest.raises(AIError):
        validate_output(raw(**bad), candidate())


def test_schema_is_strict():
    assert SUMMARY_SCHEMA["additionalProperties"] is False
    assert set(SUMMARY_SCHEMA["required"]) == set(SUMMARY_SCHEMA["properties"])


def role(title, start, end, months, approx=False, company="Acme"):
    return {"title": title, "company": company, "start": start, "end": end, "duration_months": months, "approximate_dates": approx}


def test_date_checks_are_exact():
    from app.services.ai_summary import date_checks

    roles = [
        role("Writer", "2023-04", "present", 44),
        role("Recruiter", "2020-08", "2021-01", 6),        # 6 months is not "under 6"
        role("Trainee", "2019-11", "2020-03", 5),           # 5 months: flagged
        role("Intern", "2018-01", "2018-06", 6),            # gap Jul 2018 - Oct 2019 = 16 months before Trainee
    ]
    checks = date_checks(roles)
    assert "Gap of 16 months between Intern at Acme (ended 2018-06) and Trainee at Acme (started 2019-11)" in checks
    assert "Gap of 26 months between Recruiter at Acme (ended 2021-01) and Writer at Acme (started 2023-04)" in checks
    assert len(checks) == 3  # at most three, the gaps before the short role
    assert date_checks([role("Trainee", "2019-11", "2020-03", 5)]) == ["Trainee at Acme lasted 5 months"]
    assert date_checks([role("A", "2020-01", "2020-12", 12), role("B", "2021-03", "present", 20)]) == []  # 2 months: fine
    assert date_checks([role("A", None, None, None)]) == ["A at Acme has no start date"]
    assert date_checks([role("A", "2020-01", None, None)]) == ["A at Acme has no end date"]
    assert date_checks([role("A", "2020-01", "2021-01", 13, approx=True)]) == ["Only the year is given for the dates of A at Acme"]
    # Overlapping roles: the gap is measured from the latest end so far.
    assert date_checks([role("A", "2018-01", "2022-12", 60), role("B", "2019-01", "2019-06", 6), role("C", "2023-02", "present", 10)]) == []


def test_date_checks_come_first_in_to_verify():
    out = validate_output(raw(to_verify=["AWS is only listed", "Docker is only listed", "Kafka is only listed"]),
                          candidate(), ["Gap of 5 months between A and B"])
    assert out["to_verify"] == ["Gap of 5 months between A and B", "AWS is only listed", "Docker is only listed",
                                "Kafka is only listed"]
    assert summary_input(candidate())["date_checks"] == []
