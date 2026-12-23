"""Document understanding with a vision-language model served by Ollama.

The model looks at the first page images and the OCR text together and names
the sender, title, date and type the way a person reading the letter would:
the letterhead rather than a return-address line, never the recipient. It sees
nothing but the one document, so it cannot borrow from other files.

Document data only ever goes to the configured Ollama URL — by default the Ollama
container on the internal Docker network.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from django.conf import settings
from rapidfuzz import fuzz

from apps.processing.preferences import get_ollama_api_key, get_ollama_url

logger = logging.getLogger(__name__)

LIST_TIMEOUT = 10
# A proxy in front of Ollama ran out of patience, rather than Ollama itself.
GATEWAY_TIMEOUTS = {504, 522, 524}
# Shown in Settings as a starting point; any Ollama model works.
MAX_TAGS = 4
MAX_KNOWN_TAGS = 80  # existing tags offered to the model; more only cost time
MAX_ANSWER_TOKENS = 2048  # the answer is ~100 tokens; this only stops a runaway generation
MAX_CONTEXT_TOKENS = 32768  # the most an automatic retry asks for after "context too small"
# Shown in Settings as a starting point; any Ollama model works. "-instruct" variants answer
# directly, while reasoning ("thinking") variants spend minutes deliberating first.
SUGGESTED_MODELS = [
    ("qwen3-vl:4b-instruct", "Recommended for 8 GB servers: ≈1 min per document on 8 cores, 3.6 GB RAM"),
    ("qwen3-vl:8b-instruct", "More accurate, half as fast; 6.2 GB RAM, so a server with 12 GB or more"),
    ("qwen2.5vl:7b", "Proven alternative (≈6 GB RAM)"),
    ("gemma3:12b", "Larger and slower (≈9 GB RAM)"),
    ("qwen3-vl:32b-instruct", "Best results, for a big GPU (≈21 GB)"),
]


class ModelUnavailable(Exception):
    """Ollama cannot be reached or the model is not installed: wait and try again later."""


class ModelFailed(Exception):
    """The model answered, but not usefully: fall back to rule-based detection."""


class ModelCrashed(Exception):
    """Ollama failed while running the model (often: not enough memory). Retry; never guess instead."""


class ContextTooSmall(ModelFailed):
    """The prompt does not fit the model's context window (num_ctx)."""

    def __init__(self, prompt_tokens: int, context_tokens: int):
        self.prompt_tokens = prompt_tokens
        self.context_tokens = context_tokens
        super().__init__(
            f"The request ({prompt_tokens} tokens) does not fit the model's context of "
            f"{context_tokens} tokens. Raise DOCNEST_AI_CONTEXT_TOKENS, or leave it unset so the "
            "Ollama server's default (OLLAMA_CONTEXT_LENGTH) applies"
        )


def _context(tokens: int = 0) -> dict[str, int]:
    """num_ctx for a request's options. None configured: the Ollama server's default applies."""
    tokens = tokens if tokens > 0 else settings.AI_CONTEXT_TOKENS
    return {"num_ctx": tokens} if tokens > 0 else {}


@dataclass(frozen=True)
class ModelInfo:
    name: str
    size: int
    parameter_size: str
    vision: bool
    thinking: bool  # reasons before answering: much slower, sometimes cannot be switched off


@dataclass(frozen=True)
class DocumentType:
    slug: str
    name: str


# What the built-in types mean: a bare "Notice" or "Mail" leaves the model guessing.
TYPE_HINTS = {
    "invoice": "bills and invoices, e.g. Rechnung, Beitragsrechnung, Zahlungsaufforderung",
    "statement": "periodic statements, e.g. Kontoauszug, Verdienstabrechnung, Jahresübersicht",
    "notice": "decisions, notices and certificates from authorities, courts or insurers, e.g. Bescheid, "
    "Führungszeugnis, Bescheinigung, Mahnung, Fristverlängerung",
    "contract": "contracts, policies and their changes, e.g. Vertrag, Versicherungsschein, Kündigung",
    "mail": "other letters and information without a bill, statement or decision",
    "other": "anything else, e.g. handwritten notes, manuals, receipts",
}


@dataclass
class ModelFields:
    sender: str | None = None
    recipient: str | None = None
    title: str | None = None
    document_date: date | None = None
    document_type: str | None = None  # a slug from the offered types
    tags: list[str] | None = None  # None: the model was not asked
    model: str = ""


MODEL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-/:]{0,199}$")


def valid_model_name(name: str) -> bool:
    return bool(MODEL_NAME.match(name))


def configured() -> bool:
    return bool(get_ollama_url())


# --- Ollama API ---------------------------------------------------------------


def _headers() -> dict[str, str]:
    # Some reverse proxies reject urllib's default client signature before checking credentials.
    headers = {"Content-Type": "application/json", "User-Agent": "DocNest/0.1"}
    if api_key := get_ollama_api_key():
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def _access_error(exc: urllib.error.HTTPError) -> str:
    if exc.code == 401:
        return (
            "Ollama authentication failed (HTTP 401). Check the API key in Settings → System → AI analysis."
        )
    headers = exc.headers
    challenged = headers is not None and headers.get("cf-mitigated") == "challenge"
    if challenged:
        return (
            "Cloudflare challenged the Ollama request (HTTP 403). "
            "Check firewall rules for this API; DocNest cannot complete browser challenges."
        )
    if headers is not None and "cloudflare" in headers.get("Server", "").lower():
        # Inspect only the known error marker; never show remote HTML or echoed credentials.
        blocked_signature = b"error code: 1010" in exc.read(16384).lower()
        if blocked_signature:
            return (
                "Cloudflare blocked the Ollama request (HTTP 403). "
                "Check Browser Integrity Check and firewall rules for this API."
            )
    return (
        "Ollama request forbidden (HTTP 403). "
        "Check the API key and access rules on the server or reverse proxy."
    )


