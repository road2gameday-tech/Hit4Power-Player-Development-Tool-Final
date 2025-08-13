from datetime import datetime
from sqlalchemy import Column, Integer, String, Float, Boolean, DateTime, ForeignKey, Text
from sqlalchemy.orm import relationship
from .database import Base

AGE_GROUPS = ["7-9", "10-12", "13-15", "16-18", "18+"]

class Player(Base):
    __tablename__ = "players"
    id = Column(Integer, primary_key=True, index=True)

    name = Column(String(200), nullable=False)
    email = Column(String(200), nullable=True, index=True)
    phone = Column(String(50), nullable=True)
    age_group = Column(String(20), nullable=False, default="18+")
    login_code = Column(String(20), nullable=False, unique=True, index=True)
    image_path = Column(String(500), nullable=True)

    metrics = relationship("Metric", back_populates="player", cascade="all, delete-orphan")
    notes = relationship("Note", back_populates="player", cascade="all, delete-orphan")

class Metric(Base):
    __tablename__ = "metrics"
    id = Column(Integer, primary_key=True, index=True)

    player_id = Column(Integer, ForeignKey("players.id", ondelete="CASCADE"), nullable=False, index=True)
    date = Column(DateTime, nullable=True, default=datetime.utcnow)

    exit_velocity = Column(Float, nullable=True)   # MPH
    spin_rate = Column(Integer, nullable=True)     # rpm
    launch_angle = Column(Float, nullable=True)    # degrees

    player = relationship("Player", back_populates="metrics")

class Note(Base):
    __tablename__ = "notes"
    id = Column(Integer, primary_key=True, index=True)

    player_id = Column(Integer, ForeignKey("players.id", ondelete="CASCADE"), nullable=False, index=True)
    body = Column(Text, nullable=False)
    private = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    player = relationship("Player", back_populates="notes")

class Drill(Base):
    __tablename__ = "drills"
    id = Column(Integer, primary_key=True, index=True)

    title = Column(String(200), nullable=False)
    file_path = Column(String(500), nullable=False)  # URL or static path

class AssignedDrill(Base):
    __tablename__ = "assigned_drills"
    id = Column(Integer, primary_key=True, index=True)

    player_id = Column(Integer, ForeignKey("players.id", ondelete="CASCADE"), nullable=False, index=True)
    drill_id = Column(Integer, ForeignKey("drills.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

class InstructorList(Base):
    __tablename__ = "instructor_list"
    id = Column(Integer, primary_key=True, index=True)
    player_id = Column(Integer, ForeignKey("players.id", ondelete="CASCADE"), unique=True, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
