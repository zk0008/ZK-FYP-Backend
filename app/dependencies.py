from functools import lru_cache

from fastapi import Depends, HTTPException, Request, status
from supabase import create_client, Client

from app.config import Settings
from app.constants import UserRole


@lru_cache
def get_settings() -> Settings:
    return Settings()


@lru_cache
def get_supabase() -> Client:
    settings = get_settings()

    supabase = create_client(settings.SUPABASE_URL, settings.SUPABASE_SERVICE_ROLE_KEY)
    return supabase


def require_role(*allowed_roles: UserRole):
    async def dependency(request: Request):
        if request.state.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action"
            )
    return Depends(dependency)