def _failure(exc: urllib.error.HTTPError) -> Exception:
    """The exception that describes an HTTP error from Ollama or a proxy in front of it."""
    if exc.code in {401, 403}:
        return ModelUnavailable(_access_error(exc))
    error = _error_body(exc)
    if isinstance(error, dict) and error.get("type") == "exceed_context_size_error":
        try:
            return ContextTooSmall(int(error["n_prompt_tokens"]), int(error["n_ctx"]))
        except (KeyError, TypeError, ValueError):
            pass
    detail = _error_text(error)
    if exc.code == 404:
        return ModelUnavailable(detail or "Model not found in Ollama")
    if exc.code >= 500 and "not found" in detail.lower():
        return ModelUnavailable(detail)
    if exc.code in GATEWAY_TIMEOUTS:
        # The proxy gave up waiting for the server, not the model: the answer may well
        # have been on its way. Wait and ask again rather than guessing with the rules.
        return ModelUnavailable(
            f"The server in front of Ollama timed out (HTTP {exc.code}) while the model was reading. "
            "A smaller model answers within such a limit; raise the proxy's timeout to keep this one"
        )
    if exc.code >= 500:
        return ModelCrashed(
            f"The AI model stopped while reading ({detail or exc.code}); "
            "a smaller model or more memory for the server helps"
        )
    return ModelFailed(f"Ollama error {exc.code}: {detail}")


def _request(path: str, payload: dict[str, Any] | None = None, *, timeout: float) -> dict[str, Any]:
    url = get_ollama_url()
    if not url:
        raise ModelUnavailable("No Ollama server is configured (DOCNEST_OLLAMA_URL)")
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(  # noqa: S310 - URL comes from the operator's configuration
        url + path,
        data=data,
        headers=_headers(),
        method="POST" if data is not None else "GET",
    )
    # Sizes and timings only: the payload holds the document's pages and text.
    request_info = {
        "url": url + path,
        "method": request.get_method(),
        "model": (payload or {}).get("model"),
        "request_kb": len(data or b"") // 1024,
        "timeout_s": timeout,
        "auth": "bearer" if get_ollama_api_key() else "none",
    }
    started = time.monotonic()
    logger.debug("ollama request", extra=request_info)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            body = response.read()
            logger.debug(
                "ollama response",
                extra={
                    **request_info,
                    "status": getattr(response, "status", None),
                    "response_kb": len(body) // 1024,
                    "seconds": round(time.monotonic() - started, 2),
                },
            )
            return json.loads(body.decode())
    except urllib.error.HTTPError as exc:
        logger.debug(
            "ollama HTTP error",
            extra={
                **request_info,
                "status": exc.code,
                "server": exc.headers.get("Server", "") if exc.headers is not None else "",
                "seconds": round(time.monotonic() - started, 2),
            },
        )
        raise _failure(exc) from exc
    except (urllib.error.URLError, ConnectionError, TimeoutError) as exc:
        reason = getattr(exc, "reason", exc)
        logger.debug(
            "ollama not reachable",
            extra={
                **request_info,
                "error": f"{type(exc).__name__}: {reason}",
                "seconds": round(time.monotonic() - started, 2),
            },
        )
        raise ModelUnavailable(f"Ollama is not reachable at {url}: {reason}") from exc
    except json.JSONDecodeError as exc:
        logger.debug("ollama answered invalid JSON", extra=request_info)
        raise ModelFailed("Ollama returned invalid JSON") from exc


def _streamed(path: str, payload: dict[str, Any], *, timeout: float) -> dict[str, Any]:
    """Run a request whose answer arrives in pieces, and return it as one response.

    Reading a document takes a model minutes. A silent request that long is cut off by
    proxies and load balancers (Cloudflare answers HTTP 524 after 100 s), so DocNest asks
    for a stream: the answer flows while the model writes it and the connection stays busy.
    """
    url = get_ollama_url()
    if not url:
        raise ModelUnavailable("No Ollama server is configured (DOCNEST_OLLAMA_URL)")
    request = urllib.request.Request(  # noqa: S310 - URL comes from the operator's configuration
        url + path,
        data=json.dumps({**payload, "stream": True}).encode(),
        headers=_headers(),
        method="POST",
    )
    content: list[str] = []
    last: dict[str, Any] | None = None
    started = time.monotonic()
    # Sizes and timings only: the payload holds the document's pages and text.
    request_info = {
        "url": url + path,
        "model": payload.get("model"),
        "request_kb": len(request.data or b"") // 1024,  # type: ignore[arg-type]
        "timeout_s": timeout,
        "auth": "bearer" if get_ollama_api_key() else "none",
        "stream": True,
    }
    logger.debug("ollama request", extra=request_info)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            logger.debug(
                "ollama answer started",
                extra={
                    **request_info,
                    "status": getattr(response, "status", None),
                    "seconds": round(time.monotonic() - started, 2),
                },
            )
            for raw in response:
                line = raw.decode(errors="replace").strip()
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ModelFailed("Ollama returned invalid JSON") from exc
                if not isinstance(chunk, dict):
                    raise ModelFailed("Ollama returned invalid JSON")
                if error := chunk.get("error"):
                    logger.debug(
                        "ollama reported an error mid-answer",
                        extra={**request_info, "error": str(error)[:200], "chunks": len(content)},
                    )
                    raise ModelCrashed(f"The AI model stopped while reading ({str(error)[:200]})")
                content.append(str((chunk.get("message") or {}).get("content") or ""))
                last = chunk
                if time.monotonic() - started > timeout:
                    logger.debug(
                        "ollama answer took too long", extra={**request_info, "chunks": len(content)}
                    )
                    raise ModelUnavailable(f"The AI model did not finish within {timeout:.0f} s")
    except urllib.error.HTTPError as exc:
        logger.debug(
            "ollama HTTP error",
            extra={
                **request_info,
                "status": exc.code,
                "server": exc.headers.get("Server", "") if exc.headers is not None else "",
                "seconds": round(time.monotonic() - started, 2),
            },
        )
        raise _failure(exc) from exc
    except (urllib.error.URLError, ConnectionError, TimeoutError) as exc:
        reason = getattr(exc, "reason", exc)
        logger.debug(
            "ollama not reachable",
            extra={
                **request_info,
                "error": f"{type(exc).__name__}: {reason}",
                "seconds": round(time.monotonic() - started, 2),
                "chunks": len(content),
            },
        )
        raise ModelUnavailable(f"Ollama is not reachable at {url}: {reason}") from exc
    logger.debug(
        "ollama answer finished",
        extra={**request_info, "chunks": len(content), "seconds": round(time.monotonic() - started, 2)},
    )
    if last is None:
        raise ModelFailed("Ollama sent an empty answer")
    return {**last, "message": {"role": "assistant", "content": "".join(content)}}


