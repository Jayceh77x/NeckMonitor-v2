"""Select an approved suggestion from a DeepSeek Chat Completions response."""

import json
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"
DEEPSEEK_MODELS = {"deepseek-flash", "deepseek-v4-pro"}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def choose_advice(summary, actions, *, key, model="deepseek-flash", open_response=None):
    if model not in DEEPSEEK_MODELS:
        return {"status": "configuration_error"}
    if not key:
        return {"status": "not_configured"}

    choices = json.dumps(actions, ensure_ascii=False)
    body = {
        "model": model,
        "stream": False,
        "thinking": {"type": "disabled"},
        "response_format": {"type": "json_object"},
        "max_tokens": 128,
        "messages": [
            {"role": "system", "content": (
                "Choose one approved non-medical posture suggestion from the supplied aggregate. "
                "For a recording with unknown wear state, choose check_wear when available. "
                'Return only JSON with a single key, for example {"action":"'
                + next(iter(actions)) + '"}. Approved actions: ' + choices
            )},
            {"role": "user", "content": json.dumps(summary, allow_nan=False)},
        ],
    }
    request = Request(DEEPSEEK_URL, data=json.dumps(body).encode("utf-8"), headers={
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    })
    open_response = open_response or build_opener(NoRedirect()).open
    try:
        with open_response(request, timeout=8) as response:
            result = json.loads(response.read(128 * 1024))
        choice = json.loads(result["choices"][0]["message"]["content"])
        if not isinstance(choice, dict) or set(choice) != {"action"}:
            raise ValueError("Unexpected advice format")
        return {"status": "deepseek", "text": actions[choice["action"]]}
    except TimeoutError:
        return {"status": "timeout"}
    except URLError as error:
        if isinstance(error.reason, TimeoutError) or getattr(error, "code", None) in (408, 504):
            return {"status": "timeout"}
        return {"status": "request_failed"}
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return {"status": "request_failed"}
