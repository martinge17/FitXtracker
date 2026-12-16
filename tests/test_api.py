import asyncio
import base64
import json
import os
import tempfile
import unittest
from functools import partial
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from httpx import AsyncClient

from fitxtracker.api import app


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.upstream = httpx.Response(200, json=[])
        self.enterContext(patch.dict(os.environ, {
            "FITX_SESSION": "test-session", "FITX_USERNAME": "", "FITX_PASSWORD": "",
        }))
        self.enterContext(patch(
            "fitxtracker.api.httpx.AsyncClient",
            side_effect=partial(
                httpx.AsyncClient, transport=httpx.MockTransport(self.handle_request)
            ),
        ))
        self.client = self.enterContext(TestClient(app))

    async def handle_request(self, request):
        self.requests.append(request)
        await asyncio.sleep(0)
        response = self.upstream.pop(0) if isinstance(self.upstream, list) else self.upstream
        if isinstance(response, Exception):
            raise response
        return response

    def use_credentials(self):
        os.environ.update({
            "FITX_SESSION": "",
            "FITX_USERNAME": "test@example.com",
            "FITX_PASSWORD": "test-password",
        })

    def login_response(self):
        return httpx.Response(200, json={"access_token": "not-the-cookie"}, headers={
            "Set-Cookie": "SESSION=renewed-session; Path=/; Secure; HttpOnly; SameSite=strict",
        })

    def test_health_needs_no_credentials_or_upstream(self):
        os.environ.update({"FITX_SESSION": "", "FITX_USERNAME": "", "FITX_PASSWORD": ""})
        self.upstream = httpx.ConnectError("FitX is unavailable")
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})
        self.assertEqual(self.requests, [])

    def test_login_and_renewal_logs_exclude_secrets(self):
        self.use_credentials()
        self.upstream = [self.login_response(), httpx.Response(401),
                         self.login_response(), httpx.Response(200, json=[])]
        with self.assertLogs("uvicorn.error.fitxtracker", level="INFO") as captured:
            self.assertEqual(self.client.get("/studios/1292144220/utilization/today").status_code, 200)
        logs = "\n".join(captured.output)
        self.assertIn("FitX login succeeded", logs)
        self.assertIn("Renewing FitX session", logs)
        for secret in ("test@example.com", "test-password", "renewed-session", "not-the-cookie"):
            self.assertNotIn(secret, logs)
        authorization = self.requests[0].headers["authorization"]
        self.assertNotIn(authorization, logs)

    def test_failure_logs_exclude_upstream_content(self):
        for upstream in (
            httpx.Response(500, text="private upstream details"),
            httpx.ReadTimeout("private upstream details"),
            httpx.ConnectError("private upstream details"),
            httpx.Response(200, json={"private upstream details": "test-session"}),
        ):
            with self.subTest(upstream=upstream):
                self.upstream = upstream
                with self.assertLogs("uvicorn.error.fitxtracker", level="WARNING") as captured:
                    self.assertIn(self.client.get("/studios/1292144220/utilization/today").status_code, (502, 504))
                logs = "\n".join(captured.output)
                self.assertIn("today", logs)
                self.assertNotIn("private upstream details", logs)
                self.assertNotIn("test-session", logs)

    def test_routes_preserve_data_and_forward_requests(self):
        today = [{
            "startTime": "2026-10-10T10:00:00.000+02:00[Europe/Berlin]",
            "endTime": "2026-10-10T11:00:00.000+02:00[Europe/Berlin]",
            "current": True,
            "percentage": 23,
            "additionalField": "preserved",
        }]
        week = {"days": {"MONDAY": [{
            "startTime": "23:00:00", "endTime": "00:00:00", "percentage": 5,
        }]}}
        for path, payload in (("today", today), ("historic/week", week)):
            with self.subTest(path=path):
                self.upstream = httpx.Response(200, json=payload)
                response = self.client.get(f"/studios/1292144220/utilization/{path}")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), payload)
                request = self.requests[-1]
                self.assertEqual(str(request.url),
                                 f"https://mein.fitx.de/nox/v1/studios/1292144220/utilization/v2/{path}")
                self.assertEqual(request.headers["cookie"], "SESSION=test-session")
                self.assertEqual(request.headers["x-tenant"], "fitx")
                self.assertEqual(request.headers["x-nox-client-type"], "WEB")
                self.assertEqual(request.headers["x-ms-web-context"],
                                 "/studio/Zml0eDoxMjkyMTQ0MjIw")
                self.assertEqual(request.headers["x-public-facility-group"],
                                 "FITXDE-7B7DAC63E1744DE797245D6E314CD8F6")
                self.assertNotIn("set-cookie", response.headers)

    def test_studio_path_parameter_selects_another_gym(self):
        for path in ("today", "historic/week"):
            with self.subTest(path=path):
                self.upstream = httpx.Response(200, json=[] if path == "today" else {"days": {}})
                response = self.client.get(f"/studios/424242/utilization/{path}")
                self.assertEqual(response.status_code, 200)
                request = self.requests[-1]
                self.assertEqual(str(request.url),
                                 f"https://mein.fitx.de/nox/v1/studios/424242/utilization/v2/{path}")
                self.assertEqual(request.headers["x-ms-web-context"],
                                 "/studio/" + base64.b64encode(b"fitx:424242").decode())

    def test_non_numeric_studio_path_is_rejected_without_upstream(self):
        for url, status in (("/studios/abc/utilization/today", 422),
                            ("/studios/123;inject/utilization/today", 422),
                            ("/studios/123%2F..%2F/utilization/today", 404)):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, status)
        self.assertEqual(self.requests, [])

    def test_studios_returns_name_and_id_only(self):
        self.upstream = httpx.Response(200, json={"content": [
            {"name": "FitX Hamburg-Altona", "magiclineId": 1292144220,
             "externalId": "fitx:1292144220", "address": {"city": "Hamburg"}},
            {"name": "FitX Aachen-Europaplatz", "magiclineId": 1524514070},
        ], "totalElements": 2})
        response = self.client.get("/studios")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [
            {"name": "FitX Hamburg-Altona", "id": 1292144220},
            {"name": "FitX Aachen-Europaplatz", "id": 1524514070},
        ])
        request = self.requests[-1]
        self.assertEqual(str(request.url),
                         "https://mein.fitx.de/studio-api/v1/public/studios/forwhitelabelportal")
        self.assertEqual(request.headers["cookie"], "SESSION=test-session")

    def test_studios_invalid_payload(self):
        self.upstream = httpx.Response(200, json={"content": [{"name": "x"}]})
        self.assertEqual(self.client.get("/studios").status_code, 502)

    def test_checkin_history_forwards_range_and_preserves_entries(self):
        entry = {
            "date": "2026-12-02",
            "checkinTime": "2026-12-02T22:40:41.769+01:00[Europe/Berlin]",
            "checkoutTime": "2026-12-03T00:10:33.861+01:00[Europe/Berlin]",
            "studioName": "FitX Hamburg-Altona",
            "extraField": "preserved",
        }
        self.upstream = httpx.Response(200, json=[entry])
        response = self.client.get("/checkin/history?from=2024-12-11&to=2026-12-11")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [entry])
        request = self.requests[-1]
        self.assertEqual(str(request.url),
                         "https://mein.fitx.de/nox/v1/studios/checkin/history/"
                         "report?from=2024-12-11&to=2026-12-11")
        self.assertEqual(request.headers["cookie"], "SESSION=test-session")

    def test_checkin_history_rejects_bad_ranges_without_upstream(self):
        for url in ("/checkin/history",
                    "/checkin/history?from=notadate&to=2026-12-11",
                    "/checkin/history?from=2026-12-11&to=2024-12-11"):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 422)
        self.assertEqual(self.requests, [])

    def test_earliest_checkin_date(self):
        self.upstream = httpx.Response(200, json={"value": "2024-12-11"})
        response = self.client.get("/checkin/history/earliest-date")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"value": "2024-12-11"})
        self.assertEqual(str(self.requests[-1].url),
                         "https://mein.fitx.de/nox/v1/studios/checkin/history/earliest-possible-date")

    def test_credentials_can_come_from_secret_files(self):
        with tempfile.TemporaryDirectory() as secrets_dir:
            user_file = os.path.join(secrets_dir, "fitx_username")
            pass_file = os.path.join(secrets_dir, "fitx_password")
            with open(user_file, "w") as handle:
                handle.write("file-user@example.com\n")
            with open(pass_file, "w") as handle:
                handle.write("file-password\n")
            os.environ.update({
                "FITX_SESSION": "", "FITX_USERNAME": "env-user", "FITX_PASSWORD": "env-pass",
                "FITX_USERNAME_FILE": user_file, "FITX_PASSWORD_FILE": pass_file,
            })
            self.upstream = [self.login_response(), httpx.Response(200, json=[])]
            self.assertEqual(self.client.get("/studios/1292144220/utilization/today").status_code, 200)
        login_request = self.requests[0]
        self.assertEqual(json.loads(login_request.content), {
            "username": "file-user@example.com", "password": "file-password",
        })

    def test_unreadable_secret_file_is_rejected_without_upstream(self):
        os.environ.update({"FITX_SESSION": "", "FITX_USERNAME": "", "FITX_PASSWORD": "",
                           "FITX_SESSION_FILE": "/nonexistent/fitx_session"})
        self.assertEqual(self.client.get("/studios/1292144220/utilization/today").status_code, 503)
        self.assertEqual(self.requests, [])

    def test_missing_or_invalid_session_does_not_call_fitx(self):
        for session in ("", "bad\r\nheader", "bad;another=cookie", "non-ascii-ä"):
            with self.subTest(session=session):
                os.environ["FITX_SESSION"] = session
                self.assertEqual(self.client.get("/studios/1292144220/utilization/today").status_code, 503)
        self.assertEqual(self.requests, [])

    def test_upstream_failures_are_sanitized_and_redirects_not_followed(self):
        for status in (302, 401, 403, 429, 500):
            with self.subTest(status=status):
                self.upstream = httpx.Response(
                    status, text="private upstream details",
                    headers={"Location": "https://example.com/login"},
                )
                self.requests.clear()
                response = self.client.get("/studios/1292144220/utilization/today")
                self.assertEqual(response.status_code, 502)
                self.assertNotIn("private upstream details", response.text)
                self.assertNotIn("test-session", response.text)
                self.assertEqual(len(self.requests), 1)
                if status in (302, 401, 403):
                    self.assertIn("update FITX_SESSION", response.json()["detail"])

    def test_network_errors(self):
        for error, status in ((httpx.ReadTimeout("secret"), 504),
                              (httpx.ConnectError("secret"), 502)):
            with self.subTest(error=type(error)):
                self.upstream = error
                response = self.client.get("/studios/1292144220/utilization/today")
                self.assertEqual(response.status_code, status)
                self.assertNotIn("secret", response.text)

    def test_invalid_json_and_unexpected_shapes(self):
        for path, content in (
            ("today", b"<html>Login</html>"),
            ("today", b'{}'),
            ("today", b'[{"startTime":"a","endTime":"b","percentage":101,"current":true}]'),
            ("today", b'[{"startTime":"a","endTime":"b","percentage":5,"current":"true"}]'),
            ("historic/week", b'{"days":{"MONDAY":[{}]}}'),
        ):
            with self.subTest(path=path, content=content):
                self.upstream = httpx.Response(200, content=content)
                self.assertEqual(self.client.get(f"/studios/1292144220/utilization/{path}").status_code, 502)

    def test_each_local_request_fetches_fresh_data(self):
        self.client.get("/studios/1292144220/utilization/today")
        self.client.get("/studios/1292144220/utilization/today")
        self.assertEqual(len(self.requests), 2)

    def test_login_matches_capture_and_session_is_reused_across_routes(self):
        self.use_credentials()
        self.upstream = [self.login_response(), httpx.Response(200, json=[]),
                         httpx.Response(200, json={"days": {}})]
        self.assertEqual(self.client.get("/studios/1292144220/utilization/today").json(), [])
        self.assertEqual(self.client.get("/studios/1292144220/utilization/historic/week").json(), {"days": {}})
        login_request, *data_requests = self.requests
        self.assertEqual(login_request.method, "POST")
        self.assertEqual(str(login_request.url), "https://mein.fitx.de/login")
        self.assertEqual(json.loads(login_request.content), {
            "username": "test@example.com", "password": "test-password",
        })
        expected_auth = base64.b64encode(b"test@example.com:test-password").decode()
        self.assertEqual(login_request.headers["authorization"], f"Basic {expected_auth}")
        self.assertEqual(login_request.headers["x-ms-web-context"], "")
        self.assertEqual(login_request.headers["Origin"], "https://mein.fitx.de")
        self.assertEqual(login_request.headers["Cookie"], "")
        for request in data_requests:
            self.assertEqual(request.headers["Cookie"], "SESSION=renewed-session")
            self.assertNotIn("authorization", request.headers)
        self.assertEqual(self.upstream, [])

    def test_expired_session_is_renewed_once(self):
        self.use_credentials()
        os.environ["FITX_SESSION"] = "expired-session"
        for status in (401, 403, 302):
            with self.subTest(status=status):
                app.state.session = None
                self.requests.clear()
                self.upstream = [
                    httpx.Response(status, headers={"Location": "https://example.com/login"}),
                    self.login_response(), httpx.Response(200, json=[]),
                ]
                self.assertEqual(self.client.get("/studios/1292144220/utilization/today").status_code, 200)
                self.assertEqual([r.method for r in self.requests], ["GET", "POST", "GET"])
                self.assertEqual(self.requests[0].headers["Cookie"], "SESSION=expired-session")
                self.assertEqual(self.requests[-1].headers["Cookie"], "SESSION=renewed-session")

    def test_rejected_renewal_does_not_loop(self):
        self.use_credentials()
        self.upstream = [self.login_response(), httpx.Response(401),
                         self.login_response(), httpx.Response(401)]
        response = self.client.get("/studios/1292144220/utilization/today")
        self.assertEqual(response.status_code, 502)
        self.assertEqual(len(self.requests), 4)
        self.assertIsNone(app.state.session)

    def test_login_failures_are_sanitized(self):
        self.use_credentials()
        for upstream, status in (
            (httpx.Response(401, text="private credentials"), 502),
            (httpx.Response(403), 502),
            (httpx.Response(302, headers={"Location": "https://example.com/login"}), 502),
            (httpx.Response(500, text="private credentials"), 502),
            (httpx.Response(200, json={"access_token": "not-a-session-cookie"}), 502),
            (httpx.Response(200, headers={"Set-Cookie": 'SESSION="bad value"; Path=/'}), 502),
            (httpx.ReadTimeout("private credentials"), 504),
            (httpx.ConnectError("private credentials"), 502),
        ):
            with self.subTest(upstream=upstream):
                self.requests.clear()
                self.upstream = upstream
                response = self.client.get("/studios/1292144220/utilization/today")
                self.assertEqual(response.status_code, status)
                self.assertEqual(len(self.requests), 1)
                self.assertIsNone(app.state.session)
                self.assertNotIn("private credentials", response.text)
                self.assertNotIn("test-password", response.text)
                self.assertNotIn("set-cookie", response.headers)

    def test_partial_credentials_do_not_attempt_login(self):
        for username, password in (("", "password"), ("user", "")):
            with self.subTest(username=username):
                os.environ.update({"FITX_SESSION": "", "FITX_USERNAME": username,
                                   "FITX_PASSWORD": password})
                self.assertEqual(self.client.get("/studios/1292144220/utilization/today").status_code, 503)
        self.assertEqual(self.requests, [])

    def test_valid_manual_session_takes_precedence_over_credentials(self):
        self.use_credentials()
        os.environ["FITX_SESSION"] = "manual-session"
        self.assertEqual(self.client.get("/studios/1292144220/utilization/today").status_code, 200)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.requests[0].headers["Cookie"], "SESSION=manual-session")

    def test_non_auth_failure_does_not_trigger_login(self):
        self.use_credentials()
        os.environ["FITX_SESSION"] = "manual-session"
        for status in (429, 500):
            with self.subTest(status=status):
                self.requests.clear()
                self.upstream = httpx.Response(status)
                self.assertEqual(self.client.get("/studios/1292144220/utilization/today").status_code, 502)
                self.assertEqual(len(self.requests), 1)

    def test_concurrent_requests_share_login(self):
        self.use_credentials()
        self.upstream = [self.login_response(), httpx.Response(200, json=[]),
                         httpx.Response(200, json=[])]

        async def fetch_concurrently():
            async with AsyncClient(transport=httpx.ASGITransport(app),
                                   base_url="http://test") as client:
                return await asyncio.gather(client.get("/studios/1292144220/utilization/today"),
                                            client.get("/studios/1292144220/utilization/today"))

        responses = self.client.portal.call(fetch_concurrently)
        self.assertEqual([r.status_code for r in responses], [200, 200])
        self.assertEqual([r.method for r in self.requests], ["POST", "GET", "GET"])


if __name__ == "__main__":
    unittest.main()
