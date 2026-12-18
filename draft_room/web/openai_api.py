"""Optional OpenAI API-key connections for typed strategy questions."""

from dataclasses import dataclass, field
from http.client import HTTPException
import json
import re
from threading import Lock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

RESOURCE = "https://api.openai.com/v1"
DEFAULT_API_MODEL = "gpt-5-mini"
# Keys are held per browser in memory; keep only the most recent ones.
MAX_KEYS = 200


class AccountError(ValueError):
    pass


@dataclass(frozen=True)
class ApiKeySession:
    secret: str = field(repr=False)
    model: str


class Accounts:
    """API keys live in server memory per browser and are never written to disk."""

    def __init__(self):
        self.lock = Lock()
        self.api_keys = {}

    def set_api_key(self, browser, key, model=""):
        if not isinstance(key, str) or not re.fullmatch(r"sk-[!-~]{12,512}", key.strip()):
            raise AccountError("Enter an OpenAI API key from the API Platform.")
        if not isinstance(model, str):
            raise AccountError("Enter a valid OpenAI model ID.")
        model = model.strip() or DEFAULT_API_MODEL
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", model):
            raise AccountError("Enter a valid OpenAI model ID.")
        with self.lock:
            self.api_keys.pop(browser, None)
            self.api_keys[browser] = ApiKeySession(key.strip(), model)
            while len(self.api_keys) > MAX_KEYS:
                self.api_keys.pop(next(iter(self.api_keys)))

    def status(self, browser):
        with self.lock:
            api_key = self.api_keys.get(browser)
        return {"ready": bool(api_key), "provider": "openai-api" if api_key else "local",
                "model": api_key.model if api_key else "", "label": "OpenAI API key" if api_key else ""}

    def sign_out(self, browser):
        with self.lock:
            self.api_keys.pop(browser, None)

    def answer(self, browser, instruction, prompt):
        with self.lock:
            api_key = self.api_keys.get(browser)
        if not api_key:
            raise AccountError("Add an OpenAI API key in AI settings.")
        try:
            return response_text(api_key.secret, api_key.model, instruction, prompt, max_output_tokens=1200)
        except HTTPError as error:
            messages = {
                401: "OpenAI rejected the API key. Check it in AI settings.",
                403: "The API project needs permission to create Responses API requests.",
                404: "The selected OpenAI model is unavailable to this API project. Check the model ID.",
                429: "OpenAI API quota or rate limit reached. Check your API project’s billing and limits.",
            }
            raise AccountError(messages.get(error.code, f"OpenAI API request failed (HTTP {error.code}).")) from None


def response_text(token, model, instruction, prompt, *, max_output_tokens=None):
    body = {"model": model, "store": False, "stream": True,
            "input": [{"role": "developer", "content": instruction}, {"role": "user", "content": prompt}]}
    if max_output_tokens is not None:
        body["max_output_tokens"] = max_output_tokens
    request = Request(f"{RESOURCE}/responses", data=json.dumps(body).encode(), headers={
        "Content-Type": "application/json", "Accept": "text/event-stream", "Authorization": f"Bearer {token}",
    })
    try:
        return _read_stream(request)
    except HTTPException:
        # A connection cut mid-stream (IncompleteRead and similar) is not an OSError.
        raise AccountError("The model response ended early. Local analysis is still available.") from None


def _read_stream(request):
    chunks = []
    with urlopen(request, timeout=25) as response:
        for line in response:
            if not line.startswith(b"data:") or line.strip() == b"data: [DONE]":
                continue
            event = json.loads(line[5:].strip())
            kind = event.get("type")
            if kind == "response.output_text.delta":
                chunks.append(event.get("delta", ""))
            elif kind == "response.completed":
                break
            elif kind in ("error", "response.failed", "response.incomplete"):
                raise AccountError("The model returned an incomplete answer. Local analysis is still available.")
        else:
            raise AccountError("The model response ended early.")
    answer = "".join(chunks).strip()
    if not answer:
        raise AccountError("The model returned an empty answer.")
    return answer[:6000]
