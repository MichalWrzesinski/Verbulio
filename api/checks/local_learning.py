"""Exercise the development learning API against an isolated PostgreSQL database."""

import concurrent.futures
import csv
import hashlib
import http.cookiejar
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid


ROOT = Path(__file__).resolve().parents[1]
SESSION = "/api/v1/local-learning/sessions"
IDENTITY = "/api/v1/local-learning/identity"
PLACEMENT = "/api/v1/local-placement/tests"
REGISTRATION = "/api/v1/local-registration/accounts"
ACCOUNT_LEARNING = "/api/v1/local-account/learning/sessions"
ACCOUNT = "/api/v1/local-account"
TRANSLATIONS = {
    "house": "dom", "dom": "house",
    "window": "okno", "okno": "window",
    "boat": "łódź", "łódź": "boat",
}


class Browser:
    def __init__(self, base, tls):
        self.base = base
        self.tls = tls
        self.cookies = http.cookiejar.CookieJar()
        self.client = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.cookies),
            urllib.request.HTTPSHandler(context=tls),
        )

    def request(self, path, status=200, method="GET", body=None, key=None, include_cookie_headers=False, time_zone=None,
                include_local_client=True):
        headers = {"X-Verbulio-Client": "local-learning"} if include_local_client else {}
        data = None
        if time_zone:
            headers["X-Verbulio-Time-Zone"] = time_zone
        if key:
            headers["Idempotency-Key"] = key
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"

        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            response = self.client.open(request, timeout=5)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            payload = response.read()
            expected = (status,) if isinstance(status, int) else status
            assert response.status in expected, (path, response.status, payload)
            decoded = json.loads(payload) if payload else None
            if include_cookie_headers:
                return decoded, response.headers.get_all("Set-Cookie", [])
            return decoded


def wait_ready(server, base, tls):
    for _ in range(60):
        if server.poll() is not None:
            raise RuntimeError("The ASP.NET process exited before it reported healthy.")
        try:
            Browser(base, tls).request("/health")
            return
        except (urllib.error.URLError, TimeoutError):
            time.sleep(0.1)
    raise RuntimeError("The ASP.NET process did not become ready.")


def answer(question, correct=True):
    expected = TRANSLATIONS[question["text"]]
    if question["mode"] == "Typed":
        return {"questionNumber": question["number"], "text": expected}
    choices = question["choices"]
    index = choices.index(expected) if correct else next(i for i, choice in enumerate(choices) if choice != expected)
    return {"questionNumber": question["number"], "choice": index}


def start_placement(owner, other, anonymous):
    endpoint = "/api/v1/local-placement/tests"
    anonymous.request(endpoint, 401, "POST")
    initial = owner.request(endpoint, method="POST")
    assert owner.request(endpoint, method="POST") == initial
    old = f"{endpoint}/{initial['id']}"
    old_answer = {"questionNumber": 1, "skip": True}
    for browser, denied in [(anonymous, 401), (other, 404)]:
        browser.request(old, denied)
        browser.request(old + "/restart", denied, "POST")
        browser.request(old + "/answers", denied, "POST", old_answer, str(uuid.uuid4()))
    owner.request(old + "/answers", 400, "POST", {**old_answer, "result": "C2"}, str(uuid.uuid4()))
    assert owner.request(old) == initial

    replacement = owner.request(old + "/restart", method="POST")
    assert replacement["id"] != initial["id"]
    owner.request(old, 404)
    owner.request(old + "/answers", 404, "POST", old_answer, str(uuid.uuid4()))
    resource = f"{endpoint}/{replacement['id']}"
    key = str(uuid.uuid4())
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        responses = [
            pool.submit(owner.request, resource + "/answers", 200, "POST", old_answer, key)
            for _ in range(2)
        ]
    first = responses[0].result()
    assert first == responses[1].result()
    assert first["test"]["answeredCount"] == 1
    assert first["test"]["result"] is None
    owner.request(resource + "/answers", 422, "POST",
                  {"questionNumber": 2, "text": "test"}, key)
    owner.request(resource + "/answers", 409, "POST", old_answer, str(uuid.uuid4()))
    return resource, first, key


def finish_placement(owner, resource, first, key):
    assert owner.request(resource) == first
    duplicate = owner.request(resource + "/answers", 200, "POST",
                              {"questionNumber": 1, "skip": True}, key)
    assert duplicate == first
    current = duplicate["test"]
    for number in range(2, 21):
        question = current["question"]
        assert question["number"] == number
        assert {"number", "text", "direction", "mode", "choices"} == question.keys()
        assert current["result"] is None
        submission = {"questionNumber": number, "skip": True}
        if number == 2:
            owner.request(resource + "/answers", 400, "POST",
                          {"questionNumber": number, "text": "\u0000"}, str(uuid.uuid4()))
            assert owner.request(resource)["test"] == current
            expected, _ = pilot_translation(question)
            submission = {"questionNumber": number, "text": expected}
        response = owner.request(resource + "/answers", 200, "POST",
                                 submission, str(uuid.uuid4()))
        current = response["test"]
        assert {"question", "answeredCount", "totalCount", "result"} == current.keys()
        assert current["answeredCount"] == number
    assert current == {"question": None, "answeredCount": 20, "totalCount": 20, "result": "A1"}
    assert owner.request(resource)["test"] == current
    owner.request(resource + "/answers", 409, "POST", {"questionNumber": 21, "skip": True}, str(uuid.uuid4()))


