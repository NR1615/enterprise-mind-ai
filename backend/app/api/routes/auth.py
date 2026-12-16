from fastapi import APIRouter, Depends

from app.core.security import get_current_user, require_admin
from app.schemas import Profile

router = APIRouter(tags=["Auth"])


@router.get("/auth/me", response_model=Profile)
def get_my_profile(user: dict = Depends(get_current_user)) -> dict:
    return user


@router.get("/admin/health")
def admin_health(admin: dict = Depends(require_admin)) -> dict:
    return {"status": "healthy", "message": "Admin access granted", "user_id": admin["user_id"]}
