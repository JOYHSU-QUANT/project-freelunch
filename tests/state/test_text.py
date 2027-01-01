"""What a record may keep of a text that someone else wrote."""

import time

import pytest

from freelunch.state import KEPT_CHARACTERS, kept_text, printable

# Put together here, so the secret scan finds nothing that looks real in this file.
HEX = "0123456789abcdef"
USERS = "\\".join(["C:", "Users", ""])
MAIL = "@".join(["ann.lee+work", "mail.example.com"])
PEM = " ".join(["-----BEGIN RSA", "PRIVATE KEY-----"])
PGP = " ".join(["-----BEGIN PGP", "PRIVATE KEY BLOCK-----"])
PEM_END = PEM.replace("BEGIN", "END")


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ("sk-" + "or-v1-" + HEX * 4, "[key]"),
        ("gh" + "p_" + "aB3" * 12, "[key]"),
        ("AKIA" + "ABCDEFGHIJKLMNOP", "[key]"),
        ("eyJ" + "hbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2ln", "[key]"),
        (HEX * 4, "[key]"),
        ("0x" + HEX * 4, "[key]"),
        ("password" + "=hunter2, next", "password=[key], next"),
        ('{"api' + '_key": "abc", "n": 1}', '{"api_key": [key], "n": 1}'),
        ("PRIVATE KEY" + ": abc", "PRIVATE KEY: [key]"),
        ("SECRET_KEY" + "=abcd1234", "SECRET_KEY=[key]"),
        ("AWS_SECRET_ACCESS_KEY" + "=abc/def+x a", "AWS_SECRET_ACCESS_KEY=[key] a"),
        ("client_secret_key" + " => abc", "client_secret_key => [key]"),
        ("pwd" + ":abc; x", "pwd:[key]; x"),
        ("user" + "Password" + "=a,b; x", "userPassword=[key]; x"),
        ("token" + "=abc", "token=[key]"),
        ("api_key" + " = 'abc def' x", "api_key = [key] x"),
        ("password" + '="a,\\"b c" x', "password=[key] x"),
        ("password" + '="a b', "password=[key]"),
        ('{\\"api' + '_key\\": \\"abc d\\", \\"n\\": 1}', '{\\"api_key\\": [key], \\"n\\": 1}'),
        ("Authorization: Basic" + " dXNl cjpw\nnext", "Authorization: [key]\\nnext"),
        ("use Bearer" + " abc.def, then", "use Bearer [key], then"),
        ("https://" + "ann:pw@example.com/x", "https://[key]@example.com/x"),
        ("url='https://" + "ann:p@s/s@example.com/x'", "url='https://[key]@example.com/x'"),
        ("sk-" + "abcdef12345\x1b[0m", "[key]"),
        ("\x1b[31m" + "sk-" + "abcdef12345", "[key]"),
        ("\\u001b[31m" + "sk-" + "abcdef12345", "[key]"),
        ("a\\n" + "sk-" + "abcdef12345", "a\\n[key]"),
        ("abc/DEF+ghi0" * 3 + "==", "[key]"),
        ("Ab1" * 11 + "/" + "Cd2" * 6, "[key]"),
        ("Cd2" * 6 + "/" + "Ab1" * 11, "[key]"),
        ("\x1b[38:5:196m" + "sk-" + "abcdef12345", "[key]"),
        ("os.environ['API_KEY'" + "] = 'abc 12'", "os.environ['API_KEY'] = [key]"),
        ('config["password"' + '] = "hunter2"', 'config["password"] = [key]'),
        ("api_key" + ': str = "abc 12"', "api_key: [key]"),
        ("api_key" + ": dict[str, str] = 'abc 12'", "api_key: [key]"),
        ("api_key" + ": str | None = 'abc 12'", "api_key: [key]"),
        ("api_key" + ": dict[str, list[str]] = 'abc 12'", "api_key: [key]"),
        ("api_key" + ": bytes = b'abc 12'", "api_key: [key]"),
        ("password" + ': x, secret = b"abc 12"', "password: [key]"),
        ("password" + ' = rb"abc 12"', "password = rb[key]"),
        ("password" + '=r"abc"def x', "password=r[key] x"),
        ("password" + ": str = b'abc'def x", "password: [key] x"),
        ("password" + "=f'''abc 12''' x", "password=f[key]"),
        ("password" + '=f"{d["abc"]}" x', "password=f[key] x"),
        ("password" + '=\\"abc\\"def x', "password=[key] x"),
        ("password" + ' = """\nabc\n""" x', "password = [key]"),
        ('"""Your password' + ':"""\npassword = """abc 12"""', '"""Your password:[key]'),
        ("password" + '="a"\\npassword: abc x', "password=[key] [key] x"),
        ('{"token"' + ': "a"}{"password": "abc"} x', '{"token": [key] [key] x'),
        ('{"token"' + ':"a","user":"bob"} x', '{"token":[key],"user":"bob"} x'),
        ("password" + "=abc=", "password=[key]"),
        ("password" + '=ab="cd"ef x', "password=[key] x"),
        ("password" + ":ab='cd'ef x", "password:[key] x"),
        ("curl -sSu" + " ann:hunter2 x", "curl -sSu ann:[key] x"),
        (f"a {PEM}\nabc\n{PEM_END} b", "a [key] b"),
        (f"a {PEM}\nabc", "a [key]"),
        (f"a {PGP}\nabc\n{PGP.replace('BEGIN', 'END')} b", "a [key] b"),
        (f"to {MAIL}.", "to [email]."),
        ("from 192.0.2.17:443.", "from [ip]:443."),
        ("at 192.0.2.17.", "at [ip]."),
        ("at 2001:db8::8a2e:370:7334 now", "at [ip] now"),
        ("at 2001:db8:0:0:0:8a2e:370:7334 now", "at [ip] now"),
        ("DB_PASS" + "=hunter2secret", "DB_PASS=[key]"),
        ("SMTP_PW" + "=hunter2", "SMTP_PW=[key]"),
        ("pass" + ": hunter2", "pass: [key]"),
        ("WALLET_KEY" + "=abc123", "WALLET_KEY=[key]"),
        ("Set-Cookie" + ": a=b; c=d\nnext", "Set-Cookie: [key]\\nnext"),
        ("Cookie" + ": sessionid=abc", "Cookie: [key]"),
        ("/v1?key" + "=abc123&sig" + "=dead&n=1", "/v1?key=[key]&sig=[key]&n=1"),
        ("[(b'authorization'" + ", b'Basic dXNl')]", "[(b'authorization', [key]"),
        ("('x-api-key'" + ", 'abcDEF123456')", "('x-api-key', [key]"),
        ("(b'x-api-key'" + ", b'abc 123')", "(b'x-api-key', b[key]"),
        ("run --password" + " hunter2 now", "run --password [key] now"),
        ("run --api-key" + " abc123", "run --api-key [key]"),
        ("curl -u" + " ann:hunter2 x", "curl -u ann:[key] x"),
        ("curl --user" + " ann:hunter2", "curl --user ann:[key]"),
        ("curl --user" + "=ann:hunter2", "curl --user=ann:[key]"),
        ("curl -u" + "ann:hunter2", "curl -uann:[key]"),
        ("--no-password --api-key" + " abc", "--no-password --api-key [key]"),
        ("ASIA" + "ABCDEFGHIJKLMNOP", "[key]"),
        ("hf_" + "abcdefghijklmnopqrstuvwx", "[key]"),
        ("glpat" + "-abcdefghij1234567890", "[key]"),
        ("?email=" + "john.doe%2Bx%40example.com&n=1", "?email=[email]&n=1"),
        ("connect to 2001:db8::1: timed out", "connect to [ip]: timed out"),
        ("IPv6:2001:db8::1", "IPv6:[ip]"),
        ("a\\n2001:db8::1", "a\\n[ip]"),
        ("0x" + (HEX * 3)[:40], "[wallet]"),
        ("bc" + "1q" + "ar0srrr7xfkvy5l643lydnw9re59gtzz", "[wallet]"),
        ("1" + "BoatSLRHtKNngkdXEeobR76b53LETtpyT", "[wallet]"),
        ("T" + "JRabPrwbZy45sbavfcjinPJC18kjpRTv8", "[wallet]"),
    ],
)
def test_text_that_looks_secret_or_personal_is_masked(text: str, kept: str) -> None:
    assert kept_text(text) == kept


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        (f"no file {USERS}ann\\notes.txt here\nnext", "no file [path]\\nnext"),
        (f"no file {USERS}Ann Lee", "no file [path]"),
        (f"no file '{USERS}Ann Lee\\My Documents\\Tax.txt' here", "no file '[path]' here"),
        (f'"{USERS}Ann O\'Lee\\x", 1', '"[path]", 1'),
        (f"error in '{USERS}Ann", "error in '[path]"),
        (f'"no file {USERS}Ann Lee", 1', '"no file [path]", 1'),
        (f"{USERS}ann".replace("\\", "\\\\"), "[path]"),
        (f"{USERS}ann\\x".replace("\\", "/"), "[path]"),
        ("in /" + "home/ann/x.py: line 3", "in [path]"),
        ("in /" + "Users/ann", "in [path]"),
        ("in /" + "c/Users/ann/x", "in [path]"),
        ("in /mnt/" + "c/users/ann/x", "in [path]"),
        ("in file:///" + "users/ann/x", "in [path]"),
    ],
)
def test_a_path_in_a_home_folder_is_masked(text: str, kept: str) -> None:
    assert kept_text(text) == kept