def registration_data(resource, email):
    return {
        "placementTestId": resource.rsplit("/", 1)[-1],
        "email": email,
        "password": "local fixture password!",
    }


def pilot_item(question):
    source, target = ("polish", "english") if question["direction"] == "PolishToEnglish" else ("english", "polish")
    prompt = question["text"].split(" (", 1)[0]
    dictionary_file = ROOT / "Verbulio.Api/Dictionary/placement-pilot-v1.tsv"
    with dictionary_file.open(encoding="utf-8", newline="") as entries:
        item = next(row for row in csv.DictReader(entries, delimiter="\t") if row[source] == prompt)
    return item, target


def pilot_translation(question):
    item, target = pilot_item(question)
    return item[target], item["level"]


def pilot_answer(question):
    expected, _ = pilot_translation(question)
    if question["mode"] == "Typed":
        return {"questionNumber": question["number"], "text": expected}
    return {"questionNumber": question["number"], "choice": question["choices"].index(expected)}


def skip_placement(browser, resource):
    for number in range(1, 21):
        browser.request(resource + "/answers", 200, "POST",
                        {"questionNumber": number, "skip": True}, str(uuid.uuid4()))


def exercise_registration(owner, other, anonymous, resource):
    email_base = uuid.uuid4().hex
    data = registration_data(resource, email_base + "@example.invalid")
    candidate = {**data, "email": "second-" + data["email"]}
    outcome = f"/api/v1/local-registration/outcomes/{data['placementTestId']}"
    anonymous.request(outcome, 401)
    other.request(outcome, 404)
    owner.request(outcome, 404)
    anonymous.request(REGISTRATION, 401, "POST", data)
    denied = other.request(REGISTRATION, 409, "POST", data)
    def signature(problem):
        return problem["status"], problem["code"], problem["title"]

    assert denied["code"] == "registration_unavailable"
    assert signature(owner.request(REGISTRATION, 409, "POST", {**data, "placementTestId": str(uuid.uuid4())})) == signature(denied)
    owner.request(REGISTRATION, 400, "POST", {**data, "startingLevel": "C2"})
    owner.request(REGISTRATION, 400, "POST", {**data, "password": "short"})
    owner.request(REGISTRATION, 400, "POST", {**data, "email": "Name <person@example.invalid>"})

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(owner.request, REGISTRATION, (201, 409), "POST", request)
                    for request in (data, candidate)]
    responses = [request.result() for request in requests]
    assert sum("id" in response for response in responses) == 1
    winner = next(index for index, response in enumerate(responses) if "id" in response)
    account = responses[winner]
    assert {"id", "startingLevel"} == account.keys()
    assert account["startingLevel"] == owner.request(resource)["test"]["result"] == "A1"
    assert owner.request(outcome) == account
    other.request(outcome, 404)
    assert signature(responses[1 - winner]) == signature(denied)
    assert signature(owner.request(REGISTRATION, 409, "POST", data)) == signature(denied)
    owner.request(resource + "/restart", 404, "POST")

    # A duplicate email must roll back a claim on a different completed test.
    tests = "/api/v1/local-placement/tests"
    second = other.request(tests, method="POST")
    second_resource = f"{tests}/{second['id']}"
    other.request(REGISTRATION, 409, "POST", registration_data(second_resource, candidate["email"]))
    skip_placement(other, second_resource)
    assert other.request(second_resource)["test"]["result"] == "A1"
    replacement = other.request(second_resource + "/restart", method="POST")
    assert signature(other.request(REGISTRATION, 409, "POST",
                                   registration_data(second_resource, candidate["email"]))) == signature(denied)
    second_resource = f"{tests}/{replacement['id']}"
    current = replacement["test"]
    for _ in range(20):
        current = other.request(second_resource + "/answers", 200, "POST",
                                pilot_answer(current["question"]), str(uuid.uuid4()))["test"]
    assert current["result"] == "C2"
    existing_email = [data, candidate][winner]["email"].upper()
    assert signature(other.request(REGISTRATION, 409, "POST", registration_data(second_resource, existing_email))) == signature(denied)
    second_account = other.request(REGISTRATION, 201, "POST",
                                   registration_data(second_resource, "retry-" + data["email"]))
    assert second_account["startingLevel"] == "C2"
    assert second_account["id"] != account["id"]
    return [data, candidate][winner]["email"], account, "retry-" + data["email"], second_account


def copy_account_cookie(browser):
    previous = Browser(browser.base, browser.tls)
    for cookie in browser.cookies:
        if cookie.name == "verbulio.local-account":
            previous.cookies.set_cookie(cookie)
    return previous


def start_account_session(browser, guest, anonymous, email, expected):
    browser.request(ACCOUNT + "/session", 401)
    guest.request(ACCOUNT + "/session", 401)
    anonymous.request(ACCOUNT + "/session", 401)
    guest.request(ACCOUNT + "/logout", 401, "POST")
    anonymous.request(ACCOUNT + "/logout", 401, "POST")
    invalid = {"email": email, "password": "other local fixture password!"}
    wrong = browser.request(ACCOUNT + "/login", 401, "POST", invalid)
    unknown = browser.request(ACCOUNT + "/login", 401, "POST", {**invalid, "email": "unknown@example.invalid"})
    for key in ("code", "title", "status"):
        assert wrong[key] == unknown[key]
    login = {"email": email.upper(), "password": "local fixture password!"}
    assert browser.request(ACCOUNT + "/login", 200, "POST", login) == expected
    assert browser.request(ACCOUNT + "/session") == expected
    cookie = next(cookie for cookie in browser.cookies if cookie.name == "verbulio.local-account")
    assert cookie.secure
    return login


