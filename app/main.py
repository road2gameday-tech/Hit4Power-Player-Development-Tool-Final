import os
import csv
import secrets
from datetime import datetime
from typing import Optional, List

from fastapi import FastAPI, Request, Form, UploadFile, File, Depends, HTTPException, BackgroundTasks
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from sqlalchemy.orm import Session
from sqlalchemy import select, func, delete

from .database import SessionLocal
from .models import Player, Metric, Note, Drill, AssignedDrill, InstructorList, AGE_GROUPS
from .utils import send_sms, safe_phone

APP_TITLE = "Hit4Power"
INSTRUCTOR_CODE = os.getenv("INSTRUCTOR_CODE", "H4P-COACH")
SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret")

app = FastAPI(title=APP_TITLE)
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY)

# Static files
app.mount("/static", StaticFiles(directory="app/static"), name="static")

# ----------------- DB dependency -----------------
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# ----------------- Jinja templates -----------------
from fastapi.templating import Jinja2Templates
templates = Jinja2Templates(directory="app/templates")

def _initials(name: str) -> str:
    if not name:
        return "H4P"
    parts = [p for p in name.strip().split() if p]
    if not parts:
        return "H4P"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()

def _name_clean(name: str) -> str:
    return (name or "").strip()

templates.env.filters["initials"] = _initials
templates.env.filters["name_clean"] = _name_clean

# ----------------- Helpers -----------------
def require_instructor(request: Request):
    if request.session.get("user_type") != "instructor":
        raise HTTPException(status_code=401, detail="Instructor login required")

def current_player_id(request: Request) -> Optional[int]:
    if request.session.get("user_type") == "player":
        return request.session.get("player_id")
    return None

def allowed_age_group(age: str) -> str:
    return age if age in AGE_GROUPS else "18+"

def chart_data(metrics: List[Metric]):
    metrics_sorted = sorted(metrics, key=lambda m: m.date or datetime.utcnow())
    labels = [(m.date or datetime.utcnow()).strftime("%b %d") for m in metrics_sorted][-30:]
    ev = [m.exit_velocity for m in metrics_sorted][-30:]
    return labels, ev

# ----------------- Routes -----------------

@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    return RedirectResponse("/login", status_code=302)

# ---- Login (Player) ----
@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse("login.html", {"request": request})

@app.post("/login")
def login(request: Request, code: str = Form(...), db: Session = Depends(get_db)):
    code = code.strip()
    player = db.scalars(select(Player).where(Player.login_code == code)).first()
    if not player:
        return templates.TemplateResponse("login.html", {"request": request, "error": "Invalid login code."}, status_code=400)
    request.session.clear()
    request.session["user_type"] = "player"
    request.session["player_id"] = player.id
    return RedirectResponse(f"/player/{player.id}", status_code=303)

# ---- Login (Instructor) ----
@app.get("/instructor/login", response_class=HTMLResponse)
def instructor_login_page(request: Request):
    return templates.TemplateResponse("instructor_login.html", {"request": request})

@app.post("/instructor/login")
def instructor_login(request: Request, code: str = Form(...)):
    if code.strip() != INSTRUCTOR_CODE:
        return templates.TemplateResponse("instructor_login.html", {"request": request, "error": "Incorrect code."}, status_code=400)
    request.session.clear()
    request.session["user_type"] = "instructor"
    return RedirectResponse("/instructor/players", status_code=303)

@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)

# ---- Player Dashboard ----
@app.get("/player/{player_id}", response_class=HTMLResponse)
def player_dashboard(player_id: int, request: Request, db: Session = Depends(get_db)):
    is_instructor = request.session.get("user_type") == "instructor"

    player = db.get(Player, player_id)
    if not player:
        raise HTTPException(status_code=404, detail="Player not found")

    metrics = db.scalars(select(Metric).where(Metric.player_id == player_id).order_by(Metric.date.desc())).all()
    latest = metrics[0] if metrics else None

    # Notes: player sees only shared notes; instructors see all
    if is_instructor:
        notes = db.scalars(select(Note).where(Note.player_id == player_id).order_by(Note.created_at.desc())).all()
    else:
        notes = db.scalars(select(Note).where(Note.player_id == player_id, Note.private == False).order_by(Note.created_at.desc())).all()  # noqa: E712

    labels, ev = chart_data(list(reversed(metrics))) if metrics else ([], [])

    assigned = db.execute(
        select(Drill.title, Drill.file_path).join(AssignedDrill, AssignedDrill.drill_id == Drill.id).where(AssignedDrill.player_id == player_id).order_by(AssignedDrill.created_at.desc())
    ).all()

    return templates.TemplateResponse(
        "dashboard.html",
        {
            "request": request,
            "player": player,
            "metrics": metrics,
            "latest": latest,
            "notes": notes,
            "assigned_drills": [{"title": t, "file_path": p} for (t, p) in assigned],
            "is_instructor": is_instructor,
            "chart_labels": labels,
            "chart_ev": ev,
        },
    )

