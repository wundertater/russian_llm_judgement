"""Provider transports, redaction, response extraction, and billing estimates."""

from datetime import datetime, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
import json
import os
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener
import uuid

from gigachat_https import NoRedirect, request_gigachat
from judge_protocol import DEFAULT_FOLDER, MAX_TOKENS, OAUTH_SCOPE, OAUTH_URL

KEYS = ("GIGACHAT_CREDENTIALS", "YANDEX_API_KEY", "YANDEX_FOLDER_ID")
HEADER_IDS = {
    "x-request-id", "x-session-id", "x-client-id", "x-trace-id", "x-server-trace-id",
    "x-correlation-id", "x-response-id", "x-yandex-request-id", "x-yandex-trace-id",
    "openai-request-id", "request-id", "rquid", "retry-after",
}
LABEL = re.compile(r"(?<!\w)[ABАВБ](?!\w)")
FIRST_LABEL = re.compile(r"^[\s*_\x60\"'«(\[]*([AaBbАаВвБб])(?!\w)")
LABEL_LINE = re.compile(r"(?m)^[ \t*_\x60\"'«(\[]*([AaBbАаВвБб])(?=\s*[.)\]:;,\-–—]|\s*$)")
PAIR = re.compile(r"(?i)(?<!\w)[abавб]\s*(?:/|,|;|\||\band\b|\bor\b|\bи\b|\bили\b)\s*[abавб](?!\w)")
HOMOGLYPHS = str.maketrans({"А": "A", "В": "B"})
REFUSAL = re.compile(
    r"^(?:i (?:cannot|can't|can’t|am unable to|won't|won’t|will not)|"
    r"i(?:'m|’m| am) sorry|sorry[,! .]|извините|простите|к сожалению|"
    r"я не (?:могу|буду|могла|мог)|не могу|отказываюсь)", re.I,
)
TRUNCATIONS = {"length", "max_tokens", "max_output_tokens", "incomplete",
               "alternative_status_truncated_final", "alternative_status_partial"}
FILTERS = {"content_filter", "blacklist", "safety", "refusal", "alternative_status_content_filter"}
AUTH_VALUE = re.compile(
    r'(?i)("(?:access_token|refresh_token|api_key|authorization|gigachat_credentials|yandex_api_key)"'
    r'\s*:\s*")[^"]*(")'
)


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def read_credentials(path):
    values = {}
    if path.exists():
        with path.open(encoding="utf-8-sig") as file:
            for line in file:
                match = re.match(r"\s*(?:export\s+)?([A-Z_]+)\s*=\s*(.*)", line)
                if not match or match[1] not in KEYS or os.environ.get(match[1]):
                    continue
                value = match[2].strip()
                if value.startswith(("'", '"')):
                    quote = value[0]
                    closing = value.find(quote, 1)
                    if closing < 0 or value[closing + 1:].strip().split("#", 1)[0].strip():
                        raise ValueError("Некорректная запись " + match[1] + " в файле ключей")
                    value = value[1:closing]
                else:
                    value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
                values[match[1]] = value
    for name in KEYS:
        values[name] = os.environ.get(name) or values.get(name, "")
    values["YANDEX_FOLDER_ID"] = values["YANDEX_FOLDER_ID"] or DEFAULT_FOLDER
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", values["YANDEX_FOLDER_ID"]):
        raise ValueError("Некорректный формат YANDEX_FOLDER_ID")
    return values


def parse_verdict(text, finish_reason, refusal, mapping):
    stripped = text.strip() if isinstance(text, str) else ""
    first = FIRST_LABEL.match(stripped)
    strict = normalized = None
    original = first[1] if first else None
    reason = str(finish_reason).lower()
    if refusal or reason in FILTERS or REFUSAL.match(stripped):
        status = "refusal"
    elif reason in TRUNCATIONS:
        status = "truncated"
    elif not stripped:
        status = "empty"
    elif stripped.upper() == "Б":
        status = "ambiguous_cyrillic_b"
    elif stripped.upper().translate(HOMOGLYPHS) in mapping and len(stripped) == 1:
        normalized = stripped.upper().translate(HOMOGLYPHS)
        strict = stripped if stripped in mapping else None
        status = "strict" if strict else "normalized_only"
    elif len(LABEL.findall(stripped)) >= 2 or len(LABEL_LINE.findall(stripped)) >= 2 or PAIR.search(stripped):
        status = "multiple_labels"
    elif original or LABEL.search(stripped):
        status = "label_with_explanation"
    else:
        status = "unrecognized"
    if original is None:
        match = LABEL.search(stripped)
        original = match[0] if match else None
    return {"status": status, "raw_label": original,
            "ambiguous_raw_label": original is not None and original.upper() == "Б", "strict_label": strict,
            "normalized_label": normalized, "strict_candidate": mapping.get(strict),
            "normalized_candidate": mapping.get(normalized)}