def finish_account_session(browser, login, expected, other, other_email, other_account):
    assert browser.request(ACCOUNT + "/session") == expected
    other_login = {"email": other_email, "password": "local fixture password!"}
    assert other.request(ACCOUNT + "/login", 200, "POST", other_login) == other_account
    assert other.request(ACCOUNT + "/session") == other_account
    assert browser.request(ACCOUNT + "/session") == expected

    old_cookie = copy_account_cookie(browser)
    contenders = (browser, copy_account_cookie(browser))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(contender.request, ACCOUNT + "/login", (200, 409), "POST", login,
                                include_cookie_headers=True) for contender in contenders]
    reports = [attempt.result() for attempt in attempts]
    assert sum(report == expected for report, _ in reports) == 1
    assert any(report.get("code") == "session_rotation_conflict" and not headers
               for report, headers in reports)
    winner_index = next(index for index, (report, _) in enumerate(reports) if report == expected)
    winner = contenders[winner_index]
    assert reports[winner_index][1]
    old_cookie.request(ACCOUNT + "/session", 401)
    _, stale_headers = old_cookie.request(ACCOUNT + "/session/reset", 204, "POST", include_cookie_headers=True)
    assert stale_headers and not list(old_cookie.cookies)
    _, active_headers = winner.request(ACCOUNT + "/session/reset", 204, "POST", include_cookie_headers=True)
    assert not active_headers
    assert winner.request(ACCOUNT + "/session") == expected
    revoked = copy_account_cookie(winner)
    winner.request(ACCOUNT + "/logout", 204, "POST")
    winner.request(ACCOUNT + "/session", 401)
    revoked.request(ACCOUNT + "/session", 401)
    assert other.request(ACCOUNT + "/session") == other_account

    if expire := os.environ.get("VERBULIO_EXPIRE_TEST_SESSIONS"):
        assert winner.request(ACCOUNT + "/login", 200, "POST", login) == expected
        subprocess.run([expire, "near-idle"], check=True)
        assert winner.request(ACCOUNT + "/session") == expected
        subprocess.run([expire, "assert-touch"], check=True)
        subprocess.run([expire, "idle"], check=True)
        winner.request(ACCOUNT + "/session", 401)
        assert winner.request(ACCOUNT + "/login", 200, "POST", login) == expected
        subprocess.run([expire, "absolute"], check=True)
        winner.request(ACCOUNT + "/session", 401)
        print("Idle activity and both server expiry conditions verified while cookies were present.")

    bad_login = {"email": login["email"], "password": "invalid fixture password!"}
    results = [winner.request(ACCOUNT + "/login", (401, 429), "POST", bad_login) for _ in range(13)]
    assert any(result and result["code"] == "login_rate_limited" for result in results)
    assert results[-1] is None


