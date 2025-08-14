# app/main.py
import os
import logging
from typing import Dict, List

from fastapi import FastAPI, Request, Form, Depends
from fastapi.responses import RedirectResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from sqlalchemy.orm import Session

# --- logging early so Render shows something even on import failures
logging.basicConfig(level=logging.INFO)
log = logging.getLogger("hit4power")

# --- env & safe dirs (works on Render and locally)
DATA_DIR = os.getenv("DATA_DIR", "/data")
try:
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(os.path.join(DATA_DIR, "uploads", "avatars"), exist_ok=True)
    os.makedirs(os.path.join(DATA_DIR, "uploads", "drills"), exist_ok=True)
except Exception as e:
    DATA_DIR = "data"
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(os.path.join(DATA_DIR, "uploads", "avatars"), exist_ok=True)
    os.makedirs(os.path.join(DATA_DIR, "uploads", "drills"), exist_ok=True)
    log.warning("Falling back to ./data: %s", e)

SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret")
INSTRUCTOR_CODE = os.getenv("INSTRUCTOR_CODE", "H4P-COACH")

# --- package-local imports (IMPORTANT: keep these relative)
from .database import SessionLocal  # noqa: E402
from . import models, crud  # noqa: E402

# auto-create tables if not already created
models.Base.metadata.create_all(bind=models.engine)

# --- app & templating
app = FastAPI(title="Hit4Power")
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY)

# static & templates
app.mount(
    "/static",
    StaticFiles(directory=os.path.join(os.path.dirname(__file__), "static")),
    name="static",
)
templates = Jinja2Templates(directory=os.path.join(os.path.dirname(__file__), "templates"))

# brand links used in footers
INSTAGRAM_URL = "https://www.instagram.com/hit4.power/"
WEBSITE_URL = "https://www.hit4power.com/"

# ----- DB dependency
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ============== Health & Root ==============

@app.get("/healthz")
def healthz():
    return {"ok": True}

@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse(url="/login", status_code=302)


# ============== Auth (Player & Instructor) ==============

@app.get("/login", response_class=HTMLResponse)
def login_get(request: Request):
    flash = request.session.pop("flash", None)
    return templates.TemplateResponse(
        "login.html",
        {
            "request": request,
            "flash": flash,
            "instagram_url": INSTAGRAM_URL,
            "website_url": WEBSITE_URL,
            "is_instructor": bool(request.session.get("is_instructor")),
            "player_id": request.session.get("player_id"),
        },
    )

@app.post("/login/player")
def login_player_post(request: Request, code: str = Form(...), db: Session = Depends(get_db)):
    player = crud.get_player_by_login_code(db, code.strip())
    if not player:
        request.session["flash"] = {"type": "error", "text": "Invalid login code. Please try again."}
        return RedirectResponse(url="/login", status_code=303)
    request.session.clear()
    request.session["player_id"] = player.id
    return RedirectResponse(url="/player/dashboard", status_code=302)

@app.post("/login/instructor")
def login_instructor_post(request: Request, code: str = Form(...)):
    if code.strip() != INSTRUCTOR_CODE:
        request.session["flash"] = {"type": "error", "text": "Invalid instructor code."}
        return RedirectResponse(url="/login", status_code=303)
    request.session.clear()
    request.session["is_instructor"] = True
    return RedirectResponse(url="/instructor/roster", status_code=302)

@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse(url="/login", status_code=302)


# ============== Player Dashboard (read-only) ==============

@app.get("/player/dashboard", response_class=HTMLResponse)
def player_dashboard(request: Request, db: Session = Depends(get_db)):
    player_id = request.session.get("player_id")
    if not player_id:
        return RedirectResponse(url="/login", status_code=302)
    player = crud.get_player(db, player_id)
    if not player:
        request.session.clear()
        return RedirectResponse(url="/login", status_code=302)

    # Only show Exit Velocity chart per your spec
    metrics = crud.get_player_metrics(db, player_id)
    # shape chart data {labels: [...], values: [...]}
    labels, values = [], []
    for m in metrics:
        labels.append(m.recorded_at.strftime("%Y-%m-%d"))
        values.append(m.exit_velocity or 0)

    return templates.TemplateResponse(
        "player_dashboard.html",
        {
            "request": request,
            "player": player,
            "chart_labels": labels,
            "chart_values": values,
            "instagram_url": INSTAGRAM_URL,
            "website_url": WEBSITE_URL,
        },
    )


# ============== Instructor: Roster (grouped by age) ==============

AGE_BUCKETS = [
    ("7–9", 7, 9),
    ("10–12", 10, 12),
    ("13–15", 13, 15),
    ("16–18", 16, 18),
    ("18+", 18, 100),
]