def _error_body(exc: urllib.error.HTTPError) -> Any:
    """The "error" value of an error response: a string, or an object with a "message"."""
    try:
        return json.loads(exc.read().decode()).get("error", "")
    except Exception:
        return ""


def _error_text(error: Any) -> str:
    if isinstance(error, dict):
        error = error.get("message") or error
    return str(error or "")[:300]


def _error_detail(exc: urllib.error.HTTPError) -> str:
    return _error_text(_error_body(exc))


def list_models() -> list[ModelInfo]:
    """Installed models, vision-capable ones first."""
    tags = _request("/api/tags", timeout=LIST_TIMEOUT)
    models = []
    for entry in tags.get("models", []):
        name = str(entry.get("name") or entry.get("model") or "")
        if not name:
            continue
        details = entry.get("details") or {}
        capabilities = _capabilities(name)
        models.append(
            ModelInfo(
                name=name,
                size=int(entry.get("size") or 0),
                parameter_size=str(details.get("parameter_size") or ""),
                vision="vision" in capabilities,
                thinking="thinking" in capabilities,
            )
        )
    return sorted(models, key=lambda m: (not m.vision, m.thinking, m.name))


def _capabilities(name: str) -> set[str]:
    try:
        info = _request("/api/show", {"model": name}, timeout=LIST_TIMEOUT)
    except (ModelUnavailable, ModelFailed):
        return set()
    return {str(c) for c in info.get("capabilities") or []}


def pull(name: str, progress: Any = None) -> None:
    """Download a model into Ollama, reporting (status, completed, total) as it goes."""
    url = get_ollama_url()
    if not url:
        raise ModelUnavailable("No Ollama server is configured (DOCNEST_OLLAMA_URL)")
    request = urllib.request.Request(  # noqa: S310
        url + "/api/pull",
        data=json.dumps({"model": name, "stream": True}).encode(),
        headers=_headers(),
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=settings.AI_TIMEOUT_SECONDS) as response:  # noqa: S310
            for raw in response:
                line = json.loads(raw.decode() or "{}")
                if line.get("error"):
                    raise ModelFailed(str(line["error"])[:300])
                if progress:
                    progress(str(line.get("status", "")), line.get("completed"), line.get("total"))
    except urllib.error.HTTPError as exc:
        if exc.code in {401, 403}:
            raise ModelUnavailable(_access_error(exc)) from exc
        raise ModelFailed(f"Ollama error {exc.code}: {_error_detail(exc)}") from exc
    except (urllib.error.URLError, ConnectionError, TimeoutError) as exc:
        raise ModelUnavailable(f"Ollama is not reachable at {url}") from exc


# --- Document analysis ----------------------------------------------------------

SYSTEM_PROMPT = (
    "You read scanned letters and documents for a private person's document archive. "
    "The documents are mostly German. You answer with JSON only."
)

INSTRUCTIONS = """\
Read this document (page images{text_note}) and determine:

sender: the organisation or person that issued the document, spelled exactly as printed.
  Look at the letterhead, the logo, the page header, the footer (company details,
  bank details, imprint) and the signature.
  The recipient — the person and address in the address window — is NEVER the sender.
  A recipient's town (e.g. in "27755 Delmenhorst") does not make a local authority the sender.
  A small one-line return address above the address window sometimes names a mailing or
  payroll service; when the letterhead or page header names a different organisation,
  that organisation is the sender.
  Use the organisation's name as written out in text — the return address, the footer or the
  signature — not a stylised logo or abbreviation, with its legal form if printed (e.g.
  "Bundesamt für Justiz", "Finanzamt Delmenhorst", "VRK Sachversicherung AG"). The name only,
  without address. null if no sender is recognisable (e.g. handwritten notes).
recipient: the name of the addressee, or null.
german_title: a short German title to file the document under (for a document printed in
  several languages, use its German wording): what the
  document is, plus its subject or period when that distinguishes it — for example
  "Erweitertes Führungszeugnis", "Verdienstabrechnung Juni 2026",
  "Fristverlängerung Umsatzsteuer-Voranmeldung". Do not include the sender, the recipient
  or a full date. At most 8 words.
document_date: the date the document was issued (letter date, invoice date, "Datum"),
  as YYYY-MM-DD. Not a birth date, due date or a period. null if there is none.
document_type: the slug of the type that fits best: {types}
tags: 1 to 4 short German keywords to find the document again by topic (e.g. "Steuer",
  "Versicherung", "Auto", "Gesundheit", "Arbeit", "Wohnung"). Take them from the existing tags
  below whenever one fits, spelled exactly as listed; make up a new one only for a topic none of
  them covers. Not the sender, not the document type, no dates. Existing tags: {tags}
"""