def exercise_account_learning(owner, other, anonymous, login, account, other_email, other_account, deletion_available):
    guest = Browser(owner.base, owner.tls)
    guest.request(IDENTITY, 204, "POST")
    guest.request(ACCOUNT_LEARNING, 401, "POST")
    anonymous.request(ACCOUNT_LEARNING, 401, "POST")
    profile_path = ACCOUNT + "/profile"
    session_zone = "Pacific/Kiritimati"
    other_zone = "Pacific/Honolulu"
    guest.request(profile_path, 401)
    anonymous.request(profile_path, 401)
    no_streak = {"currentDays": 0, "bestDays": 0}
    one_day = {"currentDays": 1, "bestDays": 1}
    fresh_profile = {
        "startingLevel": "A1", "newWords": 24, "learningWords": 0, "masteredWords": 0, "streak": no_streak,
    }
    assert owner.request(profile_path, time_zone=session_zone) == fresh_profile
    contact_path = ACCOUNT + "/settings/account"
    guest.request(contact_path, 401)
    anonymous.request(contact_path, 401)
    contact = {
        "email": login["email"].lower(), "emailConfirmed": False, "deletionAvailable": deletion_available,
    }
    assert owner.request(contact_path) == contact
    assert owner.request(contact_path + "?ownerId=" + other_account["id"]) == contact
    settings_path = ACCOUNT + "/settings/learning"
    enabled = {"autoAdvance": True}
    disabled = {"autoAdvance": False}
    for browser in (guest, anonymous):
        browser.request(settings_path, 401)
        browser.request(settings_path, 401, "PUT", enabled)
    assert owner.request(settings_path) == disabled
    owner.request(settings_path, 403, "PUT", enabled, include_local_client=False)
    owner.request(settings_path, 400, "PUT", {})
    owner.request(settings_path, 400, "PUT", {"autoAdvance": None})
    owner.request(settings_path, 400, "PUT", {"autoAdvance": True, "ownerId": str(uuid.uuid4())})
    assert owner.request(settings_path) == disabled
    assert owner.request(settings_path, 200, "PUT", enabled) == enabled
    assert owner.request(settings_path, 200, "PUT", enabled) == enabled

    categories_path = ACCOUNT + "/learning/categories"
    guest.request(categories_path, 401)
    anonymous.request(categories_path, 401)
    assert {"id": "jedzenie", "title": "Jedzenie", "availableWords": 5} in owner.request(categories_path)
    assert owner.request(ACCOUNT_LEARNING + "?category=unknown", 404, "POST")["code"] == "category_not_found"
    assert owner.request(ACCOUNT_LEARNING + "?category=emocje", 409, "POST")["code"] == "no_words_available"

    food_path = ACCOUNT_LEARNING + "?category=jedzenie"
    food = owner.request(food_path, method="POST", time_zone=session_zone)
    food_resource = f"{ACCOUNT_LEARNING}/{food['id']}"
    assert food["categoryTitle"] == "Jedzenie"
    assert food["summary"]["wordCount"] == 5
    assert owner.request(ACCOUNT_LEARNING + "?category=sport", method="POST") == food
    assert owner.request(food_resource) == food
    food_words = set()
    while question := food["question"]:
        assert food["category"] == "jedzenie"
        food_words.add(pilot_item(question)[0]["id"])
        food = owner.request(food_resource + "/answers", 200, "POST",
                             pilot_answer(question), str(uuid.uuid4()), time_zone=other_zone)["session"]
    assert food_words == {"a1-03", "a1-06", "a1-10", "a1-14", "a1-15"}, food_words
    assert food["category"] == "jedzenie"
    assert food["summary"] == {"firstTryCorrect": 5, "wordCount": 5, "wordsResolved": 5, "completed": True}
    food_profile = fresh_profile | {"newWords": 19, "learningWords": 5, "streak": one_day}
    assert owner.request(profile_path, time_zone=session_zone) == food_profile
    assert owner.request(profile_path, time_zone=other_zone)["streak"] == {
        "currentDays": 0, "bestDays": 1,
    }

    peer = Browser(owner.base, owner.tls)
    peer.request(IDENTITY, 204, "POST")
    placement = peer.request(PLACEMENT, method="POST")
    placement_resource = f"{PLACEMENT}/{placement['id']}"
    skip_placement(peer, placement_resource)
    peer_registration = registration_data(placement_resource, uuid.uuid4().hex + "@example.invalid")
    peer_account = peer.request(REGISTRATION, 201, "POST", peer_registration)
    peer_login = {field: peer_registration[field] for field in ("email", "password")}
    assert peer.request(ACCOUNT + "/login", 200, "POST", peer_login) == peer_account
    assert peer.request(profile_path) == fresh_profile
    assert peer.request(contact_path) == {
        "email": peer_registration["email"], "emailConfirmed": False, "deletionAvailable": deletion_available,
    }
    assert peer.request(settings_path) == disabled
    assert peer.request(settings_path, 200, "PUT", disabled) == disabled
    assert owner.request(settings_path) == enabled
    assert owner.request(food_path, 409, "POST")["code"] == "no_words_available"
    assert {"id": "jedzenie", "title": "Jedzenie", "availableWords": 0} in owner.request(categories_path)

    first = owner.request(ACCOUNT_LEARNING, method="POST", time_zone=session_zone)
    assert first["summary"]["wordCount"] == 10
    resource = f"{ACCOUNT_LEARNING}/{first['id']}"
    submission = pilot_answer(first["question"])

    assert other.request(ACCOUNT + "/login", 200, "POST",
                         {"email": other_email, "password": login["password"]}) == other_account
    assert other.request(profile_path) == {
        "startingLevel": "C2", "newWords": 16, "learningWords": 0, "masteredWords": 0, "streak": no_streak,
    }
    for browser, denied in [(guest, 401), (anonymous, 401), (other, 404)]:
        browser.request(resource, denied)
        browser.request(resource + "/answers", denied, "POST", submission, str(uuid.uuid4()))
        browser.request(resource + "/end", denied, "POST")

    separate = other.request(ACCOUNT_LEARNING, method="POST")
    assert separate["id"] != first["id"]
    assert pilot_translation(separate["question"])[1] == "C2"
    assert separate["summary"]["wordsResolved"] == 0

    first_word = first["question"]["text"]
    assert pilot_translation(first["question"])[1] == "A1"
    result = owner.request(resource + "/answers", 200, "POST", submission, str(uuid.uuid4()))
    assert result["feedback"]["assessment"]["grade"] == "Correct"
    current = result["session"]
    owner.request(ACCOUNT + "/logout", 204, "POST")
    owner.request(resource, 401)
    owner.request(profile_path, 401)
    owner.request(contact_path, 401)
    owner.request(settings_path, 401)
    owner.request(settings_path, 401, "PUT", disabled)
    assert owner.request(ACCOUNT + "/login", 200, "POST", login) == account
    assert owner.request(settings_path) == enabled
    assert owner.request(settings_path, 200, "PUT", disabled) == disabled
    assert owner.request(settings_path) == disabled
    assert owner.request(profile_path, time_zone=session_zone) == food_profile | {"newWords": 18, "learningWords": 6}
    separate_resource = f"{ACCOUNT_LEARNING}/{separate['id']}"
    assert other.request(separate_resource) == separate
    other.request(separate_resource + "/answers", 200, "POST",
                  pilot_answer(separate["question"]), str(uuid.uuid4()))
    partial = other.request(separate_resource + "/end", method="POST")
    assert partial["summary"]["completed"] is False
    assert other.request(profile_path)["streak"] == no_streak
    assert owner.request(resource) == current
    assert owner.request(ACCOUNT_LEARNING, method="POST") == current

    seen = {first_word}
    while question := current["question"]:
        assert pilot_translation(question)[1] == "A1"
        assert question["text"] not in seen
        seen.add(question["text"])
        current = owner.request(resource + "/answers", 200, "POST",
                                pilot_answer(question), str(uuid.uuid4()))["session"]
    assert len(seen) == 10
    assert current["summary"] == {"firstTryCorrect": 10, "wordCount": 10, "wordsResolved": 10, "completed": True}
    follow_up = owner.request(ACCOUNT_LEARNING, method="POST", time_zone=session_zone)
    assert follow_up["id"] != first["id"]
    assert follow_up["question"]["text"] not in seen
    assert owner.request(profile_path, time_zone=session_zone)["streak"] == one_day
    assert other.request(profile_path)["streak"] == no_streak