@pytest.mark.parametrize(
    "text",
    [
        "This is a fake reply.",
        "The call used 1200 tokens at 10:45:30 on 2026-12-31.",
        "ModelTimeoutError: no answer in 120 seconds",
        "anthropic/claude-sonnet-5-6, fake/small",
        "std::vector and module.py:12 in src/freelunch/state",
        "abc::decode takes max_tokens: 500 and input_tokens=2",
        "mistralai/mistral-small-24b-instruct-2501",
        "a secret that the keyboard keeps",
        "2 passed, bypass: on, primary_key=id",
        "a password is needed, and an access key too",
        "sklearn.metrics, pkgutil.iter_modules, ghostwriting, hf_hub_download",
        "use s[::-1], a[::2], a[1::2], or a::add, not dead::beef",
        "listening on [::1]",
        "POST /users/123/orders returned 404, see /api/users/settings",
        "a-long-name-with-many-words-and-no-digits-at-all",
        "1234567890" * 4,
        "字" * 40,
    ],
)
def test_ordinary_text_is_kept_as_it_is(text: str) -> None:
    assert kept_text(text) == text


def test_mixed_text_is_a_key_from_32_characters_on() -> None:
    assert kept_text("a1" * 16) == "[key]"
    assert kept_text("a1" * 15 + "a") == "a1" * 15 + "a"


