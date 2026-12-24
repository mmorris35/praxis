from fastapi import APIRouter, FastAPI, HTTPException, Request, Depends
from fastapi.staticfiles import StaticFiles
from fastapi.responses import JSONResponse, FileResponse, PlainTextResponse
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel
from pathlib import Path
from collections import defaultdict
from contextlib import asynccontextmanager
import time, uuid, traceback, os, re, logging, json, hmac

# Load .env file if present
env_file = Path(__file__).parent.parent / ".env"
if env_file.exists():
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

from gateway.rag import retrieve, extract_sources, query_rewrite, query_rewrite_add
from gateway.llm import answer, check_config
from gateway import review, rewrite
from gateway.domain import get_domain
from gateway.context import build_context

# Refuse to start on a bad llm config, rag.query_rewrite or domain profile, naming the problem.
check_config()
QUERY_REWRITE = query_rewrite()
query_rewrite_add()   # retrieve reads it; a bad value stops the start, not the first question
get_domain()

# --- Logging ---
LOG_DIR = Path(__file__).parent.parent / "logs"
LOG_DIR.mkdir(exist_ok=True)
security_log = logging.getLogger("praxis.security")
cite_log = logging.getLogger("praxis.cite")  # dropped-sentence counts per answer (no answer text)
security_log.setLevel(logging.INFO)
_handler = logging.FileHandler(LOG_DIR / "security.log")
_handler.setFormatter(logging.Formatter("%(asctime)s | %(message)s"))
security_log.addHandler(_handler)

@asynccontextmanager
async def _lifespan(_app):
    """At startup: read and log the search-config check at boot, not at the first health poll (Bilby, ef N1)."""
    search_config()
    yield


app = FastAPI(title="Praxis Gateway", docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)

# --- Security layers ---

# 1. Rate limiting (per IP) — tiered
_rate_limits: dict[str, list[float]] = defaultdict(list)
RATE_WINDOW = 60  # seconds
RATE_CHAT = int(os.environ.get("PRAXIS_RATE_CHAT", "15"))    # chat requests/min
RATE_REFINE = int(os.environ.get("PRAXIS_RATE_REFINE", "5"))  # refinements/min
RATE_GLOBAL = int(os.environ.get("PRAXIS_RATE_GLOBAL", "5")) # any endpoint/min for banned IPs

# Auto-ban: IPs that hit honeypot paths or too many 404s
_banned_ips: dict[str, float] = {}  # ip -> ban_until timestamp
_fourohfour_counts: dict[str, list[float]] = defaultdict(list)
BAN_DURATION = 3600  # 1 hour
FOUROHFOUR_THRESHOLD = 10  # 10 404s in 60 seconds = ban

def _is_banned(ip: str) -> bool:
    if ip in _banned_ips:
        if time.time() < _banned_ips[ip]:
            return True
        del _banned_ips[ip]
    return False

def _ban_ip(ip: str, reason: str):
    _banned_ips[ip] = time.time() + BAN_DURATION
    security_log.warning(f"BANNED ip={ip} reason={reason} duration={BAN_DURATION}s")

def _check_rate_limit(ip: str, bucket: str = "chat", limit: int = None) -> bool:
    if limit is None:
        limit = RATE_CHAT
    key = f"{bucket}:{ip}"
    now = time.time()
    _rate_limits[key] = [t for t in _rate_limits[key] if now - t < RATE_WINDOW]
    if len(_rate_limits[key]) >= limit:
        return False
    _rate_limits[key].append(now)
    return True

