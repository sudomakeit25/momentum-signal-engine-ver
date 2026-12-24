"""Pattern and signal texts go through the same sender as the watch and map
texts (dispatcher._send_text_sms / _send_email_https).

The settings say gateway texts use Brevo (HTTPS) when BREVO_API_KEY is set,
because the host blocks outbound email ports. Only the watch and map texts
did: pattern texts and signal texts had their own copies of the SMTP code,
so on that host they could not go out at all. No network.
"""

from datetime import datetime, timezone

import pytest

from src.notifications import dispatcher
from src.notifications.dispatcher import NotificationConfig
from src.scanner.intraday_patterns import IntradayPattern

PHONE = "+1 (555) 123-4507"


def cfg(**kw):
    base = dict(auto_alerts_enabled=True, sms_to=PHONE, sms_consent=True, sms_method="email_gateway",
                sms_carrier="tmobile")
    base.update(kw)
    return NotificationConfig(**base)


def pattern(symbol="CLSK"):
    return IntradayPattern(symbol=symbol, pattern_type="v_reversal", action="BUY", trigger_price=5.46,
                           extreme_price=5.10, move_pct=-6.2, recovery_pct=55.0, volume_confirmed=True,
                           detected_at=datetime(2026, 12, 3, 14, 55, tzinfo=timezone.utc))


class Sig:
    def __init__(self, symbol="AMD", action="BUY", confidence=0.8):
        self.symbol, self.entry, self.confidence = symbol, 100.0, confidence
        self.action = type("A", (), {"value": action})()
        self.setup_type = type("S", (), {"value": "breakout"})()
        self.stop_loss, self.target, self.rr_ratio, self.reason = 98.0, 104.0, 2.0, "test"


class World:
    def __init__(self, monkeypatch):
        from config.settings import settings
        self.settings, self.monkeypatch = settings, monkeypatch
        self.https, self.smtp, self.twilio, self.recorded = [], [], [], []
        self.https_status, self.smtp_fails = 201, False
        world = self

        class Resp:
            text = ""

            @property
            def status_code(self):
                return world.https_status

        def post(url, headers=None, json=None, timeout=None):
            world.https.append((url, json))
            return Resp()

        class Smtp:
            def __init__(self, host, port, timeout=None):
                if world.smtp_fails:
                    raise OSError("Network is unreachable")
                self.host, self.port = host, port

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def login(self, user, password):
                pass

            def send_message(self, msg):
                world.smtp.append((msg["To"], msg.get_payload(decode=True).decode()))

        monkeypatch.setattr(dispatcher.http_requests, "post", post)
        monkeypatch.setattr(dispatcher.smtplib, "SMTP_SSL", Smtp)
        monkeypatch.setattr(dispatcher, "_send_telegram", lambda *a, **k: False)
        monkeypatch.setattr(dispatcher, "_warned", set())
        monkeypatch.setattr(dispatcher, "_recent_sms_fingerprints", lambda: {fp: "earlier" for fp in world.recorded})
        monkeypatch.setattr(dispatcher, "_record_sms_fingerprint", lambda fp: world.recorded.append(fp))
        from src.data import redis_store
        monkeypatch.setattr(redis_store, "get_push_tokens", lambda: {})

    def brevo(self):
        self.monkeypatch.setattr(self.settings, "brevo_api_key", "xkeysib-test")
        self.monkeypatch.setattr(self.settings, "brevo_sender_email", "me@example.com")

    def gmail(self):
        self.monkeypatch.setattr(self.settings, "smtp_email", "me@gmail.com")
        self.monkeypatch.setattr(self.settings, "smtp_password", "app-password")

    def config(self, **kw):
        c = cfg(**kw)
        self.monkeypatch.setattr(dispatcher, "load_config", lambda *a, **k: c)
        return c


@pytest.fixture
def world(monkeypatch):
    return World(monkeypatch)


# --------------------------------------------------------- pattern texts

