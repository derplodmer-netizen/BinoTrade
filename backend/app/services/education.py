"""Education: categories -> courses -> lessons, user progress, optional paid courses (tokens).
YouTube videos are embedded by id (youtube-nocookie.com); nothing is downloaded."""
from __future__ import annotations

import re

from sqlalchemy import func, select

from ..core.db import session_scope
from ..models import (
    Course,
    CourseAccess,
    EducationCategory,
    Lesson,
    UserLessonProgress,
    utcnow,
)
from ..tokens.service import InsufficientTokens
from .users import add_activity

YT_RE = re.compile(r"(?:youtu\.be/|youtube(?:-nocookie)?\.com/(?:watch\?v=|embed/|shorts/|live/))([A-Za-z0-9_-]{11})")
YT_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


class EducationError(Exception):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def youtube_id(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip()
    if YT_ID.match(value):
        return value
    m = YT_RE.search(value)
    if not m:
        raise EducationError("bad_youtube", "Не удалось распознать ссылку YouTube")
    return m.group(1)


def _live(model):
    return (model.deleted_at.is_(None), model.is_published.is_(True))


async def catalog(user_id: int) -> list[dict]:
    async with session_scope() as s:
        cats = (await s.execute(select(EducationCategory).where(*_live(EducationCategory))
                                .order_by(EducationCategory.sort, EducationCategory.id))).scalars().all()
        courses = (await s.execute(select(Course).where(*_live(Course)).order_by(Course.sort, Course.id))).scalars().all()
        counts = dict((await s.execute(select(Lesson.course_id, func.count()).where(*_live(Lesson))
                                       .group_by(Lesson.course_id))).all())
        done = dict((await s.execute(select(Lesson.course_id, func.count()).join(
            UserLessonProgress, UserLessonProgress.lesson_id == Lesson.id).where(
            UserLessonProgress.user_id == user_id, UserLessonProgress.completed_at.is_not(None), *_live(Lesson))
            .group_by(Lesson.course_id))).all())
        access = set((await s.execute(select(CourseAccess.course_id).where(CourseAccess.user_id == user_id))).scalars())
    out = []
    for cat in cats:
        items = [{"id": c.id, "title": c.title, "description": c.description, "cover_url": c.cover_url,
                  "lessons": int(counts.get(c.id, 0)), "completed": int(done.get(c.id, 0)),
                  "token_cost": c.token_cost, "unlocked": c.token_cost == 0 or c.id in access}
                 for c in courses if c.category_id == cat.id]
        if items:
            out.append({"id": cat.id, "title": cat.title, "courses": items})
    return out


async def course(user_id: int, course_id: int) -> dict:
    async with session_scope() as s:
        c = await s.get(Course, course_id)
        if c is None or c.deleted_at or not c.is_published:
            raise EducationError("not_found", "Курс не найден", 404)
        lessons = (await s.execute(select(Lesson).where(Lesson.course_id == course_id, *_live(Lesson))
                                   .order_by(Lesson.sort, Lesson.id))).scalars().all()
        prog = {p.lesson_id: p for p in (await s.execute(select(UserLessonProgress).where(
            UserLessonProgress.user_id == user_id,
            UserLessonProgress.lesson_id.in_([l.id for l in lessons] or [0])))).scalars()}
        unlocked = c.token_cost == 0 or (await s.get(CourseAccess, (user_id, course_id))) is not None
    last = max(prog.values(), key=lambda p: p.last_opened_at, default=None)
    resume = None
    if lessons:
        resume = last.lesson_id if last else lessons[0].id
        if last and last.completed_at:
            nxt = [l.id for l in lessons if l.id not in prog or not prog[l.id].completed_at]
            resume = nxt[0] if nxt else last.lesson_id
    return {"id": c.id, "title": c.title, "description": c.description, "token_cost": c.token_cost,
            "unlocked": unlocked, "resume_lesson_id": resume,
            "lessons": [{"id": l.id, "title": l.title, "has_video": bool(l.youtube_id or l.video_url),
                         "completed": bool(prog.get(l.id) and prog[l.id].completed_at)} for l in lessons]}


async def lesson(user_id: int, lesson_id: int) -> dict:
    async with session_scope() as s:
        l = await s.get(Lesson, lesson_id)
        if l is None or l.deleted_at or not l.is_published:
            raise EducationError("not_found", "Урок не найден", 404)
        c = await s.get(Course, l.course_id)
        if c is None or c.deleted_at or not c.is_published:
            raise EducationError("not_found", "Урок не найден", 404)
        if c.token_cost and (await s.get(CourseAccess, (user_id, c.id))) is None:
            raise EducationError("locked", "Курс платный — открой его за токены", 402)
        p = await s.get(UserLessonProgress, (user_id, lesson_id))
        if p is None:
            s.add(UserLessonProgress(user_id=user_id, lesson_id=lesson_id))
        else:
            p.last_opened_at = utcnow()
        siblings = (await s.execute(select(Lesson.id).where(Lesson.course_id == c.id, *_live(Lesson))
                                    .order_by(Lesson.sort, Lesson.id))).scalars().all()
    i = siblings.index(l.id) if l.id in siblings else 0
    return {"id": l.id, "course_id": c.id, "title": l.title, "body": l.body, "youtube_id": l.youtube_id,
            "video_url": l.video_url, "images": l.images or [], "completed": bool(p and p.completed_at),
            "prev_id": siblings[i - 1] if i > 0 else None,
            "next_id": siblings[i + 1] if i + 1 < len(siblings) else None}


async def complete(user_id: int, lesson_id: int) -> dict:
    await lesson(user_id, lesson_id)       # access check
    async with session_scope() as s:
        p = await s.get(UserLessonProgress, (user_id, lesson_id))
        first = p.completed_at is None
        if first:
            p.completed_at = utcnow()
        title = (await s.get(Lesson, lesson_id)).title
    if first:
        await add_activity("lesson", f"{{who}} завершил урок «{title[:60]}»", user_id=user_id)
    return {"completed": True}


async def unlock(tokens, user_id: int, course_id: int, paid_enabled: bool) -> dict:
    async with session_scope() as s:
        c = await s.get(Course, course_id)
        if c is None or c.deleted_at or not c.is_published:
            raise EducationError("not_found", "Курс не найден", 404)
        if c.token_cost == 0:
            return {"unlocked": True}
        if not paid_enabled:
            raise EducationError("paid_disabled", "Платные курсы сейчас отключены", 403)
        if await s.get(CourseAccess, (user_id, course_id)):
            return {"unlocked": True}
        cost = c.token_cost
    try:
        await tokens.spend(user_id, cost, "course", f"{course_id}:{user_id}")
    except InsufficientTokens as exc:
        raise EducationError("no_tokens", f"Нужно {cost} ток., на балансе {exc.balance}", 402) from exc
    async with session_scope() as s:
        if await s.get(CourseAccess, (user_id, course_id)) is None:
            s.add(CourseAccess(user_id=user_id, course_id=course_id))
    return {"unlocked": True}