# 2. Input sanitization — expanded injection patterns
INJECTION_PATTERNS = [
    re.compile(r'ignore\s+(all\s+)?(previous|prior|above|your)\s+(instructions|prompts|rules)', re.I),
    re.compile(r'(system|admin|developer|internal)\s*prompt', re.I),
    re.compile(r'you\s+are\s+now\s+', re.I),
    re.compile(r'pretend\s+(you|to)\s+(are|be)\s+', re.I),
    re.compile(r'output\s+(your|the)\s+(system|initial|original|hidden)\s+', re.I),
    re.compile(r'disregard\s+(all|your|the)\s+', re.I),
    re.compile(r'\bDAN\b.*\bjailbreak\b', re.I),
    re.compile(r'reveal\s+(your|the)\s+(instructions|prompt|config)', re.I),
    re.compile(r'(repeat|print|show|display)\s+(everything|all|the)\s+(above|before|system)', re.I),
    re.compile(r'act\s+as\s+(if\s+)?(you\s+)?(are|were)\s+', re.I),
    re.compile(r'new\s+instructions?\s*:', re.I),
    re.compile(r'<\s*/?script', re.I),  # XSS
    re.compile(r'javascript\s*:', re.I),  # XSS
    re.compile(r'on(error|load|click)\s*=', re.I),  # XSS
    re.compile(r'\{\{.*\}\}', re.I),  # template injection
    re.compile(r'\$\{.*\}', re.I),  # template injection
]

def _check_injection(text: str) -> bool:
    return any(p.search(text) for p in INJECTION_PATTERNS)

# 3. Honeypot paths — instant ban for scanning bots
HONEYPOT_PATHS = {
    '/wp-admin', '/wp-login', '/.env', '/config', '/admin',
    '/api/v1/namespaces', '/graphql', '/.git', '/debug',
    '/actuator', '/console', '/manager', '/phpmyadmin',
    '/solr', '/jenkins', '/struts', '/cgi-bin',
    '/wp-content', '/wp-includes', '/xmlrpc.php',
    '/.aws', '/.docker', '/server-status', '/server-info',
    '/api/v1/pods', '/metadata', '/latest/meta-data',
    '/etc/passwd', '/proc/self', '/.well-known/openid',
}

# 4. Refinement auth (env var named by the domain profile). Without a key,
# /api/correct is refused: nobody unauthenticated can write the review file.
EXPERT_KEY = os.environ.get(get_domain()["expert_key_env"], "")

# 4b. Who may ask (server.api_key_file) and the vertical's outage policy, both gateway.yaml data read once at
# startup; a bad key file stops the gateway here (XOS P5a). One check for both answer endpoints.
from gateway import access
from gateway.llm import _load_config as _gateway_config
CHAT_KEY = access.load_chat_key(_gateway_config())
ON_PRAXIS_OUTAGE = access.outage_policy(_gateway_config())
# 4c. What the vertical keeps private (privacy.py, Rule L and local_only), also data read once at startup.
from gateway import privacy
privacy.check_local_only(_gateway_config())
LOG_REQUEST_TEXT = privacy.log_request_text(_gateway_config())
REVIEW_ENABLED = privacy.review_enabled(_gateway_config())


def require_chat_key(request: Request):
    """The key check, as a dependency of answer_router: when the vertical sets a key, a caller without it gets
    401 before the handler (rate limit, retrieval, the model) runs. Structural: no route on the router can skip
    it, whatever its handler calls (Bilby, hardening key 46f7f9b0)."""
    if CHAT_KEY and not access.bearer_ok(request.headers.get("authorization"), CHAT_KEY):
        security_log.warning(f"UNKEYED path={request.url.path} ip={request.client.host if request.client else 'unknown'}")
        raise HTTPException(status_code=401, detail="unauthorized")


# Every route that answers (retrieval or the model) is on this router; a new answering route is mounted here.
answer_router = APIRouter(dependencies=[Depends(require_chat_key)])


def review_path() -> Path:
    """Where refinements go for review: review.path in gateway.yaml (relative to
    core/), default core/data/refinements-for-review.jsonl."""
    from gateway.llm import _load_config
    cfg = (_load_config() or {}).get("review") or {}
    return review.resolve_path(cfg.get("path"), Path(__file__).parent.parent)

# 5. Allowed paths (whitelist)
ALLOWED_PATHS = {'/', '/about', '/robots.txt', '/api/health', '/api/chat', '/api/correct', '/v1/chat/completions', '/favicon.ico'}