CONTEXT_NOTE = (
    "\nThe owner forwarded this document by email. The email can tell what the document is "
    "and who sent it originally; the owner who forwarded it is never the sender:\n"
)
MAX_CONTEXT_CHARS = 1200
TEXT_NOTE = " and the OCR text below; the OCR text may contain recognition errors, so trust the images"


def _schema(type_slugs: list[str]) -> dict[str, Any]:
    nullable = {"type": ["string", "null"]}
    return {
        "type": "object",
        "properties": {
            "sender": nullable,
            "recipient": nullable,
            "german_title": nullable,
            "document_date": nullable,
            "document_type": {"type": ["string", "null"], "enum": [*type_slugs, None]}
            if type_slugs
            else nullable,
            "tags": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_TAGS},
        },
        "required": ["sender", "recipient", "german_title", "document_date", "document_type", "tags"],
    }


def analyze(
    model: str,
    *,
    images: list[bytes],
    text: str,
    types: list[DocumentType],
    tags: list[str] | None = None,
    context: str = "",
) -> ModelFields:
    """Ask `model` about one document. No timeout beyond DOCNEST_AI_TIMEOUT_SECONDS: slow is fine.

    `context`: how the document arrived, e.g. the email it was attached to.
    """
    listing = (
        "".join(
            f'\n    "{t.slug}": {t.name}' + (f" — {TYPE_HINTS[t.slug]}" if t.slug in TYPE_HINTS else "")
            for t in types
        )
        or "null"
    )
    known = ", ".join(f'"{t}"' for t in (tags or [])[:MAX_KNOWN_TAGS]) or "none yet"
    prompt = INSTRUCTIONS.format(text_note=TEXT_NOTE if text.strip() else "", types=listing, tags=known)
    if text.strip():
        prompt += "\nOCR text:\n<<<\n" + text.strip()[: settings.AI_TEXT_CHARS] + "\n>>>\n"
    if context.strip():
        prompt += CONTEXT_NOTE + "<<<\n" + context.strip()[:MAX_CONTEXT_CHARS] + "\n>>>\n"
    message: dict[str, Any] = {"role": "user", "content": prompt}
    if images:
        message["images"] = [base64.b64encode(image).decode() for image in images]
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}, message],
        "format": _schema([t.slug for t in types]),
        "think": False,
        "keep_alive": "10m",
        "options": {
            "temperature": 0,
            **_context(),
            "num_predict": MAX_ANSWER_TOKENS,
        },
    }
    return _fields(_chat(payload), model, {t.slug for t in types})


