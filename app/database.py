import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

DB_URL = os.getenv("DATABASE_URL")
connect_args = {}

if not DB_URL:
    os.makedirs("./data", exist_ok=True)
    DB_URL = "sqlite:///./data/h4p.db"
    connect_args = {"check_same_thread": False}

engine = create_engine(DB_URL, pool_pre_ping=True, connect_args=connect_args)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

def init_db():
    from . import models  # noqa: F401
    Base.metadata.create_all(bind=engine)

init_db()