class TestPatternTexts:
    def test_with_brevo_set_the_text_goes_over_https(self, world):
        """The reviewed case: on a host that blocks email ports it never went out."""
        world.brevo()
        world.config()
        world.smtp_fails = True                                   # what the host does to port 465
        assert dispatcher.dispatch_intraday_patterns([pattern()])["sms"] is True
        (url, body), = world.https
        assert url == "https://api.brevo.com/v3/smtp/email"
        assert body["to"] == [{"email": "5551234507@tmomail.net"}] and "CLSK" in body["textContent"]
        assert world.smtp == [] and len(world.recorded) == 1

    def test_without_brevo_it_goes_by_email_as_before(self, world):
        world.gmail()
        world.config()
        assert dispatcher.dispatch_intraday_patterns([pattern()])["sms"] is True
        (to, text), = world.smtp
        assert to == "5551234507@tmomail.net" and "CLSK" in text and world.https == []

    def test_with_neither_nothing_is_sent_and_nothing_is_recorded(self, world):
        world.config()
        assert dispatcher.dispatch_intraday_patterns([pattern()])["sms"] is False
        assert world.https == [] and world.smtp == [] and world.recorded == []

    def test_a_refusal_from_brevo_is_not_recorded_as_sent(self, world):
        world.brevo()
        world.config()
        world.https_status = 401
        assert dispatcher.dispatch_intraday_patterns([pattern()])["sms"] is False
        assert world.recorded == []                               # so the next cycle may try again

    def test_a_send_that_raises_is_not_raised(self, world):
        world.gmail()
        world.config()
        world.smtp_fails = True
        assert dispatcher.dispatch_intraday_patterns([pattern()])["sms"] is False and world.recorded == []

    def test_the_same_text_is_not_sent_twice(self, world):
        world.brevo()
        world.config()
        dispatcher.dispatch_intraday_patterns([pattern()])
        assert dispatcher.dispatch_intraday_patterns([pattern()])["sms"] is False
        assert len(world.https) == 1

    @pytest.mark.parametrize("change", [{"sms_consent": False}, {"sms_to": ""}, {"sms_to": "12345"},
                                        {"sms_carrier": "nobody"}, {"auto_alerts_enabled": False}])
    def test_no_text_without_consent_a_real_number_and_a_known_carrier(self, world, change):
        world.brevo()
        world.config(**change)
        assert dispatcher.dispatch_intraday_patterns([pattern()])["sms"] is False and world.https == []

    def test_twilio_still_works(self, world, monkeypatch):
        import twilio.rest
        sent = []

        class Client:
            def __init__(self, sid, token):
                self.messages = self

            def create(self, body=None, from_=None, to=None):
                sent.append((to, from_, body))

        monkeypatch.setattr(twilio.rest, "Client", Client)
        for name, value in (("twilio_account_sid", "AC1"), ("twilio_auth_token", "t"), ("twilio_from_number", "+15550001111")):
            monkeypatch.setattr(world.settings, name, value)
        world.config(sms_method="twilio")
        assert dispatcher.dispatch_intraday_patterns([pattern()])["sms"] is True
        assert sent[0][0] == PHONE and sent[0][1] == "+15550001111" and "CLSK" in sent[0][2]


# ---------------------------------------------------------- signal texts