def _chat(payload: dict[str, Any], *, timeout: float | None = None) -> dict[str, Any]:
    """Run a chat request that must answer with a JSON object."""
    try:
        response = _chat_once(payload, timeout=timeout)
    except ContextTooSmall as exc:
        # Ask once more with a window that holds the prompt and the longest allowed answer.
        options = payload.setdefault("options", {})
        needed = exc.prompt_tokens + int(options.get("num_predict") or MAX_ANSWER_TOKENS)
        larger = min(-(-needed // 1024) * 1024, MAX_CONTEXT_TOKENS)
        if larger <= exc.context_tokens:
            raise
        logger.warning(
            "the prompt does not fit the model's context; asking once more with a larger one",
            extra={
                "prompt_tokens": exc.prompt_tokens,
                "num_ctx": exc.context_tokens,
                "retry_num_ctx": larger,
            },
        )
        options["num_ctx"] = larger
        response = _chat_once(payload, timeout=timeout)
    return _answer(response)


def _chat_once(payload: dict[str, Any], *, timeout: float | None) -> dict[str, Any]:
    try:
        return _streamed("/api/chat", payload, timeout=timeout or settings.AI_TIMEOUT_SECONDS)
    except ModelFailed as exc:
        if isinstance(exc, ContextTooSmall) or "think" not in str(exc).lower():
            raise
        # Models without a reasoning mode reject the switch instead of ignoring it.
        logger.debug(
            "model rejected the reasoning switch; asking again without it", extra={"error": str(exc)}
        )
        payload.pop("think", None)
        return _streamed("/api/chat", payload, timeout=timeout or settings.AI_TIMEOUT_SECONDS)


def _answer(response: dict[str, Any]) -> dict[str, Any]:
    """The JSON object a chat response answers with."""
    content = str((response.get("message") or {}).get("content") or "")
    logger.debug(
        "model statistics",
        extra={
            "model": response.get("model"),
            "done_reason": response.get("done_reason"),
            "prompt_tokens": response.get("prompt_eval_count"),
            "answer_tokens": response.get("eval_count"),
            "load_s": round((response.get("load_duration") or 0) / 1e9, 1),
            "prompt_s": round((response.get("prompt_eval_duration") or 0) / 1e9, 1),
            "answer_s": round((response.get("eval_duration") or 0) / 1e9, 1),
            "answer_chars": len(content),
        },
    )
    if not content.strip() and response.get("done_reason") == "length":
        raise ModelFailed(
            "The model used up its answer length before answering. Reasoning models do that; "
            'choose an "-instruct" variant'
        )
    try:
        data = json.loads(_strip_fences(content))
    except json.JSONDecodeError as exc:
        raise ModelFailed("The model did not answer with JSON") from exc
    if not isinstance(data, dict):
        raise ModelFailed("The model did not answer with a JSON object")
    return data


def _strip_fences(content: str) -> str:
    content = content.strip()
    match = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", content, re.S)
    return match.group(1) if match else content


def _fields(data: dict[str, Any], model: str, slugs: set[str]) -> ModelFields:
    sender = _without_address(clean(data.get("sender")))
    recipient = clean(data.get("recipient"))
    if sender and recipient and _same_party(sender, recipient):
        sender = None  # the model confused the addressee with the sender
    doc_type = clean(data.get("document_type"))
    return ModelFields(
        sender=sender,
        recipient=recipient,
        title=clean(data.get("german_title") or data.get("title"), limit=120),
        document_date=_date(data.get("document_date")),
        document_type=doc_type if doc_type in slugs else None,
        tags=_tags(data.get("tags")),
        model=model,
    )


def clean(value: object, *, limit: int = 150) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split()).strip(" -–—:;,\"'")
    if not cleaned or cleaned.casefold() in {"none", "null", "n/a", "unknown", "unbekannt", "-"}:
        return None
    return cleaned[:limit]


def _tags(value: object) -> list[str]:
    tags: list[str] = []
    for item in value if isinstance(value, list) else []:
        tag = clean(item, limit=40)
        if tag and tag.casefold() not in {t.casefold() for t in tags}:
            tags.append(tag)
    return tags[:MAX_TAGS]


def _without_address(sender: str | None) -> str | None:
    """Cut an appended address: "Versicherer im Raum der Kirchen, Doktorweg 2-4, 32756 Detmold"."""
    if not sender:
        return sender
    parts = [part.strip() for part in re.split(r",|\s[·•|]\s", sender)]
    for index, part in enumerate(parts[1:], start=1):
        if re.search(r"\d", part):  # a street number, postcode or PO box: the address begins
            return ", ".join(parts[:index]) or None
    return sender


def _same_party(a: str, b: str) -> bool:
    return fuzz.token_set_ratio(a.casefold(), b.casefold()) >= 90


def _date(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None
    if not date(1950, 1, 1) <= parsed <= date.today() + timedelta(days=400):
        return None
    return parsed


# --- Folder names for filing suggestions -----------------------------------------------

FOLDER_SYSTEM_PROMPT = (
    "You organise a private person's document archive into folders. "
    "The documents are mostly German. You answer with JSON only."
)

FOLDER_INSTRUCTIONS = """\
Documents in the folder "{parent}" should be sorted into its subfolders.
Existing subfolders: {existing}

Groups of documents:
{groups}

For each group give the subfolder it belongs in:
{rules}
"""

FOLDER_RULE_EXISTING = (
    "- the name of an existing subfolder when the group fits it, spelled exactly as listed;"
)
FOLDER_RULE_NEW = """\
- otherwise a new short {language} folder name: a plural noun for what the documents are,
  e.g. {examples}.
  No sender name unless needed to tell folders apart, no year, at most 3 words;
- the same name for groups that belong together;"""
FOLDER_EXAMPLES = '"Verdienstabrechnungen", "Kontoauszüge", "Versicherungen", "Arbeitsverträge"'
FOLDER_RULE_NO_NEW = "- no new folders: only existing subfolders;"
FOLDER_RULE_NULL = "- null when a group does not fit any folder{new}."

MAX_FOLDER_NAME = 60


@dataclass(frozen=True)
class FolderGroup:
    titles: list[str]
    sender: str | None
    doc_type: str | None
    count: int


def name_folders(
    model: str,
    *,
    parent: str,
    existing: list[str],
    groups: list[FolderGroup],
    style: str | None = None,
    allow_new: bool = True,
) -> list[str | None]:
    """Ask `model` for a subfolder name per group: an existing one, a new one, or None.

    `style` is how the user wants new names ("English", "kurz"), from `read_filing_wishes`.
    """
    lines = []
    for number, group in enumerate(groups, start=1):
        about = ", ".join(
            part
            for part in (
                f"{group.count} document{'s' if group.count != 1 else ''}",
                f"sender {group.sender}" if group.sender else "",
                f"type {group.doc_type}" if group.doc_type else "",
            )
            if part
        )
        titles = "; ".join(f'"{t}"' for t in group.titles[:4])
        lines.append(f"{number}. {about}: {titles}")
    new_rule = FOLDER_RULE_NEW.format(
        language="German", examples=FOLDER_EXAMPLES if not style else f"{FOLDER_EXAMPLES}, but {style}"
    )
    if style:
        new_rule = new_rule.replace("short German folder name", f"short folder name ({style})")
    rules = [
        FOLDER_RULE_EXISTING,
        new_rule if allow_new else FOLDER_RULE_NO_NEW,
        FOLDER_RULE_NULL.format(new=" and is too unlike the others for a new one" if allow_new else ""),
    ]
    prompt = FOLDER_INSTRUCTIONS.format(
        parent=parent or "(top level)",
        existing=", ".join(f'"{name}"' for name in existing[:40]) or "none",
        groups="\n".join(lines),
        rules="\n".join(rules),
    )
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": FOLDER_SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "format": {
            "type": "object",
            "properties": {
                "groups": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"group": {"type": "integer"}, "folder": {"type": ["string", "null"]}},
                        "required": ["group", "folder"],
                    },
                }
            },
            "required": ["groups"],
        },
        "think": False,
        "keep_alive": "10m",
        "options": {
            "temperature": 0,
            **_context(),
            "num_predict": MAX_ANSWER_TOKENS,
        },
    }
    data = _chat(payload)
    names: list[str | None] = [None] * len(groups)
    answers = data.get("groups")
    for item in answers if isinstance(answers, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("group"), int):
            continue
        index = item["group"] - 1
        name = clean(item.get("folder"), limit=MAX_FOLDER_NAME)
        if 0 <= index < len(groups) and name:
            names[index] = name.replace("/", "-").replace("\\", "-")
    return names