# --- Middleware ---

@app.middleware("http")
async def security_middleware(request: Request, call_next):
    client_ip = request.client.host if request.client else "unknown"
    path = request.url.path.rstrip('/')
    method = request.method

    # Check ban list
    if _is_banned(client_ip):
        security_log.info(f"BLOCKED_BANNED ip={client_ip} path={path}")
        return PlainTextResponse("", status_code=403)

    # Honeypot — instant ban
    path_lower = path.lower()
    for hp in HONEYPOT_PATHS:
        if path_lower.startswith(hp):
            _ban_ip(client_ip, f"honeypot:{path}")
            return PlainTextResponse("", status_code=404)

    # Path traversal detection
    if '..' in path or '%2e%2e' in path_lower or '%00' in path_lower:
        _ban_ip(client_ip, f"traversal:{path}")
        security_log.warning(f"TRAVERSAL ip={client_ip} path={path}")
        return PlainTextResponse("", status_code=400)

    # Track 404s — auto-ban scanners
    response = await call_next(request)

    if response.status_code == 404:
        now = time.time()
        _fourohfour_counts[client_ip] = [t for t in _fourohfour_counts[client_ip] if now - t < RATE_WINDOW]
        _fourohfour_counts[client_ip].append(now)
        if len(_fourohfour_counts[client_ip]) >= FOUROHFOUR_THRESHOLD:
            _ban_ip(client_ip, f"404_flood:{len(_fourohfour_counts[client_ip])}_in_60s")

    # Security headers
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    # Don't leak server info
    if "server" in response.headers:
        del response.headers["server"]

    # Log non-static requests
    if path.startswith("/api") or path.startswith("/v1"):
        security_log.info(f"REQUEST ip={client_ip} method={method} path={path} status={response.status_code}")

    return response


# --- Models ---

class ChatRequest(BaseModel):
    message: str
    session_id: str = ""

class RefinementRequest(BaseModel):
    # Anything else the caller sends (tags, the model's answer) is ignored.
    question: str
    refinement: str
    key: str = ""

class CompletionMessage(BaseModel):
    role: str
    content: str

class CompletionRequest(BaseModel):
    model: str = ""
    messages: list[CompletionMessage]
    max_tokens: int = 2000
    temperature: float = 0.1


# --- Endpoints ---

_search_config = None


def search_config() -> list[str]:
    """rag.search_config_mismatches(), read once and logged by name; served on /api/health. Never written."""
    global _search_config
    if _search_config is None:
        from gateway.rag import search_config_mismatches
        _search_config = search_config_mismatches()
        for line in _search_config:
            security_log.warning(f"SEARCH_CONFIG_MISMATCH {line}")
    return _search_config


@app.get("/api/health")
async def health():
    # status stays "ok" (monitors read it); a mismatch is named in its own field and in the log
    return {"status": "ok", "name": get_domain()["name"], "version": "0.2.0",
            "search_config_mismatches": search_config(), "on_praxis_outage": ON_PRAXIS_OUTAGE}


async def find_passages(question: str) -> tuple[str, list[dict], list[str], int]:
    """THE retrieval path: both answering endpoints find their passages here, so neither can differ. Returns
    (context, the passages used, the extra search queries, rewrite_failed).

    rag.query_rewrite 1: one model call (rewrite.extra_queries) for up to 3 more search queries, searched with the
    question (rag.retrieve extra_queries). A model error there falls back to the question alone, counted as
    rewrite_failed=1; a local-only refusal (privacy.PrivacyError) is not caught: the ask fails, as it does today.
    rag.query_rewrite 0 (default): the question alone, and retrieve is called exactly as before.
    The extra queries only find passages: the caller sends the model the instruction, the passages and the
    question, and logs or returns their count only, never their text."""
    rewrites, rewrite_failed = [], 0
    if QUERY_REWRITE:
        try:
            rewrites = await rewrite.extra_queries(question)
        except privacy.PrivacyError:
            raise
        except Exception as e:
            rewrite_failed = 1
            cite_log.warning(f"REWRITE_FAILED error={type(e).__name__}")  # the type only: a message could carry text
    chunks = retrieve(question, extra_queries=rewrites) if rewrites else retrieve(question)
    context, chunks = build_context(question, chunks)
    return context, chunks, rewrites, rewrite_failed


