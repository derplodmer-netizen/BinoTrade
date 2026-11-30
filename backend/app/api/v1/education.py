"""/education — user side (catalog, course, lesson, progress, paid unlock)."""
from __future__ import annotations

from fastapi import APIRouter, Depends

from ...services import education as edu
from ..deps import Principal, container, current_user

router = APIRouter(prefix="/education", tags=["education"])


@router.get("")
async def catalog(p: Principal = Depends(current_user)):
    return {"categories": await edu.catalog(p.user.id)}


@router.get("/courses/{course_id}")
async def course(course_id: int, p: Principal = Depends(current_user)):
    return await edu.course(p.user.id, course_id)


@router.post("/courses/{course_id}/unlock")
async def unlock(course_id: int, p: Principal = Depends(current_user), c=Depends(container)):
    eff = await c.runtime.effective()
    return await edu.unlock(c.tokens, p.user.id, course_id, eff.paid_lessons_enabled)


@router.get("/lessons/{lesson_id}")
async def lesson(lesson_id: int, p: Principal = Depends(current_user)):
    return await edu.lesson(p.user.id, lesson_id)


@router.post("/lessons/{lesson_id}/complete")
async def complete(lesson_id: int, p: Principal = Depends(current_user)):
    return await edu.complete(p.user.id, lesson_id)