# --- Where a new document belongs in the whole folder tree ------------------------------------
#
# For the inbox. One short question per document (or few alike ones), answered from a closed
# list: the schema only allows the folders shown, so a small model cannot misspell or invent a
# path. Asked about many documents at once, it mixed them up (measured: test_filing_quality.py).
# Only when it says that no folder fits is it asked, separately, for the name of a new one.

PLACE_INSTRUCTIONS = """\
Folders{below}, with examples of what is in them:
{folders}

A new document:
{document}

Which folder does it belong in?
- "about": what the document is, in a few German words
- "folder": the listed folder for exactly this kind of document. Judge by what the document is
  about, not only by who sent it: one sender can write about different things.{other}
"""
PLACE_NEW = """
  "{new}" when no listed folder is meant for this subject: a train ticket does not belong in
  "Versicherungen" just because nothing else is closer."""
PLACE_NONE = """
  "{none}" when no listed folder is meant for this subject."""

NEW_FOLDER_INSTRUCTIONS = """\
Folders{below}:
{folders}

No folder fits this new document:
{document}

Make a new folder for documents of this kind.
- "parent": the listed folder whose subject includes this one, or "{top}" when it is a subject
  of its own
- "name": a short {language} folder name for the subject, that later documents of the same kind
  fit too, e.g. {examples}. One or two words, no sender name, no year.
"""
NEW_FOLDER = "NEW FOLDER"
NO_FOLDER = "NONE"
TOP_LEVEL = "TOP LEVEL"
MAX_PLACE_FOLDERS = 80  # folder lines shown to the model; the planner picks the likeliest ones
MAX_PLACE_TEXT = 700  # characters of the document's text
PLACE_ANSWER_TOKENS = 200  # the answer is ~40 tokens


@dataclass(frozen=True)
class TreeFolder:
    path: str  # "Privat/Versicherungen"
    count: int  # documents in it and below
    examples: list[str]  # titles of documents in it
    proposed: bool = False  # does not exist yet: other new documents are proposed for it


@dataclass(frozen=True)
class NewDocument:
    titles: list[str]
    sender: str | None
    doc_type: str | None
    text: str = ""

    def describe(self) -> str:
        lines = ["title: " + "; ".join(f'"{t}"' for t in self.titles[:4])]
        if self.sender:
            lines.append(f"sender: {self.sender}")
        if self.doc_type:
            lines.append(f"type: {self.doc_type}")
        if text := " ".join(self.text.split())[:MAX_PLACE_TEXT]:
            lines.append(f"text: {text}")
        return "\n".join(lines)


def _folder_lines(folders: list[TreeFolder]) -> str:
    lines = []
    for f in folders[:MAX_PLACE_FOLDERS]:
        examples = ", ".join(f'"{t[:50]}"' for t in f.examples[:2])
        lines.append(f"- {f.path}" + (f": {examples}" if examples else ""))
    return "\n".join(lines) or "(none yet)"


