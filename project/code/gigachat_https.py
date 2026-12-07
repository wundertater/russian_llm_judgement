"""HTTPS client for the GigaChat OAuth and model APIs."""
import json
import ssl
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import (
    HTTPSHandler,
    HTTPRedirectHandler,
    Request,
    build_opener,
)


CA_FILE = Path(__file__).resolve().with_name("gigachat-ca.pem")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_gigachat(url, *, method, headers, body=None, timeout=60):
    """Send an HTTPS request and return the HTTP status and raw UTF-8 body."""
    parsed_url = urlsplit(url)
    if parsed_url.scheme != "https" or parsed_url.netloc not in {
        "ngw.devices.sberbank.ru:9443",
        "api.giga.chat",
    }:
        raise ValueError("Unexpected GigaChat HTTPS origin")

    context = ssl.create_default_context()
    context.load_verify_locations(cafile=str(CA_FILE))
    client = build_opener(HTTPSHandler(context=context), NoRedirect())

    query = Request(
        url,
        data=None if body is None else body.encode("utf-8"),
        headers=headers,
        method=method.upper(),
    )
    try:
        response = client.open(query, timeout=timeout)
    except HTTPError as error:
        response = error
    with response:
        return {
            "statusCode": response.code,
            "content": response.read().decode("utf-8", errors="replace"),
            "headers": {
                name.lower(): value for name, value in response.headers.items()
                if name.lower() in {
                    "x-request-id", "x-session-id", "x-client-id", "x-trace-id",
                    "x-correlation-id", "x-response-id", "rquid", "retry-after",
                }
            },
        }


def main():
    request = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    response = request_gigachat(
        request["url"],
        method=request["method"],
        headers=request["headers"],
        body=request.get("body"),
        timeout=request["timeoutSeconds"],
    )
    json.dump(response, sys.stdout)


if __name__ == "__main__":
    try:
        main()
    except (OSError, URLError, ValueError) as error:
        sys.stderr.write(str(error))
        sys.exit(1)