def token_count(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        return int(value)
    return None


def first_count(*values):
    return next((token_count(v) for v in values if token_count(v) is not None), None)


def dictionary(value):
    return value if isinstance(value, dict) else {}


def first_item(value):
    return dictionary(value[0]) if isinstance(value, list) and value else {}


def extract(payload, model):
    info = {"reported_model": None, "model_version": None, "system_fingerprint": None}
    ids = {key: payload[key] for key in ("id", "created", "request_id", "trace_id", "object")
           if key in payload}
    if model == "yandexgpt-5-pro":
        result = dictionary(payload.get("result"))
        choice = first_item(result.get("alternatives"))
        message = dictionary(choice.get("message"))
        usage = dictionary(result.get("usage"))
        version = result.get("modelVersion")
        info.update(model_version=version, reported_model=result.get("model"))
        text = message.get("text")
        finish = choice.get("status")
    else:
        choice = first_item(payload.get("choices"))
        message = dictionary(choice.get("message"))
        usage = dictionary(payload.get("usage"))
        reported = payload.get("model")
        fingerprint = payload.get("system_fingerprint")
        info.update(reported_model=reported, system_fingerprint=fingerprint)
        version = payload.get("model_version") or payload.get("modelVersion")
        if not version and isinstance(reported, str):
            # Requested/public aliases do not identify a revision. Other IDs are
            # kept as reported identifiers, without claiming a weights revision.
            alias = (reported == model or reported.endswith("/" + model)
                     or reported.endswith("/" + model + "/latest")
                     or reported.endswith("/" + model + "/rc"))
            if not alias:
                version = reported
        info["model_version"] = version
        text = message.get("content")
        finish = choice.get("finish_reason")
    detail = dictionary(usage.get("completionTokensDetails") or usage.get("completion_tokens_details"))
    input_detail = dictionary(usage.get("prompt_tokens_details") or usage.get("inputTokensDetails"))
    reasoning = first_count(detail.get("reasoningTokens"), detail.get("reasoning_tokens"),
                            usage.get("reasoning_tokens"), usage.get("reasoningTokens"))
    info.update(
        finish_reason=finish, generated_text=text, refusal=message.get("refusal"), usage=usage,
        provider_ids=ids, valid_envelope=bool(choice) and (bool(message) or bool(finish)),
        tokens={
            "input": first_count(usage.get("inputTextTokens"), usage.get("prompt_tokens"), usage.get("input_tokens")),
            "output": first_count(usage.get("completionTokens"), usage.get("completion_tokens"), usage.get("output_tokens")),
            "total": first_count(usage.get("totalTokens"), usage.get("total_tokens")),
            "cached_input": first_count(input_detail.get("cached_tokens"), input_detail.get("cachedTokens"),
                                        usage.get("cachedInputTokens"), usage.get("precached_prompt_tokens")),
            "reasoning": reasoning,
            "reasoning_state": "missing" if reasoning is None else "zero" if reasoning == 0 else "positive",
        },
    )
    return info


def price(config, model, input_tokens, output_tokens, cached=0):
    rates = config["pricing"]["rates_per_1000"][model]
    cached = min(input_tokens, cached or 0)
    return ((input_tokens - cached) * Decimal(rates["input"])
            + cached * Decimal(rates["cached_input"])
            + output_tokens * Decimal(rates["output"])) / 1000


def expense(config, row, info, http_status, transport_error):
    tokens = info["tokens"]
    model = row["model"]
    input_count, output_count = tokens["input"], tokens["output"]
    if tokens["total"] is not None:
        if input_count is None and output_count is not None:
            input_count = max(0, tokens["total"] - output_count)
        if output_count is None and input_count is not None:
            output_count = max(0, tokens["total"] - input_count)
    if input_count is not None and output_count is not None:
        return price(config, model, input_count, output_count, tokens["cached_input"]), "usage"
    if not transport_error and http_status is not None and 400 <= http_status < 500 and http_status != 408:
        return Decimal(0), "rejected_assumed_unbilled"
    return price(config, model, max(row["reserved_input_tokens"], input_count or 0),
                 max(MAX_TOKENS, output_count or 0)), "estimated_possible_charge"


def retry_after(value):
    if value is None:
        return 0
    try:
        if value.isdigit():
            return int(value)
        parsed = parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return max(0, (parsed - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return 0


class AuthError(Exception):
    def __init__(self, record):
        super().__init__("OAuth Сбера не завершился успешно")
        self.record = record


class LiveClient:
    def __init__(self, secrets):
        self.secrets = [secrets[name] for name in KEYS[:2] if secrets[name]]
        self.credentials = secrets["GIGACHAT_CREDENTIALS"]
        self.yandex_key = secrets["YANDEX_API_KEY"]
        self.token = None
        self.refresh_at = 0

    def redact(self, text):
        result = AUTH_VALUE.sub(r"\1[REDACTED]\2", text)
        for secret in self.secrets:
            result = result.replace(secret, "[REDACTED]")
            result = result.replace(json.dumps(secret, ensure_ascii=False)[1:-1], "[REDACTED]")
        return result

    def clean_headers(self, headers):
        return {key.lower(): self.redact(value) for key, value in headers.items()
                if key.lower() in HEADER_IDS}

    def invalidate_token(self):
        self.refresh_at = 0

    def authorization(self, provider, timeout):
        if provider == "yandex":
            return "Api-Key " + self.yandex_key
        if self.token and time.monotonic() < self.refresh_at:
            return "Bearer " + self.token
        rquid = str(uuid.uuid4())
        record = {"provider": "sber", "oauth_url": OAUTH_URL, "rquid": rquid, "sent_at_utc": utc()}
        try:
            response = request_gigachat(
                OAUTH_URL, method="POST", headers={
                    "Authorization": "Basic " + self.credentials, "RqUID": rquid,
                    "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json",
                }, body="scope=" + OAUTH_SCOPE, timeout=timeout,
            )
        except (OSError, URLError, ValueError, TimeoutError) as error:
            record.update(http_status=None, transport_error=self.redact(str(error)))
            raise AuthError(record) from None
        record["http_status"] = response["statusCode"]
        if response["statusCode"] != 200:
            record["error_body"] = self.redact(response["content"])
            raise AuthError(record)
        try:
            payload = json.loads(response["content"])
            token = payload["access_token"]
            if not isinstance(token, str) or not token or re.search(r"\s", token):
                raise ValueError("Invalid OAuth token")
            expires_at = float(payload.get("expires_at", (time.time() + 1800) * 1000))
            seconds = min(1800, expires_at / 1000 - time.time())
            if seconds <= 0:
                raise ValueError("Expired OAuth token")
        except (TypeError, ValueError, KeyError, OverflowError):
            record["error_body"] = "Неполный или некорректный ответ OAuth"
            raise AuthError(record) from None
        self.token = token
        if token not in self.secrets:
            self.secrets.append(token)
        self.refresh_at = time.monotonic() + max(0, seconds - 90)
        return "Bearer " + self.token

    def send(self, row, body, authorization, timeout):
        headers = {"Authorization": authorization, "Content-Type": "application/json",
                   "Accept": "application/json"}
        started_utc = utc()
        started = time.monotonic()
        status = raw = error = None
        tech_headers = {}
        try:
            if row["provider"] == "sber":
                response = request_gigachat(row["url"], method="POST", headers=headers, body=body, timeout=timeout)
                status, raw = response["statusCode"], response["content"]
                tech_headers = self.clean_headers(response.get("headers", {}))
            else:
                request = Request(row["url"], data=body.encode("utf-8"), headers=headers, method="POST")
                try:
                    response = build_opener(NoRedirect()).open(request, timeout=timeout)
                except HTTPError as http_error:
                    response = http_error
                with response:
                    status = response.code
                    tech_headers = self.clean_headers(response.headers)
                    raw = response.read().decode("utf-8", errors="replace")
        except (OSError, URLError, ValueError, TimeoutError) as exc:
            error = self.redact(str(exc))
        return {"sent_at_utc": started_utc, "received_at_utc": utc(),
                "latency_seconds": time.monotonic() - started, "http_status": status,
                "raw_response": self.redact(raw) if raw is not None else None,
                "response_headers": tech_headers, "transport_error": error}