def _place_question(model: str, prompt: str, properties: dict[str, Any]) -> dict[str, Any]:
    return _chat(
        {
            "model": model,
            "messages": [
                {"role": "system", "content": FOLDER_SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            "format": {"type": "object", "properties": properties, "required": list(properties)},
            "think": False,
            "keep_alive": "10m",
            "options": {"temperature": 0, **_context(), "num_predict": PLACE_ANSWER_TOKENS},
        }
    )


def choose_folder(
    model: str, *, folders: list[TreeFolder], document: NewDocument, below: str = "", allow_new: bool = True
) -> tuple[str, str]:
    """(path of the folder `document` belongs in, what it is about).

    The path is one of `folders`, `NEW_FOLDER` or `NO_FOLDER`. `below` is the folder the
    document must stay inside ("" = anywhere).
    """
    other = NEW_FOLDER if allow_new else NO_FOLDER
    if not folders:
        return other, ""
    options = [f.path for f in folders[:MAX_PLACE_FOLDERS]] + [other]
    data = _place_question(
        model,
        PLACE_INSTRUCTIONS.format(
            below=f' inside "{below}"' if below else "",
            folders=_folder_lines(folders),
            document=document.describe(),
            other=PLACE_NEW.format(new=NEW_FOLDER) if allow_new else PLACE_NONE.format(none=NO_FOLDER),
        ),
        {"about": {"type": "string"}, "folder": {"type": "string", "enum": options}},
    )
    folder = data.get("folder")
    return folder if folder in options else NO_FOLDER, clean(data.get("about"), limit=80) or ""


def name_new_folder(
    model: str,
    *,
    folders: list[TreeFolder],
    document: NewDocument,
    below: str = "",
    inside: str | None = None,
    style: str | None = None,
) -> str | None:
    """The path of a new folder for a document none of `folders` fits: "Versicherungen/Haftpflicht".

    `inside`: the listed folder it must be made in, when that is known already.
    """
    parents = [inside] if inside else [TOP_LEVEL, *(f.path for f in folders[:MAX_PLACE_FOLDERS])]
    data = _place_question(
        model,
        NEW_FOLDER_INSTRUCTIONS.format(
            below=f' inside "{below}"' if below else "",
            folders=_folder_lines(folders),
            document=document.describe(),
            top=TOP_LEVEL,
            language=f"({style})" if style else "German",
            examples=FOLDER_EXAMPLES,
        ),
        {"parent": {"type": "string", "enum": parents}, "name": {"type": "string"}},
    )
    name = clean(data.get("name"), limit=MAX_FOLDER_NAME)
    if not name or data.get("parent") not in parents:
        return None
    name = name.replace("/", "-").replace("\\", "-")
    return name if data["parent"] == TOP_LEVEL else f"{data['parent']}/{name}"


# --- The user's filing wishes ---------------------------------------------------------------
#
# A small model does not follow free-text wishes while it does another job (naming folders):
# it answers as if they were not there. It does turn a wish into simple rules well. So the
# wish is read on its own, into rules the code applies, and every rule is checked against
# the wish's own words so that nothing the model makes up gets through.

WISHES_SYSTEM_PROMPT = "You turn a user's wish about filing documents into rules. You answer with JSON only."

WISHES_INSTRUCTIONS = """\
The user files documents into folders and wrote this wish:
"{wish}"

Turn it into rules. Each rule says which documents it is about and the folder they go into.
- "documents": a sender, document type or title word named in the wish
- "folder": the folder name from the wish (use "/" for a subfolder), or null when the
  documents should stay where they are
- "style": how new folder names should look (e.g. "English", "short"), or null
Only use what the wish says. No rules when it says nothing about which documents go where."""

MAX_INSTRUCTIONS = 300
MAX_WISH_RULES = 10
MENTIONED = 85  # a rule's words count as being in the wish from this rapidfuzz partial ratio on


@dataclass(frozen=True)
class WishRule:
    documents: str  # a sender, type or title word ("ACME", "Rechnungen")
    folder: str | None  # "Wohnung/Nebenkosten"; None: stay where they are


@dataclass(frozen=True)
class FilingWishes:
    rules: list[WishRule]
    style: str | None


def _mentioned(words: str, wish: str) -> bool:
    words, wish = words.casefold().strip(), wish.casefold()
    return len(words) >= 2 and (
        words in wish or (len(words) >= 4 and fuzz.partial_ratio(words, wish) >= MENTIONED)
    )


def read_filing_wishes(model: str, wish: str) -> FilingWishes:
    """Rules from the user's wish ("Stadtwerke nach Wohnung/Nebenkosten"); only what the wish names."""
    wish = " ".join(wish.split())[:MAX_INSTRUCTIONS]
    if not wish:
        return FilingWishes([], None)
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": WISHES_SYSTEM_PROMPT},
            {"role": "user", "content": WISHES_INSTRUCTIONS.format(wish=wish.replace('"', "'"))},
        ],
        "format": {
            "type": "object",
            "properties": {
                "rules": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "documents": {"type": "string"},
                            "folder": {"type": ["string", "null"]},
                        },
                        "required": ["documents", "folder"],
                    },
                },
                "style": {"type": ["string", "null"]},
            },
            "required": ["rules", "style"],
        },
        "think": False,
        "keep_alive": "10m",
        "options": {
            "temperature": 0,
            **_context(),
            "num_predict": MAX_ANSWER_TOKENS,
        },
    }
    data = _chat(payload)
    style = clean(data.get("style"), limit=40)
    if style and not _mentioned(style, wish):
        style = None
    rules: list[WishRule] = []
    answers = data.get("rules")
    for item in answers if isinstance(answers, list) else []:
        if not isinstance(item, dict):
            continue
        documents = clean(item.get("documents"), limit=80)
        if (
            not documents
            or documents.casefold() in ("all", "alle", "alles")
            or not _mentioned(documents, wish)
        ):
            continue  # "all documents" is never a rule: that is what the suggestion itself is for
        folder = clean(item.get("folder"), limit=MAX_FOLDER_NAME * 2)
        if folder is not None:
            segments = [s.strip() for s in folder.replace("\\", "/").split("/") if s.strip()]
            # Every folder name must come from the wish, and a style is not a folder ("English").
            if not segments or not all(_mentioned(s, wish) for s in segments):
                continue
            if folder.casefold() in {documents.casefold(), (style or "").casefold()}:
                continue  # "leave the X" read as "X into X", or the style taken for a folder
            folder = "/".join(seg[:MAX_FOLDER_NAME] for seg in segments)
        rules.append(WishRule(documents, folder))
        if len(rules) >= MAX_WISH_RULES:
            break
    return FilingWishes(rules, style)


# --- The assistant: consistent names and the user's own edits --------------------------------
#
# Each call asks a small model for one small thing, with a JSON schema: a title pattern
# for a group of documents, which fields a wish is about, or the new values of those
# fields for one document. The code applies and checks everything else.

ASSIST_SYSTEM_PROMPT = (
    "You help a private person keep their document archive tidy. The documents are mostly German. "
    "You answer with JSON only."
)

PATTERN_INSTRUCTIONS = """\
These documents belong together{about}:
{documents}

Give one title pattern that names all of them the same, clear way. Write the words
of the title, and these placeholders for the date of each document:
YYYY = year, MM = month as number, DD = day, MMMM = month name.
Example: "Verdienstabrechnung YYYY-MM" or "Kontoauszug MMMM YYYY".
Use the clearest common words of the titles, at most 5 words besides the placeholders.
Use DD only when two documents are from the same month.
No sender name unless the titles all have it.{wish}"""

EDIT_RULES_INSTRUCTIONS = """\
The user selected some documents and wrote this wish:
"{wish}"

Turn it into rules. Each rule changes one detail:
- "change": "title", "sender", "document_type" or "tag" (a tag to add)
- "value": the new value, copied completely from the wish
Only use what the wish says. No rules when it asks for nothing of these."""

PATTERN_TOKEN = re.compile(r"(?<![A-Za-zÄÖÜäöüß])(YYYY|MMMM|MM|DD)(?![A-Za-zÄÖÜäöüß])")
MAX_PATTERN = 120
EDIT_CHANGES = ("title", "sender", "document_type", "tag")