def group_players_by_age(players) -> Dict[str, list]:
    grouped: Dict[str, List] = {label: [] for (label, _, _) in AGE_BUCKETS}
    for p in players:
        for label, lo, hi in AGE_BUCKETS:
            # 18+ bucket includes 18 and above
            if (label == "18+" and p.age >= 18) or (lo <= p.age <= hi and label != "18+"):
                grouped[label].append(p)
                break
    return grouped

def require_instructor(request: Request) -> bool:
    return bool(request.session.get("is_instructor"))

@app.get("/instructor/roster", response_class=HTMLResponse)
def instructor_roster(request: Request, db: Session = Depends(get_db)):
    if not require_instructor(request):
        return RedirectResponse(url="/login", status_code=302)
    flash = request.session.pop("flash", None)
    players = crud.list_players(db)
    grouped = group_players_by_age(players)
    # simple counts for "My List" badge if you use it elsewhere
    my_list_count = crud.count_starred_for_instructor(db, instructor_id=1) if hasattr(crud, "count_starred_for_instructor") else 0
    return templates.TemplateResponse(
        "instructor_roster.html",
        {
            "request": request,
            "flash": flash,
            "grouped": grouped,
            "my_list_count": my_list_count,
            "instagram_url": INSTAGRAM_URL,
            "website_url": WEBSITE_URL,
        },
    )


# ============== Instructor: Create Player (FLASH LOGIN CODE) ==============

@app.get("/instructor/create", response_class=HTMLResponse)
def instructor_create_get(request: Request):
    if not require_instructor(request):
        return RedirectResponse(url="/login", status_code=302)
    flash = request.session.pop("flash", None)
    return templates.TemplateResponse(
        "instructor_create.html",
        {
            "request": request,
            "flash": flash,
            "instagram_url": INSTAGRAM_URL,
            "website_url": WEBSITE_URL,
        },
    )

@app.post("/instructor/create")
def instructor_create_post(
    request: Request,
    name: str = Form(...),
    age: int = Form(...),
    phone: str = Form(""),
    db: Session = Depends(get_db),
):
    if not require_instructor(request):
        return RedirectResponse(url="/login", status_code=302)

    player = crud.create_player(db, name=name, age=age, phone=phone)

    # Ensure we have a login_code (in case your CRUD didn't set it)
    if not getattr(player, "login_code", None):
        new_code = crud.reset_login_code(db, player.id) if hasattr(crud, "reset_login_code") else crud.generate_login_code(db, player.id)
        player.login_code = new_code

    # FLASH the code so the GET shows a green banner with Copy button
    request.session["flash"] = {
        "type": "success",
        "text": f"Player created. Login code: {player.login_code}",
        "code": player.login_code,
        "name": player.name,
    }
    return RedirectResponse(url="/instructor/create", status_code=303)


# ============== Instructor: Player detail & Reset Code ==============

@app.get("/instructor/players/{player_id}", response_class=HTMLResponse)
def instructor_player_detail(request: Request, player_id: int, db: Session = Depends(get_db)):
    if not require_instructor(request):
        return RedirectResponse(url="/login", status_code=302)
    flash = request.session.pop("flash", None)
    player = crud.get_player(db, player_id)
    if not player:
        request.session["flash"] = {"type": "error", "text": "Player not found."}
        return RedirectResponse(url="/instructor/roster", status_code=303)

    return templates.TemplateResponse(
        "instructor_players.html",
        {
            "request": request,
            "flash": flash,
            "player": player,
            "instagram_url": INSTAGRAM_URL,
            "website_url": WEBSITE_URL,
        },
    )

@app.post("/instructor/players/{player_id}/reset-code")
def instructor_reset_code(request: Request, player_id: int, db: Session = Depends(get_db)):
    if not require_instructor(request):
        return RedirectResponse(url="/login", status_code=302)
    if hasattr(crud, "reset_login_code"):
        new_code = crud.reset_login_code(db, player_id)
    else:
        new_code = crud.generate_login_code(db, player_id)
    request.session["flash"] = {"type": "success", "text": f"Login code reset: {new_code}", "code": new_code}
    # send user back where they came from if possible
    back = request.headers.get("referer") or f"/instructor/players/{player_id}"
    return RedirectResponse(url=back, status_code=303)


# ============== Optional: simple favorites/star toggle (no animation here) ==============

@app.post("/instructor/players/{player_id}/star")
def instructor_toggle_star(request: Request, player_id: int, db: Session = Depends(get_db)):
    if not require_instructor(request):
        return RedirectResponse(url="/login", status_code=302)
    if hasattr(crud, "toggle_star_for_instructor"):
        crud.toggle_star_for_instructor(db, instructor_id=1, player_id=player_id)
    return RedirectResponse(url=request.headers.get("referer") or "/instructor/roster", status_code=303)