# ---- Metrics (Instructor only) ----
@app.post("/metrics/add")
def add_metrics(
    request: Request,
    player_id: Optional[int] = Form(None),
    exit_velocity: Optional[float] = Form(None),
    spin_rate: Optional[int] = Form(None),
    launch_angle: Optional[float] = Form(None),
    db: Session = Depends(get_db),
):
    require_instructor(request)
    pid = player_id or request.query_params.get("player_id")
    pid = int(pid) if pid else None
    if not pid:
        raise HTTPException(status_code=400, detail="Missing player_id")
    player = db.get(Player, pid)
    if not player:
        raise HTTPException(status_code=404, detail="Player not found")

    m = Metric(player_id=pid, exit_velocity=exit_velocity, spin_rate=spin_rate, launch_angle=launch_angle, date=datetime.utcnow())
    db.add(m)
    db.commit()
    return RedirectResponse(f"/player/{pid}", status_code=303)

# ---- Notes (Instructor) ----
@app.post("/notes/add")
def add_note(
    request: Request,
    background_tasks: BackgroundTasks,
    player_id: Optional[int] = Form(None),
    body: str = Form(...),
    share: Optional[str] = Form(None),
    text_player: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    require_instructor(request)
    pid = player_id or request.query_params.get("player_id")
    pid = int(pid) if pid else None
    if not pid:
        raise HTTPException(status_code=400, detail="Missing player_id")
    player = db.get(Player, pid)
    if not player:
        raise HTTPException(status_code=404, detail="Player not found")

    is_private = not bool(share)
    note = Note(player_id=pid, body=body.strip(), private=is_private, created_at=datetime.utcnow())
    db.add(note)
    db.commit()

    if text_player and player.phone:
        phone = safe_phone(player.phone)
        if phone:
            background_tasks.add_task(send_sms, phone, f"Coach note added for {player.name}: {body[:140]}")
    return RedirectResponse(f"/player/{pid}", status_code=303)

# ---- Drills (Instructor only) ----
@app.get("/drills", response_class=HTMLResponse)
def drills_library(request: Request, db: Session = Depends(get_db)):
    require_instructor(request)
    drills = db.scalars(select(Drill).order_by(Drill.title.asc())).all()
    players = db.scalars(select(Player).order_by(Player.name.asc())).all()
    return templates.TemplateResponse("drills.html", {"request": request, "drills": drills, "players": players})

@app.post("/drills/upload")
def upload_drill(request: Request, title: str = Form(...), file: UploadFile = File(...), db: Session = Depends(get_db)):
    require_instructor(request)
    os.makedirs("app/static/uploads/drills", exist_ok=True)
    fname = f"{secrets.token_hex(6)}_{file.filename}"
    dest = os.path.join("app/static/uploads/drills", fname)
    with open(dest, "wb") as f:
        f.write(file.file.read())
    rel = f"/static/uploads/drills/{fname}"
    d = Drill(title=title.strip(), file_path=rel)
    db.add(d); db.commit()
    return RedirectResponse("/drills", status_code=303)

@app.post("/drills/assign")
def assign_drill(request: Request, player_id: int = Form(...), drill_id: int = Form(...), db: Session = Depends(get_db)):
    require_instructor(request)
    if not db.get(Player, player_id) or not db.get(Drill, drill_id):
        raise HTTPException(status_code=404, detail="Invalid player or drill")
    db.add(AssignedDrill(player_id=player_id, drill_id=drill_id))
    db.commit()
    return RedirectResponse(f"/player/{player_id}", status_code=303)

# ---- Instructor Roster ----
@app.get("/instructor/players", response_class=HTMLResponse)
def instructor_players(request: Request, db: Session = Depends(get_db)):
    require_instructor(request)
    players_by_age = {g: [] for g in AGE_GROUPS}
    for p in db.scalars(select(Player).order_by(Player.name.asc())).all():
        players_by_age.setdefault(p.age_group, []).append(p)

    my_list_count = db.scalar(select(func.count()).select_from(InstructorList)) or 0
    favorites = set(x[0] for x in db.execute(select(InstructorList.player_id)).all())

    return templates.TemplateResponse(
        "instructor_players.html",
        {"request": request, "players_by_age": players_by_age, "favorites": favorites, "my_list_count": my_list_count, "age_groups": AGE_GROUPS},
    )

@app.post("/instructor/favorite")
async def toggle_favorite(request: Request, player_id: int = Form(...), db: Session = Depends(get_db)):
    require_instructor(request)
    row = db.scalars(select(InstructorList).where(InstructorList.player_id == player_id)).first()
    active = False
    if row:
        db.execute(delete(InstructorList).where(InstructorList.player_id == player_id))
        db.commit()
        active = False
    else:
        db.add(InstructorList(player_id=player_id)); db.commit()
        active = True
    return JSONResponse({"ok": True, "active": active})

# ---- Player Image (Instructor) ----
@app.post("/player/{player_id}/image")
def upload_player_image(player_id: int, request: Request, file: UploadFile = File(...), db: Session = Depends(get_db)):
    require_instructor(request)
    player = db.get(Player, player_id)
    if not player:
        raise HTTPException(status_code=404, detail="Player not found")
    os.makedirs("app/static/uploads/players", exist_ok=True)
    fname = f"{secrets.token_hex(6)}_{file.filename}"
    dest = os.path.join("app/static/uploads/players", fname)
    with open(dest, "wb") as f:
        f.write(file.file.read())
    rel = f"/static/uploads/players/{fname}"
    player.image_path = rel
    db.commit()
    return RedirectResponse(f"/player/{player_id}", status_code=303)

# ---- CSV Import (Instructor) ----
@app.get("/import", response_class=HTMLResponse)
def import_page(request: Request):
    require_instructor(request)
    return templates.TemplateResponse("import_players.html", {"request": request})

@app.post("/import")
def import_csv(request: Request, file: UploadFile = File(...), db: Session = Depends(get_db)):
    require_instructor(request)
    content = file.file.read().decode("utf-8", errors="ignore").splitlines()
    reader = csv.DictReader(content)
    for row in reader:
        name = (row.get("name") or "").strip()
        email = (row.get("email") or "").strip()
        phone = safe_phone(row.get("phone"))
        age_group = (row.get("age_group") or "").strip()
        age_group = age_group if age_group in AGE_GROUPS else "18+"
        code = (row.get("login_code") or "").strip() or secrets.token_urlsafe(5).upper()
        if not name:
            continue
        if not code or len(code) < 4:
            code = secrets.token_urlsafe(6).upper()
        if not email:
            email = None
        p = Player(name=name, email=email, phone=phone, age_group=age_group, login_code=code)
        db.add(p)
    db.commit()
    return RedirectResponse("/instructor/players", status_code=303)

# ---- Create Player (Instructor) ----
@app.get("/create-player", response_class=HTMLResponse)
def create_player_page(request: Request):
    require_instructor(request)
    return templates.TemplateResponse("create_player.html", {"request": request, "age_groups": AGE_GROUPS})

@app.post("/create-player")
def create_player(request: Request, name: str = Form(...), email: Optional[str] = Form(None), phone: Optional[str] = Form(None), age_group: str = Form(...), db: Session = Depends(get_db)):
    require_instructor(request)
    code = secrets.token_urlsafe(5).upper()
    phone = safe_phone(phone)
    p = Player(name=name.strip(), email=(email or "").strip() or None, phone=phone, age_group=age_group if age_group in AGE_GROUPS else "18+", login_code=code)
    db.add(p); db.commit()
    return RedirectResponse("/instructor/players", status_code=303)

# ---- Static logos helper (optional) ----
@app.get("/logo-light.png")
def logo_light():
    return FileResponse("app/static/logo-light.png")

@app.get("/logo-dark.png")
def logo_dark():
    return FileResponse("app/static/logo-dark.png")