@dataclass(frozen=True)
class AssistDocument:
    title: str
    date: date | None
    sender: str | None = None


def _assist_payload(model: str, prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": ASSIST_SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "format": schema,
        "think": False,
        "keep_alive": "10m",
        "options": {
            "temperature": 0,
            **_context(),
            "num_predict": MAX_ANSWER_TOKENS,
        },
    }


def clean_pattern(value: object) -> str | None:
    """A usable title pattern: some words, placeholders only as listed."""
    pattern = clean(value, limit=MAX_PATTERN)
    if not pattern:
        return None
    words = PATTERN_TOKEN.sub("", pattern)
    if not re.search(r"[A-Za-zÄÖÜäöüß]{3,}", words):
        return None  # only placeholders: not a name
    return pattern


def title_pattern(
    model: str, documents: list[AssistDocument], *, wish: str = "", timeout: float | None = None
) -> str | None:
    """One title pattern for documents that belong together ("Verdienstabrechnung YYYY-MM")."""
    senders = {d.sender for d in documents if d.sender}
    about = f" (sender {next(iter(senders))})" if len(senders) == 1 else ""
    lines = [
        f'- "{d.title}"' + (f" ({d.date.isoformat()})" if d.date else " (no date)") for d in documents[:8]
    ]
    wish = " ".join(wish.split())[:MAX_INSTRUCTIONS]
    prompt = PATTERN_INSTRUCTIONS.format(
        about=about,
        documents="\n".join(lines),
        wish=f'\n\nThe user asked for this: "{wish}"' if wish else "",
    )
    data = _chat(
        _assist_payload(
            model,
            prompt,
            {"type": "object", "properties": {"pattern": {"type": "string"}}, "required": ["pattern"]},
        ),
        timeout=timeout,
    )
    return clean_pattern(data.get("pattern"))


# "Tag Gehalt" for the tag "Gehalt": the model copies the word that names the detail along.
LEADING_FIELD_WORD = re.compile(
    r"^\s*(?:(?:das|den|die|der|the)\s+)?(?:tag|tags|label|absender|sender|typ|type|titel|title)\s*[:=]?\s+",
    re.I,
)


CHANGE_WORDS = {
    "tag": ("tag", "tags", "label", "labels", "schlagwort", "stichwort"),
    "document_type": ("typ", "type", "dokumenttyp", "dokumentart", "art"),
    "sender": ("absender", "sender", "von"),
    "title": ("titel", "title", "name", "namen"),
}


def _named_change(wish: str, value: str) -> str | None:
    """The detail named right before `value` in the wish: "Tag" in "das Tag Energie"."""
    at = wish.casefold().find(value.casefold())
    if at < 0:
        return None
    before = re.findall(r"[a-zäöüß]+", wish[:at].casefold())[-2:]
    for change, words in CHANGE_WORDS.items():
        if any(w in words for w in before):
            return change
    return None


@dataclass(frozen=True)
class EditRule:
    change: str  # one of EDIT_CHANGES
    value: str


def read_edit_rules(model: str, wish: str) -> list[EditRule]:
    """The changes a wish asks for ("das Tag Gehalt" → tag: Gehalt); the code decides which documents."""
    wish = " ".join(wish.split())[:MAX_INSTRUCTIONS]
    data = _chat(
        _assist_payload(
            model,
            EDIT_RULES_INSTRUCTIONS.format(wish=wish.replace('"', "'")),
            {
                "type": "object",
                "properties": {
                    "rules": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "change": {"type": "string", "enum": list(EDIT_CHANGES)},
                                "value": {"type": "string"},
                            },
                            "required": ["change", "value"],
                        },
                    }
                },
                "required": ["rules"],
            },
        )
    )
    rules: list[EditRule] = []
    answers = data.get("rules")
    for item in answers if isinstance(answers, list) else []:
        if not isinstance(item, dict) or item.get("change") not in EDIT_CHANGES:
            continue
        value = clean(LEADING_FIELD_WORD.sub("", str(item.get("value") or "")), limit=200)
        if not value:
            continue
        # The word before the value says what it is ("das Tag Energie"), whatever the model says.
        change = _named_change(wish, value) or item["change"]
        # A value must come from the wish; a type is checked against the known types instead.
        if change == "document_type" or _mentioned(value, wish):
            rule = EditRule(change, value)
            if rule not in rules:
                rules.append(rule)
    return rules[:MAX_WISH_RULES]


# --- Long runs: one schema-constrained question at a time ---------------------------------------
#
# The overnight review asks a mid-sized model many small questions instead of one big one, so
# any model works — with or without tool support — and the context stays small. Thinking
# models may reason first when the run allows it; their answer still has to fit the schema.

THINKING_ANSWER_TOKENS = 8192  # reasoning first needs room before the answer


def ask(
    model: str,
    prompt: str,
    schema: dict[str, Any],
    *,
    system: str = ASSIST_SYSTEM_PROMPT,
    think: bool = False,
    context: int = 0,
    timeout: float | None = None,
) -> dict[str, Any]:
    """One question with a JSON-schema answer. `context` overrides the default window."""
    return _chat(
        {
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "format": schema,
            "think": think,
            "keep_alive": "30m",
            "options": {
                "temperature": 0.2 if think else 0,
                **_context(context),
                "num_predict": THINKING_ANSWER_TOKENS if think else MAX_ANSWER_TOKENS,
            },
        },
        timeout=timeout,
    )


def capabilities(name: str) -> set[str]:
    """What an installed model can do ("vision", "thinking", "tools"); empty when unknown."""
    return _capabilities(name)
