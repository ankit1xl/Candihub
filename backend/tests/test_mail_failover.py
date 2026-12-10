# featureos:multi-smtp@1.0.0
"""Outgoing mail through several servers: the failover rules, the error mapping, redaction, validation, the host
policy, and the pool with a stand-in transport. No database and no network."""

import smtplib
import socket
import ssl
import threading

import pytest

from app.services import mail_failover as fo
from app.services import mail_servers as svc
from app.services import mailer
from app.services.mail_failover import Signals


@pytest.fixture
def production(monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "environment", "production")


@pytest.fixture
def development(monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "environment", "development")


# ---------------------------------------------------------------- the classifier (every row of the table)
@pytest.mark.parametrize("signals, expected", [
    (Signals(error_code="ETIMEDOUT"), "TRANSIENT"),
    (Signals(error_code="ETIMEOUT"), "TRANSIENT"),
    *[(Signals(error_code=c), "TRANSIENT") for c in ("ECONNREFUSED", "ECONNRESET", "ENOTFOUND", "EHOSTUNREACH",
                                                    "ENETUNREACH", "EPIPE", "EAI_AGAIN", "ECONNECTION")],
    *[(Signals(response_code=c), "TRANSIENT") for c in (421, 450, 451, 452)],
    *[(Signals(response_code=c), "SERVER_FATAL") for c in (530, 534, 535, 538)],
    (Signals(error_code="EAUTH"), "SERVER_FATAL"),
    *[(Signals(error_code=c), "SERVER_FATAL") for c in ("ESOCKET", "ETLS", "EDNS_INVALID", "ECREDENTIAL", "ESENDER")],
    *[(Signals(response_code=c), "MESSAGE_FATAL") for c in (501, 510, 511, 550, 551, 553, 554)],
    (Signals(), "TRANSIENT"),
    (Signals(error_code="ESOMETHINGNEW"), "TRANSIENT"),
])
def test_the_classifier(signals, expected):
    assert fo.classify(signals) == expected


def test_the_reply_code_decides_first():
    assert fo.classify(Signals(response_code=550, error_code="EENVELOPE")) == "MESSAGE_FATAL"
    assert fo.classify(Signals(response_code=421, error_code="EAUTH")) == "TRANSIENT"


def test_an_unlisted_5xx_falls_through_to_the_error_code():
    assert fo.classify(Signals(response_code=552, error_code="EAUTH")) == "SERVER_FATAL"
    assert fo.classify(Signals(response_code=552)) == "TRANSIENT"


def test_decide():
    assert fo.decide(None) == "DELIVERED"
    assert fo.decide("TRANSIENT") == fo.decide("SERVER_FATAL") == "NEXT"
    assert fo.decide("MESSAGE_FATAL") == "STOP"


# ---------------------------------------------------------------- the plan
def test_plan_the_first_success_ends_it_and_later_servers_are_not_asked():
    asked = []

    def outcome(s):
        asked.append(s)
        return {"a": "TRANSIENT", "b": "SERVER_FATAL"}.get(s)

    plan = fo.plan_delivery(["a", "b", "c", "d"], outcome)
    assert plan.result == "DELIVERED" and plan.delivered_by == "c" and asked == ["a", "b", "c"]
    assert [(a.position, a.next) for a in plan.attempts] == [(1, "NEXT"), (2, "NEXT"), (3, "DELIVERED")]


def test_plan_a_message_problem_stops():
    plan = fo.plan_delivery(["a", "b"], lambda s: "MESSAGE_FATAL")
    assert plan.result == "REJECTED" and len(plan.attempts) == 1 and plan.attempts[0].next == "STOP"


def test_plan_every_server_failing_and_no_servers():
    plan = fo.plan_delivery(["a", "b"], lambda s: "TRANSIENT")
    assert plan.result == "ALL_FAILED" and [a.server for a in plan.attempts] == ["a", "b"]
    assert fo.plan_delivery([], lambda s: None).result == "NO_SERVERS"


def test_the_simulated_outcomes_go_through_the_real_classifier():
    got = {k: (None if s is None else fo.classify(s)) for k, s in fo.SIMULATED_SIGNALS.items()}
    assert got == {"OK": None, "TIMEOUT": "TRANSIENT", "UNAVAILABLE_421": "TRANSIENT", "AUTH_535": "SERVER_FATAL",
                   "TLS": "SERVER_FATAL", "RECIPIENT_550": "MESSAGE_FATAL"}