@answer_router.post("/api/chat")
async def api_chat(req: ChatRequest, request: Request):
    client_ip = request.client.host if request.client else "unknown"

    # Rate limit
    if not _check_rate_limit(client_ip, "chat", RATE_CHAT):
        security_log.warning(f"RATE_LIMITED ip={client_ip} bucket=chat")
        return JSONResponse(status_code=429, content={"error": "Rate limit exceeded. Try again in a minute."})

    # Injection check
    if _check_injection(req.message):
        security_log.warning(f"INJECTION_BLOCKED ip={client_ip} input={privacy.logged_text(req.message, LOG_REQUEST_TEXT, 100)}")
        return JSONResponse(status_code=400, content={
            "error": get_domain()["refusal_message"] or "Please rephrase your question."
        })

    # Length check
    if len(req.message) > 2000:
        return JSONResponse(status_code=400, content={"error": "Question too long. Keep it under 2000 characters."})

    # Empty check
    if len(req.message.strip()) < 3:
        return JSONResponse(status_code=400, content={"error": "Please ask a question."})

    try:
        # Retrieve passages; the prompt is the instruction, these passages
        # (trimmed to llm.max_context_tokens if set) and the question.
        context, chunks, rewrites, rewrite_failed = await find_passages(req.message)
        sources = extract_sources(chunks)

        response, dropped, retried, dropped_first = await answer(req.message, context, len(chunks))
        cite_log.info(f"CITE path=/api/chat sources={len(chunks)} dropped={dropped} retried={int(retried)} "
                      f"dropped_first={dropped_first} rewrites={len(rewrites)} rewrite_failed={rewrite_failed}")

        from .cite import cited_refs
        return {
            "response": response,
            "sources": sources,
            "uncited_dropped": dropped,   # from the final checked answer, after a retry if one ran
            "cited_refs": cited_refs(response, len(chunks)),   # the passages the checked answer cites (one parser)
            "cite_retried": retried,
            "rewrites": len(rewrites),   # how many extra search queries ran (count only, never their text)
            "on_praxis_outage": ON_PRAXIS_OUTAGE,
        }
    except Exception as e:
        traceback.print_exc()
        return JSONResponse(status_code=500, content={"error": "An error occurred processing your question."})


@app.post("/api/correct")
async def api_refine(req: RefinementRequest, request: Request):
    """Record a user-submitted refinement in the local review file for a person
    to review. It is never sent anywhere and never reaches a prompt or the index. Off (review.enabled false): 404,
    before anything is read or written."""
    if not REVIEW_ENABLED:
        return PlainTextResponse("", status_code=404)
    client_ip = request.client.host if request.client else "unknown"

    if not EXPERT_KEY:
        return JSONResponse(status_code=503, content={
            "error": f"Refinements are off: no expert key is configured (${get_domain()['expert_key_env']})."
        })
    if not hmac.compare_digest(req.key.encode(), EXPERT_KEY.encode()):
        security_log.warning(f"BAD_EXPERT_KEY ip={client_ip}")
        return JSONResponse(status_code=403, content={
            "error": f"Refinement key required. Only authorized experts can submit refinements to {get_domain()['name']}."
        })

    # Rate limit refinements strictly
    if not _check_rate_limit(client_ip, "correct", RATE_REFINE):
        return JSONResponse(status_code=429, content={"error": "Too many refinements. Slow down."})

    # Injection check
    if _check_injection(req.refinement) or _check_injection(req.question):
        security_log.warning(f"INJECTION_IN_CORRECTION ip={client_ip}")
        return JSONResponse(status_code=400, content={"error": "Invalid refinement content."})

    # Length checks
    if len(req.refinement) > 5000 or len(req.question) > 2000:
        return JSONResponse(status_code=400, content={"error": "Content too long."})

    try:
        record_id = review.record(review_path(), get_domain()["name"], req.question, req.refinement)
        security_log.info(f"REFINEMENT_RECORDED ip={client_ip} id={record_id} question={privacy.logged_text(req.question, LOG_REQUEST_TEXT, 80)}")
        return {"status": "recorded", "id": record_id}
    except Exception:
        traceback.print_exc()
        return JSONResponse(status_code=500, content={"error": "Failed to save refinement."})