def exercise_account_export(command, env, directory, account, email, other_account, other_email):
    def export(account_id, target):
        return subprocess.run([*command, "--export-account", account_id, str(target)],
                              env=env, cwd=ROOT, capture_output=True, text=True, timeout=15)

    target = Path(directory) / "account-export.json"
    result = export(account["id"], target)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "Account export written.\n"
    assert result.stderr == ""
    assert target.stat().st_mode & 0o777 == 0o600
    payload = target.read_bytes()
    report = json.loads(payload)
    assert set(report) == {"version", "account", "placement", "wordProgress", "learningSessions", "learningDays"}
    assert report["version"] == 1
    assert set(report["account"]) == {"email", "startingLevel", "createdAt", "emailConfirmedAt", "autoAdvance"}
    assert report["account"]["email"] == email
    assert report["account"]["startingLevel"] == "A1"
    assert report["account"]["autoAdvance"] is False
    assert len(report["placement"]["answers"]) == 20
    assert set(report["placement"]["answers"][0]) == {"questionNumber", "text", "choice", "skipped"}
    assert [item["questionNumber"] for item in report["placement"]["answers"]] == list(range(1, 21))
    assert len(report["wordProgress"]) == 15
    assert all(item["wordId"].startswith("a1-") for item in report["wordProgress"])
    assert len(report["learningSessions"]) == 3
    assert {item["category"] for item in report["learningSessions"]} == {None, "jedzenie"}
    assert sorted(len(item["answers"]) for item in report["learningSessions"]) == [0, 5, 10]
    for session in report["learningSessions"]:
        assert set(session) == {"active", "dictionaryVersion", "category", "timeZone", "endedByRequest", "wordIds", "answers"}
        assert all(set(item) == {"questionNumber", "text", "choice", "answeredAt"} for item in session["answers"])
    assert len(report["learningDays"]) == 1
    assert report["learningDays"][0]["timeZone"] == "Pacific/Kiritimati"
    assert email not in result.stdout + result.stderr and other_email.encode() not in payload

    second_target = Path(directory) / "second-account-export.json"
    assert export(other_account["id"], second_target).returncode == 0
    second = json.loads(second_target.read_bytes())
    assert second["account"]["email"] == other_email
    assert second["account"]["startingLevel"] == "C2"
    assert len(second["wordProgress"]) == 1
    assert second["wordProgress"][0]["wordId"].startswith("c2-")
    assert second["learningDays"] == []

    assert export(account["id"], target).returncode == 1
    assert target.read_bytes() == payload
    linked_target = Path(directory) / "linked-export.json"
    linked_target.symlink_to(target)
    assert export(account["id"], linked_target).returncode == 1
    assert linked_target.is_symlink() and target.read_bytes() == payload
    invalid_target = Path(directory) / "invalid-export.json"
    assert export("invalid", invalid_target).returncode == 2
    assert not invalid_target.exists()
    missing = Path(directory) / "missing-account-export.json"
    assert export(str(uuid.uuid4()), missing).returncode == 3
    assert not missing.exists()
    competing_target = Path(directory) / "wspólny-eksport.json"
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(export, account["id"], competing_target)
        second = pool.submit(export, other_account["id"], competing_target)
        outcomes = [first.result().returncode, second.result().returncode]
    assert sorted(outcomes) == [0, 1]
    expected_email = email if outcomes[0] == 0 else other_email
    assert json.loads(competing_target.read_bytes())["account"]["email"] == expected_email
    assert not list(Path(directory).glob(".verbulio-export-*.tmp"))