class TestSignalTexts:
    def test_with_brevo_set_the_text_goes_over_https(self, world):
        world.brevo()
        world.smtp_fails = True
        assert dispatcher.send_email_sms(PHONE, "tmobile", [Sig()]) is True
        (url, body), = world.https
        assert url == "https://api.brevo.com/v3/smtp/email"
        assert body["to"] == [{"email": "5551234507@tmomail.net"}] and "AMD" in body["textContent"]
        assert world.smtp == [] and len(world.recorded) == 1

    def test_brevo_needs_no_gmail_login(self, world):
        """It used to refuse outright without SMTP_EMAIL and SMTP_PASSWORD."""
        world.brevo()
        assert world.settings.smtp_email == "" and world.settings.smtp_password == ""
        assert dispatcher.send_email_sms(PHONE, "tmobile", [Sig()]) is True

    def test_without_brevo_it_goes_by_email_as_before(self, world):
        world.gmail()
        assert dispatcher.send_email_sms(PHONE, "tmobile", [Sig()]) is True
        assert world.smtp[0][0] == "5551234507@tmomail.net" and world.https == []

    def test_with_neither_it_is_skipped(self, world):
        assert dispatcher.send_email_sms(PHONE, "tmobile", [Sig()]) is False
        assert world.https == [] and world.smtp == []

    def test_a_refusal_from_brevo_is_false_and_not_recorded(self, world):
        world.brevo()
        world.https_status = 500
        assert dispatcher.send_email_sms(PHONE, "tmobile", [Sig()]) is False and world.recorded == []

    def test_an_email_error_is_false_and_not_recorded(self, world):
        world.gmail()
        world.smtp_fails = True
        assert dispatcher.send_email_sms(PHONE, "tmobile", [Sig()]) is False and world.recorded == []

    def test_the_same_text_is_not_sent_twice(self, world):
        world.brevo()
        assert dispatcher.send_email_sms(PHONE, "tmobile", [Sig()]) is True
        assert dispatcher.send_email_sms(PHONE, "tmobile", [Sig()]) is False and len(world.https) == 1

    @pytest.mark.parametrize("phone, carrier, signals", [("", "tmobile", [Sig()]), (PHONE, "", [Sig()]),
                                                         (PHONE, "nobody", [Sig()]), ("12345", "tmobile", [Sig()]),
                                                         (PHONE, "tmobile", [])])
    def test_bad_input_sends_nothing(self, world, phone, carrier, signals):
        world.brevo()
        assert dispatcher.send_email_sms(phone, carrier, signals) is False and world.https == []

    def test_the_daily_dispatch_uses_it(self, world):
        world.brevo()
        world.config(min_confidence=0.5)
        got = dispatcher.dispatch_alerts([Sig()])
        assert got["sms"] is True and len(world.https) == 1


class TestBrevoWithoutASender:
    """BREVO_API_KEY set, but neither BREVO_SENDER_EMAIL nor SMTP_EMAIL."""

    def _key_only(self, world):
        world.monkeypatch.setattr(world.settings, "brevo_api_key", "xkeysib-test")

    def test_it_is_said_once_instead_of_texts_stopping_in_silence(self, world, mse_logs):
        """With the key set the "not configured" warning is skipped, and the
        HTTPS sender returned without a word: no request, no log line."""
        self._key_only(world)
        world.config()
        assert dispatcher.send_email_sms(PHONE, "tmobile", [Sig()]) is False
        assert dispatcher.dispatch_intraday_patterns([pattern()])["sms"] is False
        assert dispatcher.send_email_sms(PHONE, "tmobile", [Sig("NVDA")]) is False
        assert world.https == [] and world.smtp == [] and world.recorded == []
        said = {id(r) for r in mse_logs.records if "no sender address" in r.getMessage()}
        assert len(said) == 1
        assert "xkeysib-test" not in mse_logs.text

    def test_the_gmail_address_serves_as_the_sender(self, world):
        self._key_only(world)
        world.monkeypatch.setattr(world.settings, "smtp_email", "me@gmail.com")
        assert dispatcher.send_email_sms(PHONE, "tmobile", [Sig()]) is True
        assert world.https[0][1]["sender"]["email"] == "me@gmail.com"

    def test_without_the_key_nothing_is_said_about_a_sender(self, world, mse_logs):
        assert dispatcher._send_email_https("5551234507@tmomail.net", "x") is False
        assert not [r for r in mse_logs.records if "no sender address" in r.getMessage()]


def test_nothing_else_in_the_dispatcher_opens_an_email_connection_of_its_own():
    """Two senders hold the SMTP code: the shared one and the signal one.
    A third copy is how the pattern texts missed Brevo."""
    import inspect
    src = inspect.getsource(dispatcher)
    assert src.count("smtplib.SMTP_SSL(") == 2
    assert "smtplib.SMTP_SSL(" in inspect.getsource(dispatcher._send_text_sms)
    assert "smtplib.SMTP_SSL(" in inspect.getsource(dispatcher.send_email_sms)
