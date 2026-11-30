"""Starter education content (run once: `python -m app.seed`). Does nothing if any category exists.
Texts are original BinoTrade material; edit or unpublish them in the admin panel."""
from __future__ import annotations

import asyncio

from sqlalchemy import func, select

from .core.config import get_settings
from .core.db import dispose, init_engine, session_scope
from .models import Course, EducationCategory, Lesson

COURSE = {
    "category": "Основы",
    "title": "Бинарные опционы: с чего начать",
    "description": "Как устроены сделки с фиксированной экспирацией, что такое выплата и почему риск-менеджмент важнее сигналов.",
    "lessons": [
        ("Что такое опцион с фиксированной экспирацией",
         "Сделка открывается на заранее выбранное время — экспирацию (в BinoTrade: 1, 2, 3 или 5 минут).\n\n"
         "Если к моменту экспирации цена ушла в выбранную сторону, вы получаете ставку обратно плюс выплату "
         "(например, 85% от ставки). Если нет — ставка теряется полностью. Если цена не изменилась — ставка возвращается.\n\n"
         "**Важно:** выплата меньше 100%, поэтому для выхода в ноль нужно выигрывать больше половины сделок. "
         "При выплате 85% это примерно 54% выигрышных сделок."),
        ("OTC и рыночные активы",
         "**Рыночные (Official)** пары торгуются по котировкам реального рынка и доступны в его рабочие часы.\n\n"
         "**OTC** — котировки самого брокера, доступны круглосуточно, включая выходные. Они могут отличаться от "
         "реального рынка, поэтому BinoTrade анализирует OTC только по котировкам брокера и не смешивает источники."),
        ("Как читать сигнал BinoTrade",
         "Сигнал содержит актив, направление (UP/DOWN), цену, экспирацию, выплату, уровень риска и основание.\n\n"
         "Основание — это показания индикаторов: тренд по EMA на минутном графике, импульс MACD, волатильность ATR, "
         "расстояние до ближайшего уровня и тайминг на 5-секундном графике. Если хотя бы одно обязательное условие "
         "не выполнено, сигнал не формируется — это нормально.\n\n"
         "У сигнала есть окно решения (по умолчанию 10 секунд): цена меняется, и устаревший сигнал исполнять нельзя."),
        ("Риск-менеджмент: правила, которые сохраняют депозит",
         "1. Ставка — небольшая доля баланса (BinoTrade ограничивает её на сервере).\n"
         "2. Дневной лимит убытка: достигли — торговля на сегодня закончена.\n"
         "3. Никакого удвоения ставки после проигрыша (мартингейла): оно быстро уничтожает депозит.\n"
         "4. Сначала DEMO, потом REAL — и только с суммами, потерю которых вы готовы принять.\n\n"
         "Ни сигналы, ни автоматизация не гарантируют прибыль."),
    ],
}


async def seed() -> None:
    init_engine(get_settings().database_url)
    async with session_scope() as s:
        if (await s.execute(select(func.count()).select_from(EducationCategory))).scalar_one():
            print("education content exists, nothing to do")
            return
        cat = EducationCategory(title=COURSE["category"], sort=10, is_published=True)
        s.add(cat)
        await s.flush()
        course = Course(category_id=cat.id, title=COURSE["title"], description=COURSE["description"], sort=10,
                        is_published=True)
        s.add(course)
        await s.flush()
        for i, (title, body) in enumerate(COURSE["lessons"], start=1):
            s.add(Lesson(course_id=course.id, title=title, body=body, sort=i * 10, is_published=True))
    print("starter course created")
    await dispose()


if __name__ == "__main__":
    asyncio.run(seed())