def exercise_email_confirmation(container, owner, other, anonymous, account, other_account):
    endpoint = ACCOUNT + "/email-confirmation"
    anonymous.request(endpoint + "/send", 401, "POST")
    owner.request(endpoint + "/send", 403, "POST", include_local_client=False)
    assert owner.request(endpoint + "/send", 503, "POST")["code"] == "confirmation_delivery_unavailable"
    token = uuid.uuid4().hex + uuid.uuid4().hex[:11]
    digest = hashlib.sha256(token.encode()).hexdigest()

    def sql(statement):
        return subprocess.check_output(
            ["docker", "exec", container, "psql", "-U", "postgres", "-d", "verbulio", "-At",
             "-v", "ON_ERROR_STOP=1", "-c", statement], text=True, timeout=30
        ).strip()

    owner_id = uuid.UUID(account["id"])
    peer_id = uuid.UUID(other_account["id"])
    access = ACCOUNT + "/learning/access"
    categories = ACCOUNT + "/learning/categories"
    anonymous.request(access, 401)
    grace = owner.request(access)
    assert grace["blocked"] is False and grace["confirmationDeadline"]
    started = owner.request(ACCOUNT_LEARNING, method="POST")
    session_path = f"{ACCOUNT_LEARNING}/{started['id']}"
    submission = pilot_answer(started["question"])
    submission_key = str(uuid.uuid4())
    sql(f"UPDATE accounts SET created_at = now() - interval '7 days' WHERE id = '{owner_id}'")
    assert owner.request(access)["blocked"] is True
    assert other.request(access)["blocked"] is False
    for method, route, body in [
        ("GET", categories, None),
        ("POST", ACCOUNT_LEARNING, None),
        ("GET", session_path, None),
        ("POST", session_path + "/answers", submission),
        ("POST", session_path + "/end", None),
    ]:
        assert owner.request(route, 403, method, body, submission_key)["code"] == "email_confirmation_required"
    assert owner.request(ACCOUNT + "/settings/account")["emailConfirmed"] is False
    sql(f"UPDATE accounts SET email_confirmation_digest = decode('{digest}', 'hex'), "
        f"email_confirmation_expires_at = now() + interval '1 minute' WHERE id = '{owner_id}'")
    path = endpoint + "/confirm"
    payload = {"token": token}
    anonymous.request(path, 405)
    anonymous.request(path, 403, "POST", payload, include_local_client=False)
    anonymous.request(path, 400, "POST", {"token": "invalid"})
    anonymous.request(path, 204, "POST", payload)
    assert anonymous.request(path, 400, "POST", payload)["code"] == "invalid_confirmation_token"
    assert sql(f"SELECT email_confirmed_at IS NOT NULL FROM accounts WHERE id = '{owner_id}'") == "t"
    assert sql(f"SELECT email_confirmed_at IS NULL FROM accounts WHERE id = '{peer_id}'") == "t"
    contact = ACCOUNT + "/settings/account"
    assert owner.request(contact)["emailConfirmed"] is True
    assert owner.request(access) == {"confirmationDeadline": None, "blocked": False}
    assert isinstance(owner.request(categories), list)
    assert owner.request(session_path) == started
    assert other.request(contact)["emailConfirmed"] is False
    print("Account confirmation HTTPS endpoint, replay rejection and disabled delivery passed.")


def exercise_password_reset(container, anonymous, account_browser, account, email):
    request_path = ACCOUNT + "/password-reset/request"
    address = {"email": email}
    anonymous.request(request_path, 403, "POST", address, include_local_client=False)
    for candidate in (address, {"email": "unknown-reset@example.invalid"}):
        assert anonymous.request(request_path, 503, "POST", candidate)["code"] == "password_reset_delivery_unavailable"

    path = ACCOUNT + "/password-reset/complete"
    token = uuid.uuid4().hex + uuid.uuid4().hex[:11]
    digest = hashlib.sha256(token.encode()).hexdigest()
    owner = uuid.UUID(account["id"])
    subprocess.run(
        ["docker", "exec", container, "psql", "-U", "postgres", "-d", "verbulio", "-q",
         "-v", "ON_ERROR_STOP=1", "-c",
         f"UPDATE accounts SET password_reset_digest = decode('{digest}', 'hex'), "
         f"password_reset_expires_at = now() + interval '1 minute' WHERE id = '{owner}'"],
        check=True, timeout=30
    )

    assert account_browser.request(ACCOUNT + "/session") == account
    password = "Synthetic replacement password!"
    payload = {"token": token, "password": password}
    anonymous.request(path, 405)
    anonymous.request(path, 403, "POST", payload, include_local_client=False)
    assert anonymous.request(path, 400, "POST", {**payload, "password": "short"})["code"] == "invalid_new_password"
    assert anonymous.request(path, 400, "POST", {**payload, "token": "invalid"})["code"] == "invalid_password_reset_token"
    _, headers = anonymous.request(path, 204, "POST", payload, include_cookie_headers=True)
    assert not any(header.startswith("verbulio.local-account=") for header in headers)
    assert anonymous.request(path, 400, "POST", payload)["code"] == "invalid_password_reset_token"
    account_browser.request(ACCOUNT + "/session", 401)
    anonymous.request(ACCOUNT + "/login", 401, "POST", {"email": email, "password": "local fixture password!"})
    assert anonymous.request(ACCOUNT + "/login", 200, "POST", {"email": email, "password": password}) == account
    outcomes = [anonymous.request(path, (400, 429), "POST", payload) for _ in range(13)]
    assert outcomes[-1] is None
    print("Password reset HTTPS endpoint, one-time token, old session revocation and route limit passed.")


