import os
import re
import uvicorn
from fastapi import FastAPI, HTTPException, Depends, status, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, field_validator
from sqlalchemy import create_engine, Column, Integer, String
from sqlalchemy.orm import sessionmaker, Session, declarative_base
from passlib.context import CryptContext
import jwt
import datetime

# Secret key: read from the environment in production, fall back for local dev.
SECRET_KEY = os.getenv("JWT_SECRET", "my_secret_distributed_key")
ALGORITHM = "HS256"
# Allow overriding the DB location (e.g. a Docker named volume at /app/data/users.db).
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./users.db")

# Make sure the parent directory of a SQLite file exists before SQLAlchemy opens it.
if DATABASE_URL.startswith("sqlite"):
    db_path = DATABASE_URL.split("sqlite:///")[-1]
    parent = os.path.dirname(db_path)
    if parent:
        os.makedirs(parent, exist_ok=True)

Base = declarative_base()
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

class UserDB(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True)
    hashed_password = Column(String)

Base.metadata.create_all(bind=engine)

app = FastAPI(title="Auth Service")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"], 
)

pwd_context = CryptContext(schemes=["bcrypt_sha256"], deprecated="auto")

class UserCreate(BaseModel):
    username: str
    password: str

    @field_validator("username")
    @classmethod
    def validate_username(cls, v: str) -> str:
        v = (v or "").strip()
        if not (3 <= len(v) <= 32):
            raise ValueError("Username must be between 3 and 32 characters")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", v):
            raise ValueError(
                "Username may only contain letters, numbers, '.', '_' and '-'"
            )
        return v

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        if len(v or "") < 6:
            raise ValueError("Password must be at least 6 characters long")
        return v

class Token(BaseModel):
    access_token: str
    token_type: str


class UserLogin(BaseModel):
    username: str
    password: str

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def create_access_token(data: dict):
    to_encode = data.copy()
    expire = datetime.datetime.utcnow() + datetime.timedelta(minutes=30)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

@app.post("/register", status_code=status.HTTP_201_CREATED)
def register(user: UserCreate, db: Session = Depends(get_db)):
    if db.query(UserDB).filter(UserDB.username == user.username).first():
        raise HTTPException(status_code=400, detail="Username already registered")

    hashed_pw = pwd_context.hash(user.password)
    new_user = UserDB(username=user.username, hashed_password=hashed_pw)
    db.add(new_user)
    db.commit()
    return {"message": "User created successfully", "username": user.username}


@app.post("/login", response_model=Token)
def login(user: UserLogin, db: Session = Depends(get_db)):
    db_user = db.query(UserDB).filter(UserDB.username == user.username).first()
    
    if not db_user or not pwd_context.verify(user.password, db_user.hashed_password):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    
    token = create_access_token(data={"sub": db_user.username})
    return {"access_token": token, "token_type": "bearer"}


def _verify_token(token: str):
    """Valida o JWT e devolve o username (sub). Lança 401 se inválido."""
    try:
        decoded = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        who = decoded.get("sub")
        if who is None:
            raise HTTPException(status_code=401, detail="Invalid token")
        return who
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Could not validate credentials")


@app.get("/users")
def list_users(token: str = Query(...), db: Session = Depends(get_db)):
    """Lista os handles de todos os usuários cadastrados (requer token válido)."""
    _verify_token(token)
    users = db.query(UserDB.username).order_by(UserDB.username).all()
    return [{"username": u[0]} for u in users]

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)