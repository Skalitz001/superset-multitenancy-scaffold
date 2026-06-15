from src.control_plane.app.db.session import Base, SessionLocal, engine
from src.control_plane.app.models.entities import PlatformRole

DEFAULT_ROLES = [
    ("Super Admin", "Full platform access", 100),
    ("Admin", "Organization administrator", 80),
    ("Manager", "Team or department manager", 50),
    ("User", "Superset workspace user", 10),
]


def main():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        for name, description, rank in DEFAULT_ROLES:
            if not db.query(PlatformRole).filter_by(name=name).first():
                db.add(PlatformRole(name=name, description=description, level_rank=rank))
        db.commit()
        print("Database initialized with default platform roles.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