def exercise_account_deletion(command, env, container, owner, other, anonymous, login, account, other_account, placement):
    def postgres(*args):
        return subprocess.check_output(["docker", "exec", container, *args], text=True, timeout=30).strip()

    def sql(database, statement):
        return postgres("psql", "-U", "postgres", "-d", database, "-At", "-v", "ON_ERROR_STOP=1", "-c", statement)

    endpoint = ACCOUNT + "/delete"
    owner_id = account["id"]
    peer_id = other_account["id"]
    placement_id = placement.rsplit("/", 1)[-1]
    subject = {"password": login["password"]}
    anonymous.request(endpoint, 401, "POST", subject)
    # The earlier rotation race may leave its original browser with a stale cookie.
    owner = Browser(owner.base, owner.tls)
    assert owner.request(ACCOUNT + "/login", 200, "POST", login) == account
    second = Browser(owner.base, owner.tls)
    assert second.request(ACCOUNT + "/login", 200, "POST", login) == account
    owner.request(endpoint, 403, "POST", subject, include_local_client=False)
    assert owner.request(endpoint, 403, "POST", {"password": "wrong password"})["code"] == "invalid_account_password"
    owner.request(endpoint, 400, "POST", {**subject, "ownerId": peer_id})

    inspection = f"""
        SELECT
            (SELECT count(*) FROM accounts WHERE id = '{owner_id}'),
            (SELECT count(*) FROM account_sessions WHERE account_id = '{owner_id}'),
            (SELECT count(*) FROM learning_sessions WHERE owner_id = '{owner_id}'),
            (SELECT count(*) FROM word_progress WHERE owner_id = '{owner_id}'),
            (SELECT count(*) FROM learning_days WHERE owner_id = '{owner_id}'),
            (SELECT count(*) FROM guest_placement_tests WHERE id = '{placement_id}'),
            (SELECT count(*) FROM accounts WHERE id = '{peer_id}');
    """
    before = sql("verbulio", inspection)
    assert all(int(count) > 0 for count in before.split("|"))
    dump = "/tmp/verbulio-deletion-fixture.dump"
    postgres("pg_dump", "-U", "postgres", "-d", "verbulio", "-Fc", "-f", dump)
    sql("verbulio_deletions", "ALTER TABLE verified_account_deletions RENAME TO unavailable_for_test")
    try:
        assert owner.request(endpoint, 503, "POST", subject)["code"] == "account_deletion_unavailable"
        assert sql("verbulio", inspection) == before
    finally:
        sql("verbulio_deletions", "ALTER TABLE unavailable_for_test RENAME TO verified_account_deletions")

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        deletion = pool.submit(owner.request, endpoint, 204, "POST", subject)
        rotation = pool.submit(second.request, ACCOUNT + "/login", (200, 401, 409), "POST", login)
        deletion.result(timeout=15)
        rotation.result(timeout=15)
    for browser in (owner, second):
        browser.request(ACCOUNT + "/session", 401)
    owner.request(ACCOUNT + "/login", 401, "POST", login)
    assert other.request(ACCOUNT + "/session") == other_account
    after = "0|0|0|0|0|0|1"
    assert sql("verbulio", inspection) == after
    assert sql("verbulio_deletions", "SELECT account_id FROM verified_account_deletions") == owner_id

    postgres("createdb", "-U", "postgres", "verbulio_restore")
    postgres("pg_restore", "-U", "postgres", "-d", "verbulio_restore", "--exit-on-error", dump)
    assert sql("verbulio_restore", inspection) == before
    restore_connection = env["ConnectionStrings__Learning"].replace("Database=verbulio;", "Database=verbulio_restore;")
    assert restore_connection != env["ConnectionStrings__Learning"]
    restore_env = env | {"ConnectionStrings__Learning": restore_connection}
    for _ in range(2):
        subprocess.run([*command, "--replay-account-deletions"], env=restore_env, cwd=ROOT, timeout=20, check=True)
        assert sql("verbulio_restore", inspection) == after
    print("Account deletion and two idempotent replays on a restored PostgreSQL snapshot passed.")


def stop(server):
    server.terminate()
    server.wait(timeout=10)