# ---------------------------------------------------------------- real failures
@pytest.mark.parametrize("exc, step, cls, failed_step", [
    (smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted"), "sign_in", "SERVER_FATAL", "sign_in"),
    (smtplib.SMTPRecipientsRefused({"x@example.com": (550, b"No such user")}), "send", "MESSAGE_FATAL", "connect"),
    (smtplib.SMTPSenderRefused(553, b"Sender not allowed", "a@b.co"), "send", "SERVER_FATAL", "connect"),
    (smtplib.SMTPDataError(554, b"Message rejected as spam"), "send", "MESSAGE_FATAL", "connect"),
    (smtplib.SMTPConnectError(421, b"Too many connections"), "connect", "TRANSIENT", "connect"),
    (smtplib.SMTPServerDisconnected("gone"), "send", "TRANSIENT", "connect"),
    (smtplib.SMTPResponseException(530, b"Must issue STARTTLS first"), "sign_in", "SERVER_FATAL", "sign_in"),
    (smtplib.SMTPNotSupportedError("AUTH not supported"), "sign_in", "SERVER_FATAL", "sign_in"),
    (ssl.SSLError(1, "WRONG_VERSION_NUMBER"), "connect", "SERVER_FATAL", "encryption"),
    (socket.gaierror(socket.EAI_NONAME, "not known"), "connect", "TRANSIENT", "connect"),
    (TimeoutError("timed out"), "connect", "TRANSIENT", "connect"),
    (ConnectionRefusedError(10061, "refused"), "connect", "TRANSIENT", "connect"),
    (OSError("something"), "connect", "TRANSIENT", "connect"),
])
def test_smtplib_failures_are_classed(exc, step, cls, failed_step):
    s = fo.signals_of(exc, step)
    assert fo.classify(s) == cls
    assert fo.failed_step(s, "connect") == failed_step
    assert fo.reason_of(exc, "smtp.example.com", 587)


def test_redaction_removes_the_password_and_username_and_cuts():
    out = fo.redact("535 auth failed for Mailer@Example.com with secret-pw\r\n" + "x" * 900, ["secret-pw", "mailer@example.com"])
    assert "secret-pw" not in out and "mailer@example.com" not in out.lower() and out.count("[redacted]") == 2
    assert len(out) == 500 and "\n" not in out
    assert fo.redact("abc and abc", ["abc"]) == "abc and abc"  # under 4 characters: left alone


# ---------------------------------------------------------------- validation
@pytest.mark.parametrize("host, words", [
    ("", "Enter the server's host name"),
    ("smtp://mail.example.com", "without smtp://"),
    ("mail example.com", "cannot contain spaces"),
    ("mail.example.com:587", "Port field"),
    ("300.1.1.1", "does not look like a server address"),
    ("-bad.example.com", "does not look like a server address"),
    ("single", "does not look like a server address"),
    ("user@mail.example.com", "does not look like a server address"),
])
def test_host_errors(host, words):
    assert words in (svc.host_error(host) or "")


@pytest.mark.parametrize("host", ["smtp.gmail.com", "10.0.0.5", "localhost", "::1", "email-smtp.eu-west-1.amazonaws.com"])
def test_good_hosts(host):
    assert svc.host_error(host) is None


GOOD = {"name": "Main relay", "provider": "CUSTOM", "host": "SMTP.Example.com", "port": 587, "encryption": "STARTTLS",
        "username": "mailer@example.com", "password": " pass with spaces ", "fromName": "Candihub",
        "fromEmail": "No-Reply@Example.com"}


def test_validate_cleans_and_never_trims_the_password(production):
    c = svc.validate(GOOD)
    assert (c.host, c.security, c.from_email, c.password, c.enabled) == \
        ("smtp.example.com", "starttls", "no-reply@example.com", " pass with spaces ", True)


@pytest.mark.parametrize("patch, field, words", [
    ({"name": " "}, "name", "Give this server a name."),
    ({"provider": "YAHOO"}, "provider", "Choose a provider."),
    ({"port": ""}, "port", "Enter a port."),
    ({"port": "58a"}, "port", "Port must be a whole number."),
    ({"port": 0}, "port", "between 1 and 65535"),
    ({"encryption": "NONE"}, "encryption", "only allowed in development"),
    ({"provider": "SENDGRID"}, "username", "the word apikey"),
    ({"password": ""}, "password", "Enter the SMTP password."),
    ({"fromName": ""}, "fromName", "Sender name is required."),
    ({"fromEmail": ""}, "fromEmail", "Enter the address mail is sent from."),
    ({"fromEmail": "nope"}, "fromEmail", "does not look like an email address"),
])
def test_validation_messages(production, patch, field, words):
    with pytest.raises(svc.ServerError) as e:
        svc.validate({**GOOD, **patch})
    assert e.value.code == "VALIDATION_FAILED" and words in e.value.fields[field]


def test_several_errors_are_counted_in_the_summary(production):
    with pytest.raises(svc.ServerError) as e:
        svc.validate({**GOOD, "name": "", "port": "x"})
    assert e.value.message == "2 fields need attention before this server can be saved."


def test_a_test_of_the_form_needs_the_password_typed(production):
    with pytest.raises(svc.ServerError) as e:
        svc.validate({**GOOD, "password": None}, for_test=True)
    assert "a test cannot use the stored one" in e.value.fields["password"]


def test_a_relay_without_sign_in_needs_no_password(production):
    c = svc.validate({**GOOD, "username": "", "password": ""})
    assert c.username is None and c.password is None


# ---------------------------------------------------------------- host policy
def test_private_hosts_are_refused_outside_development(production, monkeypatch):
    monkeypatch.setattr(mailer, "_resolver", lambda h: ["10.1.2.3"])
    assert mailer.host_problem("relay.internal", "starttls") == mailer.PRIVATE_HOST
    monkeypatch.setattr(mailer, "_resolver", lambda h: ["93.184.215.14"])
    assert mailer.host_problem("smtp.example.com", "starttls") is None
    monkeypatch.setattr(mailer, "_resolver", lambda h: None)  # cannot be resolved: the check will say so
    assert mailer.host_problem("nowhere.example", "starttls") is None


def test_no_encryption_only_to_this_computer(development, monkeypatch):
    monkeypatch.setattr(mailer, "_resolver", lambda h: ["127.0.0.1", "::1"])
    assert mailer.host_problem("localhost", "none") is None
    monkeypatch.setattr(mailer, "_resolver", lambda h: ["127.0.0.1", "93.184.215.14"])
    assert mailer.host_problem("mixed.example", "none") == mailer.NONE_NOT_LOCAL
    monkeypatch.setattr(mailer, "_resolver", lambda h: ["10.0.0.2"])
    assert mailer.host_problem("relay.internal", "starttls") is None  # development may use a local network


def test_ip_literals_resolve_to_themselves(production):
    assert mailer._resolve("127.0.0.1") == ["127.0.0.1"]
    assert mailer.host_problem("127.0.0.1", "starttls") == mailer.PRIVATE_HOST


# ---------------------------------------------------------------- the pool, with a stand-in transport
def _server(i, host=None):
    return mailer.SmtpConfig(host or f"smtp{i}.example.com", 587, "starttls", f"user{i}@example.com", f"password-{i}",
                             f"no-reply{i}@example.com", "Candihub", id=i, name=f"Server {i}")


class Pool:
    def __init__(self, monkeypatch, servers, behaviour):
        self.calls, self.health, self.events = [], [], []
        self.behaviour = behaviour
        monkeypatch.setattr(mailer, "servers", lambda: list(servers))
        monkeypatch.setattr(mailer, "record_health", lambda sid, f: self.health.append((sid, f and f.classification)))
        monkeypatch.setattr(mailer, "_record_events", lambda evs: self.events.extend(evs))
        mailer.set_transport(self)

    def __call__(self, cfg, msg):
        self.calls.append(cfg.id)
        b = self.behaviour.get(cfg.id)
        if b is not None:
            raise b
        assert msg["From"].endswith(f"<{cfg.from_email}>")  # each server sends as its own sender


@pytest.fixture
def pool(monkeypatch):
    made = []

    def make(servers, behaviour):
        p = Pool(monkeypatch, servers, behaviour)
        made.append(p)
        return p

    yield make
    mailer.set_transport(None)


def test_the_primary_delivers_and_nothing_else_is_tried(pool):
    p = pool([_server(1), _server(2)], {})
    assert mailer.deliver("alex@example.com", "Hi", "t", "<p>h</p>").id == 1
    assert p.calls == [1] and p.health == [(1, None)] and p.events == []


def test_failover_to_the_secondary_records_both(pool):
    p = pool([_server(1), _server(2), _server(3)], {1: TimeoutError("timed out")})
    assert mailer.deliver("alex@example.com", "Hi", "t", "<p>h</p>").id == 2
    assert p.calls == [1, 2] and p.health == [(1, "TRANSIENT"), (2, None)]
    assert [e["type_"] for e in p.events] == ["FAILOVER", "DELIVERED"]
    assert p.events[0]["detail"].endswith("Moved on to Server 2.")
    assert p.events[1]["detail"] == "Delivered by Server 2 after 1 failed attempt."
    assert all(e.get("recipient") is None for e in p.events)  # real mail never stores its recipient


def test_a_refused_recipient_stops_and_is_not_held_against_the_server(pool):
    refused = smtplib.SMTPRecipientsRefused({"nobody@example.com": (550, b"No such user")})
    p = pool([_server(1), _server(2)], {1: refused})
    with pytest.raises(mailer.SendFailure) as e:
        mailer.deliver("nobody@example.com", "Hi", "t", "<p>h</p>")
    assert e.value.classification == "MESSAGE_FATAL" and "refused the recipient" in str(e.value)
    assert p.calls == [1] and [e["type_"] for e in p.events] == ["DELIVERY_FAILED"]
    assert p.health == [(1, "MESSAGE_FATAL")]  # passed on, and record_health ignores a message problem


def test_every_server_failing_tries_each_once(pool):
    p = pool([_server(1), _server(2)], {1: smtplib.SMTPAuthenticationError(535, b"bad"), 2: ConnectionRefusedError()})
    with pytest.raises(mailer.SendFailure) as e:
        mailer.deliver("alex@example.com", "Hi", "t", "<p>h</p>")
    assert p.calls == [1, 2] and "None of the 2 mail servers could send it" in str(e.value)
    assert [e["type_"] for e in p.events] == ["FAILOVER", "DELIVERY_FAILED"]


def test_one_server_failing_keeps_its_own_reason(pool):
    pool([_server(1)], {1: mailer.MailError("The mail server refused the recipient address")})
    with pytest.raises(mailer.MailError, match="^The mail server refused the recipient address$"):
        mailer.deliver("alex@example.com", "Hi", "t", "<p>h</p>")


def test_no_server_at_all(pool):
    pool([], {})
    with pytest.raises(mailer.NoMailServer, match="No outgoing mail server"):
        mailer.deliver("alex@example.com", "Hi", "t", "<p>h</p>")


def test_an_unreadable_password_is_a_server_problem_without_a_connection(pool):
    bad = mailer.SmtpConfig("smtp1.example.com", 587, "starttls", "u@example.com", None, "a@example.com", "C",
                            id=1, name="Old", unreadable=True)
    p = pool([bad, _server(2)], {})
    assert mailer.deliver("alex@example.com", "Hi", "t", "<p>h</p>").id == 2
    assert p.calls == [2] and p.health[0] == (1, "SERVER_FATAL")


def test_the_password_never_appears_in_a_reason(pool):
    leak = smtplib.SMTPAuthenticationError(535, b"rejected user1@example.com / password-1")
    pool([_server(1)], {1: leak})
    with pytest.raises(mailer.SendFailure) as e:
        mailer.deliver("alex@example.com", "Hi", "t", "<p>h</p>")
    assert "password-1" not in str(e.value) and "user1@example.com" not in str(e.value) and "[redacted]" in str(e.value)


def test_history_and_health_writes_never_change_the_outcome(monkeypatch):
    monkeypatch.setattr(mailer, "servers", lambda: [_server(1)])
    mailer.set_transport(lambda cfg, msg: None)

    class Boom:
        def __enter__(self):
            raise RuntimeError("database is down")

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(mailer, "session_scope", lambda: Boom())
    try:
        assert mailer.deliver("alex@example.com", "Hi", "t", "<p>h</p>").id == 1
    finally:
        mailer.set_transport(None)


def test_background_sends_use_the_pool(pool):
    done = threading.Event()
    p = pool([_server(1), _server(2)], {1: TimeoutError()})
    original = p.__call__

    def finish(cfg, msg):
        original(cfg, msg)
        if cfg.id == 2:
            done.set()

    mailer.set_transport(finish)
    mailer.send_detached("alex@example.com", "Hi", "t", "<p>h</p>")
    assert done.wait(5) and p.calls == [1, 2]


def test_the_server_config_never_prints_its_password():
    assert "password-1" not in repr(_server(1))


def test_a_reason_gets_a_full_stop_before_the_next_sentence():
    from app.services.mailer import _full_stop
    assert _full_stop("Could not reach x:1 (ConnectionRefusedError). Check the host and port") == \
        "Could not reach x:1 (ConnectionRefusedError). Check the host and port."
    assert _full_stop("The mail server answered 535 (bad)") == "The mail server answered 535 (bad)."
    assert _full_stop("Already ends.") == "Already ends."
    assert _full_stop("Cut short…") == "Cut short…"
    assert _full_stop("") == ""
