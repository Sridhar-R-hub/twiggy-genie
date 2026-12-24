"""API route registration."""

from fastapi import APIRouter

from backend.app.api.routes.addresses import router as addresses_router
from backend.app.api.routes.auth import router as auth_router
from backend.app.api.routes.cart import router as cart_router
from backend.app.api.routes.catalog import router as catalog_router
from backend.app.api.routes.evaluation import router as evaluation_router
from backend.app.api.routes.genie import router as genie_router
from backend.app.api.routes.health import router as health_router
from backend.app.api.routes.orders import router as orders_router
from backend.app.api.routes.profile import router as profile_router

router = APIRouter()
router.include_router(health_router)
router.include_router(auth_router)
router.include_router(profile_router)
router.include_router(addresses_router)
router.include_router(evaluation_router)
router.include_router(catalog_router)
router.include_router(cart_router)
router.include_router(orders_router)
router.include_router(genie_router)
