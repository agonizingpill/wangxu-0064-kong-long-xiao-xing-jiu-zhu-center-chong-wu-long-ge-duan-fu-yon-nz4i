"""Mount cage rail inventory and measured divider batch release."""
from fastapi import APIRouter

from domain import clip_routes, reuse_routes, stock_routes

router = APIRouter()
router.include_router(stock_routes.router)
router.include_router(reuse_routes.router)
router.include_router(clip_routes.router)