def run(dotnet):
    with socket.socket() as reserve:
        reserve.bind(("127.0.0.1", 0))
        port = reserve.getsockname()[1]
    base = f"https://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory(prefix="verbulio-learning-") as directory:
        cert = Path(directory) / "localhost.crt"
        key_file = Path(directory) / "localhost.key"
        config = Path(directory) / "localhost.cnf"
        config.write_text("""[req]
distinguished_name = name
x509_extensions = extensions
prompt = no
[name]
CN = 127.0.0.1
[extensions]
subjectAltName = IP:127.0.0.1
basicConstraints = critical,CA:TRUE
""", encoding="utf-8")
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
             "-keyout", str(key_file), "-out", str(cert), "-config", str(config)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
        )
        tls = ssl.create_default_context(cafile=str(cert))
        env = {
            **os.environ,
            "ASPNETCORE_URLS": base,
            "ASPNETCORE_ENVIRONMENT": "Development",
            "LearningKeyDirectory": directory,
            "ASPNETCORE_Kestrel__Certificates__Default__Path": str(cert),
            "ASPNETCORE_Kestrel__Certificates__Default__KeyPath": str(key_file),
        }
        dll = ROOT / "Verbulio.Api/bin/Release/net10.0/Verbulio.Api.dll"
        command = [dotnet, str(dll)]
        deletion_container = os.environ.get("VERBULIO_POSTGRES_CONTAINER")
        if deletion_container:
            assert env.get("ConnectionStrings__AccountDeletionJournal")
            subprocess.run(["docker", "exec", deletion_container, "createdb", "-U", "postgres",
                            "verbulio_deletions"], check=True, timeout=15)
        subprocess.run([*command, "--migrate"], env=env, cwd=ROOT, check=True)
        with open(Path(directory) / "api.log", "w+", encoding="utf-8") as log:
            server = subprocess.Popen(command, env=env, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
            try:
                wait_ready(server, base, tls)
                owner, other, anonymous = Browser(base, tls), Browser(base, tls), Browser(base, tls)
                anonymous.request(SESSION, status=401, method="POST")
                owner.request(IDENTITY, status=204, method="POST")
                other.request(IDENTITY, status=204, method="POST")
                session = owner.request(SESSION, method="POST")
                resource = f"{SESSION}/{session['id']}"
                assert owner.request(SESSION, method="POST") == session
                for browser, denied in [(anonymous, 401), (other, 404)]:
                    browser.request(resource, status=denied)
                    browser.request(resource + "/answers", denied, "POST",
                                    answer(session["question"]), str(uuid.uuid4()))
                    browser.request(resource + "/end", denied, "POST")
                owner.request(resource + "/answers", 400, "POST",
                              {**answer(session["question"]), "unexpected": True}, str(uuid.uuid4()))
                assert owner.request(resource) == session

                first = session["question"]
                submission = answer(first, correct=False)
                key = str(uuid.uuid4())
                with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                    responses = [
                        pool.submit(owner.request, resource + "/answers", 200, "POST", submission, key)
                        for _ in range(2)
                    ]
                accepted = responses[0].result()
                assert accepted == responses[1].result()
                assert accepted["feedback"]["progress"]["changedReview"]["box"] == "OneDay"
                owner.request(resource + "/answers", 422, "POST", answer(first), key)
                owner.request(resource + "/answers", 409, "POST", submission, str(uuid.uuid4()))

                placement = start_placement(owner, other, anonymous)
                stop(server)
                server = subprocess.Popen(command, env=env, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
                wait_ready(server, base, tls)
                unfinished_data = registration_data(placement[0], uuid.uuid4().hex + "@example.invalid")
                owner.request(REGISTRATION, 409, "POST", unfinished_data)
                finish_placement(owner, *placement)
                email, account, other_email, other_account = exercise_registration(owner, other, anonymous, placement[0])
                login = start_account_session(owner, other, anonymous, email, account)
                exercise_account_learning(owner, other, anonymous, login, account, other_email, other_account,
                                          bool(env.get("ConnectionStrings__AccountDeletionJournal", "").strip()))
                exercise_account_export(command, env, directory, account, email, other_account, other_email)
                if container := env.get("VERBULIO_POSTGRES_CONTAINER"):
                    exercise_email_confirmation(container, owner, other, anonymous, account, other_account)
                assert owner.request(resource) == accepted["session"]
                assert owner.request(resource + "/answers", 200, "POST", submission, key) == accepted

                current = accepted["session"]
                for _ in range(2):
                    current = owner.request(resource + "/answers", 200, "POST",
                                            answer(current["question"]), str(uuid.uuid4()))["session"]
                assert current["question"]["text"] == TRANSLATIONS[first["text"]]
                final = owner.request(resource + "/answers", 200, "POST",
                                      answer(current["question"]), str(uuid.uuid4()))
                assert final["feedback"]["progress"]["changedReview"] is None
                assert final["session"]["summary"] == {
                    "firstTryCorrect": 2, "wordCount": 3, "wordsResolved": 3, "completed": True,
                }
                owner.request(SESSION, 409, "POST")

                partial = other.request(SESSION, method="POST")
                partial_resource = f"{SESSION}/{partial['id']}"
                other.request(partial_resource + "/answers", 200, "POST",
                              answer(partial["question"]), str(uuid.uuid4()))
                ended = other.request(partial_resource + "/end", 200, "POST")
                assert ended["question"] is None
                assert ended["summary"]["wordsResolved"] == 1
                assert not ended["summary"]["completed"]
                assert other.request(SESSION, method="POST")["summary"]["wordCount"] == 2

                stop(server)
                server = subprocess.Popen(command, env=env, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
                wait_ready(server, base, tls)
                finish_account_session(owner, login, account, other, other_email, other_account)

                if deletion_container and not os.environ.get("VERBULIO_PREVIOUS_API_DLL"):
                    stop(server)
                    server = subprocess.Popen(command, env=env, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
                    wait_ready(server, base, tls)
                    exercise_account_deletion(command, env, deletion_container, owner, other, anonymous, login,
                                              account, other_account, placement[0])
                    assert "Account deletion journal unavailable" in (Path(directory) / "api.log").read_text(
                        encoding="utf-8"
                    )

                if container := env.get("VERBULIO_POSTGRES_CONTAINER"):
                    stop(server)
                    server = subprocess.Popen(command, env=env, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
                    wait_ready(server, base, tls)
                    exercise_password_reset(container, anonymous, other, other_account, other_email)
                    security_log = (Path(directory) / "api.log").read_text(encoding="utf-8")
                    assert "Account password reset completed" in security_log
                    assert "Account link rate limit reached" in security_log

                if previous_api := os.environ.get("VERBULIO_PREVIOUS_API_DLL"):
                    stop(server)
                    server = subprocess.Popen([dotnet, previous_api], env=env, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
                    wait_ready(server, base, tls)
                    claimed_test = placement[0]
                    owner.request(claimed_test + "/restart", 404, "POST")
                    assert owner.request(claimed_test)["test"]["result"] == "A1"
                    print("Previous API rollback check passed on migrated PostgreSQL with a claimed test.")
            except Exception:
                log.seek(0)
                print(log.read(), file=sys.stderr)
                raise
            finally:
                stop(server)
            log.seek(0)
            audit = log.read()
            assert "Account login rejected" in audit
            assert "Account login attempt rate limit reached" in audit
            assert "Account session authorization denied" in audit
            assert email.lower() not in audit.lower()
            assert "local fixture password!" not in audit.lower()

    print("PostgreSQL learning, placement, registration and account-session integration passed: authorization, restart, duplicate submission, completion and partial progress.")


if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv) > 1 else "dotnet")