def test_only_the_start_is_kept() -> None:
    assert kept_text("字" * 501) == "字" * KEPT_CHARACTERS
    assert KEPT_CHARACTERS == 500


@pytest.mark.parametrize("before", range(480, 500))
def test_a_secret_at_the_cut_is_masked_before_it_is_cut(before: int) -> None:
    kept = kept_text("- " * (before // 2) + "-" * (before % 2) + " " + MAIL)
    assert "ann" not in kept
    assert len(kept) <= KEPT_CHARACTERS


def test_control_characters_are_escaped_within_the_length() -> None:
    assert kept_text("a\nb\x1b]\ud800") == "a\\nb\\x1b]\\ud800"
    assert kept_text("\x00" * 500) == ("\\x00" * 125)
    assert printable("ok\t字") == "ok\\t字"


@pytest.mark.parametrize(
    "part",
    [
        "a", "1", "a1", "/", "\\", ":", "::", "a:", "@", "a@", "a.", "1.", " ", "-", "sk-",
        "/Users/", "/home/a ", "://", "password", "password ", "bearer ", "-----BEGIN ",
        PEM, "-----END ", "0x", "T", "eyJ.", "'", "'/home/", "\\\"", "secret", "token=",
        "password='", "Authorization", "a://", "://a", "a/", "aB1/", "\x1b[", "\x1b[0", "\\n",
        "f::", "a:a:", "1:1:", "--", "--password ", "-u ", "-u", "--user=", "/mnt/c/", "file:",
        "%", "a%40", "cookie", "'cookie'",
        "password: a", "password=a[", "password: a = ", "-su ", "-a", "]",
        "&key=", "hf_", "pass", "_KEY",
    ],
)  # fmt: skip
def test_masking_a_long_text_takes_no_more_than_linear_time(part: str) -> None:
    text = part * (100_000 // len(part))
    start = time.process_time()
    kept_text(text)
    assert time.process_time() - start < 5  # A quadratic pattern would take minutes.
