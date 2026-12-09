"""Password-protected WSGI entry point for a temporary remote test."""

import argparse
import hmac
import json
import os

from werkzeug.wrappers import Request, Response


class PrivatePreview:
    def __init__(self, application, username, password):
        if not isinstance(username, str) or not username or ":" in username:
            raise ValueError("A preview username without a colon is required.")
        if not isinstance(password, str) or not password:
            raise ValueError("A preview password is required.")
        self.application = application
        self.username = username.encode("utf-8")
        self.password = password.encode("utf-8")

    def __call__(self, environ, start_response):
        request = Request(environ)
        auth = request.authorization
        username = (auth.username or "").encode("utf-8") if auth and auth.type == "basic" else b""
        password = (auth.password or "").encode("utf-8") if auth and auth.type == "basic" else b""
        valid_user = hmac.compare_digest(username, self.username)
        valid_password = hmac.compare_digest(password, self.password)

        def private_response(status, headers, exc_info=None):
            headers = [(key, value) for key, value in headers if key.lower() != "cache-control"]
            headers += [("Cache-Control", "private, no-store"),
                        ("X-Content-Type-Options", "nosniff"),
                        ("Referrer-Policy", "same-origin")]
            return start_response(status, headers, exc_info)

        if not (valid_user and valid_password):
            response = Response("Sign in to the private PC deal desk test.\n", status=401,
                                headers={"WWW-Authenticate": 'Basic realm="PC deal desk", charset="UTF-8"'})
            return response(environ, private_response)
        # "same-site" includes sibling subdomains of a shared tunnel host, which are other origins.
        if request.path.startswith("/api/") and request.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
            return Response("Cross-site API requests are not allowed.\n", status=403)(environ, private_response)
        return self.application(environ, private_response)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--credentials-file", required=True)
    parser.add_argument("--port", type=int, default=5001)
    args = parser.parse_args()
    with open(args.credentials_file, encoding="utf-8") as source:
        credentials = json.load(source)
    from app import app, cached_scan, merge_into_scan_cache
    import alerts
    from waitress import serve

    if alerts.alerts_configured() and os.getenv("DISABLE_BACKGROUND_POLLER") != "1":
        alerts.start_background_poller(cached_scan, on_listings=merge_into_scan_cache)

    application = PrivatePreview(app, credentials.get("username"), credentials.get("password"))
    # Only the authenticated entry point is tunneled. Keep the origin on loopback.
    serve(application, host="127.0.0.1", port=args.port, threads=8, max_request_body_size=1024 * 1024)


if __name__ == "__main__":
    main()