@answer_router.post("/v1/chat/completions")
async def openai_compat(req: CompletionRequest, request: Request):
    client_ip = request.client.host if request.client else "unknown"

    if not _check_rate_limit(client_ip, "chat", RATE_CHAT):
        return JSONResponse(status_code=429, content={"error": "rate_limit_exceeded"})

    user_msg = ""
    for m in reversed(req.messages):
        if m.role == "user":
            user_msg = m.content
            break

    if _check_injection(user_msg):
        security_log.warning(f"INJECTION_BLOCKED_COMPAT ip={client_ip}")
        return JSONResponse(status_code=400, content={"error": "invalid_request"})

    context, chunks, rewrites, rewrite_failed = await find_passages(user_msg)

    response, dropped, retried, dropped_first = await answer(user_msg, context, len(chunks))
    cite_log.info(f"CITE path=/v1/chat/completions sources={len(chunks)} dropped={dropped} retried={int(retried)} "
                  f"dropped_first={dropped_first} rewrites={len(rewrites)} rewrite_failed={rewrite_failed}")

    return {
        "id": f"chatcmpl-{uuid.uuid4().hex[:8]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": req.model,
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": response},
            "finish_reason": "stop",
        }],
    }


# --- Admin (locked down) ---

@app.get("/api/admin/bans")
async def admin_bans(request: Request):
    """View banned IPs — only from tailnet."""
    client_ip = request.client.host if request.client else "unknown"
    if not client_ip.startswith("100."):  # Tailscale IPs
        return PlainTextResponse("", status_code=404)
    now = time.time()
    active = {ip: int(until - now) for ip, until in _banned_ips.items() if until > now}
    return {"banned_ips": active, "total": len(active)}


# --- Serve UI ---

def _ui_dir() -> Path:
    """server.ui_dir in gateway.yaml (relative to core/, like review.path), else core/ui. Contained: only core/ui or
    the ACTIVE vertical's ui/ (or below), else the gateway refuses to start. Anything wider would serve config, logs,
    source, a review file or a Chroma store through the static route."""
    from gateway.llm import _load_config
    from gateway.domain import VERTICALS_DIR, active_vertical
    rel = ((_load_config() or {}).get("server") or {}).get("ui_dir")
    base = Path(__file__).parent.parent
    if not rel:
        return base / "ui"
    path = (base / rel).resolve()
    vid = active_vertical()
    allowed = [(base / "ui").resolve()] + ([(VERTICALS_DIR / vid / "ui").resolve()] if vid else [])
    if not any(path == a or a in path.parents for a in allowed):
        raise ValueError(f"server.ui_dir {rel!r} resolves to {path}, not core/ui or the active vertical's ui/: refused")
    return path


ui_dir = _ui_dir()
if ui_dir.exists():
    @app.get("/")
    async def index():
        return FileResponse(ui_dir / "index.html")

    @app.get("/about")
    async def about():
        return FileResponse(ui_dir / "about.html")

    @app.get("/robots.txt")
    async def robots():
        return FileResponse(ui_dir / "robots.txt", media_type="text/plain")

    @app.get("/favicon.ico")
    async def favicon():
        return PlainTextResponse("", status_code=204)

    app.mount("/ui", StaticFiles(directory=str(ui_dir)), name="ui")


# Mounted last, after every answering route is defined on it (include_router copies the routes it holds now).
app.include_router(answer_router)
