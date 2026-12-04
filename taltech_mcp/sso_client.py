"""One-shot Microsoft SSO client for the loopback TalTech gateway."""

import argparse
import json
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, HTTPServer
from time import monotonic
from urllib.parse import parse_qs, urlsplit

import httpx

from .entra import EntraSettings


class LoginError(Exception):
    pass


class Callback(BaseHTTPRequestHandler):
    def log_message(self, *_):
        # The callback URL contains an authorization code. Never access-log it.
        pass

    def do_GET(self):
        target = urlsplit(self.path)
        if (
            target.path != "/callback"
            or self.headers.get("Host") != f"localhost:{self.server.server_port}"
        ):
            self.send_error(404)
            return
        try:
            values = parse_qs(target.query, keep_blank_values=False, max_num_fields=16)
            if any(len(values.get(key, [])) > 1 for key in ("state", "code", "error")):
                raise ValueError
            state = values.get("state", [""])[0]
            if not compare_digest(state.encode(), self.server.expected_state.encode()):
                raise ValueError
            if ("code" in values) == ("error" in values):
                raise ValueError
        except ValueError:
            self.send_error(400, "Invalid authorization response")
            return
        self.server.authorization_result = {key: items[0] for key, items in values.items()}
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(b"Authorization response received. Return to your terminal.\n")


def receive_code(server: HTTPServer, state: str, timeout: int = 180):
    server.expected_state = state
    server.authorization_result = None
    deadline = monotonic() + timeout
    while server.authorization_result is None and (remaining := deadline - monotonic()) > 0:
        server.timeout = min(remaining, 1)
        server.handle_request()
    if server.authorization_result is None:
        raise LoginError("Sign-in timed out. Run the command again for a new link.")
    if "error" in server.authorization_result:
        raise LoginError("Microsoft declined the sign-in or consent. Check the browser message.")
    return server.authorization_result


class LoopbackServer(HTTPServer):
    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(3)
        return sock, addr


def obtain_access_token(app, settings: EntraSettings, callback_port: int) -> str:
    with LoopbackServer(("127.0.0.1", callback_port), Callback) as server:
        redirect = f"http://localhost:{server.server_port}/callback"
        flow = app.initiate_auth_code_flow(
            [f"api://{settings.audience}/{settings.scope}"],
            redirect_uri=redirect,
            response_mode="query",
        )
        uri = flow.get("auth_uri", "")
        endpoint = urlsplit(uri)
        if (
            endpoint.scheme != "https"
            or endpoint.netloc != "login.microsoftonline.com"
            or endpoint.path != f"/{settings.tenant_id}/oauth2/v2.0/authorize"
            or not isinstance(flow.get("state"), str)
        ):
            raise LoginError("Microsoft did not return the expected tenant authorization link.")
        print("Open this link on the same computer, then return here:\n" + uri, flush=True)
        result = app.acquire_token_by_auth_code_flow(flow, receive_code(server, flow["state"]))
    token = result.get("access_token")
    if not isinstance(token, str) or not token:
        raise LoginError("Microsoft did not issue an access token for this gateway.")
    return token


def gateway_report(token: str, port: int, check_moodle: bool) -> dict:
    with httpx.Client(
        base_url=f"http://127.0.0.1:{port}",
        headers={"Authorization": f"Bearer {token}"},
        follow_redirects=False,
        trust_env=False,
        timeout=15,
    ) as client:
        response = client.get("/v1/sources")
        response.raise_for_status()
        data = response.json()
        report = {"gateway_authenticated": True, "sources": {}}
        for name in ("moodle", "ois", "taltech"):
            report["sources"][name] = {"configured": data.get(name, {}).get("configured") is True}
        if check_moodle:
            report["moodle_read_status"] = client.get("/v1/moodle/courses").status_code
        return report


def main():
    parser = argparse.ArgumentParser(description="Authenticate to your local TalTech gateway.")
    parser.add_argument("--gateway-port", type=int, default=8765)
    parser.add_argument("--callback-port", type=int, default=8766)
    parser.add_argument(
        "--check-moodle", action="store_true", help="Check authorized course access."
    )
    args = parser.parse_args()
    if not 1 <= args.gateway_port <= 65535 or not 1 <= args.callback_port <= 65535:
        parser.error("Ports must be between 1 and 65535.")
    try:
        settings = EntraSettings.from_env()
        if settings is None:
            raise LoginError("Set the four TALTECH_ENTRA_* IDs for your registered applications.")
        try:
            from msal import PublicClientApplication
        except ImportError:
            raise LoginError("Install the sso extra: pip install '.[sso]'") from None
        app = PublicClientApplication(
            str(settings.client_id),
            authority=f"https://login.microsoftonline.com/{settings.tenant_id}",
            instance_discovery=False,
            timeout=10,
        )
        token = obtain_access_token(app, settings, args.callback_port)
        print(json.dumps(gateway_report(token, args.gateway_port, args.check_moodle), indent=2))
    except LoginError as exc:
        parser.exit(1, f"{exc}\n")
    except httpx.HTTPStatusError as exc:
        parser.exit(1, f"Gateway rejected the request (HTTP {exc.response.status_code}).\n")
    except (OSError, ValueError, httpx.HTTPError):
        parser.exit(1, "Sign-in or gateway check failed. Verify configuration and connectivity.\n")


if __name__ == "__main__":
    main()
