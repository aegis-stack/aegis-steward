"""Authentication API routes."""

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm

from app.components.backend.api.auth import admin, sessions
from app.components.backend.api.auth.sessions import sign_in
from app.components.backend.api.deps import (
    login_rate_limit,
    register_rate_limit,
)
from app.components.backend.security.rate_limit import get_client_ip
from app.core.audit import AuditEmitter, get_audit
from app.core.config import settings
from app.models.user import (
    TokenResponse,
    UserCreate,
    UserResponse,
)
from app.services.auth.deps import (
    get_refresh_service,
    get_session_token,
    get_user_service,
)
from app.services.auth.service import (
    RefreshService,
    UserService,
    get_current_user_from_token,
)

router = APIRouter(prefix="/auth", tags=["authentication"])

# Sub-routers carry no prefix, tags or dependencies of their own:
# include_router hands them this router's, so every path stays what
# it was before the split.
router.include_router(sessions.router)
router.include_router(admin.router)


@router.post("/register", response_model=UserResponse)
async def register(
    request: Request,
    response: Response,
    user_data: UserCreate,
    user_service: UserService = Depends(get_user_service),
    refresh_service: RefreshService = Depends(get_refresh_service),
    audit: AuditEmitter = Depends(get_audit),
    _rate_limit: None = Depends(register_rate_limit),
):
    """Register a new user and sign them in via session cookie."""
    if not settings.REGISTRATION_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Registration is closed"
        )

    # Check if user already exists
    existing_user = await user_service.get_user_by_email(user_data.email)
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Email already registered"
        )

    # Create new user
    user = await user_service.create_user(user_data)

    await audit.emit(
        "auth.user_registered",
        actor_email=user_data.email,
        target_type="user",
        target_id=user.id,
    )

    # Auto-sign-in: the client lands signed in without a second round-trip.
    await sign_in(request, response, user, "password", refresh_service)

    return UserResponse.model_validate(user)


@router.post("/token", response_model=TokenResponse)
async def login(
    request: Request,
    response: Response,
    form_data: OAuth2PasswordRequestForm = Depends(),
    user_service: UserService = Depends(get_user_service),
    refresh_service: RefreshService = Depends(get_refresh_service),
    audit: AuditEmitter = Depends(get_audit),
    _rate_limit: None = Depends(login_rate_limit),
) -> TokenResponse:
    """Login and get access token.

    Sets the HttpOnly ``<project>_session`` cookie *and* returns the token in
    the JSON body. Browser-based callers rely on the cookie; pure API
    clients (CLIs, tests) keep using the bearer token from the body.
    """
    ip_address = get_client_ip(request)

    user, refused = await user_service.authenticate_credentials(
        form_data.username, form_data.password
    )

    # A locked account answers the same 401 "Incorrect email or password"
    # as a wrong one, with its own audit event: a distinct 403 leaked email
    # existence (ten random passwords, then the 401/403 split enumerated
    # registered accounts).
    if refused in ("locked", "invalid") or user is None:
        if refused == "locked":
            await audit.emit("auth.login_locked", actor_email=form_data.username)
        else:
            await audit.emit(
                "auth.login_failed",
                actor_email=form_data.username,
                ip_address=ip_address,
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Disabled is named only after the right password, so only someone who
    # already knows it learns that the account is disabled.
    if refused == "disabled":
        await audit.emit(
            "auth.login_disabled",
            actor_email=form_data.username,
            actor_id=user.id,
            ip_address=ip_address,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Account disabled"
        )

    access_token = await sign_in(request, response, user, "password", refresh_service)

    await audit.emit(
        "auth.login_success",
        actor_email=form_data.username,
        actor_id=user.id,
        ip_address=ip_address,
    )

    return TokenResponse(access_token=access_token)


@router.get("/me", response_model=UserResponse)
async def get_current_user(
    token: str | None = Depends(get_session_token),
    user_service: UserService = Depends(get_user_service),
) -> UserResponse:
    """Get current authenticated user."""
    user = await get_current_user_from_token(token, user_service, guests=True)
    return UserResponse.model_validate(user)
